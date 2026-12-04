// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.21.3 (core 0.48.1, backlog 196): the automatic keyless check only for the styles that have one
// (openai, anthropic, or no style given); the other styles' Plan goes straight to /api/plan with keyless_check false.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const { M } = require("./load.js");

function fakeDeps() {
  const calls = [];
  const api = async (method, url, body) => {
    calls.push([method, url, body]);
    if (url === "/api/keyless") return { status: 200, data: { check: "CHK", job: "J1", cmdline: "mll probe x --no-key", location: "https://h.example:443/v1" } };
    if (url.startsWith("/api/keyless/")) return { status: 200, data: { state: "done", result: { ok: true } } };
    if (url === "/api/plan") return { status: 200, data: { token: "TOK", warnings: [], plan: {} } };
    return { status: 404, data: {} };
  };
  return { calls, deps: { api, watchJob: async (id) => { calls.push(["WATCH", id]); return { done: true, exit: 0 }; },
                          keylessResult: () => {} } };
}

test("196: keylessStyle is openai, anthropic or no style", () => {
  for (const s of [null, undefined, "", "openai", "anthropic"]) assert.strictEqual(M.advanced.keylessStyle(s), true, String(s));
  for (const s of ["responses", "gemini", "ollama", "tgi", "llamacpp", "other"]) assert.strictEqual(M.advanced.keylessStyle(s), false, s);
});

test("196: New's Plan skips the keyless check for a style without one, and runs it for openai", async () => {
  for (const style of ["responses", "gemini", "ollama", "tgi", "llamacpp"]) {
    const f = { base_url: "https://h.example/v1", model: "m", style, no_key: false };
    assert.strictEqual(M.newAnalysis.needsCheck(f, true), false, style);
    const t = fakeDeps();
    await M.newAnalysis.endpointFlow(f, true, [], t.deps, null);
    assert.deepStrictEqual(t.calls.map((c) => c[1]), ["/api/plan"], style);
    assert.strictEqual(t.calls[0][2].keyless_check, false);
    assert.strictEqual(t.calls[0][2].check, null);
    assert.match(M.newAnalysis.planHint(f, true), /^Plan sends nothing: .* style has no keyless check/);
  }
  const t = fakeDeps();
  await M.newAnalysis.endpointFlow({ base_url: "https://h.example/v1", style: "openai" }, true, [], t.deps, null);
  assert.deepStrictEqual(t.calls.map((c) => c[1]), ["/api/keyless", "J1", "/api/keyless/CHK", "/api/plan"]);
});
