// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.9.0 (plan mll-gui v0.9.0, lite): the splash's page side. AT4 the show rule (fake
// sessionStorage and matchMedia) and the skip keys; AT5 the wiring on a fake document with keys.js loaded (focus, keys
// stopped before the workbench, the CSS-event clock, removal, reduced motion, the deadline); AT6 the boot lines from a
// path-free doctor capture and the one shared /api/start promise.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const path = require("path");
const { M, ORDER } = require("./load.js");
const S = M.splash;
const FIXTURE = fs.readFileSync(path.join(__dirname, "..", "fixtures", "doctor-v090.txt"), "utf8");
const CTRL = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f\u200b-\u200f\u2028\u2029\u202a-\u202e\u2066-\u2069\ufeff]/;

function store(init, opts) {
  const o = opts || {};
  const data = new Map(Object.entries(init || {}));
  return {
    data,
    getItem(k) { if (o.getThrows) throw new Error("blocked"); return data.has(k) ? data.get(k) : null; },
    setItem(k, v) { if (o.setThrows) throw new Error("quota"); data.set(k, String(v)); },
    removeItem(k) { data.delete(k); },
  };
}

const tick = () => new Promise((r) => setImmediate(r));

// ---------------------------------------------------------------- a fake document: ids, classes, focus, event phases
function makeDoc() {
  const doc = { listeners: [], activeElement: null };
  function node(tag, id) {
    const n = {
      tag, id: id || "", attrs: new Map(), classes: new Set(), kids: [], parentNode: null, textContent: "", listeners: [],
      get tagName() { return this.tag.toUpperCase(); },
      get classList() {
        const s = this.classes;
        return { add(...c) { c.forEach((x) => s.add(x)); }, remove(...c) { c.forEach((x) => s.delete(x)); }, contains(c) { return s.has(c); } };
      },
      get className() { return Array.from(this.classes).join(" "); },
      set className(v) { this.classes = new Set(String(v).split(/\s+/).filter(Boolean)); },
      setAttribute(k, v) { this.attrs.set(k, String(v)); },
      getAttribute(k) { return this.attrs.has(k) ? this.attrs.get(k) : null; },
      append(...k) { for (const x of k) { if (x.parentNode) x.parentNode.removeChild(x); x.parentNode = this; this.kids.push(x); } },
      removeChild(x) { const i = this.kids.indexOf(x); if (i >= 0) { this.kids.splice(i, 1); x.parentNode = null; } return x; },
      remove() { if (this.parentNode) this.parentNode.removeChild(this); },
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
  // the overlay as index.html lays it out (the parts splash.js touches)
  const root = node("div", "splash"); root.setAttribute("tabindex", "-1");
  const scene = node("div", "splash-scene"); scene.classes.add("scene");
  // as the browser: adding .exit starts the splash-exit CSS animation (work review m3 reads getAnimations)
  scene.getAnimations = function () { return this.classes.has("exit") ? [{ animationName: "splash-exit" }] : []; };
  const btn = node("button", "splash-open");
  const log = node("div", "splash-log"), line1 = node("div"), host = node("span", "splash-host"), prompt = node("div", "splash-prompt");
  line1.classes.add("bl"); prompt.classes.add("prompt");
  line1.append(host); log.append(line1, prompt);
  const rainL = node("div", "splash-rain-l"), rainR = node("div", "splash-rain-r");
  const word = node("h1", "splash-word");
  const letters = "ModeLLens".split("").map((ch, i) => {
    const g = node("span"); g.setAttribute("data-ch", ch); g.textContent = ch; g.classes.add("g");
    if (i === 0 || i === 4 || i === 5) g.classes.add("key");
    return g;
  });
  word.append(...letters);
  scene.append(rainL, rainR, word, btn, log);
  root.append(scene); body.append(root);
  // capture from the document down, the target, then bubble back up to the document
  doc.dispatch = (target, type, props) => {
    const ev = Object.assign({ type, target, stopped: false, defaultPrevented: false, repeat: false, ctrlKey: false, metaKey: false,
                               altKey: false, shiftKey: false, stopPropagation() { this.stopped = true; },
                               preventDefault() { this.defaultPrevented = true; } }, props || {});
    const chain = [];
    for (let n = target; n; n = n.parentNode) chain.push(n);               // target … html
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
  return Object.assign(doc, { root, scene, btn, log, host, prompt, rainL, rainR, word, letters, html });
}

function fakeWin(o) {
  const w = { matchMedia: (q) => ({ matches: Boolean(o.reduced) && q.indexOf("reduced-motion") >= 0 }),
              location: { host: o.host === undefined ? "127.0.0.1:4321" : o.host },
              performance: { now: () => (o.now ? o.now() : 100) },
              // work review m3: the overlay's rendered state as the browser reports it
              getComputedStyle: () => ({ display: o.display || "block", visibility: o.visibility || "visible" }) };
  if (o.noComputedStyle) delete w.getComputedStyle;
  if (o.blocked) Object.defineProperty(w, "sessionStorage", { get() { throw new Error("SecurityError"); } });
  else w.sessionStorage = o.storage === undefined ? store({}) : o.storage;
  return w;
}

// a page: boot (as the head script does), a stubbed M.api with one controllable reply, a workbench keydown handler
function page(o) {
  const opts = o || {};
  const doc = makeDoc(), win = fakeWin(opts);
  const calls = [];
  let resolveApi = null, queued = null;              // the call is made in a microtask: a reply given before it waits
  const saved = M.api;
  S.resetInflight();
  M.api = (method, p) => {
    calls.push([method, p]);
    return new Promise((res) => { if (queued) res(queued); else resolveApi = res; });
  };
  const actions = [];
  doc.addEventListener("keydown", (e) => { actions.push(M.keyAction(M.fromEvent(e, doc, { platform: "MacIntel" }))); });   // as workspace.js
  const shown = S.boot(doc, win);
  const ready = () => doc.listeners.filter((l) => l.t === "DOMContentLoaded").forEach((l) => l.f());
  const restore = () => { M.api = saved; S.resetInflight(); };
  return { doc, win, shown, ready, calls, actions, reply: (r) => { if (resolveApi) resolveApi(r); else queued = r; }, restore };
}

const reply = (ks, doctor) => ({ status: 200, data: { version: "0.9.0", doctor: doctor === undefined ? FIXTURE : doctor, key_set: ks, warning: "w" } });

// ---------------------------------------------------------------- AT0 / exports
test("AT0: splash.js loads right after theme.js and exports its functions", () => {
  assert.deepStrictEqual(ORDER.slice(0, 3), ["theme.js", "splash.js", "core.js"]);
  assert.strictEqual(S.KEY, "mll-gui.splash");
  for (const f of ["decide", "boot", "isSkipKey", "bootLines", "lineText", "parseDoctor", "cleanLine", "resetInflight"]) {
    assert.strictEqual(typeof S[f], "function", f);
  }
  assert.strictEqual(typeof M.startInflight, "function");
  assert.strictEqual(typeof M.startPending, "function");
  assert.strictEqual(S.LATE_MS, 3000);
  assert.strictEqual(S.MAX_LINE, 72);
  assert.strictEqual(S.MAX_TEXT, 64 * 1024);
});

// ---------------------------------------------------------------- AT4 show rule and skip keys
test("AT4: absent key shows and writes 1; present skips; blocked or throwing storage shows", () => {
  const s = store({});
  assert.strictEqual(S.decide(s), true);
  assert.strictEqual(s.data.get("mll-gui.splash"), "1");
  assert.strictEqual(S.decide(s), false);                                  // the same tab again (a reload)
  assert.strictEqual(S.decide(store({ "mll-gui.splash": "1" })), false);
  assert.strictEqual(S.decide(store({ "mll-gui.splash": "" })), false);    // present with any value
  assert.strictEqual(S.decide(store({ "mll-gui.theme": "dark" })), true);  // another key does not count
  assert.strictEqual(S.decide(null), true);
  assert.strictEqual(S.decide(undefined), true);
  assert.strictEqual(S.decide(store({}, { getThrows: true })), true);
  assert.strictEqual(S.decide(store({}, { setThrows: true })), true);
});

test("AT4: boot sets html.splash (and splash-reduced) only when shown", () => {
  let p = page();
  try {
    assert.strictEqual(p.shown, true);
    assert.ok(p.doc.html.classes.has("splash") && !p.doc.html.classes.has("splash-reduced"));
    assert.strictEqual(p.win.sessionStorage.data.get("mll-gui.splash"), "1");
  } finally { p.restore(); }
  p = page({ reduced: true });
  try { assert.ok(p.doc.html.classes.has("splash") && p.doc.html.classes.has("splash-reduced")); } finally { p.restore(); }
  p = page({ storage: store({ "mll-gui.splash": "1" }) });
  try {
    assert.strictEqual(p.shown, false);
    assert.strictEqual(p.doc.html.classes.size, 0);
    assert.strictEqual(p.doc.listeners.filter((l) => l.t === "DOMContentLoaded").length, 0);
  } finally { p.restore(); }
  p = page({ blocked: true });
  try { assert.strictEqual(p.shown, true); assert.ok(p.doc.html.classes.has("splash")); } finally { p.restore(); }
  const win = fakeWin({});
  win.matchMedia = () => { throw new Error("no matchMedia"); };
  const doc = makeDoc();
  try { assert.strictEqual(S.boot(doc, win), true); assert.ok(doc.html.classes.has("splash") && !doc.html.classes.has("splash-reduced")); }
  finally { S.resetInflight(); }
});

test("AT4: isSkipKey", () => {
  const k = (key, extra) => Object.assign({ key, ctrlKey: false, metaKey: false, altKey: false, shiftKey: false, repeat: false }, extra || {});
  for (const key of ["a", "Z", "5", "Enter", " ", "Tab", "Escape", "ArrowDown", "ArrowLeft", "ArrowUp", "ArrowRight", "/", "?", "é", "F13"]) {
    assert.deepStrictEqual(S.isSkipKey(k(key)), { prevent: true }, key);
  }
  assert.deepStrictEqual(S.isSkipKey(k("A", { shiftKey: true })), { prevent: true });
  assert.deepStrictEqual(S.isSkipKey(k("a", { altKey: true })), { prevent: true });
  for (const e of [k("k", { metaKey: true }), k("k", { ctrlKey: true }), k("c", { ctrlKey: true, shiftKey: true }), k("Enter", { metaKey: true }),
                   k("F1"), k("F5"), k("F12"), k("F12", { shiftKey: true })]) {
    assert.deepStrictEqual(S.isSkipKey(e), { prevent: false }, JSON.stringify(e));
  }
  for (const key of ["Shift", "Control", "Alt", "Meta", "CapsLock", "Dead", "Unidentified", "Process", "AltGraph", "Fn", "NumLock", "OS", ""]) {
    assert.strictEqual(S.isSkipKey(k(key)), null, key);
  }
  assert.strictEqual(S.isSkipKey(k("a", { repeat: true })), null);
  assert.strictEqual(S.isSkipKey(k("Enter", { repeat: true })), null);
  assert.strictEqual(S.isSkipKey(k("a", { isComposing: true })), null);
  assert.strictEqual(S.isSkipKey(null), null);
  assert.strictEqual(S.isSkipKey({}), null);
  assert.strictEqual(S.isSkipKey({ key: 5 }), null);
});

// ---------------------------------------------------------------- AT5 wiring
test("AT5: the dialog has focus at DOMContentLoaded, the button after its animationstart; the host line is filled", async () => {
  const p = page();
  try {
    p.ready();
    await tick();
    assert.strictEqual(p.doc.activeElement, p.doc.root);
    assert.strictEqual(p.doc.host.textContent, "127.0.0.1:4321");
    assert.ok(p.doc.rainL.textContent.length > 100 && /^[0-9a-f ]+(\n[0-9a-f ]+)*$/.test(p.doc.rainL.textContent));
    assert.notStrictEqual(p.doc.rainL.textContent, p.doc.rainR.textContent);
    p.doc.dispatch(p.doc.btn, "animationstart", { animationName: "rise" });
    assert.strictEqual(p.doc.activeElement, p.doc.btn);
    assert.deepStrictEqual(p.calls, [["GET", "/api/start"]]);              // the boot facts are asked for once
  } finally { p.restore(); }
});

test("AT5: a / keydown dismisses, is stopped before the workbench's handler and prevented; after the exit keys reach it", () => {
  const p = page();
  try {
    p.ready();
    const ev = p.doc.dispatch(p.doc.root, "keydown", { key: "/" });
    assert.ok(ev.stopped && ev.defaultPrevented);
    assert.deepStrictEqual(p.actions, []);
    assert.ok(p.doc.scene.classes.has("exit"));
    assert.notStrictEqual(p.doc.root.parentNode, null);                    // shown until the exit animation ends
    assert.strictEqual(p.doc.activeElement, p.doc.root);
    p.doc.dispatch(p.doc.scene, "animationend", { animationName: "splash-exit" });
    assert.strictEqual(p.doc.root.parentNode, null);
    assert.strictEqual(p.doc.body.kids.indexOf(p.doc.root), -1);
    assert.strictEqual(p.doc.activeElement, p.doc.body);
    assert.ok(!p.doc.html.classes.has("splash") && !p.doc.html.classes.has("splash-reduced"));
    assert.strictEqual(p.doc.listeners.filter((l) => l.t === "keydown" && l.cap).length, 0);
    const ev2 = p.doc.dispatch(p.doc.body, "keydown", { key: "/" });
    assert.ok(!ev2.stopped && !ev2.defaultPrevented);
    assert.deepStrictEqual(p.actions, [{ action: "search" }]);
  } finally { p.restore(); }
});

test("AT5: Ctrl/Meta combinations and F-keys dismiss without preventDefault; lone modifiers and repeats only stop", () => {
  for (const [props, dismiss] of [[{ key: "k", metaKey: true }, true], [{ key: "F5" }, true], [{ key: "Shift" }, false],
                                  [{ key: "a", repeat: true }, false], [{ key: "Dead" }, false]]) {
    const p = page();
    try {
      p.ready();
      const ev = p.doc.dispatch(p.doc.root, "keydown", props);
      assert.ok(ev.stopped && !ev.defaultPrevented, JSON.stringify(props));
      assert.strictEqual(p.doc.scene.classes.has("exit"), dismiss, JSON.stringify(props));
      assert.deepStrictEqual(p.actions, []);
    } finally { p.restore(); }
  }
});

test("AT5: splash-auto's end exits; a second dismiss is a no-op; splash-exit's end detaches once", () => {
  const p = page();
  try {
    p.ready();
    p.doc.dispatch(p.doc.root, "animationend", { animationName: "splash-auto" });
    assert.ok(p.doc.scene.classes.has("exit") && p.doc.root.parentNode !== null);
    p.doc.dispatch(p.doc.root, "click");                                    // a second dismiss: nothing more happens
    p.doc.dispatch(p.doc.root, "keydown", { key: "x" });
    assert.ok(p.doc.scene.classes.has("exit") && p.doc.root.parentNode !== null);
    p.doc.dispatch(p.doc.scene, "animationend", { animationName: "splash-exit" });
    assert.strictEqual(p.doc.root.parentNode, null);
    p.doc.dispatch(p.doc.scene, "animationend", { animationName: "splash-exit" });   // after removal: no throw
    p.doc.dispatch(p.doc.root, "click");
    assert.strictEqual(p.doc.activeElement, p.doc.body);
  } finally { p.restore(); }
});

test("AT5: a click anywhere on the overlay (the button included) dismisses", () => {
  for (const where of ["root", "scene", "btn", "log"]) {
    const p = page();
    try {
      p.ready();
      p.doc.dispatch(p.doc[where], "click");
      assert.ok(p.doc.scene.classes.has("exit"), where);
    } finally { p.restore(); }
  }
});

test("AT5: reduced motion — the button has focus at once and a dismiss detaches at once", () => {
  const p = page({ reduced: true });
  try {
    p.ready();
    assert.strictEqual(p.doc.activeElement, p.doc.btn);
    p.doc.dispatch(p.doc.root, "keydown", { key: "Enter" });
    assert.strictEqual(p.doc.root.parentNode, null);
    assert.ok(!p.doc.scene.classes.has("exit"));
    assert.strictEqual(p.doc.activeElement, p.doc.body);
    assert.ok(!p.doc.html.classes.has("splash") && !p.doc.html.classes.has("splash-reduced"));
  } finally { p.restore(); }
});

test("AT5: the deadline's end detaches, exit or not", () => {
  let p = page();
  try {
    p.ready();
    p.doc.dispatch(p.doc.root, "animationend", { animationName: "splash-deadline" });
    assert.strictEqual(p.doc.root.parentNode, null);
    assert.strictEqual(p.doc.activeElement, p.doc.body);
  } finally { p.restore(); }
  p = page();
  try {
    p.ready();
    p.doc.dispatch(p.doc.root, "click");
    p.doc.dispatch(p.doc.root, "animationend", { animationName: "splash-deadline" });   // the exit never ended
    assert.strictEqual(p.doc.root.parentNode, null);
  } finally { p.restore(); }
});

test("AT5: the wordmark letters scramble per iteration and resolve at the end", () => {
  const p = page();
  try {
    p.ready();
    const m = p.doc.letters[0], o = p.doc.letters[1];
    p.doc.dispatch(m, "animationstart", { animationName: "glyph" });
    assert.ok(S.GLYPHS.indexOf(m.textContent) >= 0 && m.textContent.length === 1);
    const seen = new Set();
    for (let i = 0; i < 40; i++) { p.doc.dispatch(o, "animationiteration", { animationName: "glyph" }); seen.add(o.textContent); }
    assert.ok(seen.size > 3 && Array.from(seen).every((c) => S.GLYPHS.indexOf(c) >= 0));
    assert.ok(!o.classes.has("done"));
    p.doc.dispatch(o, "animationend", { animationName: "glyph" });
    assert.strictEqual(o.textContent, "o");
    assert.ok(o.classes.has("done"));
    p.doc.dispatch(m, "animationend", { animationName: "glyph" });
    assert.strictEqual(m.textContent, "M");
    p.doc.dispatch(m, "animationiteration", { animationName: "fade" });      // another animation's event: no change
    assert.strictEqual(m.textContent, "M");
  } finally { p.restore(); }
});

test("AT5: the reply's lines land in the log before a fresh prompt; a late reply adds none", async () => {
  const clock = { t: 0 };
  let p = page({ now: () => clock.t });
  try {
    p.ready();
    assert.strictEqual(p.doc.log.kids.length, 2);
    clock.t = 2600;
    p.reply(reply(true));
    await tick();
    const kids = p.doc.log.kids;
    assert.strictEqual(kids.length, 6);
    assert.ok(kids[0].classes.has("bl") && kids[5].classes.has("prompt") && kids[5].id === "splash-prompt");
    assert.notStrictEqual(kids[5], p.doc.prompt);                           // rebuilt, so its appear delay restarts
    assert.strictEqual(p.doc.getElementById("splash-prompt"), kids[5]);
    assert.strictEqual(kids[5].kids[0].textContent, "mll> ");
    assert.ok(kids[5].kids[1].classes.has("caret"));
    for (const k of kids.slice(1, 5)) assert.ok(k.classes.has("bl") && k.kids.length === 2 && k.kids[0].classes.has("bt"));
    assert.strictEqual(kids[1].kids[0].textContent + kids[1].kids[1].textContent, "[ ok ] mll-gui     0.9.0");
    assert.ok(kids[1].kids[0].classes.has("ok") && kids[2].kids[0].classes.has("dim"));
    assert.strictEqual(kids[2].kids[0].textContent, "[ -- ]");
    assert.strictEqual(kids[4].kids[1].textContent, " key         set · never sent to this page");
  } finally { p.restore(); }
  clock.t = 0;
  p = page({ now: () => clock.t });                                          // the reply lands over 3.0 s after start
  try {
    p.ready();
    clock.t = 3001;
    p.reply(reply(true));
    await tick();
    assert.strictEqual(p.doc.log.kids.length, 2);
    assert.strictEqual(p.doc.log.kids[1], p.doc.prompt);
  } finally { p.restore(); }
  clock.t = 0;
  p = page({ now: () => clock.t });                                          // a reply after the exit: nothing touched
  try {
    p.ready();
    p.doc.dispatch(p.doc.root, "click");
    p.doc.dispatch(p.doc.scene, "animationend", { animationName: "splash-exit" });
    p.reply(reply(true));
    await tick();
    assert.strictEqual(p.doc.log.kids.length, 2);
  } finally { p.restore(); }
});

// ---------------------------------------------------------------- work review m3, m4
test("m3: an overlay that is not rendered is removed at mount, before any key capture", () => {
  for (const o of [{ display: "none" }, { visibility: "hidden" }]) {
    const p = page(o);
    try {
      p.ready();
      assert.strictEqual(p.doc.root.parentNode, null, JSON.stringify(o));
      assert.strictEqual(p.doc.listeners.filter((l) => l.t === "keydown" && l.cap).length, 0);
      assert.ok(!p.doc.html.classes.has("splash"));
      assert.strictEqual(p.doc.activeElement, p.doc.body);
      const ev = p.doc.dispatch(p.doc.body, "keydown", { key: "/" });
      assert.ok(!ev.stopped);
      assert.deepStrictEqual(p.actions, [{ action: "search" }]);              // the workbench works at once
    } finally { p.restore(); }
  }
  const q = page({ noComputedStyle: true });                                   // no getComputedStyle: assumed rendered
  try { q.ready(); assert.notStrictEqual(q.doc.root.parentNode, null); assert.strictEqual(q.doc.activeElement, q.doc.root); }
  finally { q.restore(); }
});

test("m3: a dismiss whose .exit starts no animation removes the overlay at once", () => {
  let p = page();
  try {
    p.ready();
    p.doc.scene.getAnimations = () => [];
    p.doc.dispatch(p.doc.root, "click");
    assert.strictEqual(p.doc.root.parentNode, null);
    assert.strictEqual(p.doc.activeElement, p.doc.body);
  } finally { p.restore(); }
  p = page();
  try {
    p.ready();
    delete p.doc.scene.getAnimations;
    p.doc.dispatch(p.doc.root, "keydown", { key: "x" });
    assert.strictEqual(p.doc.root.parentNode, null);
  } finally { p.restore(); }
  p = page();                                                                 // the animation runs: removal at its end
  try {
    p.ready();
    p.doc.dispatch(p.doc.root, "click");
    assert.ok(p.doc.scene.classes.has("exit") && p.doc.root.parentNode !== null);
    p.doc.dispatch(p.doc.scene, "animationend", { animationName: "splash-exit" });
    assert.strictEqual(p.doc.root.parentNode, null);
  } finally { p.restore(); }
});

test("m4: the timers count only from the overlay and the exit only from the scene", () => {
  const p = page();
  try {
    p.ready();
    p.doc.dispatch(p.doc.btn, "animationend", { animationName: "splash-auto" });        // bubbles up from a child
    assert.ok(!p.doc.scene.classes.has("exit"));
    p.doc.dispatch(p.doc.scene, "animationend", { animationName: "splash-deadline" });
    p.doc.dispatch(p.doc.btn, "animationend", { animationName: "splash-deadline" });
    assert.notStrictEqual(p.doc.root.parentNode, null);
    p.doc.dispatch(p.doc.root, "click");
    p.doc.dispatch(p.doc.btn, "animationend", { animationName: "splash-exit" });
    p.doc.dispatch(p.doc.root, "animationend", { animationName: "splash-exit" });
    assert.notStrictEqual(p.doc.root.parentNode, null);                                // still shown
    p.doc.dispatch(p.doc.scene, "animationend", { animationName: "splash-exit" });
    assert.strictEqual(p.doc.root.parentNode, null);
  } finally { p.restore(); }
  const q = page();
  try {
    q.ready();
    q.doc.dispatch(q.doc.root, "animationend", { animationName: "splash-auto" });
    assert.ok(q.doc.scene.classes.has("exit"));
  } finally { q.restore(); }
});

test("AT5: a missing overlay or a missing part never throws at DOMContentLoaded", () => {
  const p = page();
  try {
    p.doc.root.remove();
    p.ready();
    assert.strictEqual(p.doc.activeElement, p.doc.body);
  } finally { p.restore(); }
  const q = page();
  try {
    q.doc.host.remove(); q.doc.rainL.remove(); q.doc.btn.remove(); q.doc.prompt.remove();
    q.ready();
    assert.strictEqual(q.doc.activeElement, q.doc.root);
    q.doc.dispatch(q.doc.root, "keydown", { key: "x" });
    q.doc.dispatch(q.doc.scene, "animationend", { animationName: "splash-exit" });
    assert.strictEqual(q.doc.root.parentNode, null);
  } finally { q.restore(); }
});

// ---------------------------------------------------------------- AT6 boot lines
test("AT6: the fixture gives S5's lines for both key_set values; a yes torch and a refused plugin read as planned", () => {
  const lines = S.bootLines(reply(true), 500).map(S.lineText);
  assert.deepStrictEqual(lines.slice(0, 2), ["[ ok ] mll-gui     0.9.0", "[ -- ] deps        numpy 2.5.5 · torch not installed"]);
  assert.ok(lines[2].startsWith("[ ok ] plugins     4 loaded: cost 0.1.2 · cyclonedx 0.1.3 · stix 0.1"), lines[2]);
  assert.ok(lines[2].length === 72 && lines[2].endsWith("…"), lines[2]);         // the list is cut at the line limit
  assert.strictEqual(lines[3], "[ -- ] key         set · never sent to this page");
  assert.strictEqual(lines.length, 4);
  const off = S.bootLines(reply(false), 500).map(S.lineText);
  assert.strictEqual(off[3], "[ -- ] key         not set (MODELLENS_API_KEY)");
  assert.deepStrictEqual(off.slice(0, 3), lines.slice(0, 3));
  for (const l of S.bootLines(reply(true), 500)) {
    assert.strictEqual(typeof l.ok, "boolean");
    assert.strictEqual(S.lineText(l).slice(0, 6), l.ok ? "[ ok ]" : "[ -- ]");
  }
  const withTorch = FIXTURE.replace("  no   torch", "  yes  torch          2.9.1");
  assert.strictEqual(S.bootLines(reply(true, withTorch), 1).map(S.lineText)[1], "[ ok ] deps        numpy 2.5.5 · torch 2.9.1");
  const oneRefused = FIXTURE.replace("  loaded   gui 0.8.0", "  refused  gui 0.8.0");
  assert.strictEqual(S.bootLines(reply(true, oneRefused), 1).map(S.lineText)[2], "[ -- ] plugins     3 loaded · 1 refused");
  const none = FIXTURE.split("\nPlugins:\n")[0] + "\nPlugins:\n  none (mll-modify: uv sync --extra modify)\n";
  assert.strictEqual(S.bootLines(reply(true, none), 1).map(S.lineText)[2], "[ -- ] plugins     0 loaded");
  const noDeps = "Plugins:\n  loaded   gui 0.9.0 mll-gui <checkout>/x.py\n";
  assert.deepStrictEqual(S.bootLines(reply(false, noDeps), 1).map(S.lineText),
                         ["[ ok ] mll-gui     0.9.0", "[ ok ] plugins     1 loaded: gui 0.9.0", "[ -- ] key         not set (MODELLENS_API_KEY)"]);
});

test("AT6: a late, failed, lost or malformed reply gives no line (line 1 and the prompt stay)", () => {
  for (const r of [{ status: 429, data: { error: "already running for this page: wait for it" } }, { status: 500, data: { error: "internal error" } },
                   { status: 403, data: { error: "forbidden" } }, { status: 0, data: { error: "the GUI server is not answering" } },
                   { status: 200, data: { error: "HTTP 200" } }, { status: 200, data: null }, { status: 200, data: "text" }, { status: 200 },
                   { status: 200, data: { version: 1, doctor: "", key_set: true } }, { status: 200, data: { version: "1", doctor: null, key_set: true } },
                   { status: 200, data: { version: "1", doctor: "", key_set: "yes" } }, null, undefined, "x", 7]) {
    assert.deepStrictEqual(S.bootLines(r, 100), [], JSON.stringify(r));
  }
  assert.deepStrictEqual(S.bootLines(reply(true), 3001), []);
  assert.strictEqual(S.bootLines(reply(true), 3000).length, 4);
  assert.strictEqual(S.bootLines(reply(true), 0).length, 4);
  assert.strictEqual(S.bootLines(reply(true), NaN).length, 0);
});

test("AT6: a hostile doctor text (1 MiB, control characters, a 10 000-char line) gives control-free lines of at most 72 from its first 64 KiB", () => {
  const long = "x".repeat(10000);
  const doctor = "Dependencies:\n  yes  numpy          2\u0007.5.5\n  no   torch " + long + "\n\u202ePlugins:\n" +
                 "  loaded   cost 0.1.2 mll-cost /p\n  loaded   " + "n".repeat(10000) + " 1.0 d /p\n" + "z".repeat(1 << 20);
  const lines = S.bootLines({ status: 200, data: { version: "0.9.0\u0000\u001b[31m", doctor, key_set: false, warning: "" } }, 10).map(S.lineText);
  assert.strictEqual(lines.length, 4);
  for (const l of lines) {
    assert.ok(l.length <= 72, l.length + " " + l);
    assert.ok(!CTRL.test(l), JSON.stringify(l));
  }
  assert.strictEqual(lines[0], "[ ok ] mll-gui     0.9.0[31m");
  assert.strictEqual(lines[1], "[ -- ] deps        numpy 2.5.5 · torch not installed");
  assert.ok(lines[2].startsWith("[ ok ] plugins     2 loaded: cost 0.1.2 · nnnn") && lines[2].length === 72);
  // only the first 64 KiB are read: a Plugins section after 70 KiB of filler is not seen, so no plugins line (m5)
  const far = "Dependencies:\n  yes  numpy 1.0\n" + "f".repeat(70000) + "\nPlugins:\n  loaded   cost 0.1.2 d p\n";
  assert.deepStrictEqual(S.bootLines({ status: 200, data: { version: "1", doctor: far, key_set: true } }, 1).map(S.lineText),
                         ["[ ok ] mll-gui     1", "[ ok ] deps        numpy 1.0", "[ -- ] key         set · never sent to this page"]);
  const huge = "Plugins:\n" + "  loaded   p 1.0 d p\n".repeat(50000);
  const t0 = Date.now();
  assert.ok(S.bootLines({ status: 200, data: { version: "1", doctor: huge, key_set: true } }, 1).length === 3);
  assert.ok(Date.now() - t0 < 2000);
  assert.strictEqual(S.cleanLine("a\u0000b\tc\u200bd"), "ab cd");
  assert.strictEqual(S.cleanLine("y".repeat(100)).length, 72);
  assert.ok(S.cleanLine("y".repeat(100)).endsWith("…"));
  assert.strictEqual(S.cleanLine(42), "");
});

test("AT6: parseDoctor reads the two sections and ignores notes, wrapped help and odd lines", () => {
  const d = S.parseDoctor(FIXTURE);
  assert.deepStrictEqual(d.deps.numpy, { ok: true, version: "2.5.5" });
  assert.deepStrictEqual(d.deps.torch, { ok: false, version: "" });
  assert.deepStrictEqual(d.deps.worker_python, { ok: true, version: "" });
  assert.strictEqual(d.plugins.length, 4);
  assert.deepStrictEqual(d.plugins[0], { status: "loaded", name: "cost", version: "0.1.2" });
  assert.deepStrictEqual(d.plugins.map((p) => p.name), ["cost", "cyclonedx", "stix", "gui"]);
  assert.deepStrictEqual(d.seen, { deps: true, plugins: true });
  assert.deepStrictEqual(S.parseDoctor(""), { deps: {}, plugins: [], seen: { deps: false, plugins: false } });
  assert.deepStrictEqual(S.parseDoctor("Plugins:\n  disabled by MODELLENS_PLUGINS=none\n"),
                         { deps: {}, plugins: [], seen: { deps: false, plugins: true } });
});

test("m5: no Plugins section (absent, or a header with trailing space) means no plugins line, never 0 loaded", () => {
  const key = "[ -- ] key         set · never sent to this page";
  const absent = "Dependencies:\n  yes  numpy          2.5.5\n  no   torch\n";
  assert.deepStrictEqual(S.bootLines(reply(true, absent), 1).map(S.lineText),
                         ["[ ok ] mll-gui     0.9.0", "[ -- ] deps        numpy 2.5.5 · torch not installed", key]);
  const trailing = absent + "Plugins: \n  loaded   gui 0.9.0 mll-gui <checkout>/x.py\n";
  assert.deepStrictEqual(S.bootLines(reply(true, trailing), 1).map(S.lineText),
                         ["[ ok ] mll-gui     0.9.0", "[ -- ] deps        numpy 2.5.5 · torch not installed", key]);
  assert.deepStrictEqual(S.parseDoctor(trailing).seen, { deps: true, plugins: false });
  assert.deepStrictEqual(S.bootLines(reply(true, "Plugins:\n"), 1).map(S.lineText),       // seen, nothing listed: a fact
                         ["[ ok ] mll-gui     0.9.0", "[ -- ] plugins     0 loaded", key]);
  assert.deepStrictEqual(S.bootLines(reply(true, "nothing here"), 1).map(S.lineText), ["[ ok ] mll-gui     0.9.0", key]);
});

test("AT6: startInflight shares one call while in flight, starts a new one after, never rejects", async () => {
  const saved = M.api;
  const calls = [];
  let res;
  S.resetInflight();
  M.api = (m, p) => { calls.push(p); return new Promise((r) => { res = r; }); };
  try {
    const a = M.startInflight(), b = M.startInflight();
    assert.strictEqual(a, b);
    assert.strictEqual(M.startPending(), a);
    await tick();
    assert.deepStrictEqual(calls, ["/api/start"]);
    assert.strictEqual(M.startPending(), a);
    res({ status: 200, data: { ok: 1 } });
    assert.deepStrictEqual(await a, { status: 200, data: { ok: 1 } });
    assert.strictEqual(M.startPending(), null);
    const c = M.startInflight();
    assert.notStrictEqual(c, a);
    await tick();
    assert.strictEqual(calls.length, 2);
    res({ status: 0, data: {} });
    await c;
    M.api = () => Promise.reject(new Error("boom"));
    const d = await M.startInflight();
    assert.strictEqual(d.status, 0);
    assert.strictEqual(M.startPending(), null);
    M.api = () => { throw new Error("sync boom"); };
    assert.strictEqual((await M.startInflight()).status, 0);
    M.api = undefined;
    assert.strictEqual((await M.startInflight()).status, 0);
  } finally { M.api = saved; S.resetInflight(); }
});
