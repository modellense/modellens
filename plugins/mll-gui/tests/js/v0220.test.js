// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.22.0: the Endpoints statistics as charts, the filter box and Fetch host details
// wording, the China group shown with the core's comparison.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const path = require("path");
const { M, h, STATIC } = require("./load.js");
require(path.join(STATIC, "endpoints.js"));

function texts(node, out = []) {
  if (!node || typeof node !== "object") { if (typeof node === "string") out.push(node); return out; }
  if (node.props && node.props.text !== undefined) out.push(String(node.props.text));
  for (const k of node.kids || []) texts(k, out);
  return out;
}
function find(node, pred, out = []) {
  if (!node || typeof node !== "object") return out;
  if (pred(node)) out.push(node);
  for (const k of node.kids || []) find(k, pred, out);
  return out;
}
const HTTPS = ["https", "//"].join(":");

// 14 holders (so top 10 + Other), endpoints e0..e13; e12 and e13 also share one holder with e0
const holders = Array.from({ length: 14 }, (_, i) => ({ value: "Holder " + i, endpoints: i === 13 ? ["e12", "e13"] : ["e" + i] }));
const endpoints = Object.fromEntries(Array.from({ length: 14 }, (_, i) => ["e" + i, { host: "h" + i, local: false, looked_at: "2026-12-05", countries: ["US"] }]));
endpoints.loc = { host: null, local: true };
endpoints.never = { host: "n", local: false, looked_at: null };
const DOC = {
  endpoints, by_holder: holders, by_country: [{ value: "US", endpoints: ["e0", "e1"] }, { value: "HK", endpoints: ["e2"] }],
  by_asn: [{ value: 64500, endpoints: ["e0"] }], by_city: [], by_registrar: [{ value: "Reg", endpoints: ["e0"] }],
  by_registry: [{ value: "arin", endpoints: ["e0", "e1", "e3"] }, { value: "apnic", endpoints: ["e2"] }],
  regions: { same: 10, differs: 2, not_compared: 1, not_looked_up: 1, local: 1 },
  shared: [{ kind: "address", value: "192.0.2.10", endpoints: ["e0", "e1"] }, { kind: "network", value: "192.0.2.0/24", endpoints: ["e0", "e1", "e2"] }],
  contacts: [{ role: "abuse", email: "abuse@x.example", endpoints: ["e0"] }], truncated: {},
};

test("AT2: model: tiles, top 10 + Other (distinct rest endpoints), shares, donut and stack parts", () => {
  const m = M.statsModel(DOC);
  assert.deepStrictEqual(m.tiles.map((t) => [t.key, t.value]), [["endpoints", "16"], ["fetched", "14"], ["countries", "2"], ["providers", "14"], ["differs", "2"]]);
  assert.ok(m.tiles[4].warn);
  const prov = m.sections.find((s) => s.title === "Providers");
  assert.strictEqual(prov.kind, "bars");
  assert.strictEqual(prov.items.length, 11);
  const other = prov.items[10];
  assert.ok(other.other && other.label.startsWith("Other (4") && other.search === "");
  assert.strictEqual(other.count, 4);                                        // Holder 10-13: e10, e11, e12, e13 once each
  assert.strictEqual(prov.items[0].share, 7);                                // 1 of 14 endpoints with host details (the core's order kept)
  assert.deepStrictEqual(m.sections.map((s) => [s.title, s.kind]), [["Countries", "bars"], ["Providers", "bars"], ["ASNs", "bars"], ["Registrars", "bars"],
    ["Registries", "donut"], ["Listed vs measured", "stack"], ["Shared infrastructure", "graph"], ["Role mailboxes", "list"]]);
  const st = m.sections.find((s) => s.kind === "stack");
  assert.deepStrictEqual(st.items.map((x) => [x.key, x.count]), [["same", 10], ["differs", 2], ["not_compared", 1], ["not_looked_up", 1], ["local", 1]]);
  assert.strictEqual(m.sections[0].note, "Measured region: the " + M.HOST_NOTE + ".");
  for (const bad of [null, 3, "x", { by_holder: [null, 7, "x"], regions: "no", shared: [1] }]) {
    const b = M.statsModel(bad);
    assert.deepStrictEqual(b.sections, []);
    assert.strictEqual(b.tiles.length, 5);
  }
  // review n1/n5: odd counts read as 0, a null value is no item
  const odd = M.statsModel({ regions: { same: -3, differs: Infinity, local: "x", not_compared: 2 }, by_asn: [{ value: null, endpoints: ["a"] }] });
  assert.strictEqual(odd.tiles[4].value, "0");
  assert.deepStrictEqual(odd.sections.map((x) => x.title), ["Listed vs measured"]);
  assert.deepStrictEqual(odd.sections[0].items.map((x) => [x.key, x.count]), [["not_compared", 2]]);
  const g = M.graphModel(m.sections.find((s) => s.kind === "graph").items);
  assert.deepStrictEqual(g.names, ["e0", "e1", "e2"]);
  assert.strictEqual(g.links.length, 5);
  // review of the browser pass: endpoints round-robin across values, so a later value keeps its links under the cap
  const many = [{ endpoints: Array.from({ length: 30 }, (_, i) => "a" + i) }, { endpoints: ["b0", "b1"] }];
  const gm = M.graphModel(many);
  assert.strictEqual(gm.names.length, 24);
  assert.ok(gm.links.filter(([i]) => i === 1).length === 2 && gm.moreNames === 8);
});

test("AT3: charts: a bar per item with its count, differs as warn, clicks and Enter fill the filter; tables only when asked", () => {
  const picked = [];
  const pick = (v) => picked.push(v);
  const panel = M.renderStats(h, DOC, pick, { svg: h });
  const bars = find(panel, (n) => n.props.class === "ep-bar");
  assert.ok(bars.length >= 11 + 2 + 1 + 1);
  const holder0 = bars.find((b) => b.props["data-search"] === "Holder 0");
  assert.strictEqual(holder0.tag, "button");
  assert.ok(texts(holder0).includes("1 · 7%"));
  const fills = find(holder0, (n) => /ep-bar-fill/.test(n.props.class || ""));
  assert.match(fills[0].props["style-width"], /^\d+(\.\d)?%$/);
  holder0.props.onclick();
  const otherBar = bars.find((b) => texts(b)[0].startsWith("Other"));
  assert.strictEqual(otherBar.tag, "div");                                   // Other is not clickable
  const warn = find(panel, (n) => /seg-differs/.test(n.props.class || "") && /warn/.test(n.props.class));
  assert.strictEqual(warn.length, 1);
  assert.strictEqual(warn[0].props.text, "2");
  const slice = find(panel, (n) => n.tag === "path" && n.props.role === "button")[0];
  assert.match(slice.props["aria-label"], /arin: 3/);
  slice.props.onkeydown({ key: "Enter", preventDefault() {} });
  const node = find(panel, (n) => n.tag === "g" && n.props["aria-label"] && n.props["aria-label"].startsWith("network"))[0];
  node.props.onclick();
  assert.deepStrictEqual(picked, ["Holder 0", "arin", "192.0.2.0/24"]);
  for (const n of find(panel, (x) => x.tag === "path" || x.tag === "g" || x.tag === "circle")) {
    for (const k of Object.keys(n.props)) assert.ok(!["style", "href", "xlink:href"].includes(k) && !(k.startsWith("on") && typeof n.props[k] !== "function"), k);
  }
  const tiles = find(panel, (n) => /ep-tile( |$)/.test(n.props.class || ""));
  assert.strictEqual(tiles.length, 5);
  assert.ok(texts(panel).join(" ").includes("Shared infrastructure (evidence, not a verdict)"));
  const tab = M.renderStats(h, DOC, pick, { svg: h, table: true });
  assert.strictEqual(find(tab, (n) => n.tag === "svg").length, 0);
  assert.strictEqual(find(tab, (n) => n.props.class === "ep-bar").length, 0);
  assert.strictEqual(find(tab, (n) => n.tag === "table").length, 7);         // every section but the mailbox list
  assert.ok(texts(tab).includes("7%"));
});

test("AT4: the filter box filters only; an empty result offers Fetch host details only for a URL, host or IP", () => {
  const src = fs.readFileSync(path.join(STATIC, "endpoints.js"), "utf8");
  assert.ok(src.includes('text: "Filter endpoints"') && src.includes('placeholder: "Filter by name, IP, country, city, provider, ASN, contact"'));
  assert.ok(src.includes('if (ev.key === "Enter") ev.preventDefault(); });'));       // Enter sends nothing
  assert.ok(!/class: "primary", text: "Look up"/.test(src));
  let ran = 0;
  for (const q of ["api.example.com", "192.0.2.10", HTTPS + "x.example/v1", "2001:db8::1"]) {
    const row = M.emptyRow(h, q, () => ran++);
    assert.ok(texts(row).join("").startsWith("No endpoint matches "), q);
    const b = find(row, (n) => n.tag === "button")[0];
    assert.strictEqual(b.props.text, "Fetch host details");
    assert.strictEqual(b.props.title, M.ENDPOINT_FETCH_TITLE);
    b.props.onclick();
  }
  assert.strictEqual(ran, 4);
  for (const q of ["tencent", "openai", "china beijing", "AS64500", "", "abuse@x.example"]) assert.strictEqual(M.emptyRow(h, q, () => ran++), null, q);
});

test("AT5: rendered words: no Look up, every fetch button carries the tooltip", () => {
  const RENDERED = /\b(text|title|placeholder|"aria-label")\s*:\s*"([^"]*)"/g;
  for (const f of ["endpoints.js", "tab_overview.js", "map.js", "contextmenu.js"]) {
    const src = fs.readFileSync(path.join(STATIC, f), "utf8");
    for (const m of src.matchAll(RENDERED)) assert.ok(!/look up|looked up/i.test(m[2]) || /^looked up$|^registered|looked_at/.test(m[2]), f + ": " + m[2]);
  }
  assert.strictEqual(M.ENDPOINT_FETCH_TITLE, "Sends DNS and RDAP queries to public registries. No key is sent.");
  assert.strictEqual(M.ENDPOINT_COLS.find((c) => c.key === "looked").label, "Host details fetched");
  const src = fs.readFileSync(path.join(STATIC, "endpoints.js"), "utf8");
  for (const w of ["Fetch missing", "Fetch all"]) assert.ok(new RegExp('text: "' + w + '", title: FETCH_TITLE').test(src), w);
  const rows = [{ name: "a", location: "https://a.example:443/v1", style: "openai", measured: null, local: false }];
  const view = M.endpointRows(rows, {});
  for (const node of [M.renderEndpoints(h, view, {}), M.renderCards(h, view),
                      M.hostPane(h, "a", { available: false, reason: "not looked up" }, { onLookup() {} }),
                      M.hostBlock(h, { available: false, reason: "not looked up" }, { onLookup() {} })]) {
    const btns = find(node, (n) => n.tag === "button" && /host details/.test(n.props.text || ""));
    assert.ok(btns.length >= 1);
    for (const b of btns) assert.strictEqual(b.props.title, M.ENDPOINT_FETCH_TITLE);
  }
  const p = M.hostPane(h, "a", { available: true, doc: { host: "a", details: { countries: [] } } }, { onLookup() {} });
  assert.ok(find(p, (n) => n.props.text === "Refresh host details").length === 1);
  assert.deepStrictEqual(M.hostLineNodes(h, { available: false, reason: "not looked up" }, () => {}).filter(Boolean).map((n) => n.props.title || null),
                         [null, M.ENDPOINT_FETCH_TITLE]);
});

test("AT6: China group: listed CN + measured HK (same) shows CN, HK with the title; differs stays plain", () => {
  assert.deepStrictEqual(M.ENDPOINT_COUNTRY_GROUPS, { CN: ["CN", "HK", "MO"] });
  const g = M.measuredRegion(["HK"], ["CN"], "same");
  assert.deepStrictEqual(g, { text: "\u{1F1E8}\u{1F1F3} CN, \u{1F1ED}\u{1F1F0} HK", title: "Hong Kong (HK) is part of China (CN)", grouped: true });
  // one direction only; a listed HK with a measured CN is plain (the core says differs)
  assert.deepStrictEqual(M.measuredRegion(["CN"], ["HK"], "same"), { text: "\u{1F1E8}\u{1F1F3} CN", title: "", grouped: false });
  assert.strictEqual(M.measuredRegion(["MO"], ["CN"], "same").title, "Macao (MO) is part of China (CN)");
  assert.deepStrictEqual(M.measuredRegion(["HK"], ["SG"], "differs"), { text: "\u{1F1ED}\u{1F1F0} HK", title: "", grouped: false });
  assert.strictEqual(M.measuredRegion(["CN"], ["CN"], "same").grouped, false);
  const rows = [{ name: "hk", location: "https://hk.example:443/v1", style: "openai", region: "China", listed_countries: ["CN"],
                  measured: { countries: ["HK"], looked_at: "2026-12-05", compared: "same" }, local: false }];
  const t = M.renderEndpoints(h, M.endpointRows(rows, {}), {});
  const cell = find(t, (n) => n.tag === "td" && n.props.class === "grouped")[0];
  assert.strictEqual(cell.props.title, "Hong Kong (HK) is part of China (CN)");
  assert.strictEqual(find(t, (n) => n.props.class === "badge warn").length, 0);
  const f = M.hostFacts({ host: "x", details: { countries: ["HK"] }, endpoint: { region: "China", listed_countries: ["CN"] }, measured: { compared: "same" } });
  assert.match(f.find(([k]) => k === "measured region")[1], /^\u{1F1E8}\u{1F1F3} CN, \u{1F1ED}\u{1F1F0} HK \(.*; Hong Kong \(HK\) is part of China \(CN\)\)$/u);
});

test("AT7: static: no URL literal, timer, innerHTML or style attribute string in endpoints.js; SVG only through createElementNS", () => {
  const src = fs.readFileSync(path.join(STATIC, "endpoints.js"), "utf8");
  assert.ok(!/https?:\/\//.test(src) && !/setTimeout|setInterval|requestAnimationFrame|innerHTML|outerHTML|insertAdjacentHTML/.test(src));
  assert.ok(!/setAttribute\("style"|\.style\s*=|cssText/.test(src));
  // 0.35.0: the builder moved to core.js as M.svgEl; endpoints.js creates no element itself
  assert.ok(!src.includes("createElementNS") && src.includes("M.svgEl"));
  const core = fs.readFileSync(path.join(STATIC, "core.js"), "utf8");
  assert.ok(core.includes("createElementNS(SVGNS, tag)"));
  assert.ok(core.includes('k !== "style" && k !== "href" && k !== "xlink:href"'));
});
