// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.21.1 (backlog 189): the unreadable host-details state comes from the server's `unreadable` flag, never from
// the wording of its reason text.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const path = require("path");
const { M, h, STATIC } = require("./load.js");
require(path.join(STATIC, "endpoints.js"));

const REASON = "host details cannot be read right now (the store is busy or damaged); try again";

test("189: the flag decides, the reason text alone does not", () => {
  assert.strictEqual(M.hostLine({ available: false, reason: REASON, unreadable: true }), "host details cannot be read right now");
  assert.strictEqual(M.hostLine({ available: false, reason: REASON }), "host details not fetched");
  assert.strictEqual(M.hostLine({ available: false, reason: "reworded: store busy", unreadable: true }),
                     "host details cannot be read right now");
  const node = M.hostBlock(h, { available: false, reason: REASON, unreadable: true }, { onLookup: () => {} });
  assert.ok(!JSON.stringify(node).includes("host-lookup"));       // no Look up button while unreadable
});
