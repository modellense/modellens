// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.6.0 (6): the command palette (filter, keys,
// run), the collapsible side panes and the console height on small windows.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const path = require("path");
const { M, h, STATIC } = require("./load.js");
require(path.join(STATIC, "palette.js"));

function store(init, broken) {
  const data = new Map(Object.entries(init || {}));
  const writes = [];
  return { data, writes, getItem: (k) => { if (broken) throw new Error("no"); return data.has(k) ? data.get(k) : null; },
           setItem: (k, v) => { if (broken) throw new Error("no"); writes.push(k); data.set(k, String(v)); } };
}
const cmd = (label, extra) => Object.assign({ label, path: label.split(" "), fields: [], route: "run", help: "" }, extra || {});
const GROUPS = [
  { group: "Core", commands: ["diff", "free check", "free list", "free show", "free status", "free update", "probe",
                              "provider link", "provider list", "provider rename", "refdata update", "shell"]
      .map((l) => cmd(l, l === "shell" ? { excluded: "interactive" } : {})) },
  { group: "mll-gui 0.6.0", commands: [cmd("gui", { excluded: "the GUI itself" })] },
  { group: "mll-cost 0.1.2", commands: [cmd("cost init"), cmd("cost prices")] },
];
const ev = (key, extra) => Object.assign({ key, ctrlKey: false, metaKey: false, altKey: false, targetTag: "BODY",
                                          targetEditable: false }, extra || {});

// ---------------------------------------------------------------- AT1: items and filter
test("AT1: empty query = views, actions, then commands in tree order", () => {
  const items = M.paletteItems(GROUPS, {});
  const shown = M.paletteFilter(items, "");
  const kinds = shown.map((i) => i.kind);
  const firstAction = kinds.indexOf("action"), firstCmd = kinds.indexOf("command");
  assert.deepStrictEqual(kinds.slice(0, 15), Array(15).fill("view"));   // 0.37.0: + Probe all   // 0.29.0: + Monitor, Monitor: Drift & triage   // 0.25.0: Models, Map, List   // 0.10.0: Special, Watchlist; Map view, In catalogue tab; 0.15.0: Endpoints; 0.19.0: Prompt sets; 0.23.0: New analysis, Status, Commands
  assert.deepStrictEqual(shown.slice(0, 16).map((i) => i.label), ["Models", "Map", "List", "Discover", "Discover: Endpoints",
                                                                 "Discover: Free", "Discover: Watchlist", "Discover: Unreadable models", "Monitor", "Monitor: Drift & triage", "Special models in the catalogue", "Prompt sets", "New analysis", "Probe all", "Status", "Commands"]);   // 0.24.0: Discover
  assert.ok(firstAction === 16 && firstCmd > firstAction);
  assert.ok(kinds.slice(firstCmd).every((k) => k === "command"));
  const cmds = shown.filter((i) => i.kind === "command").map((i) => i.label);
  assert.deepStrictEqual(cmds, GROUPS.flatMap((g) => g.commands.map((c) => c.label)));
  assert.strictEqual(shown.find((i) => i.label === "free update").hint, "Core");
  // the expand/collapse actions name their tree
  const labels = items.filter((i) => i.kind === "action").map((i) => i.label).join(" | ");
  assert.match(labels, /catalogue groups/);
  assert.match(labels, /Commands tree/);              // 0.23.0: was "Advanced command tree"
});

test("AT1: 'fr up' puts free update first; 'prov' lists the provider group", () => {
  const items = M.paletteItems(GROUPS, {});
  const a = M.paletteFilter(items, "fr up");
  assert.strictEqual(a[0].label, "free update");
  assert.ok(!a.some((i) => i.label === "Discover: Free"));          // every word must prefix-match a word
  assert.ok(!a.some((i) => i.label === "refdata update"));
  assert.strictEqual(M.paletteFilter(items, "FR UP")[0].label, "free update");   // case-insensitive
  const p = M.paletteFilter(items, "prov").map((i) => i.label);
  assert.deepStrictEqual(p, ["provider link", "provider list", "provider rename"]);
  assert.deepStrictEqual(M.paletteFilter(items, "zzz"), []);
  // ranked by first-match position, then label: "update" matches word 0 of nothing, word 1 of both
  assert.deepStrictEqual(M.paletteFilter(items, "update").map((i) => i.label), ["free update", "refdata update"]);
});

test("AT1: excluded commands are present and unselectable", () => {
  const items = M.paletteItems(GROUPS, {});
  const shell = M.paletteFilter(items, "shell");
  assert.strictEqual(shell.length, 1);
  assert.strictEqual(shell[0].disabled, true);
  assert.strictEqual(shell[0].reason, "interactive");
  assert.strictEqual(M.paletteStep(shell, -1, 1), -1);            // no cursor lands on it
  const gui = M.paletteFilter(items, "gui");
  assert.ok(gui.some((i) => i.label === "gui" && i.disabled));
  assert.strictEqual(M.paletteRun(shell[0], { hash: () => "", setHash: () => assert.fail("ran"), rerender: () => assert.fail("ran"), actions: {} }), null);
  // a step skips disabled items
  const mixed = [{ label: "a" }, { label: "b", disabled: true }, { label: "c" }];
  assert.strictEqual(M.paletteStep(mixed, 0, 1), 2);
  assert.strictEqual(M.paletteStep(mixed, 2, -1), 0);
  assert.strictEqual(M.paletteStep(mixed, 2, 1), 2);
});

test("AT1: at most 50 shown; the theme action is disabled while a confirm is pending", () => {
  const many = [{ group: "Core", commands: Array.from({ length: 80 }, (_, i) => cmd("cmd" + String(i).padStart(2, "0"))) }];
  const items = M.paletteItems(many, {});
  assert.strictEqual(M.paletteFilter(items, "").length, 50);
  assert.strictEqual(M.paletteFilter(items, "cmd").length, 50);
  assert.strictEqual(M.paletteFilter(items, "cmd")[0].label, "cmd00");
  const theme = (o) => M.paletteItems(GROUPS, o).find((i) => i.id === "theme");
  assert.ok(!theme({}).disabled);
  assert.strictEqual(theme({ confirmOpen: true }).disabled, true);
});

// ---------------------------------------------------------------- AT2: keys
test("AT2: mod+K opens the palette (also in a field and while open); p only outside fields", () => {
  const mk = (extra) => ev("k", Object.assign({ metaKey: true, mod: true }, extra || {}));
  assert.deepStrictEqual(M.keyAction(mk()), { action: "palette" });
  assert.deepStrictEqual(M.keyAction(ev("K", { metaKey: true, mod: true })), { action: "palette" });
  assert.deepStrictEqual(M.keyAction(mk({ targetTag: "INPUT" })), { action: "palette" });
  assert.deepStrictEqual(M.keyAction(mk({ paletteOpen: true, targetTag: "INPUT" })), { action: "palette" });
  assert.deepStrictEqual(M.keyAction(ev("p")), { action: "palette" });
  for (const t of ["INPUT", "TEXTAREA", "SELECT"]) assert.strictEqual(M.keyAction(ev("p", { targetTag: t })), null);
  assert.strictEqual(M.keyAction(ev("p", { targetEditable: true })), null);
  // Ctrl-K on macOS (mod = Cmd) stays the native key
  assert.strictEqual(M.keyAction(ev("k", { ctrlKey: true, mod: false })), null);
  assert.strictEqual(M.keyAction(ev("k", { metaKey: true, altKey: true, mod: false })), null);
  for (const m of ["ctrlKey", "metaKey", "altKey"]) assert.strictEqual(M.keyAction(ev("p", { [m]: true })), null);
});

test("AT2: while the palette is open, Esc closes it and the global keys are inert", () => {
  const o = { paletteOpen: true };
  assert.deepStrictEqual(M.keyAction(ev("Escape", o)), { action: "closePalette" });
  assert.deepStrictEqual(M.keyAction(ev("Escape", Object.assign({ targetTag: "INPUT" }, o))), { action: "closePalette" });
  for (const k of ["[", "p", "t", "/", "j", "k", "c", "1"]) {
    assert.strictEqual(M.keyAction(ev(k, o)), null, k);
    assert.strictEqual(M.keyAction(ev(k, Object.assign({ targetTag: "INPUT" }, o))), null, k);
  }
});

test("AT2: fromEvent computes mod per platform and passes paletteOpen", () => {
  const e = (o) => Object.assign({ key: "k", ctrlKey: false, metaKey: false, altKey: false, target: { tagName: "INPUT" } }, o);
  assert.strictEqual(M.fromEvent(e({ metaKey: true }), null, { platform: "MacIntel" }).mod, true);
  assert.strictEqual(M.fromEvent(e({ ctrlKey: true }), null, { platform: "MacIntel" }).mod, false);
  assert.strictEqual(M.fromEvent(e({ ctrlKey: true }), null, { platform: "Linux x86_64" }).mod, true);
  assert.strictEqual(M.fromEvent(e({ metaKey: true }), null, { platform: "Win32" }).mod, false);
  assert.strictEqual(M.fromEvent(e({ ctrlKey: true, metaKey: true }), null, { platform: "Win32" }).mod, false);
  assert.strictEqual(M.fromEvent(e({ ctrlKey: true, altKey: true }), null, { platform: "Win32" }).mod, false);
  assert.strictEqual(M.fromEvent(e({}), null, { paletteOpen: true }).paletteOpen, true);
  assert.strictEqual(M.fromEvent(e({}), null, { platform: "Win32" }).paletteOpen, false);
  assert.deepStrictEqual(M.keyAction(M.fromEvent(e({ metaKey: true }), null, { platform: "MacIntel" })), { action: "palette" });
  assert.strictEqual(M.keyAction(M.fromEvent(e({ ctrlKey: true }), null, { platform: "MacIntel" })), null);
});

// ---------------------------------------------------------------- AT3: run
function env(hash) {
  const calls = { setHash: [], rerender: 0, actions: {} };
  const e = { hash: () => hash, setHash: (x) => { calls.setHash.push(x); hash = x; }, rerender: () => { calls.rerender++; },
              actions: { console: () => { calls.actions.console = (calls.actions.console || 0) + 1; } } };
  return { e, calls };
}

test("AT3: Enter on free update sets #/commands/free/update (a valid deep link) and fetches nothing", () => {
  const realFetch = globalThis.fetch;
  let fetched = 0;
  globalThis.fetch = () => { fetched++; return Promise.reject(new Error("no")); };
  try {
    const st = M.paletteNewState();
    const opener = { focused: 0, focus() { this.focused++; } };
    M.paletteOpenState(st, opener, M.paletteItems(GROUPS, {}));
    assert.strictEqual(st.open, true);
    M.paletteSetQuery(st, "fr up");
    const { e, calls } = env("#/");
    assert.strictEqual(M.paletteKey(st, "Enter", e), true);
    assert.deepStrictEqual(calls.setHash, ["#/commands/free/update"]);          // 0.23.0: was #/advanced/…
    assert.deepStrictEqual(M.parseHash(calls.setHash[0]), { view: "commands", path: ["free", "update"] });
    assert.strictEqual(fetched, 0);
    assert.strictEqual(st.open, false);
    assert.strictEqual(opener.focused, 1);                        // focus back to the element that opened it
  } finally { globalThis.fetch = realFetch; }
});

test("AT3: Enter on the command already shown re-renders without changing the hash", () => {
  const st = M.paletteNewState();
  M.paletteOpenState(st, null, M.paletteItems(GROUPS, {}));
  M.paletteSetQuery(st, "free update");
  const { e, calls } = env("#/commands/free/update");
  M.paletteKey(st, "Enter", e);
  assert.deepStrictEqual(calls.setHash, []);
  assert.strictEqual(calls.rerender, 1);
});

test("AT3: an action runs its handler once; arrows move over selectable items; Esc-close returns focus", () => {
  const st = M.paletteNewState();
  const opener = { focused: 0, focus() { this.focused++; } };
  M.paletteOpenState(st, opener, M.paletteItems(GROUPS, {}));
  M.paletteSetQuery(st, "toggle console");
  const { e, calls } = env("#/");
  assert.strictEqual(st.shown[st.cursor].id, "console");
  M.paletteKey(st, "Enter", e);
  assert.strictEqual(calls.actions.console, 1);
  assert.strictEqual(opener.focused, 1);
  M.paletteOpenState(st, opener, M.paletteItems(GROUPS, {}));
  M.paletteSetQuery(st, "free");
  const c0 = st.cursor;
  assert.strictEqual(M.paletteKey(st, "ArrowDown", e), true);
  assert.strictEqual(st.cursor, c0 + 1);
  assert.strictEqual(M.paletteKey(st, "ArrowUp", e), true);
  assert.strictEqual(st.cursor, c0);
  assert.strictEqual(M.paletteKey(st, "x", e), false);
  M.paletteCloseState(st);
  assert.strictEqual(st.open, false);
  assert.strictEqual(opener.focused, 2);
});

test("AT3: the dialog and its list are built with el()/h only (no HTML, no createElement in palette.js)", () => {
  const js = fs.readFileSync(path.join(STATIC, "palette.js"), "utf8");
  for (const w of ["createElement", "innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"]) assert.ok(!js.includes(w), w);
  assert.ok(/\bel\(/.test(js));
  const st = M.paletteNewState();
  M.paletteOpenState(st, null, M.paletteItems(GROUPS, {}));
  const d = M.renderPaletteDialog(h);
  assert.strictEqual(d.props.role, "dialog");
  assert.strictEqual(d.props["aria-modal"], "true");
  const flat = [];
  (function walk(n) { if (n && typeof n === "object") { flat.push(n); (n.kids || []).forEach(walk); } })(d);
  const input = flat.find((n) => n.tag === "input");
  assert.strictEqual(input.props.role, "combobox");
  assert.strictEqual(input.props["aria-controls"], "palette-list");
  assert.ok(flat.some((n) => n.props && n.props.role === "listbox" && n.props.id === "palette-list"));
  const rows = M.renderPaletteList(h, st.shown, st.cursor);
  assert.ok(rows.every((r) => r.props.role === "option"));
  assert.strictEqual(rows[st.cursor].props["aria-selected"], "true");
  const ex = M.renderPaletteList(h, M.paletteFilter(st.items, "shell"), -1);
  assert.strictEqual(ex[0].props["aria-disabled"], "true");
});

// ---------------------------------------------------------------- AT4: panes
test("AT4: toggling each pane flips aria-expanded and the stored list; storage round-trips", () => {
  const s = store();
  assert.strictEqual(M.PANES_KEY, "mll-gui.panes.closed");
  const set = M.loadPanes(s);
  assert.strictEqual(set.size, 0);
  assert.strictEqual(M.paneAttrs("catalogue", set.has("catalogue"))["aria-expanded"], "true");
  assert.strictEqual(M.togglePane(set, "catalogue", s), true);   // now closed
  assert.strictEqual(M.paneAttrs("catalogue", set.has("catalogue"))["aria-expanded"], "false");
  assert.deepStrictEqual(JSON.parse(s.data.get(M.PANES_KEY)), ["catalogue"]);
  M.togglePane(set, "advanced", s);
  assert.deepStrictEqual(JSON.parse(s.data.get(M.PANES_KEY)).sort(), ["advanced", "catalogue"]);
  assert.deepStrictEqual(Array.from(M.loadPanes(s)).sort(), ["advanced", "catalogue"]);
  assert.strictEqual(M.togglePane(set, "catalogue", s), false);  // open again
  assert.deepStrictEqual(Array.from(M.loadPanes(s)), ["advanced"]);
  assert.ok(s.writes.every((k) => k === M.PANES_KEY));            // nothing else written (selection, search untouched)
  for (const n of ["catalogue", "advanced"]) {
    const a = M.paneAttrs(n, false);
    assert.ok(a["aria-controls"] && a["aria-label"]);
  }
});

test("AT4: unreadable or unknown stored values = all open", () => {
  for (const raw of ["x", "{}", "\"catalogue\"", "[\"catalogue\",\"other\"]", "[1]", "null"]) {
    assert.strictEqual(M.loadPanes(store({ [M.PANES_KEY]: raw })).size, 0, raw);
  }
  assert.strictEqual(M.loadPanes(store({}, true)).size, 0);
  assert.strictEqual(M.loadPanes(null).size, 0);
  const s = store({}, true);
  const set = new Set();
  M.togglePane(set, "catalogue", s);                              // a storage that cannot be written: state still flips
  assert.ok(set.has("catalogue"));
});

test("AT4: [ maps to the current view's pane and is ignored in fields", () => {
  assert.deepStrictEqual(M.keyAction(ev("[")), { action: "pane" });
  for (const t of ["INPUT", "TEXTAREA", "SELECT"]) assert.strictEqual(M.keyAction(ev("[", { targetTag: t })), null);
  assert.strictEqual(M.keyAction(ev("[", { targetEditable: true })), null);
  assert.strictEqual(M.paneForView("commands"), "advanced");        // 0.23.0: the router says commands
  assert.strictEqual(M.paneForView(M.parseHash("#/commands/drift").view), "advanced");
  for (const v of ["home", "model", "compare", "free", "error", "resolve", "redirect", "map", "list"]) assert.strictEqual(M.paneForView(v), "catalogue", v);
  assert.strictEqual(M.paneForView("status"), null);               // 0.25.0: no catalogue pane off Models
});

// ---------------------------------------------------------------- AT6: console height
test("AT6: clampHeight with a header leaves 200 px to the page; never below 120; two-argument calls unchanged", () => {
  assert.ok(M.clampHeight(1000, 600, 60) <= 340);
  assert.strictEqual(M.clampHeight(1000, 600, 60), 340);
  assert.strictEqual(M.clampHeight(200, 600, 60), 200);
  assert.strictEqual(M.clampHeight(1000, 300, 60), 120);          // never below MIN_HEIGHT
  assert.strictEqual(M.clampHeight(10, 600, 60), 120);
  assert.strictEqual(M.clampHeight(5000, 1000, 60), 740);         // min(800, 1000 − 60 − 200)
  assert.strictEqual(M.clampHeight(5000, 2000, 60), 1600);        // 80 % is the smaller cap
  assert.strictEqual(M.clampHeight(900, 1000), 800);              // 0.5.0's rule
  assert.strictEqual(M.clampHeight(50, 1000), 120);
  const s = store();
  M.saveHeight(s, 500, 500);
  assert.strictEqual(M.loadHeight(s, 500), 400);
  assert.strictEqual(M.bodyHeight(5000, 60, 1000), 740);
  assert.strictEqual(M.bodyHeight(5000, 60, 1000, 60), 680);      // panel 740 − 60 of chrome
});

test("AT6: a resize re-clamps without rewriting storage; a larger window restores the stored height", () => {
  const s = store();
  M.saveHeight(s, 400, 1000, 60);
  assert.strictEqual(s.data.get(M.CONSOLE_HEIGHT_KEY), "400");
  const n = s.writes.length;
  assert.strictEqual(M.loadHeight(s, 600, 60), 340);              // small window
  assert.strictEqual(M.loadHeight(s, 1000, 60), 400);             // grown back
  assert.strictEqual(s.writes.length, n);
  assert.strictEqual(s.data.get(M.CONSOLE_HEIGHT_KEY), "400");
});
