// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.26.0 (plan): one Plan/Run button for every plan flow, the Plan first switch.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const path = require("path");
const { M, STATIC } = require("./load.js");
const R = M.runButton;

const doc = (lo, hi, cost) => ({ targets: [{ requests_min: lo, requests_max: hi }], plugins: cost ? { cost } : {} });
const base = { kind: "plan", warnings: [], ticked: 0, planFirst: true, canSkip: true };
const st = (o) => R.state(Object.assign({}, base, o));

// ---------------------------------------------------------------- AT1 the states, in order
test("AT1: Plan, Show plan, Run (armed), Stop, pending, refused, warnings, in that precedence", () => {
  assert.deepStrictEqual([st({}).label, st({}).action, st({}).disabled, st({}).confirm], ["Plan", "plan", false, false]);
  const t = { token: "tok", doc: doc(12, 12) };
  assert.deepStrictEqual([st(t).label, st(t).action, st(t).confirm], ["Show plan", "show", false]);
  const unarmed = st(Object.assign({ shown: true }, t));
  assert.deepStrictEqual([unarmed.label, unarmed.disabled, unarmed.arming, unarmed.confirm], ["Run: 12 requests", true, true, false]);
  const armed = st(Object.assign({ shown: true, armed: true }, t));
  assert.deepStrictEqual([armed.label, armed.action, armed.disabled, armed.confirm, armed.cls], ["Run: 12 requests", "run", false, true, "primary"]);
  assert.strictEqual(st(Object.assign({ shown: true, armed: true, stale: true }, t)).label, "Plan");          // a field changed
  assert.deepStrictEqual([st({ running: true, token: "x" }).label, st({ running: true }).action], ["Stop", "stop"]);
  assert.deepStrictEqual([st({ pending: "plan" }).label, st({ pending: "plan" }).disabled], ["Planning…", true]);
  assert.deepStrictEqual([st({ pending: "keyless" }).label, st({ pending: "keyless" }).action], ["Stop keyless check", "stop"]);
  assert.strictEqual(st({ running: true, pending: "plan", warnings: [{ id: "W1" }] }).label, "Stop");          // running first
  assert.strictEqual(st({ refused: true }).label, "Plan again");
  assert.strictEqual(st({ refused: true, kind: "remove" }).label, "Dry run again");
});

test("AT1: warnings: disabled Tick N until all ticked, then (0.32.0, owner) the same button runs", () => {
  const w = [{ id: "W1" }, { id: "W3" }];
  assert.deepStrictEqual([st({ warnings: w }).label, st({ warnings: w }).disabled], ["Tick 2 warnings to run", true]);
  assert.strictEqual(st({ warnings: w, ticked: 1 }).label, "Tick 1 warning to run");
  const all = st({ warnings: w, ticked: 2, planFirst: false });
  assert.deepStrictEqual([all.label, all.action], ["Run now", "skip"]);         // 0.32.0: was Plan (plan again)
  assert.deepStrictEqual([st({ warnings: w, ticked: 2 }).label, st({ warnings: w, ticked: 2 }).action], ["Plan", "plan"]);   // no digest: an older reply
  assert.strictEqual(st({ warnings: w, ticked: 1, planFirst: false }).action, "none");
});

test("AT1: N, N–M, N+ requests; about $X only when mll-cost priced the plan", () => {
  const run = (d) => st({ token: "t", shown: true, armed: true, doc: d }).label;
  assert.strictEqual(run(doc(1, 1)), "Run: 1 request");
  assert.strictEqual(run(doc(12, 20)), "Run: 12–20 requests");
  assert.strictEqual(run(doc(3, null)), "Run: 3+ requests");
  assert.strictEqual(run(doc(12, 20, { priced: true, usd: [0.01, 0.03] })), "Run: 12–20 requests, about $0.01–$0.03");
  assert.strictEqual(run(doc(12, 12, { priced: true, usd: [0.02, 0.02] })), "Run: 12 requests, about $0.02");
  assert.strictEqual(run(doc(2, 2, { priced: true, usd: [0, 0] })), "Run: 2 requests, about $0");
  for (const c of [{ priced: false, media_unpriced: true }, { priced: true }, { priced: true, usd: [1] }, { priced: true, usd: ["x", 1] },
                   { priced: true, usd: [-1, 2] }, { token_free: true }]) assert.ok(!run(doc(2, 2, c)).includes("$"), JSON.stringify(c));
  assert.strictEqual(run({ targets: [] }), "Run: no requests");
});

test("AT1: removal: Dry run → Show dry run → Remove N profiles (danger); never Run now; typed count gates it", () => {
  const r = { kind: "remove", planFirst: false };
  assert.deepStrictEqual([st(r).label, st(r).action, st(r).confirm], ["Dry run", "plan", false]);
  assert.strictEqual(st(Object.assign({ token: "t" }, r)).label, "Show dry run");
  const one = st(Object.assign({ token: "t", shown: true, armed: true, count: 1 }, r));
  assert.deepStrictEqual([one.label, one.cls, one.confirm], ["Remove 1 profile", "danger", true]);
  assert.strictEqual(st(Object.assign({ token: "t", shown: true, armed: true, count: 3 }, r)).label, "Remove 3 profiles");
  const typed = st(Object.assign({ token: "t", shown: true, armed: true, count: 9, typedNeeded: true, typedOk: false }, r));
  assert.deepStrictEqual([typed.disabled, typed.confirm], [true, false]);
  assert.strictEqual(st(Object.assign({ token: "t", shown: true, armed: true, count: 9, typedNeeded: true, typedOk: true }, r)).action, "run");
});

test("AT1: Run now only with Plan first off and canSkip, for plan and chat; chat says Start chat", () => {
  const off = st({ planFirst: false });
  assert.deepStrictEqual([off.label, off.action, off.cls, off.confirm], ["Run now", "skip", "warn", true]);
  assert.ok(off.title.includes("warning"));
  assert.strictEqual(st({ planFirst: false, canSkip: false }).label, "Plan");      // review M2: console bars, shell lines
  assert.strictEqual(st({ kind: "chat", planFirst: false }).label, "Start chat now");
  assert.strictEqual(st({ kind: "chat" }).label, "Plan");
  assert.strictEqual(st({ kind: "chat", token: "t", shown: true, armed: true, doc: doc(1, 5) }).label, "Start chat");
});

test("AT1 (review m5): data-confirm only in the Run, Run now and Remove states", () => {
  const all = [st({}), st({ token: "t" }), st({ token: "t", shown: true }), st({ running: true }), st({ pending: "plan" }),
               st({ refused: true }), st({ warnings: [{ id: "W1" }] }), st({ kind: "remove" })];
  for (const s of all) assert.strictEqual(s.confirm, false, s.label);
  for (const s of [st({ token: "t", shown: true, armed: true }), st({ planFirst: false }),
                   st({ kind: "remove", token: "t", shown: true, armed: true, count: 2 })]) assert.strictEqual(s.confirm, true, s.label);
});

test("AT1 (review M1): pressOk refuses a double click's second click and a held key's repeat", () => {
  assert.strictEqual(R.pressOk({ detail: 1 }), true);
  assert.strictEqual(R.pressOk({ detail: 0 }), true);          // a key press's click
  assert.strictEqual(R.pressOk({ detail: 2 }), false);
  assert.strictEqual(R.pressOk({ repeat: true }), false);
  assert.strictEqual(R.pressOk(undefined), true);
});

// ---------------------------------------------------------------- AT2 the stored switch
test("AT2: readPlanFirst: on/off stored, else the server default; unknown = on (review m6)", () => {
  const mem = (v) => ({ getItem: () => v, setItem: () => {} });
  assert.strictEqual(R.readPlanFirst(mem("off"), true), false);
  assert.strictEqual(R.readPlanFirst(mem("on"), false), true);
  for (const junk of [null, "", "OFF", "false", "0", "yes"]) {
    assert.strictEqual(R.readPlanFirst(mem(junk), false), false, String(junk));
    assert.strictEqual(R.readPlanFirst(mem(junk), true), true, String(junk));
    assert.strictEqual(R.readPlanFirst(mem(junk), undefined), true, String(junk));
  }
  assert.strictEqual(R.readPlanFirst({ getItem: () => { throw new Error("no"); } }, undefined), true);
  assert.strictEqual(R.readPlanFirst(null, false), false);
  const saved = {};
  assert.strictEqual(R.writePlanFirst({ setItem: (k, v) => { saved[k] = v; } }, false), true);
  assert.deepStrictEqual(saved, { "mll-gui.plan-first": "off" });
  assert.strictEqual(R.writePlanFirst({ setItem: () => { throw new Error("full"); } }, true), false);
});

test("the header's Plan first switch and the one in Settings show and change one choice", () => {
  const el = () => ({ attrs: {}, on: {}, setAttribute(k, v) { this.attrs[k] = v; }, addEventListener(t, f) { this.on[t] = f; } });
  const els = { "top-planfirst": el(), "planfirst-switch": el() }, file = path.join(STATIC, "runbutton.js");
  const saved = { document: globalThis.document, MLL: globalThis.MLL };
  globalThis.document = { getElementById: (id) => els[id] || null };
  globalThis.MLL = {};
  delete require.cache[require.resolve(file)];
  try {
    const S = require(file), seen = [];
    S.onPlanFirstChange((on) => seen.push(on));
    S.init();
    const both = () => Object.values(els).map((e) => [e.attrs["aria-checked"], e.attrs["data-off"]].join());
    assert.deepStrictEqual(both(), ["true,false", "true,false"]);
    els["top-planfirst"].on.click();
    assert.deepStrictEqual(both(), ["false,true", "false,true"]);
    assert.ok(els["top-planfirst"].title.startsWith("Plan first: off") && els["top-planfirst"].title === els["planfirst-switch"].title);
    els["planfirst-switch"].on.click();
    assert.deepStrictEqual([both(), seen], [["true,false", "true,false"], [false, true]]);
  } finally {
    for (const k of ["document", "MLL"]) if (saved[k] === undefined) delete globalThis[k]; else globalThis[k] = saved[k];
    delete require.cache[require.resolve(file)];
  }
});

test("the Status page's Plan first line follows the switch", () => {
  const A = require(path.join(STATIC, "advanced.js")), p = {};
  A.paintPlanFirst(false, p);
  assert.ok(p.className === "warn" && p.textContent.startsWith("Plan first: off in this browser."));
  A.paintPlanFirst(true, p);
  assert.ok(p.className === "muted" && p.textContent.startsWith("Plan first: on."));
  A.paintPlanFirst(true, null);                          // another page is shown
});

// ---------------------------------------------------------------- AT5 static
const read = (f) => fs.readFileSync(path.join(STATIC, f), "utf8");

test("AT5: no two-button plan flow is left; the switch sits after Dark (0.53.0: in Settings, Look then Running)", () => {
  for (const f of fs.readdirSync(STATIC).filter((x) => x.endsWith(".js"))) {
    const s = read(f);
    assert.ok(!s.includes("Confirm and run") && !s.includes("Confirm and open"), f);
  }
  const html = read("index.html");
  const a = html.indexOf('id="theme-switch"'), b = html.indexOf('id="planfirst-switch"');
  assert.ok(a > 0 && b > a, "planfirst after theme");
  assert.ok(/id="planfirst-switch"[^>]*role="switch"|role="switch"[^>]*id="planfirst-switch"/.test(html));
  assert.ok(html.indexOf("/header.js") < html.indexOf("/runbutton.js") && html.indexOf("/runbutton.js") < html.indexOf("/catalogue.js"));
});

// ---------------------------------------------------------------- AT6 bodies: skip_plan only from a flow's own button
// 0.34.2: menus, the Map panel and keys now skip through shell.consoleRun with Plan
// first off (pinned in v0342.test.js); shellDo alone and a typed line still never skip, and no raw skip_plan literal is
// built outside advanced.withSkip
test("AT6: skip_plan only when asked; never from shellDo or a typed line; only through withSkip (review M2; G3 2026-12-07)", async () => {
  const A = M.advanced, N = M.newAnalysis;
  assert.deepStrictEqual(A.withSkip({ a: 1 }, true), { a: 1, skip_plan: true });
  for (const v of [false, undefined, "true", 1]) assert.ok(!("skip_plan" in A.withSkip({ a: 1 }, v)), String(v));
  assert.strictEqual(N.listPlanBody({ targets_text: "x m" }, [], true).skip_plan, true);
  assert.ok(!("skip_plan" in N.listPlanBody({ targets_text: "x m" }, [])));
  const bodies = [];
  const deps = { api: async (m, p, b) => { bodies.push([p, b]); return { status: 200, data: { token: "t", plan: { targets: [] } } }; },
                 watchJob: async () => ({}), keylessResult: () => {} };
  await N.endpointFlow({ base_url: "https://x.test/v1", model: "m", no_key: true }, true, [], deps, null, true);
  await N.endpointFlow({ base_url: "https://x.test/v1", model: "m", no_key: true }, true, [], deps, null);
  assert.deepStrictEqual(bodies.map(([p, b]) => [p, b.skip_plan === true]), [["/api/plan", true], ["/api/plan", false]]);
  // the shell/consoleRun path, with Plan first off: its plan body never skips
  R.setPlanFirst(false, false);
  try {
    const seen = [];
    const st = M.newShell();
    await M.shellDo({ path: ["drift"], values: { pid: "0123456789ab" }, route: "plan" }, [], {
      api: async (m, p, b) => { seen.push([p, b]); return { status: 200, data: { token: "t", plan: { targets: [] }, cmdline: "mll drift" } }; },
      consoleEntry: (e) => Object.assign({ id: 1 }, e), state: st, nodes: { plan: () => ({}), refusal: () => ({}), dryrun: () => ({}) },
      watchJob: async () => ({}) });
    assert.deepStrictEqual(seen.map(([p, b]) => [p, "skip_plan" in b]), [["/api/plan", false]]);
  } finally { R.setPlanFirst(true, false); }
  for (const f of ["shell.js", "contextmenu.js", "map.js", "workspace.js"]) assert.ok(!read(f).includes("skip_plan"), f);
  for (const f of ["advanced.js", "tab_chat.js"]) assert.ok(read(f).includes("skip_plan"), f);   // 0.32.0: newanalysis.js through withSkip
  // 0.32.0 (owner): the shell bar runs only the plan it showed (expect_plan), never a plain skip
  assert.deepStrictEqual(M.shellRequest({ path: ["drift"], values: {}, route: "plan" }, ["a"]).body.skip_plan, undefined);
  const seen = M.shellRequest({ path: ["drift"], values: {}, route: "plan" }, ["a"], "d".repeat(64)).body;
  assert.deepStrictEqual([seen.skip_plan, seen.expect_plan], [true, "d".repeat(64)]);
});

// ----------------------------------------------------------------: no Stop without an id; in flight = disabled
test("review m1/m2: keyless-wait and run in flight are disabled, never Stop or Run", () => {
  assert.deepStrictEqual([st({ pending: "keyless-wait" }).label, st({ pending: "keyless-wait" }).action, st({ pending: "keyless-wait" }).disabled],
                         ["Keyless check…", "none", true]);
  assert.deepStrictEqual([st({ pending: "run" }).label, st({ pending: "run", kind: "remove" }).label], ["Starting…", "Removing…"]);
  assert.strictEqual(st({ pending: "run", token: "t", shown: true, armed: true }).confirm, false);
  const adv = read("advanced.js"), na = read("newanalysis.js"), sh = read("shell.js");
  for (const s of [adv, na]) assert.ok(s.includes('"keyless-wait"') && s.includes('typeof id === "string"'));
  assert.ok(/state\.pending = "run";[\s\S]{0,240}\/api\/remove\/confirm/.test(adv), "doRemove in flight");
  assert.ok(sh.includes("if (shell.inflight) return") && sh.includes('shell.inflight = "plan"') && sh.includes("pending: shell.inflight || null"));
});
