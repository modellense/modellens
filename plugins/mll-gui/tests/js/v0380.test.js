// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.38.0 (core): Discover → Unreadable models (opaque.js), the shorter tab names,
// the router's #/discover/opaque, no Weights tab for an opaque file, the map's "opaque" badge and the facts line.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const path = require("path");
const { M, STATIC } = require("./load.js");
require(path.join(STATIC, "palette.js"));
const MAP = require(path.join(STATIC, "map.js"));

const read = (f) => fs.readFileSync(path.join(STATIC, f), "utf8");
const A = "aaaaaaaaaaaa", B = "bbbbbbbbbbbb", C = "cccccccccccc";
const SHA = "0123456789abcdef".repeat(4);
const row = (id, o) => Object.assign({ id, name: "x.model", name_from_manifest: false, format: "unrecognised .model file",
  entropy: "not high", size_bytes: 20480, sha256: SHA, location: "/m/a/x.model", folder: "/m/a" }, o || {});

test("rows: only rows with a model ID and a location; the hash kept only when it is 64 hex", () => {
  const rows = M.opaqueRows({ rows: [row(A), row("nope"), row(B, { location: "" }), row(C, { sha256: "abc", size_bytes: "1" })] });
  assert.deepStrictEqual(rows.map((r) => r.id), [A, C]);
  assert.strictEqual(rows[1].sha256, null);
  assert.strictEqual(rows[1].size, null);
  assert.deepStrictEqual(M.opaqueRows(null), []);
  assert.deepStrictEqual(M.opaqueRows({ rows: "x" }), []);
});

test("groups by folder (sorted), rows by name; counts in plain words", () => {
  const rows = M.opaqueRows({ rows: [row(A, { name: "b", folder: "/z" }), row(B, { name: "a", folder: "/z", entropy: "high" }), row(C, { folder: "/a" })] });
  const g = M.opaqueGroups(rows);
  assert.deepStrictEqual(g.map((x) => x.folder), ["/a", "/z"]);
  assert.deepStrictEqual(g[1].rows.map((r) => r.name), ["a", "b"]);
  assert.strictEqual(M.opaqueCounts(rows), "3 unreadable files in 2 folders · 1 high entropy");
  assert.strictEqual(M.opaqueCounts(rows.slice(0, 1)), "1 unreadable file in 1 folder · 0 high entropy");
});

test("filter matches name, format, folder and hash, case-insensitive; blank keeps every row", () => {
  const rows = M.opaqueRows({ rows: [row(A, { name: "Face", format: "ByteNN v4" }), row(B, { folder: "/other" })] });
  assert.deepStrictEqual(M.opaqueFilter(rows, "bytenn").map((r) => r.id), [A]);
  assert.deepStrictEqual(M.opaqueFilter(rows, "OTHER").map((r) => r.id), [B]);
  assert.deepStrictEqual(M.opaqueFilter(rows, SHA.slice(10, 20)).map((r) => r.id), [A, B]);
  assert.strictEqual(M.opaqueFilter(rows, "  ").length, 2);
});

test("short hash, size and entropy texts", () => {
  const v = M.opaqueView;
  assert.strictEqual(v.shortHash(SHA), "0123…cdef");
  assert.strictEqual(v.shortHash("xyz"), "-");
  assert.strictEqual(v.sizeText(20480), "20.0 KiB");
  assert.strictEqual(v.sizeText(512), "512 B");
  assert.strictEqual(v.sizeText(null), "-");
  assert.strictEqual(v.entropyText("high"), "high: encrypted or compressed");
  assert.strictEqual(v.entropyText("not high"), "normal");
  assert.strictEqual(v.entropyText("bogus"), "-");
  assert.match(v.EMPTY, /^No unreadable model files stored\. Scan a folder: New analysis → Local\.$/);
});

test("facts line for an opaque profile's fields; null for any other", () => {
  const fields = [{ field: "file.opaque", value: true }, { field: "file.size_bytes", value: 20480 },
                  { field: "file.sha256", value: SHA }, { field: "architecture.format", value: "ByteNN v4" },
                  { field: "file.entropy", value: "high" }];
  assert.deepStrictEqual(M.opaqueFacts(fields),   // 0.46.0: a sections list is added (empty with no v3 container)
    { text: "20.0 KiB · sha256 0123…cdef · ByteNN v4 · entropy high: encrypted or compressed", sha256: SHA, sections: [] });
  assert.strictEqual(M.opaqueFacts([{ field: "file.size_bytes", value: 1 }]), null);
  assert.strictEqual(M.opaqueFacts(null), null);
});

test("Discover: four tabs with the shorter names, the router knows #/discover/opaque, the palette names them", () => {
  assert.deepStrictEqual(M.discover.TABS.map((t) => [t.id, t.label]),
    [["endpoints", "Endpoints"], ["free", "Free"], ["watchlist", "Watchlist"], ["opaque", "Unreadable models"]]);
  assert.deepStrictEqual(M.parseHash("#/discover/opaque"), { view: "discover", tab: "opaque" });
  assert.strictEqual(M.parseHash("#/discover/opaque/x").view, "error");
  assert.strictEqual(M.discoverHash("opaque"), "#/discover/opaque");
  // the router's list equals discover.js's TABS (same order)
  const m = /const DISCOVER_TABS = (\[[^\]]*\])/.exec(read("router.js"));
  assert.deepStrictEqual(JSON.parse(m[1]), M.discover.TABS.map((t) => t.id));
  const pal = read("palette.js");
  for (const t of ["Discover: Endpoints", "Discover: Free", "Discover: Watchlist", "Discover: Unreadable models"]) assert.ok(pal.includes('"' + t + '"'), t);
  assert.deepStrictEqual(M.free.SUBTABS ? M.free.SUBTABS.map((t) => t.label) : require(path.join(STATIC, "free.js")).SUBTABS.map((t) => t.label),
    ["Free models", "Anonymous models"]);
  for (const f of ["discover.js", "free.js", "endpoints.js", "palette.js"]) {
    assert.ok(!/"Endpoints and hosts"|"Free and anonymous( models)?"/.test(read(f)), f + " still shows an old tab name");
  }
});

test("an opaque file has no Weights tab; old weights/modify links go to Overview; numbers stay without gaps", () => {
  const ids = (o) => M.tabsFor("file", true, o).map((t) => t.id);
  assert.deepStrictEqual(ids(false), ["overview", "evidence", "weights", "evals", "chat"]);
  assert.deepStrictEqual(ids(true), ["overview", "evidence", "evals", "chat"]);
  assert.deepStrictEqual(M.tabsFor("file", true, true).map((t) => t.n), [1, 2, 3, 4]);
  assert.strictEqual(M.tabRedirect("file", "weights", true, true), "overview");
  assert.strictEqual(M.tabRedirect("file", "modify", true, true), "overview");
  assert.strictEqual(M.tabRedirect("file", "modify", true, false), "weights");
  assert.strictEqual(M.tabByNumber("file", true, 3, true), "evals");
});

test("the map shows an opaque badge from the catalogue row", () => {
  assert.deepStrictEqual(MAP.badgesOf({ badges: ["opaque"] }).map((b) => b.id), ["opaque"]);
});

test("opaque.js opens with one GET only: no POST, no run, plan or keyless call", () => {
  const s = read("opaque.js");
  assert.ok(s.includes('M.api("GET", "/api/reads/opaque")'));
  assert.ok(!/M\.api\(\s*"POST"/.test(s));
  assert.ok(!/\/api\/(run|plan|confirm|keyless)/.test(s));
  assert.ok(!/innerHTML|insertAdjacentHTML|outerHTML/.test(s));
  assert.ok(s.includes("M.onMapLink(el, r.id)"));
});
