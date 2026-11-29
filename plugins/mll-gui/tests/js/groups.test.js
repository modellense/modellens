// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.3.0 (plan v0.32.0 G1-G4, acceptance 6-8): the grouped catalogue.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const { M, h } = require("./load.js");

const hex = (i) => i.toString(16).padStart(12, "0");
const m = (i, kind, location, extra) => Object.assign({ model_id: hex(i), kind, family: "f", name: "m" + i, location,
  updated_at: "2026-11-21T00:00:00+00:00", parent_model_id: null, parent_missing: false }, extra || {});
const HOME = "/Users/ann";

function fixture() {
  return [
    m(1, "endpoint", "https://API.Example.com:443/v1", { provider: { name: "Acme", kind: "upstream" } }),
    m(2, "endpoint", "https://api.example.com:443/v1/"),
    m(3, "endpoint", "http://127.0.0.1:8080/v1"),
    m(4, "endpoint", "https://router.test:443/api/v1"),
    m(5, "file", HOME + "/models/qwen/2.5-7b-instruct/model.safetensors"),
    m(6, "file", HOME + "/models/qwen/2.5-7b-instruct/adapter.safetensors", { parent_model_id: hex(5) }),
    m(7, "file", "/data/llama/a.gguf"),
    m(8, "file", "/data/llama/b/c.gguf", { parent_model_id: hex(7) }),
    m(9, "file", "/elsewhere/child.gguf", { parent_model_id: hex(5) }),
    m(10, "endpoint", ""),
  ];
}
const shape = (rows) => rows.map((r) => r.type === "group" ? ["G", r.depth, r.label, r.count] :
  ["M", r.depth, r.model.model_id, r.note || null]);

test("groups: endpoints by normalised base URL, files by folder with collapsed chains and ~", () => {
  const rows = M.groupRows(fixture(), { home: HOME });
  assert.deepStrictEqual(shape(rows), [
    ["G", 0, "Endpoints", 5],
    ["G", 1, "api.example.com/v1", 2], ["M", 2, hex(1), null], ["M", 2, hex(2), null],
    ["G", 1, "http://127.0.0.1:8080/v1", 1], ["M", 2, hex(3), null],
    ["G", 1, "router.test/api/v1", 1], ["M", 2, hex(4), null],
    ["G", 1, "(other)", 1], ["M", 2, hex(10), null],
    ["G", 0, "Files", 5],
    ["G", 1, "/data/llama", 2], ["M", 2, hex(7), null],
    ["G", 2, "b", 1], ["M", 3, hex(8), "↖ parent in /data/llama"],
    ["G", 1, "/elsewhere", 1], ["M", 2, hex(9), "↖ parent in ~/models/qwen/2.5-7b-instruct"],
    ["G", 1, "~/models/qwen/2.5-7b-instruct", 2], ["M", 2, hex(5), null], ["M", 3, hex(6), null],
  ]);
});

test("user info never shows; the URL key ignores case, default port and trailing slash", () => {
  assert.strictEqual(M.endpointLabel("https://user:pw@API.Example.com:443/v1/"), "api.example.com/v1");
  assert.strictEqual(M.endpointLabel("http://h:80/"), "http://h");
  assert.strictEqual(M.endpointLabel("http://h:8080/v1"), "http://h:8080/v1");
  assert.strictEqual(M.endpointLabel("not a url"), null);
  const rows = M.groupRows([m(1, "endpoint", "https://u:secret@h.test:443/v1")], {});
  assert.ok(!JSON.stringify(rows.filter((r) => r.type === "group")).includes("secret"));
});

test("lineage inside a group; a child whose parent is elsewhere stays with a note", () => {
  const rows = M.groupRows(fixture(), { home: HOME });
  const i5 = rows.findIndex((r) => r.model && r.model.model_id === hex(5));
  assert.strictEqual(rows[i5 + 1].model.model_id, hex(6));
  assert.strictEqual(rows[i5 + 1].depth, rows[i5].depth + 1);
  const r9 = rows.find((r) => r.model && r.model.model_id === hex(9));
  assert.strictEqual(r9.note, "↖ parent in ~/models/qwen/2.5-7b-instruct");
  assert.strictEqual(rows.filter((r) => r.model && r.model.model_id === hex(9)).length, 1);
  const r8 = rows.find((r) => r.model && r.model.model_id === hex(8));
  assert.strictEqual(r8.note, "↖ parent in /data/llama");
});

test("a closed group hides its rows; search opens it; the kind filter hides a top node", () => {
  const closed = new Set(["e:api.example.com/v1"]);
  const rows = M.groupRows(fixture(), { home: HOME, closed });
  const g = rows.find((r) => r.key === "e:api.example.com/v1");
  assert.strictEqual(g.open, false);
  assert.ok(!rows.some((r) => r.model && (r.model.model_id === hex(1) || r.model.model_id === hex(2))));
  const searched = M.groupRows(M.filterModels(fixture(), { q: "m1" }), { home: HOME, closed, searching: true });
  assert.ok(searched.some((r) => r.model && r.model.model_id === hex(1)));
  const onlyFiles = M.groupRows(M.filterModels(fixture(), { kind: "file" }), { home: HOME });
  assert.ok(!onlyFiles.some((r) => r.label === "Endpoints"));
  const top = new Set(["top:files"]);
  const shut = M.groupRows(fixture(), { home: HOME, closed: top });
  assert.ok(!shut.some((r) => r.model && r.model.kind === "file"));
});

test("Group off gives buildTree's rows exactly (0.4.2: plus aria setsize/posinset)", () => {
  const ms = fixture();
  const bare = (rows) => rows.map(({ setsize, posinset, ...r }) => r);
  assert.deepStrictEqual(bare(M.catalogueRows(ms, { group: false, lineage: true })), M.buildTree(ms, { lineage: true }));
  assert.deepStrictEqual(bare(M.catalogueRows(ms, { group: false, lineage: false })), M.buildTree(ms, { lineage: false }));
});

test("cursor moves skip closed nodes", () => {
  const rows = M.groupRows(fixture(), { home: HOME, closed: new Set(["e:api.example.com/v1"]) });
  const ids = [];
  let i = -1;
  for (let k = 0; k < rows.length; k++) { i = M.stepCursor(rows, i, 1); ids.push(rows[i].key || rows[i].model.model_id); }
  assert.ok(!ids.includes(hex(1)) && !ids.includes(hex(2)));
  assert.strictEqual(M.parentGroup(rows, rows.findIndex((r) => r.model && r.model.model_id === hex(3))),
                     rows.findIndex((r) => r.key === "e:http://127.0.0.1:8080/v1"));
});

test("a deep folder path never recurses", () => {
  const deep = HOME + "/" + Array.from({ length: 3000 }, (_, i) => "d" + (i % 2 ? "x" : "y") + i).join("/") + "/w.bin";
  const rows = M.groupRows([m(1, "file", deep), m(2, "file", "/tmp/z.bin")], { home: HOME });
  assert.ok(rows.some((r) => r.model && r.model.model_id === hex(1)));
});

test("broken localStorage: everything open, nothing thrown", () => {
  const bad = { getItem() { throw new Error("denied"); }, setItem() { throw new Error("denied"); } };
  const closed = M.loadClosed(bad);
  assert.strictEqual(closed.size, 0);
  assert.doesNotThrow(() => M.saveClosed(bad, new Set(["x"])));
  assert.strictEqual(M.loadClosed({ getItem: () => "{not json" }).size, 0);
  assert.strictEqual(M.loadClosed({ getItem: () => JSON.stringify(["a", 3, "b"]) }).size, 2);
});

test("group rows render as treeitems; the provider line is text only", () => {
  const ms = [m(1, "endpoint", "https://h.test:443/v1", { provider: { name: "<img src=x onerror=1>", kind: "upstream" } })];
  const rows = M.groupRows(ms, {});
  const g = rows.find((r) => r.type === "group" && r.depth === 1);
  assert.deepStrictEqual(g.provider, { name: "<img src=x onerror=1>", kind: "upstream" });
  const node = M.renderGroupRow(h, g, { cursor: false });
  assert.strictEqual(node.props.role, "treeitem");
  assert.strictEqual(node.props["aria-expanded"], "true");
  assert.ok(!("data-id" in node.props));
  assert.strictEqual(node.props.id, M.rowId(g));       // the page finds the group by its row id
  const texts = JSON.stringify(node);
  assert.ok(texts.includes("<img src=x onerror=1> (upstream)"));
  assert.ok(!texts.includes("innerHTML"));
  const mrow = M.renderCatalogueRow(h, rows.find((r) => r.model), { selected: true });
  assert.strictEqual(mrow.props.role, "treeitem");
  const two = M.groupRows([ms[0], m(2, "endpoint", "https://h.test/v1", { provider: { name: "B", kind: "upstream" } })], {});
  assert.strictEqual(two.find((r) => r.depth === 1).providerText, "2 providers");
});
