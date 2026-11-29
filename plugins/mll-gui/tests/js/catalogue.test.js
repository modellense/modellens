// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// G8 lineage (render terminates and marks), G9 N2 reloads, filtering and the virtual window.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const { M } = require("./load.js");

const m = (id, parent, extra) => Object.assign({ model_id: id, kind: "file", family: "f", name: id, location: "/x",
  updated_at: "2026-11-21T00:00:00+00:00", parent_model_id: parent || null, parent_missing: false }, extra || {});
const hex = (i) => i.toString(16).padStart(12, "0");

test("children indented under parents", () => {
  const rows = M.buildTree([m(hex(1)), m(hex(2), hex(1)), m(hex(3), hex(2)), m(hex(4))]);
  assert.deepStrictEqual(rows.map((r) => [r.model.model_id, r.depth, r.mark]),
    [[hex(1), 0, null], [hex(2), 1, null], [hex(3), 2, null], [hex(4), 0, null]]);
});

test("missing parent shows (removed)", () => {
  const rows = M.buildTree([m(hex(5), hex(99), { parent_missing: true })]);
  assert.strictEqual(rows[0].depth, 0);
  assert.strictEqual(rows[0].mark, "(removed)");
});

test("a cycle terminates and is marked", () => {
  const rows = M.buildTree([m(hex(1), hex(2)), m(hex(2), hex(1)), m(hex(3))]);
  assert.strictEqual(rows.length, 3);
  assert.ok(rows.some((r) => r.mark === "…(cycle)"));
});

test("a 1000-deep chain is cut at MAX_DEPTH with …(deeper)", () => {
  const ms = [];
  for (let i = 1; i <= 1000; i++) ms.push(m(hex(i), i > 1 ? hex(i - 1) : null));
  const rows = M.buildTree(ms);
  assert.ok(rows.length <= 1000);
  assert.ok(Math.max(...rows.map((r) => r.depth)) <= M.MAX_DEPTH);
  assert.ok(rows.some((r) => r.mark === "…(deeper)"));
});

test("flat when lineage is off; filters by ID prefix, name, family, location, kind", () => {
  const ms = [m(hex(1)), m(hex(2), hex(1), { name: "Qwen", family: "qwen2", kind: "endpoint", location: "http://h/v1" })];
  assert.strictEqual(M.buildTree(ms, { lineage: false }).every((r) => r.depth === 0), true);
  assert.deepStrictEqual(M.filterModels(ms, { q: "qwen" }).map((x) => x.model_id), [hex(2)]);
  assert.deepStrictEqual(M.filterModels(ms, { q: hex(1) }).map((x) => x.model_id), [hex(1)]);
  assert.deepStrictEqual(M.filterModels(ms, { kind: "endpoint" }).map((x) => x.model_id), [hex(2)]);
  assert.deepStrictEqual(M.filterModels(ms, { q: "http://h" }).map((x) => x.model_id), [hex(2)]);
});

test("virtual window renders only visible rows of 5000", () => {
  const w = M.virtualWindow(5000, 2400, 24, 480);
  assert.ok(w.end - w.start <= 40 && w.start >= 90 && w.start <= 100);
  assert.deepStrictEqual(M.virtualWindow(3, 0, 24, 480), { start: 0, end: 3 });
});

function deferred() { let r; const p = new Promise((res) => { r = res; }); return { p, r }; }

test("N2: one request in flight, one queued; older answers dropped; errors keep the list", async () => {
  const calls = [];
  const applied = [];
  const errors = [];
  const fetchFn = () => { const d = deferred(); calls.push(d); return d.p; };
  const reload = M.makeReloader(fetchFn, (data) => applied.push(data), (msg) => errors.push(msg));
  const a = reload(); reload(); reload();          // the 2nd and 3rd collapse into one queued reload
  assert.strictEqual(calls.length, 1);
  calls[0].r({ status: 200, data: "one" });
  await new Promise((res) => setImmediate(res));
  assert.strictEqual(calls.length, 2);
  calls[1].r({ status: 429, data: { error: "busy" } });
  await a;
  assert.deepStrictEqual(applied, ["one"]);
  assert.deepStrictEqual(errors, ["list not refreshed (HTTP 429)"]);
  const c = reload();
  assert.strictEqual(calls.length, 3);
  calls[2].r({ status: 200, data: "three" });
  await c;
  assert.deepStrictEqual(applied, ["one", "three"]);
});

test("N2: an answer older than the newest applied is dropped", async () => {
  const calls = [];
  const applied = [];
  const fetchFn = () => { const d = deferred(); calls.push(d); return d.p; };
  const st = M.makeReloader(fetchFn, (d) => applied.push(d), () => {});
  const seq = st.seqForTest ? st : null;
  assert.ok(typeof M.acceptAnswer === "function");
  assert.strictEqual(M.acceptAnswer(5, 4), false);
  assert.strictEqual(M.acceptAnswer(5, 6), true);
  void seq;
});
