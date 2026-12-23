// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.55.0: whole-app skins. A skin is someone's own page in a
// sandboxed frame (no origin, no network: skinpacks.py writes its headers); this script is mll's side of it.
//   the bridge   one MessagePort; every message is checked here by name: declared reads, and acts that change nothing by themselves
//   the dock     what a skin proposes, in mll's words, with the one Plan/Run button. A skin proposes, a person runs.
//   the choice   MLL.skins (scope "app"); Classic is the default and what every failure falls back to
// The first half is DOM-free (tests/js/v0550.test.js). No timers, no frame loop.
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};
  const HAS_DOM = typeof document !== "undefined";
  const SCOPE = "app", CLASSIC = "classic", HASH = "#/skin";
  const OK_KEY = "mll-gui.app.skin.ok", SAVE_KEY = "mll-gui.app.skin.save.", MARK = "mll-gui.app.skin.starting";
  const MAX_IN = 256 * 1024, MAX_SAVE = 64 * 1024, MAX_READS = 8, MAX_CARRY = 12, SETTLE_MS = 600, STUCK_MS = 4000;
  const NAME = /^[a-z][a-z0-9-]{1,63}$/, SESSION = /^[a-z0-9][a-z0-9_-]{0,39}$/, WORD = /^[a-z][a-z0-9_]{0,40}$/;
  const POINT = /^[0-9T:.+Z-]{10,40}$/, FIELDS = /^[a-z][a-z0-9_.]{0,60}(,[a-z][a-z0-9_.]{0,60}){0,23}$/;
  const PLACES = { new: "#/new", discover: "#/discover", monitor: "#/monitor", proxy: "#/monitor/proxy", status: "#/status", models: "#/models/list" };

  class Refused extends Error {}
  const no = (why) => { throw new Refused(why); };
  function plain(v) { return Boolean(v) && typeof v === "object" && !Array.isArray(v); }
  function only(args, names) {
    if (!plain(args)) no("the arguments must be an object");
    const x = Object.keys(args).find((k) => !names.includes(k));
    if (x !== undefined) no("unknown argument " + String(x).slice(0, 40));
    return args;
  }
  const modelId = (v) => (M.isModelId(v) ? v : no("a model ID is 12 lowercase hex characters"));
  function whole(v, name, hi) { return Number.isInteger(v) && v >= 0 && v <= hi ? v : no(name + ": a whole number from 0 to " + hi); }

  // ---------------------------------------------------------------- reads: name → the one GET it stands for
  const q = encodeURIComponent;
  const READS = {
    models: (a) => { only(a, []); return "/api/catalogue"; },
    table: (a) => { only(a, ["fields"]); const f = Array.isArray(a.fields) ? a.fields.join(",") : ""; return FIELDS.test(f) ? "/api/skin-table?fields=" + q(f) : no("fields: a list of 1 to 24 field names"); },
    model: (a) => "/api/model/" + modelId(only(a, ["id"]).id),
    evidence: (a) => "/api/model/" + modelId(only(a, ["id", "offset"]).id) + "/evidence?offset=" + whole(a.offset === undefined ? 0 : a.offset, "offset", 1e6),
    history: (a) => {
      const base = "/api/model/" + modelId(only(a, ["id", "a", "b"]).id) + "/history";
      if (a.a === undefined && a.b === undefined) return base;
      return POINT.test(String(a.a)) && POINT.test(String(a.b)) ? base + "?a=" + q(a.a) + "&b=" + q(a.b) : no("a and b: two of the history's own dates");
    },
    evals: (a) => "/api/model/" + modelId(only(a, ["id"]).id) + "/evals",
    jobs: (a) => "/api/model/" + modelId(only(a, ["id"]).id) + "/jobs",
    gates: (a) => "/api/model/" + modelId(only(a, ["id"]).id) + "/gates",
    modifiers: (a) => "/api/model/" + modelId(only(a, ["id"]).id) + "/modifiers",
    triage: (a) => { only(a, []); return null; },                          // `mll triage --json`: stored profiles only, no request
    stats: (a) => { only(a, []); return "/api/endpoint-stats"; },
    "proxy.status": (a) => { only(a, []); return "/api/proxy/status"; },
    "proxy.sessions": (a) => { only(a, []); return "/api/proxy/sessions"; },
    "proxy.report": (a) => "/api/proxy/report?session=" + session(only(a, ["session"]).session),
    "proxy.requests": (a) => "/api/proxy/requests?session=" + session(only(a, ["session", "after", "wait"]).session)
      + "&after=" + whole(a.after === undefined ? 0 : a.after, "after", Number.MAX_SAFE_INTEGER) + "&wait=" + whole(a.wait === undefined ? 0 : a.wait, "wait", 25),
  };
  function session(v) { return typeof v === "string" && SESSION.test(v) ? v : no("session: a session's own name"); }
  function readPath(name, args, declared) {
    if (typeof name !== "string" || !Object.prototype.hasOwnProperty.call(READS, name)) no("no such read");
    if (!declared.includes(name)) no("skin.json does not list the read " + name);
    return READS[name](args);
  }
  // what the reply keeps: the home folder stays here
  function trimmed(name, data) {
    if (name !== "models" || !plain(data)) return data;
    const { home, ...rest } = data;
    return rest;
  }

  // ---------------------------------------------------------------- acts: what a skin may ask for, checked and in mll's words
  const word = (t) => (/^[\w:/.@%+=,-]+$/.test(t) ? t : quoted(t));
  const quoted = (t) => "'" + t.replace(/'/g, "'\\''") + "'";      // for a shell: a skin's params may hold $(…)
  const KINDS = {
    drift: { args: ["kind", "id"], title: "Check for drift", what: (a) => "mll drift " + a.id },
    probe: { args: ["kind", "id"], title: "Probe again", what: (a) => "mll probe, the stored address of " + a.id },
    compare: { args: ["kind", "child", "parent"], title: "Compare", what: (a) => "mll compare " + a.child + " " + a.parent },
    modify: { args: ["kind", "id", "modifier", "params"], title: "Modify a copy", what: (a) => "mll modify " + a.id + " " + a.modifier + " --params=" + quoted(JSON.stringify(a.params)) },
    "proxy.start": { args: ["kind", "endpoint", "session"], title: "Start the proxy", what: (a) => "mll proxy run --upstream=" + a.endpoint + (a.session ? " --session=" + a.session : "") },
    "proxy.stop": { args: ["kind"], title: "Stop the proxy", what: () => "" },
  };
  function proposal(args, known) {
    if (!plain(args) || typeof args.kind !== "string" || !Object.prototype.hasOwnProperty.call(KINDS, args.kind)) no("no such action");
    const k = KINDS[args.kind], a = only(args, k.args), out = { kind: a.kind };
    const id = (v) => (known(modelId(v)) ? v : no("not in this catalogue"));
    if (k.args.includes("id")) out.id = id(a.id);
    if (a.kind === "compare") { out.child = id(a.child); out.parent = id(a.parent); if (out.child === out.parent) no("two different models"); }
    if (a.kind === "modify") {
      out.modifier = typeof a.modifier === "string" && WORD.test(a.modifier) ? a.modifier : no("modifier: its name");
      out.params = a.params === undefined ? {} : plain(a.params) ? a.params : no("params must be an object");
    }
    if (a.kind === "proxy.start") {
      out.endpoint = typeof a.endpoint === "string" && NAME.test(a.endpoint) ? a.endpoint : no("endpoint: a known endpoint's name, not an address");
      if (a.session !== undefined && a.session !== "") out.session = session(a.session);
    }
    out.title = k.title;
    out.command = k.what(out);
    return out;
  }
  function place(args, known) {                      // open: a model's tab, a comparison or one of mll's own pages; never an address
    const a = only(args, ["id", "tab", "compare", "page"]);
    if (a.page !== undefined) return Object.prototype.hasOwnProperty.call(PLACES, a.page) ? PLACES[a.page] : no("no such page");
    if (a.compare !== undefined) {
      if (!Array.isArray(a.compare) || a.compare.length !== 2 || a.compare[0] === a.compare[1]) no("compare: two different model IDs");
      return M.compareHash(modelId(a.compare[0]), modelId(a.compare[1]));
    }
    if (!known(modelId(a.id))) no("not in this catalogue");
    if (a.tab !== undefined && !M.TABS.some((t) => t.id === a.tab)) no("no such tab");
    return M.modelHash(a.id, a.tab || "overview");
  }
  function carried(args, known) {
    const ids = only(args, ["ids"]).ids;
    if (!Array.isArray(ids) || ids.length > MAX_CARRY) no("ids: at most " + MAX_CARRY + " model IDs");
    return Array.from(new Set(ids.map(modelId))).filter(known);
  }
  function saved(args) {
    const text = JSON.stringify(only(args, ["value"]).value === undefined ? null : args.value);
    return text.length <= MAX_SAVE ? text : no("save: at most " + MAX_SAVE + " characters");
  }

  // the bridge for one skin; deps: {api, known(id), shown(), pressed(), triage(), propose(p), open(hash), carry(ids), save(text), ready(), failed(why), key(k)}
  function bridge(skin, post, deps) {
    let reads = 0, closed = false;
    const reply = (n, x) => { if (!closed) post(Object.assign({ t: "reply", n }, x)); };
    async function run(m) {
      if (m.t === "read") {
        const path = readPath(m.name, m.args === undefined ? {} : m.args, skin.reads || []);
        if (reads >= MAX_READS) no("at most " + MAX_READS + " reads at once");
        reads++;
        try {
          if (path === null) return await deps.triage();
          const r = await deps.api("GET", path);
          if (r.status !== 200) throw Object.assign(new Refused(M.show((r.data && r.data.error) || "HTTP " + r.status, 300)), { status: r.status });
          return trimmed(m.name, r.data);
        } finally { reads--; }
      }
      if (m.t !== "act") no("no such message");
      const a = m.args === undefined ? {} : m.args;
      if (!deps.shown()) no("the skin is not on the screen");
      if (m.name === "propose") return deps.propose(proposal(a, deps.known));
      if (m.name === "open") { const to = place(a, deps.known); return deps.pressed() ? deps.open(to) : no("open: only after a press or a key in the skin"); }
      if (m.name === "carry") return deps.carry(carried(a, deps.known));
      if (m.name === "save") return deps.save(saved(a));
      return no("no such act");
    }
    async function got(raw) {
      if (closed) return;
      let m, n;
      try {
        const text = JSON.stringify(raw);
        if (typeof text !== "string" || text.length > MAX_IN) return;
        m = JSON.parse(text);
      } catch (e) { return; }
      if (!plain(m)) return;
      if (m.t === "ready") { deps.ready(); return; }
      if (m.t === "failed") { deps.failed(M.show(m.why, 200)); return; }
      if (m.t === "key") { if ((m.key === "t" || m.key === "p") && deps.shown() && deps.pressed()) deps.key(m.key); return; }
      n = m.n;
      if (!Number.isInteger(n)) return;
      try { const v = await run(m); reply(n, { value: v === undefined ? null : v }); }
      catch (e) { reply(n, { error: e instanceof Refused ? e.message : "mll could not do that", status: (e && e.status) || 0 }); }
    }
    return { got, send: (m) => { if (!closed) post(m); }, close: () => { closed = true; } };
  }

  // ---------------------------------------------------------------- the skin's colours on mll's frame, only when they can be read
  function luminance(hex) {
    const c = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255).map((v) => (v <= .03928 ? v / 12.92 : Math.pow((v + .055) / 1.055, 2.4)));
    return .2126 * c[0] + .7152 * c[1] + .0722 * c[2];
  }
  function contrast(a, b) { const x = luminance(a), y = luminance(b); return (Math.max(x, y) + .05) / (Math.min(x, y) + .05); }
  // mll's own signal colours on the skin's panel: a set that can be read there, or no skin colours at all
  const SIGNALS = [{ "--ok": "#1a7f37", "--bad": "#b42318", "--warn": "#875a00" }, { "--ok": "#4ac26b", "--bad": "#ff7b72", "--warn": "#d29922" },
                   { "--ok": "#0a4a1c", "--bad": "#7d1208", "--warn": "#523600" }];
  function frameColours(t) {
    if (!plain(t) || !["ground", "panel", "ink", "muted", "accent", "line"].every((k) => /^#[0-9a-fA-F]{6}$/.test(t[k] || ""))) return null;
    const both = (c) => contrast(c, t.panel) >= 4.5 && contrast(c, t.ground) >= 4.5, signs = SIGNALS.find((x) => Object.values(x).every(both));
    return signs && both(t.ink) && both(t.muted) && contrast(t.accent, t.panel) >= 4.5 ? Object.assign({ "--bg": t.ground, "--panel": t.panel, "--fg": t.ink, "--muted": t.muted, "--accent": t.accent,
      "--line": t.line, "--btn-bg": t.panel, "--btn-line": t.line, "--brand-ink": t.ink, "--brand-accent": t.accent, "--hover": t.ground, "--sel": t.ground, "--warnbg": t.ground,
      "color-scheme": luminance(t.panel) < .18 ? "dark" : "light" }, signs, { "--badge-ok": signs["--ok"], "--badge-warn": signs["--warn"] }) : null;
  }

  // ---------------------------------------------------------------- consent (contributed skins), kept with the files' digest
  function store(kind) { try { return root[kind] || null; } catch (e) { return null; } }
  const get = (s, k) => { try { return s ? s.getItem(k) : null; } catch (e) { return null; } };
  const put = (s, k, v) => { try { if (s) { if (v === null) s.removeItem(k); else s.setItem(k, v); } } catch (e) { /* blocked storage: asked again next time */ } };
  function allowed(s, skin) {
    if (skin.source !== "contributed") return true;
    let d = null;
    try { d = JSON.parse(get(s, OK_KEY) || "{}"); } catch (e) { /* unreadable: ask again */ }
    return plain(d) && Object.prototype.hasOwnProperty.call(d, skin.id) && d[skin.id] === skin.digest;
  }
  function allow(s, skin) {
    let d = {};
    try { d = JSON.parse(get(s, OK_KEY) || "{}"); } catch (e) { /* start again */ }
    put(s, OK_KEY, JSON.stringify(Object.assign({}, plain(d) ? d : {}, { [skin.id]: skin.digest })));
  }
  // Chromium 152 and later keep to the frame's Connection-Allowlist; Firefox and Safari do not know it (2026-12)
  function sealed(nav) {
    const b = nav && nav.userAgentData && Array.isArray(nav.userAgentData.brands) ? nav.userAgentData.brands.find((x) => x.brand === "Chromium") : null;
    return Boolean(b) && Number(b.version) >= 152;
  }
  const READ_WORDS = { models: "the catalogue: names, addresses and file paths", table: "stored measurements of every model", model: "a model's stored profile", evidence: "its evidence",
    history: "its history", evals: "its evaluations", jobs: "its modification jobs", gates: "its gate results", modifiers: "which modifiers fit it", triage: "the triage ranking",
    stats: "the endpoint statistics", "proxy.status": "whether a proxy runs", "proxy.sessions": "the proxy's sessions", "proxy.report": "a session's totals",
    "proxy.requests": "a session's requests (times, sizes, tool names, never their text)" };
  function consentLines(skin, isSealed) {
    return {
      reads: (skin.reads || []).map((r) => READ_WORDS[r] || r),
      cannot: "It cannot see your API keys, run anything, change anything or send requests: it can only put an action in the dock, and you press Plan and Run there.",
      leak: isSealed ? "" : "This browser does not fully seal a skin off: a dishonest one could still send what it reads to someone else. Chrome or Edge 152 and later close that gap.",
    };
  }

  const pure = { READS, KINDS, readPath, proposal, place, carried, saved, bridge, trimmed, contrast, frameColours, allowed, allow, sealed, consentLines, SETTLE_MS, HASH, MARK };

  // ================================================================ the page
  const st = { skins: [], on: null, frame: null, port: null, br: null, ready: false, box: null, dock: null, act: null, changed: 0, carried: [], ctx: null, note: null, names: {}, named: null };
  const byId = (id) => st.skins.find((s) => s.id === id && !s.broken) || null;
  const known = (id) => st.ctx.ids().has(id);
  const chosen = () => { const id = M.skins.current(SCOPE); return id && id !== CLASSIC ? byId(id) : null; };

  function theme() {
    const t = document.documentElement.getAttribute("data-theme");
    return t || (root.matchMedia && root.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  }
  function busy() {
    const cs = M.consoleState ? M.consoleState() : null, id = cs && cs.running, e = id && cs.entries.find((x) => x.jobId === id);
    return Boolean(id) && !(e && /^mll proxy run\b/.test(e.cmdline || ""));
  }
  function state() {
    let kept = null;
    try { kept = JSON.parse(get(store("localStorage"), SAVE_KEY + st.on.id) || "null"); } catch (e) { /* unreadable: nothing kept */ }
    return { id: st.on.id, theme: theme(), carried: st.carried.slice(), saved: kept, busy: busy(), planFirst: true, version: st.ctx.version() };
  }
  function tell() { if (st.br && st.on) st.br.send({ t: "state", state: state() }); }

  // ---------------------------------------------------------------- the frame
  function close() {
    if (st.br) st.br.close();
    if (st.port) st.port.close();
    if (st.box) M.clear(st.box);
    put(store("sessionStorage"), MARK, null);
    drop();
    Object.assign(st, { on: null, frame: null, port: null, br: null, ready: false });
  }
  function fall(why) {                            // every failure is Classic, with the reason and a way back
    const s = st.on;
    close();
    M.skins.choose(CLASSIC, SCOPE);
    note(why, s);
    if (location.hash === HASH) location.replace("#/models");
  }
  function open(skin) {
    if (st.on && st.on.id === skin.id && st.on.digest === skin.digest) return;
    close();
    st.on = skin; st.began = performance.now();
    note("");
    const el = M.el;
    M.clear(st.box);
    const cover = el("div", { class: "skin-cover", role: "status" }, el("p", { text: "Opening " + skin.name + "…" }),
      el("button", { type: "button", text: "Use Classic instead", onclick: () => fall("") }));
    const f = document.createElement("iframe");
    f.setAttribute("sandbox", "allow-scripts");
    f.setAttribute("title", skin.name + " (skin)");
    f.setAttribute("referrerpolicy", "no-referrer");
    f.className = "skin-frame";
    let loads = 0;
    f.addEventListener("load", () => {
      if (st.frame !== f) return;
      if (++loads > 1) { fall(skin.name + " tried to leave its own page, so mll closed it."); return; }
      const ch = new MessageChannel();
      st.port = ch.port1;
      st.br = bridge(skin, (m) => ch.port1.postMessage(m), {
        api: M.api, known, triage, shown: () => st.on === skin && document.body.classList.contains("skin-view"),
        // a press in the frame counts for this page too; one on mll's own page leaves the frame without the focus
        pressed: () => st.ready && document.activeElement === f && (!navigator.userActivation || navigator.userActivation.isActive),
        propose, carry: setCarried,
        open: (hash) => { location.hash = hash; },
        save: (text) => put(store("localStorage"), SAVE_KEY + skin.id, text),
        ready: () => { if (st.ready) return; st.ready = true; cover.remove(); if (document.activeElement === document.body) st.frame.focus({ preventScroll: true }); put(store("sessionStorage"), MARK, null); },
        failed: (why) => { if (st.ready) return; if (root.console) root.console.error("skin " + skin.id + ": " + why); fall(skin.name + " did not start. Its error is in the browser's console."); },
        key: (k) => { if (k === "t" && M.toggleTheme) M.toggleTheme(); else if (k === "p" && M.togglePalette) M.togglePalette(); },
      });
      ch.port1.onmessage = (ev) => st.br && st.br.got(ev.data);
      f.contentWindow.postMessage({ t: "mll-skin", state: state() }, "*", [ch.port2]);    // "*": the frame has no origin to name
    });
    st.frame = f;
    put(store("sessionStorage"), MARK, skin.id);
    f.src = skin.url;
    st.box.append(f, cover);
    colours(skin);
    learnNames();
  }
  function colours(skin) {
    const c = skin && document.body.classList.contains("skin-view") ? frameColours(skin.theme) : null;
    for (const node of [M.$("top"), M.$("skin-view"), M.$("console")]) {
      if (!node) continue;
      for (const k of Object.keys(frameColours({ ground: "#ffffff", panel: "#ffffff", ink: "#000000", muted: "#000000", accent: "#000000", line: "#000000" }))) {
        if (c) node.style.setProperty(k, c[k]); else node.style.removeProperty(k);
      }
      if (c) { node.style.setProperty("background", c[node.id === "skin-view" ? "--bg" : "--panel"]); node.style.setProperty("color", c["--fg"]); }
      else { node.style.removeProperty("background"); node.style.removeProperty("color"); }
    }
  }

  async function triage() {
    const s = await M.slotStart(M, "triage", false, () => {});
    if (s && s.status && s.status !== 200) throw new Refused(M.show(s.data && s.data.error, 200) || "the triage did not run");
    const g = await M.pollTriage(M.api, () => Boolean(st.on), () => {});
    if (!g || g.status !== 200 || !g.data || !g.data.summary) throw new Refused(M.show(g && g.data && g.data.error, 200) || "the triage did not run");
    return M.triageDocument(M.api, g.data.summary);
  }

  // ---------------------------------------------------------------- the dock
  function setCarried(ids) { st.carried = ids; paintCarried(); tell(); return ids; }
  function nameOf(id) {
    const m = st.ctx.row(id);
    return m ? M.nameText(M.displayName(Object.assign({}, m, { name: [st.names[id], m.name, m.kind === "file" ? String(m.location || "").replace(/\/+$/, "").split("/").pop() : ""].find(Boolean) }), id), 34) : id;
  }
  // the catalogue's rows have no listed model id: read once per catalogue version, so the dock can say what an ID is
  async function learnNames() {
    const v = st.ctx.version();
    if (!st.on || st.named === v) return;
    st.named = v;
    const r = await M.api("GET", "/api/skin-table?fields=target.model");
    if (r.status !== 200) return;
    st.names = Object.fromEntries(Object.entries(r.data.rows).map(([id, x]) => [id, x[0]]));
    paintCarried();
  }
  function paintCarried() {
    const el = M.el, box = M.$("skin-carried");
    if (!box) return;
    M.clear(box);
    if (!st.carried.length) { box.append(el("span", { class: "muted small", text: "Nothing carried" })); return; }
    box.append(el("span", { class: "muted small", text: "Carrying" }), ...st.carried.map((id) => el("span", { class: "skin-chip" },
      el("a", { href: M.modelHash(id, "overview"), text: nameOf(id), title: id + ": open in Classic" }),
      el("button", { type: "button", "aria-label": "Stop carrying " + nameOf(id), title: "Stop carrying", text: "×", onclick: () => setCarried(st.carried.filter((x) => x !== id)) }))));
    if (st.carried.length === 2) box.append(el("a", { class: "small", href: M.compareHash(st.carried[0], st.carried[1]), text: "Compare in Classic" }));
  }
  function drop() {                              // the waiting action goes; its token with it
    const a = st.act;
    st.act = null;
    if (a && a.flow) a.flow.stale();
    const box = M.$("skin-act"), detail = M.$("skin-detail");
    if (box) M.clear(box).append(M.el("span", { class: "muted small", text: "Nothing is waiting. What you choose in the skin shows up here before anything runs." }));
    if (detail) { M.clear(detail); detail.hidden = true; M.clear(M.$("skin-acks")); }
  }
  // what an action is about, in full: the name, where it runs and its ID; "its parent" only when it is
  function subject(p) {
    const who = (id) => { const m = st.ctx.row(id); return nameOf(id) + (m && m.kind === "endpoint" ? " at " + hostOf(m) : "") + " (" + id + ")"; };
    if (p.kind === "probe") return { title: p.title + ": " + who(p.id), command: "mll probe " + word(M.show(st.ctx.row(p.id).location, 200)) };
    if (p.kind === "compare") { const kid = st.ctx.row(p.child); return { title: (kid.parent_model_id === p.parent ? "Compare with its parent: " : "Compare two models: ") + who(p.child) + " and " + who(p.parent), command: p.command }; }
    return { title: p.title + (p.id ? ": " + who(p.id) : p.endpoint ? ": " + p.endpoint : ""), command: p.command };
  }
  function hostOf(m) { try { return new URL(m.location).host; } catch (e) { return "an unknown host"; } }
  const running = (a) => Boolean(a && a.flow && (a.flow.f.job || a.flow.f.pending));

  async function propose(p) {                    // sends nothing: the first press is a person's
    if (running(st.act)) no("an action is running: wait for it or stop it in the dock");
    const s = await M.api("GET", "/api/status");
    if (s.status === 200 && s.data.run && s.data.run.state === "running" && !p.kind.startsWith("proxy.")) no("mll is busy with another run");
    if (!st.on) return null;
    if (running(st.act)) no("an action is running: wait for it or stop it in the dock");       // Run may have been pressed meanwhile
    drop();
    const el = M.el, box = M.clear(M.$("skin-act")), detail = M.clear(M.$("skin-detail")), a = { p, flow: null };
    const btn = el("span", { class: "skin-press" }), on = subject(p);
    st.act = a; st.changed = performance.now();
    box.append(el("span", { class: "skin-what" }, el("strong", { text: on.title, title: on.title }),
      on.command ? el("code", { text: M.show(on.command, 600), title: M.show(on.command, 2000) }) : null), btn,
      el("button", { type: "button", class: "small-btn skin-drop", text: "Clear", title: "Take this action out of the dock", onclick: () => { if (!running(st.act)) drop(); } }));
    a.flow = ACTIONS[p.kind](p, btn, detail);
    M.clear(M.$("skin-acks")).append(...btn.querySelectorAll(".step-acks, .step-typed"));      // warnings to tick stand above the bar, whose height is fixed
    const title = box.querySelector(".skin-what strong");
    if (title.scrollWidth > title.clientWidth) M.$("skin-acks").prepend(el("p", { text: on.title }));      // cut in the bar: whole above it
    return { waiting: true };
  }
  function finish(p, d, extra) {
    if (st.ctx.reload) st.ctx.reload();
    const ok = Boolean(d && d.exit === 0 && !d.stopped);
    if (st.br) st.br.send({ t: "done", done: Object.assign({ kind: p.kind, id: p.id || p.child || null, ok, text: d ? M.show(d.meaning, 200) : "" }, extra || {}) });
  }
  const say = (box, cls, text) => { box.hidden = false; box.append(M.el("p", { class: cls, text: M.show(text, 600) })); };

  function request(path, values) {
    return (p, btn, detail) => M.stepButton.plan(btn, { path, values: () => values(p), name: p.title, canSkip: false, inline: { detail }, onDone: (d) => finish(p, d) }).flow;
  }
  const ACTIONS = {
    drift: request(["drift"], (p) => ({ pid: p.id })),
    compare: request(["compare"], (p) => ({ child: p.child, parent: p.parent })),
    probe: (p, btn, detail) => {
      let vals = null;                           // the stored address, read by mll: a skin names a model, never a URL
      const c = M.stepButton.plan(btn, { path: ["probe"], values: () => vals, name: p.title, canSkip: false, inline: { detail }, onDone: (d) => finish(p, d) });
      c.btn.disabled = true;
      M.ctxMenu.valuesFor(st.ctx.row(p.id), ["probe"], M.ctxMenu.ACTIONS.find((x) => x[1][0] === "probe")[2]).then((v) => {
        vals = v;
        c.paint();
        if (!v) say(detail, "bad", "This model has no stored address to probe.");
      });
      return c.flow;
    },
    modify: (p, btn, detail) => {
      const clear = () => { M.clear(detail); detail.hidden = true; };
      const c = M.stepButton.local(btn, {
        name: p.title, onStale: clear,
        labels: { first: "Dry run", busy: "Dry run…", run: "Apply to a copy", running: "Applying…", again: "Dry run again" },
        first: async (ctl) => {
          clear();
          const s = await M.api("POST", "/api/modify/dry-run", { model_id: p.id, modifier: p.modifier, params: p.params });
          if (s.status !== 200) { say(detail, "bad", "Refused: " + M.show(s.data.error, 500)); return null; }
          ctl.job(s.data.job);
          const d = await M.watchJob(s.data.job, s.data.cmdline, "Dry run", { quiet: true });
          if (!d) return null;
          if (d.result) { detail.hidden = false; detail.append(M.renderPlan(M.el, d.result)); }
          if (d.apply_refused) say(detail, "warn", d.apply_refused);
          if (d.error) say(detail, "bad", d.error);
          return d.token || null;
        },
        second: async (t, ctl) => {
          const s = await M.api("POST", "/api/modify/apply", { token: t });
          if (s.status !== 200) { say(detail, "bad", "Refused: " + M.show(s.data.error, 500)); return; }
          ctl.job(s.data.job);
          const d = await M.watchJob(s.data.job, s.data.cmdline, "Apply", { quiet: true });
          clear();
          const child = d && M.isModelId(d.child_model_id) ? d.child_model_id : null;
          say(detail, child ? "ok" : "bad", child ? "Done: the changed copy is " + child + ". The original is untouched." : (d && d.error) || "The run was lost: see the log.");
          finish(p, d, { child });
        },
      });
      return c.flow;
    },
    "proxy.start": (p, btn, detail) => {
      const clear = () => { M.clear(detail); detail.hidden = true; };
      return M.stepButton.local(btn, {
        name: p.title, onStale: clear, labels: { first: "Preview", busy: "Preview…", run: "Start the proxy", running: "Starting…", again: "Preview again" },
        first: async () => {
          clear();
          const r = await M.api("POST", "/api/proxy/start", Object.assign({ upstream: p.endpoint }, p.session ? { session: p.session } : {}));
          if (r.status !== 200) { say(detail, "bad", "Refused: " + M.show(r.data.error, 500)); return null; }
          say(detail, "mono", r.data.cmdline); say(detail, "warn", r.data.warning); say(detail, "muted", r.data.base_url_rule);
          return r.data.token || null;
        },
        second: async (t) => {
          const r = await M.api("POST", "/api/proxy/confirm", { token: t });
          clear();
          const run = r.status === 200 ? r.data.run : null, up = Boolean(run && run.state === "running");
          say(detail, up ? "ok" : "bad", up ? "Running at " + M.show(run.base_url, 200) + ". Give this address to the agent; it keeps its own key." : "Not started: " + M.show((run && run.error) || r.data.error, 500));
          if (up) M.watchJob(r.data.job, r.data.cmdline, "mll proxy run", { quiet: true });
          finish(p, { exit: up ? 0 : 1 }, { session: run && run.session });
        },
      }).flow;
    },
    "proxy.stop": (p, btn, detail) => {
      const b = M.el("button", { type: "button", class: "primary", text: "Stop the proxy", onclick: async () => {
        b.disabled = true;
        const r = await M.api("POST", "/api/proxy/stop", {});
        say(detail, r.status === 200 ? "ok" : "bad", r.status === 200 ? (r.data.stopping ? "Stopping; its sessions are kept." : "No proxy started here is running.") : r.data.error);
        finish(p, { exit: r.status === 200 ? 0 : 1 });
      } });
      btn.append(b);
      return null;
    },
  };

  function build() {
    const el = M.el;
    st.box = el("div", { class: "skin-stage" });
    st.dock = el("section", { class: "skin-dock", "aria-label": "mll: what is carried and what runs" },
      el("div", { id: "skin-detail", class: "skin-detail", hidden: true }), el("div", { id: "skin-acks", class: "skin-acks" }),
      el("div", { class: "skin-bar" }, el("div", { id: "skin-carried", class: "skin-carried" }), el("div", { id: "skin-act", class: "skin-act" }),
        el("button", { type: "button", class: "small-btn", id: "skin-log", text: "Log", title: "Show or hide the console (Esc)", onclick: () => M.toggleConsole() })));
    // the button takes no press for a moment after its content changed, so a skin cannot swap the action under a click
    const guard = (ev) => { if (ev.target.closest(".skin-press") && !ev.target.closest('[data-action="stop"]') && ev.timeStamp - st.changed < SETTLE_MS) { ev.preventDefault(); ev.stopImmediatePropagation(); } };
    for (const k of ["click", "keydown"]) st.dock.addEventListener(k, guard, true);
    M.$("layout").append(el("section", { id: "skin-view", "aria-label": "skin" }, st.box, st.dock));
    const moved = () => { st.changed = performance.now(); }, act = M.$("skin-act");
    if (root.ResizeObserver) for (const x of [st.dock.querySelector(".skin-bar"), act]) new ResizeObserver(moved).observe(x);
const doing = () => Array.from(act.querySelectorAll("[data-action]"), (x) => x.getAttribute("data-action")).join();
    let was = "";                                  // Plan became Run: the next press must be a new one
    new MutationObserver(() => { if (doing() !== was) { was = doing(); moved(); } }).observe(act, { subtree: true, childList: true, attributes: true, attributeFilter: ["data-action"] });
    paintCarried();
    drop();
  }

  // ---------------------------------------------------------------- a line under the header, with a way back
  function note(text, skin) {
    if (st.note) st.note.remove();
    st.note = null;
    if (!text) return;
    st.note = M.el("p", { class: "skin-note", role: "status" }, M.show(text, 400) + " ",
      skin ? M.el("button", { type: "button", class: "small-btn", text: "Try " + skin.name + " again", onclick: () => { note(""); choose(skin.id); } }) : null,
      M.el("button", { type: "button", class: "small-btn", text: "Dismiss", onclick: () => note("") }));
    M.$("top").after(st.note);
  }
  function askConsent(skin) {
    return new Promise((done) => {
      const el = M.el, say_ = consentLines(skin, sealed(root.navigator)), was = document.activeElement;
      const end = (yes) => { d.close(); d.remove(); if (was && was.isConnected) was.focus(); done(yes); };
      const d = el("dialog", { class: "skin-ask", "aria-label": "Use " + skin.name + "?" },
        el("h2", { text: "Use " + M.show(skin.name, 40) + "?" }),
        el("p", { text: "Written by " + M.show(skin.author, 80) + ", version " + M.show(skin.version, 20) + ". It did not come with mll, and mll has not checked what it draws." }),
        say_.reads.length ? [el("p", { text: "It will read:" }), el("ul", {}, say_.reads.map((x) => el("li", { text: x })))] : null,
        el("p", { text: say_.cannot }), say_.leak ? el("p", { class: "warn", text: say_.leak }) : null,
        el("p", { class: "muted small", text: "Never type an API key into a skin. mll asks again when its files change." }),
        el("div", { class: "actions" }, el("button", { type: "button", class: "primary", text: "Use this skin", onclick: () => end(true) }), el("button", { type: "button", text: "Cancel", onclick: () => end(false) })));
      d.addEventListener("cancel", (ev) => { ev.preventDefault(); end(false); });
      document.body.append(d);
      d.showModal();
    });
  }

  // choose a skin (from the settings, the header's picker or a note): consent first, then its view; Classic closes it
  function before(id, scope) {                     // the registry asks this first: "" to go on, or why not
    if (scope !== SCOPE || id === CLASSIC) return "";
    const s = byId(id);
    if (!s) return "This skin cannot be used.";
    if (allowed(store("localStorage"), s)) return "";
    return askConsent(s).then((yes) => { if (yes) allow(store("localStorage"), s); return yes ? "" : s.name + " was not chosen."; });
  }
  async function choose(id) { return M.skins.choose(id, SCOPE); }
  function onChoice() {
    const s = chosen();
    paintPicker();
    if (!s) { if (st.on) close(); if (location.hash === HASH) location.hash = "#/models"; return; }
    if (location.hash === HASH) show_(); else location.hash = HASH;
  }
  function paintPicker() {
    const el = M.el, s = chosen(), nav = M.$("nav-skin"), pick = M.$("skin-pick");
    if (!nav || !pick) return;
    const here = document.body.classList.contains("skin-view");      // on the skin: the picker; on a Classic page: the way back to it
    nav.hidden = !s || here; pick.hidden = !s || !here;
    nav.textContent = s ? s.name : "";
    M.clear(pick).append(el("option", { value: CLASSIC, text: "Classic" }), ...st.skins.filter((x) => !x.broken).map((x) => el("option", { value: x.id, text: x.name + (x.source === "contributed" ? " (by " + x.author + ")" : "") })));
    pick.value = s ? s.id : CLASSIC;
  }

  // ---------------------------------------------------------------- the view (#/skin) and start-up
  function show_() {
    const s = chosen();
    if (!s) { location.replace("#/models"); return false; }
    if (!allowed(store("localStorage"), s)) {      // its files changed while this tab was open
      M.skins.choose(CLASSIC, SCOPE);
      note(s.name + " has changed since you allowed it, so this is Classic.", s);
      if (location.hash === HASH) location.replace("#/models");
      return false;
    }
    document.body.classList.add("skin-view");
    open(s);
    colours(s);
    paintPicker();
    return true;
  }
  function hide() { document.body.classList.remove("skin-view"); if (st.ctx) { colours(null); paintPicker(); } }
  function home() { return chosen() ? HASH : null; }
  function catalogueChanged() { if (!st.ctx) return; st.carried = st.carried.filter(known); paintCarried(); learnNames(); tell(); }

  async function init(ctx) {                      // ctx: {ids(), row(id), version(), reload()}
    st.ctx = ctx;
    build();
    const nav = M.el("a", { id: "nav-skin", href: HASH, hidden: true }), models = M.$("nav-models");
    if (models) models.before(nav);
    const pick = M.el("select", { id: "skin-pick", class: "skin-pick", "aria-label": "Skin", title: "The skin of the whole app", hidden: true });
    pick.addEventListener("change", async () => { await choose(pick.value); paintPicker(); });
    const views = M.$("models-switch");
    if (views) views.before(pick);
    const asked = new URLSearchParams(location.search).get("skin") === CLASSIC;
    const want = get(M.skins.storage(), M.skins.KEYS[SCOPE]), ses = store("sessionStorage"), mark = get(ses, MARK);
    put(ses, MARK, null);
    const r = await M.api("GET", "/api/skins");
    st.skins = r.status === 200 && Array.isArray(r.data.skins) ? r.data.skins : [];
    st.folder = r.status === 200 ? r.data.folder : "";
    st.skins.forEach((s, i) => {                   // one the registry does not take is a broken one: said, never dropped
      const row = (x) => M.skins.register(Object.assign({ scope: SCOPE, id: s.id, label: s.name, title: (s.description || "").replace(/\.$/, ""), author: s.author, source: s.source, broken: s.broken }, x));
      if (row({})) return;
      s.broken = s.broken || "its ID or name is taken";
      row({ id: "unusable-" + i, label: M.show(s.id, 34), title: "", author: "", broken: M.show(s.broken, 180).replace(/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/gu, " ") });
    });
    M.skins.onBeforeChoose(before);
    M.skins.onChoose((id, scope) => { if (scope === SCOPE) onChoice(); });
    if (M.onConsoleChange) M.onConsoleChange(tell);
    new MutationObserver(tell).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    root.addEventListener("pagehide", () => { if (!st.on || st.ready || performance.now() - st.began < STUCK_MS) put(ses, MARK, null); });    // a quick reload is not a broken skin
    const s = byId(want);
    if (want && want !== CLASSIC) {
      const label = s ? s.name : M.show(want, 40);
      if (asked) M.skins.choose(CLASSIC, SCOPE);
      else if (!s) { const bad = st.skins.find((x) => x.id === want); M.skins.choose(CLASSIC, SCOPE); note("The skin " + label + (bad ? " cannot be used: " + bad.broken : " is not here any more") + ". This is Classic."); }
      else if (mark === s.id) { M.skins.choose(CLASSIC, SCOPE); note(label + " did not finish opening last time, so this is Classic.", s); }
      else if (!allowed(store("localStorage"), s)) { M.skins.choose(CLASSIC, SCOPE); note(label + " has changed since you allowed it, so this is Classic.", s); }
    }
    paintPicker();
  }

  M.skinHost = Object.assign(pure, { init, before, choose, show: show_, hide, home, catalogueChanged, close, state: st });
  if (typeof module !== "undefined") module.exports = M.skinHost;
})(typeof window !== "undefined" ? window : globalThis);
