// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// offers no longer free are shown by default, counted in words and never labelled Free
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");
const { M } = require("./load.js");

const o = (model, status, provider) => ({ model, status, provider: provider || "p", source: "openrouter", gone_at: status === "gone" ? "2026-12-15T00:00:00+00:00" : null });
const OFFERS = [o("a", "current"), o("b", "current", "q"), o("c", "gone")];

test("the count line names current and no longer free offers", () => {
  assert.equal(M.countLine(0, OFFERS, { showGone: true }), "2 current offers · 1 no longer free");
  assert.equal(M.countLine(0, OFFERS, { showGone: false }), "2 current offers · 1 no longer free (hidden)");
  assert.equal(M.countLine(1, OFFERS, { showGone: true, provider: "q" }), "1 saved model · 1 current offer");
});

test("a gone offer is never labelled Free; a current one is", () => {
  assert.equal(M.fromOffer(OFFERS[2]).free, false);
  assert.equal(M.fromOffer(OFFERS[0]).free, true);
});

test("the view starts with them shown", () => {
  const src = fs.readFileSync(path.join(__dirname, "../../mll_gui/static/free.js"), "utf8");
  assert.match(src, /source: "", showGone: true \}/);
});
