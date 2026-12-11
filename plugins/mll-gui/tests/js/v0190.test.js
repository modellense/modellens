// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.19.0: the guided probe's step model and its final values (= the probe form's
// values for the same choices), "Re-probe with prompts…" prefilling the wizard from a profile, and the prompt-set
// editor's model (size counter = the canonical JSON's UTF-8 length, per-field problems, the posted bodies).
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const path = require("path");
const { M, STATIC } = require("./load.js");
require(path.join(STATIC, "contextmenu.js"));

const W = M.wizard, NA = M.newAnalysis, P = M.promptsView;

test("wizard: six steps, each with an explanation and a why line", () => {
  assert.deepStrictEqual(W.STEPS.map((s) => s.id), ["target", "credentials", "depth", "prompts", "review", "plan"]);
  for (const s of W.STEPS) assert.ok(s.title && s.text.length > 20 && s.why.length > 20, s.id);
});

test("wizard: Next stops on a step's problem; jumping ahead lands on the first step with one", () => {
  let s = W.initial();
  let r = W.next(s);
  assert.strictEqual(r.state.step, 0);
  assert.match(r.problem, /endpoint URL/);
  s = Object.assign({}, s, { base_url: "https://user:pw@api.example.test/v1" });
  assert.match(W.next(s).problem, /user info/);
  s = Object.assign({}, s, { base_url: "https://api.example.test/v1" });
  r = W.next(s);
  assert.strictEqual(r.problem, null);
  assert.strictEqual(r.state.step, 1);
  assert.strictEqual(W.back(r.state).step, 0);
  const bad = W.initial({ intensity: "12" });
  const g = W.go(bad, W.stepIndex("review"));
  assert.strictEqual(g.state.step, 0);                      // the target is still missing
  const g2 = W.go(Object.assign({}, bad, { base_url: "openrouter" }), W.stepIndex("review"));
  assert.strictEqual(g2.state.step, W.stepIndex("depth"));
  assert.match(g2.problem, /0-9/);
  const nk = W.initial({ base_url: "x", no_key: true, prompts: "mine" });
  assert.match(W.stepProblem(nk, "prompts"), /needs the key/);
});

test("wizard: its values are the plain form's values for the same choices", () => {
  const plain = { base_url: "https://api.example.test/v1", model: "m-1", no_key: false };
  const s = W.initial(Object.assign({}, plain));
  assert.deepStrictEqual(W.values(s), NA.endpointValues(plain));
  assert.deepStrictEqual(W.values(s), { base_url: "https://api.example.test/v1", model: "m-1" });
  const nk = W.initial({ base_url: "openrouter", no_key: true, auth_header: "bearer", prompts: "mine" });
  assert.deepStrictEqual(W.values(nk), NA.endpointValues({ base_url: "openrouter", no_key: true }));
  const full = W.initial({ base_url: " https://api.example.test/v1 ", model: "m", style: "anthropic", auth_header: "x-api-key",
                           intensity: "3", guardrail_level: "2", no_tokenizer: true, prompts: "mine" });
  const v = W.values(full, "prompts");
  assert.deepStrictEqual(v, { base_url: "https://api.example.test/v1", model: "m", style: "anthropic", auth_header: "x-api-key",
                              intensity: "3", guardrail_level: "2", no_tokenizer: true, prompts: "mine" });
  assert.deepStrictEqual(W.values(full, "prompt_set").prompt_set, "mine");     // the field name from the command tree
  // the plan body is the form's: advanced.planBody(probe, values, acks, keyless_first, check)
  const f = W.formFields(full, "prompts");
  assert.deepStrictEqual(NA.endpointPlanBody(Object.assign({}, f, { keyless_first: true }), ["W3"], "tok"),
                         { path: ["probe"], values: v, acks: ["W3"], keyless_check: true, check: "tok" });
});

test("wizard: the probe field for --prompts comes from the tree (null on an older core)", () => {
  const tree = [{ group: "Core", commands: [{ label: "probe", fields: [{ name: "model", opt: "--model" }, { name: "prompts", opt: "--prompts" }] }] }];
  assert.strictEqual(W.promptsField(tree), "prompts");
  assert.strictEqual(W.promptsField([{ group: "Core", commands: [{ label: "probe", fields: [] }] }]), null);
});

test("wizard: the review says each choice in words", () => {
  const lines = Object.fromEntries(W.reviewLines(W.initial({ base_url: "https://h.test/v1", auth_header: "bearer", intensity: "2",
                                                             guardrail_level: "0", no_tokenizer: true, prompts: "mine" }), true));
  assert.match(lines.Credentials, /key bound to this endpoint's origin.*Authorization: Bearer/);   // 0.40.0 (core 0.60.0)
  assert.match(lines.Intensity, /^2: .*same as 0 for now/);
  assert.match(lines.Guardrails, /level 0/);
  assert.match(lines.Tokenizer, /off/);
  assert.match(lines["Custom prompts"], /mine/);
  const nk = Object.fromEntries(W.reviewLines(W.initial({ base_url: "x", no_key: true }), true));
  assert.match(nk.Credentials, /anonymous only: no credential is sent/);
  assert.match(W.intensityText(7), /same as 0 for now/);   // 0.39.1: the ladder's texts, from intensity.js only
});

const PROFILE = { model_id: "0123456789ab", kind: "endpoint", location: "https://api.example.test/v1", model_hint: "m-1", api_style: "openai",
                  fields: [{ field: "deployment.auth_header_used", value: "bearer" }, { field: "guardrails.level", value: 2 },
                           { field: "custom.mine.q1", value: { set: "mine", set_sha256: "ab", prompt_sha256: "cd", status: "ok", answer: "x" } }] };

test("re-probe with prompts: the profile fills the wizard at the prompt step", () => {
  const pre = W.prefillFromProfile(PROFILE);
  assert.strictEqual(pre.step, W.stepIndex("prompts"));
  assert.deepStrictEqual([pre.base_url, pre.model, pre.style, pre.auth_header, pre.guardrail_level, pre.prompts, pre.from],
                         ["https://api.example.test/v1", "m-1", "openai", "bearer", "2", "mine", "0123456789ab"]);
  const odd = W.prefillFromProfile({ location: "u", fields: [{ field: "deployment.auth_header_used", value: "none" }, { field: "guardrails.level", value: 7 }] });
  assert.strictEqual(odd.auth_header, "");
  assert.strictEqual(odd.guardrail_level, "");
  assert.deepStrictEqual(W.values(pre, "prompts"), { base_url: "https://api.example.test/v1", model: "m-1", style: "openai",
                                                     auth_header: "bearer", guardrail_level: "2", prompts: "mine" });
});

test("re-probe with prompts: the menu item (endpoints only) reads the profile and opens New → Guided with it", async () => {
  const saved = M.api;
  const calls = [];
  M.api = async (method, p) => { calls.push([method, p]); return p === "/api/model/" + PROFILE.model_id ? { status: 200, data: PROFILE } : { status: 404, data: {} }; };
  try {
    const items = M.ctxMenu.modelItems({ model_id: PROFILE.model_id, kind: "endpoint", location: PROFILE.location }, { ctx: {}, sel: null, modify: false });
    assert.deepStrictEqual(items.guided.map((x) => x.label), ["Probe with prompts…"]);
    assert.deepStrictEqual(items.forms.map((x) => x.cmd), ["show", "probe", "drift", "evaluate"]);   // the plan-first items unchanged
    const pre = await items.guided[0].run();
    assert.deepStrictEqual(calls, [["GET", "/api/model/" + PROFILE.model_id]]);
    assert.strictEqual(NA.guidedState().pending, pre);
    assert.strictEqual(pre.prompts, "mine");
    const file = M.ctxMenu.modelItems({ model_id: "aaaaaaaaaaaa", kind: "file", location: "/m" }, { ctx: {}, sel: null, modify: false });
    assert.deepStrictEqual(file.guided, []);
  } finally { M.api = saved; }
});

test("routes: #/prompts and #/new are views and safe links; the palette lists Prompt sets", () => {
  assert.deepStrictEqual(M.parseHash("#/prompts"), { view: "prompts" });
  assert.strictEqual(M.parseHash("#/prompts/x").view, "error");
  assert.ok(M.okHref("#/prompts") && M.okHref("#/new") && !M.okHref("#/prompts/x"));
});

test("editor: the size counter is the canonical JSON's UTF-8 length (= the server's)", () => {
  const ed = { name: "x", existing: false, description: "", rows: [{ id: "p1", prompt: "é\n\"x\"", max_tokens: "", note: "" }], masked: 0 };
  assert.deepStrictEqual(P.canonicalDoc(ed), { version: 1, description: null, probes: [{ id: "p1", prompt: "é\n\"x\"", max_tokens: 256, note: null }] });
  assert.strictEqual(P.setBytes(ed), 105);                    // promptflows.canonical_bytes of the same set (tests/test_v0190.py)
  assert.strictEqual(P.setBytes(ed), Buffer.byteLength(JSON.stringify(P.canonicalDoc(ed)), "utf8"));
  assert.deepStrictEqual(P.sizeText(105), { text: "105 / 32768 bytes", over: false });
  const big = { name: "x", existing: false, description: "", masked: 0,
                rows: Array.from({ length: 9 }, (_, i) => ({ id: "p" + i, prompt: "é".repeat(2000), max_tokens: "1", note: "" })) };
  const n = P.setBytes(big);
  assert.ok(n > 32768);
  assert.ok(P.sizeText(n).over && /over the limit/.test(P.sizeText(n).text));
  assert.ok(P.localProblems(big).some((p) => p.path === "probes" && /larger than 32768/.test(p.problem)));
});

test("editor: rows, problems per field, and the posted bodies", () => {
  let ed = P.blankEditor();
  assert.deepStrictEqual(ed.rows.map((r) => r.id), ["p1"]);
  ed = P.addRow(P.addRow(ed));
  assert.deepStrictEqual(ed.rows.map((r) => r.id), ["p1", "p2", "p3"]);
  ed = P.removeRow(ed, 1);
  assert.deepStrictEqual(P.addRow(ed).rows.map((r) => r.id), ["p1", "p3", "p4"]);
  ed = Object.assign(ed, { name: "abcd12", description: "d".repeat(201) });
  ed.rows[0] = { id: "Bad", prompt: " ", max_tokens: "2000", note: "" };
  ed.rows[1] = { id: "p3", prompt: "x".repeat(4001), max_tokens: "", note: "n".repeat(201) };
  const probs = P.localProblems(ed).map((p) => p.path + ": " + p.problem);
  assert.deepStrictEqual(probs, ["name: a set name of 4-12 hex characters only would read as a model ID", "description: longer than 200 characters",
                                 "probes[0].id: 1-40 of a-z, 0-9, _ and -", "probes[0].prompt: empty", "probes[0].max_tokens: a whole number 1-1024",
                                 "probes[1].prompt: longer than 4000 characters", "probes[1].note: longer than 200 characters"]);
  assert.strictEqual(P.chars("😀".repeat(4000)), 4000);       // characters as the core counts them (code points)
  assert.deepStrictEqual(P.fieldKey("probes[3].prompt"), { row: 3, field: "prompt" });
  assert.deepStrictEqual(P.fieldKey("name"), { row: null, field: "name" });
  const ok = { name: "mine", existing: false, description: "", masked: 0, rows: [{ id: "a", prompt: "Hi?", max_tokens: "12", note: "n" }] };
  assert.deepStrictEqual(P.localProblems(ok), []);
  assert.deepStrictEqual(P.saveBody(ok), { name: "mine", replace: false,
                                          doc: { description: null, probes: [{ id: "a", prompt: "Hi?", max_tokens: 12, note: "n" }] } });
  assert.deepStrictEqual(P.saveBody(Object.assign({}, ok, { existing: true }), "mine"),
                         { name: "mine", replace: true, typed: "mine", doc: { description: null, probes: [{ id: "a", prompt: "Hi?", max_tokens: 12, note: "n" }] } });
  assert.deepStrictEqual(P.removeBody("mine", "mine"), { name: "mine", typed: "mine" });
});

test("editor: a masked prompt from the server stays hidden and blocks Save until retyped", () => {
  const ed = P.editorFrom({ name: "mine", description: null, masked: 1,
                            probes: [{ id: "a", prompt: "Hi", max_tokens: 16, note: null }, { id: "b", prompt: null, masked: true, max_tokens: 16, note: null }] });
  assert.strictEqual(ed.existing, true);
  assert.strictEqual(ed.rows[1].prompt, "");
  assert.deepStrictEqual(P.localProblems(ed).map((p) => p.path), ["probes[1].prompt"]);
  assert.match(P.localProblems(ed)[0].problem, /hidden/);
});

test("wizard: the step view never hands a null to the DOM's append (it would print \"null\"; CON's browser look)", () => {
  const src = require("fs").readFileSync(require("path").join(STATIC, "wizard.js"), "utf8");
  const i = src.indexOf("M.clear(wz.box).append(");
  assert.ok(i > 0 && src.slice(i, i + 40).includes("append(...["));
  assert.ok(src.includes("].filter((x) => x !== null && x !== undefined));"));
});
