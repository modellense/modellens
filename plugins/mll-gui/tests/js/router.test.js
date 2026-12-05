// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// G7: deep links and tabs.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const { M } = require("./load.js");

const A = "3f9a1c22b7e0", B = "8c41d0e95a13";

test("model, compare, commands and home links", () => {
  assert.deepStrictEqual(M.parseHash(""), { view: "home" });
  assert.deepStrictEqual(M.parseHash("#/"), { view: "home" });
  assert.deepStrictEqual(M.parseHash(`#/model/${A}`), { view: "model", id: A, tab: "overview" });
  assert.deepStrictEqual(M.parseHash(`#/model/${A}/history`), { view: "model", id: A, tab: "history" });
  assert.deepStrictEqual(M.parseHash(`#/compare/${A}/${B}`), { view: "compare", a: A, b: B });
  // 0.23.0: Advanced is Commands; old links redirect once (bare #/advanced → #/commands)
  assert.deepStrictEqual(M.parseHash("#/advanced"), { view: "redirect", to: "#/commands" });
  assert.deepStrictEqual(M.parseHash("#/advanced/fingerprint/list"), { view: "redirect", to: "#/commands/fingerprint/list" });
  assert.deepStrictEqual(M.parseHash("#/commands/fingerprint/list"), { view: "commands", path: ["fingerprint", "list"] });
});

test("a prefix asks for resolution, never a guess", () => {
  assert.deepStrictEqual(M.parseHash("#/model/3f9a/evidence"), { view: "resolve", prefix: "3f9a", tab: "evidence" });
  assert.deepStrictEqual(M.parseHash("#/model/3f9a1c22b7e/overview"), { view: "resolve", prefix: "3f9a1c22b7e", tab: "overview" });
  assert.strictEqual(M.resolveText({ ambiguous: 3 }), "ambiguous: 3 models");
});

test("bad links", () => {
  for (const h of ["#/model/..", "#/model/../x", `#/model/${A}%2fevidence`, `#/model/${A}/overview/extra`,
                   "#/model/3F9A1C22B7E0", "#/model/3f9", `#/model/${A}/nope`, "#/compare/" + A, "#/x",
                   `#/compare/${A}/${B}/z`, "#/advanced/../x", "#/advanced/a%2fb", "javascript:alert(1)",
                   `#/model/${A}//`, "#/model/" + "a".repeat(13)]) {
    assert.deepStrictEqual(M.parseHash(h), { view: "error", error: "not a valid link" }, h);
  }
  assert.deepStrictEqual(M.parseHash(`#/compare/${A}/${A}`), { view: "error", error: "pick two different models" });
});

test("tab numbers follow the order; the shown tabs are numbered 1, 2, 3, … (owner 2026-11-29)", () => {
  assert.deepStrictEqual(M.tabsFor("file", true).map((t) => [t.id, t.n]),
    [["overview", 1], ["evidence", 2], ["weights", 3], ["evals", 4], ["chat", 5]]);   // 0.28.0 (D8): Modify under Weights
  assert.deepStrictEqual(M.tabsFor("endpoint", true).map((t) => [t.id, t.n]),
    [["overview", 1], ["evidence", 2], ["history", 3], ["evals", 4], ["modify", 5], ["chat", 6]]);
  assert.deepStrictEqual(M.tabsFor("endpoint", false).map((t) => [t.id, t.n]),
    [["overview", 1], ["evidence", 2], ["history", 3], ["evals", 4], ["chat", 5]]);
  assert.strictEqual(M.tabByNumber("file", true, 3), "weights");
  assert.strictEqual(M.tabByNumber("file", true, 7), null);
  assert.strictEqual(M.modelHash(A, "evals"), `#/model/${A}/evals`);
  assert.throws(() => M.modelHash("../x", "evals"));
});

test("back and forward replay through parseHash (hashchange)", () => {
  const seen = [];
  const history = [`#/model/${A}/overview`, `#/model/${A}/evidence`, `#/compare/${A}/${B}`];
  for (const h of history) seen.push(M.parseHash(h).view);
  for (const h of history.slice().reverse()) seen.push(M.parseHash(h).view);
  assert.deepStrictEqual(seen, ["model", "model", "compare", "compare", "model", "model"]);
});
