// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.8.0 (plan v0.36.0 §4): Chat with the selected model. The settings go into a plan (a console entry);
// Confirm opens a server-side session whose id is kept in this page's memory only and sent only in POST bodies. Each
// message is one `mll chat` run in the job slot; the reply comes back from its JSON document. Settings are locked while
// a session is open: Stop, change them, plan again.
// Owner (2026-11-29): laid out like a desktop chat app: the conversation (top bar, scrolling messages, a composer at the
// bottom: Shift+Enter sends, Enter is a new line) with the session and its options always visible in a rail beside it.
// Confirm in the rail first shows the plan's console entry, so what is approved is on screen. Each model keeps its own
// transcript in this page's memory (never stored); New chat stops the session and clears it.
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};
  const RAIL_KEY = "mll-gui.chat.rail";
  const st = { model: null, token: null, entry: null, session: null, remaining: null, total: null, turns: [], busy: false,
               note: "", values: null, plan: null };
  const convs = new Map();                    // model_id → {turns, values}: this page session only

  function resetState() {
    st.model = null; st.token = null; st.entry = null; st.session = null; st.remaining = null; st.total = null; st.turns = [];
    st.busy = false; st.note = ""; st.values = null; st.plan = null;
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
    return { settings: out };
  }

  function sessionText(s) {
    if (s.session) return "session open: " + s.remaining + " request(s) left; Stop ends it (it also ends after 15 minutes idle, 60 minutes in all)";
    if (s.token) return "plan ready: Confirm to open the session";
    return s.note || "no session: Plan first (nothing is sent before Confirm)";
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
        M.el("h3", { text: "Chat with " + M.show(st.name || st.model, 80) }),
        M.el("p", { class: "muted", text: st.session ? "The session is open: write below." :
          "Set the options on the right, then Plan and Confirm to open a session. Nothing is sent before Confirm." })));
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
    $("chat-plan").disabled = live || st.busy;
    $("chat-plan").textContent = st.token ? "Plan again" : "Plan";
    $("chat-confirm").hidden = !st.token;
    $("chat-confirm").disabled = !st.token || live;
    $("chat-stop").hidden = !live;
    $("chat-send").disabled = !live || st.busy;
    const input = $("chat-input");
    input.placeholder = live ? "Message " + M.show(st.name || st.model, 60) + "…" : "Open a session to chat (Plan → Confirm on the right)";
    for (const id of ["chat-system", "chat-max-tokens", "chat-temperature", "chat-temp-range", "chat-temp-default", "chat-max-requests"]) $(id).disabled = live;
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
             max_requests: $("chat-max-requests").value };
  }

  function staleToken() {
    if (st.entry !== null && M.staleEntry) M.staleEntry(st.entry);
    st.token = null; st.entry = null; st.plan = null;
  }

  // ---------------------------------------------------------------- actions
  async function doPlan() {
    staleToken();
    st.values = values();
    const s = settingsFrom(st.values);
    if (s.error) { st.note = s.error; paint(); return; }
    const r = await M.api("POST", "/api/chat/plan", { model_id: st.model, settings: s.settings });
    if (r.status !== 200) {
      M.consoleEntry({ kind: "refusal", title: "Chat plan refused", badge: "refused",
                       node: M.advanced.errorNodes(M.el, r), cmdline: (r.data && r.data.cmdline) || "" });
      st.note = "plan refused: see the console (Esc)"; paint(); return;
    }
    const entry = M.consoleEntry({ kind: "plan", title: "Plan: mll chat " + st.model, badge: "plan",
                                   node: M.advanced.planEntryNodes(M.el, r.data), cmdline: r.data.cmdline || "" });
    st.token = r.data.token; st.entry = entry.id;
    st.plan = { cmdline: r.data.cmdline || "", requests: M.planRequests ? M.planRequests(r.data.plan) : null };
    paint();
  }

  // the plan's console entry on screen (the Confirm rule: the console shows what is approved)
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
    const r = await M.api("POST", "/api/chat/confirm", { token: tok });
    if (r.status !== 200) {
      M.consoleEntry({ kind: "refusal", title: "Chat confirm refused", badge: "refused", node: M.advanced.errorNodes(M.el, r) });
      st.note = "confirm refused: see the console (Esc)"; paint(); return;
    }
    st.session = r.data.session; st.remaining = r.data.remaining; st.total = r.data.remaining; st.note = "";
    paint(true);
    M.$("chat-input").focus();
  }

  async function doStop() {
    const sid = st.session;
    st.session = null; st.remaining = null; st.total = null; st.note = "session stopped";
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
    if (d && d.result && typeof d.result.reply === "string") {
      return { ok: true, reply: d.result.reply, finish: d.result.finish_reason, remaining: chat.remaining, ended: chat.ended };
    }
    const why = (d && (d.chat_error || d.doc_error || d.lastError || d.error)) || ("exit " + (d ? d.exit : "?"));
    return { ok: false, error: why, remaining: chat.remaining, ended: chat.ended };
  }

  async function doSend() {
    const input = M.$("chat-input");
    const text = input.value;
    if (!st.session || st.busy || !text.trim()) return;
    st.busy = true; paint(true);
    const r = await M.api("POST", "/api/chat/send", { session: st.session, text });
    if (r.status !== 200) {
      st.busy = false;
      if (r.status === 403 || (r.data && r.data.ended)) { st.session = null; st.remaining = null; }
      st.turns.push({ role: "error", text: (r.data && r.data.error) || ("HTTP " + r.status) });
      paint(true); return;
    }
    input.value = "";
    st.turns.push({ role: "user", text });
    paint(true);
    const res = turnResult(await waitJob(r.data.job));
    st.busy = false;
    if (res.ok) st.turns.push({ role: "model", text: res.reply, finish: res.finish });
    else st.turns.push({ role: "error", text: res.error });
    if (typeof res.remaining === "number") st.remaining = res.remaining;
    if (res.ended) { st.session = null; st.note = "session ended: " + res.ended; }
    paint(true);
    if (st.session && M.$("chat-input")) M.$("chat-input").focus();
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
          h("strong", { class: "chat-name", text: M.show(m.name || m.model_hint || m.model_id, 120) }),
          h("span", { id: "chat-pill", class: "chat-pill off" }),
          h("span", { class: "sp" }),
          h("button", { type: "button", class: "small-btn", text: "New chat", title: "Stops the session and clears this conversation", onclick: newChat }),
          h("button", { type: "button", id: "chat-railbtn", class: "small-btn", "aria-controls": "chat-rail", "aria-expanded": closed ? "false" : "true",
                        text: closed ? "Options ‹" : "Options ›", onclick: toggleRail })),
        log,
        h("button", { type: "button", id: "chat-jump", class: "chat-jump", hidden: true, text: "↓ Latest", onclick: () => { log.scrollTop = log.scrollHeight; } }),
        h("div", { class: "composer" },
          h("div", { class: "composer-box" }, input,
            h("button", { type: "button", id: "chat-send", class: "primary send", title: "Send (Shift+Enter)", "aria-label": "Send", text: "↑", disabled: true, onclick: doSend })),
          h("div", { id: "chat-foot", class: "muted small" }))),
      h("aside", { id: "chat-rail", class: "chat-rail", "aria-label": "session and options" },
        h("h3", { text: "Session" }),
        h("p", { id: "chat-status", class: "muted small" }),
        h("meter", { id: "chat-meter", min: "0", hidden: true, "aria-label": "requests left" }),
        h("div", { class: "actions" },
          h("button", { type: "button", id: "chat-plan", class: "primary", text: "Plan", onclick: doPlan }),
          h("button", { type: "button", id: "chat-confirm", text: "Confirm and open", hidden: true, "data-confirm": "1", onclick: doConfirm,
                        title: "Shows the plan in the console, then opens the session" }),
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
        h("p", { class: "muted small", text: "Each turn is written raw to the transcript in the ModelLens home's chat/ folder; the conversation here lives in this page only." })));
  }

  function restoreValues(v) {
    const $ = M.$;
    if (!v) return;
    $("chat-system").value = v.system || ""; $("chat-max-tokens").value = v.max_tokens || "";
    $("chat-max-requests").value = v.max_requests || "";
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
    st.name = m.name || m.model_hint || m.model_id;
    box.classList.add("chat-box");
    box.append(render(M.el, m));
    restoreValues(st.values);              // the settings of the plan or open session, shown again
    fitHeight();
    paint(true);
  }

  const out = { settingsFrom, sessionText, pillOf, transcriptNodes, turnResult, resetState, state: st };
  Object.assign(M, { chatTab: out });
  M.tabLoaders = Object.assign(M.tabLoaders || {}, { chat: load });
  if (typeof module !== "undefined") module.exports = out;
})(typeof window !== "undefined" ? window : globalThis);
