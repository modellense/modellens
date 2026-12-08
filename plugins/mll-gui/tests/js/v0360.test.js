// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.36.0 (plan and 8): New analysis → Import scan (a two-step
// flow that Plan first off never skips: it writes profiles) and the "Host:" line beside the summary lines.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const path = require("path");
const { M, h, STATIC } = require("./load.js");
require(path.join(STATIC, "endpoints.js"));
const RB = M.runButton, SB = M.stepButton, NA = M.newAnalysis;

function texts(node, out = []) {
  if (!node || typeof node !== "object") { if (typeof node === "string") out.push(node); return out; }
  if (node.props && node.props.text !== undefined) out.push(String(node.props.text));
  for (const k of node.kids || []) texts(k, out);
  return out;
}

// ---------------------------------------------------------------- G3: the step button
function deps(replies, calls, planFirstOff) {
  const cs = { open: true, shown: null, entries: [] };
  return {
    api: async (method, url, body) => { calls.push({ url, body: JSON.parse(JSON.stringify(body || null)) }); return replies[url]; },
    consoleEntry: () => ({ id: 1 }), consoleState: () => cs,
    watchJob: async (id) => { calls.push({ watch: id }); return replies["job:" + id]; },
    adv: M.advanced, el: h, planFirst: () => !planFirstOff, stopJob: () => {}, show: () => {},
  };
}

const SUMMARY = { counts: { new: 2, updated: 1, unchanged: 4 }, skipped: { "not an LLM server": 3 }, records: 10,
                  files: [{ name: "a.jsonl", records: 10, llm_records: 7 }],
                  profiles: [{ status: "new", id: null, location: "http://198.51.100.9:8000/v1", model: "Qwen/Qwen2.5-7B-Instruct" }] };

test("AT8: Import scan with Plan first off: Dry run first, Import only after arming; never Run now", async () => {
  const calls = [];
  const replies = { "/api/import/dry-run": { status: 200, data: { job: "J1", cmdline: "mll import aimap --dry-run --json -- /x" } },
                    "job:J1": { exit: 0, token: "T1", summary: SUMMARY },
                    "/api/import/confirm": { status: 200, data: { job: "J2", cmdline: "mll import aimap --json" } },
                    "job:J2": { exit: 0 } };
  const view = { paths: ["/data/a.jsonl", "  ", ""], shown: null, done: null };
  const o = NA.importStepOptions({ paths: () => view.paths, show: (s) => { view.shown = s; }, done: (d) => { view.done = d; }, api: deps(replies, calls).api,
                                   watchJob: deps(replies, calls).watchJob });
  const fl = SB.makeFlow("step", o, deps(replies, calls, true));
  let st = fl.state();
  assert.deepStrictEqual([st.action, st.label, st.confirm], ["plan", "Dry run", false]);
  assert.notStrictEqual(st.action, "skip");
  await fl.press();
  assert.deepStrictEqual(calls[0], { url: "/api/import/dry-run", body: { paths: ["/data/a.jsonl"] } });
  assert.strictEqual(view.shown, SUMMARY);
  st = fl.state();
  assert.deepStrictEqual([st.label, st.disabled, st.arming], ["Import 3 profiles", true, true]);   // arming: no click yet
  await fl.press();
  assert.ok(!calls.some((c) => c.url === "/api/import/confirm"));
  fl.arm();
  st = fl.state();
  assert.deepStrictEqual([st.action, st.label, st.confirm], ["run", "Import 3 profiles", true]);
  await fl.press();
  assert.deepStrictEqual(calls.filter((c) => c.url === "/api/import/confirm")[0].body, { token: "T1" });
  assert.deepStrictEqual(view.done, { exit: 0 });
  assert.strictEqual(fl.state().action, "plan");                 // the token was used once
});

test("AT8: a path change drops the token; a refused dry run gives none", async () => {
  const calls = [];
  const replies = { "/api/import/dry-run": { status: 200, data: { job: "J1" } }, "job:J1": { exit: 0, token: "T1", summary: SUMMARY } };
  const d = deps(replies, calls, true);
  const fl = SB.makeFlow("step", NA.importStepOptions({ paths: () => ["/a"], show: () => {}, api: d.api, watchJob: d.watchJob }), d);
  await fl.press();
  assert.strictEqual(fl.f.token, "T1");
  assert.strictEqual(fl.stale(), true);
  assert.strictEqual(fl.f.token, null);
  assert.strictEqual(fl.state().action, "plan");
  const bad = { "/api/import/dry-run": { status: 400, data: { error: "paths[0]: inside mll's home" } } };
  const d2 = deps(bad, [], true);
  let said = null;
  const fl2 = SB.makeFlow("step", NA.importStepOptions({ paths: () => ["/a"], show: () => {}, refused: (t) => { said = t; }, api: d2.api, watchJob: d2.watchJob }), d2);
  await fl2.press();
  assert.strictEqual(fl2.f.token, null);
  assert.strictEqual(said, "paths[0]: inside mll's home");
  const none = SB.makeFlow("step", NA.importStepOptions({ paths: () => ["", " "], show: () => {}, refused: () => {}, api: d2.api, watchJob: d2.watchJob }), d2);
  await none.press();
  assert.strictEqual(none.f.token, null);
});

test("G3: import helpers: paths cleaned, at most 8; labels and summary rows", () => {
  assert.strictEqual(NA.IMPORT_MAX, 8);
  assert.deepStrictEqual(NA.importPaths([" /a ", "", null, "/b"]), ["/a", "/b"]);
  assert.strictEqual(NA.importLabels(1).run, "Import 1 profile");
  assert.strictEqual(NA.importLabels(0).run, "Import 0 profiles");
  assert.strictEqual(NA.importCount(SUMMARY), 3);
  const node = NA.importSummaryNode(h, SUMMARY);
  const t = texts(node).join(" | ");
  for (const s of ["new", "2", "updated", "1", "unchanged", "4", "not an LLM server", "3", "a.jsonl", "http://198.51.100.9:8000/v1", "Qwen/Qwen2.5-7B-Instruct"]) assert.ok(t.includes(s), s);
  assert.ok(NA.MODES.some((m) => m.id === "import" && m.label === "Import scan"));
  // browser check: a caption says dry run (nothing written) or imported
  assert.ok(t.includes("Imported: added 2, updated 1, unchanged 4."), t);
  const dry = texts(NA.importSummaryNode(h, { ...SUMMARY, dry_run: true })).join(" | ");
  assert.ok(dry.includes("Dry run: nothing written yet; Import would add 2, updated 1, unchanged 4."), dry);
});

test("G3: newanalysis.js uses el()/textContent only and no timers", () => {
  const js = fs.readFileSync(path.join(STATIC, "newanalysis.js"), "utf8");
  for (const b of ["innerHTML", "outerHTML", "insertAdjacentHTML", "setTimeout", "setInterval", "requestAnimationFrame"]) assert.ok(!js.includes(b), b);
  assert.ok(js.includes("M.stepButton.local"));
});

// ---------------------------------------------------------------- H3: the host line
const HOST = { available: true, location: "https://api.example.com/v1",
  doc: { details: { countries: ["US"], looked_at: "2026-12-01T00:00:00Z",
    addresses: [{ address: "203.0.113.5", rdap: { country: "US", asns: [13335, "AS64500"], name: "CLOUDFLARENET", holder: "Cloudflare, Inc." } },
                { address: "203.0.113.6", rdap: { country: "US", asns: [13335, "bogus", 4294967295, 99, 100], name: "X", holder: "Y" } }] } } };

test("AT4: the Host line from a recorded reply: country · AS numbers network · holder", () => {
  assert.strictEqual(M.hostSummary(HOST), "US · AS13335, AS64500, AS4294967295 CLOUDFLARENET · Cloudflare, Inc.");
  const node = M.verdictLines(h, null, HOST);
  const t = texts(node).join(" ");
  assert.ok(t.includes("Host") && t.includes("AS13335") && t.includes("Cloudflare, Inc."), t);
});

test("AT4: absent without host details; AS values filtered; long names cut", () => {
  for (const r of [null, {}, { available: false, reason: "not looked up" }, { reason: "local server" }, { available: true, doc: { details: {} } },
                   { available: true, doc: { details: { addresses: [], countries: [] } } }]) {
    assert.strictEqual(M.hostSummary(r), null);
    assert.strictEqual(M.verdictLines(h, null, r), null);
  }
  const odd = { available: true, doc: { details: { countries: [], addresses: [{ rdap: { country: "DE", asns: ["AS1x", "12345678901", "<b>", -5], name: "N".repeat(200), holder: null } }] } } };
  const s = M.hostSummary(odd);
  assert.ok(!/AS/.test(s), s);
  assert.strictEqual(s, "DE · " + "N".repeat(79) + "…");
  const asOnly = { available: true, doc: { details: { addresses: [{ rdap: { asns: ["as7", "AS8", 9] } }] } } };
  assert.strictEqual(M.hostSummary(asOnly), "AS8, AS9");
  // the summary lines still draw without a host reply, and the host line alone is drawn without verdicts
  assert.ok(M.verdictLines(h, { answering: { label: "agrees", asked: "m", reply: "m" } }, null));
});
