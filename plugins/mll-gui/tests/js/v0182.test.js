// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.18.2: backlog 164 (the sticky `i` hint, the splash's height classes) and R2's member marks.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const path = require("path");
const { M, STATIC } = require("./load.js");
require(path.join(STATIC, "map.js"));
require(path.join(STATIC, "splash.js"));
require(path.join(STATIC, "dupes.js"));

test("164 the `i` summary stays through hovers and the same selection; Esc, another `i` or a new selection drop it", () => {
  const n = M.map.nextSticky;
  let s = n(null, { type: "i", summary: "3 models" });
  assert.strictEqual(s, "3 models");
  assert.strictEqual(n(s, { type: "hover" }), s);
  assert.strictEqual(n(s, { type: "select", same: true }), s);
  assert.strictEqual(n(s, { type: "select", same: false }), null);
  assert.strictEqual(n(s, { type: "escape" }), null);
  assert.strictEqual(n(s, { type: "i", summary: "3 models" }), null);
  assert.strictEqual(n(null, { type: "i", summary: null }), null);          // no selection: nothing to show
});

test("164 the splash boot log shrinks under 720 px and hides under 600 px", () => {
  const z = M.splash.logSizes;
  assert.deepStrictEqual(z(900), []);
  assert.deepStrictEqual(z(720), []);
  assert.deepStrictEqual(z(719), ["short"]);
  assert.deepStrictEqual(z(600), ["short"]);
  assert.deepStrictEqual(z(599), ["short", "tiny"]);
  assert.deepStrictEqual(z(0), []);
  assert.deepStrictEqual(z(undefined), []);
});

test("R2 member marks name the kept member's detail", () => {
  const A = "aaaaaaaaaaa1", B = "aaaaaaaaaaa2", C = "aaaaaaaaaaa3";
  const [d] = M.dupes.dupSets({ duplicates: [{ label: "x", kind: "endpoint", kept: A, members: [A, B, C], held: [C],
                                         fields: { [A]: 18, [B]: 3, [C]: 1 } }] });
  assert.strictEqual(M.dupes.memberMark(d, A), "kept (most detail, 18 fields)");
  assert.strictEqual(M.dupes.memberMark(d, B), "duplicate: Deduplicate removes it (3 fields)");
  assert.strictEqual(M.dupes.memberMark(d, C), "kept (has children, 1 field)");
  assert.deepStrictEqual(M.dupes.dedupeIds([d], null), [B]);
});
