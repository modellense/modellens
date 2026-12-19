// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// core 0.63.0: an endpoint row of the watchlist (`id` null, kind endpoint) names the endpoint and how
// many saved models are there; it gets no model link and no action.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const path = require("path");
globalThis.location = globalThis.location || { hash: "" };
const { M, h, STATIC } = require("./load.js");
require(path.join(STATIC, "watchlist.js"));

const ROW = { id: null, endpoint: "https://openrouter.ai/api/v1", profiles: 261, name: "https://openrouter.ai/api/v1",
  kind: "endpoint", categories: ["cyber"], confidence: 0.45, date: "2026-12-15",
  items: [{ category: "cyber", signal: "listed", text: "listed by this endpoint: openai/gpt-5.6-cyber (1 of 474 listed ids match)",
            source: "keyless:GET /models", confidence: 0.45, date: "2026-12-15" }] };

test("an endpoint row is recognised and described", () => {
  assert.ok(M.isEndpointRow(ROW));
  assert.ok(!M.isEndpointRow(Object.assign({}, ROW, { id: "0123456789ab" })));
  assert.ok(!M.isEndpointRow({ id: null, kind: "listing", endpoint: "x" }));
  assert.strictEqual(M.endpointLine(ROW), "endpoint: what it lists, not a model; 261 saved models there");
  assert.strictEqual(M.endpointLine(Object.assign({}, ROW, { profiles: 1 })), "endpoint: what it lists, not a model; 1 saved model there");
});

test("the table shows the line and no model link", () => {
  const s = JSON.stringify(M.renderWatchlist(h, [ROW]));
  assert.ok(s.includes("261 saved models there"));
  assert.ok(!s.includes("#/model/"));
});

test("review M2: the summary counts endpoint rows apart", () => {
  const prow = { id: "0123456789ab", name: "m", kind: "endpoint", categories: ["cyber"], confidence: 0.6, date: "2026-12-15", items: [] };
  const line = M.summaryLine({ rows: [ROW, prow], unlisted: 260, profiles: 262 }, 2);
  assert.strictEqual(line, "2 of 2 listed shown; 260 of 262 profiles with no match (not listed); 1 endpoint row (what an endpoint lists)");
  assert.ok(!M.summaryLine({ rows: [prow], unlisted: 0, profiles: 1 }, 1).includes("endpoint row"));
});
