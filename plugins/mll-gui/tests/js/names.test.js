// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.12.0 (work review v0.40.0 B1): every page script, loaded in index.html's order, assigns each MLL name once.
// A second script that writes a name the first one already set (with another value) silently replaces it: shell.js's
// `confirmPending` once replaced keys.js's, and the palette then confirmed a waiting plan just by opening.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const path = require("path");

const STATIC = path.join(__dirname, "..", "..", "mll_gui", "static");
const order = Array.from(fs.readFileSync(path.join(STATIC, "index.html"), "utf8").matchAll(/<script src="\/([\w.-]+\.js)"/g), (m) => m[1]);

test("index.html loads every script, and each MLL name is assigned by one script only", () => {
  assert.ok(order.length >= 28 && order.includes("shell.js") && order.includes("keys.js") && order.includes("palette.js"));
  const owner = new Map(), clashes = [];
  let current = null;
  globalThis.MLL = new Proxy({}, {
    set(t, k, v) {
      if (Object.prototype.hasOwnProperty.call(t, k) && t[k] !== v && owner.get(k) !== current) clashes.push(String(k) + ": " + owner.get(k) + " then " + current);
      if (!owner.has(k)) owner.set(k, current);
      t[k] = v;
      return true;
    },
  });
  for (const f of order) {
    current = f;
    if (f === "workspace.js") {                 // the page's boot script names `window` and waits for DOMContentLoaded
      globalThis.window = globalThis;
      globalThis.document = { addEventListener() {}, querySelectorAll: () => [], getElementById: () => null };
    }
    require(path.join(STATIC, f));
  }
  assert.deepStrictEqual(clashes, []);
  assert.strictEqual(globalThis.MLL.confirmPending.name, "confirmPending");     // keys.js's: is a confirm button showing?
});
