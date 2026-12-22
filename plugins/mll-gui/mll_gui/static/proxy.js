// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.20.0 (plan): the Proxy view (#/proxy; 0.29.0: Monitor → Proxy, #/monitor/proxy), shown only when
// mll-proxy is loaded. Reads: GET /api/proxy/status, /api/proxy/sessions, /api/proxy/report?session=S and the live
// long-poll /api/proxy/requests?session=S&after=N&wait=25 (re-issued when one returns, as free.js does; never a timer).
// Start: POST /api/proxy/start (a preview and a token; nothing starts) → /api/proxy/confirm; Stop: /api/proxy/stop.
// Remove: /api/proxy/remove/dry-run → the typed count → /api/proxy/remove/confirm. Elements only through el()/textContent.
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};
  const LIVE_CAP = 500;
  const BASE_RE = /^http:\/\/127\.0\.0\.1:[0-9]{1,5}(\/v1)?$/;
  const NOT_LIVE = "Live updates only for a proxy started here; Refresh to re-read.";

  // ---------------------------------------------------------------- DOM-free helpers
  // the Proxy view (nav item, palette entry) exists only when the command tree has mll-proxy's commands
  function proxyLoaded(groups) {
    return (groups || []).some((g) => (g.commands || []).some((c) => c && Array.isArray(c.path) && c.path[0] === "proxy"));
  }

  // live rows: deduplicated by id (a newer copy wins), newest first, at most `cap`
  function mergeLive(rows, fresh, cap) {
    const by = new Map();
    for (const r of rows || []) if (r && Number.isFinite(r.id)) by.set(r.id, r);
    for (const r of fresh || []) if (r && Number.isFinite(r.id)) by.set(r.id, r);
    return Array.from(by.values()).sort((a, b) => b.id - a.id).slice(0, cap || LIVE_CAP);
  }

  function newestId(rows, after) {
    return (rows || []).reduce((m, r) => (r && Number.isFinite(r.id) && r.id > m ? r.id : m), Number(after) || 0);
  }

  // the lines to give an agent: the base URL the proxy printed, never a key
  function envLines(base, style) {
    if (typeof base !== "string" || !BASE_RE.test(base)) return [];
    if (style === "anthropic") return base.endsWith("/v1") ? [] : ["ANTHROPIC_BASE_URL=" + base];
    if (style === "openai") return base.endsWith("/v1") ? ["OPENAI_BASE_URL=" + base] : [];
    return [];
  }

  function startBody(f) {
    const v = (x) => String(x === null || x === undefined ? "" : x).trim();
    return { upstream: v(f.upstream), style: v(f.style) || null, port: v(f.port) === "" ? 0 : v(f.port),
             session: v(f.session) || null };
  }

  // 0.20.1 (owner): the tick box column had no header; it only marks sessions for "Remove selected…"
  const SESSION_COLUMNS = ["Remove", "Session", "Style", "Requests", "Started", "Ended", "Upstream"];
  const TICK_HINT = "Tick sessions in the Remove column, then Remove selected… (a dry run first; nothing is removed until you type the count).";

  // 0.20.2 (owner): a select-all box in the Remove header, over the sessions listed now
  function tickState(ids, checked) {
    const n = ids.filter((id) => checked.has(id)).length;
    return { checked: ids.length > 0 && n === ids.length, indeterminate: n > 0 && n < ids.length };
  }
  function toggleAll(ids, checked, on) {
    const out = new Set(checked);
    for (const id of ids) { if (on) out.add(id); else out.delete(id); }
    return out;
  }
  // 0.20.2 (owner): newest start first, by instant (unreadable or missing times last), then by name
  function sortSessions(list) {
    const t = (x) => { const v = Date.parse(x && x.started_at); return Number.isFinite(v) ? v : -Infinity; };
    return list.slice().sort((a, b) => (t(b) - t(a)) || (String(a.id) < String(b.id) ? -1 : String(a.id) > String(b.id) ? 1 : 0));
  }
  // what the headers sort by (sorttable.js), in the tables' order; an open session has no end, so it goes last
  const SESSION_SORT = [null, (s) => s.id, (s) => s.style, { desc: true, get: (s) => s.requests }, { desc: true, get: (s) => s.started_at },
                        { desc: true, get: (s) => s.ended_at }, (s) => s.upstream];
  const tokensOf = (r) => [r.input_tokens, r.output_tokens].reduce((n, x) => (Number.isFinite(x) ? (n || 0) + x : n), null);
  const LIVE_SORT = [{ desc: true, get: (r) => r.ts }, (r) => liveCells(r)[1].trim(), (r) => r.path, (r) => liveCells(r)[3],
                     { desc: true, get: tokensOf }, { desc: true, get: (r) => r.ms }, (r) => liveCells(r)[6]];
  function listedOnly(ids, checked) { return new Set(ids.filter((id) => checked.has(id))); }

  function removeBody(selected, all, force) {
    return all ? { all: true, force: Boolean(force) } : { sessions: Array.from(selected || []), force: Boolean(force) };
  }

  function num(v) { return v === null || v === undefined ? "" : String(v); }

  // one live row as table cells: time, status/outcome, path, model → reply model, tokens, ms, tools (↻ = a repeat)
  function liveCells(r) {
    const t = String(r.ts || "");
    const model = r.reply_model && r.reply_model !== r.model ? num(r.model) + " → " + r.reply_model : num(r.model);
    const tok = [r.input_tokens, r.output_tokens].some((x) => x !== null && x !== undefined)
      ? num(r.input_tokens) + " / " + num(r.output_tokens) + (r.cache_read_tokens ? " (cache " + r.cache_read_tokens + ")" : "") : "";
    const tools = (r.tools || []).map((x) => String(x.name) + (x.repeat ? " ↻" : "")).join(", ");
    return [t.length >= 19 ? t.slice(11, 19) : t, num(r.status) + " " + num(r.outcome), num(r.path), model, tok,
            r.ms === null || r.ms === undefined ? "" : String(Math.round(r.ms)), tools];
  }

  // the report's summary as [label, value] rows (evidence, never a verdict)
  function reportRows(rep) {
    const q = rep.requests || {}, t = rep.tokens || {}, tm = rep.timing_ms || {}, tc = rep.tool_calls || {};
    const lp = rep.loops || {}, c = rep.cost || {}, nu = rep.usage_not_reported || {};
    const share = typeof t.cache_hit_share === "number" ? (t.cache_hit_share * 100).toFixed(1) + "%" : "n/a";
    const rows = [["Upstream", num(rep.style) + " → " + num(rep.upstream)],
      ["Started / ended", num(rep.started_at) + " / " + (rep.ended_at || "(open)")],
      ["Requests", num(q.total) + " (" + num(q.ok) + " ok, " + num(q.errors) + " errors, " + num(q.refused) + " refused; " + num(q.streamed) + " streamed)"],
      ["Tokens", "input " + num(t.input_tokens) + ", output " + num(t.output_tokens) + ", cache read " + num(t.cache_read_tokens) + ", cache write " + num(t.cache_write_tokens) + "; cache-hit share " + share],
      ["Timing", "wall " + num(tm.wall_s) + " s; per request median " + num(tm.request_median) + " ms, p90 " + num(tm.request_p90) + " ms, first byte median " + num(tm.first_byte_median) + " ms"],
      ["Tool calls", num(tc.total) + " (" + num(tc.repeats) + " repeats of an earlier name and arguments)"],
      ["Loop spans", num(lp.count) + " (" + num(lp.requests) + " requests, " + num(lp.ms) + " ms)"],
      ["Cost", c.usd !== null && c.usd !== undefined ? "$" + Number(c.usd).toFixed(6) + (c.note ? " (" + c.note + ")" : "") : num(c.note)]];
    if (nu.count) rows.push(["Usage not reported", num(nu.count) + " request(s)"]);
    if (rep.reply_model_changed) rows.push(["Reply model", "changed during the session (evidence, not a verdict)"]);
    if (rep.bad_session_headers) rows.push(["Ignored X-MLL-Session values", num(rep.bad_session_headers)]);
    return rows;
  }

  function countRows(d) { return Object.entries(d || {}).map(([k, v]) => [k, String(v)]); }

  // ---------------------------------------------------------------- the page
  const ps = { status: null, sortS: { by: null }, sortL: { by: null }, sessions: [], sel: null, tab: "report", live: [], last: 0, paused: false, gen: 0,
               checked: new Set(), force: false, preview: null, dry: null, watching: null };

  function setMsg(id, text, cls) { const n = M.$(id); if (n) { n.textContent = text || ""; n.className = "status" + (cls ? " " + cls : ""); } }
  function copyBtn(text, label) {
    return M.el("button", { type: "button", class: "small-btn", text: label || "Copy",
                            onclick: (ev) => { if (navigator.clipboard) navigator.clipboard.writeText(String(text)).then(() => { ev.target.textContent = "Copied"; }); } });
  }
  function kvTable(rows) {
    return M.el("table", { class: "kv" }, rows.map(([k, v]) => M.el("tr", {}, M.el("th", { text: k }), M.el("td", { text: M.show(v, 400) }))));
  }

  async function loadStatus() {
    const r = await M.api("GET", "/api/proxy/status");
    ps.status = r.status === 200 ? r.data : { available: false, reason: (r.data && r.data.error) || "unreadable" };
    return ps.status;
  }

  function paintTop() {
    const box = M.$("px-top");
    if (!box) return;
    const el = M.el, s = ps.status || {}, run = s.run;
    M.clear(box);
    if (run && run.state === "running") {
      const env = envLines(run.base_url, run.style);
      box.append(el("div", { class: "panel" },
        el("h3", { text: "Proxy running here" }),
        el("p", {}, "Base URL: ", el("code", { text: M.show(run.base_url || "(not printed yet)", 200) }), " ",
           run.base_url ? copyBtn(run.base_url) : null),
        env.length ? el("p", {}, "For the agent: ", el("code", { text: env.join("\n") }), " ", copyBtn(env.join("\n"))) : null,
        el("p", { class: "muted small", text: "Upstream " + M.show(run.upstream, 200) + " · session " + M.show(run.session, 40) +
                                               " · sessions served: " + (run.served || []).join(", ") }),
        el("p", { class: "warn small", text: M.show(s.warning, 600) }),
        el("div", { class: "actions" }, el("button", { type: "button", class: "danger", text: "Stop", onclick: doStop }))));
      return;
    }
    if (run && run.state === "failed") box.append(el("p", { class: "bad", text: "The proxy did not run: " + M.show(run.error, 600) }));
    else if (run) box.append(el("p", { class: "muted", text: "The last proxy started here ended (" + M.show(run.meaning, 80) + ")." }));
    const f = (id, label, input) => el("div", { class: "field" }, el("label", { for: id, text: label }), input);
    box.append(el("div", { class: "panel" }, el("h3", { text: "Start a proxy" }),
      f("px-upstream", "Upstream (a known endpoint name or an https URL; plain http only on loopback) *",
        el("input", { type: "text", id: "px-upstream", list: "px-endpoints", autocomplete: "off", maxlength: "4096" })),
      f("px-style", "API style (required for a URL)", el("select", { id: "px-style" },
        el("option", { value: "", text: "the endpoint's" }), el("option", { value: "openai", text: "openai" }),
        el("option", { value: "anthropic", text: "anthropic" }))),
      f("px-port", "Port on 127.0.0.1 (0 = a free one)", el("input", { type: "number", id: "px-port", min: "0", max: "65535", value: "0" })),
      f("px-session", "Session name (optional; a request's X-MLL-Session header overrides it)",
        el("input", { type: "text", id: "px-session", maxlength: "40", autocomplete: "off" })),
      el("div", { class: "actions", id: "px-start-acts" }),
      el("div", { id: "px-preview" }), el("p", { id: "px-start-msg", class: "status", "aria-live": "polite" })));
    // 0.26.1 (review M1): one button, always two steps: Preview → (what runs, the warning) → Start the proxy; a
    // change in the form drops the preview and its token
    const form = M.$("px-start-acts").parentNode;
    M.stepButton.local(M.$("px-start-acts"), {
      name: "Start a proxy", watch: [form], onStale: () => { ps.preview = null; const b = M.$("px-preview"); if (b) M.clear(b); },
      labels: { first: "Preview", busy: "Preview…", run: "Start the proxy", running: "Starting…", again: "Preview again" },
      first: async () => (await doPreview()) || null,
      second: async () => { await doConfirm(); },
    });
  }

  function val(id) { const n = M.$(id); return n ? n.value : ""; }

  async function doPreview() {             // → the preview's token, or null
    const body = startBody({ upstream: val("px-upstream"), style: val("px-style"), port: val("px-port"), session: val("px-session") });
    const r = await M.api("POST", "/api/proxy/start", body);
    const box = M.$("px-preview");
    if (!box) return;
    M.clear(box);
    if (r.status !== 200) { setMsg("px-start-msg", "refused: " + M.show(r.data && r.data.error, 400), "bad"); return null; }
    setMsg("px-start-msg", "");
    ps.preview = r.data;
    const el = M.el;
    box.append(el("div", { class: "panel warn" },
      el("p", {}, "Runs: ", el("code", { text: M.show(r.data.cmdline, 1000) })),
      el("p", { text: M.show(r.data.warning, 600) }), el("p", { class: "muted small", text: M.show(r.data.base_url_rule, 600) }),
      r.data.running ? el("p", { class: "bad small", text: "A proxy started here is running: stop it first." }) : null));
    return r.data.token || null;
  }

  async function doConfirm() {
    const p = ps.preview;
    if (!p) return;
    ps.preview = null;
    const r = await M.api("POST", "/api/proxy/confirm", { token: p.token });
    if (r.status !== 200) { setMsg("px-start-msg", "not started: " + M.show(r.data && r.data.error, 400), "bad"); return; }
    ps.status = Object.assign({}, ps.status, { run: r.data.run });
    if (r.data.run && r.data.run.state === "running") watchRun(r.data.job, r.data.cmdline);
    paintTop();
    await loadSessions();
    if (r.data.run && r.data.run.session) select(r.data.run.session, "live");
  }

  // the proxy's output in a console entry; when it ends, the view reads its status again
  function watchRun(job, cmdline) {
    if (ps.watching === job || !M.watchJob) return;
    ps.watching = job;
    M.watchJob(job, cmdline, "mll proxy run").then(async () => {
      if (ps.watching === job) ps.watching = null;
      if (!M.$("px-top")) return;
      await loadStatus();
      paintTop();
      await loadSessions();
    });
  }

  async function doStop() {
    const r = await M.api("POST", "/api/proxy/stop", {});
    if (r.status !== 200) setMsg("px-start-msg", M.show(r.data && r.data.error), "bad");
  }

  async function loadSessions() {
    const box = M.$("px-sessions");
    if (!box) return;
    const r = await M.api("GET", "/api/proxy/sessions");
    if (!box.isConnected) return;
    M.clear(box);
    if (r.status !== 200) { box.append(M.el("p", { class: "bad", text: M.show(r.data && r.data.error) })); return; }
    ps.sessions = r.data.sessions || [];
    const el = M.el;
    const ids = ps.sessions.map((s) => s.id);
    ps.checked = listedOnly(ids, ps.checked);
    const boxes = new Map();
    const head = el("input", { type: "checkbox", "aria-label": "select all sessions for removal", title: "Select all / none",
                               onchange: (ev) => {
                                 ps.checked = toggleAll(ids, ps.checked, ev.target.checked);
                                 for (const [id, b] of boxes) b.checked = ps.checked.has(id);
                                 syncHead();
                               } });
    function syncHead() {
      const st = tickState(ids, ps.checked);
      head.checked = st.checked;
      head.indeterminate = st.indeterminate;
    }
    function rowBox(id) {
      const b = el("input", { type: "checkbox", "aria-label": "remove " + id, title: TICK_HINT, checked: ps.checked.has(id),
                              onchange: (ev) => { if (ev.target.checked) ps.checked.add(id); else ps.checked.delete(id); syncHead(); } });
      boxes.set(id, b);
      return b;
    }
    const listed = sortSessions(ps.sessions);
    const rows = listed.map((s) => el("tr", { class: s.id === ps.sel ? "sel" : "" },
      el("td", {}, rowBox(s.id)),
      el("td", {}, el("button", { type: "button", class: "small-btn", text: s.id, onclick: () => select(s.id, ps.tab) })),
      el("td", { text: M.show(s.style, 20) }), el("td", { text: num(s.requests) }), el("td", { text: M.show(s.started_at, 40) }),
      el("td", { text: s.running_here ? "running here" : (s.ended_at ? M.show(s.ended_at, 40) : "(open)") }),
      M.longCell(el, M.show(s.upstream, 200))));
    const table = ps.sessions.length
      ? [M.sortable(M.evTable(el, el("tr", {}, SESSION_COLUMNS.map((t, i) => (i ? el("th", { text: t })
                                                                     : el("th", { title: TICK_HINT }, el("label", { class: "tick-all" }, head, " " + t))))), rows),
                    listed, SESSION_SORT, { state: ps.sortS }),
         el("p", { class: "muted small", text: TICK_HINT })]
      : [el("p", { class: "muted", text: "No proxy sessions recorded." })];
    syncHead();
    box.append(el("h3", { text: "Sessions" }), ...table,
      el("div", { class: "actions" },
        el("button", { type: "button", text: "Refresh", onclick: loadSessions }),
        el("label", {}, el("input", { type: "checkbox", id: "px-force", checked: ps.force, onchange: (ev) => { ps.force = ev.target.checked; } }),
           " include open sessions"),
        el("label", {}, "Remove ", el("select", { id: "px-scope", "aria-label": "which sessions to remove" },
          el("option", { value: "ticked", text: "the ticked sessions" }), el("option", { value: "all", text: "all sessions" }))),
        el("span", { id: "px-remove-acts" })),
      el("div", { id: "px-remove" }));
    // 0.26.1 (review m2): one button, always two steps: Remove… (dry run) → type the number → Remove N sessions;
    // a change of the ticks, the scope or "include open sessions" drops the dry run
    M.stepButton.local(M.$("px-remove-acts"), {
      name: "Remove proxy sessions", watch: [box], onStale: () => { ps.dry = null; const b = M.$("px-remove"); if (b) M.clear(b); },
      labels: () => ({ first: "Remove…", busy: "Dry run…", run: "Remove " + ((ps.dry && ps.dry.count) || 0) + " session" + ((ps.dry && ps.dry.count) === 1 ? "" : "s"),
                       running: "Removing…", again: "Remove… again", cls: "danger" }),
      typedCount: () => (ps.dry && ps.dry.count) || 0,
      first: async () => dryRun(val("px-scope") === "all"),
      second: async (t, ctl, typed) => doRemove(typed),
    });
  }

  async function dryRun(all) {
    const box = M.$("px-remove");
    if (!box) return;
    M.clear(box);
    if (!all && !ps.checked.size) { box.append(M.el("p", { class: "warn small", text: "Tick sessions first (or choose all sessions)." })); return null; }
    const r = await M.api("POST", "/api/proxy/remove/dry-run", removeBody(ps.checked, all, ps.force));
    const el = M.el;
    if (r.status !== 200) { box.append(el("p", { class: "bad", text: M.show(r.data && r.data.error, 400) })); return null; }
    const d = r.data;
    ps.dry = d;
    const lines = [];
    for (const h of d.held || []) lines.push(el("li", { text: h.id + ": kept (" + h.reason + ")" }));
    for (const x of d.refused || []) lines.push(el("li", { text: x.id + ": refused (" + M.show(x.reason, 200) + ")" }));
    for (const u of d.unknown || []) lines.push(el("li", { text: u + ": unknown" }));
    box.append(el("div", { class: "panel warn" },
      el("p", { text: d.count ? "Would remove " + d.count + " session(s) with their request and tool-call rows:" : "Nothing would be removed." }),
      d.count ? el("ul", {}, (d.sessions || []).map((s) => el("li", { text: s.id + " · " + num(s.requests) + " requests · " + (s.ended_at || "(open)") }))) : null,
      lines.length ? el("ul", {}, lines) : null));
    return d.count && d.token ? d.token : null;
  }

  async function doRemove(typed) {
    const d = ps.dry;
    if (!d || !d.token) return;
    const r = await M.api("POST", "/api/proxy/remove/confirm", { token: d.token, typed });
    const box = M.$("px-remove");
    if (r.status !== 200) { if (box) box.append(M.el("p", { class: "bad", text: M.show(r.data && r.data.error, 400) })); return; }
    ps.dry = null;
    if (box) M.clear(box);
    await M.watchJob(r.data.job, r.data.cmdline, "mll proxy remove");
    ps.checked.clear();
    await loadSessions();
  }

  function select(sid, tab) {
    ps.sel = sid; ps.tab = tab || "report"; ps.live = []; ps.last = 0; ps.gen++;
    paintDetail();
    loadSessions();
  }

  function paintDetail() {
    const box = M.$("px-detail");
    if (!box) return;
    const el = M.el;
    M.clear(box);
    if (!ps.sel) { box.append(el("p", { class: "muted", text: "Pick a session to see its report or its live requests." })); return; }
    const tab = (id, label) => el("button", { type: "button", role: "tab", "aria-selected": ps.tab === id ? "true" : "false",
                                              class: ps.tab === id ? "active" : "", text: label, onclick: () => { ps.tab = id; ps.gen++; paintDetail(); } });
    box.append(el("h3", { text: "Session " + ps.sel }), el("div", { role: "tablist", class: "tabs" }, tab("report", "Report"), tab("live", "Live")),
               el("div", { id: "px-pane" }));
    if (ps.tab === "report") loadReport(ps.gen);
    else { paintLive(); liveLoop(ps.gen); }
  }

  async function loadReport(gen) {
    const box = M.$("px-pane");
    const r = await M.api("GET", "/api/proxy/report?session=" + encodeURIComponent(ps.sel));
    if (gen !== ps.gen || !box || !box.isConnected) return;
    const el = M.el;
    M.clear(box);
    if (r.status !== 200) { box.append(el("p", { class: "bad", text: M.show(r.data && r.data.error) })); return; }
    const rep = r.data.report;
    box.append(el("p", { class: "muted small", text: "Numbers from the proxy's store: evidence, not a verdict." }), kvTable(reportRows(rep)));
    const sub = (title, rows) => rows.length ? [el("h4", { text: title }), kvTable(rows)] : [];
    box.append(...sub("Reply models", countRows(rep.reply_models)), ...sub("Tool names", countRows((rep.tool_calls || {}).names)),
               ...sub("Refused", countRows((rep.requests || {}).refused_reasons)), ...sub("Parse notes", countRows(rep.parse_notes)),
               el("button", { type: "button", text: "Refresh", onclick: () => loadReport(ps.gen) }));
  }

  function paintLive(note) {
    const box = M.$("px-pane");
    if (!box) return;
    const el = M.el;
    M.clear(box);
    box.append(el("div", { class: "actions" },
      el("button", { type: "button", role: "switch", class: "switch", "aria-checked": ps.paused ? "true" : "false", text: ps.paused ? "Paused" : "Pause",
                     onclick: () => { ps.paused = !ps.paused; ps.gen++; paintLive(); if (!ps.paused) liveLoop(ps.gen); } }),
      el("button", { type: "button", text: "Refresh", onclick: () => { ps.gen++; liveLoop(ps.gen); } }),
      el("span", { class: "muted small", text: ps.live.length + " row(s) kept (newest " + LIVE_CAP + ")" })),
      note ? el("p", { class: "muted small", text: note }) : null,
      ps.live.length ? M.sortable(M.evTable(el, el("tr", {}, ["Time", "Status", "Path", "Model", "Tokens in / out", "ms", "Tools"].map((t) => el("th", { text: t }))),
                                 ps.live.map((r) => el("tr", {}, liveCells(r).map((c) => el("td", { text: M.show(c, 300) }))))),
                                  ps.live, LIVE_SORT, { state: ps.sortL })
        : el("p", { class: "muted", text: "No requests yet." }));
  }

  async function liveLoop(gen) {
    for (;;) {
      if (gen !== ps.gen || ps.paused || ps.tab !== "live" || !ps.sel || !M.$("px-pane")) return;
      const r = await M.api("GET", "/api/proxy/requests?session=" + encodeURIComponent(ps.sel) + "&after=" + ps.last + "&wait=25");
      if (gen !== ps.gen || !M.$("px-pane")) return;
      if (r.status !== 200) { paintLive("Could not read: " + M.show(r.data && r.data.error, 300)); return; }
      ps.live = mergeLive(ps.live, r.data.rows, LIVE_CAP);
      ps.last = Math.max(newestId(r.data.rows, ps.last), Number(r.data.last) || 0);
      if (!r.data.live) { paintLive(NOT_LIVE); return; }
      paintLive();
    }
  }

  // 0.42.0: short lines, not one paragraph
  const PROXY_INTRO = [["What it is", "mll-proxy, which sits between an agent and its LLM API."],
                       ["Here you can", "start one, watch its requests live and read a session's report."],
                       ["What it forwards", "the agent's requests, unchanged, with the agent's own key."],
                       ["What it keeps", "hashes and counts only."]];
  M.PROXY_INTRO = PROXY_INTRO;

  // 0.29.0: opts.nested (the Monitor view's Proxy tab) → the heading is an h3 under Monitor's h2
  async function mount(container, opts) {
    const el = M.el;
    const head = opts && opts.nested ? "h3" : "h2";
    ps.gen++;
    ps.sel = null; ps.live = []; ps.last = 0; ps.preview = null; ps.dry = null;
    M.clear(container).append(M.titleTip(el, head, "Proxy", PROXY_INTRO),
      el("datalist", { id: "px-endpoints" }), el("div", { id: "px-top" }),
      el("div", { class: "proxy-grid" }, el("div", { id: "px-sessions" }), el("div", { id: "px-detail" })));
    const s = await loadStatus();
    if (!s.available) {
      M.clear(container).append(el(head, { text: "Proxy" }), el("p", { class: "warn", text: M.show(s.reason, 400) }));
      return;
    }
    if (s.run && s.run.state === "running") watchRun(s.run.job, s.run.cmdline);
    paintTop();
    paintDetail();
    await loadSessions();
    const e = await M.api("GET", "/api/reads/endpoints");
    const dl = M.$("px-endpoints");
    if (dl && e.status === 200) for (const x of e.data.endpoints || []) dl.append(el("option", { value: x.name, label: [x.location, x.style].filter(Boolean).join("  ") }));
  }

  M.proxyView = { SESSION_COLUMNS, TICK_HINT, tickState, toggleAll, listedOnly, sortSessions, LIVE_CAP, NOT_LIVE, mount, proxyLoaded, mergeLive, newestId, envLines, startBody, removeBody, liveCells, reportRows, countRows };
  if (typeof module !== "undefined") module.exports = M.proxyView;
})(typeof window !== "undefined" ? window : globalThis);
