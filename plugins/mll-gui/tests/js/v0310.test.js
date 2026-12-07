// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.31.0 (plan): the "answering" and "exposure" lines at the top of Overview
// and of the Map panel's Info tab, each with a Why disclosure (<details>), from the model reply's `verdicts`.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const path = require("path");
const { M, h, STATIC } = require("./load.js");
require(path.join(STATIC, "endpoints.js"));

function texts(node, out = []) {
  if (!node || typeof node !== "object") { if (typeof node === "string") out.push(node); return out; }
  if (node.props && node.props.text !== undefined) out.push(String(node.props.text));
  for (const k of node.kids || []) texts(k, out);
  return out;
}
function find(node, pred, out = []) {
  if (!node || typeof node !== "object") return out;
  if (pred(node)) out.push(node);
  for (const k of node.kids || []) find(k, pred, out);
  return out;
}
const read = (f) => fs.readFileSync(path.join(STATIC, f), "utf8");

const ANSWERING = { asked: "gpt-4o", reply: "qwen2.5-72b-instruct", mixed: null, tokenizer: { check: "matched", tokenizer: "qwen2.5", families: ["qwen"] },
                    self_report: "Claude", state: "differs", label: "differs on reply", differs_on: ["reply"],
                    why: [{ field: "deployment.reply_models", value: "qwen2.5-72b-instruct", source: "measure:replies", confidence: 0.8 }],
                    would_change: "A later probe would change this." };
const EXPOSURE = { listing: "open", listing_paths: null, chat: "answered", state: "open", label: "listing open · chat answered",
                   why: [{ field: "deployment.auth", value: "public listing", source: "keyless:auth", confidence: 0.9 },
                         { field: "deployment.reply_models", value: "qwen2.5-72b-instruct", source: "measure:replies", confidence: 0.8 }],
                   would_change: "A keyless check that is refused would change this." };

test("AT8: verdictModel builds one row per stored summary, in order, with the core's wording", () => {
  const rows = M.verdictModel({ answering: ANSWERING, exposure: EXPOSURE });
  assert.deepStrictEqual(rows.map((r) => r.kind), ["answering", "exposure"]);
  assert.strictEqual(rows[0].text, "asked gpt-4o · replies say qwen2.5-72b-instruct · tokenizer qwen2.5 · self-report Claude (weak)");
  assert.strictEqual(rows[0].label, "differs on reply");
  assert.strictEqual(rows[0].warn, true);
  assert.strictEqual(rows[1].text, "listing open · chat answered");
  assert.strictEqual(rows[1].warn, false);
  assert.deepStrictEqual(rows[1].why, ["deployment.auth = public listing [keyless:auth, 0.90]",
                                       "deployment.reply_models = qwen2.5-72b-instruct [measure:replies, 0.80]"]);
  assert.strictEqual(rows[1].would, "A keyless check that is refused would change this.");
  assert.deepStrictEqual(M.verdictModel({ answering: null, exposure: EXPOSURE }).map((r) => r.kind), ["exposure"]);
  for (const bad of [null, undefined, 42, "x", [], {}, { answering: null, exposure: null }, { answering: "x", exposure: [1] }]) {
    assert.deepStrictEqual(M.verdictModel(bad), [], String(bad));
  }
});

test("AT8: verdictLines renders both lines, the differs badge with its word, the suffix and a Why disclosure", () => {
  const node = M.verdictLines(h, { answering: ANSWERING, exposure: EXPOSURE });
  assert.ok(node && node.props.class.includes("verdicts"));
  const all = texts(node).join("\n");
  assert.ok(all.includes("Answering") && all.includes("Exposure"));
  assert.strictEqual((all.match(/\(evidence, not a verdict\)/g) || []).length, 2);
  const badge = find(node, (n) => n.props && typeof n.props.class === "string" && n.props.class.includes("badge-warn"));
  assert.strictEqual(badge.length, 1);
  assert.strictEqual(badge[0].props.text, "differs on reply");                       // the word, never colour alone
  const details = find(node, (n) => n.tag === "details");
  assert.strictEqual(details.length, 2);
  for (const d of details) assert.strictEqual(find(d, (n) => n.tag === "summary")[0].props.text, "Why");
  assert.strictEqual(find(details[1], (n) => n.tag === "li").length, 2);
  assert.ok(texts(details[1]).includes("A keyless check that is refused would change this."));
  for (const w of ["hidden", "rogue", "malicious", "fraud"]) assert.ok(!all.toLowerCase().includes(w), w);
});

test("AT8: nothing stored = no node; hostile values are shown escaped and cut", () => {
  assert.strictEqual(M.verdictLines(h, null), null);
  assert.strictEqual(M.verdictLines(h, { answering: null, exposure: null }), null);
  const hostile = Object.assign({}, ANSWERING, { asked: "gpt‮\u0007" + "x".repeat(500), state: "unknown", label: "not enough to tell" });
  const node = M.verdictLines(h, { answering: hostile, exposure: null });
  const all = texts(node).join("\n");
  assert.ok(!all.includes("‮") && !all.includes("\u0007") && all.includes("\\u202e"));
  assert.ok(!all.includes("x".repeat(100)));
  assert.strictEqual(find(node, (n) => n.props && typeof n.props.class === "string" && n.props.class.includes("badge-warn")).length, 0);
});

test("AT8: Overview and the Map Info tab draw the lines after the location line; no innerHTML", () => {
  const ov = read("tab_overview.js"), map = read("map.js"), ep = read("endpoints.js");
  assert.ok(/M\.verdictLines\(/.test(ov), "Overview");
  assert.ok(/M\.verdictLines\(/.test(map), "Map Info");
  for (const src of [ov, map, ep]) assert.ok(!/innerHTML|outerHTML|insertAdjacentHTML/.test(src));
  assert.ok(ov.indexOf("verdictLines") > ov.indexOf("locationLine"));
  assert.ok(map.indexOf("verdictLines") > map.indexOf("M.locationLine(el"));
});
