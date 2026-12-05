// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.23.0 (plan): Commands and Status routes, the `n` key, the utility menu's
// keys, the "local only" badge and the one shared /api/start promise.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const path = require("path");
const { M, STATIC } = require("./load.js");
require(path.join(STATIC, "palette.js"));

// ---------------------------------------------------------------- AT1 routes and redirects
test("AT1: #/commands[/path] and #/status parse; old #/advanced links redirect once", () => {
  assert.deepStrictEqual(M.parseHash("#/commands"), { view: "commands", path: [] });
  assert.deepStrictEqual(M.parseHash("#/commands/drift"), { view: "commands", path: ["drift"] });
  assert.deepStrictEqual(M.parseHash("#/commands/free/check"), { view: "commands", path: ["free", "check"] });
  assert.deepStrictEqual(M.parseHash("#/status"), { view: "status" });
  assert.deepStrictEqual(M.parseHash("#/advanced"), { view: "redirect", to: "#/commands" });
  assert.deepStrictEqual(M.parseHash("#/advanced/free/check"), { view: "redirect", to: "#/commands/free/check" });
  for (const bad of ["#/advanced/../x", "#/advanced/a%2fb", "#/commands/../x", "#/commands/A", "#/status/x", "#/commands/"]) {
    assert.strictEqual(M.parseHash(bad).view, "error", bad);
  }
  // the targets never redirect again: no loop
  for (const h of ["#/status", "#/commands", "#/commands/free/check"]) assert.notStrictEqual(M.parseHash(h).view, "redirect", h);
  assert.strictEqual(M.parseHash(M.parseHash("#/advanced").to).view, "commands");
  assert.strictEqual(M.parseHash(M.parseHash("#/advanced/drift").to).view, "commands");
  assert.strictEqual(M.commandsHash(["free", "update"]), "#/commands/free/update");
  assert.strictEqual(M.commandsHash([]), "#/commands");
  // el() takes only okHref links: the Status page's and the menu's links must pass, old ones too
  for (const h of ["#/commands", "#/commands/free/check", "#/status", "#/advanced", "#/new"]) assert.ok(M.okHref(h), h);
  for (const h of ["#/status/x", "#/commandsx", "#/commands/A"]) assert.ok(!M.okHref(h), h);
});

// ---------------------------------------------------------------- AT2 the n key
const ev = (key, extra) => Object.assign({ key, ctrlKey: false, metaKey: false, altKey: false, targetTag: "BODY",
                                          targetEditable: false }, extra || {});
test("AT2: n opens New analysis outside fields, never with a modifier or while the palette is open", () => {
  assert.deepStrictEqual(M.keyAction(ev("n")), { action: "newAnalysis" });
  for (const t of ["INPUT", "TEXTAREA", "SELECT"]) assert.strictEqual(M.keyAction(ev("n", { targetTag: t })), null);
  assert.strictEqual(M.keyAction(ev("n", { targetEditable: true })), null);
  for (const m of ["ctrlKey", "metaKey", "altKey"]) assert.strictEqual(M.keyAction(ev("n", { [m]: true })), null);
  assert.strictEqual(M.keyAction(ev("n", { paletteOpen: true })), null);
  assert.strictEqual(M.keyAction(ev("N")), null);
});

// ---------------------------------------------------------------- AT3 menu keys
test("AT3: menuKey opens, moves, wraps and closes", () => {
  const K = M.header.menuKey;
  for (const k of ["Enter", " ", "ArrowDown"]) assert.deepStrictEqual(K(k, -1, 4, false), { action: "open", index: 0 }, k);
  assert.deepStrictEqual(K("ArrowUp", -1, 4, false), { action: "open", index: 3 });
  assert.strictEqual(K("x", -1, 4, false), null);
  assert.strictEqual(K("Escape", -1, 4, false), null);
  assert.deepStrictEqual(K("ArrowDown", 0, 4, true), { action: "move", index: 1 });
  assert.deepStrictEqual(K("ArrowDown", 3, 4, true), { action: "move", index: 0 });
  assert.deepStrictEqual(K("ArrowUp", 0, 4, true), { action: "move", index: 3 });
  assert.deepStrictEqual(K("Home", 2, 4, true), { action: "move", index: 0 });
  assert.deepStrictEqual(K("End", 0, 4, true), { action: "move", index: 3 });
  assert.deepStrictEqual(K("Escape", 1, 4, true), { action: "close", focusButton: true });
  assert.deepStrictEqual(K("Tab", 1, 4, true), { action: "close", focusButton: false });
  assert.strictEqual(K("t", 1, 4, true), null);                      // the page-wide theme key keeps working
  assert.deepStrictEqual(K("j", 1, 4, true), { action: "close", focusButton: true });   // any other key closes
  assert.strictEqual(K("Enter", 1, 4, true), null);                  // native activation of the focused item
  assert.strictEqual(K(" ", 1, 4, true), null);
});

test("AT3: page shortcuts other than t are ignored inside the menu", () => {
  assert.strictEqual(M.header.menuOwnsKey("Escape", true), true);
  assert.strictEqual(M.header.menuOwnsKey("j", true), true);
  assert.strictEqual(M.header.menuOwnsKey("t", true), false);
  assert.strictEqual(M.header.menuOwnsKey("j", false), false);
});

// ---------------------------------------------------------------- AT4 badge and the shared promise
test("AT4: badgeState from the /api/start reply: dot shape and words, never colour alone", () => {
  const B = M.header.badgeState;
  assert.deepStrictEqual(B({ status: 200, data: { key_set: true } }), { dot: "filled", sr: "API key set", known: true });
  assert.deepStrictEqual(B({ status: 200, data: { key_set: false } }), { dot: "hollow", sr: "API key not set", known: true });
  for (const r of [{ status: 429, data: { error: "busy" } }, { status: 200, data: {} }, null, { status: 0, data: null }]) {
    assert.deepStrictEqual(B(r), { dot: "hollow", sr: "key status unknown", known: false });
  }
});

test("AT4: startShared joins the splash's call; under --no-splash two concurrent asks make one call", async () => {
  const S = M.header.startShared;
  // with splash.js: always its startInflight (which joins or starts the one shared call)
  let n = 0;
  const p = Promise.resolve({ status: 200, data: { key_set: true } });
  const withSplash = { startInflight: () => { n += 1; return p; } };
  assert.strictEqual(S(withSplash), p);
  assert.strictEqual(n, 1);
  // without it (--no-splash): its own in-flight promise, cleared when settled
  const calls = [];
  let release;
  const noSplash = { api: (m, u) => { calls.push([m, u]); return new Promise((r) => { release = r; }); } };
  M.header.resetShared();
  const a = S(noSplash), b = S(noSplash);
  assert.strictEqual(a, b);
  await new Promise((r) => setImmediate(r));
  assert.deepStrictEqual(calls, [["GET", "/api/start"]]);
  release({ status: 200, data: { key_set: false } });
  assert.deepStrictEqual(await a, { status: 200, data: { key_set: false } });
  S(noSplash);
  await new Promise((r) => setImmediate(r));
  assert.strictEqual(calls.length, 2, "a later ask after the first settled asks again");
  // a failing call resolves, never rejects
  M.header.resetShared();
  const bad = await S({ api: () => Promise.reject(new Error("down")) });
  assert.strictEqual(bad.status, 0);
});

// ---------------------------------------------------------------- AT6 palette and visible words
test("AT6: palette views say Commands, Status and New analysis; command items open #/commands", () => {
  const items = M.paletteItems([{ group: "Core", commands: [{ label: "free update", path: ["free", "update"], excluded: false }] }], {});
  const views = items.filter((i) => i.kind === "view");
  const byId = Object.fromEntries(views.map((v) => [v.id, v]));
  assert.strictEqual(byId["view-commands"].hash, "#/commands");
  assert.strictEqual(byId["view-status"].hash, "#/status");
  assert.strictEqual(byId["view-new"].hash, "#/new");
  assert.ok(!views.some((v) => /Advanced/.test(v.label)));
  assert.ok(!items.some((i) => /Advanced/.test(i.label)), "no Advanced label in the palette");
  const cmd = items.find((i) => i.kind === "command");
  assert.strictEqual(M.paletteHash(cmd), "#/commands/free/update");
});

// every quoted string in the page scripts: no user-visible "Advanced" or "start page" (internal names allowed)
test("AT6: no quoted string in static scripts or index.html says Advanced or start page", () => {
  const ALLOW = new Set(["advanced", "advanced.js", "mll-gui.advanced.closed", "pane-advanced", "expand-advanced",
                         "collapse-advanced", "nav-advanced", "#/advanced"]);
  const bad = [];
  const files = fs.readdirSync(STATIC).filter((f) => f.endsWith(".js") || f === "index.html");
  for (const f of files) {
    const src = fs.readFileSync(path.join(STATIC, f), "utf8").split("\n")
      .filter((l) => !/^\s*\/\//.test(l)).map((l) => l.replace(/\s\/\/ .*$/, "")).join("\n");
    const strings = f === "index.html" ? src.replace(/<!--[\s\S]*?-->/g, "").replace(/<[^>]*>/g, "\n").split("\n")
      .concat((src.match(/(?:title|aria-label|placeholder)="[^"]*"/g) || []))
      : (src.match(/"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'|`(?:[^`\\]|\\.)*`/g) || []);
    for (const s of strings) {
      const t = s.replace(/^["'`]|["'`]$/g, "").trim();
      if (!t || ALLOW.has(t)) continue;
      if (/Advanced|start page/.test(t)) bad.push(f + ": " + t.slice(0, 80));
    }
  }
  assert.deepStrictEqual(bad, []);
});
