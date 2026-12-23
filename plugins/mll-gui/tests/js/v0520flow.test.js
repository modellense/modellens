// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.52.0: Probe all of a skin, one plan and one run over every part, against a stand-in server.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const { M, h } = require("./load.js");
const N = M.newAnalysis, ns = N.state;

const plan = (n, max) => ({ command: "probe", targets: [{ provider: "openai", model: "m" + n, host_class: "public", credentials: { sent: false }, requests_max: max || 5, stages: [] }] });
// o: {parts, onPlan(n, body, count), onConfirm(n, count), onWatch(id, count)}: each may return a reply of its own
function world(o) {
  const w = { calls: [], ran: [], stopped: [], lines: [], open: 0, most: 0, plans: {}, confirms: 0, tokens: new Map(), last: 0 };
  const list = Array.from({ length: o.parts }, (_, i) => ({ n: i + 1, kind: "anonymous", count: 1, hosts: [{ host: "h" + i, lines: 1 }] }));
  const box = { append() {}, firstChild: null };
  M.$ = (id) => (id === "new-plan" || id === "new-acks" ? box : null);
  M.clear = (x) => x;
  M.el = (...a) => Object.assign(h(...a), { addEventListener() {}, append() {} });
  M.consoleEntry = () => ({ id: "e" });
  M.consoleState = () => ({ entries: [] });
  M.stopJob = async (id) => { w.stopped.push(id); };
  global.document = { querySelectorAll: () => (o.ticks || []).map((id) => ({ checked: true, getAttribute: () => id })) };
  M.api = async (method, url, body) => {
    w.calls.push(url);
    await null;
    if (url === "/api/probe-all/plan") {
      w.open++; w.most = Math.max(w.most, w.open);
      await null; await null;
      w.open--;
      const n = body.part, k = (w.plans[n] = (w.plans[n] || 0) + 1);
      assert.strictEqual(body.digest, "d1");
      const own = o.onPlan && o.onPlan(n, body, k);
      if (own) return own;
      const token = "t" + (++w.last);
      w.tokens.set(token, n);
      while (w.tokens.size > 16) w.tokens.delete(w.tokens.keys().next().value);        // the server keeps the newest 16
      return { status: 200, data: { plan: plan(n), token, warnings: [] } };
    }
    if (url === "/api/confirm") {
      const n = w.tokens.get(body.token), own = o.onConfirm && o.onConfirm(n, ++w.confirms);
      if (own) return own;
      if (!n) return { status: 409, data: { error: "token unknown, used or expired: plan again" } };
      w.tokens.delete(body.token);
      w.ran.push(n);
      return { status: 200, data: { job: "j" + n, cmdline: "" } };
    }
    if (/\/stop$/.test(url)) { w.stopped.push(url.split("/")[3]); return { status: 200, data: {} }; }
    if (url === "/api/status") return { status: 200, data: { run: o.slot || null } };
    return { status: 200, data: {} };
  };
  M.watchJob = async (id, cmdline, title, opts) => {
    opts.onEntry({ id: "log" });
    const own = o.onWatch && o.onWatch(id);
    if (own !== undefined) return own;
    return { exit: 0, stopped: w.stopped.includes(id) };
  };
  M.advanced = Object.assign({}, M.advanced, { planEntryNodes: () => h("div"), errorNodes: () => h("div"), loadLists: null });
  Object.assign(ns, { mode: "all", token: null, plans: null, planDigest: null, warnings: [], job: null, seq: null, end: null, busy: null, result: null, run: null, drawn: null, refused: false, stopping: false,
    view: { parts: () => ({ digest: "d1", list }), update: () => false, lines: (ls) => w.lines.push(...ls), shown() {} } });
  return w;
}
const idle = () => assert.deepStrictEqual([ns.job, ns.seq, ns.run, ns.busy, ns.stopping], [null, null, null, null, false]);

test("AT7 twenty parts: planned four at a time, each run once and in order; a token the server dropped is planned again", async () => {
  const w = world({ parts: 20 });
  await N.planAll();
  assert.strictEqual(w.most, 4);
  assert.strictEqual(ns.token, "all");
  assert.strictEqual(w.ran.length, 0);                                    // nothing runs before Run
  const e = await N.runAll();
  assert.deepStrictEqual(w.ran, Array.from({ length: 20 }, (_, i) => i + 1));
  assert.ok(Object.values(w.plans).every((k) => k <= 2) && Object.values(w.plans).some((k) => k === 2));
  assert.deepStrictEqual(N.endText(e), { ok: true, text: "Finished." });
  assert.deepStrictEqual([w.lines[0], w.lines[1]], [{ batch: 1 }, { batch: 1, end: "whole" }]);
  assert.strictEqual(ns.result, "done");
  idle();
  assert.strictEqual(await N.runAll(), null);                             // one approval, one run
  assert.strictEqual(w.ran.length, 20);
});

test("AT7 a part whose plan grew is not run and is named; the others run", async () => {
  const w = world({ parts: 3, onConfirm: (n) => (n === 2 ? { status: 409, data: { error: "the plan changed; review it again" } } : null),
                    onPlan: (n, b, k) => (n === 2 && k === 2 ? { status: 200, data: { plan: plan(2, 99), token: "grown", warnings: [] } } : null) });
  await N.planAll();
  const e = await N.runAll();
  assert.deepStrictEqual(w.ran, [1, 3]);
  assert.deepStrictEqual(e.left.map((x) => x.p.n), [2]);
  assert.match(e.left[0].why, /no longer the one you approved/);
  assert.strictEqual(N.endText(e).ok, false);
  idle();
});

test("AT7 Stop: between parts, while a part runs, and while a part is planned again", async () => {
  let w = world({ parts: 4, onWatch: (id) => { if (id === "j2") ns.seq.stop = true; return undefined; } });
  await N.planAll();
  let e = await N.runAll();
  assert.deepStrictEqual(w.ran, [1, 2]);
  assert.strictEqual(N.endText(e).text, "Stopped in batch 2 of 4.");
  idle();
  w = world({ parts: 3, onConfirm: (n) => { if (n === 1) ns.seq.stop = true; return null; } });      // pressed while the job starts
  await N.planAll();
  e = await N.runAll();
  assert.deepStrictEqual([w.ran, w.stopped], [[1], ["j1"]]);
  idle();
  w = world({ parts: 3, onConfirm: (n, k) => (k === 1 ? { status: 409, data: { error: "token unknown, used or expired: plan again" } } : null),
              onPlan: (n, b, k) => { if (k === 2) ns.seq.stop = true; return null; } });
  await N.planAll();
  e = await N.runAll();
  assert.deepStrictEqual([w.ran, w.confirms, e.stopped], [[], 1, true]);                             // nothing was started
  idle();
});

test("AT7 a job the page lost, or a slot something else took, ends the run once instead of refusing part after part", async () => {
  let w = world({ parts: 5, onWatch: (id) => (id === "j2" ? null : undefined) });
  await N.planAll();
  let e = await N.runAll();
  assert.deepStrictEqual([w.ran, e.lost], [[1, 2], { n: 2, id: "j2" }]);
  assert.strictEqual(N.endText(e).text, "This page lost track of batch 2: it may still be running. Batches 3 to 5 were not run.");
  idle();
  w = world({ parts: 5, onConfirm: (n) => (n === 3 ? { status: 409, data: { error: "a job is running (stop it or wait for it)" } } : null) });
  await N.planAll();
  e = await N.runAll();
  assert.deepStrictEqual([w.ran, w.confirms, e.left.length], [[1, 2], 3, 0]);
  assert.strictEqual(N.endText(e).text, "Ended early: something else is running. Batches 3 to 5 were not run.");
  idle();
});

test("AT7 a start whose reply was lost may have started: it is said, its Stop finds the job, and it stays until it is settled", async () => {
  const o = { parts: 3, slot: { id: "0a", path: ["probe"], state: "running" }, onConfirm: (n) => (n === 2 ? { status: 0, data: {} } : null) }, w = world(o);
  await N.planAll();
  const e = await N.runAll();
  assert.deepStrictEqual([w.ran, e.lost, e.busy, ns.result], [[1], { n: 2, id: null }, null, "early"]);
  assert.match(N.endText(e).text, /batch 2 was started: it may be running\. Batch 3 was not run\.$/);
  N.changed();
  assert.strictEqual(ns.end, e);                                          // a changed choice does not take the Stop away
  assert.strictEqual(await N.stopLost(e.lost), "Stop sent");
  assert.deepStrictEqual(w.stopped, ["0a"]);
  o.slot = { id: "0b", path: ["drift"], state: "running" };
  assert.strictEqual(await N.stopLost(e.lost), "Nothing is running");     // never something else's job
  e.lost.over = true;
  N.changed();
  assert.strictEqual(ns.end, null);
  idle();
});

test("AT7 warnings: ticked once, the same button runs the plan that is shown; only the parts with a warning are planned again", async () => {
  const warning = { id: "W3", text: "the key goes to a new host" }, id = M.ackId(warning), o = { parts: 3 };
  o.onPlan = (n, b) => (n === 2 && !(b.acks || []).includes(id) ? { status: 409, data: { plan: plan(2), warnings: [warning] } } : null);
  const w = world(o);
  await N.planAll();
  assert.strictEqual(ns.token, null);
  assert.strictEqual(M.runButton.state(Object.assign(N.runInput(), { ticked: 0 })).action, "none");
  const st = M.runButton.state(Object.assign(N.runInput(), { ticked: 1 }));
  assert.strictEqual(st.action, "skip");
  assert.match(st.label, /^Run: /);
  o.ticks = [id];
  const e = await N.runAll();
  assert.deepStrictEqual([w.ran, w.plans], [[1, 2, 3], { 1: 1, 2: 2, 3: 1 }]);
  assert.strictEqual(N.endText(e).ok, true);
  idle();
});

test("AT7 a choice changed while the parts are planned drops the plans; a picture that fails never ends or fakes a run", async () => {
  let w = world({ parts: 8, onPlan: (n) => { if (n === 3) ns.gen++; return null; } });
  await N.planAll();
  assert.deepStrictEqual([ns.token, ns.plans, await N.runAll(), w.ran], [null, null, null, []]);
  assert.ok(Object.keys(w.plans).length < 8);
  w = world({ parts: 2 });
  await N.planAll();
  ns.view.lines = () => { throw new Error("no picture"); };
  assert.strictEqual(N.endText(await N.runAll()).ok, true);
  assert.deepStrictEqual(w.ran, [1, 2]);
  idle();
});

test("AT7 following a job: one lost read is asked again, only for a caller that wants it", () => {
  const src = require("fs").readFileSync(require("path").join(require("./load.js").STATIC, "drawer.js"), "utf8");
  assert.match(src, /r\.status === 0 && opts && opts\.again === true && !lost/);
});
