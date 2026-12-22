// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// The probe intensity slider (intensity.js over widgets.js's sliderNode) driven through a minimal DOM with bubbling events.
"use strict";
const test = require("node:test"), assert = require("node:assert");
class N {
  constructor(t) { this.tag = t; this.kids = []; this.a = {}; this.l = {}; this.parentNode = null; this._t = ""; this.style = {}; }
  set className(v) { this.a.class = v; } get className() { return this.a.class || ""; }
  set textContent(v) { this.kids = []; this._t = String(v); } get textContent() { return this._t; }
  get lastChild() { return this.kids[this.kids.length - 1] || null; }
  append(...k) { for (const x of k) { x.parentNode = this; this.kids.push(x); } }
  setAttribute(k, v) { this.a[k] = String(v); } getAttribute(k) { return k in this.a ? this.a[k] : null; }
  addEventListener(e, f) { (this.l[e] = this.l[e] || []).push(f); }
  all() { return this.kids.flatMap((x) => [x, ...x.all()]); }
  querySelector(s) {
    const m = /^(\w*)(?:\.([\w-]+))?(?:\[type=(\w+)\])?$/.exec(s);
    return this.all().find((x) => (!m[1] || x.tag === m[1]) && (!m[2] || x.className.split(" ").includes(m[2])) && (!m[3] || x.a.type === m[3])) || null;
  }
  dispatchEvent(ev) {
    let n = this;
    while (n) {
      for (const f of n.l[ev.type] || []) f({ type: ev.type, target: this, currentTarget: n });
      n = ev.bubbles ? n.parentNode : null;
    }
  }
}
globalThis.location = { hash: "" };
globalThis.document = { createElement: (t) => new N(t), createTextNode: (s) => new N("#text"), getElementById: () => null, addEventListener() {} };
const { M } = require("./load.js");
const I = M.intensity;

function mount(o) {
  const seen = [], outer = [], page = new N("div");
  const ctl = I.node(M.el, Object.assign({ id: "x", onchange: (n) => seen.push(n) }, o));
  page.append(ctl);
  for (const k of ["input", "change"]) page.addEventListener(k, () => outer.push(I.read(ctl)));
  const q = (s) => ctl.querySelector(s);
  const fire = (n, type) => n.dispatchEvent(new Event(type, { bubbles: true }));
  return { ctl, seen, outer, sl: q(".slider"), range: q("input[type=range]"), box: q("input[type=number]"), out: q("output"), reset: q("button"),
           hint: q(".int-hint"), words: q(".int-words"), put(n, v) { n.value = v; fire(n, "input"); fire(n, "change"); }, click(n) { fire(n, "click"); } };
}

test("a drag sets the level, its words and its text; the page hears it with the new level", () => {
  const c = mount({ value: 0, def: 0 });
  c.put(c.range, "3");
  assert.strictEqual(I.read(c.ctl), 3);
  assert.strictEqual(I.read(c.sl), 3);
  assert.strictEqual(c.out.textContent, "3");
  assert.strictEqual(c.words.textContent, I.shortText(3));
  assert.strictEqual(c.hint.textContent, I.levelText(3));
  assert.deepStrictEqual(c.seen, [3], "once per level, not again at release");
  assert.deepStrictEqual(c.outer, [3, 3]);
});

test("the box moves the slider; what is no level is put back; a later drag clears the box", () => {
  const c = mount({ value: 0, def: 0 });
  c.put(c.box, "7");
  assert.deepStrictEqual([c.range.value, I.read(c.ctl)], ["7", 7]);
  for (const bad of ["12", "2.5", "-1"]) {
    c.put(c.box, bad);
    assert.deepStrictEqual([c.box.value, I.read(c.ctl)], ["7", 7], bad);
  }
  c.put(c.range, "4");
  assert.deepStrictEqual([c.box.value, I.read(c.ctl), c.out.textContent], ["", 4, "4"]);
});

test("the reset goes back to the default it was given, 0 or the Options one", () => {
  const a = mount({ value: 5, def: 0 });
  assert.strictEqual(I.read(a.ctl), 5);
  a.click(a.reset);
  assert.deepStrictEqual([I.read(a.ctl), a.seen], [0, [0]]);
  const saved = I.storage;
  I.storage = () => ({ getItem: () => "2" });
  try {
    const b = mount({ value: 6 });
    b.click(b.reset);
    assert.deepStrictEqual([I.read(b.ctl), b.seen, b.out.textContent], [2, [2], "(default) 2"]);
  } finally { I.storage = saved; }
});

test("a prefilled level is shown and read, and is not a user change", () => {
  const c = mount({ value: 0, def: 0 });
  I.set(c.sl, "4");
  assert.deepStrictEqual([I.read(c.sl), c.out.textContent, c.hint.textContent], [4, "4", I.levelText(4)]);
  assert.deepStrictEqual(c.outer, []);
  I.set(c.sl, "x");
  assert.strictEqual(I.read(c.sl), 4);
});

test("--parallel and --host-interval keep the plain slider: untouched sends nothing", () => {
  const W = M.widgets, sp = M.newAnalysis.listSpecs([]);
  for (const s of [sp.parallel, sp.host_interval]) {
    const n = W.sliderNode(M.el, "p", s, "p");
    assert.strictEqual(W.readSlider(n), null);
    assert.strictEqual(n.querySelector("output").textContent, "(default)");
  }
});
