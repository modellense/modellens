// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.32.0: the Models list sorts by date: "Last updated" (the profile's stored
// updated_at, the catalogue's order until now) or "Added" (its stored created_at), newest or oldest first; a model with
// no readable date goes last in both directions; the choice is kept in localStorage `mll-gui.catalogue.sort`.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const { M } = require("./load.js");

const m = (id, created, updated) => ({ model_id: id, created_at: created, updated_at: updated });
const ROWS = [m("a", "2026-12-01T00:00:00+00:00", "2026-12-07T00:00:00+00:00"),
              m("b", "2026-11-20T00:00:00+00:00", "2026-12-05T00:00:00+00:00"),
              m("c", null, "2026-12-06T00:00:00+00:00"),
              m("d", "2026-12-03T00:00:00+00:00", "not a date"),
              m("e", "2026-12-03T00:00:00+00:00", "2026-12-01T00:00:00+00:00")];
const ids = (xs) => xs.map((x) => x.model_id);

function store(init) {
  const s = Object.assign({}, init);
  return { getItem: (k) => (k in s ? s[k] : null), setItem: (k, v) => { s[k] = String(v); }, s };
}

test("added newest first; a missing date last; equal dates keep the catalogue order", () => {
  assert.deepStrictEqual(ids(M.sortModels(ROWS, "added-desc")), ["d", "e", "a", "b", "c"]);
});

test("added oldest first; a missing date still last", () => {
  assert.deepStrictEqual(ids(M.sortModels(ROWS, "added-asc")), ["b", "a", "d", "e", "c"]);
});

test("last updated both ways; an unreadable date last", () => {
  assert.deepStrictEqual(ids(M.sortModels(ROWS, "updated-desc")), ["a", "c", "b", "e", "d"]);
  assert.deepStrictEqual(ids(M.sortModels(ROWS, "updated-asc")), ["e", "b", "c", "a", "d"]);
});

test("an unknown key leaves the order alone and never changes the input", () => {
  const before = ids(ROWS);
  assert.deepStrictEqual(ids(M.sortModels(ROWS, "nope")), before);
  M.sortModels(ROWS, "added-asc");
  assert.deepStrictEqual(ids(ROWS), before);
  assert.deepStrictEqual(M.sortModels(null, "added-asc"), []);
});

test("the default is the catalogue's order until now (last updated, newest first)", () => {
  assert.strictEqual(M.SORT_DEFAULT, "updated-desc");
  assert.strictEqual(M.SORT_KEY, "mll-gui.catalogue.sort");
});

test("direction toggle and field change keep the other half", () => {
  assert.strictEqual(M.sortToggle("added-desc"), "added-asc");
  assert.strictEqual(M.sortToggle("added-asc"), "added-desc");
  assert.strictEqual(M.sortToggle("bad"), "updated-asc");
  assert.strictEqual(M.sortWith("added-asc", "updated"), "updated-asc");
  assert.strictEqual(M.sortWith("updated-desc", "added"), "added-desc");
  assert.strictEqual(M.sortWith("updated-desc", "zzz"), "updated-desc");
});

test("parts and words of a key", () => {
  assert.deepStrictEqual(M.sortParts("added-asc"), { field: "added", dir: "asc" });
  assert.deepStrictEqual(M.sortParts("junk"), { field: "updated", dir: "desc" });
  assert.strictEqual(M.sortText("added-desc"), "added, newest first");
  assert.strictEqual(M.sortText("updated-asc"), "last updated, oldest first");
  assert.strictEqual(M.sortDirLabel("desc"), "↓ Newest first");
  assert.strictEqual(M.sortDirLabel("asc"), "↑ Oldest first");
});

test("storage: valid keys round-trip; bad, missing or throwing storage gives the default", () => {
  const s = store();
  assert.strictEqual(M.loadSort(s), "updated-desc");
  assert.strictEqual(M.saveSort(s, "added-asc"), true);
  assert.strictEqual(s.s["mll-gui.catalogue.sort"], "added-asc");
  assert.strictEqual(M.loadSort(s), "added-asc");
  assert.strictEqual(M.saveSort(s, "evil"), false);
  assert.strictEqual(s.s["mll-gui.catalogue.sort"], "added-asc");
  assert.strictEqual(M.loadSort(store({ "mll-gui.catalogue.sort": "__proto__" })), "updated-desc");
  assert.strictEqual(M.loadSort(null), "updated-desc");
  assert.strictEqual(M.loadSort({ getItem: () => { throw new Error("denied"); } }), "updated-desc");
  assert.strictEqual(M.saveSort({ setItem: () => { throw new Error("full"); } }, "added-asc"), false);
});

test("row date text: the sorted field's stored day, nothing for a missing or unreadable date", () => {
  assert.strictEqual(M.sortDate(ROWS[0], "added-desc"), "added 2026-12-01");
  assert.strictEqual(M.sortDate(ROWS[0], "updated-asc"), "updated 2026-12-07");
  assert.strictEqual(M.sortDate(ROWS[2], "added-desc"), "");
  assert.strictEqual(M.sortDate(ROWS[3], "updated-desc"), "");
});

test("grouped rows keep the sorted order inside each group", () => {
  const xs = [{ model_id: "x1", kind: "file", location: "/m/a/x1", created_at: "2026-12-01T00:00:00Z", updated_at: "2026-12-01T00:00:00Z" },
              { model_id: "x2", kind: "file", location: "/m/a/x2", created_at: "2026-12-04T00:00:00Z", updated_at: "2026-12-02T00:00:00Z" },
              { model_id: "x3", kind: "file", location: "/m/a/x3", created_at: "2026-12-02T00:00:00Z", updated_at: "2026-12-03T00:00:00Z" }];
  const rows = M.catalogueRows(M.sortModels(xs, "added-desc"), { group: true, closed: new Set() });
  assert.deepStrictEqual(rows.filter((r) => r.model).map((r) => r.model.model_id), ["x2", "x3", "x1"]);
});
