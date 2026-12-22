// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// every list drawn as a table sorts by its column headers (sorttable.js).
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");
const { M, h, STATIC } = require("./load.js");

const order = (vals, desc) => M.sortOrder(vals, (v) => v, desc).map((i) => vals[i]);

test("values: numbers by size, versions and case as people read them, dates by day; no value last both ways", () => {
  assert.deepStrictEqual(order([200000, 32768, null, 1000000]), [32768, 200000, 1000000, null]);
  assert.deepStrictEqual(order([200000, 32768, null, 1000000], true), [1000000, 200000, 32768, null]);
  assert.deepStrictEqual(order(["b", "", "A", "c", undefined, NaN]), ["A", "b", "c", "", undefined, NaN]);
  assert.deepStrictEqual(order(["qwen-10b", "qwen-2b"]), ["qwen-2b", "qwen-10b"]);
  assert.deepStrictEqual(order(["2026-12-01T10:00:00.5", "2026-12-01T10:00:00.25", "2025-01-01"], true),
                         ["2026-12-01T10:00:00.5", "2026-12-01T10:00:00.25", "2025-01-01"]);
  assert.deepStrictEqual(order(["x", 3, "1", -2]), [-2, 3, "1", "x"]);
});

test("equal values keep the view's order in both directions", () => {
  const rows = [["a", 1], ["b", 2], ["c", 1], ["d", 2]];
  assert.deepStrictEqual(M.sortOrder(rows, (r) => r[1], false), [0, 2, 1, 3]);
  assert.deepStrictEqual(M.sortOrder(rows, (r) => r[1], true), [1, 3, 0, 2]);
});

test("a header: first direction, the other one, then the view's own order; another header starts afresh", () => {
  let s = M.nextSort(null, 1, true);
  assert.deepStrictEqual(s, { key: 1, desc: true });
  s = M.nextSort(s, 1, true);
  assert.deepStrictEqual(s, { key: 1, desc: false });
  assert.strictEqual(M.nextSort(s, 1, true), null);
  assert.deepStrictEqual(M.nextSort(s, 0, false), { key: 0, desc: false });
});

// just enough of a table for M.sortable
class Node {
  constructor(tag, text) { this.tagName = tag.toUpperCase(); this.kids = []; this.attrs = {}; this.text = text || ""; this.title = ""; this.parentNode = null; this.cls = []; }
  get classList() { return { contains: (c) => this.cls.includes(c) }; }
  get textContent() { return this.text + this.kids.map((k) => k.textContent).join(""); }
  set textContent(v) { this.kids = []; this.text = v; }
  get lastChild() { return this.kids[this.kids.length - 1]; }
  get rows() { return this.kids; }
  get cells() { return this.kids; }
  get nextElementSibling() { const k = this.parentNode.kids; return k[k.indexOf(this) + 1] || null; }
  append(...ns) { for (const n of ns) { if (n.parentNode) n.parentNode.kids.splice(n.parentNode.kids.indexOf(n), 1); n.parentNode = this; this.kids.push(n); } }
  setAttribute(k, v) { this.attrs[k] = v; }
  removeAttribute(k) { delete this.attrs[k]; }
}
function build(tag, props, ...kids) {
  const n = new Node(tag, props.text);
  n.onclick = props.onclick; n.title = props.title || "";
  n.append(...kids.flat());
  return n;
}
function table(names, extra) {
  const t = new Node("table"), head = new Node("tr");
  head.append(new Node("th", "Name"), new Node("th", "Actions"));
  t.append(head);
  for (const n of names) {
    const tr = new Node("tr", n);
    t.append(tr);
    if (extra) { const x = new Node("tr", "+" + n); x.cls = ["x"]; t.append(x); }
  }
  return t;
}
const shown = (t) => t.rows.slice(1).map((r) => r.textContent);
async function withFake(fn) {
  const el = M.el, clear = M.clear;
  M.el = build; M.clear = (n) => { n.textContent = ""; return n; };
  try { await fn(); } finally { M.el = el; M.clear = clear; }
}

test("M.sortable moves the drawn rows with the rows under them, marks the header, and a redraw keeps the sort", () => withFake(async () => {
  const names = ["b", "c", "a"], state = { by: null }, cols = [(x) => x, null];
  const t = table(names, true);
  M.sortable(t, names, cols, { state, extra: "x" });
  const [th, act] = t.rows[0].cells, press = () => th.kids[0].onclick();
  assert.deepStrictEqual(shown(t), ["b", "+b", "c", "+c", "a", "+a"]);
  assert.strictEqual(act.kids.length, 0, "Actions is not a button");
  await press();
  assert.deepStrictEqual(shown(t), ["a", "+a", "b", "+b", "c", "+c"]);
  assert.strictEqual(th.attrs["aria-sort"], "ascending");
  const t2 = table(names, true);
  M.sortable(t2, names, cols, { state, extra: "x" });
  assert.deepStrictEqual(shown(t2), ["a", "+a", "b", "+b", "c", "+c"]);
  await press();
  assert.deepStrictEqual(shown(t), ["c", "+c", "b", "+b", "a", "+a"]);
  await press();
  assert.deepStrictEqual(shown(t), ["b", "+b", "c", "+c", "a", "+a"]);
  assert.strictEqual(th.attrs["aria-sort"], undefined);
}));

test("a paged list is never reordered here; tables of one group sort together; rows that do not match are left alone", () => withFake(async () => {
  const names = ["b", "a"], cols = [(x) => x, null];
  const p = table(names);
  let asked = null;
  M.sortable(p, names, cols, { state: { by: { key: 0, desc: false } }, paged: true, before: async (n) => { asked = n; return false; } });
  assert.deepStrictEqual(shown(p), ["b", "a"]);
  assert.strictEqual(p.rows[0].cells[0].attrs["aria-sort"], "ascending");
  await p.rows[0].cells[0].kids[0].onclick();
  assert.deepStrictEqual(asked, { key: 0, desc: true });
  const state = { by: null }, group = [], g1 = table(names), g2 = table(["d", "c"]);
  M.sortable(g1, names, cols, { state, group });
  M.sortable(g2, ["d", "c"], cols, { state, group });
  await g1.rows[0].cells[0].kids[0].onclick();
  assert.deepStrictEqual([shown(g1), shown(g2)], [["a", "b"], ["c", "d"]]);
  const odd = table(names);
  M.sortable(odd, ["only one"], cols);
  assert.strictEqual(odd.rows[0].cells[0].kids.length, 0);
}));

test("each view's getters line up with its headers", () => {
  const heads = (t) => { const out = []; (function walk(n) { if (!n || !n.kids) return; if (n.tag === "th") out.push(n.props.text); n.kids.forEach(walk); })(t); return out; };
  assert.strictEqual(M.watchSort(null).length, heads(M.renderWatchlist(h, [], null)).length);
  assert.strictEqual(M.triageSort(null).length, heads(M.renderTriage(h, [], null)).length);
  assert.strictEqual(M.TENSOR_SORT.length, M.TENSOR_COLS.length);
  assert.strictEqual(M.tensorSortKey({ key: M.TENSOR_COLS.indexOf("fro_norm"), desc: true }), "-fro_norm");
  assert.strictEqual(M.tensorSortKey(null), "");
});

test("static: no timers, no HTML strings, nothing stored or sent", () => {
  const src = fs.readFileSync(path.join(STATIC, "sorttable.js"), "utf8");
  assert.ok(!/setTimeout|setInterval|requestAnimationFrame|innerHTML|localStorage|fetch\(|M\.api/.test(src));
});

test("after a sort the focus returns to the header only while the person is not on another control", () => {
  const had = Object.getOwnPropertyDescriptor(globalThis, "document"), body = {}, inside = {}, field = {};
  let focused = 0;
  const box = { contains: (n) => n === inside, querySelector: (q) => (q === 'button[data-sort="2"]' ? { focus: () => { focused++; } } : null) };
  try {
    for (const [at, want] of [[body, 1], [inside, 2], [null, 3], [field, 3]]) {
      Object.defineProperty(globalThis, "document", { value: { body, activeElement: at }, configurable: true, writable: true });
      M.focusSort(box, 2);
      assert.strictEqual(focused, want);
    }
  } finally { if (had) Object.defineProperty(globalThis, "document", had); else delete globalThis.document; }
});

test("paged tensors: only the newest reply is drawn, and a failed read keeps the page and its headers", () => {
  const src = fs.readFileSync(path.join(STATIC, "workspace.js"), "utf8");
  const load = src.slice(src.indexOf("async function load(off, order)"), src.indexOf("async function sortPages"));
  assert.ok(load.indexOf("if (g !== gen) return false") < load.indexOf("clear(body)"));
  assert.ok(load.indexOf("if (!p)") < load.indexOf("heads.by = order") && load.indexOf("heads.by = order") < load.indexOf("clear(body)"));
});

test("Evidence: a read that ends after the view was left changes no sort", () => {
  const src = fs.readFileSync(path.join(STATIC, "tab_evidence.js"), "utf8");
  assert.ok(src.indexOf("if (!holder.isConnected) return false") < src.indexOf("sort.by = next"));
  assert.ok(src.includes("if (!holder.isConnected) return false"));
});

test("a plan's intensity line names the level once", () => {
  assert.match(M.intensity.planLine({ intensity: 0 }), /^Intensity 0: every check\./);
  assert.match(M.intensity.planLine({ intensity: 3 }), /^Intensity 3: same as 0 for now\./);
});
