// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.48.0 (core): the Host group filter and grouping (AT5 pure rules, AT6 the List, AT7 the Map's decisions).
// The mounted map is in v0120.test.js (its DOM stub).
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const path = require("path");
const { M, h, STATIC } = require("./load.js");
const map = require(path.join(STATIC, "map.js"));
const read = (f) => fs.readFileSync(path.join(STATIC, f), "utf8");

const id = (n) => String(n).padStart(12, "0");
const ep = (n, groups, extra) => Object.assign({ model_id: id(n), name: "m" + n, kind: "endpoint", location: "https://h" + n + ".example/v1", host_groups: groups,
                                                 updated_at: "2026-12-22T00:00:00" }, extra);
const MODELS = [ep(1, ["lab"]), ep(2, ["cloud"]), ep(3, ["inference", "router"], { host_why: "Two: serves and routes (from its own page)" }), ep(4, []), ep(5, ["local"]),
                { model_id: id(6), name: "f", kind: "file", location: "/m/f", updated_at: "2026-12-22T00:00:00" }, ep(7, ["router"])];
const DOC = { models: MODELS, host_groups: [{ id: "lab", label: "Labs", help: "Sells its own" }, { id: "cloud", label: "Cloud platforms", help: "" },
                                            { id: "inference", label: "Inference hosts", help: "" }, { id: "router", label: "Routers", help: "" }] };
const ids = (ms) => ms.map((m) => Number(m.model_id));

test("AT5: options with counts; a host in two groups counts in both; every model is under at least one option", () => {
  const opts = M.hostGroupOptions(DOC);
  assert.deepStrictEqual(opts.map((o) => o.label), ["all", "Labs (1)", "Cloud platforms (1)", "Inference hosts (1)", "Routers (2)",
                                                    "More than one group (1)", "Not classified (1)", "Local (2)"]);
  for (const m of MODELS) assert.ok(opts.slice(1).some((o) => M.inHostGroup(m, o.value)), m.name);
  assert.ok(MODELS.every((m) => M.inHostGroup(m, "")));
  assert.match(opts[1].title, /^Sells its own\. A sorting aid, not a measurement\.$/);
  assert.match(opts.find((o) => o.value === "none").title, /never guessed.*host_groups\.yaml/);
  assert.deepStrictEqual(M.hostGroupOptions({ models: MODELS }), []);         // an older core: no filter at all
  assert.strictEqual(M.hostGroupValue(opts, "router"), "router");
  assert.strictEqual(M.hostGroupValue([], "router"), "");
});

test("AT5: one label per row; two groups have a label of their own; files and local servers are Local", () => {
  assert.deepStrictEqual(MODELS.map(M.hostGroupKey), ["Labs", "Cloud platforms", "Inference hosts + Routers", "Not classified", "Local", "Local", "Routers"]);
  assert.strictEqual(M.hostGroupKey(ep(8, ["router", "inference"])), "Inference hosts + Routers");       // the core's order, not the row's
  assert.strictEqual(M.hostGroupText(MODELS[2]), "Inference hosts + Routers. Two: serves and routes (from its own page)");
  assert.match(M.hostGroupText(MODELS[3]), /^Not classified\. Add a row to host_groups\.yaml/);
  assert.strictEqual(M.hostGroupText({ kind: "endpoint" }), "");              // an older core says nothing
});

test("AT6: the List filters by host group, with the other filters, and shows the group on each endpoint's heading", () => {
  const f = (hostGroup, more) => ids(M.filterModels(MODELS, Object.assign({ hostGroup }, more)));
  assert.deepStrictEqual(f("router"), [3, 7]);
  assert.deepStrictEqual(f("inference"), [3]);
  assert.deepStrictEqual(f("multi"), [3]);
  assert.deepStrictEqual(f("none"), [4]);
  assert.deepStrictEqual(f("local"), [5, 6]);
  assert.deepStrictEqual(f("local", { kind: "file" }), [6]);
  assert.strictEqual(f("").length, MODELS.length);
  const rows = M.catalogueRows(MODELS, { group: true, lineage: true, home: "", closed: new Set(), viewClosed: null, searching: false });
  const tag = (host) => rows.find((r) => r.type === "group" && String(r.full).includes(host)).hostTag;
  assert.deepStrictEqual([tag("h1."), tag("h3."), tag("h4."), tag("h5.")], ["lab", "inference + router", "not classified", "local"]);
  const li = M.renderGroupRow(h, Object.assign({}, rows.find((r) => String(r.full).includes("h3.")), { providerText: "Two (operator)" }), {});
  assert.strictEqual(li.kids[2].props.text, "inference + router · Two (operator)");
  assert.match(li.props.title, /\ninference \+ router · Two \(operator\)$/);
  assert.match(M.renderCatalogueRow(h, { model: MODELS[2], depth: 0 }, {}).props.title, /\nHost group: Inference hosts \+ Routers\. Two: /);
});

test("AT7: the Map offers Host group only when the core classifies; it clusters and remounts on it", () => {
  assert.ok(map.groupsFor(DOC).some((g) => g.id === "hostgroup"));
  assert.ok(!map.groupsFor(null).some((g) => g.id === "hostgroup"));
  const lay = map.layout(MODELS, { group: "hostgroup" });
  assert.deepStrictEqual(lay.outers.map((o) => o.key + ":" + o.members.length).sort(),
                         ["Cloud platforms:1", "Inference hosts + Routers:1", "Labs:1", "Local:2", "Not classified:1", "Routers:1"]);
  const next = MODELS.map((m) => (m.model_id === id(4) ? Object.assign({}, m, { host_groups: ["cloud"] }) : m));
  assert.strictEqual(map.mapChange(MODELS, next, { group: "family" }), "update");
  assert.strictEqual(map.mapChange(MODELS, next, { group: "hostgroup" }), "remount");
  assert.strictEqual(map.mapChange(MODELS, next, { group: "family", within: "hostgroup" }), "remount");
  assert.strictEqual(map.mapChange(MODELS, next, { group: "family", hostGroup: "none" }), "remount");
  assert.strictEqual(map.mapChange(MODELS, next, { group: "family", hostGroup: "lab" }), "update");
});

test("AT7: the page wires both filters, and opening a list from elsewhere clears it", () => {
  const ws = read("workspace.js"), html = read("index.html");
  assert.match(html, /<label id="f-hostgroup-box"[^>]*hidden>Host group <select id="f-hostgroup">/);
  const fn = (name) => ws.slice(ws.indexOf("function " + name + "("), ws.indexOf("\n  }\n", ws.indexOf("function " + name + "(")));
  for (const name of ["showList", "showDuplicates"]) assert.match(fn(name), /st\.filter\.hostGroup = "";[^]*paintHostGroup\(\)/, name);
  assert.ok(ws.includes('st.filter.hostGroup = $("f-hostgroup").value; renderCatalogue();'));
  assert.match(fn("applyCatalogue"), /paintHostGroup\(\);\s*renderCatalogue\(\)/);
  assert.ok(ws.includes("M.map.update(st.models, st.catDoc)") && ws.includes("r.id || st.sel, st.catDoc)"));
});
