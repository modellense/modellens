// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.44.0: Shared infrastructure as a star map (AT1-AT3), Find a path on the Models map
// (AT4-AT6), Whole map | Focus (AT7-AT8), and the static rules both files keep (AT9). Revised after
// (M1 Esc never leaves Focus, M2 overlays re-applied on every redraw, M3 one meaning of Focus, M4 pick rules, M5 no holder hubs).
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const path = require("path");
globalThis.location = globalThis.location || { hash: "" };
const { M, h, STATIC } = require("./load.js");
require(path.join(STATIC, "endpoints.js"));
const map = require(path.join(STATIC, "map.js"));
const read = (f) => fs.readFileSync(path.join(STATIC, f), "utf8");
const find = (n, p) => !n || typeof n !== "object" ? [] : (p(n) ? [n] : []).concat((n.kids || []).flatMap((k) => find(k, p)));
const textOf = (n) => (n && typeof n === "object" ? (n.props.text || "") + (n.kids || []).map(textOf).join("") : typeof n === "string" ? n : "");

// ---------------------------------------------------------------- star map
const facts = (...holders) => ({ host: "h", local: false, looked_at: "2026-12-18", holders: holders.filter(Boolean) });
const DOC = {
  endpoints: { a1: facts("Acme"), a2: facts("Acme"), a3: facts("Acme"), b1: facts("AAA small", "Beta"), b2: facts("Beta"), u1: facts(null) },
  shared: [{ kind: "network", value: "192.0.2.0/24", endpoints: ["a1", "a2", "a3", "b1"] },
           { kind: "address", value: "192.0.2.10", endpoints: ["a1", "a2"] },
           { kind: "nameservers", value: "ns1.x.example, ns2.x.example", endpoints: ["b2", "u1"] },
           { kind: "holder", value: "Acme", endpoints: ["a1", "a2", "a3"] }],
  truncated: {},
};
const shared = () => M.statsModel(DOC).sections.find((s) => s.key === "shared");

test("AT1: the ring groups endpoints into address-holder arcs (largest first, unknown last); one hub per shared value, holders none", () => {
  const m = M.starModel(shared().items, DOC);
  // b1's holders: "AAA small" (only b1) and Beta (b1, b2): the larger arc wins, not the first name
  assert.deepStrictEqual(m.arcs.map((a) => [a.provider, a.count]), [["Acme", 3], ["Beta", 2], ["(unknown)", 1]]);
  assert.ok(!m.groups.some((g) => g.kind === "holder"));                    // the arcs are the holders
  assert.deepStrictEqual(m.nodes.map((n) => n.name), ["a1", "a2", "a3", "b1", "b2", "u1"]);
  for (let i = 1; i < m.arcs.length; i++) assert.ok(m.arcs[i].a0 > m.arcs[i - 1].a1, "a gap between arcs");
  assert.ok(m.arcs[m.arcs.length - 1].a1 <= 2 * Math.PI + 1e-9);
  assert.deepStrictEqual(m.groups.map((g) => [g.kind, g.count, g.names.length]), [["network", 4, 4], ["address", 2, 2], ["nameservers", 2, 2]]);
  assert.strictEqual(m.spokes.length, 8);                                   // one curve per (value, endpoint)
  for (const sp of m.spokes) assert.match(sp.d, /^M [\d.-]+ [\d.-]+ Q [\d.-]+ [\d.-]+ [\d.-]+ [\d.-]+$/);
  assert.deepStrictEqual(m.nodes.find((n) => n.name === "a1").groups, [0, 1]);
  // hover: a value lights its endpoints; an endpoint lights every value it shares and their endpoints
  const v = M.starLit(m, { g: 2 });
  assert.deepStrictEqual([...v.groups], [2]);
  assert.deepStrictEqual([...v.names].map((i) => m.nodes[i].name).sort(), ["b2", "u1"]);
  const e = M.starLit(m, { n: m.nodes.findIndex((n) => n.name === "a2") });
  assert.deepStrictEqual([...e.groups].sort(), [0, 1]);
  assert.deepStrictEqual([...e.names].map((i) => m.nodes[i].name).sort(), ["a1", "a2", "a3", "b1"]);
  assert.strictEqual(M.starLit(m, null).groups.size, 0);
});

test("AT2: many endpoints: the ring shares its places between the values; the rest is counted, and one value still draws", () => {
  const big = Array.from({ length: 5 }, (_, g) => ({ kind: "network", value: "H" + g, label: "holder H" + g, search: "H" + g, count: 20,
                                                    endpoints: Array.from({ length: 20 }, (_, i) => "g" + g + "e" + i) }));
  const m = M.starModel(big, {});
  assert.strictEqual(m.nodes.length, M.STAR_NAMES);
  assert.strictEqual(m.groups.length, 5);                                   // 0.57.0: 12 places each, not three values whole
  assert.strictEqual(m.moreGroups, 0);
  assert.strictEqual(m.moreNames, 40);
  assert.deepStrictEqual(m.arcs.map((a) => a.provider), ["(unknown)"]);
  const one = M.starModel([{ kind: "address", value: "x", endpoints: ["p", "q"] }], {});
  assert.strictEqual(one.groups.length, 1);
  assert.strictEqual(one.arcs.length, 1);
  const huge = M.starModel([{ kind: "network", value: "n", endpoints: Array.from({ length: 75 }, (_, i) => "x" + i) }], {});
  assert.strictEqual(huge.nodes.length, M.STAR_NAMES);                      // a first value past the cap is cut, not dropped
  assert.strictEqual(huge.groups.length, 1);
  assert.strictEqual(huge.moreNames, 15);
  for (const bad of [null, [], [null, { endpoints: [] }, { endpoints: "x" }]]) assert.strictEqual(M.starModel(bad, null).nodes.length, 0);
});

test("AT3: the panel draws the star map with a side list; hubs, endpoints and list rows filter; Table view lists every value", () => {
  const picked = [];
  const panel = M.renderStats(h, DOC, (v) => picked.push(v), { svg: h, world: null });
  assert.strictEqual(find(panel, (n) => n.props.class === "ep-star").length, 1);
  assert.strictEqual(find(panel, (n) => n.props.class === "ep-graph").length, 0);
  const hubs = find(panel, (n) => n.tag === "g" && /star-hub/.test(n.props.class || ""));
  assert.strictEqual(hubs.length, 3);
  assert.strictEqual(hubs[0].props.role, "button");
  for (const n of hubs) assert.strictEqual(n.props.tabindex, "-1");     // review minor: the side list is the keyboard route
  hubs[0].props.onkeydown({ key: "Enter", preventDefault() {} });
  const ends = find(panel, (n) => n.tag === "g" && n.props.class === "star-end");
  assert.strictEqual(ends.length, 6);
  for (const n of ends) assert.strictEqual(n.props.tabindex, "-1");
  ends[0].props.onclick();
  const rows = find(panel, (n) => n.tag === "li" && n.props["data-star-g"] !== undefined);
  assert.strictEqual(rows.length, 3);
  find(rows[2], (n) => n.tag === "button")[0].props.onclick();
  assert.deepStrictEqual(picked, ["192.0.2.0/24", "a1", "ns1.x.example"]);
  const all = textOf(panel);
  assert.ok(all.includes("Shared infrastructure (evidence, not a verdict)"));
  assert.ok(all.includes("3 shared values across 6 endpoints"));
  assert.ok(/shared network/.test(all) && /shared nameservers/.test(all));   // the legend names each drawn kind
  for (const n of find(panel, (x) => ["path", "g", "circle", "text", "svg"].includes(x.tag))) {
    for (const k of Object.keys(n.props)) assert.ok(!["style", "href", "xlink:href"].includes(k) && !(k.startsWith("on") && typeof n.props[k] !== "function"), k);
  }
  const tab = M.renderStats(h, DOC, () => {}, { svg: h, table: true });
  assert.strictEqual(find(tab, (n) => n.tag === "svg").length, 0);
  const t = find(tab, (n) => n.tag === "table" && /Shared infrastructure/.test(textOf(n)))[0];
  assert.ok(t && find(t, (n) => n.tag === "tr").length === 5);            // head + 4 values, the holder too
  assert.ok(textOf(t).includes("a1, a2, a3, b1"));
});

// ---------------------------------------------------------------- Find a path
const EP = (id, o) => Object.assign({ model_id: id, kind: "endpoint" }, o);
const MODELS = [
  EP("aaaaaaaaaaaa", { location: "https://api.x.example/v1", family: "llama", provider: { name: "P1" } }),
  EP("bbbbbbbbbbbb", { location: "https://api.y.example/v1", family: "llama", parent_model_id: "aaaaaaaaaaaa" }),
  EP("cccccccccccc", { location: "https://api.y.example/v1", family: "qwen" }),
  EP("dddddddddddd", { location: "https://api.z.example/v1", family: "llama", provider: { name: "P1" } }),
  { model_id: "eeeeeeeeeeee", kind: "file", family: "(no family)" },
];

test("AT4: the shortest path prefers lineage, then host, provider, family; no connection is null", () => {
  const p = map.findPath(MODELS, "aaaaaaaaaaaa", "cccccccccccc");
  assert.deepStrictEqual(p.ids, ["aaaaaaaaaaaa", "bbbbbbbbbbbb", "cccccccccccc"]);
  assert.deepStrictEqual(p.steps.map((s) => [s.kind, s.value]), [["lineage", ""], ["host", "api.y.example"]]);
  assert.strictEqual(p.steps[0].up, false);                                 // a is b's parent
  assert.strictEqual(map.pathText(p, (id) => id.slice(0, 1)), "a —parent of→ b —same host api.y.example→ c");
  assert.strictEqual(map.pathText(map.findPath(MODELS, "cccccccccccc", "aaaaaaaaaaaa"), (id) => id.slice(0, 1)), "c —same host api.y.example→ b —derived from→ a");
  // provider (4) beats family (5): a and d share both
  assert.deepStrictEqual(map.findPath(MODELS, "aaaaaaaaaaaa", "dddddddddddd").steps.map((s) => s.kind), ["provider"]);
  // a parent link costs less than a shared family between the same two models
  assert.deepStrictEqual(map.findPath(MODELS, "bbbbbbbbbbbb", "aaaaaaaaaaaa").steps.map((s) => s.kind), ["lineage"]);
  assert.strictEqual(map.findPath(MODELS, "aaaaaaaaaaaa", "eeeeeeeeeeee"), null);   // "(no family)" links nothing
  assert.strictEqual(map.pathText(null), "no connection");
  assert.strictEqual(map.findPath(MODELS, "aaaaaaaaaaaa", "ffffffffffff"), null);
  assert.deepStrictEqual(map.findPath(MODELS, "aaaaaaaaaaaa", "aaaaaaaaaaaa"), { ids: ["aaaaaaaaaaaa"], steps: [], cost: 0 });
  assert.strictEqual(map.findPath(null, "a", "b"), null);
});

test("AT5: a shared value is a hub: thousands of models in one family stay fast, and the result is the same every time", () => {
  const many = Array.from({ length: 4000 }, (_, i) => ({ model_id: "m" + i, kind: "endpoint", family: "big", location: "https://h" + (i % 50) + ".example/v1" }));
  const t0 = process.hrtime.bigint();
  const p = map.findPath(many, "m0", "m3999");
  assert.ok(Number(process.hrtime.bigint() - t0) / 1e6 < 2000);
  assert.deepStrictEqual(p.steps.map((s) => s.kind), ["family"]);
  assert.deepStrictEqual(map.findPath(many, "m0", "m3999"), p);
  assert.deepStrictEqual(map.findPath(many, "m0", "m50").steps.map((s) => s.kind), ["host"]);
});

test("AT6: Path is in the toolbar, the menus, the hints and the help sheet; Esc closes it first", () => {
  const src = read("map.js");
  assert.ok(src.includes('text: "Path"') && src.includes('label: "Find a path from here…"') && src.includes('label: "Path from the selected model to here"'));
  assert.strictEqual(map.hintKey({ pathPick: true, passing: "node", sel: "x" }), "pathPick");
  assert.ok(map.HINTS.pathPick.some(([k]) => k[0] === "Esc"));
  const sheet = map.KEYS.find((s) => s[0] === "Path and focus");
  assert.ok(sheet && sheet[1].some((r) => r[2] && r[2].includes("o")) && sheet[1].some((r) => r[2] && r[2].includes("Escape")));
  const on = src.slice(src.indexOf("function onKey(ev)"), src.indexOf("function ensureVisible("));
  assert.ok(on.indexOf("S.pathPick || S.path") > 0 && on.indexOf("S.pathPick || S.path") < on.indexOf('k === "Escape" && S.multi.size'));
  assert.ok(!/k === "Escape" && S\.focus/.test(on));                       // M1: Esc never leaves Focus
  assert.ok(/k === "Enter" && S\.pathPick/.test(on) && on.indexOf('k === "Enter" && S.pathPick') < on.indexOf('k === "Enter" && S.sel'));   // M4
  // M3: one meaning of Focus: the zoom actions are "Zoom to its lineage"
  assert.ok(!/text: "Focus", title: "Zoom/.test(src) && !src.includes('"Focus its lineage ('));
  assert.ok(src.includes('"Zoom to its lineage'));
  // M2: the path and Focus are re-applied after every redraw and drag
  const body = (name) => src.slice(src.indexOf("function " + name + "("), src.indexOf("\n  }\n", src.indexOf("function " + name + "(")));
  for (const f of ["paint", "update"]) assert.ok(body(f).includes("refreshOverlays()"), f);
  const ptr = src.slice(src.indexOf("function bindPointer("), src.indexOf("function openMenu("));
  assert.ok((ptr.match(/refreshOverlays\(/g) || []).length >= 2, "node and bubble drags");
});

// ---------------------------------------------------------------- Focus
test("AT7: Focus keeps the lineage (ancestors and descendants, no siblings), the cluster and the path", () => {
  const fam = [{ model_id: "r" }, { model_id: "c1", parent_model_id: "r" }, { model_id: "c2", parent_model_id: "r" },
               { model_id: "g1", parent_model_id: "c1" }, { model_id: "x" }, { model_id: "y" }, { model_id: "loop1", parent_model_id: "loop2" }, { model_id: "loop2", parent_model_id: "loop1" }];
  assert.deepStrictEqual([...map.lineageSet(fam, "c1")].sort(), ["c1", "g1", "r"]);
  assert.deepStrictEqual([...map.lineageSet(fam, "loop1")].sort(), ["loop1", "loop2"]);   // a cycle ends
  assert.strictEqual(map.lineageSet(fam, "nope").size, 0);
  const cl = (id) => (id === "c1" || id === "x" ? "K" : "other:" + id);
  assert.deepStrictEqual([...map.focusIds(fam, "c1", cl, ["y"])].sort(), ["c1", "g1", "r", "x", "y"]);
  assert.strictEqual(map.focusIds(fam, null, cl, null), null);              // nothing to focus on: the whole map
  assert.deepStrictEqual([...map.focusIds(fam, null, cl, ["x", "y"])], ["x", "y"]);
  assert.deepStrictEqual([...map.focusIds(fam, "c1", null, null)].sort(), ["c1", "g1", "r"]);   // grouping None: no cluster
  assert.strictEqual(map.FOCUS_KEY, "mll-gui.map.focus");
  assert.strictEqual(map.hintKey({ focus: true }), "focusIdle");
  assert.strictEqual(map.hintKey({ focus: false }), "idle");
});

test("AT8: o toggles Focus on the map (it is in KEY_TABLE, not taken by keys.js); Esc leaves it alone (M1)", () => {
  assert.ok(map.KEY_TABLE.includes("o"));
  assert.ok(!("o" in M.ACTION_KEYS) && !("o" in (M.MAP_KEYS || {})));
  const S = M.map.state, saved = { els: S.els, lay: S.lay, sel: S.sel, focus: S.focus };
  const cls = new Set();
  const node = () => ({ firstChild: null, children: [], textContent: "", setAttribute() {}, addEventListener() {}, removeChild() {}, append(...k) { this.children.push(...k); } });
  const hadDoc = "document" in globalThis;
  if (!hadDoc) globalThis.document = { createElement: node, createTextNode: (t) => Object.assign(node(), { textContent: t }) };
  S.els = { helpBox: { hidden: true }, card: null, stage: { classList: { toggle: (c, on) => (on ? cls.add(c) : cls.delete(c)) } }, hintLine: node() };
  S.lay = null; S.sel = null; S.focus = false; S.hintSticky = null; S.multi = new Set();
  try {
    const ev = (key) => ({ key, preventDefault() {}, stopPropagation() { this.stopped = true; } });
    const o = ev("o");
    M.map.onKey(o);
    assert.ok(S.focus && o.stopped);
    const esc = ev("Escape");
    M.map.onKey(esc);
    assert.ok(S.focus && !esc.stopped);                                      // Esc reaches keys.js (the console); Focus stays
    M.map.onKey(ev("o"));
    assert.ok(!S.focus);
  } finally { Object.assign(S, saved); if (!hadDoc) delete globalThis.document; }
});

test("AT9: both files keep the rules: DOM through h/el/textContent, no timers or frame callbacks, nothing sent", () => {
  for (const f of ["map.js", "endpoints.js"]) {
    const src = read(f);
    for (const bad of ["innerHTML", "outerHTML", "insertAdjacentHTML", "setTimeout", "setInterval", "requestAnimationFrame", "fetch("]) assert.ok(!src.includes(bad), f + ": " + bad);
  }
  const st = read("endpoints.js").slice(read("endpoints.js").indexOf("function starModel"), read("endpoints.js").indexOf("function renderList"));
  assert.ok(!/M\.api|consoleRun|runLookup/.test(st));
  const mp = read("map.js").slice(read("map.js").indexOf("function findPath"), read("map.js").indexOf("const FOCUS_KEY"));
  assert.ok(!/\bdocument\b|\bM\.|\bS\./.test(mp), "findPath and the focus helpers are pure");
});
