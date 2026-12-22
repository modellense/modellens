// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// "indicators" in a model's view leads to the indicators, written out in Overview.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const path = require("path");
globalThis.location = globalThis.location || { hash: "" };
const { M, h, STATIC } = require("./load.js");
const textOf = (n) => (n && typeof n === "object" ? (n.props.text || "") + (n.kids || []).map(textOf).join("") : typeof n === "string" ? n : "");
const model = (value) => ({ fields: [{ field: "identity.name", value: "m" }, { field: "deployment.rogue_indicators", value }] });
const one = { kind: "price_below_reference", confidence: 0.6, source: "refdata:user", date: "2026-12-01T10:00:00+00:00", text: "listed below the creator's price" };

test("each indicator is written out: kind, text, confidence, source, date", () => {
  const n = M.renderIndicators(h, model([one, { kind: "routing", text: "two model ids\u202e" }]));
  assert.strictEqual(n.props.tabindex, "-1");
  const t = textOf(n);
  for (const s of ["2 indicators", "not a verdict", "price below reference: listed below the creator's price", "confidence 0.60 · source refdata:user · since 2026-12-01", "confidence ?", "\\u202e"]) assert.ok(t.includes(s), s);
  assert.ok(textOf(M.renderIndicators(h, model([one]))).startsWith("1 indicatorEvidence"));
});

test("no list without an indicator, whatever is stored", () => {
  for (const v of [[], null, "x", {}, ["x", null, []]]) assert.strictEqual(M.renderIndicators(h, model(v)), null);
  assert.strictEqual(M.renderIndicators(h, {}), null);
});

test("the jump scrolls to the list, marks it and focuses it; it says when the list is not drawn yet", () => {
  const did = [];
  const pane = { scrollTop: 100, getBoundingClientRect: () => ({ top: 50 }) };
  const s = { offsetWidth: 1, closest: () => pane, getBoundingClientRect: () => ({ top: 400 }), classList: { add: (c) => did.push("+" + c), remove: (c) => did.push("-" + c) }, focus: () => did.push("focus") };
  assert.strictEqual(M.showIndicators({ querySelector: (q) => (q === ".indicators" ? s : null) }), true);
  assert.deepStrictEqual(did, ["-hit", "+hit", "focus"]);
  assert.strictEqual(pane.scrollTop, 438);                               // only the pane moves
  assert.strictEqual(M.showIndicators({ querySelector: () => null }), false);
});

test("the Map panel's badge and Info line and the workspace header all lead there", () => {
  const map = fs.readFileSync(path.join(STATIC, "map.js"), "utf8"), ws = fs.readFileSync(path.join(STATIC, "workspace.js"), "utf8");
  assert.strictEqual(map.split("goIndicators(id)").length - 1, 3);       // the function, the badge, the Info line
  assert.strictEqual(ws.split("goIndicators(id)").length - 1, 2);        // the function, the header chip
});

test("a jump the user left behind is dropped: another tab, another model, a direct jump", () => {
  const map = fs.readFileSync(path.join(STATIC, "map.js"), "utf8"), ws = fs.readFileSync(path.join(STATIC, "workspace.js"), "utf8");
  assert.match(map, /onclick: \(\) => \{ S\.jump = null; S\.inspTab = t\.id;/);
  assert.match(map, /function select\(id[^\n]*\n(?:[^\n]*\n){0,3}?[^\n]*S\.jump = null/);
  for (const s of [map, ws]) assert.match(s, /function goIndicators\(id\) \{[^}]*\.jump = null;\n[^}]*showIndicators/);
});

test("Probe all waits with the lens every other view has", () => {
  const na = fs.readFileSync(path.join(STATIC, "newanalysis.js"), "utf8");
  assert.deepStrictEqual(na.match(/M\.loading\([^;]*;/g), ['M.loading(out, "the parts", { screen: true, label: "reading the catalogue…" });']);
});
