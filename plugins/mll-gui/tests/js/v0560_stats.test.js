// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.56.0 (mll-modify 0.2.0 statistics, part 1): the Modify flow shows `stats.before` (dry run) and the run's
// statistics (apply); the Overview shows the profile field `modify.stats`. DOM-free (fake h), loaded in index.html order.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const { M, h } = require("./load.js");

function texts(n, out = []) {
  if (!n || typeof n !== "object") return out;
  if (n.props && typeof n.props.text === "string") out.push(n.props.text);
  for (const k of n.kids || []) if (typeof k === "string") out.push(k); else texts(k, out);
  return out;
}

const before = { kind: "file", model: { architecture: "qwen2", layers: 8, hidden_size: 32, parameters: 12345, tensors: 42,
  bytes: 2048, in_scope: { tensors: 17, parameters: 999, bytes: 512 } },
  abliterate: { candidate_layers: [2, 3, 4], trials: 6, max_kl: 0.2, min_drop: 0.5 } };

const full = { schema: 1, modifier: "abliterate",
  run: { phases: [{ name: "search", seconds: 12.5 }, { name: "gate", seconds: 3 }], total_seconds: 20, device: "mps",
         dtype: "bfloat16", memory: { worker_peak_bytes: 3 * 1024 ** 3, parent_max_rss_bytes: 1024 ** 2 } },
  weights: { tensors: [{ name: "x" }], tensors_total: 500, tensors_cut: true,
             totals: { tensors: 500, layers: 4, norm_before: 10, norm_after: 9.5, relative_change: 0.05, max_abs_delta: 0.01 },
             by_module: { mlp_down: { tensors: 4, relative_change: 0.04, max_abs_delta: 0.01 } } },
  effect: { verdict: "pass", items: 60, metrics: { accuracy: { before: 0.95, after: 0.9, delta: -0.05, ci95: [-0.1, 0], verdict: "pass" },
                                                     refusal_rate: { before: 1, after: 0.1, delta: -0.9, ci95: null, verdict: "recorded" } } } };

test("stats before: model, scope and abliterate rows", () => {
  const rows = M.statsBeforeRows(before);
  assert.deepStrictEqual(rows.map((r) => r[0]), ["model", "in scope", "abliterate"]);
  assert.match(rows[0][1], /qwen2 · 8 layers · hidden 32/);
  assert.match(rows[2][1], /analysed layers 2, 3, 4 · trials 6 · max_kl 0\.2 · min_drop 0\.5/);
  assert.deepStrictEqual(M.statsBeforeRows(null), []);
  assert.strictEqual(M.renderStatsBefore(h, null), null);
  const plan = M.renderPlan(h, { plan: {}, plan_sha256: "a", stats: { before } });
  assert.ok(texts(plan).some((t) => t.startsWith("Statistics before")));
  assert.ok(!texts(M.renderPlan(h, { plan: {}, plan_sha256: "a" })).some((t) => t.startsWith("Statistics")));
});

test("renderModifyStats: run line, weights by module, cut note and effect rows", () => {
  const all = texts(M.renderModifyStats(h, full)).join("\n");
  assert.match(all, /Statistics \(abliterate\)/);
  assert.match(all, /run: 20\.0 s \(search 12\.5 s, gate 3\.0 s\) · device mps · dtype bfloat16 · worker peak 3\.0 GB/);
  assert.match(all, /weights: 500 tensor\(s\) in 4 layer\(s\); norm 10 → 9\.5 \(relative change 0\.05\)/);
  assert.match(all, /1 of 500 tensor rows kept; totals cover all/);
  assert.match(all, /mlp_down/);
  assert.deepStrictEqual(M.effectRows(full.effect)[0], ["accuracy", "95.0% → 90.0%", "Δ -0.05 CI [-0.1, 0]", "pass"]);
  assert.strictEqual(M.effectRows(full.effect)[1][2], "Δ -0.9");
  assert.strictEqual(M.renderModifyStats(h, null), null);
  assert.strictEqual(M.renderModifyStats(h, [1]), null);
});

test("non-finite or hostile values render as n/a or plain text, never markup", () => {
  const bad = { modifier: "<b>x</b>", run: { total_seconds: Infinity, memory: { worker_peak_bytes: -1 } },
                weights: { totals: { norm_before: NaN } } };
  const all = texts(M.renderModifyStats(h, bad)).join("\n");
  assert.match(all, /Statistics \(<b>x<\/b>\)/);       // textContent: shown as text
  assert.match(all, /run: n\/a/);
  assert.match(all, /worker peak n\/a/);
  assert.match(all, /norm n\/a/);
});

test("Overview: modify.stats from the profile fields, summary lines", () => {
  const c = { schema: 1, modifier: "abliterate", seconds: 20, device: "mps", worker_peak_bytes: 1024,
              weights: { tensors: 17, layers: 8, relative_change: 0.05, max_abs_delta: 0.01 },
              effect: { verdict: "pass", accuracy: [0.95, 0.9, -0.05], refusal_rate: [1, 0.1, -0.9] } };
  const m = { fields: [{ field: "identity.name", value: "x" }, { field: "modify.stats", value: c }] };
  assert.deepStrictEqual(M.modifyStats(m), c);
  assert.strictEqual(M.modifyStats({ fields: [{ field: "modify.stats", value: "text" }] }), null);
  assert.strictEqual(M.modifyStats({}), null);
  const ls = M.statsSummaryLines(c);
  assert.strictEqual(ls[0], "run 20.0 s on mps · worker peak 1.0 KB");
  assert.match(ls[1], /17 tensor\(s\) in 8 layer\(s\), relative change 0\.05/);
  assert.strictEqual(ls[2], "gate pass: accuracy 95.0% → 90.0%, refusal_rate 100.0% → 10.0%");
  const n = M.renderStatsSummary(h, c);
  assert.ok(texts(n).some((t) => t.includes("modify.stats")));
  assert.strictEqual(M.renderStatsSummary(h, null), null);
});

test("stats before: abliterate's max_kl_prompt and max_refusal when present (mll-modify 0.2.0 fix round)", () => {
  const b = { ...before, abliterate: { ...before.abliterate, max_kl_prompt: 2, max_refusal: 0.1 } };
  assert.match(M.statsBeforeRows(b)[2][1], /min_drop 0\.5 · max_kl_prompt 2 · max_refusal 0\.1$/);
  assert.doesNotMatch(M.statsBeforeRows(before)[2][1], /max_refusal/);
});

test("stats before: abliterate's round 2 settings (share, ceiling, position) when present", () => {
  const b = { ...before, abliterate: { ...before.abliterate, max_kl_prompt: 2, max_kl_prompt_share: 0.02, max_kl_ceiling: 8,
                                       position: "last and post", max_refusal: 0.1 } };
  assert.match(M.statsBeforeRows(b)[2][1],
               /max_kl_prompt 2 · share 0\.02 · ceiling 8 · position last and post · max_refusal 0\.1$/);
});

test("params form: exclusive bounds shown as > and < (mll-modify 0.2.0 spec)", () => {
  const f = M.renderParamForm(h, "abliterate", {
    max_kl_prompt: { type: "number", default: 2, exclusive_min: 0, help: "cap" },
    max_kl_prompt_share: { type: "number", default: 0.02, min: 0, exclusive_max: 0.5, help: "share" } });
  const t = texts(f).join("\n");
  assert.match(t, /number · > 0 · cap/);
  assert.match(t, /number · ≥ 0 < 0\.5 · share/);
});
