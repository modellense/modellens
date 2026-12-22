// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// G6: the adversarial corpus through every renderer; the output is element descriptions (no HTML anywhere).
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const { M, h } = require("./load.js");

const BIDI = /[\u202a-\u202e\u2066-\u2069\u200b-\u200f\u2028\u2029\ufeff\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/;
const ID = "3f9a1c22b7e0";
const CORPUS = ["<script>alert(1)</script>", "<img src=x onerror=alert(1)>", "javascript:alert(1)",
                "a\u202eevil\u2066x", "zero\u200bwidth", "x".repeat(1024 * 1024), ID, "&amp;&#x3c;", "\u0007\u001b[31m"];
const ALLOWED_PROPS = new Set(["class", "text", "title", "href", "type", "value", "id", "for", "role", "tabindex",
  "checked", "disabled", "hidden", "colspan", "aria-label", "aria-selected", "aria-expanded", "data-id", "data-tab", "data-act", "data-i", "aria-haspopup",
  "aria-level", "aria-setsize", "aria-posinset", "data-key",   // 0.3.0: the catalogue tree
  "name", "min", "max", "step", "placeholder", "selected", "style-width",
  "style-height", "aria-current",   // 0.5.0: the console (height, the shown entry)
  "aria-disabled", "data-i",        // 0.6.0: the command palette's options
  "aria-hidden",                    // 0.7.0: the monogram badges
  "onclick", "onchange", "oninput"]);

function walk(node, visit) {
  if (typeof node === "string") { visit({ text: node }); return; }
  if (!node || typeof node !== "object") return;
  visit(node);
  for (const k of node.kids || []) walk(k, visit);
}

function check(tree, where) {
  walk(tree, (n) => {
    const texts = [];
    if (n.text !== undefined) texts.push(n.text);
    for (const [k, v] of Object.entries(n.props || {})) {
      assert.ok(ALLOWED_PROPS.has(k), `${where}: prop ${k}`);
      if (typeof v === "string") texts.push(v);
      if (k === "href") assert.match(v, /^#\/(model\/[0-9a-f]{12}(\/[a-z]+)?|compare\/[0-9a-f]{12}\/[0-9a-f]{12}|models\/map\/[0-9a-f]{12})$/, where);   // 0.25.0: #/models/map/<id>
    }
    for (const t of texts) {
      assert.ok(!BIDI.test(t), `${where}: raw control/bidi/zero-width character`);
      assert.ok(t.length <= M.MAX_TEXT + 40, `${where}: text not cut (${t.length})`);
    }
  });
}

test("show() makes bidi, zero-width and controls visible and cuts long text", () => {
  assert.strictEqual(M.show("a\u202eb"), "a\\u202eb");
  assert.strictEqual(M.show("z\u200bw"), "z\\u200bw");
  assert.ok(M.show("x".repeat(5000)).endsWith("… (3000 more characters)"));
  assert.strictEqual(M.show(null), "");
  assert.strictEqual(M.show({ a: "<b>" }), '{"a":"<b>"}');
});

test("every renderer, every corpus string", () => {
  for (const s of CORPUS) {
    const model = { model_id: ID, kind: "file", name: s, family: s, location: s, updated_at: s, model_hint: s,
      fields: [{ field: s, value: s, confidence: 0.5, sources: [s], conflicts: [{ value: s, score: 0.2, sources: [s] }] }],
      flags: { [s]: s }, lineage: { parent_model_id: s, parent_missing: false, children: [{ model_id: s, field: s }],
      status: s } };
    check(M.renderOverview(h, model, new Set([ID])), "overview");
    check(M.renderEvidenceRows(h, [{ field: s, value: s, source: s, method: s, confidence: 0.4, note: s }]), "evidence");
    check(M.renderHistory(h, [{ ts: s, rounds: 1, fields: 2 }], [{ field: s, a: s, b: s }]), "history");
    check(M.renderTensorRows(h, [{ name: s, numel: 3, dtype: s, layer: s, shape: [s] }]), "weights");
    check(M.renderEvals(h, [{ eval_id: s, suite: s, metrics: { [s]: s }, created_at: s }]), "evals");
    check(M.renderCatalogueRow(h, { model: { model_id: s, kind: s, name: s, family: s, location: s }, depth: 1, mark: s },
                               { selected: true }), "catalogue");
    check(M.renderCatalogueRow(h, { model: { model_id: ID, kind: s, name: s, family: s, location: s }, depth: 3, lin: 1,
                                    mark: s, note: "↖ parent in " + s }, { selected: false }), "catalogue tree row");
    for (const g of M.groupRows([{ model_id: ID, kind: "endpoint", name: s, location: "https://h.test/" + s,
                                   provider: { name: s, kind: s } }, { model_id: ID, kind: "file", name: s, location: "/" + s + "/f" }], {})) {
      if (g.type === "group") check(M.renderGroupRow(h, g, { cursor: true }), "catalogue group");
    }
    check(M.renderCompare(h, M.compareFields(model, model)), "compare");
    check(M.renderGate(h, { gate_id: s, verdict: s, child_model_id: s, parent_model_id: s, created_at: s,
                            report: { metrics: { [s]: { parent: 0.5, child: 0.6, verdict: s, reason: s } }, warnings: [s] } }),
          "gate");
    check(M.renderPlan(h, { plan: { [s]: s, nested: [s] }, unknown_params: [s], plan_sha256: s, job_id: s }), "plan");
    check(M.renderJobLines(h, [{ n: 0, s: "err", t: s }]), "drawer");
    // 0.5.0: console entries and the plan/refusal/keyless/dry-run panels moved into them
    M.resetConsole();
    check(M.renderEntryRow(h, M.addEntry(M.consoleState(), { kind: "job", title: s, badge: "failed", cmdline: s }), { shown: true }), "console row");
    check(M.advanced.planEntryNodes(h, { cmdline: s, warnings: [{ id: s, text: s }], cost: s,
      plan: { command: s, targets: [{ provider: s, model: s, host_class: s, requests_min: 1, requests_max: 2,
        credentials: { sent: false, reason: s }, stages: [{ name: s, requests_min: 1, requests_max: 1, max_output_tokens: 1 }] }],
        notes: [s], plugins_ran: [s], refused: { plugin: s, reason: s } } }), "plan entry");
    check(M.advanced.errorNodes(h, { status: 403, data: { error: s, stdout: s, stderr: s } }), "refusal entry");
    check(M.advanced.dryRunNodes(h, { count: 1, cmdline: s, items: [{ id: s, name: s, location: s }], whole_catalogue: true, stderr: s }), "dry run entry");
    check(M.renderParamForm(h, "quantize", { [s]: { type: "enum", choices: [s], default: s, help: s } }), "params");
    // 0.4.0: the Free models view
    check(M.renderFree(h, M.freeRows([{ model: s, source: s, provider: s, basis: s, context: 5, last_checked: s,
                                        status: "current", endpoint: s, target: s, pin: s, usable: { status: s, at: s } },
                                      { model: s, source: s, provider: s, basis: s, status: "gone", gone_at: s }],
                                     { showGone: true })), "free");
    // 0.10.0: the Watchlist tab (links only #/model/<id>[/actions]; a report URL is text)
    check(M.renderWatchlist(h, M.watchlistRows({ rows: [{ id: s, name: s, kind: s, categories: [s], confidence: 0.7, date: s,
      items: [{ category: s, signal: s, text: s, source: s, confidence: 0.7, date: s }] }, { id: ID, name: s, kind: "file",
      categories: ["cyber"], confidence: 1, date: s, items: [] }] }, {})), "watchlist");
    check(M.renderRules(h, { watchlist_version: 1, categories: [{ id: s, title: s, signals: [s], tokens: [s],
      confidence: { name: 0.6, tag: s }, refusal_rate_max: s, indicators: [s], edit_types: [s] }],
      reports: [{ publisher: s, title: s, url: s, date: s, models: [s], note: s, origin: s }],
      overlay: { path: s, state: s, tokens: 0, reports: 1, reason: s } }), "watchlist rules");
  }
});

// 0.7.0: History rows, the slot status and counts, monogram badges (every corpus string)
test("history rows, status, counts and monograms, every corpus string", () => {
  for (const s of CORPUS) {
    const H = M.newHistory();
    M.historyFromApi(H, "POST", "/api/run", { path: [s] }, { status: 200, data: { job: s, cmdline: s } }, 5);
    M.historyFromApi(H, "POST", "/api/plan", { path: [s] }, { status: 403, data: { error: s } }, 5);
    M.historyFromApi(H, "POST", "/api/shell/parse", {}, { status: 400, data: { error: s, kept: s, secret: false } }, 5);
    for (const r of H.rows) check(M.renderHistoryRow(h, r), "history row");
    check(M.renderStatus(h, { run: { id: s, path: [s], state: s, started: s }, analysis: { kind: s, state: s } }), "status");
    check(M.renderCounts(h, M.historyCounts(H.rows)), "counts");
    check(M.monoBadge(h, { family: s }), "monogram");
    check(M.renderCatalogueRow(h, { model: { model_id: ID, kind: s, name: s, family: s, vendor: s, location: s }, depth: 1 }, {}), "catalogue + badge");
  }
});

// 0.6.0: the command palette's list (labels, hints and reasons come from command_tree())
test("palette rows, every corpus string", () => {
  require(require("path").join(require("./load.js").STATIC, "palette.js"));
  for (const s of CORPUS) {
    const items = M.paletteItems([{ group: s, commands: [{ label: s, path: ["x"], fields: [] },
                                                         { label: s, path: ["y"], fields: [], excluded: s }] }], {});
    check(M.renderPaletteList(h, M.paletteFilter(items, ""), 0), "palette");
  }
});

test("an ID-shaped evidence value is not a link; a stored lineage parent is", () => {
  const rows = M.renderEvidenceRows(h, [{ field: "x", value: ID, source: "s", method: "s", confidence: 1, note: null }]);
  let links = 0;
  walk(rows, (n) => { if (n.props && n.props.href) links++; });
  assert.strictEqual(links, 0);
  const model = { model_id: "aaaaaaaaaaa1", kind: "file", fields: [], flags: {},
                  lineage: { parent_model_id: ID, parent_missing: false, children: [] } };
  let hrefs = [];
  walk(M.renderOverview(h, model, new Set([ID, "aaaaaaaaaaa1"])), (n) => { if (n.props && n.props.href) hrefs.push(n.props.href); });
  assert.deepStrictEqual(hrefs, [`#/model/${ID}/overview`]);
  hrefs = [];
  walk(M.renderOverview(h, model, new Set(["aaaaaaaaaaa1"])), (n) => { if (n.props && n.props.href) hrefs.push(n.props.href); });
  assert.deepStrictEqual(hrefs, []);                       // not in the catalogue: no link
});

test("collectParams sends only keys the user set, typed by the spec", () => {
  const spec = { bits: { type: "integer", default: 4 }, qlora: { type: "boolean", default: false },
                 target_modules: { type: ["array", "string"], default: null }, metadata: { type: "object", default: {} },
                 name: { type: "string", default: null } };
  assert.deepStrictEqual(M.collectParams(spec, { bits: "", qlora: null, name: "" }), { params: {}, errors: [] });
  assert.deepStrictEqual(M.collectParams(spec, { bits: "8", qlora: true, target_modules: "all-linear",
                                                 metadata: '{"k":"v"}', name: "x" }),
    { params: { bits: 8, qlora: true, target_modules: "all-linear", metadata: { k: "v" }, name: "x" }, errors: [] });
  assert.deepStrictEqual(M.collectParams(spec, { metadata: "{nope" }).errors, ["metadata: not valid JSON"]);
  assert.deepStrictEqual(M.collectParams(spec, { bits: "x" }).errors, ["bits: expected an integer"]);
});
