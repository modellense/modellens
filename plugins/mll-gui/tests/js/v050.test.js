// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.5.0 (plan mll-gui v0.5.0, acceptance 1, 3-7): the folded command list, the version
// title, one open/close-all button, Esc toggles the console, plans in the console, the console's entries.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const { M, h } = require("./load.js");
const A = M.advanced;

function store(init, broken) {
  const data = new Map(Object.entries(init || {}));
  return { data, getItem: (k) => { if (broken) throw new Error("no"); return data.has(k) ? data.get(k) : null; },
           setItem: (k, v) => data.set(k, String(v)) };
}
const cmd = (label, extra) => Object.assign({ label, path: label.split(" "), fields: [], route: "run", help: "" }, extra || {});
const GROUPS = [
  { group: "Core", commands: ["diff", "fingerprint build", "fingerprint list", "fingerprint remove", "free check",
                              "free list", "free show", "free status", "free update", "probe", "provider link",
                              "provider list", "provider rename", "route suggest", "shell"].map((l) => cmd(l, l === "shell" ? { excluded: "interactive" } : {})) },
  { group: "mll-gui 0.5.0", commands: [cmd("gui", { excluded: "the GUI itself" })] },
  { group: "mll-cost 0.1.2", commands: [cmd("cost init"), cmd("cost prices")] },
];
const allOpen = () => new Set();

// ---------------------------------------------------------------- acceptance 1: A1 the folded tree
test("A1: Core folds free (5), fingerprint (3), provider (3); plugin sections separate; singles are leaves", () => {
  const rows = A.navTree(GROUPS, allOpen(), null);
  const fold = (sec, word) => rows.find((r) => r.type === "fold" && r.section === sec && r.label === word);
  assert.strictEqual(fold("Core", "free").count, 5);
  assert.strictEqual(fold("Core", "fingerprint").count, 3);
  assert.strictEqual(fold("Core", "provider").count, 3);
  const sections = rows.filter((r) => r.type === "section").map((r) => r.label);
  assert.deepStrictEqual(sections, ["Core", "mll-gui 0.5.0", "mll-cost 0.1.2"]);
  assert.strictEqual(fold("mll-cost", "cost").count, 2);
  const leaf = (label) => rows.find((r) => r.type === "cmd" && r.cmd.label === label);
  assert.strictEqual(leaf("diff").depth, 1);                      // a single command: a leaf in its section
  assert.strictEqual(leaf("route suggest").depth, 1);             // the only "route" command: a leaf too
  assert.strictEqual(leaf("free check").depth, 2);
  assert.strictEqual(leaf("free check").text, "check");
  assert.strictEqual(leaf("shell").excluded, "interactive");
  assert.strictEqual(leaf("gui").excluded, "the GUI itself");
  assert.ok(rows.every((r) => r.depth === 0 || r.type !== "section"));
});

test("A1: closed folds hide their commands; the current form's section and fold open themselves", () => {
  const closed = new Set(["s:mll-cost", "f:Core/free"]);
  let rows = A.navTree(GROUPS, closed, null);
  assert.ok(!rows.some((r) => r.type === "cmd" && r.cmd.label === "free list"));
  assert.ok(!rows.some((r) => r.type === "cmd" && r.cmd.label === "cost init"));
  assert.strictEqual(rows.find((r) => r.key === "f:Core/free").open, false);
  rows = A.navTree(GROUPS, closed, "free list");
  assert.ok(rows.some((r) => r.type === "cmd" && r.cmd.label === "free list"));
  rows = A.navTree(GROUPS, closed, "cost prices");
  assert.ok(rows.some((r) => r.type === "cmd" && r.cmd.label === "cost prices"));
  assert.strictEqual(A.navTree(GROUPS, closed, "cost prices").find((r) => r.key === "s:mll-cost").open, true);
});

test("A1: the state round-trips through storage; unreadable or missing storage = all closed but Core's top level", () => {
  const s = store();
  const def = A.loadNavClosed(s, GROUPS);
  const rows = A.navTree(GROUPS, def, null);
  assert.strictEqual(rows.find((r) => r.key === "s:Core").open, true);
  assert.ok(rows.filter((r) => r.type === "fold").every((r) => !r.open));
  assert.ok(rows.filter((r) => r.type === "section" && r.key !== "s:Core").every((r) => !r.open));
  assert.deepStrictEqual(Array.from(A.loadNavClosed(store({}, true), GROUPS)).sort(), Array.from(def).sort());
  assert.deepStrictEqual(Array.from(A.loadNavClosed(store({ [A.NAV_CLOSED_KEY]: "{nope" }), GROUPS)).sort(), Array.from(def).sort());
  assert.deepStrictEqual(Array.from(A.loadNavClosed(store({ [A.NAV_CLOSED_KEY]: '{"a":1}' }), GROUPS)).sort(), Array.from(def).sort());
  const mine = new Set(["f:Core/provider"]);
  A.saveNavClosed(s, mine);
  assert.strictEqual(A.NAV_CLOSED_KEY, "mll-gui.advanced.closed");
  assert.deepStrictEqual(Array.from(A.loadNavClosed(s, GROUPS)), ["f:Core/provider"]);
  A.saveNavClosed(store({}, true), mine);            // a storage that throws on read may still be written: no throw
  A.saveNavClosed(null, mine);
});

test("A1: tree keys: ↑/↓ move, ←/→ close/open or go to the parent, Enter/Space toggle or open", () => {
  const rows = A.navTree(GROUPS, new Set(["f:Core/free"]), null);
  const at = (key) => rows.findIndex((r) => r.key === key);
  assert.deepStrictEqual(A.navKey(rows, at("f:Core/free"), "ArrowRight"), { toggle: "f:Core/free", open: true });
  assert.deepStrictEqual(A.navKey(rows, at("s:Core"), "ArrowLeft"), { toggle: "s:Core", open: false });
  assert.deepStrictEqual(A.navKey(rows, at("s:Core"), "ArrowDown"), { cursor: at("s:Core") + 1 });
  assert.deepStrictEqual(A.navKey(rows, 0, "ArrowUp"), { cursor: 0 });
  const fp = rows.findIndex((r) => r.type === "cmd" && r.cmd.label === "fingerprint list");
  assert.deepStrictEqual(A.navKey(rows, fp, "ArrowLeft"), { cursor: at("f:Core/fingerprint") });
  assert.deepStrictEqual(A.navKey(rows, fp, "Enter"), { open: rows[fp].cmd });
  assert.deepStrictEqual(A.navKey(rows, at("f:Core/free"), " "), { toggle: "f:Core/free", open: true });
  const sh = rows.findIndex((r) => r.type === "cmd" && r.cmd.label === "shell");
  assert.strictEqual(A.navKey(rows, sh, "Enter"), null);          // an excluded command never opens
  assert.strictEqual(A.navKey(rows, fp, "x"), null);
});

// ---------------------------------------------------------------- acceptance 3: A2 versions
test("A2: the logo title names the core and mll-gui; the versions table lists plugins with commands", () => {
  const v = { core: "0.35.1", "mll-gui": "0.5.0", plugins: { "mll-cost": "0.1.2", "mll-gui": "0.5.0" } };
  assert.strictEqual(A.versionTitle(v), "ModelLens 0.35.1 · mll-gui 0.5.0");
  assert.deepStrictEqual(A.versionRows(v), [["ModelLens (core)", "0.35.1"], ["mll-gui", "0.5.0"], ["mll-cost", "0.1.2"]]);
  assert.strictEqual(A.versionTitle(null), "ModelLens");
  assert.strictEqual(A.versionTitle({ core: "<b>‮", "mll-gui": 3 }), "ModelLens <b>\\u202e · mll-gui 3");
});

// ---------------------------------------------------------------- acceptance 4: A3 one button
test("A3: one button: Expand all while any group is closed, else Collapse all; mixed → all open → all closed", () => {
  const hex = (i) => i.toString(16).padStart(12, "0");
  const models = [{ model_id: hex(1), kind: "endpoint", location: "https://a.example.com/v1" },
                  { model_id: hex(2), kind: "endpoint", location: "https://b.example.com/v1" },
                  { model_id: hex(3), kind: "file", location: "/data/a/x.gguf" }];
  const t = { closed: new Set(["e:a.example.com/v1"]), view: null };
  const rows = () => M.catalogueRows(models, { closed: t.closed, viewClosed: t.view });
  const s = store();
  let b = M.allButton(rows());
  assert.deepStrictEqual(b, { label: "Expand all", open: true });
  M.treeSetAll(t, b.open, [], s);
  assert.ok(rows().filter((r) => r.type === "group").every((r) => r.open));
  b = M.allButton(rows());
  assert.deepStrictEqual(b, { label: "Collapse all", open: false });
  M.treeSetAll(t, b.open, M.allGroupKeys(models, {}), s);
  assert.ok(rows().filter((r) => r.type === "group").every((r) => !r.open));
  assert.deepStrictEqual(M.allButton(rows()), { label: "Expand all", open: true });
  assert.deepStrictEqual(M.allButton([]), { label: "Collapse all", open: false });
});

// ---------------------------------------------------------------- acceptance 5: A4 Esc
const ev = (key, extra) => Object.assign({ key, ctrlKey: false, metaKey: false, altKey: false, targetTag: "BODY",
                                          targetEditable: false, targetId: "" }, extra || {});
test("A4: Esc toggles the console outside fields, blurs other fields, keeps #search's own clear; confirm never blocks", () => {
  assert.deepStrictEqual(M.keyAction(ev("Escape")), { action: "toggleConsole" });
  assert.deepStrictEqual(M.keyAction(ev("Escape", { confirmOpen: true })), { action: "toggleConsole" });
  for (const t of ["INPUT", "TEXTAREA", "SELECT", "input"]) assert.deepStrictEqual(M.keyAction(ev("Escape", { targetTag: t })), { action: "blur" });
  assert.deepStrictEqual(M.keyAction(ev("Escape", { targetEditable: true })), { action: "blur" });
  assert.strictEqual(M.keyAction(ev("Escape", { targetTag: "INPUT", targetId: "search" })), null);
  for (const m of ["ctrlKey", "metaKey", "altKey"]) assert.strictEqual(M.keyAction(ev("Escape", { [m]: true })), null);
  assert.strictEqual(M.keyAction(ev("t", { confirmOpen: true })), null);            // t's confirm rule unchanged
  assert.strictEqual(M.fromEvent({ key: "Escape", target: { tagName: "INPUT", id: "search" } }, null).targetId, "search");
});

// ---------------------------------------------------------------- acceptance 6: A5 plans in the console
function walk(node, visit) {
  if (!node || typeof node !== "object") return;
  visit(node);
  for (const k of node.kids || []) walk(k, visit);
}
const tags = (nodes) => { const out = []; for (const n of [].concat(nodes)) walk(n, (x) => out.push(x)); return out; };
const PLAN = { token: "tok", cmdline: "mll probe http://x", plan: { command: "probe", targets: [], plugins_ran: [] } };

test("A5: plan, refusal, warnings, keyless and dry-run entries hold no inputs; the form keeps acks and the typed count", () => {
  const warn = [{ id: "W1", text: "remote" }, { id: "W2", text: "cost" }];
  const entries = [A.planEntryNodes(h, Object.assign({ warnings: warn }, PLAN)),
                   A.planEntryNodes(h, { warnings: warn, plan: PLAN.plan }),
                   A.errorNodes(h, { status: 403, data: { error: "no", plan: PLAN.plan, stdout: "o", stderr: "e" } }),
                   A.keylessNodes(h, { ok: true, profile_id: "aaaaaaaaaaaa", location: "http://x" }),
                   A.dryRunNodes(h, { count: 3, cmdline: "mll remove --dry-run", items: [], whole_catalogue: true })];
  for (const e of entries) {
    for (const n of tags(e)) {
      assert.ok(!["input", "button", "select", "textarea"].includes(n.tag), "console entry has a " + n.tag);
      assert.ok(!(n.props && n.props.id), "console entry carries an id: " + (n.props && n.props.id));
    }
  }
  const txt = JSON.stringify(entries[0]);
  assert.ok(txt.includes("W1") && txt.includes("remote") && txt.includes("Plan (nothing has been sent)"));
  assert.ok(JSON.stringify(entries[4]).includes("Type the number of profiles (3)"));
  // the form side: the ack boxes and "Plan again", the typed count
  const acks = tags(A.ackInputs(h, warn, false, () => {}));
  assert.deepStrictEqual(acks.filter((n) => n.tag === "input").map((n) => [n.props.class, n.props["data-id"]]),
                         [["ack", "W1"], ["ack", "W2"]]);
  assert.ok(acks.some((n) => n.tag === "button" && n.props.text === "Plan again with these ticks"));
  assert.ok(!tags(A.ackInputs(h, warn, true, () => {})).some((n) => n.tag === "button"));
  const typed = tags(A.typedCountInput(h, 3));
  assert.ok(typed.some((n) => n.tag === "input" && n.props.id === "typed-count"));
});

test("A5 (review M1): Confirm only while the console is open on the token's own entry and the plan is fresh", () => {
  M.resetConsole();
  const cs = M.consoleState();
  const e = M.addEntry(cs, { kind: "plan", title: "Plan", badge: "plan" });
  const other = M.addEntry(cs, { kind: "job", title: "Job", badge: "running" });
  M.selectEntry(cs, e.id);
  cs.open = false;
  assert.deepStrictEqual(A.confirmState("tok", cs, e.id), { enabled: false, hint: "open the plan in the console (Esc)" });
  cs.open = true;
  assert.deepStrictEqual(A.confirmState("tok", cs, e.id), { enabled: true, hint: "plan ready in the console" });
  M.selectEntry(cs, other.id);
  assert.strictEqual(A.confirmState("tok", cs, e.id).enabled, false);
  M.selectEntry(cs, e.id);
  assert.strictEqual(A.confirmState("tok", cs, e.id).enabled, true);
  M.markStale(cs, e.id);
  assert.strictEqual(A.confirmState("tok", cs, e.id).enabled, false);
  assert.strictEqual(cs.entries.find((x) => x.id === e.id).stale, true);
  assert.deepStrictEqual(A.confirmState(null, cs, e.id), { enabled: false, hint: "" });
});

test("work review m3: the disabled-Confirm hint says what is missing", () => {
  M.resetConsole();
  const cs = M.consoleState();
  const e = M.addEntry(cs, { kind: "plan", title: "Plan", badge: "plan" });
  const other = M.addEntry(cs, { kind: "job", title: "Job", badge: "running" });
  M.selectEntry(cs, e.id);
  cs.open = false;
  assert.strictEqual(A.confirmState("tok", cs, e.id).hint, "open the plan in the console (Esc)");
  cs.open = true;
  M.selectEntry(cs, other.id);
  assert.strictEqual(A.confirmState("tok", cs, e.id).hint, "show the plan entry in the console");
  M.selectEntry(cs, e.id);
  M.markStale(cs, e.id);
  assert.strictEqual(A.confirmState("tok", cs, e.id).hint, "the form changed: plan again");
  cs.open = false;
  assert.strictEqual(A.confirmState("tok", cs, e.id).hint, "the form changed: plan again");
});

// ---------------------------------------------------------------- acceptance 7: A6 the console
test("A6: entries newest first, capped at 50; hidden entries keep the last 2000 lines; badges per state", () => {
  M.resetConsole();
  const cs = M.consoleState();
  assert.strictEqual(M.MAX_ENTRIES, 50);
  assert.strictEqual(M.MAX_ENTRY_LINES, 2000);
  for (let i = 0; i < 55; i++) M.addEntry(cs, { kind: "plan", title: "p" + i, badge: "plan" });
  assert.strictEqual(cs.entries.length, 50);
  assert.strictEqual(cs.entries[0].title, "p54");
  assert.strictEqual(cs.entries[49].title, "p5");
  assert.ok(cs.entries.every((e) => typeof e.time === "string" && e.time.length > 0));
  const job = M.addEntry(cs, { kind: "job", title: "Job", badge: "running", jobId: "j1" });
  M.selectEntry(cs, job.id);
  const lines = Array.from({ length: 2500 }, (_, i) => ({ n: i, s: "out", t: "l" + i }));
  M.appendLines(cs, job, lines);
  assert.strictEqual(job.lines.length, 2500);                     // shown: kept whole
  M.selectEntry(cs, cs.entries[1].id);
  assert.strictEqual(job.lines.length, 2000);                     // not shown: the last 2000
  assert.strictEqual(job.lines[0].t, "l500");
  assert.strictEqual(job.dropped, 500);
  M.appendLines(cs, job, [{ n: 2500, s: "out", t: "new" }]);
  assert.strictEqual(job.lines.length, 2000);
  assert.strictEqual(job.lines[1999].t, "new");
  assert.strictEqual(M.jobBadge({ done: true, exit: 0 }), "ok");
  assert.strictEqual(M.jobBadge({ done: true, exit: 1 }), "failed");
  assert.strictEqual(M.jobBadge({ done: true, exit: 130, stopped: true }), "stopped");
  assert.deepStrictEqual(M.BADGES, ["plan", "running", "ok", "stopped", "failed", "refused"]);
  const running = M.addEntry(cs, { kind: "job", title: "r", badge: "running", jobId: "keep" });
  for (let i = 0; i < 60; i++) M.addEntry(cs, { kind: "plan", title: "q" + i, badge: "plan" });
  assert.ok(cs.entries.includes(running));                          // a running job is never dropped by the cap
  assert.ok(cs.entries.length <= 50);
});

test("A6: watchJob streams into its entry while another is shown, Stop targets the running job, resolves the final state", async () => {
  M.resetConsole();
  const cs = M.consoleState();
  const replies = [{ lines: [{ n: 0, s: "out", t: "a" }], next: 1, done: false },
                   { lines: [{ n: 1, s: "out", t: "b" }], next: 2, done: true, exit: 0, meaning: "ok", duration: 1 }];
  let release;
  const gate = new Promise((r) => { release = r; });
  const saved = M.api;
  const calls = [];
  M.api = async (method, path) => {
    calls.push(method + " " + path);
    if (method === "POST") return { status: 200, data: {} };
    if (calls.filter((c) => c.startsWith("GET")).length === 2) await gate;
    return { status: 200, data: replies.shift() };
  };
  try {
    const p = M.watchJob("j9", "mll scan /x", "Job");
    await new Promise((r) => setImmediate(r));
    const entry = cs.entries[0];
    assert.strictEqual(entry.jobId, "j9");
    assert.strictEqual(M.stopTarget(cs), "j9");
    const plan = M.addEntry(cs, { kind: "plan", title: "Plan", badge: "plan" });
    M.selectEntry(cs, plan.id);                                    // another entry shown meanwhile
    assert.strictEqual(M.stopTarget(cs), "j9");                    // Stop still targets the running job
    await M.stopJob();
    assert.ok(calls.includes("POST /api/jobs/j9/stop"));
    release();
    const d = await p;
    assert.strictEqual(d.exit, 0);                                 // the final state, not null
    assert.deepStrictEqual(entry.lines.map((l) => l.t), ["a", "b"]);
    assert.strictEqual(entry.badge, "ok");
    assert.strictEqual(M.stopTarget(cs), null);
  } finally { M.api = saved; }
});

test("A6: height clamps (120 px .. 80 % of the viewport) and persists; Copy only with a clipboard", () => {
  assert.strictEqual(M.clampHeight(50, 1000), 120);
  assert.strictEqual(M.clampHeight(900, 1000), 800);
  assert.strictEqual(M.clampHeight(300.4, 1000), 300);
  assert.strictEqual(M.clampHeight(NaN, 1000), 120);
  const s = store();
  assert.strictEqual(M.CONSOLE_HEIGHT_KEY, "mll-gui.console.height");
  M.saveHeight(s, 5000, 1000);
  assert.strictEqual(s.getItem(M.CONSOLE_HEIGHT_KEY), "800");
  assert.strictEqual(M.loadHeight(s, 1000), 800);
  assert.strictEqual(M.loadHeight(s, 500), 400);                   // re-clamped to the current viewport
  assert.strictEqual(M.loadHeight(store({}, true), 1000), M.DEFAULT_HEIGHT);
  assert.strictEqual(M.loadHeight(store({ [M.CONSOLE_HEIGHT_KEY]: "x" }), 1000), M.DEFAULT_HEIGHT);
  assert.strictEqual(M.canCopy(undefined), false);
  assert.strictEqual(M.canCopy({}), false);
  assert.strictEqual(M.canCopy({ clipboard: {} }), false);
  assert.strictEqual(M.canCopy({ clipboard: { writeText: () => Promise.resolve() } }), true);
});

test("A6: an entry row: badge text and class, time, title; every value through show()", () => {
  M.resetConsole();
  const cs = M.consoleState();
  const e = M.addEntry(cs, { kind: "job", title: "Job ‮<x>", badge: "failed", cmdline: "mll x" });
  const row = M.renderEntryRow(h, e, { shown: true });
  const flat = tags(row);
  assert.ok(flat.some((n) => n.props && n.props.class === "badge failed" && n.props.text === "failed"));
  assert.ok(flat.some((n) => n.props && n.props.text === "Job \\u202e<x>"));
  assert.ok(flat.some((n) => n.props && n.props.text === e.time));
  assert.strictEqual(row.props["aria-current"], "true");
  M.markStale(cs, e.id);
  assert.ok(tags(M.renderEntryRow(h, e, {})).some((n) => n.props && n.props.text === "stale"));
});

// field trial (tests/fixtures/fld/field-trial-mll-gui-v0.5.0.md): the 80 % cap holds for the whole panel; Copy's feedback
test("field trial: the whole panel is clamped; the body gets the rest after the handle and the head", () => {
  assert.strictEqual(M.bodyHeight(5000, 60, 1000), 740);          // panel 800 (80 %) − 60 of chrome
  assert.strictEqual(M.bodyHeight(300, 60, 1000), 240);
  assert.strictEqual(M.bodyHeight(10, 60, 1000), 60);             // panel at its 120 px minimum
  assert.strictEqual(M.bodyHeight(10, 200, 1000), 0);             // never negative
  assert.strictEqual(M.bodyHeight(NaN, "x", 1000), 120);
});

test("field trial: Copy reads Copied / Copy failed after the promise settles, until the entry changes or a new click", async () => {
  M.resetConsole();
  const cs = M.consoleState();
  const a = M.addEntry(cs, { kind: "plan", title: "a", cmdline: "mll probe x" });
  const b = M.addEntry(cs, { kind: "plan", title: "b", cmdline: "mll list" });
  M.selectEntry(cs, a.id);
  assert.strictEqual(M.copyLabel(cs), "Copy command");
  const written = [];
  let release;
  const slow = { clipboard: { writeText: (t) => new Promise((r) => { written.push(t); release = r; }) } };
  const p = M.copyCommand(cs, slow);
  assert.strictEqual(M.copyLabel(cs), "Copy command");             // not yet settled
  release();
  assert.strictEqual(await p, "ok");
  assert.deepStrictEqual(written, ["mll probe x"]);
  assert.strictEqual(M.copyLabel(cs), "Copied");
  M.selectEntry(cs, a.id);
  assert.strictEqual(M.copyLabel(cs), "Copied");                   // same entry: kept
  M.selectEntry(cs, b.id);
  assert.strictEqual(M.copyLabel(cs), "Copy command");             // another entry: reset
  const bad = { clipboard: { writeText: () => Promise.reject(new Error("denied")) } };
  assert.strictEqual(await M.copyCommand(cs, bad), "failed");
  assert.strictEqual(M.copyLabel(cs), "Copy failed");
  const q = M.copyCommand(cs, slow);                                 // a new click clears the old text at once
  assert.strictEqual(M.copyLabel(cs), "Copy command");
  release();
  await q;
  assert.strictEqual(M.copyLabel(cs), "Copied");
  assert.strictEqual(await M.copyCommand(cs, {}), null);           // no clipboard: nothing, no label
  assert.strictEqual(M.copyLabel(cs), "Copy command");
  // the entry changes while the promise is pending: the old result is not shown on the new entry
  const r = M.copyCommand(cs, slow);
  M.selectEntry(cs, a.id);
  release();
  await r;
  assert.strictEqual(M.copyLabel(cs), "Copy command");
});
