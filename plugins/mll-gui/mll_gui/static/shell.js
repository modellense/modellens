// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.7.0: the GUI shell, an input line at the foot of the Console tab. A line goes to
// POST /api/shell/parse (parsing only); its result, in the Advanced form's shape, goes to /api/run, /api/plan or the
// removal dry run, so every server check runs again. A plan's Confirm obeys the Advanced rule (confirmState: the
// console open on the plan's entry, not stale). ↑/↓ recall this page session's lines (at most 200, never stored); a
// line refused for a secret is never kept, and every kept line is the server's scrubbed copy.
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};
  const HAS_DOM = typeof document !== "undefined";
  const RECALL_MAX = 200;
  const MAX_LINE = 4096;

  // ---------------------------------------------------------------- recall (DOM-free)
  function newRecall(max) { return { lines: [], pos: -1, draft: "", max: max || RECALL_MAX }; }

  function recallPush(r, line) {
    r.pos = -1;
    r.draft = "";
    if (typeof line !== "string" || !line.trim()) return;
    if (r.lines[r.lines.length - 1] !== line) r.lines.push(line);
    if (r.lines.length > r.max) r.lines.splice(0, r.lines.length - r.max);
  }

  // dir -1 = older (↑), +1 = newer (↓); returns the text for the input
  function recallStep(r, dir, current) {
    if (!r.lines.length) return current;
    if (r.pos === -1) {
      if (dir > 0) return current;
      r.draft = current;
      r.pos = r.lines.length - 1;
      return r.lines[r.pos];
    }
    r.pos += dir < 0 ? -1 : 1;
    if (r.pos < 0) { r.pos = 0; return r.lines[0]; }
    if (r.pos >= r.lines.length) { r.pos = -1; return r.draft; }
    return r.lines[r.pos];
  }

  // ---------------------------------------------------------------- the request a parsed line makes (DOM-free)
  // o (0.34.2.1, M1): {skip, keyless, check} only from consoleRun with Plan first off (and the re-plan
  // of such a probe): skip = Run now (advanced.withSkip, no expect_plan); keyless/check = the keyless check that ran first
  function shellRequest(parsed, acks, expect, o) {
    const opt = o || {};
    if (parsed.route === "remove") return { url: "/api/remove/dry-run", body: { values: parsed.values } };
    if (parsed.route === "plan") {
      // the Advanced body; a probe has its keyless check unticked here (the Advanced form or New analysis has it)
      const c = { path: parsed.path, label: parsed.path.join(" ") };
      const body = M.advanced.planBody(c, parsed.values, acks || [], Boolean(opt.keyless), opt.keyless ? opt.check || null : null);
      // 0.32.0: after ticking, the plan the person saw runs (expect_plan)
      if (typeof expect === "string" && expect) return { url: "/api/plan", body: M.advanced.withSkip(body, true, expect) };
      return { url: "/api/plan", body: opt.skip === true ? M.advanced.withSkip(body, true) : body };
    }
    return { url: "/api/run", body: { path: parsed.path, values: parsed.values } };
  }

  // 0.26.0: doc/count/armed/job feed the one button (runbutton.js); a typed line never skips the plan (0.34.2:
  // a menu, panel or key action through consoleRun does when Plan first is off; `keyless` = its probe's keyless check)
  function newShell() { return { token: null, entry: null, kind: null, parsed: null, warnings: [], busy: false, summary: null, bar: null,
                                 doc: null, digest: null, count: 0, armed: false, job: null, inflight: null, keyless: null }; }

  // "N requests" / "N–M requests" over a plan document's targets (DOM-free)
  function planRequests(doc) {
    const ts = (doc && doc.targets) || [];
    if (!ts.length) return "no API requests";
    let lo = 0, hi = 0, open = false;
    for (const t of ts) { lo += Number(t.requests_min) || 0; if (t.requests_max === null || t.requests_max === undefined) open = true; else hi += Number(t.requests_max) || 0; }
    const n = open ? lo + "+" : lo === hi ? String(lo) : lo + "–" + hi;
    return n + (n === "1" ? " request" : " requests");
  }

  function shellConfirmState(st, cs) { return M.advanced.confirmState(st.token, cs, st.entry); }
  // 0.32.0: the warnings' plan entry counts as shown the same way (no token yet)
  function shellShown(st, cs) { return M.advanced.confirmState(st.token || (st.digest ? "ticks" : null), cs, st.entry).enabled; }

  // deps: {api, consoleEntry, watchJob, nodes: {plan, refusal, dryrun}, recall, state, onChange}
  async function shellSubmit(line, deps) {
    const st = deps.state;
    st.token = null; st.entry = null; st.kind = null; st.parsed = null; st.warnings = []; st.summary = null;
    st.doc = null; st.digest = null; st.count = 0; st.armed = false; st.keyless = null;
    const r = await deps.api("POST", "/api/shell/parse", { line });
    const d = r.data || {};
    if (r.status !== 200) {
      if (!d.secret && typeof d.kept === "string") recallPush(deps.recall, d.kept);
      deps.consoleEntry({ kind: "refusal", title: "Shell: refused", badge: "refused",
                          node: deps.nodes.refusal({ status: r.status, data: { error: d.error } }), cmdline: "" });
      return { done: "refused", secret: Boolean(d.secret) };
    }
    recallPush(deps.recall, d.kept);
    return shellDo({ path: d.path, values: d.values, route: d.route }, [], deps);
  }

  // o: shellRequest's options; o.need = run the keyless check first (a probe with Plan first off, as Commands' Run now)
  async function shellDo(parsed, acks, deps, expect, o) {
    const st = deps.state;
    const opt = o || {};
    st.digest = null;
    const label = "mll " + parsed.path.join(" ");
    let r;
    if (parsed.route === "plan" && opt.need) {
      const res = await M.advanced.keylessThenPlan(parsed.values, true,
        (check) => shellRequest(parsed, acks, expect, Object.assign({}, opt, { keyless: true, check })).body,
        { api: deps.api, watchJob: deps.watchJob, keylessResult: deps.keylessResult }, opt.check || null);
      if (res.refused) {
        deps.consoleEntry({ kind: "refusal", title: res.title + ": " + label, badge: "refused", node: deps.nodes.refusal(res.refused), cmdline: "" });
        return { done: "refused" };
      }
      st.keyless = { need: true, check: res.check };
      r = res.plan;
    } else {
      const q = shellRequest(parsed, acks, expect, opt);
      r = await deps.api("POST", q.url, q.body);
    }
    const d = r.data || {};
    if (parsed.route === "plan" && r.status === 409 && Array.isArray(d.warnings) && d.warnings.length && d.plan) {
      st.parsed = parsed; st.warnings = d.warnings;
      st.summary = { title: label, cmdline: d.cmdline || "", requests: planRequests(d.plan), values: parsed.values, warnings: d.warnings.length };   // 0.32.0: the count (singular strip text)
      const e = deps.consoleEntry({ kind: "plan", title: "Plan: " + label + (d.warnings.length === 1 ? " (a warning to tick)" : " (warnings to tick)"), badge: "plan",
                                    node: deps.nodes.plan(d), cmdline: d.cmdline || "" });
      st.entry = e ? e.id : null; st.doc = d.plan; st.digest = typeof d.plan_digest === "string" ? d.plan_digest : null; st.armed = false;
      return { done: "warnings" };
    }
    if (r.status !== 200) {
      deps.consoleEntry({ kind: "refusal", title: "Refused: " + label, badge: "refused", node: deps.nodes.refusal(r),
                          cmdline: d.cmdline || "" });
      return { done: "refused" };
    }
    if (parsed.route === "run") {
      await deps.watchJob(d.job, d.cmdline, label);
      return { done: "run" };
    }
    if (parsed.route === "remove") {
      const e = deps.consoleEntry({ kind: "dryrun", title: "Dry run: remove " + d.count + " profile(s)", badge: "plan",
                                    node: deps.nodes.dryrun(d), cmdline: d.cmdline || "" });
      if (d.whole_catalogue) return { done: "whole" };          // the typed count lives in the Advanced remove form
      st.token = d.token; st.entry = e.id; st.kind = "dryrun"; st.count = Number(d.count) || 0; st.armed = false;
      st.summary = { title: "remove " + d.count + " profile(s)", cmdline: d.cmdline || "", requests: null, values: parsed.values };
      return { done: "dryrun" };
    }
    if (d.ran === true) {                                        // 0.32.0: the ticked plan ran
      // 0.34.2 (review m2): by cause: a one-press run (Plan first off) or the plan run with the person's ticks
      const why = typeof expect === "string" && expect ? " (run with your ticks)" : " (run at once: Plan first is off)";
      deps.consoleEntry({ kind: "plan", title: "Plan: " + label + why, badge: "plan", node: deps.nodes.plan(d),
                          cmdline: d.plan_cmdline || d.cmdline || "" });
      st.parsed = null; st.warnings = []; st.summary = null; st.doc = null;
      await deps.watchJob(d.job, d.cmdline, label);
      return { done: "run" };
    }
    // 0.34.2 (review m1): a Run now that stopped at its plan says why on the entry itself
    const stopped = typeof d.stopped === "string" ? " (stopped: " + M.show(d.stopped, 300) + ")" : "";
    const e = deps.consoleEntry({ kind: "plan", title: "Plan: " + label + stopped, badge: "plan", node: deps.nodes.plan(d),
                                  cmdline: d.cmdline || "" });
    st.token = d.token; st.entry = e.id; st.kind = "plan"; st.parsed = parsed; st.doc = d.plan || null; st.armed = false;
    st.summary = { title: label, cmdline: d.cmdline || "", requests: planRequests(d.plan), values: parsed.values };
    return typeof d.stopped === "string" ? { done: "plan", stopped: d.stopped } : { done: "plan" };   // 0.32.0 (review m3): say why
  }

  async function shellConfirm(deps) {
    const st = deps.state;
    if (!shellConfirmState(st, deps.consoleState()).enabled) return { done: "disabled" };
    const tok = st.token, kind = st.kind, path = st.parsed ? st.parsed.path : ["remove"];
    st.token = null; st.entry = null; st.kind = null; st.summary = null; st.armed = false;
    const url = kind === "dryrun" ? "/api/remove/confirm" : "/api/confirm";
    const r = await deps.api("POST", url, { token: tok });
    if (r.status !== 200) {
      deps.consoleEntry({ kind: "refusal", title: "Run refused", badge: "refused", node: deps.nodes.refusal(r), cmdline: "" });
      return { done: "refused" };
    }
    st.job = r.data.job;
    if (deps.onChange) deps.onChange();
    try { await deps.watchJob(r.data.job, r.data.cmdline, kind === "dryrun" ? "Remove" : "mll " + path.join(" ")); }
    finally { st.job = null; if (deps.onChange) deps.onChange(); }
    return { done: "ran" };
  }

  // ---------------------------------------------------------------- the page
  const recall = newRecall(RECALL_MAX);
  const shell = newShell();

  function deps() {
    return { api: M.api, consoleEntry: M.consoleEntry, consoleState: M.consoleState, recall, state: shell, onChange: () => paintConfirm(),
             watchJob: (id, cmdline, title) => M.advanced.watchJob(id, cmdline, title),
             keylessResult: (started, res) => M.consoleEntry({ kind: "keyless", title: "Keyless check result: " + M.show(started.location, 200),
                                                               badge: res.ok ? "ok" : "failed", node: M.advanced.keylessNodes(M.el, res), cmdline: started.cmdline || "" }),
             nodes: { plan: (d) => withBar(M.advanced.planEntryNodes(M.el, d)), refusal: (r) => M.advanced.errorNodes(M.el, r),
                      dryrun: (d) => withBar(M.advanced.dryRunNodes(M.el, d)) } };
  }

  // owner (2026-11-29): the plan's own entry carries its Run (or Remove, or the warnings to tick), at its top,
  // so the approval sits next to what it approves; the shell bar's button stays as well
  function withBar(node) {
    if (shell.bar) { M.clear(shell.bar); shell.bar.hidden = true; }      // an older plan's buttons never confirm this one
    const bar = M.el("div", { class: "plan-confirm" });
    shell.bar = bar;
    return M.el("div", {}, bar, node);
  }
  // 0.26.0 (review M2): the one button's inputs for the shell/console plan; canSkip false (the plan already in the
  // console is run by its own Run; 0.34.2: a menu, panel or key action skipped, or not, before it got here)
  function ticks() {
    if (!HAS_DOM || typeof document.querySelectorAll !== "function") return [];
    return Array.from(new Set(Array.from(document.querySelectorAll("input.shell-ack")).filter((x) => x.checked).map((x) => x.getAttribute("data-id"))));
  }
  function shellInput() {
    const cs = M.consoleState();
    const e = cs && cs.entries ? cs.entries.find((x) => x.id === shell.entry) : null;
    return { kind: shell.kind === "dryrun" ? "remove" : "plan", running: Boolean(shell.job), pending: shell.inflight || null,
             warnings: shell.token ? [] : shell.warnings, ticked: M.tickedCount(shell.warnings, ticks()),
             refused: false, token: shell.token, stale: Boolean(e && e.stale), shown: shellShown(shell, cs),
             armed: shell.armed, planFirst: true, canSkip: false, canRunSeen: true, doc: shell.doc, digest: shell.digest, count: shell.count };
  }
  function runButtonNode() {
    const b = M.el("button", { type: "button", class: "primary", text: "Plan", onclick: press });
    paintRun(b);
    return b;
  }
  function paintRun(b) {
    if (!b || !M.runButton) return;
    M.runButton.paint(b, M.runButton.state(shellInput()), () => { shell.armed = true; paintConfirm(); });
  }
  function press(ev) {
    if (M.runButton && !M.runButton.pressOk(ev)) return;
    const st = M.runButton.state(shellInput());
    if (st.disabled) return;
    if (st.action === "stop") return M.stopJob(shell.job);
    if (st.action === "show") return reviewPending();
    if (st.action === "run") return confirmNow();
    if (st.action === "plan") return replan();
    if (st.action === "skip" && st.expect) return replan(shell.digest);
  }
  function paintBar() {
    const bar = shell.bar;
    if (!bar) { notifyPending(); return; }
    M.clear(bar);
    if (shell.token || shell.job) {
      const dry = shell.kind === "dryrun";
      bar.append(M.el("span", { class: "pc-text", text: shell.job ? "Running: see this entry's job." : dry ? "Dry run: nothing removed yet." : "Nothing has been sent yet." }),
        runButtonNode(), shell.job ? null : M.el("button", { type: "button", text: "Discard", onclick: discard }));
    } else if (shell.warnings.length) {
      bar.append(M.el("p", { class: "small", text: M.tickHeading(shell.warnings.length) }));
      for (const w of shell.warnings) {
        bar.append(M.el("label", { class: "small pc-ack" }, M.el("input", { type: "checkbox", class: "shell-ack", "data-id": M.ackId(w), onchange: () => { shell.armed = false; paintConfirm(); } }),
                        " " + M.warningText(w)));
      }
      bar.append(runButtonNode(), M.el("button", { type: "button", text: "Discard", onclick: discard }));
    } else bar.hidden = true;
    if (shell.token || shell.warnings.length || shell.job) bar.hidden = false;
    notifyPending();
  }

  // the side panel's view of the plan waiting here (null when none) and its listeners
  const pendingListeners = [];
  function pendingPlan() {
    if (!shell.summary || (!shell.token && !shell.warnings.length)) return null;
    return Object.assign({ kind: shell.token ? shell.kind : "warnings", entry: shell.entry }, shell.summary);
  }
  function onPendingChange(f) { if (typeof f === "function" && !pendingListeners.includes(f)) pendingListeners.push(f); }
  function notifyPending() { for (const f of pendingListeners) { try { f(pendingPlan()); } catch (e) { /* never stops the shell */ } } }
  // show the plan's entry (so what is approved is on screen), then confirm it
  function reviewPending() {
    if (M.openDrawer) M.openDrawer();
    if (M.showHistoryTab) M.showHistoryTab("console");
    if (shell.entry !== null && shell.entry !== undefined) M.showEntry(shell.entry);
    else if (shell.bar && shell.bar.isConnected) shell.bar.scrollIntoView({ block: "nearest" });
  }
  async function confirmNow() {
    if (shell.inflight) return { done: "busy" };   // one confirm at a time
    reviewPending();
    shell.inflight = "run"; paintConfirm();
    let res;
    try { res = await shellConfirm(deps()); } finally { shell.inflight = null; }
    setStatus(res.done === "ran" ? "finished: see the console" : res.done === "refused" ? "refused: see the console" : "");
    paintConfirm(); paintAcks();
    if (res.done === "ran" && M.advanced.loadLists) M.advanced.loadLists();
    return res;
  }
  function discard() {
    shell.token = null; shell.entry = null; shell.kind = null; shell.warnings = []; shell.summary = null; shell.digest = null;
    setStatus("plan discarded (nothing was sent)");
    paintConfirm(); paintAcks();
  }

  function setStatus(text) { const s = M.$("shell-status"); if (s) s.textContent = text; }

  function paintAcks() {
    const box = M.$("shell-acks");
    if (!box) return;
    M.clear(box);
    paintBar();
    if (!shell.warnings.length || shell.token || (shell.bar && shell.bar.isConnected)) return;
    box.append(M.el("p", { class: "small", text: M.tickHeading(shell.warnings.length) }));
    for (const w of shell.warnings) {
      box.append(M.el("label", { class: "small" }, M.el("input", { type: "checkbox", class: "shell-ack", "data-id": M.ackId(w), onchange: () => { shell.armed = false; paintConfirm(); } }),
                      " " + M.warningText(w)));
    }
  }

  function paintConfirm() {
    const b = M.$("shell-confirm");
    if (!b) { paintBar(); return; }
    const s = shellConfirmState(shell, M.consoleState());
    b.hidden = !(shell.token || shell.job || shell.warnings.length);
    paintRun(b);
    if (shell.token && !s.enabled) setStatus(s.hint);
    paintBar();
  }

  async function replan(expect) {
    const acks = ticks();
    const parsed = shell.parsed;
    if (!parsed || shell.inflight) return;
    shell.warnings = [];
    shell.inflight = "plan"; paintAcks();
    let res;
    // 0.34.2 (M1): a probe whose keyless check ran keeps that check (and its W1-W5) when it is planned again
    const k = shell.keyless;
    try { res = await shellDo(parsed, acks, deps(), expect, k ? { keyless: true, check: k.check } : undefined); } finally { shell.inflight = null; }
    after(res);
  }

  function after(res) {
    const why = { refused: "refused: see the console", warnings: shell.warnings.length === 1 ? "a warning: tick it below" : "warnings: tick them below", run: "finished: see the console",
                  plan: "", dryrun: "", whole: "this removes the whole catalogue: use Commands → remove (typed count)" };
    setStatus(res.stopped ? "stopped at the plan: " + M.show(res.stopped, 300) : why[res.done] || "");
    paintAcks();
    paintConfirm();
    if (res.done === "run" && M.advanced.loadLists) M.advanced.loadLists();
  }

  async function onKey(ev) {
    const input = ev.target;
    if (ev.key === "ArrowUp" || ev.key === "ArrowDown") {
      ev.preventDefault();
      input.value = recallStep(recall, ev.key === "ArrowUp" ? -1 : 1, input.value);
      return;
    }
    if (ev.key !== "Enter" || shell.busy) return;
    ev.preventDefault();
    const line = input.value;
    input.value = "";                          // the typed line leaves the page; only the server's copy is kept
    if (!line.trim()) return;
    if (line.length > MAX_LINE) { setStatus("the line is longer than " + MAX_LINE + " characters"); return; }
    shell.busy = true;
    try { after(await shellSubmit(line, deps())); } finally { shell.busy = false; }
  }

  // owner (2026-11-29): a context-menu action run in the console, as if its line had been typed here: the same
  // server routes and checks (/api/run for local commands, /api/plan → Confirm for request commands, the removal dry
  // run → Remove); the Console tab is shown so its entry is in view.
  // 0.34.2 (.1, M1): with Plan first off a request command runs in one press: /api/plan
  // through advanced.withSkip (never expect_plan), so the server's Run-now stops decide (a warning, an unbounded or large plan, more
  // than one credential origin, a busy slot); a probe runs the keyless check first, as Commands' Run now does. Removal
  // (route remove) and Show/Look up (route run) never change; a typed shell line (shellSubmit) never skips.
  async function consoleRun(path, values, route) {
    if (shell.busy) { setStatus("busy: the last line is still running"); if (M.openDrawer) M.openDrawer(); return { done: "busy" }; }
    if (M.showHistoryTab) M.showHistoryTab("console");
    if (M.openDrawer) M.openDrawer();          // 0.17.0 (look): the entry is in view even when the console was closed
    shell.token = null; shell.entry = null; shell.kind = null; shell.parsed = null; shell.warnings = []; shell.summary = null;
    shell.doc = null; shell.digest = null; shell.count = 0; shell.armed = false; shell.keyless = null;
    shell.busy = true;
    setStatus("");
    try {
      // 0.39.0: a probe without a form gets the Options default intensity; a default of 2 or more stops at the plan
      const given = values;
      if (M.intensity) values = M.intensity.withDefault(path, values);
      const skip = route === "plan" && Boolean(M.runButton) && M.runButton.current() === false &&
        !(M.intensity && M.intensity.stopsRunNow(given, values));
      let need = false;
      if (skip && path[0] === "probe") {
        const v = values || {};
        need = v.no_key !== true && (await M.advanced.keySet()) !== false && M.advanced.keylessStyle(v.style);
        if (need) setStatus("keyless check (no credentials): see the console");
      }
      const res = await shellDo({ path, values, route }, [], deps(), undefined, skip ? { skip: true, need } : undefined);
      after(res); return res;
    }
    finally { shell.busy = false; }
  }

  function init() {
    if (!HAS_DOM || !M.$("shell-input")) return;
    M.$("shell-input").addEventListener("keydown", onKey);
    M.$("shell-confirm").addEventListener("click", press);          // 0.26.0: the one button (shell bar)
    if (M.onConsoleChange) M.onConsoleChange(paintConfirm);
    paintConfirm();
  }

  const out = { RECALL_MAX, newRecall, recallPush, recallStep, shellRequest, newShell, shellConfirmState, shellSubmit,
                shellDo, shellConfirm, shellInit: init, consoleRun, planRequests, pendingPlan, onPendingChange, confirmShellPlan: confirmNow, discardPending: discard, reviewPending };
  Object.assign(M, out);
  if (typeof module !== "undefined") module.exports = out;
})(typeof window !== "undefined" ? window : globalThis);
