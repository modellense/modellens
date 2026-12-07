// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.32.0 (core): warnings shown by their text only, singular for one,
// ticks bound to the text (`ack`), and the same button runs once every warning is ticked: Plan first off = Run now with
// the ticks; Plan first on = Show plan → Run: N requests with `expect_plan` (the plan the person saw); a new or changed
// warning on the re-plan stops again.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const path = require("path");
const { M, h, STATIC } = require("./load.js");
const RB = M.runButton, SB = M.stepButton;

const W = (id, text) => ({ id, text, ack: id + ":" + "a".repeat(12 - (text.length % 3)) + text.length });
const ONE = W("W3", "ModelLens does not know this host. Your API key will be sent to https://h:443/v1. Continue only if you trust it.");
const OTHER = W("W3", "ModelLens does not know this host. Your API key will be sent to https://other:443/v1. Continue only if you trust it.");
const DOC = { targets: [{ requests_min: 3, requests_max: 3 }] };
const DIGEST = "d".repeat(64);

test("G1: helpers show the text only, singular for one warning", () => {
  assert.strictEqual(M.warningText(ONE), ONE.text);
  assert.strictEqual(M.warningText({ id: "W3" }), "");
  assert.strictEqual(M.ackId(ONE), ONE.ack);
  assert.strictEqual(M.ackId({ id: "W4", text: "x" }), "W4");                  // an older reply: the id
  assert.strictEqual(M.tickedCount([ONE], [ONE.ack, "junk"]), 1);
  assert.strictEqual(M.tickedCount([ONE], ["W3"]), 0);                         // the code alone is not this text's tick
  assert.strictEqual(M.tickHeading(1), "Tick the warning to go on:");
  assert.strictEqual(M.tickHeading(2), "Tick each warning to go on:");
  assert.strictEqual(M.tickHint(1, false), "Tick the warning, then press Run now.");
  assert.strictEqual(M.tickHint(2, false), "Tick each warning, then press Run now.");
  assert.ok(!/console|plan again/i.test(M.tickHint(1, false)));
  assert.ok(!/plan again/i.test(M.tickHint(1, true)) && /run this plan/.test(M.tickHint(1, true)));
});

test("G1: the button says 'the warning' for one, a count for several", () => {
  const one = RB.state({ kind: "plan", warnings: [ONE], ticked: 0, canSkip: true });
  assert.deepStrictEqual([one.label, one.disabled, one.title], ["Tick the warning to run", true, "the warning is in the form, under the plan"]);
  const two = RB.state({ kind: "plan", warnings: [ONE, W("W1", "x")], ticked: 0, canSkip: true });
  assert.strictEqual(two.label, "Tick 2 warnings to run");
});

test("G2: Plan first off, every warning ticked → Run now (skip), no expect", () => {
  const st = RB.state({ kind: "plan", warnings: [ONE], ticked: 1, planFirst: false, canSkip: true, doc: DOC, digest: DIGEST });
  assert.deepStrictEqual([st.label, st.action, st.confirm, Boolean(st.expect)], ["Run now", "skip", true, false]);
});

test("G3: Plan first on, ticked → Show plan → arming Run: N requests → skip with expect", () => {
  const base = { kind: "plan", warnings: [ONE], ticked: 1, planFirst: true, canSkip: true, doc: DOC, digest: DIGEST };
  assert.deepStrictEqual([RB.state(base).label, RB.state(base).action], ["Show plan", "show"]);
  const arming = RB.state(Object.assign({}, base, { shown: true }));
  assert.deepStrictEqual([arming.label, arming.disabled, arming.arming], ["Run: 3 requests", true, true]);
  const armed = RB.state(Object.assign({}, base, { shown: true, armed: true }));
  assert.deepStrictEqual([armed.label, armed.action, armed.expect, armed.confirm], ["Run: 3 requests", "skip", true, true]);
  const shell = RB.state(Object.assign({}, base, { canSkip: false, canRunSeen: true, shown: true, armed: true }));
  assert.deepStrictEqual([shell.action, shell.expect], ["skip", true]);          // the shell bar runs the plan it showed
  const old = RB.state(Object.assign({}, base, { digest: null }));
  assert.strictEqual(old.label, "Plan");                                          // an older server: plan again
});

// ---------------------------------------------------------------- the flows (stepbutton.js, fake deps)
function fakes(replies, planFirstOff) {
  const calls = [], entries = [];
  let next = 1, n = 0;
  const cs = { open: true, shown: null, entries };
  const deps = {
    api: async (method, url, body) => { calls.push({ url, body: JSON.parse(JSON.stringify(body || null)) }); const r = replies[url]; return typeof r === "function" ? r(body, n++) : r; },
    consoleEntry: (e) => { const id = next++; entries.push({ id, stale: false, title: e.title }); cs.shown = id; return { id }; },
    consoleState: () => cs, watchJob: async (id) => { calls.push({ watch: id }); return { ok: true }; },
    adv: Object.assign({}, M.advanced, { keySet: async () => true }), el: h, planFirst: () => !planFirstOff,
    stopJob: () => {}, show: () => {},
  };
  return { deps, calls, entries };
}
const warned = (w) => ({ status: 409, data: { error: "tick the warning first", warnings: [w], plan: DOC, plan_digest: DIGEST, cmdline: "mll drift p" } });

test("G2: Plan first off, one warning: tick → one press runs (acks are the text-bound ticks)", async () => {
  const { deps, calls, entries } = fakes({ "/api/plan": (b, i) => i === 0 ? warned(ONE)
    : { status: 200, data: { ran: true, job: "J1", cmdline: "mll drift p", plan: DOC, warnings: [ONE], token: "T" } } }, true);
  const fl = SB.makeFlow("plan", { path: ["drift"], values: () => ({ pid: "p" }) }, deps);
  assert.strictEqual(fl.state().label, "Run now");
  assert.strictEqual((await fl.press()).done, "warnings");
  assert.match(entries[0].title, /\(a warning to tick\)$/);
  assert.strictEqual(fl.f.msg, "Tick the warning, then press Run now.");
  assert.strictEqual(fl.state().label, "Tick the warning to run");
  fl.tick([ONE.ack]);
  assert.deepStrictEqual([fl.state().label, fl.state().action], ["Run now", "skip"]);
  assert.strictEqual((await fl.press()).done, "ran");
  assert.deepStrictEqual(calls[1].body.acks, [ONE.ack]);
  assert.strictEqual(calls[1].body.skip_plan, true);
  assert.ok(!("expect_plan" in calls[1].body));
  assert.ok(calls.some((c) => c.watch === "J1"));
});

test("G2: Plan first off, the re-plan brings a changed warning → stops again, unticked", async () => {
  const { deps } = fakes({ "/api/plan": (b, i) => warned(i === 0 ? ONE : OTHER) }, true);
  const fl = SB.makeFlow("plan", { path: ["drift"], values: () => ({ pid: "p" }) }, deps);
  await fl.press();
  fl.tick([ONE.ack]);
  assert.strictEqual((await fl.press()).done, "warnings");
  assert.strictEqual(fl.state().label, "Tick the warning to run");
  assert.strictEqual(fl.state().disabled, true);
});

test("G3: Plan first on, one warning: tick → Run: N requests → expect_plan sent → runs", async () => {
  const { deps, calls } = fakes({ "/api/plan": (b, i) => i === 0 ? warned(ONE)
    : { status: 200, data: { ran: true, job: "J2", cmdline: "mll drift p", plan: DOC, warnings: [ONE], token: "T" } } }, false);
  const fl = SB.makeFlow("plan", { path: ["drift"], values: () => ({ pid: "p" }) }, deps);
  assert.strictEqual(fl.state().label, "Plan");
  await fl.press();
  assert.strictEqual(fl.f.msg, "Tick the warning, then press the button again to run this plan.");
  fl.tick([ONE.ack]);
  const st = fl.state();
  assert.deepStrictEqual([st.label, st.arming], ["Run: 3 requests", true]);      // the console shows the entry already
  fl.arm();
  assert.deepStrictEqual([fl.state().action, fl.state().expect], ["skip", true]);
  assert.strictEqual((await fl.press()).done, "ran");
  assert.strictEqual(calls[1].body.expect_plan, DIGEST);
  assert.strictEqual(calls[1].body.skip_plan, true);
});

test("G1: no page shows a warning's code or the old 'plan again' wording", () => {
  for (const f of fs.readdirSync(STATIC).filter((x) => x.endsWith(".js"))) {
    const src = fs.readFileSync(path.join(STATIC, f), "utf8");
    assert.ok(!/w\.id \+ ": "/.test(src), f + " shows a warning's code");
    assert.ok(!/tick each warning, then plan again|Tick each warning, then press Plan|Before planning: tick each warning/.test(src), f);
  }
});

test("review m4: a tick change after arming re-arms (the run-arm delay is never skipped)", async () => {
  const { deps } = fakes({ "/api/plan": () => warned(ONE) }, false);
  const fl = SB.makeFlow("plan", { path: ["drift"], values: () => ({ pid: "p" }) }, deps);
  await fl.press();
  fl.tick([ONE.ack]); fl.arm();
  assert.strictEqual(fl.state().action, "skip");
  fl.tick([]); fl.tick([ONE.ack]);
  assert.deepStrictEqual([fl.state().disabled, fl.state().arming], [true, true]);
});

test("review m1/m2: no W2 code in the Overview badge; the Map strip is singular for one warning", () => {
  assert.ok(!fs.readFileSync(path.join(STATIC, "endpoints.js"), "utf8").includes('"W2: '));
  const src = fs.readFileSync(path.join(STATIC, "map.js"), "utf8");
  assert.ok(src.includes("Plan has a warning to tick") && src.includes("Tick it in the console"));
});
