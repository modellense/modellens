// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.18.0: the Map's pure helpers: zoom towards a node, readable name scale, the hover
// card's stats and its free side.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const path = require("path");
const { M, STATIC } = require("./load.js");
require(path.join(STATIC, "map.js"));
const mp = M.map;

test("zoomFocus keeps the node where it was and inside the visible area", () => {
  const v = { k: 1, x: 0, y: 0 }, n = { x: 400, y: 300 };
  const z = mp.zoomFocus(v, n, 2, [800, 600], { top: 0, right: 0, bottom: 0, left: 0 });
  assert.strictEqual(z.k, 2);
  assert.ok(Math.abs(z.x + n.x * z.k - 400) < 1e-9 && Math.abs(z.y + n.y * z.k - 300) < 1e-9);  // same screen point
  const far = mp.zoomFocus(v, { x: 790, y: 590 }, 2, [800, 600], { top: 100, right: 300, bottom: 50, left: 0 });
  const sx = far.x + 790 * far.k, sy = far.y + 590 * far.k;
  assert.ok(sx <= 800 - 300 - 60 + 1e-9 && sy <= 600 - 50 - 60 + 1e-9);                          // pulled inside
  assert.strictEqual(mp.zoomFocus(v, n, 100, [800, 600]).k, 4);                                   // clamped
});

test("labelScale enlarges only below the minimum on-screen size", () => {
  assert.strictEqual(mp.labelScale(1, 15, 12), 1);
  assert.strictEqual(mp.labelScale(0.5, 15, 12), 12 / 7.5);
  assert.ok(Math.abs(15 * 0.1 * mp.labelScale(0.1, 15, 12) - 12) < 1e-9);
});

test("clusterStats counts kinds, tops and badges", () => {
  const ms = [{ kind: "endpoint", family: "llama", location: "https://a.example/v1", provider: { name: "P1" } },
              { kind: "endpoint", family: "llama", location: "https://a.example/v1" },
              { kind: "file", family: "qwen", location: "/m/q" }];
  const st = mp.clusterStats({ key: "fam", path: ["fam", "sub"], members: ms, collapsed: true });
  assert.deepStrictEqual([st.name, st.models, st.files, st.endpoints, st.collapsed], ["sub", 3, 1, 2, true]);
  assert.deepStrictEqual(st.families.top, [["llama", 2], ["qwen", 1]]);
  assert.deepStrictEqual(st.providers.top, [["P1", 1]]);
  assert.strictEqual(st.hosts.top.length, 1);
});

test("freeSide picks the diagonal with the most room", () => {
  assert.deepStrictEqual([mp.freeSide({ x: 100, y: 100 }, { w: 800, h: 600 }).dx, mp.freeSide({ x: 100, y: 100 }, { w: 800, h: 600 }).dy], [1, 1]);
  const s = mp.freeSide({ x: 700, y: 500 }, { w: 800, h: 600 });
  assert.deepStrictEqual([s.dx, s.dy], [-1, -1]);
  const t = mp.freeSide({ x: 400, y: 300 }, { w: 800, h: 600 }, { top: 0, right: 350, bottom: 0, left: 0 });
  assert.strictEqual(t.dx, -1);                                                                     // the inspector side is not free
});

test("clusterSummary is one plain line with counts and tops", () => {
  const st = mp.clusterStats({ key: "llama", path: ["llama"], members: [{ kind: "file", family: "llama", location: "/m" }] });
  assert.strictEqual(mp.clusterSummary(st), "cluster llama: 1 models (1 files, 0 endpoints); families llama (1)");
});

test("labelStep: 1 below the minimum, log-sized steps above", () => {
  assert.strictEqual(mp.labelStep(1), 1);
  assert.strictEqual(mp.labelStep(0.5), 1);
  assert.strictEqual(mp.labelStep(2.0), mp.labelStep(2.01));                  // a wheel tick changes nothing
  assert.ok(Math.abs(mp.labelStep(4) / 4 - 1) < 0.04);
});

test("review B1: the card's hidden attribute wins over its display rule", () => {
  const css = require("fs").readFileSync(require("path").join(STATIC, "app.css"), "utf8");
  assert.ok(/\.map-card\[hidden\]\s*\{\s*display:\s*none;?\s*\}/.test(css));
});

test("Names cycles fit → all → none → fit; unknown is fit", () => {
  assert.deepStrictEqual(["fit", "all", "none", "bogus"].map(mp.nextNames), ["all", "none", "fit", "all"]);
});
