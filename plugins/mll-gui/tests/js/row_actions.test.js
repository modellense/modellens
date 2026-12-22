// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// Free models, Watchlist: a row's Check stays in the row: plan → Run, the console only logs; Probe and the
// rest are in the "⋯" menu; the count's "no longer free" part is a button.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");
const { M, h, STATIC } = require("./load.js");
const SB = M.stepButton;

const PLAN = { targets: [{ requests_min: 1, requests_max: 1, credentials: { sent: false, reason: "--no-key" } }] };
function fakes(replies) {
  const calls = [], logged = [];
  const deps = {
    api: async (method, url, body) => { calls.push([url, body]); return replies[url] || { status: 500, data: {} }; },
    consoleEntry: (e, opts) => { logged.push([e.kind, opts]); return { id: logged.length }; },
    consoleState: () => ({ open: false, shown: null, entries: [] }),      // closed: the row must not need it
    watchJob: async (id, cmd, title, opts) => { logged.push(["job", opts]); return { job: id, exit: 0 }; },
    adv: Object.assign({}, M.advanced, { keySet: async () => true }), el: h, planFirst: () => true,
  };
  return { deps, calls, logged };
}
const opts = (over) => Object.assign({ path: ["free", "check"], values: () => ({ model: "m", source: "s" }), inline: { detail: {} } }, over);

test("inline: one press plans and sends nothing; Run is armed with the console closed; the console is only logged to", async () => {
  const { deps, calls, logged } = fakes({ "/api/plan": { status: 200, data: { token: "T", plan: PLAN, cmdline: "mll free check m" } },
                                          "/api/confirm": { status: 200, data: { job: "J", cmdline: "mll free check m" } } });
  let done = null;
  const fl = SB.makeFlow("plan", opts({ onDone: (d) => { done = d; } }), deps);
  await fl.press();
  assert.deepStrictEqual(calls.map((c) => c[0]), ["/api/plan"]);
  assert.ok(fl.f.view, "the plan is there to draw in the row");
  assert.strictEqual((await fl.press()).done, "disabled");               // a second press before arming runs nothing
  fl.arm();
  assert.strictEqual(fl.state().label, "Run: 1 request");
  await fl.press();
  assert.deepStrictEqual(calls.map((c) => c[0]), ["/api/plan", "/api/confirm"]);
  assert.deepStrictEqual(calls[1][1], { token: "T" });
  assert.strictEqual(done.job, "J");
  for (const [, o] of logged) assert.deepStrictEqual(o, { quiet: true });
});

test("inline: refusals are said in the row, not left at Planning…", async () => {
  const a = fakes({ "/api/plan": { status: 409, data: { error: "a job is running" } } });
  const fa = SB.makeFlow("plan", opts(), a.deps);
  await fa.press();
  assert.strictEqual(fa.f.msg, "Refused: a job is running");
  const c = fakes({ "/api/plan": { status: 422, data: { error: "the plan could not be read (exit 2)", stderr: "Usage: mll probe\n\nError: no key is bound to https://x" } } });
  const fc = SB.makeFlow("plan", opts(), c.deps);
  await fc.press();
  assert.strictEqual(fc.f.msg, "Refused: no key is bound to https://x");
  const b = fakes({ "/api/plan": { status: 200, data: { plan: { targets: [], refused: { plugin: "cost", reason: "over the cap" } } } } });
  const fb = SB.makeFlow("plan", opts(), b.deps);
  await fb.press();
  assert.strictEqual(fb.f.msg, "Refused: over the cap");
  assert.strictEqual(fb.f.token, null);
});

test("a flow without `inline` still needs its open console entry", async () => {
  const { deps } = fakes({ "/api/plan": { status: 200, data: { token: "T", plan: PLAN } } });
  const fl = SB.makeFlow("plan", opts({ inline: undefined }), deps);
  await fl.press();
  fl.arm();
  assert.notStrictEqual(fl.state().action, "run");
});

test("the row's sentence names the requests and that no credentials go", () => {
  const s = SB.planSentence({ plan: PLAN });
  assert.match(s, /^Sends 1 request; credentials: none/);
});

test("checkResult reads the check's own line only", () => {
  const L = (...t) => t.map((x) => ({ t: x }));
  assert.strictEqual(SB.checkResult(L("free check: a/b:free [openrouter] Nvidia: answered", "free check: 1 request sent")), "answered");
  assert.strictEqual(SB.checkResult(L("free check: a/b:free [openrouter] Nvidia: error: HTTP 429")), "error: HTTP 429");
  assert.strictEqual(SB.checkResult(L("something else")), "");
  assert.strictEqual(SB.checkResult(null), "");
});

test("a row: one main button, the rest in the menu; nothing to do = an empty cell", () => {
  const all = (n, tag) => (!n || typeof n !== "object" ? [] : (n.tag === tag ? [n] : []).concat((n.kids || []).flatMap((k) => all(k, tag))));
  const spec = { key: "k", name: "m", main: { text: "Check", title: "t" }, probe: { model: "m" }, items: [] };
  assert.deepStrictEqual(all(SB.rowCell(h, spec, 3), "button").map((b) => [b.props["data-act"], b.props["data-i"]]), [["main", "3"], ["menu", "3"]]);
  assert.strictEqual(all(SB.rowCell(h, { key: "k", name: "m", main: null, link: null, probe: null, items: [] }, 0), "button").length, 0);
  assert.strictEqual(all(SB.rowCell(h, { key: "k", name: "m", main: { none: true, text: "needs a key", title: "t" }, items: [] }, 0), "button").length, 0);
});

test("the count's second part is a button that toggles; without gone offers it is plain text", () => {
  const O = [{ model: "a", source: "s", status: "current" }, { model: "b", source: "s", status: "gone" }];
  let n = 0;
  const on = M.countNode(h, 0, O, { showGone: true }, () => { n++; });
  assert.strictEqual(on.kids[0], "1 current offer · ");
  assert.deepStrictEqual([on.kids[1].tag, on.kids[1].props.text, on.kids[1].props["aria-pressed"]], ["button", "1 no longer free", "true"]);
  on.kids[1].props.onclick();
  assert.strictEqual(n, 1);
  assert.strictEqual(M.countNode(h, 0, O, { showGone: false }, () => {}).kids[1].props.text, "1 no longer free (hidden)");
  assert.strictEqual(M.countNode(h, 0, O.slice(0, 1), { showGone: true }, () => {}).props.text, "1 current offer");
});

test("Last check: the newest of the keyed and the anonymous result, in words", () => {
  assert.strictEqual(M.checkText({}).text, "not checked");
  const both = { usable: { status: "yes", at: "2026-12-01" }, nokey: { outcome: "refused", at: "2026-12-08T10:00:00Z" } };
  assert.strictEqual(M.checkText(both).text, "needs a key · 2026-12-08");
  assert.strictEqual(M.checkText({ usable: { status: "yes", at: "2026-12-09" }, nokey: both.nokey }).text, "yes · 2026-12-09");
});

test("`mll free show` is copied only when nothing in it needs quoting", () => {
  assert.strictEqual(M.showCommand({ model: "a/b:free", source: "openrouter" }), "mll free show a/b:free --source openrouter");
  assert.strictEqual(M.showCommand({ model: "a; rm x", source: "openrouter" }), null);
  assert.strictEqual(M.showCommand({ model: "-x", source: "openrouter" }), null);
});

test("both views use the shared row; no Refresh button is left", () => {
  for (const f of ["free.js", "watchlist.js"]) {
    const s = fs.readFileSync(path.join(STATIC, f), "utf8");
    assert.ok(s.includes("M.stepButton.rows(") && s.includes('firstLabel: "Update listings"'), f);
    assert.ok(!/text: "Refresh"/.test(s), f);
  }
});

// ---- 2026-12-22
test("W1: Plan first off: a run the server started is followed even if the row was closed meanwhile; it counts as busy", async () => {
  let answer;
  const { deps, logged } = fakes({});
  deps.planFirst = () => false;
  deps.api = () => new Promise((ok) => { answer = ok; });
  const fl = SB.makeFlow("plan", opts(), deps);
  const p = fl.press();
  assert.strictEqual(fl.f.skipping, true);
  fl.stale();                                                // the form changed; what was sent cannot be taken back
  answer({ status: 200, data: { ran: true, job: "J", plan: PLAN, cmdline: "mll free check m" } });
  assert.strictEqual((await p).done, "ran");
  assert.ok(logged.some(([k]) => k === "job"));
  assert.strictEqual(fl.f.skipping, false);
});

test("W7: a lost request is said in the row", async () => {
  const { deps } = fakes({});
  deps.api = async () => { throw new Error("gone"); };
  const fl = SB.makeFlow("plan", opts(), deps);
  await assert.rejects(fl.press());
  assert.match(fl.f.msg, /^The request failed/);
});

test("W2-W5: the menu keeps its row by key; a remounted row is repainted; focus is never taken from another control", () => {
  const s = fs.readFileSync(path.join(STATIC, "stepbutton.js"), "utf8");
  assert.ok(s.includes("run: () => probe(s.key)") && !s.includes("specs[i] === s"));
  assert.ok(/function busy|const busy = \(a\) => Boolean\([^;]*skipping/.test(s));
  assert.ok(s.includes("live.add(a.c); a.c.paint();"));
  assert.ok(s.includes("focus: (key) => { if (!idle()) return;"));
});

test("W6: a refused or limited check says so in words, with mll's reason in the tooltip", () => {
  const c = (status, note) => M.checkText({ usable: { status, at: "2026-12-22T09:00:00Z", note } });
  assert.strictEqual(c("429", "HTTP 429: slow down").text, "rate limited · 2026-12-22");
  assert.ok(c("429", "HTTP 429: slow down").title.includes("HTTP 429: slow down"));
  assert.strictEqual(c("401").text, "key refused · 2026-12-22");
  assert.strictEqual(c("402").text, "payment needed · 2026-12-22");
  assert.strictEqual(c("429").cls, "warn");
});

test("Plan first off: a form change while planning drops the plan the server stopped at", async () => {
  let answer;
  const { deps, calls } = fakes({});
  deps.planFirst = () => false;
  deps.api = (method, url, body) => { calls.push([url, body]); return new Promise((ok) => { answer = ok; }); };
  const fl = SB.makeFlow("plan", opts(), deps);
  const p = fl.press();
  assert.strictEqual(fl.stale(), true);
  answer({ status: 200, data: { token: "OLD", plan: PLAN, stopped: "a warning" } });
  assert.strictEqual((await p).done, "stale");
  assert.strictEqual(fl.f.token, null);
  assert.strictEqual(calls.length, 1);
});
