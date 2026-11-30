// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// owner (2026-11-30): the map's Collapse all / Expand all keys and search matches on bubbles and clusters (pure helpers).
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const path = require("path");
const { M, STATIC } = require("./load.js");
require(path.join(STATIC, "map.js"));

const mk = (id, name, family, location) => ({ model_id: id, name, family, location, kind: "endpoint" });
const MODELS = [mk("a1", "llama-3-8b", "llama", "https://groq.example/v1"), mk("a2", "llama-3-70b", "llama", "https://deep.example/v1"),
                mk("b1", "qwen2.5-7b", "qwen", "https://groq.example/v1"), mk("c1", "phi-3", "phi", "https://deep.example/v1")];

test("collapseKeys: all = every outer cluster; sub = only sub-bubbles", () => {
  const lay = M.map.layout(MODELS, { group: "family", within: "host", collapsed: new Set(), pins: {} });
  assert.deepStrictEqual(M.map.collapseKeys(lay, "all").sort(), ["llama", "phi", "qwen"]);
  const sub = M.map.collapseKeys(lay, "sub");
  assert.ok(sub.length >= 1 && sub.every((k) => !["llama", "phi", "qwen"].includes(k)));
  const all = M.map.layout(MODELS, { group: "family", within: "host", collapsed: new Set(M.map.collapseKeys(lay, "all")), pins: {} });
  assert.strictEqual(all.nodes.length, 0);                      // everything is inside a collapsed bubble
  assert.deepStrictEqual(M.map.collapseKeys(null, "all"), []);
});

test("clusterMatches: own name or a member model, never on an empty query", () => {
  const test1 = (m) => M.map.matchesQ(m, "qwen");
  assert.strictEqual(M.map.clusterMatches({ path: ["qwen"], members: [] }, "QWEN", () => false), true);   // its name
  assert.strictEqual(M.map.clusterMatches({ path: ["groq"], members: [MODELS[2]] }, "qwen", test1), true); // a member
  assert.strictEqual(M.map.clusterMatches({ path: ["deep"], members: [MODELS[1], MODELS[3]] }, "qwen", test1), false);
  assert.strictEqual(M.map.clusterMatches({ path: ["qwen"], members: [MODELS[2]] }, "  ", test1), false);
});
