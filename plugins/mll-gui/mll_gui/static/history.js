// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.7.0: the console's History tab. Every command this page session planned or ran (Advanced, New,
// the shell, the Modify and Free flows), in memory only, never stored: time, route, the command line the server sent
// back (already scrubbed), outcome, duration. It is fed by core.js's api hook, so no flow has to report to it. The
// two slots come from GET /api/status, read when the tab opens and when a job starts or ends (the job's own ?wait=
// long-poll); there is no timer.
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};
  const HAS_DOM = typeof document !== "undefined";
  const HISTORY_MAX = 500;
  const OUTCOMES = ["planned", "warnings", "running", "ok", "failed", "stopped", "refused"];
  const ERRORS = new Set(["failed", "refused"]);
  const SECRET_ROW = "<refused: secret>";
  const REFUSED_INPUT = "(refused input)";
  // POST routes: what a 200 reply means (a job started, or a plan/dry run to confirm)
  const ROUTES = { "/api/run": "run", "/api/plan": "plan", "/api/confirm": "confirm", "/api/keyless": "keyless",
                   "/api/remove/dry-run": "dry run", "/api/remove/confirm": "remove", "/api/modify/dry-run": "modify dry run",
                   "/api/modify/apply": "modify apply", "/api/edit-search/run": "edit-search",
                   "/api/edit-search/apply": "edit-search apply", "/api/directions/dry-run": "directions dry run",
                   "/api/directions/confirm": "directions confirm" };

  function newHistory() { return { rows: [], seq: 0, unlinked: null, status: null }; }
  let hs = newHistory();
  function historyState() { return hs; }
  function resetHistory() { hs = newHistory(); return hs; }

  function stamp(d) { return [d.getHours(), d.getMinutes(), d.getSeconds()].map((n) => String(n).padStart(2, "0")).join(":"); }

  function historyAdd(H, row) {
    const r = Object.assign({ route: "", command: "", outcome: "planned", refusal: "", exit: null, duration: null,
                              jobId: null, entryId: null }, row || {}, { id: ++H.seq, time: stamp(new Date()) });
    if (!OUTCOMES.includes(r.outcome)) r.outcome = "planned";
    H.rows.unshift(r);
    if (H.rows.length > HISTORY_MAX) H.rows.length = HISTORY_MAX;
    H.unlinked = r.jobId ? null : r.id;
    return r;
  }

  function label(body) {
    const p = body && Array.isArray(body.path) ? body.path.filter((x) => typeof x === "string") : [];
    return p.length ? "mll " + p.join(" ") : "";
  }

  function secs(ms) { return Math.round(Number(ms) || 0) / 1000; }

  // one api call → the row it adds or updates (or null); DOM-free
  function historyFromApi(H, method, path, body, res, ms) {
    const p = String(path || "");
    const d = (res && res.data) || {};
    const ok = res && res.status === 200;
    if (method === "GET") {
      const m = /^\/api\/jobs\/([^/?]+)\?/.exec(p);
      if (!m || !ok || !d.done) return null;
      const id = decodeURIComponent(m[1]);
      const r = H.rows.find((x) => x.jobId === id);
      if (!r) return null;
      r.outcome = d.stopped ? "stopped" : (d.exit === 0 ? "ok" : "failed");
      r.exit = d.exit;
      r.duration = d.duration;
      return r;
    }
    if (method !== "POST") return null;
    if (p === "/api/shell/parse") {                  // a parsed line is recorded by the route it goes to
      if (ok) return null;
      return historyAdd(H, { route: "shell", outcome: "refused", duration: secs(ms), refusal: String(d.error || ""),
                             command: d.secret || typeof d.kept !== "string" ? SECRET_ROW : "shell: " + d.kept });
    }
    const stop = /^\/api\/jobs\/([^/]+)\/stop$/.exec(p);
    if (stop) {
      const r = H.rows.find((x) => x.jobId === decodeURIComponent(stop[1]));
      if (r && ok && d.stopping) r.refusal = "stop pressed";
      return r || null;
    }
    const route = ROUTES[p];
    if (!route) return null;
    const command = typeof d.cmdline === "string" && d.cmdline ? d.cmdline : (label(body) || route);
    if (!ok) {
      const warn = res && res.status === 409 && Array.isArray(d.warnings) && d.warnings.length && d.plan;
      return historyAdd(H, { route, command, outcome: warn ? "warnings" : "refused", duration: secs(ms),
                             refusal: warn ? (d.warnings.length === 1 ? "stopped for a warning to tick" : "stopped for warnings to tick") : String(d.error || "HTTP " + (res ? res.status : 0)) });
    }
    // 0.26.0 (review n1): a skip that ran is a plan and a run in one call
    if (typeof d.job === "string") return historyAdd(H, { route: route === "plan" && d.ran === true ? "plan + run" : route, command,
                                                          outcome: "running", jobId: d.job, duration: null });
    return historyAdd(H, { route, command, outcome: "planned", duration: secs(ms) });
  }

  function historyFilter(rows, f) {
    if (f === "errors") return rows.filter((r) => ERRORS.has(r.outcome));
    if (f === "running") return rows.filter((r) => r.outcome === "running");
    return rows.slice();
  }

  function historyCounts(rows) {
    const outcomes = {}, commands = {};
    for (const r of rows) {
      outcomes[r.outcome] = (outcomes[r.outcome] || 0) + 1;
      // 0.7.1 (B6): a shell line refused before it named a command (only parse refusals have route "shell")
      const c = r.route === "shell" && r.outcome === "refused" ? REFUSED_INPUT
        : r.command === SECRET_ROW ? SECRET_ROW : commandName(r.command);
      commands[c] = (commands[c] || 0) + 1;
    }
    return { outcomes, commands };
  }

  // "mll drift --all -- x" → "drift"; "mll free list …" → "free list" (words before the first option)
  function commandName(cmdline) {
    const w = String(cmdline || "").replace(/^shell: /, "").split(/\s+/).filter(Boolean);
    if (w[0] === "mll") w.shift();
    const out = [];
    for (const x of w) { if (x.startsWith("-") || out.length === 2) break; out.push(x); }
    if (out.length === 2 && /[^a-z-]/.test(out[1])) out.pop();
    return out.join(" ") || "(other)";
  }

  // a console entry links to the newest row: by job, else the row the call just before it added
  function historyLink(H, entry) {
    if (!entry) return null;
    let r = entry.jobId ? H.rows.find((x) => x.jobId === entry.jobId) : null;
    if (!r && H.unlinked !== null) r = H.rows.find((x) => x.id === H.unlinked);
    if (r && r.entryId === null) r.entryId = entry.id;
    if (r && r.id === H.unlinked) H.unlinked = null;
    return r || null;
  }

  // ---------------------------------------------------------------- renderers (DOM-free: `h` is el or a fake)
  function renderHistoryRow(h, r) {
    const dur = r.duration === null || r.duration === undefined ? "" : r.duration + " s";
    const badge = r.outcome === "warnings" ? "plan" : r.outcome === "planned" ? "plan" : r.outcome;
    return h("button", { type: "button", class: "hrow", "data-id": String(r.id), title: M.show(r.command, 300) },
      h("span", { class: "badge " + badge, text: r.outcome }),
      h("span", { class: "time", text: r.time }),
      h("span", { class: "hroute", text: M.show(r.route, 40) }),
      h("code", { class: "hcmd", text: M.show(r.command, 400) }),
      r.exit !== null && r.exit !== undefined ? h("span", { class: "hexit", text: "exit " + r.exit }) : null,
      dur ? h("span", { class: "hdur", text: dur }) : null,
      r.refusal ? h("span", { class: "hwhy", text: M.show(r.refusal, 300) }) : null);
  }

  // 0.7.1 (B5): the server's isoformat() (`…T10:00:00.123456+00:00`, or a Z form) as local HH:MM:SS, like the rows;
  // anything else as received (escaped and cut by the caller)
  const ISO = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?(?:Z|[+-]\d{2}:\d{2})$/;
  function slotTime(v) {
    if (typeof v !== "string" || !ISO.test(v)) return null;
    const d = new Date(v.replace(/(\.\d{3})\d+/, "$1"));
    return isNaN(d.getTime()) ? null : stamp(d);
  }

  function renderStatus(h, s) {
    const run = s && s.run, an = s && s.analysis;
    const since = run ? slotTime(run.started) || M.show(run.started, 40) : "";
    const runText = run ? M.show((run.path || []).join(" "), 120) + ": " + M.show(run.state, 20) + " (since " + since + ")" : "idle";
    const anText = an ? M.show(an.kind, 40) + ": " + M.show(an.state, 20) : "idle";
    return h("p", { class: "muted small hstatus" }, "Run slot: ", h("strong", { text: runText }), " · analysis slot: ",
             h("strong", { text: anText }));
  }

  function renderCounts(h, counts) {
    const o = Object.entries(counts.outcomes).map(([k, n]) => k + " " + n).join(" · ");
    const c = Object.entries(counts.commands).sort((a, b) => b[1] - a[1] || (a[0] < b[0] ? -1 : 1))
      .map(([k, n]) => k + " " + n).join(" · ");
    return h("div", { class: "muted small hcounts" }, h("div", { text: "outcomes: " + (o || "none") }),
             h("div", { text: M.show("commands: " + (c || "none"), 1000) }));
  }

  // ---------------------------------------------------------------- the page (no-ops without a document)
  const view = { tab: "console", filter: "all" };

  function visible() { return HAS_DOM && view.tab === "history" && M.$("history-pane"); }

  function paint() {
    if (!visible()) return;
    const pane = M.clear(M.$("history-pane"));
    const filters = M.el("div", { class: "hfilters", role: "radiogroup", "aria-label": "history filter" });
    for (const f of ["all", "errors", "running"]) {
      filters.append(M.el("button", { type: "button", role: "radio", class: "small-btn" + (view.filter === f ? " active" : ""),
                                      "aria-checked": view.filter === f ? "true" : "false", text: f,
                                      onclick: () => { view.filter = f; paint(); } }));
    }
    const rows = historyFilter(hs.rows, view.filter);
    const list = M.el("ul", { class: "hlist", "aria-label": "history rows" });
    for (const r of rows) {
      const b = renderHistoryRow(M.el, r);
      b.addEventListener("click", () => openRow(r));
      list.append(M.el("li", {}, b));
    }
    pane.append(renderStatus(M.el, hs.status), filters, renderCounts(M.el, historyCounts(hs.rows)),
                rows.length ? list : M.el("p", { class: "muted", text: "nothing yet in this page session" }));
  }

  function openRow(r) {
    const cs = M.consoleState ? M.consoleState() : null;
    if (r.entryId !== null && cs && cs.entries.some((e) => e.id === r.entryId)) {
      showTab("console");
      M.showEntry(r.entryId);
      return;
    }
    const pane = M.$("history-pane");
    if (pane) pane.prepend(M.el("p", { class: "warn small", text: "its console entry is no longer kept (the console keeps 50)" }));
  }

  async function refreshStatus() {
    const r = await M.api("GET", "/api/status");
    if (r.status === 200 && r.data && typeof r.data === "object") hs.status = r.data;
    paint();
  }

  function showTab(name) {
    view.tab = name === "history" ? "history" : "console";
    if (!HAS_DOM || !M.$("console-body")) return;
    M.$("console-body").classList.toggle("history", view.tab === "history");
    M.$("history-pane").hidden = view.tab !== "history";
    for (const [id, t] of [["ctab-console", "console"], ["ctab-history", "history"]]) {
      M.$(id).setAttribute("aria-selected", view.tab === t ? "true" : "false");
      M.$(id).setAttribute("tabindex", view.tab === t ? "0" : "-1");
    }
    if (view.tab === "history") refreshStatus();
  }

  function hook(method, path, body, res, ms) {
    const r = historyFromApi(hs, method, path, body, res, ms);
    if (!r) return;
    if (r.jobId && (r.outcome === "running" || method === "GET")) { if (visible()) refreshStatus(); return; }
    paint();
  }
  M.apiHook = hook;

  function init() {
    if (!HAS_DOM || !M.$("ctab-console")) return;
    M.$("ctab-console").addEventListener("click", () => showTab("console"));
    M.$("ctab-history").addEventListener("click", () => { if (M.openDrawer) M.openDrawer(); showTab("history"); });
    for (const id of ["ctab-console", "ctab-history"]) {
      M.$(id).addEventListener("keydown", (ev) => {             // the tablist's arrow keys
        if (ev.key !== "ArrowLeft" && ev.key !== "ArrowRight") return;
        ev.preventDefault();
        const next = view.tab === "console" ? "history" : "console";
        showTab(next);
        M.$(next === "console" ? "ctab-console" : "ctab-history").focus();
      });
    }
  }

  const out = { HISTORY_MAX, SECRET_ROW, REFUSED_INPUT, OUTCOMES, slotTime, newHistory, historyState, resetHistory, historyAdd, historyFromApi,
                historyFilter, historyCounts, historyLink: (e) => historyLink(hs, e), linkHistory: historyLink,
                commandName, renderHistoryRow, renderStatus, renderCounts, showHistoryTab: showTab, historyInit: init,
                refreshStatus };
  Object.assign(M, out);
  if (typeof module !== "undefined") module.exports = out;
})(typeof window !== "undefined" ? window : globalThis);
