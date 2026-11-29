// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.2.4 (plan v0.30.1 items 1, 5, 6): field labels, pick-list helpers, long table cells.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const { M, h } = require("./load.js");
const A = M.advanced;

function find(node, pred, out) {
  out = out || [];
  if (node && typeof node === "object") {
    if (pred(node)) out.push(node);
    for (const k of node.kids || []) find(k, pred, out);
  }
  return out;
}
const hasClass = (n, c) => typeof n.props.class === "string" && n.props.class.split(" ").includes(c);

test("A1: model positionals read `target <metavar>`, never the parameter name", () => {
  const f = (o) => Object.assign({ name: "pid", param: "argument", metavar: "MODEL_ID", required: true, model: true, opt: null }, o);
  assert.deepStrictEqual(A.fieldLabel(f({})), { text: "target MODEL_ID", optional: false });
  assert.deepStrictEqual(A.fieldLabel(f({ metavar: "[MODEL_ID]", required: false })), { text: "target MODEL_ID", optional: true });
  assert.deepStrictEqual(A.fieldLabel(f({ name: "parent", metavar: "[PARENT_MODEL_ID]", required: false })),
                         { text: "target PARENT_MODEL_ID", optional: true });
  assert.deepStrictEqual(A.fieldLabel(f({ name: "model_ids", metavar: "[MODEL_ID]...", required: false })),
                         { text: "target MODEL_ID...", optional: true });
  assert.deepStrictEqual(A.fieldLabel(f({ name: "path", metavar: null, model: false })), { text: "PATH", optional: false });
  assert.deepStrictEqual(A.fieldLabel(f({ name: "base_url", metavar: "URL|NAME", model: false })), { text: "URL|NAME", optional: false });
  assert.deepStrictEqual(A.fieldLabel({ name: "max_cost", param: "option", opt: "--max-cost", metavar: "USD", required: false }),
                         { text: "--max-cost USD", optional: false });
});

test("A1: on the real forms (when the Python test passes them), three commands read `target MODEL_ID`", (t) => {
  const file = process.env.MLL_GUI_FORMS;
  if (!file) { t.skip("run through test_v024.py"); return; }
  const groups = JSON.parse(fs.readFileSync(file, "utf8"));
  const byPath = new Map();
  for (const g of groups) for (const c of g.commands) byPath.set(c.path.join(" "), c);
  for (const p of ["show", "refine", "route suggest", "drift", "provider link"]) {
    const c = byPath.get(p);
    const pos = c.fields.filter((x) => x.param === "argument" && x.model);
    assert.strictEqual(pos.length, 1, p);
    assert.strictEqual(A.fieldLabel(pos[0]).text, "target MODEL_ID", p);
  }
  assert.strictEqual(A.fieldLabel(byPath.get("drift").fields.find((x) => x.name === "pid")).optional, true);
  for (const c of byPath.values()) for (const x of c.fields) {
    if (x.param === "argument") assert.ok(!/\bpid\b/.test(A.fieldLabel(x).text), c.path.join(" ") + " " + x.name);
  }
});

test("A7 (client): list values for a source; packs come from the packs read", () => {
  const st = { lists: { providers: ["acme", "b"] }, packs: ["p1"] };
  assert.deepStrictEqual(A.listValues(st, "providers"), ["acme", "b"]);
  assert.deepStrictEqual(A.listValues(st, "packs"), ["p1"]);
  assert.deepStrictEqual(A.listValues(st, "nope"), []);
  assert.deepStrictEqual(A.listValues({ lists: { providers: "x" } }, "providers"), []);       // never a non-list
});

test("A8: evidence rows put Value and Note in long cells; the other columns are plain", () => {
  const note = "n".repeat(2000);
  const t = M.renderEvidenceRows(h, [{ field: "security.findings", value: "v", source: "s", method: "m", confidence: 0.5, note }]);
  assert.ok(hasClass(t, "tscroll"));
  const table = find(t, (n) => n.tag === "table")[0];
  assert.ok(hasClass(table, "ev"));
  const longs = find(t, (n) => n.tag === "td" && hasClass(n, "long"));
  assert.strictEqual(longs.length, 2);
  const cell = longs[1].kids[0];
  assert.strictEqual(cell.tag, "div");
  assert.ok(hasClass(cell, "cell"));
  assert.strictEqual(cell.props.tabindex, "0");                                       // long: keyboard-scrollable
  assert.strictEqual(longs[0].kids[0].props.tabindex, undefined);                     // short: no extra tab stop
  assert.strictEqual(find(t, (n) => n.tag === "td").length, 6);
});

test("A8: history, compare and overview tables use long cells for their free text", () => {
  const hist = M.renderHistory(h, [], [{ field: "f", a: "x", b: "y" }]);
  assert.strictEqual(find(hist, (n) => n.tag === "td" && hasClass(n, "long")).length, 2);
  const cmp = M.renderCompare(h, [{ field: "f", a: "x", b: "y", differs: true }]);
  assert.strictEqual(find(cmp, (n) => n.tag === "td" && hasClass(n, "long")).length, 2);
  const ov = M.renderOverview(h, { fields: [{ field: "f", value: "v", confidence: 1, sources: ["s"] }], lineage: {} }, new Set());
  assert.strictEqual(find(ov, (n) => n.tag === "td" && hasClass(n, "long")).length, 2);
  for (const t of [hist, cmp, ov]) assert.ok(find(t, (n) => n.tag === "table" && hasClass(n, "ev")).length === 1);
});
