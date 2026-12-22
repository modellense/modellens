// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.35.0 browser check (2026-12-08, coordinator round): the Map legend names "Anonymous" once (chat or media only in
// a node's hover line); a core reason continues a tooltip with a capital; the saved count line alone; no offers stored = one
// line, no empty table or listing note; "Free · Anonymous" in that order everywhere; Where = the full base URL; the tab
// label matches the heading.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const path = require("path");
const { M, h, STATIC } = require("./load.js");
require(path.join(STATIC, "map.js"));

const read = (f) => fs.readFileSync(path.join(STATIC, f), "utf8");
const sv = (tag, props, ...kids) => ({ tag, props: props || {}, kids: kids.flat().filter(Boolean), svg: true });
function find(node, pred, out = []) {
  if (!node || typeof node !== "object") return out;
  if (pred(node)) out.push(node);
  for (const k of node.kids || []) find(k, pred, out);
  return out;
}
const A = "aaaaaaaaaaaa", C = "cccccccccccc";

test("legend: each special label once; one glyph for Anonymous; the hover keeps chat vs media", () => {
  const lg = M.map.legendSpecials();
  assert.deepStrictEqual(lg.map((x) => x.label), ["Anonymous", "Free"]);
  assert.ok(/Hover a model/.test(lg[0].title));
  const sp = M.map.SPECIALS;
  const media = sp.find((x) => x.id === "nokey_media"), chat = sp.find((x) => x.id === "nokey_chat");
  assert.strictEqual(media.glyph, chat.glyph);
  assert.ok(media.title.includes("image/audio") && chat.title.includes("anonymous check"));
});

test("sentence: a reason continues as its own sentence", () => {
  assert.strictEqual(M.sentence("the gateway reported cost 0"), "The gateway reported cost 0");
  assert.strictEqual(M.sentence(""), "");
  assert.strictEqual(M.sentence(null), "");
});

test("Where: the catalogue's full base URL, else the core's host; a saved row shows it under its name", () => {
  const r = { id: A, host: "127.0.0.1", model: "m", name: "n" };
  assert.strictEqual(M.whereOf(r, [{ model_id: A, location: "http://127.0.0.1:49517/v1" }]), "http://127.0.0.1:49517/v1");
  assert.strictEqual(M.whereOf(r, () => ({ location: "https://gw.example/v1" })), "https://gw.example/v1");
  assert.strictEqual(M.whereOf(r, []), "127.0.0.1");
  const t = M.renderSaved(h, [r], () => ({ location: "http://127.0.0.1:49517/v1" }), sv);
  assert.ok(JSON.stringify(t).includes("http://127.0.0.1:49517/v1"));   // under the name (2026-12-22)
  assert.ok(!find(t, (n) => n.tag === "th").some((n) => n.props.text === "Host"));
  const rows = M.anonRows({ saved: [{ id: C, model: "x", host: "gw", anonymous: "documented" }],
                            offers: [{ model: "o:free", source: "openrouter", status: "current", endpoint: "https://or.example/api/v1",
                                       nokey: { outcome: "answered" } }] },
                          [{ model_id: C, location: "https://gw.example/v1" }]);
  assert.deepStrictEqual(rows.map((x) => x.where), ["https://or.example/api/v1", "https://gw.example/v1"]);
});

test("badges: Free before Anonymous in both groups", () => {
  const order = (t) => find(t, (n) => n.props.class === "badge").map((n) => n.props.text);
  const an = M.renderAnon(h, [{ model: "m", where: "w", title: "t", saved: [], id: A, name: "n", free: true }], () => null, sv);
  assert.deepStrictEqual(order(an), ["Free", "Anonymous"]);
  const sd = M.renderSaved(h, [{ id: A, model: "m", host: "h", anonymous: "measured" }], () => null, sv);
  assert.deepStrictEqual(order(sd), ["Free", "Anonymous"]);
});

test("free.js: no parenthetical count, the no-offers line, the tab and palette labels", () => {
  const free = read("free.js");
  assert.ok(!free.includes("an offer's own saved models are named under it)"));
  assert.strictEqual(M.NO_OFFERS, "No offers stored yet. Press Update listings.");
  // 0.37.0: the no-offers line only when nothing is shown; no empty table
  assert.ok(/else if \(!st\.offers\.length && !rows\.length\) out\.append/.test(free) && /if \(rows\.length\) \{/.test(free));
  assert.ok(read("discover.js").includes('{ id: "free", label: "Free" }'));
  assert.ok(read("palette.js").includes('label: "Discover: Free"'));
});
