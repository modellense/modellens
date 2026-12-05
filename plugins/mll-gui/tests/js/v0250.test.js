// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.25.0 (plan): Models (Map | List) replaces Map and Workbench; the remembered
// Models view; the old Map/Workbench links replaced once; the catalogue pane only in Models.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const path = require("path");
const { M, STATIC } = require("./load.js");
require(path.join(STATIC, "palette.js"));

const BAD = { view: "error", error: "not a valid link" };
const ID = "0123456789ab";

// ---------------------------------------------------------------- AT1 routes, redirects, okHref
test("AT1: the Models routes parse; bad forms are bad", () => {
  for (const h of ["", "#", "#/", "#/models"]) assert.deepStrictEqual(M.parseHash(h), { view: "home" }, h);
  assert.deepStrictEqual(M.parseHash("#/models/map"), { view: "map" });
  assert.deepStrictEqual(M.parseHash("#/models/map/" + ID), { view: "map", id: ID });
  assert.deepStrictEqual(M.parseHash("#/models/list"), { view: "list" });
  assert.deepStrictEqual(M.parseHash("#/models/list/special"), { view: "list", special: "*" });
  assert.deepStrictEqual(M.parseHash("#/models/list/special/free"), { view: "list", special: "free" });
  assert.deepStrictEqual(M.parseHash("#/models/list/special/watch:cyber"), { view: "list", special: "watch:cyber" });
  for (const bad of ["#/models/", "#/models/x", "#/models/map/", "#/models/map/ABCDEF012345", "#/models/map/0123", "#/models/map/" + ID + "/x",
                     "#/models/list/", "#/models/list/x", "#/models/list/special/", "#/models/list/special/A", "#/models/list/special/a:b:c",
                     "#/models/list/special/watch%3acyber", "#/models/list/special/x/y", "#/modelsx"]) {
    assert.deepStrictEqual(M.parseHash(bad), BAD, bad);
  }
});

const OLD = [["#/map", "#/models/map"], ["#/map/" + ID, "#/models/map/" + ID], ["#/work", "#/models/list"],
             ["#/work/special", "#/models/list/special"], ["#/work/special/watch:cyber", "#/models/list/special/watch:cyber"],
             ["#/special", "#/models/list/special"], ["#/special/catalogue", "#/models/list/special"]];

test("AT1: every old Map/Workbench link is replaced once; no target redirects or fails", () => {
  for (const [from, to] of OLD) {
    assert.deepStrictEqual(M.parseHash(from), { view: "redirect", to }, from);
    const t = M.parseHash(to);
    assert.ok(t.view !== "redirect" && t.view !== "error", to);
  }
  for (const bad of ["#/map/ABC", "#/map/" + ID + "/x", "#/work/x", "#/work/special/A", "#/work/special/"]) assert.deepStrictEqual(M.parseHash(bad), BAD, bad);
  assert.ok(!["work"].includes(M.parseHash("#/models/list").view));
});

test("AT1 (review m8): every #/models link okHref accepts parses to a real view", () => {
  const forms = ["#/models", "#/models/map", "#/models/map/" + ID, "#/models/list", "#/models/list/special",
                 "#/models/list/special/free", "#/models/list/special/watch:cyber", "#/models/list/special/no_key"];
  for (const f of forms) {
    assert.ok(M.okHref(f), f);
    assert.notStrictEqual(M.parseHash(f).view, "error", f);
  }
});

test("AT1: okHref takes the Models targets and the old forms; nothing looser", () => {
  for (const ok of ["#/models", "#/models/map", "#/models/map/" + ID, "#/models/list", "#/models/list/special", "#/models/list/special/watch:cyber",
                    ...OLD.map((x) => x[0])]) assert.ok(M.okHref(ok), ok);
  for (const no of ["#/models/", "#/models/x", "#/models/map/ABC", "#/models/list/x", "#/models/list/special/A", "#/models/list/special/"]) {
    assert.ok(!M.okHref(no), no);
  }
});

// ---------------------------------------------------------------- AT2 the remembered Models view
function store(init) {
  const d = Object.assign({}, init || {});
  return { getItem: (k) => (k in d ? d[k] : null), setItem: (k, v) => { d[k] = String(v); }, d };
}
const THROWS = { getItem: () => { throw new Error("blocked"); }, setItem: () => { throw new Error("blocked"); } };

test("AT2: modelsView reads mll-gui.models.view; the default on null, blocked or junk storage", () => {
  assert.strictEqual(M.MODELS_VIEW_KEY, "mll-gui.models.view");
  const def = M.MODELS_DEFAULT;
  assert.ok(def === "map" || def === "list");
  assert.strictEqual(M.modelsView(null), def);
  assert.strictEqual(M.modelsView(THROWS), def);
  assert.strictEqual(M.modelsView(store({ "mll-gui.models.view": "junk" })), def);
  assert.strictEqual(M.modelsView(store({ "mll-gui.models.view": "list" })), "list");
  assert.strictEqual(M.modelsView(store({ "mll-gui.models.view": "map" })), "map");
});

test("AT2 (review m8): the home target is a real view for empty, junk, unreadable and both stored values", () => {
  for (const s of [null, THROWS, store(), store({ "mll-gui.models.view": "junk" }), store({ "mll-gui.models.view": "map" }),
                   store({ "mll-gui.models.view": "list" })]) {
    const to = M.modelsHash(M.modelsView(s));
    const v = M.parseHash(to).view;
    assert.ok(v === "map" || v === "list", to);
  }
});

test("AT2: saveModelsView writes map/list only and swallows a blocked storage", () => {
  const s = store();
  M.saveModelsView(s, "list"); assert.strictEqual(s.d["mll-gui.models.view"], "list");
  M.saveModelsView(s, "junk"); assert.strictEqual(s.d["mll-gui.models.view"], "list");
  M.saveModelsView(s, "map"); assert.strictEqual(s.d["mll-gui.models.view"], "map");
  assert.doesNotThrow(() => M.saveModelsView(THROWS, "list"));
  assert.doesNotThrow(() => M.saveModelsView(null, "list"));
  assert.strictEqual(M.modelsHash("map"), "#/models/map");
  assert.strictEqual(M.modelsHash("list"), "#/models/list");
  assert.strictEqual(M.modelsHash("junk"), M.modelsHash(M.MODELS_DEFAULT));
});

// ---------------------------------------------------------------- AT3 the switch (DOM-free)
test("AT3: switchState per view: shown on Models views, Map or List checked", () => {
  assert.deepStrictEqual(M.switchState("map"), { shown: true, checked: "map" });
  // review m5: a prefix lookup and an error message are shown in the List's place (Models highlighted, List checked)
  for (const v of ["list", "model", "compare", "resolve", "error"]) assert.deepStrictEqual(M.switchState(v), { shown: true, checked: "list" }, v);
  for (const v of ["discover", "prompts", "monitor", "commands", "status", "new", "home", "redirect"]) {   // 0.29.0: monitor (was proxy)
    assert.strictEqual(M.switchState(v).shown, false, v);
  }
  assert.strictEqual(M.isModelsView("model"), true);
  assert.strictEqual(M.isModelsView("discover"), false);
});

test("AT3: toggleTarget: v and the other radio go to the other view's hash, never with an id", () => {
  assert.strictEqual(M.toggleTarget("map"), "#/models/list");
  for (const v of ["list", "model", "compare"]) assert.strictEqual(M.toggleTarget(v), "#/models/map", v);
  for (const v of ["discover", "commands", "status", "new"]) assert.strictEqual(M.toggleTarget(v), null, v);
});

test("AT3: radio keys move and wrap; other keys do nothing", () => {
  for (const k of ["ArrowRight", "ArrowDown", "ArrowLeft", "ArrowUp"]) {
    assert.strictEqual(M.switchKey("map", k), "list", k);
    assert.strictEqual(M.switchKey("list", k), "map", k);
  }
  assert.strictEqual(M.switchKey("map", "Home"), "map");
  assert.strictEqual(M.switchKey("map", "End"), "list");
  assert.strictEqual(M.switchKey("map", "x"), null);
});

test("AT3: v is the Models view key; never while typing, with a modifier or with the palette open", () => {
  const ev = (o) => Object.assign({ key: "v", ctrlKey: false, metaKey: false, altKey: false, targetTag: "DIV" }, o);
  assert.deepStrictEqual(M.keyAction(ev({})), { action: "modelsView" });
  assert.strictEqual(M.keyAction(ev({ targetTag: "INPUT" })), null);
  assert.strictEqual(M.keyAction(ev({ targetEditable: true })), null);
  assert.strictEqual(M.keyAction(ev({ ctrlKey: true })), null);
  assert.strictEqual(M.keyAction(ev({ metaKey: true })), null);
  assert.strictEqual(M.keyAction(ev({ paletteOpen: true })), null);
  assert.strictEqual(M.keyAction(ev({ key: "V" })), null);
});

// ---------------------------------------------------------------- AT4 the catalogue pane per view
test("AT4: the catalogue pane only on Models views; its keys off and [ follows", () => {
  for (const v of ["discover", "prompts", "monitor", "commands", "status", "new"]) {   // 0.29.0: monitor (was proxy)
    assert.strictEqual(M.catalogueHidden(v), true, v);
    for (const a of ["search", "next", "prev"]) assert.strictEqual(M.catalogueKeyOff(a, v), true, v + " " + a);
  }
  for (const v of ["map", "list", "model", "compare", "resolve", "error", "home", "redirect"]) {
    assert.strictEqual(M.catalogueHidden(v), false, v);
    for (const a of ["search", "next", "prev"]) assert.strictEqual(M.catalogueKeyOff(a, v), false, v + " " + a);
  }
  assert.strictEqual(M.paneForView("commands"), "advanced");
  for (const v of ["discover", "prompts", "monitor", "status", "new"]) assert.strictEqual(M.paneForView(v), null, v);   // 0.29.0: monitor (was proxy)
  for (const v of ["map", "list", "model", "compare"]) assert.strictEqual(M.paneForView(v), "catalogue", v);
  for (const a of ["theme", "palette", "newAnalysis", "pane", "console", "modelsView"]) assert.strictEqual(M.catalogueKeyOff(a, "commands"), false, a);
});

// ---------------------------------------------------------------- AT7 palette and links
test("AT7: palette views use the Models hashes; no old form", () => {
  const views = M.paletteItems([], {}).filter((i) => i.kind === "view");
  const pairs = views.map((v) => [v.label, v.hash]);
  for (const p of [["Models", "#/models"], ["Map", "#/models/map"], ["List", "#/models/list"],
                   ["Special models in the catalogue", "#/models/list/special"]]) {
    assert.ok(pairs.some((x) => x[0] === p[0] && x[1] === p[1]), p.join(" "));
  }
  assert.ok(!views.some((v) => v.hash === "#/" || /^#\/(map|work|special|endpoints|free|advanced)\b/.test(v.hash)), JSON.stringify(pairs));
  assert.ok(!views.some((v) => v.label === "Workbench"));
  assert.ok(views.every((v) => M.okHref(v.hash)));
});
