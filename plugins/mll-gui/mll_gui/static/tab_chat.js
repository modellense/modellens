// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.8.0: Chat with the selected model. The settings go into a plan (a console entry);
// Start chat opens a server-side session whose id is kept in this page's memory only and sent only in POST bodies. Each
// message is one `mll chat` run in the job slot; the reply comes back from its JSON document. Settings are locked while
// a session is open: Stop, change them, plan again.
// Owner (2026-11-29): laid out like a desktop chat app: the conversation (top bar, scrolling messages, a composer at the
// bottom: Shift+Enter sends, Enter is a new line) with the session and its options always visible in a rail beside it.
// 0.26.0: one rail button, Plan → Show plan → Start chat (Start chat now with Plan first off), so what is
// approved is on screen. Each model keeps its own
// transcript in this page's memory (never stored); New chat stops the session and clears it.
// 0.14.0: images and audio. The rail declares the file kinds and spoken replies (part of the plan);
// the composer uploads files to the open session (shown as chips: name, kind, size, digest; ✕ detaches) and each
// reply's audio is played from the GUI's token route with a Save link. Files leave unmodified; no preview, no recording.
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};
  const RAIL_KEY = "mll-gui.chat.rail";
  const MEDIA_MAX_FILE = 4 * 1024 * 1024;     // the core's per-file limit (plugin_api.MEDIA_MAX_FILE)
  const MEDIA_MAX_ATTACH = 4;
  const ACCEPT = { image: "image/png,image/jpeg,image/webp,image/gif", audio: "audio/wav,audio/x-wav,audio/mpeg,audio/flac,audio/ogg,.wav,.mp3,.flac,.ogg" };
  const st = { model: null, token: null, entry: null, session: null, remaining: null, total: null, turns: [], busy: false,
               note: "", values: null, plan: null, planned: null, kinds: [], pending: [], fileMsg: "", budget: null, media: true,
               planning: false, refused: false, armed: false, planDoc: null };      // 0.26.0: the one rail button
  const convs = new Map();                    // model_id → {turns, values}: this page session only
  const MEDIA_STYLES = ["openai", "anthropic"];  // 0.21.2 (core 0.48.0 D8, review m11): the styles that take files

  // 0.21.2: files and spoken replies only for OpenAI/Anthropic-style endpoints (no style stored = OpenAI style)
  function mediaStyle(style) {
    return style === null || style === undefined || style === "" || MEDIA_STYLES.includes(style);
  }

  function resetState() {
    st.model = null; st.token = null; st.entry = null; st.session = null; st.remaining = null; st.total = null; st.turns = [];
    st.busy = false; st.note = ""; st.values = null; st.plan = null;
    st.planned = null; st.kinds = []; st.pending = []; st.fileMsg = ""; st.budget = null;
    return st;
  }

  // the form's values as the server's settings ("" = not given: the core's default; temperature not sent)
  function settingsFrom(v) {
    const num = (x) => (x === undefined || x === null || String(x).trim() === "" ? null : Number(x));
    const out = { system: v.system ? String(v.system) : null, max_tokens: num(v.max_tokens),
                  temperature: num(v.temperature), max_requests: num(v.max_requests) };
    for (const k of ["max_tokens", "max_requests"]) {
      if (out[k] !== null && !Number.isInteger(out[k])) return { error: k + " must be a whole number" };
    }
    if (out.temperature !== null && !Number.isFinite(out.temperature)) return { error: "temperature must be a number" };
    // 0.14.0: the media settings, only when given (the server's defaults otherwise)
    const kinds = ["image", "audio"].filter((k) => Array.isArray(v.attach_kinds) && v.attach_kinds.includes(k));
    if (kinds.length) out.attach_kinds = kinds;
    if (v.audio_out) out.audio_out = true;
    const voice = v.voice === undefined || v.voice === null ? "" : String(v.voice).trim();
    if (voice) {
      if (!v.audio_out) return { error: "a voice needs spoken replies" };
      if (!/^[a-z0-9_-]{1,32}$/.test(voice)) return { error: "voice must be a-z, 0-9, _ or - (at most 32)" };
      out.voice = voice;
    }
    const mib = num(v.max_input_bytes);
    if (mib !== null) {
      if (!Number.isInteger(mib)) return { error: "max_input_bytes must be a whole number" };
      out.max_input_bytes = mib;
    }
    return { settings: out };
  }

  // ---------------------------------------------------------------- 0.14.0 media helpers (DOM-free)
  function sizeText(n) {
    if (typeof n !== "number" || !isFinite(n)) return "? bytes";
    if (n >= 1024 * 1024) return (n / (1024 * 1024)).toFixed(1) + " MiB";
    if (n >= 1024) return (n / 1024).toFixed(1) + " KiB";
    return n + " bytes";
  }
  function fileTooBig(size) { return typeof size !== "number" || size > MEDIA_MAX_FILE; }
  function acceptOf(kinds) { return (kinds || []).filter((k) => ACCEPT[k]).map((k) => ACCEPT[k]).join(","); }
  // the base64 part of a data: URL from FileReader.readAsDataURL
  function base64Of(dataUrl) {
    const s = String(dataUrl || ""), i = s.indexOf(",");
    return i >= 0 && /^data:[^,]*;base64$/.test(s.slice(0, i)) ? s.slice(i + 1) : null;
  }
  function budgetText(b) {
    if (!b || typeof b.max !== "number") return "";
    return "files so far: " + sizeText(b.pending) + " as sent (base64) of " + sizeText(b.max) + " max input per message";
  }
  function mediaLine(m) {
    return M.show(m.kind || "file", 20) + ": " + M.show(m.type || "", 40) + ", " + m.bytes + " bytes, sha256 " + M.show(String(m.sha256 || "").slice(0, 16), 16);
  }
  // the composer's chips: escaped name, kind, size, sha256 first 16; ✕ detaches
  function chipNodes(h, pending, onDetach) {
    return (pending || []).map((a) => h("span", { class: "chip", "data-id": a.id },
      h("span", { class: "chip-name", text: M.show(a.name, 80) }),
      h("span", { class: "muted small", text: " " + M.show(a.kind, 10) + " · " + sizeText(a.bytes) + " · " + M.show(String(a.sha256 || "").slice(0, 16), 16) }),
      h("button", { type: "button", class: "chip-x", "aria-label": "remove " + M.show(a.name, 80), title: "Remove this file", text: "✕",
                    onclick: () => { if (onDetach) onDetach(a.id); } })));
  }
  // an audio reply: the line, a player and a Save link, both on the token route (el() keeps no other src/href)
  function audioNodes(h, audio) {
    return (audio || []).map((a) => {
      const url = "/api/chat/audio/" + String(a.token || "");
      return h("div", { class: "turn-audio" },
        h("div", { class: "muted small", text: "audio: wav, " + a.bytes + " bytes, sha256 " + M.show(String(a.sha256 || ""), 64) }),
        h("audio", { controls: "controls", preload: "none", src: url }),
        h("a", { href: url, download: a.name, class: "small", text: "Save" }));
    });
  }

  function sessionText(s) {
    if (s.session) return "session open: " + s.remaining + " request(s) left; Stop ends it (it also ends after 15 minutes idle, 60 minutes in all)";
    if (s.token) return "plan ready: Start chat opens the session";
    return s.note || "no session: Plan first (nothing is sent before Start chat)";
  }
  function pillOf(s) {
    if (s.session) return { cls: "live", text: "Live · " + s.remaining + " left" };
    if (s.token) return { cls: "plan", text: "Plan ready" };
    return { cls: "off", text: "No session" };
  }

  // one row per turn; every value through textContent (el) and show()
  function transcriptNodes(h, turns) {
    return (turns || []).map((t) => h("div", { class: "turn " + (t.role === "user" ? "you" : t.role === "error" ? "bad" : "reply") },
      h("strong", { text: t.role === "user" ? "you" : t.role === "error" ? "error" : "model" }),
      h("pre", { text: M.show(t.text, 200000) }),
      ...(t.files || []).map((f) => h("div", { class: "muted small", text: "attached " + M.show(f.name, 80) + " (" + mediaLine(f) + ")" })),
      ...audioNodes(h, t.audio),
      t.warn ? h("div", { class: "muted small", text: "note: " + M.show(t.warn, 400) }) : null,
      t.finish ? h("span", { class: "muted small", text: "finish: " + M.show(t.finish, 40) }) : null));
  }

  function confirmOk() {
    const cs = M.consoleState ? M.consoleState() : null;
    if (M.advanced && M.advanced.confirmState) return M.advanced.confirmState(st.token, cs, st.entry).enabled;
    return Boolean(st.token);
  }

  // ---------------------------------------------------------------- painting
  function nearBottom(log) { return log.scrollHeight - log.scrollTop - log.clientHeight < 80; }

  function paintLog(stick) {
    const $ = M.$, log = $("chat-log");
    if (!log) return;
    const keep = stick || nearBottom(log);
    M.clear(log);
    if (!st.turns.length) {
      log.append(M.el("div", { class: "chat-empty" },
        M.el("h3", { text: "Chat with " + M.show(st.name, 80) }),
        M.el("p", { class: "muted", text: st.session ? "The session is open: write below." :
          "Set the options on the right, then Plan and Start chat to open a session. Nothing is sent before Start chat." })));
    }
    const nodes = transcriptNodes(M.el, st.turns);
    nodes.forEach((n, i) => {
      const t = st.turns[i];
      if (t.role !== "user") n.append(M.el("button", { type: "button", class: "turn-copy", title: "Copy this reply", text: "Copy",
        onclick: (ev) => { if (navigator.clipboard) navigator.clipboard.writeText(String(t.text)).then(() => { ev.target.textContent = "Copied"; }); } }));
      log.append(n);
    });
    if (st.busy) log.append(M.el("div", { class: "turn reply typing", "aria-label": "waiting for the reply" },
      M.el("strong", { text: "model" }), M.el("span", { class: "dots", "aria-hidden": "true" }, M.el("i"), M.el("i"), M.el("i"))));
    if (keep) log.scrollTop = log.scrollHeight;
    $("chat-jump").hidden = nearBottom(log);
  }

  function paint(stick) {
    const $ = M.$;
    if (!$("chat-status")) return;
    $("chat-status").textContent = sessionText(st);
    const p = pillOf(st), pill = $("chat-pill");
    pill.className = "chat-pill " + p.cls; pill.textContent = p.text;
    paintLog(stick);
    const live = Boolean(st.session);
    paintRun(live);
    $("chat-stop").hidden = !live;
    $("chat-send").disabled = !live || st.busy;
    const input = $("chat-input");
    input.placeholder = live ? "Message " + M.show(st.name, 60) + "…" : "Open a session to chat (Plan → Start chat on the right)";
    for (const id of ["chat-system", "chat-max-tokens", "chat-temperature", "chat-temp-range", "chat-temp-default", "chat-max-requests",
                      "chat-kind-image", "chat-kind-audio", "chat-audio-out", "chat-voice", "chat-max-input"]) $(id).disabled = live;
    paintFiles(live);
    if (!live) syncTemp();
    $("chat-lock").hidden = !live;
    const meter = $("chat-meter");
    meter.hidden = !live || !st.total;
    if (live && st.total) { meter.max = st.total; meter.value = st.remaining; }
    $("chat-foot").textContent = live ? "Shift+Enter sends · Enter new line · " + st.remaining + " request(s) left"
                                      : "Shift+Enter sends · Enter new line";
    const card = $("chat-plancard");
    M.clear(card);
    card.hidden = !st.token || !st.plan;
    if (st.token && st.plan) {
      card.append(M.el("div", { class: "muted small", text: "Plan (nothing sent yet)" }),
        M.el("code", { text: M.show(st.plan.cmdline || "mll chat", 400) }),
        st.plan.requests ? M.el("div", { class: "small", text: st.plan.requests + " for the whole session (worst case)" }) : null,
        M.el("button", { type: "button", class: "linkish small", text: "Show the plan in the console", onclick: showPlan }));
    }
  }
  if (M.onConsoleChange) M.onConsoleChange(() => { if (typeof document !== "undefined" && document.getElementById("chat-status")) { paint(); fitHeight(); } });

  // 0.14.0: the composer's file row (only while a session that declared kinds is open)
  function paintFiles(live) {
    const $ = M.$, row = $("chat-files");
    if (!row) return;
    const on = live && st.kinds.length > 0;
    row.hidden = !on;
    const fi = $("chat-file");
    fi.setAttribute("accept", acceptOf(st.kinds));
    $("chat-attach").disabled = !on || st.busy || st.pending.length >= MEDIA_MAX_ATTACH;
    M.clear($("chat-chips")).append(...chipNodes(M.el, st.pending, doDetach));
    $("chat-filemsg").textContent = st.fileMsg || budgetText(st.budget);
  }

  // the chat fills the main view's free height under the model's tabs (the page itself does not scroll); refitted on a
  // window resize and when the console opens or closes (both change that height)
  function fitHeight() {
    const app = M.$("chat-app"), work = M.$("work");
    if (!app || !work) return;
    const top = app.getBoundingClientRect().top - work.getBoundingClientRect().top + work.scrollTop;
    app.style.height = Math.max(320, Math.floor(work.clientHeight - top - 16)) + "px";
  }
  if (typeof window !== "undefined") window.addEventListener("resize", fitHeight);

  // temperature: "endpoint default" (not sent) or a value from the slider / number box
  function syncTemp() {
    const $ = M.$, def = $("chat-temp-default").checked;
    $("chat-temperature").disabled = def || Boolean(st.session);
    $("chat-temp-range").disabled = def || Boolean(st.session);
  }

  function values() {
    const $ = M.$;
    return { system: $("chat-system").value, max_tokens: $("chat-max-tokens").value,
             temperature: $("chat-temp-default").checked ? "" : $("chat-temperature").value,
             max_requests: $("chat-max-requests").value,
             attach_kinds: st.media ? ["image", "audio"].filter((k) => $("chat-kind-" + k).checked) : [],
             audio_out: st.media && $("chat-audio-out").checked, voice: $("chat-voice").value, max_input_bytes: $("chat-max-input").value };
  }

  function staleToken() {
    if (st.entry !== null && M.staleEntry) M.staleEntry(st.entry);
    st.token = null; st.entry = null; st.plan = null;
  }

  // ---------------------------------------------------------------- 0.26.0: the one rail button
  function runInput() {
    const cs = M.consoleState ? M.consoleState() : null;
    const e = cs && cs.entries ? cs.entries.find((x) => x.id === st.entry) : null;
    return { kind: "chat", running: false, pending: st.planning ? "plan" : null, warnings: [], refused: st.refused,
             token: st.token, stale: Boolean(e && e.stale), shown: confirmOk(), armed: st.armed,
             planFirst: M.runButton ? M.runButton.current() : true, canSkip: true, doc: st.planDoc };
  }
  function paintRun(live) {
    const b = M.$("chat-plan");
    if (!b || !M.runButton) return;
    b.hidden = live;                             // an open session: Stop session is the rail's button
    M.runButton.paint(b, M.runButton.state(runInput()), () => { st.armed = true; paint(); });
    if (st.busy) b.disabled = true;
  }
  if (M.runButton) M.runButton.onPlanFirstChange(() => { if (typeof document !== "undefined" && document.getElementById("chat-status")) paint(); });
  function press(ev) {
    if (M.runButton && !M.runButton.pressOk(ev)) return;
    const s = M.runButton.state(runInput());
    if (s.disabled || st.session) return;
    if (s.action === "show") { showPlan(); paint(); return; }
    if (s.action === "run") return doConfirm();
    if (s.action === "plan" || s.action === "skip") return doPlan(s.action === "skip");
  }

  // ---------------------------------------------------------------- actions
  async function doPlan(skip) {
    staleToken();
    st.refused = false; st.armed = false; st.planDoc = null;
    st.values = values();
    const s = settingsFrom(st.values);
    if (s.error) { st.note = s.error; paint(); return; }
    const body = { model_id: st.model, settings: s.settings };
    if (skip === true) body.skip_plan = true;    // 0.26.0: Plan first off, the button pressed
    st.planning = true; paint();
    let r;
    try { r = await M.api("POST", "/api/chat/plan", body); } finally { st.planning = false; }
    if (r.status !== 200) {
      st.refused = true;
      M.consoleEntry({ kind: "refusal", title: "Chat plan refused", badge: "refused",
                       node: M.advanced.errorNodes(M.el, r), cmdline: (r.data && r.data.cmdline) || "" });
      st.note = "plan refused: see the console (Esc)"; paint(); return;
    }
    const ran = r.data.ran === true;
    const entry = M.consoleEntry({ kind: "plan", title: "Plan: mll chat " + st.model + (ran ? " (session opened at once: Plan first is off)" : ""),
                                   badge: "plan", node: M.advanced.planEntryNodes(M.el, r.data), cmdline: r.data.cmdline || "" });
    st.planned = s.settings;
    if (ran) return opened(r.data);
    if (!r.data.token) { st.refused = true; st.note = "stopped at the plan: " + M.show(r.data.stopped || "", 300); paint(); return; }
    st.token = r.data.token; st.entry = entry.id; st.planDoc = r.data.plan || null;
    st.plan = { cmdline: r.data.cmdline || "", requests: M.planRequests ? M.planRequests(r.data.plan) : null };
    if (r.data.stopped) st.note = "stopped at the plan: " + M.show(r.data.stopped, 300);
    paint();
  }

  function opened(d) {
    st.session = d.session; st.remaining = d.remaining; st.total = d.remaining; st.note = "";
    st.kinds = (st.planned && st.planned.attach_kinds) || []; st.pending = []; st.fileMsg = ""; st.budget = null;
    paint(true);
    M.$("chat-input").focus();
  }

  // the plan's console entry on screen (the 0.5.0 rule: the console shows what is approved)
  function showPlan() {
    if (M.openDrawer) M.openDrawer();
    if (M.showHistoryTab) M.showHistoryTab("console");
    if (st.entry !== null && M.showEntry) M.showEntry(st.entry);
  }

  async function doConfirm() {
    showPlan();
    if (!confirmOk()) { paint(); return; }
    const tok = st.token;
    staleToken();
    st.armed = false; st.planning = true; paint();
    let r;
    try { r = await M.api("POST", "/api/chat/confirm", { token: tok }); } finally { st.planning = false; }
    if (r.status !== 200) {
      st.refused = true;
      M.consoleEntry({ kind: "refusal", title: "Start chat refused", badge: "refused", node: M.advanced.errorNodes(M.el, r) });
      st.note = "Start chat refused: see the console (Esc)"; paint(); return;
    }
    opened(r.data);
  }

  async function doStop() {
    const sid = st.session;
    st.session = null; st.remaining = null; st.total = null; st.note = "session stopped";
    st.pending = []; st.fileMsg = ""; st.budget = null;           // the server removes the session's files
    paint();
    if (sid) await M.api("POST", "/api/chat/stop", { session: sid });
  }

  async function newChat() {
    if (st.busy) return;
    if (st.session) await doStop();
    st.turns = []; st.note = "";
    paint(true);
  }

  // the job's end through the existing long-poll (never a timer); the last error line for a failed turn
  async function waitJob(id) {
    let since = 0, err = "";
    for (;;) {
      const r = await M.api("GET", "/api/jobs/" + encodeURIComponent(id) + "?since=" + since + "&wait=25");
      if (r.status !== 200) return { lost: true, error: (r.data && r.data.error) || "lost" };
      for (const ln of r.data.lines || []) if (ln.s === "err" && String(ln.t).trim()) err = ln.t;
      since = r.data.next;
      if (r.data.done) return Object.assign({}, r.data, { lastError: err });
    }
  }

  function turnResult(d) {
    const chat = d && d.chat ? d.chat : {};
    if (d && d.result && typeof d.result.reply === "string") {      // the server counts it as answered (exit 1 too)
      const out = { ok: true, reply: d.result.reply, finish: d.result.finish_reason, remaining: chat.remaining, ended: chat.ended };
      if (Array.isArray(chat.audio) && chat.audio.length) out.audio = chat.audio;          // 0.14.0
      if (d.chat_error) out.warn = d.chat_error;                                           // answered, e.g. audio not saved
      if (chat.spent) { out.spent = chat.spent; out.warn = out.warn ? out.warn + "; " + chat.spent : chat.spent; }   // review M1
      return out;
    }
    const why = (d && (d.chat_error || d.doc_error || d.lastError || d.error)) || ("exit " + (d ? d.exit : "?"));
    return { ok: false, error: why, remaining: chat.remaining, ended: chat.ended };
  }

  async function doSend() {
    const input = M.$("chat-input");
    const text = input.value;
    if (!st.session || st.busy || !text.trim()) return;
    st.busy = true; paint(true);
    const files = st.pending.slice();
    const body = { session: st.session, text };
    if (files.length) body.attachments = files.map((a) => a.id);
    const r = await M.api("POST", "/api/chat/send", body);
    if (r.status !== 200) {
      st.busy = false;
      if (r.status === 403 || (r.data && r.data.ended)) { st.session = null; st.remaining = null; st.pending = []; }
      st.turns.push({ role: "error", text: (r.data && r.data.error) || ("HTTP " + r.status) });   // over size: files kept
      paint(true); return;
    }
    input.value = "";
    st.pending = []; st.budget = null; st.fileMsg = "";             // an attachment goes with this turn only
    st.turns.push({ role: "user", text, files });
    paint(true);
    const res = turnResult(await waitJob(r.data.job));
    st.busy = false;
    if (res.ok) st.turns.push({ role: "model", text: res.reply, finish: res.finish, audio: res.audio, warn: res.warn });
    else st.turns.push({ role: "error", text: res.error });
    if (typeof res.remaining === "number") st.remaining = res.remaining;
    if (res.ended) { st.session = null; st.note = "session ended: " + res.ended; }
    else if (res.spent) st.note = res.spent;
    paint(true);
    if (st.session && M.$("chat-input")) M.$("chat-input").focus();
  }

  // 0.14.0: files → the open session (size checked before reading; the base64 part of a data: URL is sent)
  function readFile(f) {
    return new Promise((resolve) => {
      const fr = new FileReader();
      fr.onload = () => resolve(base64Of(fr.result));
      fr.onerror = () => resolve(null);
      fr.readAsDataURL(f);
    });
  }

  async function addFiles(list) {
    for (const f of Array.from(list || [])) {
      if (!st.session) return;
      if (st.pending.length >= MEDIA_MAX_ATTACH) { st.fileMsg = "at most " + MEDIA_MAX_ATTACH + " files per message"; break; }
      if (fileTooBig(f.size)) { st.fileMsg = M.show(f.name, 80) + ": over 4 MiB, not added"; continue; }
      const b64 = await readFile(f);
      if (b64 === null) { st.fileMsg = M.show(f.name, 80) + ": could not be read"; continue; }
      const r = await M.api("POST", "/api/chat/attach", { session: st.session, name: String(f.name || "file").slice(0, 255), base64: b64 });
      if (r.status !== 200) { st.fileMsg = M.show(f.name, 80) + ": " + ((r.data && r.data.error) || ("HTTP " + r.status)); continue; }
      const d = r.data;
      st.pending.push({ id: d.id, name: d.name, kind: d.kind, type: d.type, bytes: d.bytes, sha256: d.sha256 });
      st.budget = { pending: d.pending_input_bytes, max: d.max_input_bytes };
      st.fileMsg = "";
    }
    paint();
  }

  async function doDetach(id) {
    if (!st.session) return;
    const r = await M.api("POST", "/api/chat/detach", { session: st.session, id });
    if (r.status === 200 || r.status === 404) {
      st.pending = st.pending.filter((a) => a.id !== id);
      if (r.status === 200 && st.budget) st.budget.pending = r.data.pending_input_bytes;
      st.fileMsg = "";
    } else st.fileMsg = (r.data && r.data.error) || ("HTTP " + r.status);
    paint();
  }

  // ---------------------------------------------------------------- layout
  function storage() { try { return root.localStorage; } catch (e) { return null; } }
  function railClosed() { try { return storage().getItem(RAIL_KEY) === "closed"; } catch (e) { return false; } }
  function toggleRail() {
    const box = M.$("chat-app"), closed = !box.classList.contains("rail-closed");
    box.classList.toggle("rail-closed", closed);
    M.$("chat-railbtn").setAttribute("aria-expanded", closed ? "false" : "true");
    M.$("chat-railbtn").textContent = closed ? "Options ‹" : "Options ›";
    try { if (closed) storage().setItem(RAIL_KEY, "closed"); else storage().removeItem(RAIL_KEY); } catch (e) { /* best effort */ }
  }

  function field(h, id, label, input, hint) {
    return h("div", { class: "field" }, h("label", { for: id, text: label }), input, hint ? h("div", { class: "muted small", text: hint }) : null);
  }

  function render(h, m) {
    const closed = railClosed();
    const media = st.media = mediaStyle(m.api_style);
    const input = h("textarea", { id: "chat-input", rows: "1", "aria-label": "message",
      onkeydown: (ev) => {
        if (ev.key === "Enter" && ev.shiftKey && !ev.isComposing) { ev.preventDefault(); doSend(); }
      } });
    const log = h("div", { id: "chat-log", class: "chat-log", role: "log", "aria-live": "polite", tabindex: "0" });
    log.addEventListener("scroll", () => { const j = M.$("chat-jump"); if (j) j.hidden = nearBottom(log); });
    const range = h("input", { id: "chat-temp-range", type: "range", min: "0", max: "2", step: "0.05", value: "1", "aria-label": "temperature slider" });
    const num = h("input", { id: "chat-temperature", type: "number", min: "0", max: "2", step: "0.05", value: "1", "aria-label": "temperature" });
    range.addEventListener("input", () => { num.value = range.value; });
    num.addEventListener("input", () => { if (num.value !== "") range.value = num.value; });
    const def = h("input", { id: "chat-temp-default", type: "checkbox", checked: true });
    def.addEventListener("change", syncTemp);
    return h("div", { id: "chat-app", class: "chat-app" + (closed ? " rail-closed" : "") },
      h("section", { class: "chat-main", "aria-label": "conversation" },
        h("div", { class: "chat-top" },
          h("strong", M.nameProps(M.displayName(m, m.model_id), "chat-name", 120)),   // 0.28.0
          h("span", { id: "chat-pill", class: "chat-pill off" }),
          h("span", { class: "sp" }),
          h("button", { type: "button", class: "small-btn", text: "New chat", title: "Stops the session and clears this conversation", onclick: newChat }),
          h("button", { type: "button", id: "chat-railbtn", class: "small-btn", "aria-controls": "chat-rail", "aria-expanded": closed ? "false" : "true",
                        text: closed ? "Options ‹" : "Options ›", onclick: toggleRail })),
        log,
        // 0.18.1 (row C7): the pill sits in a zero-height strip right above the composer, so it never covers the composer's notes
        h("div", { class: "chat-jump-strip" },
          h("button", { type: "button", id: "chat-jump", class: "chat-jump", hidden: true, text: "↓ Latest", onclick: () => { log.scrollTop = log.scrollHeight; } })),
        h("div", { class: "composer" },
          h("div", { id: "chat-files", class: "chat-files", hidden: true },
            h("input", { id: "chat-file", type: "file", multiple: "multiple", hidden: true, "aria-label": "files to send",
                         onchange: (ev) => { const fl = ev.target.files; addFiles(fl).then(() => { ev.target.value = ""; }); } }),
            h("button", { type: "button", id: "chat-attach", class: "small-btn", text: "Attach files…", title: "Images or audio, at most 4 files of 4 MiB",
                          onclick: () => { const fi = M.$("chat-file"); if (fi) fi.click(); } }),
            h("span", { id: "chat-chips", class: "chips" }),
            h("div", { id: "chat-filemsg", class: "muted small", "aria-live": "polite" }),
            h("div", { class: "muted small", text: "Files leave unmodified (image metadata such as an EXIF location included); 4 MiB each, at most 4 per message." })),
          h("div", { class: "composer-box" }, input,
            h("button", { type: "button", id: "chat-send", class: "primary send", title: "Send (Shift+Enter)", "aria-label": "Send", text: "↑", disabled: true, onclick: doSend })),
          h("div", { id: "chat-foot", class: "muted small" }))),
      h("aside", { id: "chat-rail", class: "chat-rail", "aria-label": "session and options" },
        h("h3", { text: "Session" }),
        h("p", { id: "chat-status", class: "muted small" }),
        h("meter", { id: "chat-meter", min: "0", hidden: true, "aria-label": "requests left" }),
        h("div", { class: "actions" },
          h("button", { type: "button", id: "chat-plan", class: "primary", text: "Plan", onclick: press }),
          h("button", { type: "button", id: "chat-stop", class: "danger", text: "Stop session", hidden: true, onclick: doStop })),
        h("div", { id: "chat-plancard", class: "chat-plancard", hidden: true }),
        h("h3", { text: "Options" }),
        h("p", { id: "chat-lock", class: "muted small", hidden: true, text: "Locked while the session is open: Stop, change them, plan again." }),
        field(h, "chat-system", "System prompt", h("textarea", { id: "chat-system", rows: "4", placeholder: "none" })),
        field(h, "chat-max-tokens", "Max tokens per reply", h("input", { id: "chat-max-tokens", type: "number", min: "1", max: "32768", placeholder: "1024" })),
        h("div", { class: "field" }, h("label", { for: "chat-temperature", text: "Temperature" }),
          h("label", { class: "small inline" }, def, " endpoint default (not sent)"),
          h("div", { class: "temp-row" }, range, num)),
        field(h, "chat-max-requests", "Max requests (whole session)", h("input", { id: "chat-max-requests", type: "number", min: "1", max: "1000", placeholder: "50" }),
              "The plan shows the worst case for the session."),
        media ? null : h("p", { id: "chat-nomedia", class: "muted small", text: "Files and spoken replies: OpenAI- and Anthropic-style endpoints only." }),
        h("div", { class: "field", role: "group", "aria-labelledby": "chat-files-label", hidden: !media },        // 0.18.1 (C7): named group
          h("span", { class: "label", id: "chat-files-label", text: "Files" }),
          h("label", { class: "small inline" }, h("input", { id: "chat-kind-image", type: "checkbox" }), " images"),
          h("label", { class: "small inline" }, h("input", { id: "chat-kind-audio", type: "checkbox" }), " audio")),
        h("div", { class: "field", role: "group", "aria-label": "Spoken replies", hidden: !media },
          h("label", { class: "small inline" }, h("input", { id: "chat-audio-out", type: "checkbox" }), " Spoken replies (audio out)"),
          h("input", { id: "chat-voice", type: "text", placeholder: "voice (default alloy)", "aria-label": "voice", maxlength: "32" })),
        field(h, "chat-max-input", "Max input bytes per message", h("input", { id: "chat-max-input", type: "number", min: "1024", max: "8388608", placeholder: "65536 (8388608 with files)" }),
              "Files count as base64 (4 MiB is about 5.6 MiB); media plans have no cost estimate."),
        h("p", { class: "muted small", text: "Each turn is written raw to the transcript in the ModelLens home's chat/ folder; the conversation here lives in this page only." })));
  }

  function restoreValues(v) {
    const $ = M.$;
    if (!v) return;
    $("chat-system").value = v.system || ""; $("chat-max-tokens").value = v.max_tokens || "";
    $("chat-max-requests").value = v.max_requests || "";
    for (const k of ["image", "audio"]) $("chat-kind-" + k).checked = Array.isArray(v.attach_kinds) && v.attach_kinds.includes(k);
    $("chat-audio-out").checked = Boolean(v.audio_out); $("chat-voice").value = v.voice || "";
    $("chat-max-input").value = v.max_input_bytes || "";
    const t = v.temperature === undefined || v.temperature === null ? "" : String(v.temperature);
    $("chat-temp-default").checked = t === "";
    if (t !== "") { $("chat-temperature").value = t; $("chat-temp-range").value = t; }
  }

  async function load(box, m) {
    if (st.model !== m.model_id) {
      if (st.session) await doStop();
      if (st.model) convs.set(st.model, { turns: st.turns, values: st.values });
      const keep = convs.get(m.model_id);
      resetState();
      st.model = m.model_id;
      if (keep) { st.turns = keep.turns; st.values = keep.values; }
    }
    st.name = M.displayName(m, m.model_id).text;      // 0.28.0 (review m3): the label when it has no name
    box.classList.add("chat-box");
    box.append(render(M.el, m));
    restoreValues(st.values);              // the settings of the plan or open session, shown again
    fitHeight();
    paint(true);
  }

  const out = { settingsFrom, sessionText, pillOf, transcriptNodes, turnResult, resetState, state: st,
                chipNodes, audioNodes, mediaLine, fileTooBig, acceptOf, base64Of, budgetText, sizeText,   // 0.14.0
                mediaStyle };                                                                             // 0.21.2
  Object.assign(M, { chatTab: out });
  M.tabLoaders = Object.assign(M.tabLoaders || {}, { chat: load });
  if (typeof module !== "undefined") module.exports = out;
})(typeof window !== "undefined" ? window : globalThis);
