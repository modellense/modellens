// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// T4: the theme functions (DOM-free) and the page wiring with fake window/document objects.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const path = require("path");
const { M, STATIC } = require("./load.js");
const THEME = path.join(STATIC, "theme.js");

function store(init, opts) {
  const o = opts || {};
  const data = new Map(Object.entries(init || {}));
  const calls = [];
  return {
    calls, data,
    getItem(k) { calls.push(["get", k]); if (o.getThrows) throw new Error("blocked"); return data.has(k) ? data.get(k) : null; },
    setItem(k, v) { calls.push(["set", k, v]); if (o.setThrows) throw new Error("quota"); data.set(k, String(v)); },
    removeItem(k) { calls.push(["remove", k]); if (o.removeThrows) throw new Error("blocked"); data.delete(k); },
  };
}

function fakeEl() {
  const attrs = new Map();
  return { attrs, setAttribute(k, v) { attrs.set(k, String(v)); }, removeAttribute(k) { attrs.delete(k); },
           getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; } };
}

test("THEME_KEY and the exports", () => {
  assert.strictEqual(M.THEME_KEY, "mll-gui.theme");
  for (const f of ["parseTheme", "readTheme", "writeTheme", "effectiveTheme", "toggledTheme", "applyTheme"]) assert.strictEqual(typeof M[f], "function", f);
  const mod = require(THEME);
  assert.strictEqual(mod.THEME_KEY, "mll-gui.theme");
  assert.strictEqual(mod.parseTheme, M.parseTheme);
});

test("parseTheme keeps light/dark exactly, everything else is auto", () => {
  assert.strictEqual(M.parseTheme("light"), "light");
  assert.strictEqual(M.parseTheme("dark"), "dark");
  for (const v of [null, undefined, "", "auto", "<script>", "Dark", "LIGHT", " dark", "dark ", "dark\n", "x".repeat(1024 * 1024),
                   "dark".repeat(1000), 1, 0, true, {}, [], ["dark"], { toString: () => "dark" }]) {
    assert.strictEqual(M.parseTheme(v), "auto", JSON.stringify(String(v)).slice(0, 40));
  }
});

test("readTheme: stored values, bad values and blocked storage", () => {
  assert.strictEqual(M.readTheme(store({ "mll-gui.theme": "dark" })), "dark");
  assert.strictEqual(M.readTheme(store({ "mll-gui.theme": "light" })), "light");
  assert.strictEqual(M.readTheme(store({})), "auto");
  assert.strictEqual(M.readTheme(null), "auto");
  assert.strictEqual(M.readTheme(store({}, { getThrows: true })), "auto");
  const bad = store({ "mll-gui.theme": "<script>" });
  assert.strictEqual(M.readTheme(bad), "auto");
  assert.strictEqual(bad.data.get("mll-gui.theme"), "<script>");                       // not rewritten on read
  assert.ok(bad.calls.every((c) => c[0] === "get"));
  const big = store({ "mll-gui.theme": "d".repeat(1024 * 1024) });
  assert.strictEqual(M.readTheme(big), "auto");
});

test("writeTheme: light/dark set, auto removes, failures return false and never throw", () => {
  const s = store({});
  assert.strictEqual(M.writeTheme(s, "dark"), true);
  assert.deepStrictEqual(s.calls.at(-1), ["set", "mll-gui.theme", "dark"]);
  assert.strictEqual(M.writeTheme(s, "light"), true);
  assert.strictEqual(s.data.get("mll-gui.theme"), "light");
  assert.strictEqual(M.writeTheme(s, "auto"), true);
  assert.deepStrictEqual(s.calls.at(-1), ["remove", "mll-gui.theme"]);
  assert.strictEqual(s.data.has("mll-gui.theme"), false);
  assert.strictEqual(M.writeTheme(s, "<script>"), true);                               // anything else = auto
  assert.deepStrictEqual(s.calls.at(-1), ["remove", "mll-gui.theme"]);
  assert.strictEqual(M.writeTheme(store({}, { setThrows: true }), "dark"), false);
  assert.strictEqual(M.writeTheme(store({}, { removeThrows: true }), "auto"), false);
  assert.strictEqual(M.writeTheme(null, "dark"), false);
});

test("0.2.4: effectiveTheme = the stored choice, else the system's; toggledTheme = the opposite of it", () => {
  assert.strictEqual(M.effectiveTheme("auto", true), "dark");
  assert.strictEqual(M.effectiveTheme("auto", false), "light");
  assert.strictEqual(M.effectiveTheme("light", true), "light");
  assert.strictEqual(M.effectiveTheme("dark", false), "dark");
  assert.strictEqual(M.effectiveTheme("<script>", true), "dark");
  assert.strictEqual(M.toggledTheme("auto", true), "light");
  assert.strictEqual(M.toggledTheme("auto", false), "dark");
  assert.strictEqual(M.toggledTheme("dark", true), "light");
  assert.strictEqual(M.toggledTheme("light", true), "auto");                           // 0.4.2 (G4): the system's = Auto
  assert.strictEqual(M.nextTheme, undefined);                                          // the 3-state cycle is gone
});

test("applyTheme sets or removes data-theme", () => {
  const e = fakeEl();
  assert.strictEqual(M.applyTheme(e, "dark"), "dark");
  assert.strictEqual(e.getAttribute("data-theme"), "dark");
  M.applyTheme(e, "light");
  assert.strictEqual(e.getAttribute("data-theme"), "light");
  assert.strictEqual(M.applyTheme(e, "auto"), "auto");
  assert.strictEqual(e.getAttribute("data-theme"), null);
  M.applyTheme(e, "dark");
  M.applyTheme(e, "Dark");
  assert.strictEqual(e.getAttribute("data-theme"), null);
  assert.strictEqual(M.applyTheme(null, "dark"), "dark");                              // no element: no throw
});

// ---- the page wiring, with fakes (a fresh copy of theme.js loaded with window/document defined). 0.2.4: one switch
function page(stored, opts) {
  const o = opts || {};
  const listeners = { win: {}, doc: {}, mq: [] };
  const mq = { matches: Boolean(o.dark), addEventListener(t, f) { if (t === "change") listeners.mq.push(f); } };
  const ls = store(stored === undefined ? {} : { "mll-gui.theme": stored }, o.storage);
  const win = {
    matchMedia: () => mq,
    addEventListener(t, f) { (listeners.win[t] = listeners.win[t] || []).push(f); },
  };
  if (o.blocked) Object.defineProperty(win, "localStorage", { get() { throw new Error("SecurityError"); } });
  else win.localStorage = ls;
  const html = fakeEl();
  const sw = Object.assign(fakeEl(), { handlers: {}, addEventListener(t, f) { this.handlers[t] = f; } });
  sw.setAttribute("aria-checked", "false");
  const top = Object.assign(fakeEl(), { handlers: {}, addEventListener(t, f) { this.handlers[t] = f; } });
  const status = { textContent: "" };
  const doc = {
    documentElement: html,
    addEventListener(t, f) { (listeners.doc[t] = listeners.doc[t] || []).push(f); },
    querySelectorAll() { return []; },
    getElementById(id) { return id === "theme-switch" ? sw : id === "top-theme" ? top : id === "theme-status" ? status : null; },
  };
  const saved = { window: globalThis.window, document: globalThis.document };
  globalThis.window = win; globalThis.document = doc;
  delete require.cache[require.resolve(THEME)];
  try { require(THEME); } finally {
    if (saved.window === undefined) delete globalThis.window; else globalThis.window = saved.window;
    if (saved.document === undefined) delete globalThis.document; else globalThis.document = saved.document;
    delete require.cache[require.resolve(THEME)];
  }
  const ready = () => (listeners.doc.DOMContentLoaded || []).forEach((f) => f());
  const checked = () => sw.getAttribute("aria-checked");
  return { win, doc, html, sw, top, checked, status, ls, mq, listeners, ready, T: win.MLL };
}

test("the stored choice is applied at load, before DOMContentLoaded", () => {
  const p = page("dark");
  assert.strictEqual(p.html.getAttribute("data-theme"), "dark");
  assert.strictEqual(page(undefined).html.getAttribute("data-theme"), null);
  assert.strictEqual(page("<script>").html.getAttribute("data-theme"), null);
  assert.strictEqual(page("auto").html.getAttribute("data-theme"), null);                // 0.2.3's Auto = no choice
  assert.strictEqual(page("dark", { blocked: true }).html.getAttribute("data-theme"), null);
});

test("A2: no stored choice follows the system; the switch shows the theme in effect, live", () => {
  const a = page(undefined, { dark: true });
  a.ready();
  assert.strictEqual(a.checked(), "true");
  assert.strictEqual(a.html.getAttribute("data-theme"), null);                         // colours follow through CSS
  a.mq.matches = false;
  a.listeners.mq.forEach((f) => f({ matches: false }));
  assert.strictEqual(a.checked(), "false");
  assert.ok(a.ls.calls.every((c) => c[0] === "get"), "nothing stored without a toggle");
  const l = page("light", { dark: true });
  l.ready();
  assert.strictEqual(l.checked(), "false");
});

test("A2: a click toggles: stores the opposite of the theme in effect and applies it at once", () => {
  const p = page(undefined, { dark: true });
  p.ready();
  p.sw.handlers.click();
  assert.strictEqual(p.html.getAttribute("data-theme"), "light");
  assert.strictEqual(p.ls.data.get("mll-gui.theme"), "light");
  assert.strictEqual(p.checked(), "false");
  p.sw.handlers.click();                                                              // 0.4.2 (G4): back to Auto
  assert.strictEqual(p.html.getAttribute("data-theme"), null);
  assert.strictEqual(p.ls.data.has("mll-gui.theme"), false);
  assert.strictEqual(p.checked(), "true");
});

test("the header's switch and the one in Settings show and change one choice", () => {
  const p = page(undefined, { dark: false });
  p.ready();
  const both = () => [p.top, p.sw].map((s) => s.getAttribute("aria-checked"));
  assert.deepStrictEqual(both(), ["false", "false"]);
  p.top.handlers.click();
  assert.deepStrictEqual([both(), p.ls.data.get("mll-gui.theme")], [["true", "true"], "dark"]);
  p.sw.handlers.click();
  assert.deepStrictEqual(both(), ["false", "false"]);
  p.T.toggleTheme();
  assert.deepStrictEqual(both(), ["true", "true"]);
  p.listeners.win.storage.forEach((f) => f({ key: "mll-gui.theme", newValue: "light" }));      // another tab
  assert.deepStrictEqual(both(), ["false", "false"]);
});

test("A2: toggleTheme (the t key) toggles and keeps the choice when the write fails", () => {
  const p = page(undefined, { dark: false, storage: { setThrows: true } });
  p.ready();
  assert.strictEqual(p.T.toggleTheme(), "dark");
  assert.strictEqual(p.html.getAttribute("data-theme"), "dark");
  assert.strictEqual(p.checked(), "true");
  assert.strictEqual(p.T.toggleTheme(), "auto");                                       // 0.4.2 (G4): the system's
  assert.strictEqual(p.html.getAttribute("data-theme"), null);
  assert.strictEqual(p.checked(), "false");
  assert.strictEqual(p.T.cycleTheme, p.T.toggleTheme);                                 // the old name still works
});

test("D2: a storage event from another tab applies, writes nothing back", () => {
  const p = page(undefined, { dark: false });
  p.ready();
  const fire = (ev) => (p.listeners.win.storage || []).forEach((f) => f(ev));
  const before = p.ls.calls.length;
  fire({ key: "mll-gui.theme", newValue: "dark" });
  assert.strictEqual(p.html.getAttribute("data-theme"), "dark");
  assert.strictEqual(p.checked(), "true");
  fire({ key: "other", newValue: "light" });
  assert.strictEqual(p.html.getAttribute("data-theme"), "dark");
  fire({ key: "mll-gui.theme", newValue: "<script>" });
  assert.strictEqual(p.html.getAttribute("data-theme"), null);
  assert.strictEqual(p.checked(), "false");
  fire({ key: "mll-gui.theme", newValue: "light" });
  fire({ key: null, newValue: null });                                                 // storage cleared
  assert.strictEqual(p.html.getAttribute("data-theme"), null);
  assert.ok(p.ls.calls.slice(before).every((c) => c[0] === "get"), "nothing written in response");
});

test("a stored theme ignores a system change (D3)", () => {
  const p = page("light", { dark: false });
  p.ready();
  p.mq.matches = true;
  p.listeners.mq.forEach((f) => f({ matches: true }));
  assert.strictEqual(p.html.getAttribute("data-theme"), "light");
  assert.strictEqual(p.checked(), "false");
});

test("a user's toggle is announced in the live region; load, system and other tabs' changes are not", () => {
  const p = page(undefined, { dark: true });
  p.ready();
  assert.strictEqual(p.status.textContent, "");
  (p.listeners.win.storage || []).forEach((f) => f({ key: "mll-gui.theme", newValue: "light" }));
  p.listeners.mq.forEach((f) => f({ matches: true }));
  assert.strictEqual(p.status.textContent, "");
  p.T.toggleTheme();                                                                  // light → dark = the system's
  assert.strictEqual(p.status.textContent, "Theme: Dark (follows the system)");
  p.T.toggleTheme();
  assert.strictEqual(p.status.textContent, "Theme: Light (stored)");
});
