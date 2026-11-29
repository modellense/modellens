// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.13.0 (plan mll-gui v0.13.0 S4 + revisions M3-M5): readable hover labels on a zoomed-out
// map. AT5 `labelSmall` by scale; the lift follows map.js's own hover (stage pointermove / hover(id)) and the keyboard's
// arrow cursor, pointer over keyboard; a collapsed bubble too; a zoom change decides again. AT6 lifting never changes the
// view, pins, collapsed set, selection or the node layer's order; the lift sits in its own layer above the labels, is
// refreshed across update() and is hidden while dragging. (The DOM stub is v0120.test.js's.)
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const path = require("path");

// ---------------------------------------------------------------- a small DOM stub (enough for map.js's mount)
const storage = new Map();
globalThis.localStorage = { getItem: (k) => (storage.has(k) ? storage.get(k) : null), setItem: (k, v) => storage.set(k, String(v)),
                            removeItem: (k) => storage.delete(k) };
class N {
  constructor(tag) {
    this.tagName = tag; this.children = []; this.attrs = {}; this.parentNode = null; this.listeners = {}; this.hidden = false;
    this.style = { setProperty(k, v) { this[k] = v; } };
    const self = this;
    this.classList = {
      list() { return (self.attrs.class || "").split(/\s+/).filter(Boolean); },
      set(l) { self.attrs.class = l.join(" "); },
      add(...c) { const l = this.list(); for (const x of c) if (!l.includes(x)) l.push(x); this.set(l); },
      remove(...c) { this.set(this.list().filter((x) => !c.includes(x))); },
      contains(c) { return this.list().includes(c); },
      toggle(c, force) { const on = force === undefined ? !this.contains(c) : Boolean(force); if (on) this.add(c); else this.remove(c); return on; },
    };
  }
  get className() { return this.attrs.class || ""; }
  set className(v) { this.attrs.class = String(v); }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  hasAttribute(k) { return k in this.attrs; }
  removeAttribute(k) { delete this.attrs[k]; }
  get firstChild() { return this.children[0] || null; }
  removeChild(c) { const i = this.children.indexOf(c); if (i >= 0) { this.children.splice(i, 1); c.parentNode = null; } return c; }
  _adopt(c) {
    if (c === null || c === undefined || typeof c !== "object") c = doc.createTextNode(String(c));   // as ParentNode.append does
    if (c.tagName === "#frag") { const kids = c.children.slice(); c.children = []; return kids.map((k) => this._adopt(k)).flat(); }
    if (c.parentNode) c.parentNode.removeChild(c);
    c.parentNode = this;
    return [c];
  }
  append(...kids) { for (const k of kids) this.children.push(...this._adopt(k)); }
  appendChild(k) { this.append(k); return k; }
  insertBefore(k, ref) {
    const add = this._adopt(k), i = ref ? this.children.indexOf(ref) : -1;
    if (i < 0) this.children.push(...add); else this.children.splice(i, 0, ...add);
  }
  replaceWith(k) {
    const p = this.parentNode; if (!p) return;
    const i = p.children.indexOf(this), add = p._adopt(k), j = p.children.indexOf(this);
    p.children.splice(j >= 0 ? j : i, 1, ...add); this.parentNode = null;
  }
  remove() { if (this.parentNode) this.parentNode.removeChild(this); }
  get textContent() { return this.tagName === "#text" ? this._text : this.children.map((c) => c.textContent).join(""); }
  set textContent(v) { if (this.tagName === "#text") { this._text = String(v); return; } this.children = []; if (v !== "") this.append(doc.createTextNode(String(v))); }
  addEventListener(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); }
  removeEventListener() {}
  matches(sel) {
    if (sel === "*") return true;
    if (sel.includes(",")) return sel.split(",").some((x) => this.matches(x));    // 0.13.0: selector lists (the drag path)
    const m = /^([a-zA-Z]*)((?:\.[\w-]+)*)((?:\[[\w-]+(?:="[^"]*")?\])*)$/.exec(sel.trim());
    if (!m) throw new Error("selector not supported by the stub: " + sel);
    if (m[1] && m[1] !== this.tagName) return false;
    for (const c of m[2].split(".").filter(Boolean)) if (!this.classList.contains(c)) return false;
    for (const a of m[3].match(/\[[^\]]+\]/g) || []) {
      const [, k, v] = /^\[([\w-]+)(?:="([^"]*)")?\]$/.exec(a);
      if (!(k in this.attrs) || (v !== undefined && this.attrs[k] !== v)) return false;
    }
    return true;
  }
  *walk() { for (const c of this.children) { if (c.tagName !== "#text") { yield c; yield* c.walk(); } } }
  querySelectorAll(sel) { return Array.from(this.walk()).filter((n) => n.matches(sel)); }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  closest(sel) { for (let n = this; n && n.tagName !== "#document"; n = n.parentNode) if (n.matches && n.matches(sel)) return n; return null; }
  contains(n) { for (; n; n = n.parentNode) if (n === this) return true; return false; }
  get isConnected() { return doc.body.contains(this); }
  getBoundingClientRect() { return { left: 0, top: 0, right: 1000, bottom: 700, width: 1000, height: 700 }; }
  getBBox() { return { x: 0, y: 0, width: 0, height: 0 }; }
  focus() {}
}
const doc = {
  createElement: (t) => new N(t), createElementNS: (ns, t) => new N(t), createDocumentFragment: () => new N("#frag"),
  createTextNode: (s) => { const n = new N("#text"); n._text = String(s); return n; },
  body: new N("body"), ids: {},
  getElementById(id) { return this.ids[id] || this.body.querySelectorAll("*").find((n) => n.attrs.id === id) || null; },
};
globalThis.document = doc;
globalThis.CSS = { escape: (s) => String(s) };
globalThis.ResizeObserver = class { observe() {} disconnect() {} };
globalThis.location = { hash: "#/map" };

const { M } = require("./load.js");
const STATIC = path.join(__dirname, "..", "..", "mll_gui", "static");
require(path.join(STATIC, "contextmenu.js"));
require(path.join(STATIC, "map.js"));
require(path.join(STATIC, "palette.js"));

const A = "aaaaaaaaaaa1", B = "bbbbbbbbbbb2", C = "ccccccccccc3", D = "ddddddddddd4";
const base = () => [
  { model_id: A, name: "llama-a", family: "llama", kind: "endpoint", location: "https://api.example.test/v1", updated_at: "2026-11-29T01:00:00", badges: [], special: [] },
  { model_id: B, name: "llama-b", family: "llama", kind: "file", location: "/m/b", parent_model_id: A, updated_at: "2026-11-29T01:00:00", badges: [], special: [] },
  { model_id: C, name: "qwen-c", family: "qwen", kind: "endpoint", location: "https://api.example.test/v1", updated_at: "2026-11-29T01:00:00", badges: [], special: [] },
  { model_id: D, name: "mistral-d", family: "mistral", kind: "file", location: "/m/d", updated_at: "2026-11-29T01:00:00", badges: [], special: [] },
];
const edit = (models, id, patch) => models.map((m) => (m.model_id === id ? Object.assign({}, m, patch) : m));

const MAP = M.map;
const S = MAP.state;
M.api = async () => ({ status: 200, data: { fields: [], evidence_count: 1, refinement_rounds: 0 } });

function mountMap() {
  storage.clear();
  storage.set("mll-gui.map.group", JSON.stringify("family"));
  storage.set("mll-gui.map.pins.family", JSON.stringify({ [C]: [640, 410] }));
  storage.set("mll-gui.map.collapsed.family", JSON.stringify(["mistral"]));
  S.group = "family"; S.within = ""; S.kind = ""; S.flagged = false; S.special = false; S.q = ""; S.sel = null; S.multi.clear();
  const work = new N("div"); doc.body.append(work);
  MAP.mount(work, { onSelect() {} }, base());
  return work;
}
const lifts = () => S.els.lLift.querySelectorAll("g.map-lift");
const liftText = () => { const g = lifts()[0]; return g ? g.querySelector("text.lift-t").textContent : null; };
const ev = (props) => Object.assign({ button: 0, clientX: 10, clientY: 10, shiftKey: false, metaKey: false, ctrlKey: false, altKey: false,
                                      pointerId: 1, preventDefault() {}, stopPropagation() {} }, props);
const fire = (type, props) => { for (const f of S.els.stage.listeners[type] || []) f(ev(props || {})); };
const shapeOf = (id) => S.lay.byId.get(id).g.querySelector(".shape");
function at(k) { S.view = { k, x: 0, y: 0 }; S.liftSig = null; }

// ---------------------------------------------------------------- AT5
test("AT5 (M5): labelSmall: 12 px × k below 10 px on screen; a bubble's 13 px; bad views count as 1", () => {
  assert.strictEqual(MAP.labelSmall({ k: 1 }, 12), false);
  assert.strictEqual(MAP.labelSmall({ k: 0.85 }, 12), false);          // 10.2 px: readable
  assert.strictEqual(MAP.labelSmall({ k: 0.8 }, 12), true);            // 9.6 px
  assert.strictEqual(MAP.labelSmall({ k: 0.4 }), true);                // default base = the node label's 12 px
  assert.strictEqual(MAP.labelSmall({ k: 0.8 }, 13), false);           // 10.4 px
  assert.strictEqual(MAP.labelSmall({ k: 0.7 }, 13), true);
  assert.strictEqual(MAP.labelSmall(null, 12), false);
  assert.strictEqual(MAP.labelSmall({ k: 0 }, 12), false);
  assert.strictEqual(MAP.liftTarget({ liftHover: A, liftKey: B }), A, "the pointer wins");
  assert.strictEqual(MAP.liftTarget({ liftHover: null, liftKey: B }), B);
  assert.strictEqual(MAP.liftTarget({}), null);
});

test("AT5 (M3): pointer over a node lifts its full name when small or hidden, leave removes it; readable scale: nothing", () => {
  mountMap();
  try {
    at(0.4);                                             // far: .nlabel hidden
    fire("pointermove", { target: shapeOf(A) });
    assert.strictEqual(lifts().length, 1);
    assert.strictEqual(liftText(), "llama-a");
    assert.strictEqual(lifts()[0].getAttribute("data-lift"), A);
    assert.match(lifts()[0].getAttribute("transform"), /scale\(2.5\)$/, "inverse scale 1 / k");
    fire("pointerleave");
    assert.strictEqual(lifts().length, 0);
    at(0.8);                                             // shown but 9.6 px
    MAP.hover(A);
    assert.strictEqual(liftText(), "llama-a");
    MAP.hover(null);
    assert.strictEqual(lifts().length, 0);
    at(1);                                               // readable: no lift
    MAP.hover(A);
    assert.strictEqual(lifts().length, 0);
    MAP.hover(null);
  } finally { MAP.unmount(); }
});

test("AT5: the full name, not the 26-character label; a collapsed bubble lifts by its own 13 px rule", () => {
  mountMap();
  try {
    const long = "a-very-long-model-name-that-the-node-label-cuts-short";
    MAP.update(base().map((m) => (m.model_id === A ? Object.assign({}, m, { name: long, updated_at: "x2" }) : m)));
    at(0.5);
    MAP.hover(A);
    assert.strictEqual(liftText(), long);
    assert.ok(S.lay.byId.get(A).g.querySelector("text.nlabel").textContent.length <= 26);
    MAP.hover(null);
    const bubble = S.els.lNodes.querySelector('g.cnode[data-cluster="mistral"]');
    at(0.7);
    fire("pointermove", { target: bubble.querySelector("circle") });
    assert.strictEqual(liftText(), "mistral");
    assert.strictEqual(lifts()[0].getAttribute("data-lift"), "c:mistral");
    fire("pointerleave");
    at(0.8);                                             // 10.4 px: readable, not hidden
    fire("pointermove", { target: bubble.querySelector("circle") });
    assert.strictEqual(lifts().length, 0);
    bubble.querySelector("text.cname").classList.add("lhide");    // decluttered away: lifted even at this scale
    S.liftSig = null; fire("pointerleave"); fire("pointermove", { target: bubble.querySelector("circle") });
    assert.strictEqual(liftText(), "mistral");
    fire("pointerleave");
  } finally { MAP.unmount(); }
});

test("AT5 (M3): the arrow-key cursor lifts too; the pointer wins while over another node; blur ends it; a zoom change decides again", async () => {
  mountMap();
  try {
    at(0.4);
    fire("keydown", { key: "ArrowRight" });
    await new Promise((r) => setImmediate(r));
    const kid = S.sel;
    assert.ok(kid);
    assert.strictEqual(S.liftKey, kid);
    assert.strictEqual(lifts().length, 1);
    assert.strictEqual(lifts()[0].getAttribute("data-lift"), kid);
    fire("pointerleave");                                // the pointer leaves: the keyboard's lift stays
    assert.strictEqual(lifts()[0].getAttribute("data-lift"), kid);
    const other = [A, B, C].find((x) => x !== kid);
    fire("pointermove", { target: shapeOf(other) });
    assert.strictEqual(lifts()[0].getAttribute("data-lift"), other, "the pointer wins");
    fire("pointerleave");
    assert.strictEqual(lifts()[0].getAttribute("data-lift"), kid);
    fire("keydown", { key: "+" });                       // 0.4 × 1.3 = 0.52: still far
    assert.strictEqual(lifts().length, 1);
    fire("keydown", { key: "+" }); fire("keydown", { key: "+" });   // ≈ 0.88: readable, the lift goes
    assert.ok(S.view.k > 0.84);
    assert.strictEqual(lifts().length, 0);
    fire("keydown", { key: "-" }); fire("keydown", { key: "-" });   // back under: it returns
    assert.strictEqual(lifts().length, 1);
    fire("blur");
    assert.strictEqual(lifts().length, 0);
    assert.strictEqual(S.liftKey, null);
  } finally { MAP.unmount(); }
});

// ---------------------------------------------------------------- AT6
test("AT6 (M4): lifting keeps view, pins, collapsed set, selection and the node layer's order; its own layer above the labels", async () => {
  mountMap();
  try {
    MAP.select(B);
    await new Promise((r) => setImmediate(r));
    at(0.4);
    const vpKids = S.els.vp.children;
    assert.strictEqual(vpKids.indexOf(S.els.lLift), vpKids.indexOf(S.els.lLabels) + 1, "right after the cluster labels");
    assert.strictEqual(S.els.lLift.getAttribute("class"), "lift");
    const order = () => S.els.lNodes.children.slice();
    const snap = () => JSON.stringify({ view: S.view, pins: storage.get("mll-gui.map.pins.family"), sel: S.sel, second: S.second,
                                        collapsed: S.lay.clusters.filter((c) => c.collapsed).map((c) => c.key),
                                        xy: S.lay.nodes.map((n) => [n.id, n.x, n.y, Boolean(n.pinned)]) });
    const o0 = order(), s0 = snap();
    fire("pointermove", { target: shapeOf(A) });
    assert.strictEqual(lifts().length, 1);
    assert.deepStrictEqual(order(), o0, "nodes are never moved while lifted");
    assert.ok(o0.every((g, i) => S.els.lNodes.children[i] === g));
    assert.strictEqual(shapeOf(A).closest("g.node").getAttribute("data-id"), A, "the hit target is the node, as before");
    fire("pointerleave");
    assert.deepStrictEqual(order(), o0);
    assert.strictEqual(snap(), s0);
  } finally { MAP.unmount(); }
});

test("AT6 (M4): the keyboard's lift is refreshed across update(); a drag hides it until release", async () => {
  mountMap();
  try {
    at(0.4);
    fire("keydown", { key: "ArrowRight" });
    await new Promise((r) => setImmediate(r));
    const kid = S.sel;
    const renamed = base().map((m) => (m.model_id === kid ? Object.assign({}, m, { name: "renamed-" + kid, updated_at: "x3" }) : m));
    const ids = () => S.els.lNodes.children.map((g) => g.getAttribute("data-id") || g.getAttribute("data-cluster"));
    const i0 = ids();
    MAP.update(renamed);
    assert.deepStrictEqual(ids(), i0, "update keeps the node order");
    assert.strictEqual(lifts().length, 1);
    assert.strictEqual(liftText(), "renamed-" + kid, "the lift shows the new name");
    // drag the node: hidden while moving, back after release
    fire("pointerdown", { target: shapeOf(kid), clientX: 100, clientY: 100 });
    fire("pointermove", { target: shapeOf(kid), clientX: 140, clientY: 140 });
    assert.strictEqual(lifts().length, 0, "no lift while dragging");
    fire("pointerup", { target: shapeOf(kid), clientX: 140, clientY: 140 });
    assert.strictEqual(lifts().length, 1, "back after the drag");
  } finally { MAP.unmount(); }
});

// ---------------------------------------------------------------- fix (CON browser check): tooltip vs lifted plate
test("fix: the hover tooltip never covers the lifted plate (centre and each stage edge)", () => {
  const work = mountMap();
  try {
    const bar = S.els.wrap.querySelector(".map-bar"), legend = S.els.wrap.querySelector(".map-legend");
    bar.getBoundingClientRect = () => ({ left: 0, top: 0, right: 1000, bottom: 48, width: 1000, height: 48 });
    legend.getBoundingClientRect = () => ({ left: 0, top: 660, right: 300, bottom: 700, width: 300, height: 40 });
    S.els.tip.getBoundingClientRect = () => ({ left: 0, top: 0, right: 280, bottom: 76, width: 280, height: 76 });
    const k = 0.09, n = S.lay.byId.get(A);
    const plateRect = () => {          // from the drawn DOM: group translate (world) + plate attrs in screen px
      const g = lifts()[0], p = g.querySelector("rect.lift-plate");
      const sx = S.view.x + n.x * k, sy = S.view.y + n.y * k;
      const x = sx + Number(p.getAttribute("x")), y = sy + Number(p.getAttribute("y"));
      return { x0: x, y0: y, x1: x + Number(p.getAttribute("width")), y1: y + Number(p.getAttribute("height")) };
    };
    const tipRect = () => { const l = parseFloat(S.els.tip.style.left), t = parseFloat(S.els.tip.style.top); return { x0: l, y0: t, x1: l + 280, y1: t + 76 }; };
    const meet = (a, b) => a.x0 < b.x1 && a.x1 > b.x0 && a.y0 < b.y1 && a.y1 > b.y0;
    const spots = { centre: [500, 350], top: [500, 55], bottom: [500, 640], left: [8, 350], right: [992, 350], "top-right": [990, 52] };
    const flips = {};
    for (const [name, [sx, sy]] of Object.entries(spots)) {
      fire("pointerleave");
      S.view = { k, x: sx - n.x * k, y: sy - n.y * k }; S.liftSig = null;
      fire("pointermove", { target: shapeOf(A), clientX: sx + 1, clientY: sy + 1 });
      assert.strictEqual(lifts().length, 1, name);
      assert.ok(!S.els.tip.hidden, name);
      assert.ok(!meet(plateRect(), tipRect()), name + ": " + JSON.stringify([plateRect(), tipRect()]));
      flips[name] = plateRect().y0 > sy;
    }
    assert.strictEqual(flips.centre, false, "above the node by default");
    assert.strictEqual(flips.top, true, "flipped below under the toolbar");
    fire("pointerleave");
  } finally { MAP.unmount(); work.remove(); }
});
