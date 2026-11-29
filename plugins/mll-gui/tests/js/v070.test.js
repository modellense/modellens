// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.7.0 (plan mll-gui v0.7.0): AT1 the New form's probe bodies, AT3 the list body, AT4 the
// History rows, AT5 the shell's recall and secrets, AT6 the shell's routes and Confirm, AT7 monograms.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const { M, h } = require("./load.js");

const PROBE = { path: ["probe"], label: "probe" };

// ---------------------------------------------------------------- AT1 Endpoint = Advanced's probe flow
test("AT1: the New endpoint plan body equals Advanced's for the same inputs (keyless check on, token given)", () => {
  const f = { base_url: "https://api.example.com/v1", model: "m", no_key: false, keyless_first: true };
  const body = M.newAnalysis.endpointPlanBody(f, ["W3"], "CHECKTOKEN");
  const golden = { path: ["probe"], values: { base_url: "https://api.example.com/v1", model: "m" }, acks: ["W3"],
                   keyless_check: true, check: "CHECKTOKEN" };
  assert.deepStrictEqual(body, golden);
  // Advanced's doPlan: planBody(c, collect(c), ticks, keyless box, state.check) for the same form values
  assert.deepStrictEqual(M.advanced.planBody(PROBE, { base_url: "https://api.example.com/v1", model: "m" }, ["W3"], true, "CHECKTOKEN"), golden);
});

test("AT1: key-less and unticked cases, and the keyless check's body", () => {
  const f = { base_url: "ollama", model: "", no_key: true, keyless_first: true };
  const golden = { path: ["probe"], values: { base_url: "ollama", no_key: true }, acks: [], keyless_check: true, check: null };
  assert.deepStrictEqual(M.newAnalysis.endpointPlanBody(f, [], null), golden);
  assert.deepStrictEqual(M.advanced.planBody(PROBE, { base_url: "ollama", no_key: true }, [], true, null), golden);
  const off = M.newAnalysis.endpointPlanBody({ base_url: "https://h.example/v1", keyless_first: false }, [], null);
  assert.deepStrictEqual(off, { path: ["probe"], values: { base_url: "https://h.example/v1" }, acks: [], keyless_check: false, check: null });
  assert.deepStrictEqual(M.newAnalysis.keylessBody({ base_url: "https://h.example/v1", model: "m" }),
                         { values: { base_url: "https://h.example/v1", model: "m" } });
  // other commands' bodies carry no keyless fields (Advanced unchanged)
  assert.deepStrictEqual(M.advanced.planBody({ path: ["drift"], label: "drift" }, { pid: "x" }, []), { path: ["drift"], values: { pid: "x" }, acks: [] });
});

test("AT2: the local body is scan PATH", () => {
  assert.deepStrictEqual(M.newAnalysis.localBody({ path: "/m" }), { path: ["scan"], values: { path: "/m" } });
});

// ---------------------------------------------------------------- AT3 the list body
test("AT3: the list body: targets_text, no keyless fields, parallel/host_interval as text; > 60 KiB refused in the page", () => {
  const b = M.newAnalysis.listPlanBody({ targets_text: "http://127.0.0.1:9/v1 m\n", no_key: true, parallel: 2, host_interval: "0.5" }, []);
  assert.deepStrictEqual(b, { path: ["probe"], values: { no_key: true, parallel: "2", host_interval: "0.5" },
                              targets_text: "http://127.0.0.1:9/v1 m\n", acks: [] });
  assert.ok(!("keyless_check" in b) && !("check" in b) && !("targets" in b.values));
  assert.strictEqual(M.newAnalysis.listProblem("http://127.0.0.1:9/v1 m"), null);
  assert.match(M.newAnalysis.listProblem("   \n"), /paste or import/);
  assert.match(M.newAnalysis.listProblem("é".repeat(31 * 1024)), /at most 61440/);         // 2 bytes each in UTF-8
  assert.strictEqual(M.newAnalysis.targetsBytes("é"), 2);
});

// ---------------------------------------------------------------- AT4 History
function run(H, method, path, body, status, data, ms) { return M.historyFromApi(H, method, path, body, { status, data }, ms || 10); }

test("AT4: rows for run, plan, confirm, refusal, stop, with counts and filters", () => {
  const H = M.newHistory();
  run(H, "POST", "/api/run", { path: ["list"] }, 200, { job: "J1", cmdline: "mll list" });
  run(H, "GET", "/api/jobs/J1?since=0&wait=25", undefined, 200, { done: true, exit: 0, duration: 1.5, stopped: false });
  run(H, "POST", "/api/plan", { path: ["drift"] }, 200, { token: "t", cmdline: "mll drift --all" }, 250);
  run(H, "POST", "/api/confirm", { token: "t" }, 200, { job: "J2", cmdline: "mll drift --all" });
  run(H, "POST", "/api/jobs/J2/stop", {}, 200, { stopping: true });
  run(H, "GET", "/api/jobs/J2?since=3&wait=25", undefined, 200, { done: true, exit: 130, duration: 4, stopped: true });
  run(H, "POST", "/api/run", { path: ["show"] }, 403, { error: "`show` o: writing files from the GUI is not offered" });
  run(H, "POST", "/api/run", { path: ["scan"] }, 200, { job: "J3", cmdline: "mll scan -- /m" });
  run(H, "GET", "/api/jobs/J3?since=0&wait=25", undefined, 200, { done: false, lines: [] });
  run(H, "POST", "/api/plan", { path: ["probe"] }, 409, { error: "tick each warning", warnings: [{ id: "W3", text: "x" }], plan: {} });
  run(H, "GET", "/api/status", undefined, 200, { run: null, analysis: null });     // reads add nothing
  assert.deepStrictEqual(H.rows.map((r) => [r.route, r.outcome]),
    [["plan", "warnings"], ["run", "running"], ["run", "refused"], ["confirm", "stopped"], ["plan", "planned"], ["run", "ok"]]);
  const ok = H.rows.find((r) => r.jobId === "J1");
  assert.strictEqual(ok.exit, 0);
  assert.strictEqual(ok.duration, 1.5);
  assert.strictEqual(H.rows.find((r) => r.route === "plan" && r.outcome === "planned").duration, 0.25);
  const stopped = H.rows.find((r) => r.jobId === "J2");
  assert.strictEqual(stopped.refusal, "stop pressed");
  assert.match(H.rows.find((r) => r.outcome === "refused").refusal, /not offered/);
  const c = M.historyCounts(H.rows);
  assert.deepStrictEqual(c.outcomes, { warnings: 1, running: 1, refused: 1, stopped: 1, planned: 1, ok: 1 });
  assert.deepStrictEqual(c.commands, { probe: 1, scan: 1, show: 1, drift: 2, list: 1 });
  assert.deepStrictEqual(M.historyFilter(H.rows, "errors").map((r) => r.outcome), ["refused"]);
  assert.deepStrictEqual(M.historyFilter(H.rows, "running").map((r) => r.jobId), ["J3"]);
  assert.strictEqual(M.historyFilter(H.rows, "all").length, 6);
});

test("AT4: a console entry links to its row (job by id, else the call just before it); 500 rows at most", () => {
  const H = M.newHistory();
  run(H, "POST", "/api/plan", { path: ["drift"] }, 200, { token: "t", cmdline: "mll drift" });
  assert.strictEqual(M.linkHistory(H, { id: 7 }).entryId, 7);
  assert.strictEqual(M.linkHistory(H, { id: 8 }), null);                 // nothing unlinked left
  run(H, "POST", "/api/run", { path: ["list"] }, 200, { job: "J9", cmdline: "mll list" });
  assert.strictEqual(M.linkHistory(H, { id: 9, jobId: "J9" }).entryId, 9);
  for (let i = 0; i < 600; i++) run(H, "POST", "/api/run", { path: ["list"] }, 403, { error: "x" });
  assert.strictEqual(H.rows.length, M.HISTORY_MAX);
  assert.strictEqual(M.commandName("mll free list --all"), "free list");
  assert.strictEqual(M.commandName("mll show -- abcdef012345"), "show");
  assert.strictEqual(M.commandName("mll show abcdef012345 --format json"), "show");
});

// ---------------------------------------------------------------- AT5/AT6 the shell
function fakeDeps(replies) {
  const calls = [], entries = [], jobs = [];
  const cs = { entries: [], open: false, shown: null };
  let seq = 0;
  return {
    calls, entries, jobs, cs,
    api: async (method, url, body) => { calls.push({ method, url, body }); const r = replies.shift(); return r; },
    consoleEntry: (e) => { const x = Object.assign({ id: ++seq, stale: false }, e); entries.push(x); cs.entries.push(x); cs.shown = x.id; cs.open = true; return x; },
    consoleState: () => cs,
    watchJob: async (id, cmdline, title) => { jobs.push({ id, cmdline, title }); return { done: true, exit: 0 }; },
    nodes: { plan: (d) => ({ plan: d }), refusal: (r) => ({ refusal: r }), dryrun: (d) => ({ dryrun: d }) },
    recall: M.newRecall(), state: M.newShell(),
  };
}

test("AT5: a secret line: not in the recall, the History row says <refused: secret>, the line nowhere", async () => {
  const LINE = "probe https://x/v1 --api-key=sk-ant-api03-0123456789abcdefghij";
  const d = fakeDeps([{ status: 400, data: { error: "the line holds a secret (a key or key=value): use the terminal", secret: true, kept: null } }]);
  const res = await M.shellSubmit(LINE, d);
  assert.deepStrictEqual(res, { done: "refused", secret: true });
  assert.deepStrictEqual(d.recall.lines, []);
  const H = M.newHistory();
  M.historyFromApi(H, "POST", "/api/shell/parse", { line: LINE }, { status: 400, data: { error: "x", secret: true, kept: null } }, 3);
  assert.strictEqual(H.rows[0].command, M.SECRET_ROW);
  assert.strictEqual(H.rows[0].command, "<refused: secret>");
  for (const blob of [JSON.stringify(H), JSON.stringify(d.entries), JSON.stringify(d.recall)]) {
    assert.ok(!blob.includes("sk-ant") && !blob.includes("0123456789abcdefghij"), blob.slice(0, 200));
  }
  // a refused, non-secret line is kept: the server's scrubbed copy
  const d2 = fakeDeps([{ status: 400, data: { error: "--yes is set by the GUI's flow", secret: false, kept: "drift --all --yes" } }]);
  await M.shellSubmit("drift --all --yes", d2);
  assert.deepStrictEqual(d2.recall.lines, ["drift --all --yes"]);
});

test("AT5: ↑/↓ recall: newest first, back to the draft, at most 200, no repeats in a row", () => {
  const r = M.newRecall();
  M.recallPush(r, "a"); M.recallPush(r, "b"); M.recallPush(r, "b"); M.recallPush(r, "  ");
  assert.deepStrictEqual(r.lines, ["a", "b"]);
  assert.strictEqual(M.recallStep(r, -1, "draft"), "b");
  assert.strictEqual(M.recallStep(r, -1, "b"), "a");
  assert.strictEqual(M.recallStep(r, -1, "a"), "a");
  assert.strictEqual(M.recallStep(r, 1, "a"), "b");
  assert.strictEqual(M.recallStep(r, 1, "b"), "draft");
  assert.strictEqual(M.recallStep(r, 1, "draft"), "draft");
  for (let i = 0; i < 300; i++) M.recallPush(r, "l" + i);
  assert.strictEqual(r.lines.length, M.RECALL_MAX);
  assert.strictEqual(r.lines[r.lines.length - 1], "l299");
});

test("AT6: a parsed probe goes to /api/plan in Advanced's shape; its Confirm obeys confirmState", async () => {
  const parsed = { path: ["probe"], values: { base_url: "https://x.example/v1", model: "m" }, route: "plan", kept: "probe https://x.example/v1 --model m" };
  const d = fakeDeps([{ status: 200, data: parsed },
                      { status: 200, data: { token: "TOK", cmdline: "mll probe --model=m -- https://x.example/v1", plan: { targets: [] } } },
                      { status: 200, data: { job: "J", cmdline: "mll probe" } }]);
  const res = await M.shellSubmit(parsed.kept, d);
  assert.deepStrictEqual(res, { done: "plan" });
  assert.deepStrictEqual(d.calls[0], { method: "POST", url: "/api/shell/parse", body: { line: parsed.kept } });
  assert.strictEqual(d.calls[1].url, "/api/plan");
  assert.deepStrictEqual(d.calls[1].body, M.advanced.planBody(PROBE, parsed.values, [], false, null));
  assert.deepStrictEqual(d.recall.lines, [parsed.kept]);
  const st = d.state;
  assert.strictEqual(st.token, "TOK");
  assert.strictEqual(M.shellConfirmState(st, d.cs).enabled, true);
  d.cs.open = false;
  assert.strictEqual(M.shellConfirmState(st, d.cs).enabled, false);
  assert.deepStrictEqual(await M.shellConfirm(d), { done: "disabled" });          // nothing sent
  assert.strictEqual(d.calls.length, 2);
  d.cs.open = true; d.cs.entries[0].stale = true;
  assert.strictEqual(M.shellConfirmState(st, d.cs).enabled, false);
  d.cs.entries[0].stale = false; d.cs.shown = 99;
  assert.strictEqual(M.shellConfirmState(st, d.cs).enabled, false);
  d.cs.shown = st.entry;
  assert.deepStrictEqual(await M.shellConfirm(d), { done: "ran" });
  assert.deepStrictEqual(d.calls[2], { method: "POST", url: "/api/confirm", body: { token: "TOK" } });
  assert.strictEqual(d.jobs[0].id, "J");
  assert.strictEqual(st.token, null);
});

test("AT6: a parsed remove goes to the dry run as {values} only, its confirm to /api/remove/confirm; run → /api/run", async () => {
  const parsed = { path: ["remove"], values: { model_ids: ["a", "b"] }, route: "remove", kept: "remove a b" };
  const d = fakeDeps([{ status: 200, data: parsed }, { status: 200, data: { token: "RT", count: 2, items: [], cmdline: "mll remove" } },
                      { status: 200, data: { job: "R", cmdline: "mll remove" } }]);
  assert.deepStrictEqual(await M.shellSubmit("remove a b", d), { done: "dryrun" });
  assert.deepStrictEqual(d.calls[1], { method: "POST", url: "/api/remove/dry-run", body: { values: { model_ids: ["a", "b"] } } });
  assert.deepStrictEqual(await M.shellConfirm(d), { done: "ran" });
  assert.strictEqual(d.calls[2].url, "/api/remove/confirm");
  const r = fakeDeps([{ status: 200, data: { path: ["list"], values: {}, route: "run", kept: "list" } }, { status: 200, data: { job: "L", cmdline: "mll list" } }]);
  assert.deepStrictEqual(await M.shellSubmit("list", r), { done: "run" });
  assert.deepStrictEqual(r.calls[1], { method: "POST", url: "/api/run", body: { path: ["list"], values: {} } });
  assert.strictEqual(r.jobs[0].id, "L");
  // warnings: the plan is shown, no token until the ticks are sent again
  const w = fakeDeps([{ status: 200, data: { path: ["drift"], values: { all_profiles: true }, route: "plan", kept: "drift --all" } },
                      { status: 409, data: { error: "tick", warnings: [{ id: "W3", text: "unknown host" }], plan: { targets: [] } } },
                      { status: 200, data: { token: "T2", plan: { targets: [] } } }]);
  assert.deepStrictEqual(await M.shellSubmit("drift --all", w), { done: "warnings" });
  assert.strictEqual(w.state.token, null);
  assert.deepStrictEqual(await M.shellDo(w.state.parsed, ["W3"], w), { done: "plan" });
  assert.deepStrictEqual(w.calls[2].body.acks, ["W3"]);
  assert.strictEqual(w.state.token, "T2");
});

// ---------------------------------------------------------------- AT7 monograms
test("AT7: monogram() table", () => {                 // 0.7.1 (B1): "aeiou" → "Ae" (was "A"), + "a", "Ai"
  const table = [["Llama", "Ll"], ["qwen", "Qw"], ["gpt-4o", "Gp"], ["4o-mini", "4m"], ["", "?"], [null, "?"],
                 ["日本語", "?"], ["Ünïcode", "Un"], ["123", "12"], ["aeiou", "Ae"], ["a", "A"], ["Ai", "Ai"], ["claude", "Cl"], ["Mistral", "Ms"],
                 ["x".repeat(64), "Xx"], ["  deepseek  ", "Dp"], ["ÆON", "On"], ["‮evil", "Ev"]];
  for (const [name, want] of table) assert.strictEqual(M.monogram(name), want, String(name));
});

test("AT7: colour index stable, case-insensitive, 0..7; the badge is aria-hidden and built with h", () => {
  assert.strictEqual(M.monoIndex("Llama"), M.monoIndex("llama"));
  assert.strictEqual(M.monoIndex("qwen"), M.monoIndex("qwen"));
  // FNV-1a 32-bit of "" is 0x811c9dc5 → 2166136261 % 8 = 5; of "a" is 0xe40c292c → % 8 = 4
  assert.strictEqual(M.monoIndex(""), 5);
  assert.strictEqual(M.monoIndex("a"), 4);
  const seen = new Set();
  for (const n of ["llama", "qwen", "gpt", "claude", "mistral", "gemma", "phi", "deepseek", "yi", "falcon"]) {
    const i = M.monoIndex(n);
    assert.ok(Number.isInteger(i) && i >= 0 && i < 8);
    seen.add(i);
  }
  assert.ok(seen.size >= 4);
  const b = M.monoBadge(h, { family: "Llama" });
  assert.deepStrictEqual(b, { tag: "span", props: { class: "mono m" + M.monoIndex("Llama"), "aria-hidden": "true", text: "Ll" }, kids: [] });
  // family, else the reference vendor (catalogue `vendor` or the stored field), else ?
  assert.strictEqual(M.monoBadge(h, { family: "", vendor: "openai" }).props.text, "Op");
  assert.strictEqual(M.monoBadge(h, { fields: [{ field: "deployment.reference_model", value: { ref_id: "anthropic/claude" } }] }).props.text, "An");
  assert.strictEqual(M.monoBadge(h, {}).props.text, "?");
  // the catalogue row carries the badge and keeps the name in its text
  const row = M.renderCatalogueRow(h, { model: { model_id: "abcdef012345", kind: "file", name: "my model", family: "qwen", location: "/m" }, depth: 0 }, {});
  const kids = row.kids;
  assert.ok(kids.some((k) => k.props && k.props.class && k.props.class.startsWith("mono ") && k.props["aria-hidden"] === "true"));
  assert.ok(kids.some((k) => k.props && k.props.class === "nm" && k.props.text === "my model"));
});
