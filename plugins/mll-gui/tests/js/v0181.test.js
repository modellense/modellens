// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.18.1 (row C): the pure parts (C6 clamp) and static checks (C7 rail names, C8 splash).
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const path = require("path");
const { M, STATIC } = require("./load.js");
require(path.join(STATIC, "map.js"));

test("C6 clampShift keeps a span inside [lo, hi]", () => {
  const c = M.map.clampShift;
  assert.strictEqual(c(10, 50, 0, 100), 0);
  assert.strictEqual(c(80, 120, 0, 100), -20);
  assert.strictEqual(c(-30, 10, 0, 100), 30);
  assert.strictEqual(c(-30, 200, 0, 100), 30);            // too wide: left-aligned
});

test("C7 the chat rail's Files group is named and the pill has its own strip", () => {
  const js = fs.readFileSync(path.join(STATIC, "tab_chat.js"), "utf8");
  assert.ok(js.includes('"aria-labelledby": "chat-files-label"') && js.includes('id: "chat-files-label"'));
  assert.ok(js.includes('class: "chat-jump-strip"'));
});

test("C8 the splash boot log yields on short screens: classes from splash.js, plain rules scoped under .scene", () => {
  const css = fs.readFileSync(path.join(STATIC, "splash.css"), "utf8");
  assert.ok(css.includes("html.splash .scene .log.short {") && css.includes("html.splash .scene .log.tiny { display: none; }"));
  const js = fs.readFileSync(path.join(STATIC, "splash.js"), "utf8");
  assert.ok(js.includes("for (const c of logSizes(vh)) log.classList.add(c)") && js.includes("SHORT_PX = 720, TINY_PX = 600"));
});
