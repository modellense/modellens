// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.58.0: Statistics with every shared value of a real-sized store (core 0.69.0 lists up to 500, was 50)
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const path = require("path");
globalThis.location = globalThis.location || { hash: "" };
const { M, h, STATIC } = require("./load.js");
require(path.join(STATIC, "endpoints.js"));
const find = (n, p) => !n || typeof n !== "object" ? [] : (p(n) ? [n] : []).concat((n.kids || []).flatMap((k) => find(k, p)));
const textOf = (n) => (n && typeof n === "object" ? (n.props.text || "") + (n.kids || []).map(textOf).join("") : typeof n === "string" ? n : "");
const LONG = "a-very-long-endpoint-name-0";
const shared = Array.from({ length: 165 }, (_, i) => ({ kind: i % 7 ? "address" : "holder", value: "v" + i, endpoints: i ? ["e" + i, "f" + i] : ["x", "y"] }));
shared[1].endpoints = [LONG, "z"];
const doc = (cut) => ({ shared, truncated: cut ? { shared: true } : {}, endpoints: Object.fromEntries(shared.flatMap((g) => g.endpoints)
  .map((n) => [n, { host: n, local: false, looked_at: "2026-12-24", holders: ["H"] }])) });
const wrap = (d) => find(M.renderStats(h, d, () => {}, { svg: h, world: null }), (n) => n.props.class === "ep-star-wrap")[0];

test("AT1: a list longer than 50 is listed whole, holders left out, without a note about a limit", () => {
  const w = wrap(doc(false)), values = shared.filter((g) => g.kind !== "holder").length;
  assert.strictEqual(find(w, (n) => n.props.class === "ep-star-list")[0].kids.flat().length, values);
  assert.ok(!textOf(w).includes("largest shared values are listed"));
});

test("AT2: a cut document names its own number, whatever the core's limit is", () => {
  assert.ok(textOf(wrap(doc(true))).includes("Only the 165 largest shared values are listed, holders included."));
});

test("AT3: a long name on the ring ends in an ellipsis and is whole in its title", () => {
  const end = find(wrap(doc(false)), (n) => n.props.class === "star-end" && textOf(n).includes(LONG))[0];
  const label = find(end, (n) => n.tag === "text")[0].props.text;
  assert.ok(label.endsWith("…") && label.length <= 24 && !label.includes("more characters"), label);
});
