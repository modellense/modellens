// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.4.0: the Free models view's DOM-free parts: filter, sort, the prefilled values of
// "Probe this" and "Check", and the #/free link.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const { M, h } = require("./load.js");

const NV = "nvidia/nemotron-3.5-lightning:free";
const ROWS = [
  { source: "openrouter", model: NV, provider: "Nvidia", basis: "free_id", pin: "nvidia", endpoint: "openrouter",
    target: "openrouter", status: "current", last_checked: "2026-11-27T10:00:00+00:00" },
  { source: "openrouter", model: "openrouter/free", provider: "any free model", basis: "router", pin: null,
    endpoint: "openrouter", target: "openrouter", status: "current", last_checked: "2026-11-26T10:00:00+00:00" },
  { source: "hf-router", model: "a/model", provider: "DeepInfra", basis: "flag", endpoint: "hf-router",
    target: "http://127.0.0.1:9/v1", status: "current", last_checked: "2026-11-25T10:00:00+00:00" },
  { source: "openrouter", model: "b/gone:free", provider: "Baidu", basis: "free_id", pin: "baidu",
    endpoint: "openrouter", status: "gone", gone_at: "2026-11-27T00:00:00+00:00", last_checked: "2026-11-20T00:00:00+00:00" },
  { source: "openrouter", model: "c/x:free", provider: "not checked (stopped at HTTP 429)", basis: "free_id",
    endpoint: "openrouter", status: "current", last_checked: "2026-11-24T00:00:00+00:00" },
  { source: "tiers", model: "all", provider: "gemini", basis: "documented", endpoint: "gemini", status: "current",
    last_checked: "2026-11-27T00:00:00+00:00" },
];

test("#/free is a view; nothing else under it", () => {
  assert.deepStrictEqual(M.parseHash("#/free"), { view: "redirect", to: "#/discover/free" });   // 0.24.0: Discover's Free tab
  assert.deepStrictEqual(M.parseHash("#/free/x"), { view: "error", error: "not a valid link" });
});

test("filter by provider and source, gone only when asked, by model", () => {
  assert.deepStrictEqual(M.freeRows(ROWS, {}).map((o) => o.model),
                         ["a/model", "all", "c/x:free", NV, "openrouter/free"]);
  assert.ok(M.freeRows(ROWS, { showGone: true }).some((o) => o.status === "gone"));
  assert.deepStrictEqual(M.freeRows(ROWS, { provider: "Nvidia" }).map((o) => o.model), [NV]);
  assert.deepStrictEqual(M.freeRows(ROWS, { source: "hf-router" }).map((o) => o.model), ["a/model"]);
  // the headers sort (sorttable.js); Last check = the newest check of the offer, offers never checked last
  const checked = ROWS.map((o) => (o.model === NV ? Object.assign({}, o, { usable: { status: "answered", at: "2026-11-27T11:00:00+00:00" } }) : o));
  const rows = M.freeRows(checked, { showGone: true }).map(M.fromOffer), col = M.sortCols(null)[3];
  assert.strictEqual(rows[M.sortOrder(rows, col.get, col.desc)[0]].model, NV);
  assert.strictEqual(M.sortCols(null).length, M.COLUMNS.length);
  assert.deepStrictEqual(M.freeFilters(ROWS).sources, ["hf-router", "openrouter", "tiers"]);
  assert.deepStrictEqual(M.freeRows(null, {}), []);
});

test("Probe this fills the three values; pin only for an openrouter provider row with a slug", () => {
  assert.deepStrictEqual(M.probeValues(ROWS[0]), { base_url: "openrouter", model: NV, route_pref: ["pin:nvidia"] });
  assert.deepStrictEqual(M.probeValues(ROWS[1]), { base_url: "openrouter", model: "openrouter/free" });
  assert.deepStrictEqual(M.probeValues(ROWS[2]), { base_url: "http://127.0.0.1:9/v1", model: "a/model" });
  assert.strictEqual(M.probeValues(ROWS[3]), null);                    // gone
  assert.deepStrictEqual(M.probeValues(ROWS[4]), { base_url: "openrouter", model: "c/x:free" });   // no pin
  assert.strictEqual(M.probeValues(ROWS[5]), null);                    // a tier of `all`: no model to probe
});

test("Check names the model, its source and a checked provider", () => {
  assert.deepStrictEqual(M.checkValues(ROWS[0]), { model: NV, source: "openrouter", provider: "Nvidia" });
  assert.deepStrictEqual(M.checkValues(ROWS[4]), { model: "c/x:free", source: "openrouter" });
  assert.strictEqual(M.checkValues(ROWS[3]), null);
  assert.strictEqual(M.checkValues(ROWS[5]), null);
});

test("rows render buttons only where an action applies, no links", () => {
  const t = M.renderFree(h, M.freeRows(ROWS, { showGone: true }));
  const buttons = [];
  const hrefs = [];
  (function walk(n) {
    if (!n || typeof n !== "object") return;
    if (n.tag === "button") buttons.push(n.props["data-act"]);
    if (n.props && n.props.href) hrefs.push(n.props.href);
    for (const k of n.kids || []) walk(k);
  })(t);
  assert.deepStrictEqual(hrefs, []);
  assert.strictEqual(buttons.filter((b) => b === "menu").length, 5);        // Probe is in the "⋯" menu (2026-12-22); the `all` tier has only Copy there
  assert.strictEqual(buttons.filter((b) => b === "main").length, 4);
});

test("an Update that ends re-reads only while the view is mounted; nothing reads on its own", () => {
  const calls = [];
  const api = M.api;
  M.api = async (...a) => { calls.push(a); return { status: 200, data: {} }; };
  try {
    M.onConfirmDone(["free", "update"], { exit: 0 });       // the view is not mounted (node): no read
    M.onConfirmDone(["probe"], { exit: 0 });
  } finally { M.api = api; }
  assert.deepStrictEqual(calls, []);
});
