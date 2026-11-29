// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.13.0 (plan mll-gui v0.13.0 S1-S3 + revisions M1/M2): replaying the start-up splash from the
// header's brand button. AT1 one replay per click, a second while playing ignored; AT2 a fresh pristine overlay, no
// sessionStorage access, no second /api/start, the auto/exit, skip-key and deadline ends with focus back on the button,
// the workbench classes unchanged, two replays in a row, the skipped-at-load path; AT3 reduced motion; AT4 without
// splash.js (--no-splash) the click does nothing and throws nothing.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const path = require("path");
const { M } = require("./load.js");
const S = M.splash;
const FIXTURE = fs.readFileSync(path.join(__dirname, "..", "fixtures", "doctor-v090.txt"), "utf8");
const tick = () => new Promise((r) => setImmediate(r));

// a counting sessionStorage: any access during a replay is a failure (S2)
function store(init) {
  const data = new Map(Object.entries(init || {}));
  const s = { data, reads: 0, writes: 0,
              getItem(k) { s.reads++; return data.has(k) ? data.get(k) : null; },
              setItem(k, v) { s.writes++; data.set(k, String(v)); }, removeItem(k) { s.writes++; data.delete(k); } };
  return s;
}

// ---------------------------------------------------------------- a fake document (v090's, plus cloneNode/insertBefore)
function makeDoc() {
  const doc = { listeners: [], activeElement: null };
  function node(tag, id) {
    const n = {
      tag, id: id || "", attrs: new Map(), classes: new Set(), kids: [], parentNode: null, textContent: "", listeners: [],
      get classList() {
        const s = this.classes;
        return { add(...c) { c.forEach((x) => s.add(x)); }, remove(...c) { c.forEach((x) => s.delete(x)); }, contains(c) { return s.has(c); } };
      },
      get className() { return Array.from(this.classes).join(" "); },
      set className(v) { this.classes = new Set(String(v).split(/\s+/).filter(Boolean)); },
      get firstChild() { return this.kids[0] || null; },
      setAttribute(k, v) { this.attrs.set(k, String(v)); },
      getAttribute(k) { return this.attrs.has(k) ? this.attrs.get(k) : null; },
      append(...k) { for (const x of k) { if (x.parentNode) x.parentNode.removeChild(x); x.parentNode = this; this.kids.push(x); } },
      insertBefore(x, ref) {
        if (x.parentNode) x.parentNode.removeChild(x);
        const i = ref ? this.kids.indexOf(ref) : -1;
        x.parentNode = this;
        if (i < 0) this.kids.push(x); else this.kids.splice(i, 0, x);
        return x;
      },
      removeChild(x) { const i = this.kids.indexOf(x); if (i >= 0) { this.kids.splice(i, 1); x.parentNode = null; } return x; },
      cloneNode(deep) {                       // as the DOM: attributes, classes and text; never the listeners
        const c = node(this.tag, this.id);
        for (const [k, v] of this.attrs) c.attrs.set(k, v);
        c.classes = new Set(this.classes);
        c.textContent = this.textContent;
        if (this.getAnimations) c.getAnimations = this.getAnimations;
        if (deep) for (const k of this.kids) c.append(k.cloneNode(true));
        return c;
      },
      addEventListener(t, f, cap) { this.listeners.push({ t, f, cap: Boolean(cap) }); },
      removeEventListener(t, f, cap) { this.listeners = this.listeners.filter((l) => !(l.t === t && l.f === f && l.cap === Boolean(cap))); },
      focus() { doc.activeElement = this; },
      blur() { if (doc.activeElement === this) doc.activeElement = doc.body; },
    };
    return n;
  }
  const html = node("html"), body = node("body");
  html.append(body);
  doc.documentElement = html; doc.body = body; doc.activeElement = body;
  doc.createElement = (tag) => node(tag);
  doc.addEventListener = (t, f, cap) => doc.listeners.push({ t, f, cap: Boolean(cap) });
  doc.removeEventListener = (t, f, cap) => { doc.listeners = doc.listeners.filter((l) => !(l.t === t && l.f === f && l.cap === Boolean(cap))); };
  const find = (n, id) => { if (n.id === id) return n; for (const k of n.kids) { const hit = find(k, id); if (hit) return hit; } return null; };
  doc.getElementById = (id) => find(html, id);
  doc.all = (id) => { const out = []; const walk = (n) => { if (n.id === id) out.push(n); n.kids.forEach(walk); }; walk(html); return out; };
  const root = node("div", "splash"); root.setAttribute("tabindex", "-1");
  const scene = node("div", "splash-scene"); scene.classes.add("scene");
  scene.getAnimations = function () { return this.classes.has("exit") ? [{ animationName: "splash-exit" }] : []; };
  const btn = node("button", "splash-open");
  const log = node("div", "splash-log"), line1 = node("div"), host = node("span", "splash-host"), prompt = node("div", "splash-prompt");
  line1.classes.add("bl"); prompt.classes.add("prompt");
  line1.append(host); log.append(line1, prompt);
  const rainL = node("div", "splash-rain-l"), rainR = node("div", "splash-rain-r");
  const word = node("h1", "splash-word");
  word.append(..."ModeLLens".split("").map((ch) => { const g = node("span"); g.setAttribute("data-ch", ch); g.textContent = ch; g.classes.add("g"); return g; }));
  scene.append(rainL, rainR, word, btn, log);
  root.append(scene);
  // the workbench after the overlay: its header with the brand button, and a main area
  const header = node("header", "top"), h1 = node("h1", "brand"), brand = node("button", "brand-replay"), main = node("main", "work");
  h1.append(brand); header.append(h1);
  body.append(root, header, main);
  doc.dispatch = (target, type, props) => {
    const ev = Object.assign({ type, target, stopped: false, defaultPrevented: false, repeat: false, ctrlKey: false, metaKey: false,
                               altKey: false, shiftKey: false, stopPropagation() { this.stopped = true; },
                               preventDefault() { this.defaultPrevented = true; } }, props || {});
    const chain = [];
    for (let n = target; n; n = n.parentNode) chain.push(n);
    const run = (ls, cap) => { for (const l of ls.slice()) if (l.t === type && l.cap === cap) l.f(ev); };
    run(doc.listeners, true);
    if (ev.stopped) return ev;
    for (const n of chain.slice(1).reverse()) { run(n.listeners, true); if (ev.stopped) return ev; }
    run(target.listeners, true); run(target.listeners, false);
    if (ev.stopped) return ev;
    for (const n of chain.slice(1)) { run(n.listeners, false); if (ev.stopped) return ev; }
    run(doc.listeners, false);
    return ev;
  };
  return Object.assign(doc, { html, body, brand, main, header });
}

function fakeWin(o) {
  return { matchMedia: (q) => ({ matches: Boolean(o.reduced) && q.indexOf("reduced-motion") >= 0 }),
           location: { host: "127.0.0.1:4321" }, performance: { now: () => 100 },
           getComputedStyle: () => ({ display: "block", visibility: "visible" }),
           sessionStorage: o.storage || store({}) };
}

const reply = () => ({ status: 200, data: { version: "0.13.0", doctor: FIXTURE, key_set: true, warning: "w" } });

// a page: boot as the head script does, M.api counted, DOMContentLoaded fired, the start-up reply answered
async function page(o) {
  const opts = o || {};
  const doc = makeDoc(), win = fakeWin(opts);
  const calls = [];
  const saved = M.api;
  S.resetInflight();
  M.api = (method, p) => { calls.push([method, p]); return Promise.resolve(opts.reply === undefined ? reply() : opts.reply); };
  const shown = S.boot(doc, win);
  doc.listeners.filter((l) => l.t === "DOMContentLoaded").forEach((l) => l.f());
  if (!shown && opts.startPage !== false) S.startInflight();          // the Advanced start page's own call (skipped path)
  await tick(); await tick();
  const restore = () => { M.api = saved; S.resetInflight(); };
  return { doc, win, shown, calls, restore };
}

const overlay = (doc) => doc.getElementById("splash");
const anim = (doc, target, name, type) => doc.dispatch(target, type || "animationend", { animationName: name });
// the start-up overlay ends (a skip key, then its exit animation)
function endStartup(doc) {
  const root = overlay(doc);
  if (!root || !doc.html.classes.has("splash")) return;
  doc.dispatch(doc.body, "keydown", { key: "a" });
  const scene = doc.getElementById("splash-scene");
  if (scene) anim(doc, scene, "splash-exit");
}
const lineTexts = (doc) => overlay(doc).kids[0].kids.find((k) => k.id === "splash-log").kids
  .filter((k) => k.classes.has("bl")).map((k) => k.kids.map((x) => x.textContent).join(""));

// ---------------------------------------------------------------- AT1
test("AT1: the brand click replays once; a second click while it plays is ignored", async () => {
  const p = await page();
  try {
    endStartup(p.doc);
    assert.ok(!overlay(p.doc) && !p.doc.html.classes.has("splash"), "the start-up overlay is gone");
    const savedReplay = S.replay;
    let n = 0;
    S.replay = (...a) => { n++; return savedReplay(...a); };
    try {
      assert.strictEqual(M.replaySplash(p.doc.brand, p.doc, p.win), true);
      assert.strictEqual(n, 1);
      assert.strictEqual(S.isPlaying(), true);
      assert.strictEqual(M.replaySplash(p.doc.brand, p.doc, p.win), false, "ignored while playing");
      assert.strictEqual(p.doc.all("splash").length, 1, "one overlay only");
    } finally { S.replay = savedReplay; }
    assert.strictEqual(M.brandTitle("ModelLens 0.41.0"), "Play the start-up animation · ModelLens 0.41.0");
  } finally { p.restore(); }
});

test("AT1: no replay while the start-up splash itself is on screen", async () => {
  const p = await page();
  try {
    assert.ok(p.doc.html.classes.has("splash"));
    assert.strictEqual(S.replay(p.doc, p.win, { focus: p.doc.brand }), false);
    assert.strictEqual(p.doc.all("splash").length, 1);
  } finally { p.restore(); }
});

// ---------------------------------------------------------------- AT2
test("AT2 (M1/M2): a pristine overlay, no storage access, no second /api/start; auto/exit ends it, focus back on the button", async () => {
  const p = await page();
  try {
    const startupLines = lineTexts(p.doc);
    assert.ok(startupLines.length >= 3, "the start-up shows the boot lines");
    endStartup(p.doc);
    const st = p.win.sessionStorage, r0 = st.reads, w0 = st.writes, calls0 = p.calls.length;
    const htmlBefore = p.doc.html.className, mainBefore = p.doc.main.className, kidsBefore = p.doc.body.kids.slice();
    assert.strictEqual(calls0, 1, "one /api/start at start-up");
    assert.strictEqual(S.replay(p.doc, p.win, { focus: p.doc.brand }), true);
    await tick();
    const root = overlay(p.doc);
    assert.ok(root && p.doc.body.firstChild === root, "the overlay is first in the body again");
    assert.ok(p.doc.html.classes.has("splash") && !p.doc.html.classes.has("splash-reduced"));
    assert.strictEqual(p.doc.activeElement, root, "the dialog has focus");
    // pristine: unresolved letters, the template's one line plus the last good reply's lines, once
    const letters = p.doc.getElementById("splash-word").kids;
    assert.ok(letters.every((g) => !g.classes.has("done")));
    assert.deepStrictEqual(lineTexts(p.doc), startupLines, "the same boot lines, not doubled");
    assert.strictEqual(p.calls.length, calls0, "no /api/start during a replay");
    // the CSS clock: splash-auto dismisses, splash-exit removes
    anim(p.doc, root, "splash-auto");
    assert.ok(p.doc.getElementById("splash-scene").classes.has("exit"));
    anim(p.doc, p.doc.getElementById("splash-scene"), "splash-exit");
    assert.strictEqual(overlay(p.doc), null);
    assert.strictEqual(p.doc.html.className, htmlBefore, "the page's classes as before");
    assert.strictEqual(p.doc.main.className, mainBefore);
    assert.deepStrictEqual(p.doc.body.kids, kidsBefore, "nothing lasting added");
    assert.strictEqual(p.doc.activeElement, p.doc.brand, "focus back on the brand button");
    assert.strictEqual(S.isPlaying(), false);
    assert.deepStrictEqual([st.reads, st.writes], [r0, w0], "sessionStorage untouched");
    // a key after the end reaches the page again (the capture listener is gone)
    assert.strictEqual(p.doc.listeners.filter((l) => l.t === "keydown" && l.cap).length, 0);
  } finally { p.restore(); }
});

test("AT2: a skip key ends a replay; two replays in a row each start fresh", async () => {
  const p = await page();
  try {
    endStartup(p.doc);
    for (let i = 0; i < 2; i++) {
      assert.strictEqual(S.replay(p.doc, p.win, { focus: p.doc.brand }), true, "replay " + i);
      const ev = p.doc.dispatch(p.doc.body, "keydown", { key: "x" });
      assert.ok(ev.stopped && ev.defaultPrevented, "the key stays with the overlay");
      anim(p.doc, p.doc.getElementById("splash-scene"), "splash-exit");
      assert.strictEqual(overlay(p.doc), null);
      assert.ok(!p.doc.html.classes.has("splash"));
      assert.strictEqual(p.doc.activeElement, p.doc.brand);
    }
    assert.strictEqual(p.calls.length, 1);
  } finally { p.restore(); }
});

test("AT2 (R2): no animation event but the deadline ends a replay", async () => {
  const p = await page();
  try {
    endStartup(p.doc);
    S.replay(p.doc, p.win, { focus: p.doc.brand });
    anim(p.doc, overlay(p.doc), "splash-deadline");
    assert.strictEqual(overlay(p.doc), null);
    assert.ok(!p.doc.html.classes.has("splash"));
    assert.strictEqual(p.doc.activeElement, p.doc.brand);
    assert.strictEqual(S.isPlaying(), false);
  } finally { p.restore(); }
});

test("AT2 (re-check): a tab that skipped the splash at load replays the untouched #splash; one overlay, its lines from the start page", async () => {
  const st = store({ "mll-gui.splash": "1" });
  const p = await page({ storage: st });
  try {
    assert.strictEqual(p.shown, false);
    assert.strictEqual(p.calls.length, 1, "the Advanced start page's call");
    const r0 = st.reads, w0 = st.writes;
    assert.strictEqual(S.replay(p.doc, p.win, { focus: p.doc.brand }), true);
    assert.strictEqual(p.doc.all("splash").length, 1, "the hidden overlay was replaced, never doubled");
    assert.ok(lineTexts(p.doc).length >= 3);
    assert.strictEqual(p.calls.length, 1);
    anim(p.doc, overlay(p.doc), "splash-auto");
    anim(p.doc, p.doc.getElementById("splash-scene"), "splash-exit");
    assert.strictEqual(overlay(p.doc), null);
    assert.deepStrictEqual([st.reads, st.writes], [r0, w0]);
  } finally { p.restore(); }
});

test("AT2 (M1): without a good /api/start reply the replay shows no boot lines and still sends nothing", async () => {
  const p = await page({ reply: { status: 429, data: { error: "busy" } } });
  try {
    endStartup(p.doc);
    S.replay(p.doc, p.win, { focus: p.doc.brand });
    assert.deepStrictEqual(lineTexts(p.doc).length, 1, "only the template's own line");
    assert.strictEqual(p.calls.length, 1);
    anim(p.doc, overlay(p.doc), "splash-deadline");
  } finally { p.restore(); }
});

// ---------------------------------------------------------------- AT3
test("AT3: reduced motion: splash-reduced, the open button focused, a key ends it at once", async () => {
  const p = await page({ reduced: true });
  try {
    endStartup(p.doc);
    assert.ok(!overlay(p.doc));
    S.replay(p.doc, p.win, { focus: p.doc.brand });
    assert.ok(p.doc.html.classes.has("splash") && p.doc.html.classes.has("splash-reduced"));
    assert.strictEqual(p.doc.activeElement, p.doc.getElementById("splash-open"));
    p.doc.dispatch(p.doc.body, "keydown", { key: "Enter" });
    assert.strictEqual(overlay(p.doc), null);
    assert.ok(!p.doc.html.classes.has("splash") && !p.doc.html.classes.has("splash-reduced"));
    assert.strictEqual(p.doc.activeElement, p.doc.brand);
  } finally { p.restore(); }
});

// ---------------------------------------------------------------- AT4 (page side)
test("AT4: without splash.js (--no-splash) the click does nothing, throws nothing, and the title says so", () => {
  const saved = M.splash;
  delete M.splash;
  try {
    const doc = makeDoc();
    assert.strictEqual(M.splashOn(), false);
    assert.doesNotThrow(() => assert.strictEqual(M.replaySplash(doc.brand, doc, fakeWin({})), false));
    assert.strictEqual(M.brandTitle(""), "start-up animation off (--no-splash)");
    assert.strictEqual(M.brandTitle("ModelLens 0.41.0"), "start-up animation off (--no-splash) · ModelLens 0.41.0");
    assert.ok(!doc.html.classes.has("splash"));
  } finally { M.splash = saved; }
});
