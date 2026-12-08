// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.24.0 (plan): Discover (Endpoints and hosts, Free models, Watchlist), the old
// Special/Endpoints/Free links replaced once, the Special filter in the catalogue pane and its deep link, the catalogue
// pane and its keys off on Discover.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const path = require("path");
const { M, STATIC } = require("./load.js");
require(path.join(STATIC, "palette.js"));

const BAD = { view: "error", error: "not a valid link" };

// ---------------------------------------------------------------- AT1 routes, redirects, okHref
test("AT1: #/discover and its tabs parse; a bad tab is bad", () => {
  assert.deepStrictEqual(M.parseHash("#/discover"), { view: "discover", tab: "endpoints" });
  for (const t of ["endpoints", "free", "watchlist"]) assert.deepStrictEqual(M.parseHash("#/discover/" + t), { view: "discover", tab: t });
  for (const bad of ["#/discover/x", "#/discover/", "#/discover/free/x", "#/discover/catalogue", "#/discovers"]) {
    assert.deepStrictEqual(M.parseHash(bad), BAD, bad);
  }
});

test("AT1: #/work/special[/<id>] is the Workbench with the Special filter", () => {
  // 0.25.0: the 0.24.0 forms now redirect once to the List's (#/models/list[/special[/<id>]]), which parse as before
  assert.deepStrictEqual(M.parseHash("#/work"), { view: "redirect", to: "#/models/list" });
  assert.deepStrictEqual(M.parseHash("#/work/special"), { view: "redirect", to: "#/models/list/special" });
  for (const id of ["free", "watch:cyber", "watch:weak_guardrails"]) {
    assert.deepStrictEqual(M.parseHash("#/work/special/" + id), { view: "redirect", to: "#/models/list/special/" + id });
    assert.deepStrictEqual(M.parseHash("#/models/list/special/" + id), { view: "list", special: id });
  }
  assert.deepStrictEqual(M.parseHash("#/models/list/special"), { view: "list", special: "*" });
  for (const bad of ["#/work/special/A", "#/work/special/x/y", "#/work/special/watch%3acyber", "#/work/special/", "#/work/x",
                     "#/work/special/:x", "#/work/special/a:b:c", "#/work/special/1x"]) {
    assert.deepStrictEqual(M.parseHash(bad), BAD, bad);
  }
});

const OLD = [["#/endpoints", "#/discover/endpoints"], ["#/free", "#/discover/free"], ["#/special/free", "#/discover/free"],
             ["#/special/watchlist", "#/discover/watchlist"], ["#/special", "#/models/list/special"], ["#/special/catalogue", "#/models/list/special"]];   // 0.25.0

test("AT1: every old link is replaced once; no target redirects", () => {
  for (const [from, to] of OLD) {
    assert.deepStrictEqual(M.parseHash(from), { view: "redirect", to }, from);
    assert.notStrictEqual(M.parseHash(to).view, "redirect", to);
    assert.notStrictEqual(M.parseHash(to).view, "error", to);
  }
  for (const bad of ["#/endpoints/x", "#/free/x", "#/special/x", "#/special/free/x"]) assert.deepStrictEqual(M.parseHash(bad), BAD, bad);
});

test("AT1: okHref takes the targets and the old links; nothing looser", () => {
  for (const ok of ["#/discover", "#/discover/endpoints", "#/discover/free", "#/discover/watchlist", "#/work/special",
                    "#/work/special/watch:cyber", "#/work", ...OLD.map((x) => x[0])]) assert.ok(M.okHref(ok), ok);
  for (const no of ["#/discover/x", "#/discover/", "#/work/special/A", "#/work/special/x/y", "#/work/x"]) assert.ok(!M.okHref(no), no);
});

// ---------------------------------------------------------------- AT2 the tab strip
test("AT2: Discover's tabs, hashes and key moves (DOM-free)", () => {
  assert.deepStrictEqual(M.discover.TABS.map((t) => [t.id, t.label]),
    [["endpoints", "Endpoints"], ["free", "Free"], ["watchlist", "Watchlist"], ["opaque", "Unreadable models"]]);   // 0.38.0 (O7/O8)
  const ids = M.discover.TABS.map((t) => t.id);
  assert.strictEqual(M.discoverNextTab(ids, "endpoints", "ArrowRight"), "free");
  assert.strictEqual(M.discoverNextTab(ids, "opaque", "ArrowRight"), "endpoints");
  assert.strictEqual(M.discoverNextTab(ids, "endpoints", "ArrowLeft"), "opaque");
  assert.strictEqual(M.discoverNextTab(ids, "free", "Home"), "endpoints");
  assert.strictEqual(M.discoverNextTab(ids, "free", "End"), "opaque");
  assert.strictEqual(M.discoverNextTab(ids, "free", "Enter"), null);
  assert.strictEqual(M.discoverNextTab(ids, "nope", "ArrowRight"), null);
  assert.strictEqual(M.discoverHash("free"), "#/discover/free");
  assert.strictEqual(M.discoverHash("nope"), "#/discover/endpoints");
  assert.strictEqual(M.specialHash, undefined);
  assert.strictEqual(M.specialNextTab, undefined);
});

// ---------------------------------------------------------------- AT3 the Special filter
const DOC = {
  special: [{ id: "nokey_chat", label: "chat without a key" }, { id: "free", label: "free offer" },
            { id: "watch:cyber", label: "watchlist: cyber" }, { id: "watch:resale", label: "watchlist: resale" }],
  models: [
    { model_id: "aaaaaaaaaaa1", name: "a", kind: "endpoint", family: "llama", special: ["free", "watch:cyber"] },
    { model_id: "aaaaaaaaaaa2", name: "b", kind: "file", family: "qwen", special: [] },
    { model_id: "aaaaaaaaaaa3", name: "c", kind: "endpoint", family: "qwen", special: ["free"] },
    { model_id: "aaaaaaaaaaa4", name: "d", kind: "endpoint", family: "llama", special: ["nokey_chat"] },
    { model_id: "aaaaaaaaaaa5", name: "e", kind: "file", family: "llama" },
  ],
};
const ids = (ms) => ms.map((m) => m.model_id.slice(-1));

test("AT3: filterModels's special: none, any, one category, combined with the other filters", () => {
  assert.deepStrictEqual(ids(M.filterModels(DOC.models, { special: "" })), ["1", "2", "3", "4", "5"]);
  assert.deepStrictEqual(ids(M.filterModels(DOC.models, {})), ["1", "2", "3", "4", "5"]);
  assert.deepStrictEqual(ids(M.filterModels(DOC.models, { special: "*" })), ["1", "3", "4"]);
  assert.deepStrictEqual(ids(M.filterModels(DOC.models, { special: "free" })), ["1", "3"]);
  assert.deepStrictEqual(ids(M.filterModels(DOC.models, { special: "watch:cyber" })), ["1"]);
  assert.deepStrictEqual(ids(M.filterModels(DOC.models, { special: "watch:resale" })), []);
  assert.deepStrictEqual(ids(M.filterModels(DOC.models, { special: "free", family: "qwen" })), ["3"]);
  assert.deepStrictEqual(ids(M.filterModels(DOC.models, { special: "*", kind: "endpoint", family: "llama" })), ["1", "4"]);
});

test("AT3: specialOptions: all, any special (N), then the categories present with counts, in the catalogue's order", () => {
  assert.deepStrictEqual(M.specialOptions(DOC), [
    { value: "", label: "all" }, { value: "*", label: "any special (3)" },
    // 0.35.0 (core 0.54.0): Anonymous and Free carry their explanation as the option's title (specialcat.js EXPLAIN)
    { value: "nokey_chat", label: "chat without a key (1)", title: M.ANON_HELP + "." }, { value: "free", label: "free offer (2)", title: "Free: no cost." },
    { value: "watch:cyber", label: "watchlist: cyber (1)" }]);
  assert.deepStrictEqual(M.specialOptions({ special: DOC.special, models: [] }), [{ value: "", label: "all" }, { value: "*", label: "any special (0)" }]);
  assert.deepStrictEqual(M.specialOptions(null), [{ value: "", label: "all" }, { value: "*", label: "any special (0)" }]);
});

test("AT3: specialValue: a category no longer present falls back to any special", () => {
  const opts = M.specialOptions(DOC);
  assert.strictEqual(M.specialValue(opts, "free"), "free");
  assert.strictEqual(M.specialValue(opts, "*"), "*");
  assert.strictEqual(M.specialValue(opts, ""), "");
  assert.strictEqual(M.specialValue(opts, "watch:resale"), "*");
});

// ---------------------------------------------------------------- AT6 palette, pane, keys
test("AT6: palette views use the Discover hashes; no #/special or #/endpoints hash", () => {
  const views = M.paletteItems([], {}).filter((i) => i.kind === "view");
  const pairs = views.map((v) => [v.label, v.hash]);
  for (const p of [["Discover", "#/discover"], ["Discover: Endpoints", "#/discover/endpoints"], ["Discover: Free", "#/discover/free"],
                   ["Discover: Watchlist", "#/discover/watchlist"], ["Discover: Unreadable models", "#/discover/opaque"], ["Special models in the catalogue", "#/models/list/special"]]) {
    assert.ok(pairs.some((x) => x[0] === p[0] && x[1] === p[1]), p.join(" "));
  }
  assert.ok(!views.some((v) => /^#\/(special|endpoints|free)\b/.test(v.hash)));
  assert.ok(views.every((v) => M.okHref(v.hash)));
});

test("AT6: Discover hides the catalogue pane, its [ key and its keys (/ j k)", () => {
  assert.strictEqual(M.paneForView("discover"), null);
  assert.strictEqual(M.paneForView("commands"), "advanced");
  assert.strictEqual(M.paneForView("list"), "catalogue");
  assert.strictEqual(M.catalogueHidden("discover"), true);
  for (const v of ["home", "map", "list", "model", "compare"]) {        // 0.25.0: commands … new hide it too (v0250 AT4)
    assert.strictEqual(M.catalogueHidden(v), false, v);
  }
  for (const a of ["search", "next", "prev"]) assert.strictEqual(M.catalogueKeyOff(a, "discover"), true, a);
  for (const a of ["search", "next", "prev"]) assert.strictEqual(M.catalogueKeyOff(a, "list"), false, a);
  for (const a of ["theme", "palette", "newAnalysis", "pane", "console"]) assert.strictEqual(M.catalogueKeyOff(a, "discover"), false, a);
});
