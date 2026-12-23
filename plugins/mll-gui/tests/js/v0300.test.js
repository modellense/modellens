// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.30.0: a world map of the measured countries beside the
// Countries bars. world.js and endpoints.js are required directly (load.js ORDER unchanged).
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const path = require("path");
const { M, h, STATIC } = require("./load.js");
require(path.join(STATIC, "world.js"));
require(path.join(STATIC, "endpoints.js"));

const ROOT = path.join(STATIC, "..", "..", "..", "..");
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
const names = (n, p) => Array.from({ length: n }, (_, i) => (p || "e") + i);
const NOTE = "registry country of the address holder, not where the servers are";

test("AT1: the asset: shape, codes, path grammar, no AQ, FR/NO present, HK/MO/SG absent, size, source hash", () => {
  const W = M.WORLD;
  assert.ok(W && typeof W === "object");
  assert.strictEqual(W.version, 1);
  assert.strictEqual(W.projection, "Equal Earth");
  assert.strictEqual(W.viewBox, "0 0 1000 487");
  assert.match(W.source, /Natural Earth 1:110m Cultural Vectors, admin 0 countries, v5\.1\.2; public domain/);
  const gen = fs.readFileSync(path.join(ROOT, "scripts", "make_world_asset.py"), "utf8");
  const m = gen.match(/^SOURCE_SHA256 = "([0-9a-f]{64})"$/m);
  assert.ok(m, "SOURCE_SHA256 constant in the generator (revision m3)");
  assert.strictEqual(W.source_sha256, m[1]);
  const ccs = W.countries.map((c) => c.cc);
  assert.ok(ccs.length >= 170, String(ccs.length));
  assert.deepStrictEqual([...ccs].sort(), ccs);
  assert.strictEqual(new Set(ccs).size, ccs.length);
  for (const c of W.countries) {
    assert.match(c.cc, /^[A-Z]{2}$/);
    assert.ok(typeof c.name === "string" && c.name.length > 0, c.cc);
    assert.match(c.d, /^M[MLZ0-9 .\-]+$/, c.cc);
  }
  for (const cc of ["FR", "NO", "US", "CN", "BR"]) assert.ok(ccs.includes(cc), cc);
  for (const cc of ["AQ", "HK", "MO", "SG"]) assert.ok(!ccs.includes(cc), cc);
  assert.ok(W.left_out.includes("Antarctica"));
  assert.ok(Array.isArray(W.left_out) && W.left_out.every((x) => typeof x === "string"));
  const size = fs.statSync(path.join(STATIC, "world.js")).size;
  assert.ok(size <= 180 * 1024, String(size));
  const src = fs.readFileSync(path.join(STATIC, "world.js"), "utf8");
  assert.ok(/^[\x09\x0a\x20-\x7e]*$/.test(src), "ASCII only (names escaped by json.dumps)");
  assert.ok(src.includes("(root.MLL = root.MLL || {}).WORLD = {"));
  for (const w of ["setTimeout", "requestAnimationFrame", "innerHTML", "fetch(", "http"]) assert.ok(!src.includes(w), w);
});

// a fake world of 13 shapes (ZY never counted)
const WORLD = { viewBox: "0 0 1000 487", countries: [
  { cc: "AA", name: "Aa", d: "M0 0L1 0L1 1Z" }, { cc: "BB", name: "Bb", d: "M0 0L2 0L2 2Z" }, { cc: "CC", name: "Cc", d: "M0 0L3 0L3 3Z" },
  { cc: "DD", name: "Dd", d: "M0 0L4 0L4 4Z" }, { cc: "EE", name: "Ee", d: "M0 0L5 0L5 5Z" }, { cc: "FF", name: "Ff", d: "M0 0L6 0L6 6Z" },
  { cc: "GG", name: "Gg", d: "M0 0L7 0L7 7Z" }, { cc: "II", name: "Ii", d: "M0 0L8 0L8 8Z" }, { cc: "JJ", name: "Jj", d: "M0 0L9 0L9 9Z" },
  { cc: "KK", name: "Kk", d: "M0 0L9 0L9 1Z" }, { cc: "LL", name: "Ll", d: "M0 0L9 0L9 2Z" }, { cc: "NN", name: "Nn", d: "M0 0L9 0L9 3Z" },
  { cc: "ZY", name: "Zero land", d: "M0 0L9 0L9 4Z" }] };

test("AT4: mapModel reads raw by_country rows, counts distinct names, fixed bins, missing sorted, junk ignored", () => {
  const counts = { AA: 1, BB: 3, CC: 4, DD: 9, EE: 10, FF: 29, GG: 30, II: 1000 };
  const rows = Object.entries(counts).map(([cc, n]) => ({ value: cc.toLowerCase(), endpoints: names(n, cc) }));
  rows.push({ value: "HK", endpoints: ["h1", "h2", "h3"] }, { value: "SG", endpoints: ["s1", "s2", "s3"] }, { value: "EU", endpoints: ["x"] });
  rows.push({ value: "JJ", endpoints: ["a", "a", "b"] });                      // the 12th counted row; distinct names: 2
  rows.push({ value: "KK", endpoints: [] }, { value: "LL", endpoints: "nope" }, { value: "NN", endpoints: [7, null] });
  rows.push(null, 5, { value: null, endpoints: ["q"] }, { value: "", endpoints: ["q"] });
  const m = M.mapModel({ by_country: rows, truncated: {} }, WORLD);
  const cls = Object.fromEntries(m.shapes.map((s) => [s.cc, s.cls]));
  assert.deepStrictEqual(["AA", "BB", "CC", "DD", "EE", "FF", "GG", "II"].map((c) => cls[c]), [1, 2, 3, 3, 4, 4, 5, 5]);
  assert.strictEqual(cls.JJ, 2);
  assert.strictEqual(m.shapes.find((s) => s.cc === "JJ").count, 2);
  for (const c of ["KK", "LL", "NN", "ZY"]) assert.strictEqual(cls[c], 0, c);   // no names, not a list, non-string names
  // a row beyond the bars' top 10 is coloured: 12 counted rows here, the bars keep 10
  assert.strictEqual(M.statsModel({ by_country: rows }).sections[0].items.length, 11);   // bars: top 10 + Other
  assert.ok(cls.JJ > 0);
  assert.deepStrictEqual(m.missing.map((x) => [x.cc, x.count]), [["HK", 3], ["SG", 3], ["EU", 1]]);
  assert.deepStrictEqual(m.bins.map((b) => b.cls), [1, 2, 3, 4, 5]);
  assert.strictEqual(m.noData, "no endpoints");
  assert.strictEqual(m.truncated, false);
  // legend lists only occurring classes
  const few = M.mapModel({ by_country: [{ value: "AA", endpoints: ["a"] }, { value: "GG", endpoints: names(40) }] }, WORLD);
  assert.deepStrictEqual(few.bins.map((b) => [b.cls, b.label]), [[1, "1 endpoint"], [5, "30 or more endpoints"]]);
  assert.deepStrictEqual(M.MAP_BINS.map((b) => b.label), ["1 endpoint", "2–3 endpoints", "4–9 endpoints", "10–29 endpoints", "30 or more endpoints"]);
  // review m1: a list cut at 50 says so in the no-data swatch
  const cut = M.mapModel({ by_country: [{ value: "AA", endpoints: ["a"] }], truncated: { by_country: true } }, WORLD);
  assert.strictEqual(cut.noData, "no endpoints, or beyond the 1 listed");   // 0.58.0: the number is the document's
  assert.strictEqual(cut.truncated, true);
  // empty items or no world: no map
  for (const d of [{}, { by_country: [] }, { by_country: [{ value: "AA", endpoints: [] }] }, null, "x"]) assert.strictEqual(M.mapModel(d, WORLD), null);
  assert.strictEqual(M.mapModel({ by_country: [{ value: "AA", endpoints: ["a"] }] }, null), null);
  assert.strictEqual(M.mapModel({ by_country: [{ value: "AA", endpoints: ["a"] }] }, { countries: "x" }), null);
  // only measured codes as stored: no COUNTRY_GROUPS folding (HK stays HK, CN stays CN)
  const cn = M.mapModel({ by_country: [{ value: "HK", endpoints: ["a"] }] }, { viewBox: "0 0 1 1", countries: [{ cc: "CN", name: "China", d: "M0 0L1 1Z" }] });
  assert.strictEqual(cn.shapes[0].cls, 0);
  assert.deepStrictEqual(cn.missing.map((x) => x.cc), ["HK"]);
});

test("AT5: render: counted paths are buttons with name/cc/count, zero paths hidden, no string handlers, missing buttons pick", () => {
  const picked = [];
  const doc = { by_country: [{ value: "AA", endpoints: ["a"] }, { value: "BB", endpoints: ["a", "b", "c"] }, { value: "HK", endpoints: ["h"] }, { value: "EU", endpoints: ["x", "y"] }], truncated: {} };
  const node = M.renderMap(h, h, M.mapModel(doc, WORLD), (v) => picked.push(v), WORLD);
  const svg = find(node, (n) => n.tag === "svg")[0];
  assert.strictEqual(svg.props.viewBox, "0 0 1000 487");
  assert.strictEqual(svg.props["aria-label"], "Map of measured countries (" + NOTE + ")");
  const paths = find(node, (n) => n.tag === "path");
  assert.strictEqual(paths.length, WORLD.countries.length);
  const aa = paths.find((p) => p.props["aria-label"] && p.props["aria-label"].startsWith("Aa"));
  assert.strictEqual(aa.props.role, "button");
  assert.strictEqual(aa.props.tabindex, "0");
  assert.strictEqual(aa.props["aria-label"], "Aa (AA): 1 endpoint");
  assert.strictEqual(paths.find((p) => p.props["aria-label"] === "Bb (BB): 3 endpoints").props.class, "ep-country q2");
  const title = find(aa, (n) => n.tag === "title")[0];
  assert.strictEqual(title.props.text, "Aa (AA): 1 endpoint (" + NOTE + ")");
  aa.props.onclick();
  aa.props.onkeydown({ key: "Enter", preventDefault() {} });
  aa.props.onkeydown({ key: " ", preventDefault() {} });
  aa.props.onkeydown({ key: "x", preventDefault() {} });
  const zeros = paths.filter((p) => p.props["aria-hidden"] === "true");
  assert.strictEqual(zeros.length, WORLD.countries.length - 2);
  for (const z of zeros) {
    assert.strictEqual(z.props.tabindex, undefined);
    assert.strictEqual(z.props.role, undefined);
    assert.strictEqual(z.props.onclick, undefined);
    assert.strictEqual(z.props.class, "ep-country q0");
  }
  // counted paths drawn after the zero ones (their outline on top)
  assert.ok(paths.indexOf(aa) > paths.indexOf(zeros[zeros.length - 1]));
  for (const n of find(node, (x) => ["svg", "path", "title", "g"].includes(x.tag))) {
    for (const k of Object.keys(n.props)) assert.ok(!["style", "href", "xlink:href"].includes(k) && !(k.startsWith("on") && typeof n.props[k] !== "function"), k);
  }
  const line = find(node, (n) => /ep-map-missing/.test(n.props.class || ""))[0];
  assert.ok(texts(line).join("").startsWith("Not on the map: "));
  const btns = find(line, (n) => n.tag === "button");
  assert.deepStrictEqual(btns.map((b) => b.props.text), ["EU 2", "HK 1"]);
  for (const b of btns) b.props.onclick();
  assert.deepStrictEqual(picked, ["AA", "AA", "AA", "EU", "HK"]);
  const legend = find(node, (n) => /ep-map-legend/.test(n.props.class || ""))[0];
  assert.deepStrictEqual(texts(legend), ["1 endpoint", "2–3 endpoints", "no endpoints"]);
  assert.deepStrictEqual(find(legend, (n) => /ep-swatch/.test(n.props.class || "")).map((n) => n.props.class), ["ep-swatch q1", "ep-swatch q2", "ep-swatch q0"]);
  const cut = M.renderMap(h, h, M.mapModel(Object.assign({}, doc, { truncated: { by_country: true } }), WORLD), () => {}, WORLD);
  assert.ok(texts(cut).includes("no endpoints, or beyond the 4 listed"));
  const words = texts(node).concat(texts(cut)).join(" ") + " " + fs.readFileSync(path.join(STATIC, "world.js"), "utf8");
  assert.ok(!/\b(hidden|rogue|malicious|fraud)\b/i.test(words));
});

test("AT5b/AT8: renderStats puts the map beside the Countries bars; Show as table hides it", () => {
  const doc = { endpoints: { a: { local: false, looked_at: "2026-12-06" } }, by_country: [{ value: "US", endpoints: ["a"] }, { value: "HK", endpoints: ["a"] }], truncated: {} };
  const panel = M.renderStats(h, doc, () => {}, { svg: h });
  const wrap = find(panel, (n) => n.props.class === "ep-map-wrap")[0];
  assert.ok(wrap, "map wrap");
  assert.strictEqual(find(wrap, (n) => n.props.class === "ep-bars").length, 1);
  assert.strictEqual(find(wrap, (n) => n.tag === "svg" && n.props.class === "ep-map").length, 1);
  const sec = find(panel, (n) => n.tag === "section" && /ep-stat-bars/.test(n.props.class || ""))[0];
  assert.match(sec.props.class, /ep-stat-wide/);
  const us = find(wrap, (n) => n.tag === "path" && n.props.role === "button");
  assert.strictEqual(us.length, 1);
  assert.match(us[0].props["aria-label"], /\(US\): 1 endpoint$/);
  const tab = M.renderStats(h, doc, () => {}, { svg: h, table: true });
  assert.strictEqual(find(tab, (n) => n.props.class === "ep-map-wrap").length, 0);
  assert.strictEqual(find(tab, (n) => n.tag === "svg").length, 0);
  const none = M.renderStats(h, doc, () => {}, { svg: h, world: null });
  assert.strictEqual(find(none, (n) => n.props.class === "ep-map-wrap").length, 0);
  assert.strictEqual(find(none, (n) => n.props.class === "ep-bars").length, 1);
});

test("AT7: world.js is in index.html before endpoints.js and WORLD is assigned only there", () => {
  const html = fs.readFileSync(path.join(STATIC, "index.html"), "utf8");
  const order = Array.from(html.matchAll(/<script src="\/([\w.-]+\.js)"/g), (m) => m[1]);
  assert.ok(order.includes("world.js") && order.indexOf("world.js") < order.indexOf("endpoints.js"));
  for (const f of fs.readdirSync(STATIC).filter((x) => x.endsWith(".js") && x !== "world.js")) {
    assert.ok(!/\.WORLD\s*=[^=]/.test(fs.readFileSync(path.join(STATIC, f), "utf8")), f);
  }
});
