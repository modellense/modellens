// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// owner (2026-11-29): the Overview tells a strong conflict from a second layer on the path and a weaker other value.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const { M } = require("./load.js");
const K = M.conflictKind;
const f = (field, value, confidence, alt) => ({ field, value, confidence, sources: ["x"], conflicts: alt ? [alt] : [] });

test("the three lines of a Claude endpoint behind Cloudflare", () => {
  assert.strictEqual(K(f("deployment.host", "Anthropic", 0.6, { value: "Cloudflare (proxy)", score: 0.8, sources: ["endpoint:header:cf-ray"] })), "layer");
  assert.strictEqual(K(f("identity.name", "claude-haiku-4-5-20251001", 0.8, { value: "Claude", score: 0.3, sources: ["probe:self_id"] })), "weak");
  assert.strictEqual(K(f("identity.version", "20251001", 0.7, { value: "3.5", score: 0.25, sources: ["probe:self_id"] })), "weak");
});

test("a strong runner-up stays a conflict; no runner-up is nothing", () => {
  assert.strictEqual(K(f("identity.family", "llama", 0.4, { value: "qwen", score: 0.6, sources: ["probe:tokenizer"] })), "conflict");
  assert.strictEqual(K(f("identity.family", "llama", 0.95, { value: "qwen", score: 0.45, sources: ["probe:tokenizer"] })), "weak");
  assert.strictEqual(K(f("identity.family", "llama", 0.9)), null);
  assert.strictEqual(K(f("deployment.host", "OpenAI", 0.5, { value: "Azure", score: 0.8, sources: ["endpoint:header:x-ms-region"] })), "conflict");
});
