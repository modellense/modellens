// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.46.0 (core): the v3 container section listing in the opaque facts (containerSections, classText,
// opaqueFacts carrying sections). DOM-free, loaded in index.html order; no browser.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
require("./load.js");
const M = globalThis.MLL;

const SHA = "0123456789abcdef".repeat(4);
const CONTAINER = { shape: "v3", sections: [
  { name: "weights", size: 98304, class: "high-entropy" },
  { name: "face_align", size: 40960, class: "low-entropy" },
  { name: "script", size: 20480, class: "text" },
  { name: null, size: 1024, class: "unknown" }] };

test("containerSections: cleaned rows, (unnamed) for a missing name, [] when absent", () => {
  const got = M.containerSections(CONTAINER);
  assert.deepStrictEqual(got.map((s) => [s.name, s.size, s.cls]), [
    ["weights", 98304, "high-entropy"], ["face_align", 40960, "low-entropy"],
    ["script", 20480, "text"], ["(unnamed)", 1024, "unknown"]]);
  assert.deepStrictEqual(M.containerSections(null), []);
  assert.deepStrictEqual(M.containerSections({ sections: "x" }), []);
});

test("classText never says the bare word 'encrypted' alone; hedged for high entropy", () => {
  assert.strictEqual(M.classText("high-entropy"), "high entropy (encrypted or compressed)");
  assert.strictEqual(M.classText("low-entropy"), "low entropy");
  assert.strictEqual(M.classText("text"), "text");
  assert.strictEqual(M.classText("unknown"), "entropy unknown (section too small)");
  assert.strictEqual(M.classText("weird"), "-");
});

test("opaqueFacts carries the container summary and sections; null when not opaque", () => {
  const fields = [{ field: "file.opaque", value: true }, { field: "file.size_bytes", value: 196608 },
    { field: "file.sha256", value: SHA }, { field: "architecture.format", value: "unrecognised .model file" },
    { field: "file.entropy", value: "not high" }, { field: "file.container", value: CONTAINER }];
  const f = M.opaqueFacts(fields);
  assert.ok(f.text.includes("v3 container, 4 sections"));
  assert.strictEqual(f.sections.length, 4);
  assert.strictEqual(M.opaqueFacts([{ field: "file.size_bytes", value: 1 }]), null);
  // no container field -> no sections, no container part
  const g = M.opaqueFacts([{ field: "file.opaque", value: true }, { field: "file.size_bytes", value: 1 }]);
  assert.deepStrictEqual(g.sections, []);
  assert.ok(!g.text.includes("container"));
});
