// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.27.0 (plan): the Map side panel: Fit width (button, double-click on the edge),
// Home/End on the edge, auto-fit per tab, wide content in a scroll box with "Open in workspace".
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const path = require("path");
const { M, STATIC } = require("./load.js");
require(path.join(STATIC, "map.js"));
const mp = M.map;

// ---------------------------------------------------------------- AT1 fitWidth and the bounds
test("AT1: inspBounds: min 300, max min(900, 60 % of the map), never below min", () => {
  assert.deepStrictEqual(mp.inspBounds(2000), { min: 300, max: 900 });
  assert.deepStrictEqual(mp.inspBounds(1000), { min: 300, max: 600 });
  assert.deepStrictEqual(mp.inspBounds(400), { min: 300, max: 300 });
  assert.deepStrictEqual(mp.inspBounds(undefined), { min: 300, max: 720 });      // unknown map width: 1200
});

test("AT1 (review M1): overflowOf = the largest scrollWidth − clientWidth of the scroll boxes, tables and pre", () => {
  assert.strictEqual(mp.overflowOf([{ sw: 380, cw: 380 }, { sw: 700, cw: 360 }, { sw: 500, cw: 360 }]), 340);
  assert.strictEqual(mp.overflowOf([{ sw: 300, cw: 360 }]), 0);
  assert.strictEqual(mp.overflowOf([]), 0);
  assert.strictEqual(mp.overflowOf([{ sw: NaN, cw: 1 }, { sw: "x", cw: 2 }]), 0);
});

test("AT1: fitWidth grows by the overflow inside the bounds; no overflow = unchanged", () => {
  assert.strictEqual(mp.fitWidth(380, 0, 1600), 380);
  assert.strictEqual(mp.fitWidth(380, -50, 1600), 380);                 // never shrinks
  assert.strictEqual(mp.fitWidth(380, 220, 1600), 600);
  assert.strictEqual(mp.fitWidth(380, 2000, 1600), 900);
  assert.strictEqual(mp.fitWidth(380, 2000, 1000), 600);
  assert.strictEqual(mp.fitWidth(250, 0, 1600), 300);
  for (const bad of [NaN, undefined, "x"]) assert.strictEqual(mp.fitWidth(380, bad, 1600), 380, String(bad));
});

// ---------------------------------------------------------------- AT2 the toggle
test("AT2: press fits, a second press restores the width before; a resize between forgets it", () => {
  const a = mp.fitToggle(null, 380, 320, 1600);
  assert.deepStrictEqual(a, { width: 700, fit: { prev: 380, at: 700 } });
  const b = mp.fitToggle(a.fit, 700, 0, 1600);
  assert.deepStrictEqual(b, { width: 380, fit: null });
  const c = mp.fitToggle(a.fit, 650, 50, 1600);                         // dragged to 650 after the fit: fit again
  assert.deepStrictEqual(c, { width: 700, fit: { prev: 650, at: 700 } });
  const d = mp.fitToggle(null, 380, 0, 1600);                           // nothing to fit: still a toggle state
  assert.deepStrictEqual(d, { width: 380, fit: { prev: 380, at: 380 } });
});

// ---------------------------------------------------------------- AT3 grip keys
test("AT3: grip keys: ←/→ ±24, Home = min, End = max, others = null", () => {
  assert.strictEqual(mp.gripKey("ArrowLeft", 380, 1600), 404);
  assert.strictEqual(mp.gripKey("ArrowRight", 380, 1600), 356);
  assert.strictEqual(mp.gripKey("ArrowRight", 310, 1600), 300);
  assert.strictEqual(mp.gripKey("Home", 600, 1600), 300);
  assert.strictEqual(mp.gripKey("End", 380, 1600), 900);
  assert.strictEqual(mp.gripKey("End", 380, 1000), 600);
  for (const k of ["Enter", " ", "ArrowUp", "a"]) assert.strictEqual(mp.gripKey(k, 380, 1600), null, k);
});

// ---------------------------------------------------------------- AT4 auto-fit storage
test("AT4: auto-fit on only for the stored \"1\"", () => {
  assert.strictEqual(mp.AUTOFIT_KEY, "mll-gui.map.insp.autofit");
  assert.strictEqual(mp.autofitOn("1"), true);
  for (const v of [null, "", "0", "true", "on", 1, "11"]) assert.strictEqual(mp.autofitOn(v), false, String(v));
});

// ---------------------------------------------------------------- AT5 what still does not fit
test("AT5 (review M2): overflowing = the boxes that still overflow and have no link yet", () => {
  const items = [{ sw: 200, cw: 360, id: "a" }, { sw: 900, cw: 360, id: "b" }, { sw: 901, cw: 360, id: "c", linked: true }, { sw: 361, cw: 360, id: "d" }];
  assert.deepStrictEqual(mp.overflowing(items).map((x) => x.id), ["b", "d"]);
  assert.deepStrictEqual(mp.overflowing([]), []);
});

test("AT5 (review M4): autoFitWidth starts from the person's width, grows once, never from the last tab's", () => {
  assert.strictEqual(mp.autoFitWidth(380, 300, 1600), 680);
  assert.strictEqual(mp.autoFitWidth(380, 0, 1600), 380);               // a narrow tab after a wide one: back to 380
  assert.strictEqual(mp.autoFitWidth(null, 0, 1600), mp.autoFitWidth(undefined, 0, 1600));
});

// ---------------------------------------------------------------- AT6 static
test("AT6: the Fit button, the grip's words and values, the scroll box; the hover highlight kept; no timers", () => {
  const js = fs.readFileSync(path.join(STATIC, "map.js"), "utf8");
  const css = fs.readFileSync(path.join(STATIC, "app.css"), "utf8");
  assert.ok(js.includes('"aria-label": "Fit width"') && js.includes("insp-fit"), "Fit width button with an accessible name");
  assert.ok(js.includes("Drag to resize, double-click to fit"));
  assert.ok(js.includes('"aria-valuemin"') || js.includes("aria-valuemin"));
  assert.ok(js.includes("Open in workspace"));
  assert.ok(/td\.long\s*\{[^}]*max-width:\s*36em/.test(css) && /td\.long\s*>\s*\.cell\s*\{[^}]*max-height:\s*12em/.test(css), "the long-cell box is the 36em × 12em box (review M2)");
  assert.ok(/moved/.test(js.slice(js.indexOf("function bindGrip"), js.indexOf("function bindGrip") + 1500)), "a drag counts only when it moved (review M3)");
  assert.ok(js.includes("function catHover") && css.includes(".cat-hover"));
  assert.ok(!/\bsetTimeout\b|\bsetInterval\b|requestAnimationFrame/.test(js));
});
