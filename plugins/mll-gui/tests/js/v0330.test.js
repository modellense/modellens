// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.33.0 (core 0.52.0 train; plan): a list of bare URLs is a valid list; the list
// plan's title says which hosts get the key and how many lines send none.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const { M } = require("./load.js");

test("U3: URL-only lines pass the page's check; the empty message names both forms", () => {
  assert.strictEqual(M.newAnalysis.listProblem("https://api.meta.ai/v1\nhttps://api.inference.crusoecloud.com/v1/\n"), null);
  assert.match(M.newAnalysis.listProblem("  \n"), /`URL\|NAME` or `URL\|NAME MODEL`/);
});

test("U3: listTitle names the key's hosts and the keyless lines", () => {
  const base = "Plan: mll probe --targets (list)";
  assert.strictEqual(M.newAnalysis.listTitle({}), base);
  assert.strictEqual(M.newAnalysis.listTitle({ key_hosts: [], keyless_parts: 35 }), base + ": 35 lines send no key (keyless check)");
  assert.strictEqual(M.newAnalysis.listTitle({ key_hosts: ["https://a.example:443"], keyless_parts: 1 }),
                     base + ": the key goes to https://a.example:443; 1 line sends no key (keyless check)");
  assert.strictEqual(M.newAnalysis.listTitle({ key_hosts: ["a", "b", "c", "d", "e"], keyless_parts: 0 }),
                     base + ": the key goes to a, b, c and 2 more");
  assert.strictEqual(M.newAnalysis.listTitle({ key_hosts: [], keyless_parts: 0 }), base);
});

test("U3: the form's texts say a line without MODEL is the keyless check", () => {
  const src = require("node:fs").readFileSync(require("node:path").join(__dirname, "../../mll_gui/static/newanalysis.js"), "utf8");
  assert.ok(src.includes("A line without MODEL is the keyless check of its host"));
  assert.ok(!src.includes("one `URL|NAME MODEL` per line\""));
});
