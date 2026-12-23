// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.57.0: one big shared network (a CDN's) took all 60 places of the star map and hid every other
// shared value. AT1-AT4 of plan-mll-gui-v0.57.0.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const path = require("path");
globalThis.location = globalThis.location || { hash: "" };
const { M, h, STATIC } = require("./load.js");
require(path.join(STATIC, "endpoints.js"));
const find = (n, p) => !n || typeof n !== "object" ? [] : (p(n) ? [n] : []).concat((n.kids || []).flatMap((k) => find(k, p)));
const textOf = (n) => (n && typeof n === "object" ? (n.props.text || "") + (n.kids || []).map(textOf).join("") : typeof n === "string" ? n : "");
const names = (p, n) => Array.from({ length: n }, (_, i) => p + String(i).padStart(2, "0"));
const val = (value, endpoints, kind = "network") => ({ kind, value, endpoints });
const docOf = (shared, cut) => ({ shared, truncated: cut ? { shared: true } : {},
  endpoints: Object.fromEntries([...new Set(shared.flatMap((g) => g.endpoints))].map((n) => [n, { host: n, local: false, looked_at: "2026-12-23", holders: ["H"] }])) });
const model = (d) => M.starModel(M.statsModel(d).sections.find((s) => s.key === "shared").items, d);
const CDN = [val("198.51.100.0/24", names("cdn", 73)), val("192.0.2.1", ["a", "b", "c"], "address"), val("ns1.example", ["d", "e"], "nameservers"),
             val("203.0.113.0/24", ["cdn70", "cdn71", "f"])];

test("AT1: a 73-endpoint value leaves room: every small value is drawn whole, the rest of the ring goes back to the big one", () => {
  const m = model(docOf(CDN));
  assert.deepStrictEqual(m.groups.map((g) => [g.value, g.names.length]), [["198.51.100.0/24", 54], ["192.0.2.1", 3], ["ns1.example", 2], ["203.0.113.0/24", 3]]);
  assert.strictEqual(m.nodes.length, M.STAR_NAMES);
  assert.ok(m.nodes.some((n) => n.name === "cdn71"), "an endpoint in two shared values comes before the alphabet");
  assert.strictEqual(m.moreGroups, 0);
  assert.strictEqual(m.moreNames, 19);
});

test("AT2: a lone oversized value fills the ring; five disjoint values of 20 are all drawn", () => {
  assert.strictEqual(model(docOf([CDN[0]])).nodes.length, M.STAR_NAMES);
  const m = model(docOf([0, 1, 2, 3, 4].map((g) => val("n" + g, names("g" + g + "e", 20)))));
  assert.deepStrictEqual(m.groups.map((g) => g.names.length), [12, 12, 12, 12, 12]);
});

test("AT3: more values than fit: each is listed and filters, hubs keep at least two curves", () => {
  const many = Array.from({ length: 40 }, (_, i) => val("v" + i, names("v" + i + "e", 3), "address"));
  const d = docOf(many), m = model(d);
  assert.strictEqual(m.nodes.length, M.STAR_NAMES);
  assert.strictEqual(m.groups.length, 20);
  assert.strictEqual(m.rows.length, 40);
  for (const g of m.groups) assert.ok(m.spokes.filter((s) => s.g === g.i).length >= 2);
  const picked = [], panel = M.renderStats(h, d, (v) => picked.push(v), { svg: h, world: null });
  const list = find(panel, (n) => n.props.class === "ep-star-list")[0];
  assert.strictEqual(list.kids.flat().length, 40);
  const last = list.kids.flat()[39];
  assert.ok(textOf(last).includes("3 (not drawn)"));
  assert.strictEqual(last.props["data-star-g"], undefined);
  find(last, (n) => n.tag === "button")[0].props.onclick();
  assert.deepStrictEqual(picked, ["v39"]);
  assert.ok(textOf(panel).includes("40 shared values (20 drawn) across 120 endpoints (60 drawn)"));
});

test("AT4: the notes say what is missing and nothing else", () => {
  const text = (d) => textOf(find(M.renderStats(h, d, () => {}, { svg: h, world: null }), (n) => n.props.class === "ep-star-wrap")[0]);
  const t = text(docOf(CDN));
  assert.ok(t.includes("73 (54 drawn)") && t.includes("19 endpoints not drawn: the ring holds 60."), t);
  assert.ok(!t.includes("50 largest") && !t.includes("lists them all"));
  assert.ok(text(docOf(CDN, true)).includes("Only the 50 largest shared values are listed, holders included."));
  assert.ok(!/not drawn|\(\d+ drawn\)/.test(text(docOf([CDN[1]]))), "all drawn: no note");
  // review m1, m2: an arc counts what is drawn; an endpoint's title counts the values without a hub too
  const full = Array.from({ length: 20 }, (_, i) => val("v" + String(i).padStart(2, "0"), names("v" + i + "e", 3), "address")).concat([val("last", ["v0e00", "zz"], "address")]);
  const t2 = text(docOf(full));
  assert.ok(t2.includes("Address holder H: 60 endpoints drawn here"));
  assert.ok(t2.includes("last 2 (not drawn)") || /last\s*2 \(not drawn\)/.test(t2));
  assert.ok(t2.includes("v0e00 — address holder H; in 2 shared values"));
});
