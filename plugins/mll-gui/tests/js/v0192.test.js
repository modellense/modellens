// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.19.2 (plan, row G, lite): AT1 (G1 the Free view never polls with wait=0), AT5 (G4
// the console's chrome counts its borders), AT6 (G5 a strict list that dropped a value keeps its select and says so).
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const { M } = require("./load.js");

// ---------------------------------------------------------------- AT1 (G1)
test("AT1: the Free view opened while free-list runs asks wait=25 on every GET", async () => {
  const api = M.api, $ = M.$;
  const urls = [];
  const replies = [{ state: "running" }, { state: "running" }, { state: "done", summary: { offers: [] }, as_of: "x", cmdline: "mll free list" }];
  const msg = { textContent: "" };
  M.api = async (method, path) => { urls.push(method + " " + path); return { status: 200, data: replies.shift() }; };
  M.$ = (id) => (id === "free-msg" ? msg : null);   // 0.28.1: only the message line (the list box is not faked)
  try {
    await M.free.load(true);                       // the view opened (peek): no POST, only the long-poll
  } finally { M.api = api; M.$ = $; }
  assert.strictEqual(urls.length, 3);
  for (const u of urls) assert.ok(u.startsWith("GET ") && u.includes("wait=25") && !u.includes("wait=0"), u);
});

// ---------------------------------------------------------------- AT5 (G4)
test("AT5: consoleChrome = the panel's height minus the body's (handle, head and borders)", () => {
  const rect = (h) => ({ getBoundingClientRect: () => ({ height: h }) });
  assert.strictEqual(M.consoleChrome(rect(313), rect(260)), 53);
  assert.strictEqual(M.consoleChrome(rect(0), rect(0)), 0);           // hidden: 0
  assert.strictEqual(M.consoleChrome(null, rect(10)), 0);
});

// ---------------------------------------------------------------- AT6 (G5)
test("AT6: a strict field whose list dropped a value keeps its select and shows the hint", () => {
  const A = M.advanced;
  const f = { name: "provider", widget: "list", source: "providers", strict: true };
  const hint = "a listed name looked like a secret: use the terminal";
  assert.deepStrictEqual(A.listWidget({ lists: { providers: ["acme"], dropped: ["providers"] } }, f),
                         { kind: "select", hint });
  assert.deepStrictEqual(A.listWidget({ lists: { providers: [], dropped: ["providers"] } }, f),
                         { kind: "select", hint });                  // even with nothing left: never free text
  assert.deepStrictEqual(A.listWidget({ lists: { providers: ["acme"], dropped: [] } }, f), { kind: "select", hint: "" });
  assert.deepStrictEqual(A.listWidget({ lists: { providers: [] } }, f), { kind: "text", hint: "" });   // 0.2.4's fallback
  assert.deepStrictEqual(A.listWidget({ lists: { providers: ["acme"], dropped: ["providers"] } }, { ...f, strict: false }),
                         { kind: "text", hint: "" });
});
