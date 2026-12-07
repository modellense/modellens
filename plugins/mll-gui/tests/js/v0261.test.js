// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.26.1 (plan): the one Plan/Run button placed in the pages (stepbutton.js), the
// workspace's Remove…, and a guard that no "(plan first)" button or second confirm button is left outside the shared modules.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const path = require("path");
const { M, h, STATIC } = require("./load.js");
const RB = M.runButton, SB = M.stepButton;

// ---------------------------------------------------------------- AT1 runButton.state for a page's own two-step flow
test("AT1: kind step: first label → busy → arming → Apply (confirm) → running Stop; never Run now", () => {
  const L = { first: "Dry run", busy: "Dry run…", run: "Apply", running: "Applying…", again: "Dry run again" };
  const s = (x) => RB.state(Object.assign({ kind: "step", labels: L, planFirst: false, canSkip: true }, x));
  assert.deepStrictEqual([s({}).label, s({}).action], ["Dry run", "plan"]);
  assert.strictEqual(s({}).confirm, false);                                     // never Run now, Plan first off or not
  assert.deepStrictEqual([s({ pending: "plan" }).label, s({ pending: "plan" }).disabled], ["Dry run…", true]);
  const arming = s({ token: "t", shown: false });
  assert.deepStrictEqual([arming.label, arming.disabled, arming.arming], ["Apply", true, true]);   // no "Show" step: the review is on the page
  const armed = s({ token: "t", armed: true });
  assert.deepStrictEqual([armed.label, armed.action, armed.confirm], ["Apply", "run", true]);
  assert.strictEqual(s({ pending: "run" }).label, "Applying…");
  assert.deepStrictEqual([s({ running: true }).label, s({ running: true }).action], ["Stop", "stop"]);
  assert.strictEqual(s({ refused: true }).label, "Dry run again");
  assert.strictEqual(s({ token: "t", armed: true, labels: Object.assign({}, L, { cls: "danger" }) }).cls, "danger");
});

test("AT1 (review m2): kind step honours the typed count; default labels", () => {
  const s = RB.state({ kind: "step", token: "t", armed: true, typedNeeded: true, typedOk: false, labels: { run: "Remove 2 sessions" } });
  assert.deepStrictEqual([s.label, s.disabled, s.title], ["Remove 2 sessions", true, "type the number first"]);
  const ok = RB.state({ kind: "step", token: "t", armed: true, typedNeeded: true, typedOk: true, labels: { run: "Remove 2 sessions" } });
  assert.strictEqual(ok.action, "run");
  assert.deepStrictEqual(RB.stepLabels(null), { first: "Dry run", busy: "Dry run…", run: "Apply", running: "Applying…", again: "Dry run again", cls: "primary" });
});

// ---------------------------------------------------------------- fakes for the flows
function fakes(replies, opts) {
  const calls = [], entries = [];
  let nextEntry = 1;
  const cs = { open: true, shown: null, entries };
  const deps = {
    api: async (method, url, body) => { calls.push({ method, url, body: JSON.parse(JSON.stringify(body || null)) }); const r = replies[url]; return typeof r === "function" ? r(body) : (r || { status: 500, data: {} }); },
    consoleEntry: (e) => { const id = nextEntry++; entries.push({ id, stale: false, title: e.title }); cs.shown = id; return { id }; },
    consoleState: () => cs, watchJob: async (id) => { calls.push({ watch: id }); return { ok: true }; },
    adv: Object.assign({}, M.advanced, { keySet: async () => (opts && "keySet" in opts ? opts.keySet : true) }),
    el: h, planFirst: () => !(opts && opts.planFirstOff), stopJob: (id) => calls.push({ stop: id }), show: () => {},
  };
  return { deps, calls, cs, entries };
}
const PLAN = { targets: [{ requests_min: 3, requests_max: 3 }] };

// ---------------------------------------------------------------- AT2 plan flow
test("AT2: plan → token → armed → /api/confirm with the token only → job followed → onDone", async () => {
  const { deps, calls } = fakes({ "/api/plan": { status: 200, data: { token: "T1", plan: PLAN, cmdline: "mll drift x" } },
                                  "/api/confirm": { status: 200, data: { job: "J1", cmdline: "mll drift x" } } });
  let done = 0;
  const fl = SB.makeFlow("plan", { path: ["drift"], values: () => ({ pid: "abc123abc123" }), onDone: () => { done++; } }, deps);
  assert.strictEqual(fl.state().label, "Plan");
  await fl.press();
  assert.deepStrictEqual(calls[0], { method: "POST", url: "/api/plan", body: { path: ["drift"], values: { pid: "abc123abc123" }, acks: [] } });
  assert.strictEqual(fl.state().label, "Run: 3 requests");
  assert.strictEqual(fl.state().disabled, true);                       // arming
  fl.arm();
  assert.strictEqual(fl.state().action, "run");
  await fl.press();
  assert.deepStrictEqual(calls[1], { method: "POST", url: "/api/confirm", body: { token: "T1" } });
  assert.deepStrictEqual(calls[2], { watch: "J1" });
  assert.strictEqual(done, 1);
  assert.strictEqual(fl.state().label, "Plan");
});

test("AT2: Plan first off → one /api/plan with skip_plan; a run at once follows the job", async () => {
  const { deps, calls } = fakes({ "/api/plan": { status: 200, data: { ran: true, job: "J2", plan: PLAN } } }, { planFirstOff: true });
  let done = 0;
  const fl = SB.makeFlow("plan", { path: ["free", "update"], values: () => ({}), onDone: () => { done++; } }, deps);
  assert.strictEqual(fl.state().label, "Run now");
  await fl.press();
  assert.strictEqual(calls[0].body.skip_plan, true);
  assert.deepStrictEqual(calls[1], { watch: "J2" });
  assert.strictEqual(done, 1);                                          // review m4: Free re-reads its rows after an Update
});

test("AT2: a 409 with warnings shows ticks and blocks Run; the ticks go on the next plan", async () => {
  let n = 0;
  const { deps, calls } = fakes({ "/api/plan": () => (++n === 1 ? { status: 409, data: { warnings: [{ id: "W2", text: "x" }], plan: PLAN } }
                                                                    : { status: 200, data: { token: "T", plan: PLAN } }) });
  const fl = SB.makeFlow("plan", { path: ["drift"], values: () => ({ pid: "p" }) }, deps);
  await fl.press();
  assert.strictEqual(fl.state().label, "Tick the warning to run");          // 0.32.0 (owner): singular for one warning
  assert.strictEqual(fl.state().disabled, true);
  fl.tick(["W2"]);
  assert.strictEqual(fl.state().label, "Plan");
  await fl.press();
  assert.deepStrictEqual(calls[1].body.acks, ["W2"]);
  assert.strictEqual(fl.f.token, "T");
});

test("AT2: a refusal clears the token; Run stays off until the console shows the plan", async () => {
  const { deps, cs } = fakes({ "/api/plan": { status: 200, data: { token: "T", plan: PLAN } }, "/api/confirm": { status: 409, data: { error: "changed" } } });
  const fl = SB.makeFlow("plan", { path: ["drift"], values: () => ({ pid: "p" }) }, deps);
  await fl.press(); fl.arm();
  cs.shown = 99;
  assert.strictEqual(fl.state().action, "show");                        // R1: the plan must be on screen first
  cs.shown = fl.f.entry;
  await fl.press();
  assert.strictEqual(fl.f.token, null);
  assert.strictEqual(fl.state().label, "Plan again");
});

test("AT2 (review M1): a change in the form drops the token and the drawn review; Run never gets the old token", async () => {
  const { deps, calls } = fakes({ "/api/plan": { status: 200, data: { token: "T", plan: PLAN } } });
  let cleared = 0;
  const fl = SB.makeFlow("plan", { path: ["drift"], values: () => ({ pid: "p" }), onStale: () => { cleared++; } }, deps);
  await fl.press(); fl.arm();
  assert.strictEqual(fl.stale(), true);
  assert.strictEqual(cleared, 1);
  assert.strictEqual(fl.state().label, "Plan");
  assert.ok(!calls.some((c) => c.url === "/api/confirm"));
  assert.strictEqual(fl.stale(), false);                                // nothing held: nothing to drop
});

test("AT3: a probe runs the keyless check, awaits its job, then plans with the check's token", async () => {
  const { deps, calls } = fakes({ "/api/keyless": { status: 200, data: { job: "K1", check: "C1", location: "https://x/v1", cmdline: "mll probe --no-key" } },
                                  "/api/keyless/C1": { status: 200, data: { result: { ok: true } } },
                                  "/api/plan": { status: 200, data: { token: "T", plan: PLAN } } });
  const values = { base_url: "https://x/v1", model: "m" };
  const fl = SB.makeFlow("plan", { path: ["probe"], values: () => values }, deps);
  await fl.press();
  assert.deepStrictEqual(calls.map((c) => c.url || c.watch), ["/api/keyless", "K1", "/api/keyless/C1", "/api/plan"]);
  assert.deepStrictEqual(calls[3].body, M.advanced.planBody({ path: ["probe"], label: "probe" }, values, [], true, "C1"));
  await fl.press();                                                     // Show plan (console) → no request
  fl.stale();
  const fakeNoKey = fakes({ "/api/plan": { status: 200, data: { token: "T", plan: PLAN } } }, { keySet: false });
  const g = SB.makeFlow("plan", { path: ["probe"], values: () => values }, fakeNoKey.deps);
  await g.press();
  assert.deepStrictEqual(fakeNoKey.calls.map((c) => c.url), ["/api/plan"]);     // no key set: no keyless check
});

// ---------------------------------------------------------------- AT2 remove flow
test("AT2: remove: dry run → Show/Remove 1 profile → /api/remove/confirm; never skipped", async () => {
  const { deps, calls } = fakes({ "/api/remove/dry-run": { status: 200, data: { token: "R", count: 1, items: [] } },
                                  "/api/remove/confirm": { status: 200, data: { job: "J" } } }, { planFirstOff: true });
  const fl = SB.makeFlow("remove", { modelIds: () => ["abc123abc123"] }, deps);
  assert.strictEqual(fl.state().label, "Dry run");
  await fl.press();
  assert.deepStrictEqual(calls[0].body, { values: { model_ids: ["abc123abc123"] } });
  fl.arm();
  assert.deepStrictEqual([fl.state().label, fl.state().cls], ["Remove 1 profile", "danger"]);
  await fl.press();
  assert.deepStrictEqual(calls[1], { method: "POST", url: "/api/remove/confirm", body: { token: "R" } });
});

test("AT2 (review M2): removing the whole catalogue needs the typed count, only what was typed is sent", async () => {
  const { deps, calls } = fakes({ "/api/remove/dry-run": { status: 200, data: { token: "R", count: 2, whole_catalogue: true, items: [] } },
                                  "/api/remove/confirm": { status: 200, data: { job: "J" } } });
  const fl = SB.makeFlow("remove", { modelIds: () => ["aaaaaaaaaaaa", "bbbbbbbbbbbb"] }, deps);
  await fl.press(); fl.arm();
  assert.strictEqual(fl.input().typedNeeded, true);
  assert.strictEqual(fl.state().disabled, true);
  await fl.press();
  assert.strictEqual(calls.length, 1);
  fl.type("3");
  assert.strictEqual(fl.state().disabled, true);
  fl.type(" 2 ");
  await fl.press();
  assert.deepStrictEqual(calls[1].body, { token: "R", typed_count: " 2 " });
});

// ---------------------------------------------------------------- AT2 step flow
test("AT2: step: first → token → armed → second(token); a stale form never reaches second", async () => {
  const seen = [];
  const o = { labels: { first: "Dry run", run: "Apply" }, first: async (ctl) => { ctl.job("J9"); return "S1"; }, second: async (t) => { seen.push(t); } };
  const fl = SB.makeFlow("step", o, fakes({}).deps);
  await fl.press();
  assert.strictEqual(fl.f.token, "S1");
  fl.arm();
  assert.strictEqual(fl.state().label, "Apply");
  fl.stale();
  assert.strictEqual(fl.state().label, "Dry run");
  await fl.press(); fl.arm(); await fl.press();
  assert.deepStrictEqual(seen, ["S1"]);
  const g = SB.makeFlow("step", { first: async () => null, second: async () => {} }, fakes({}).deps);
  await g.press();
  assert.strictEqual(g.state().label, "Dry run again");
});

test("AT2: step with a typed count passes what was typed to second; a change while the first step runs wins", async () => {
  const got = [];
  const fl = SB.makeFlow("step", { labels: () => ({ run: "Remove 2 sessions" }), typedCount: () => 2, first: async () => "P",
                                   second: async (t, ctl, typed) => { got.push([t, typed]); } }, fakes({}).deps);
  await fl.press(); fl.arm();
  assert.strictEqual(fl.state().disabled, true);
  fl.type("2");
  await fl.press();
  assert.deepStrictEqual(got, [["P", "2"]]);
});

test("AT2 (review M1): a form change while the first step runs makes its late result stale (step, plan, remove)", async () => {
  let release, cleared = 0;
  const slow = SB.makeFlow("step", { first: () => new Promise((r) => { release = r; }), second: async () => {}, onStale: () => { cleared++; } }, fakes({}).deps);
  const p = slow.press();
  assert.strictEqual(slow.stale(), true);                               // no hand-set state: pending alone counts
  assert.strictEqual(cleared, 1);
  release("LATE");
  await p;
  assert.strictEqual(slow.f.token, null);
  assert.strictEqual(slow.state().label, "Dry run");
  let rel2;
  const fk = fakes({ "/api/plan": () => new Promise((r) => { rel2 = r; }) });
  const pl = SB.makeFlow("plan", { path: ["drift"], values: () => ({ pid: "p" }) }, fk.deps);
  const q = pl.press();
  await Promise.resolve(); await Promise.resolve();
  assert.strictEqual(pl.stale(), true);
  rel2({ status: 200, data: { token: "OLD", plan: PLAN } });
  assert.deepStrictEqual(await q, { done: "stale" });
  assert.strictEqual(pl.f.token, null);
  let rel3;
  const fr = fakes({ "/api/remove/dry-run": () => new Promise((r) => { rel3 = r; }) });
  const rm = SB.makeFlow("remove", { modelIds: () => ["abc123abc123"] }, fr.deps);
  const w = rm.press();
  await Promise.resolve();
  rm.stale();
  rel3({ status: 200, data: { token: "OLD", count: 1 } });
  assert.deepStrictEqual(await w, { done: "stale" });
  assert.strictEqual(rm.f.token, null);
});

test("review m1/m2: a detached button ignores its old form; a failed removal never leaves the page", () => {
  const js = fs.readFileSync(path.join(STATIC, "stepbutton.js"), "utf8");
  assert.ok(/const drop = \(ev\) => \{ if \(!btn\.isConnected\) return;/.test(js));
  const ws = fs.readFileSync(path.join(STATIC, "workspace.js"), "utf8");
  assert.ok(ws.includes("if (!done || done.exit !== 0) return; reloadCatalogue();"));
});

test("AT2 (review m1): two flows on one page keep their own ticks and tokens", async () => {
  const a = fakes({ "/api/plan": { status: 200, data: { token: "A", plan: PLAN } } });
  const b = fakes({ "/api/plan": { status: 200, data: { token: "B", plan: PLAN } } });
  const fa = SB.makeFlow("plan", { path: ["free", "update"], values: () => ({}) }, a.deps);
  const fb = SB.makeFlow("plan", { path: ["probe"], values: () => ({ no_key: true }) }, b.deps);
  await fa.press(); await fb.press();
  assert.deepStrictEqual([fa.f.token, fb.f.token], ["A", "B"]);
  fa.stale();
  assert.deepStrictEqual([fa.f.token, fb.f.token], [null, "B"]);
});

// ---------------------------------------------------------------- AT4 guard
const OWN = new Set(["runbutton.js", "stepbutton.js"]);
// review m5: Prompt sets Remove… is one local request with the typed name (no plan, no dry run, no token)
const ALLOW = { "prompts.js": "typed name → Remove (no plan, no dry run)" };
test("AT4: no \"(plan first)\", \"Confirm and run\", \"Confirm and write\" or literal data-confirm outside the shared modules", () => {
  for (const f of fs.readdirSync(STATIC).filter((n) => n.endsWith(".js") && !OWN.has(n))) {
    const js = fs.readFileSync(path.join(STATIC, f), "utf8");
    for (const word of ["(plan first)", "Confirm and run", "Confirm and write"]) assert.ok(!js.includes(word), f + ": " + word);
    assert.ok(!/"data-confirm"\s*:/.test(js), f + ": a literal data-confirm attribute");
  }
  assert.ok(Object.keys(ALLOW).every((f) => fs.existsSync(path.join(STATIC, f))));
});

test("AT4: the pages use the one button; no request command sends the person to Commands from them", () => {
  const read = (f) => fs.readFileSync(path.join(STATIC, f), "utf8");
  const uses = { "free.js": ["M.stepButton.plan"], "watchlist.js": ["M.stepButton.plan"], "tab_history.js": ["M.stepButton.plan"],
                 "compare.js": ["M.stepButton.plan"], "tab_modify.js": ["M.stepButton.local"], "proxy.js": ["M.stepButton.local"],
                 "workspace.js": ["M.stepButton.remove"] };
  for (const [f, words] of Object.entries(uses)) for (const w of words) assert.ok(read(f).includes(w), f + " uses " + w);
  for (const f of ["free.js", "watchlist.js", "tab_history.js", "compare.js"]) {
    assert.ok(!/ctx\.advanced\(\s*\[\s*"(probe|drift|compare|free)"/.test(read(f)), f + ": no Commands detour for a request command");
    assert.ok(!/M\.advanced\.mount\(/.test(read(f)), f + ": no Commands form mounted in the page");
  }
  const tm = read("tab_modify.js");
  assert.strictEqual((tm.match(/M\.stepButton\.local\(/g) || []).length, 3);     // modify, edit search, directions
  assert.ok(!/stepButton\.plan\(/.test(tm), "modify never gets Run now");
});

test("AT4 (review n2): t (theme) stays inert while an armed step button is shown", () => {
  const armed = { disabled: false, getClientRects: () => [1], hasAttribute: () => false };
  const doc = { querySelectorAll: (sel) => (sel === "button[data-confirm]" ? [armed] : []) };
  assert.strictEqual(M.confirmPending(doc), true);
});

// ---------------------------------------------------------------- AT5 Remove… in the workspace, Remove both… in the menu
test("AT5: the workspace header has Remove… (danger) next to Copy ID; the row menu adds Remove both… with a second model", () => {
  const ws = fs.readFileSync(path.join(STATIC, "workspace.js"), "utf8");
  const head = ws.slice(ws.indexOf('text: "Copy ID"'), ws.indexOf('text: "Copy ID"') + 1500);
  assert.ok(/Remove…/.test(head) && /danger/.test(head) && /M\.stepButton\.remove\(/.test(head), "Remove… beside Copy ID");
  assert.ok(ws.includes("Remove both…") && /st\.second/.test(ws.slice(ws.indexOf("Remove both…") - 400, ws.indexOf("Remove both…"))));
  assert.ok(/#\/models\/list/.test(ws.slice(ws.indexOf("M.stepButton.remove("), ws.indexOf("M.stepButton.remove(") + 600)), "after the removal: back to the list");
});

test("AT6: stepbutton.js assigns only M.stepButton and draws through el()", () => {
  const js = fs.readFileSync(path.join(STATIC, "stepbutton.js"), "utf8");
  const assigned = (js.match(/\bM\.([A-Za-z_]+)\s*=(?!=)/g) || []).map((x) => x.replace(/\s*=$/, ""));
  assert.deepStrictEqual(Array.from(new Set(assigned)), ["M.stepButton"]);
  assert.ok(!/innerHTML|insertAdjacentHTML|setTimeout|setInterval|requestAnimationFrame/.test(js));
});
