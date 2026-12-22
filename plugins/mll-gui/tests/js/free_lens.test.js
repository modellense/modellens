// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui ("no waiting animation while reading in free models"): the window's lens is drawn as soon as
// `free list` starts, not only after a 25 s long-poll comes back still running; a busy slot keeps the inline lens.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const path = require("path");
const { STATIC } = require("./load.js");
const read = (f) => fs.readFileSync(path.join(STATIC, f), "utf8");

test("free list: the screen lens follows a start that says running, before the long-poll", () => {
  const src = read("free.js");
  const start = src.indexOf('M.slotStart(M, "free-list"');
  const early = src.indexOf('if (s.data && s.data.state === "running" && !quiet) showRunning();');   // quiet: after a row's own check
  const poll = src.indexOf('"/api/analysis/free-list?wait=25"');
  assert.ok(start > 0 && early > start && poll > early, "showRunning() between the start and the poll");
  assert.match(src, /function showRunning\(\) \{[^}]*out\.append\(M\.loading\(null, "free models", \{ screen: true/);
});

test("free list: a busy slot keeps the inline lens, with the waiting text as its label", () => {
  assert.match(read("free.js"), /M\.loading\(msg, "free models", \{ inline: true, label: "waiting: " \+ M\.show\(b, 200\) \+ " is running…" \}\)/);
});

test("watchlist: the same lens from the start of the run, and the inline lens while the slot is busy", () => {
  const src = read("watchlist.js");
  const start = src.indexOf('M.slotStart(M, "watchlist"');
  const early = src.indexOf('if (s.data && s.data.state === "running") showRunning();');
  const poll = src.indexOf('"/api/analysis/watchlist?wait=25"');
  assert.ok(start > 0 && early > start && poll > early, "showRunning() between the start and the poll");
  assert.match(src, /function showRunning\(\) \{[^}]*out\.append\(M\.loading\(null, "the watchlist", \{ screen: true/);
  assert.match(src, /M\.loading\(msg, "the watchlist", \{ inline: true, label: "waiting: "/);
});
