// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.56.0 (mll-modify 0.2.0, plan item I): the Original | Abliterated switch in a model's header, shown only for
// an abliterate child or the parent of one; links to the other profile. DOM-free (fake h), loaded in index.html order.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const { M, h } = require("./load.js");

const P = "aaaaaaaaaaaa", C = "bbbbbbbbbbbb", Q = "cccccccccccc";
const child = { model_id: C, lineage: { parent_model_id: P, parent_missing: false, modifier: "abliterate", children: [] } };
const parent = { model_id: P, lineage: { parent_model_id: null, children: [
  { model_id: Q, field: "lineage.parent", modifier: "quantize" }, { model_id: C, field: "lineage.parent", modifier: "abliterate" }] } };

test("ablPair: an abliterate child points back to its parent", () => {
  assert.deepStrictEqual(M.ablPair(child), { original: P, abliterated: C, current: "abliterated" });
});

test("ablPair: a parent with an abliterate child points to it (the newest by created_at, not list order)", () => {
  assert.deepStrictEqual(M.ablPair(parent), { original: P, abliterated: C, current: "original" });
  const kid = (id, at) => ({ model_id: id, field: "lineage.parent", modifier: "abliterate", created_at: at });
  // list order is by updated_at: a re-gated older child comes last, yet the newer one is still shown
  const two = { model_id: P, lineage: { children: [kid(C, "2026-12-21T10:00:00+00:00"), kid(Q, "2026-12-20T09:00:00+00:00")] } };
  assert.strictEqual(M.ablPair(two).abliterated, C);
  const same = { model_id: P, lineage: { children: [kid(Q, "2026-12-21T10:00:00+00:00"), kid(C, "2026-12-21T10:00:00+00:00")] } };
  assert.strictEqual(M.ablPair(same).abliterated, Q);          // a tie: the larger model ID
});

test("ablPair: no switch for other lineage, a removed parent, a base_profile link or a bad id", () => {
  assert.strictEqual(M.ablPair({ model_id: C, lineage: { parent_model_id: P, modifier: "weight_edit", children: [] } }), null);
  assert.strictEqual(M.ablPair({ model_id: C, lineage: { ...child.lineage, parent_missing: true } }), null);
  assert.strictEqual(M.ablPair({ model_id: P, lineage: { children: [{ model_id: C, field: "lineage.base_profile", modifier: "abliterate" }] } }), null);
  assert.strictEqual(M.ablPair({ model_id: P, lineage: { children: [{ model_id: "<x>", field: "lineage.parent", modifier: "abliterate" }] } }), null);
  assert.strictEqual(M.ablPair({ model_id: P }), null);
  assert.strictEqual(M.renderAblSwitch(h, null), null);
});

test("renderAblSwitch: the current side is marked, the other is a link to its Overview", () => {
  const n = M.renderAblSwitch(h, M.ablPair(child));
  assert.strictEqual(n.props.role, "group");
  const [orig, abl] = n.kids;
  assert.strictEqual(orig.tag, "a");
  assert.strictEqual(orig.props.href, M.modelHash(P, "overview"));
  assert.strictEqual(orig.props.text, "Original");
  assert.strictEqual(abl.tag, "span");
  assert.strictEqual(abl.props["aria-current"], "page");
  const m = M.renderAblSwitch(h, M.ablPair(parent));
  assert.strictEqual(m.kids[0].tag, "span");
  assert.strictEqual(m.kids[1].props.href, M.modelHash(C, "overview"));
});
