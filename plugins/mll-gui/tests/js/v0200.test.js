// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.20.0 (plan): the Proxy view's DOM-free helpers: the live table merge
// (dedupe by id, cap 500, newest first), the base-URL/env line builder, the gate from the command tree, the router and
// okHref, the palette entry, the posted bodies and a live row's cells.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const path = require("path");
const { M, STATIC } = require("./load.js");
require(path.join(STATIC, "palette.js"));

const P = M.proxyView;
const row = (id, extra) => Object.assign({ id, ts: "2026-12-01T10:11:12.345+00:00", status: 200, outcome: "ok", path: "/v1/chat/completions",
                                            model: "m", reply_model: "m", input_tokens: 10, output_tokens: 2, cache_read_tokens: 0, ms: 12.4, tools: [] }, extra || {});

test("mergeLive: dedupe by id (newer copy wins), newest first, capped", () => {
  const a = [row(3), row(2), row(1)];
  const m = P.mergeLive(a, [row(2, { status: 500 }), row(4)], 500);
  assert.deepStrictEqual(m.map((r) => r.id), [4, 3, 2, 1]);
  assert.strictEqual(m.find((r) => r.id === 2).status, 500);
  const many = Array.from({ length: 700 }, (_, i) => row(i + 1));
  const capped = P.mergeLive([], many);
  assert.strictEqual(capped.length, P.LIVE_CAP);
  assert.strictEqual(P.LIVE_CAP, 500);
  assert.strictEqual(capped[0].id, 700);
  assert.strictEqual(capped[499].id, 201);
  assert.deepStrictEqual(P.mergeLive(null, [null, { id: "x" }, row(1)], 5).map((r) => r.id), [1]);
  assert.strictEqual(P.newestId([row(5), row(9)], 3), 9);
  assert.strictEqual(P.newestId([], 7), 7);
});

test("envLines: the printed base URL per style, never anything else", () => {
  assert.deepStrictEqual(P.envLines("http://127.0.0.1:8123/v1", "openai"), ["OPENAI_BASE_URL=http://127.0.0.1:8123/v1"]);
  assert.deepStrictEqual(P.envLines("http://127.0.0.1:8123", "anthropic"), ["ANTHROPIC_BASE_URL=http://127.0.0.1:8123"]);
  for (const [b, s] of [["http://127.0.0.1:8123", "openai"], ["http://127.0.0.1:8123/v1", "anthropic"],
                        ["http://evil.test:80/v1", "openai"], ["http://127.0.0.1:8123/v1?k=sk-x", "openai"], [null, "openai"],
                        ["http://127.0.0.1:8123/v1", "gemini"], ["http://127.0.0.1:8123/v1\nOPENAI_API_KEY=x", "openai"]]) {
    assert.deepStrictEqual(P.envLines(b, s), [], String(b));
  }
});

test("the gate: Proxy only with mll-proxy's commands; router, okHref and the palette", () => {
  const withProxy = [{ group: "Core", commands: [{ path: ["show"] }] }, { group: "mll-proxy 0.1.4", commands: [{ path: ["proxy", "sessions"] }] }];
  assert.strictEqual(P.proxyLoaded(withProxy), true);
  assert.strictEqual(P.proxyLoaded([{ group: "Core", commands: [{ path: ["show"] }] }]), false);
  assert.strictEqual(P.proxyLoaded(null), false);
  assert.deepStrictEqual(M.parseHash("#/proxy"), { view: "redirect", to: "#/monitor/proxy" });   // 0.29.0: Monitor → Proxy
  assert.strictEqual(M.parseHash("#/proxy/x").view, "error");
  assert.ok(M.okHref("#/proxy") && !M.okHref("#/proxy/x") && !M.okHref("#/proxys"));
  const views = (g) => M.paletteItems(g, {}).filter((i) => i.kind === "view").map((i) => i.label);
  assert.ok(!views([]).includes("Monitor: Proxy"));
  const v = views(withProxy);
  assert.strictEqual(v[v.indexOf("Monitor") + 1], "Monitor: Proxy");    // 0.29.0: under Monitor (was "Proxy" after Prompt sets)
  assert.strictEqual(v[v.length - 1], "Commands");
  assert.strictEqual(M.paletteItems(withProxy, {}).find((i) => i.label === "Monitor: Proxy").hash, "#/monitor/proxy");
});

test("posted bodies: start trims and leaves port 0 by default; remove names sessions or all", () => {
  assert.deepStrictEqual(P.startBody({ upstream: " openai ", style: "", port: "", session: " " }),
                         { upstream: "openai", style: null, port: 0, session: null });
  assert.deepStrictEqual(P.startBody({ upstream: "https://x.test/v1", style: "openai", port: "8123", session: "s1" }),
                         { upstream: "https://x.test/v1", style: "openai", port: "8123", session: "s1" });
  assert.deepStrictEqual(P.removeBody(new Set(["a", "b"]), false, false), { sessions: ["a", "b"], force: false });
  assert.deepStrictEqual(P.removeBody(new Set(["a"]), true, 1), { all: true, force: true });
});

test("live cells and the report rows", () => {
  const c = P.liveCells(row(1, { model: "m1", reply_model: "m1-2026", cache_read_tokens: 50, tools: [{ name: "run", repeat: false }, { name: "run", repeat: true }] }));
  assert.deepStrictEqual(c, ["10:11:12", "200 ok", "/v1/chat/completions", "m1 → m1-2026", "10 / 2 (cache 50)", "12", "run, run ↻"]);
  const bare = P.liveCells({ id: 2, status: 502, outcome: "upstream_error", path: "/v1/x", model: null, reply_model: null, tools: [] });
  assert.deepStrictEqual(bare, ["", "502 upstream_error", "/v1/x", "", "", "", ""]);
  const rep = { style: "openai", upstream: "https://x.test/v1", started_at: "s", ended_at: null,
                requests: { total: 3, ok: 2, errors: 1, refused: 0, streamed: 1 }, tokens: { input_tokens: 1, output_tokens: 2, cache_read_tokens: 0, cache_write_tokens: 0, cache_hit_share: 0.25 },
                timing_ms: {}, tool_calls: { total: 0, repeats: 0 }, loops: { count: 0 }, cost: { usd: null, note: "not priced (no price on file)" },
                usage_not_reported: { count: 0 }, reply_model_changed: true, bad_session_headers: 0 };
  const rows = P.reportRows(rep);
  assert.ok(rows.some(([k, v]) => k === "Started / ended" && v.endsWith("(open)")));
  assert.ok(rows.some(([k, v]) => k === "Tokens" && v.includes("25.0%")));
  assert.ok(rows.some(([k, v]) => k === "Reply model" && v.includes("evidence, not a verdict")));
  assert.ok(rows.some(([k, v]) => k === "Cost" && v === "not priced (no price on file)"));
  assert.deepStrictEqual(P.countRows({ "(masked)": 2, a: 1 }), [["(masked)", "2"], ["a", "1"]]);
});

test("0.20.1: every sessions-table column has a header; the tick box column says what it is for", () => {
  assert.strictEqual(P.SESSION_COLUMNS[0], "Remove");
  assert.ok(P.SESSION_COLUMNS.every((t) => typeof t === "string" && t.trim().length > 0));
  assert.match(P.TICK_HINT, /Remove selected/);
});

test("0.20.2: the Remove header's select-all box: state from the listed sessions, toggling all of them", () => {
  const ids = ["a", "b", "c"];
  assert.deepStrictEqual(P.tickState(ids, new Set()), { checked: false, indeterminate: false });
  assert.deepStrictEqual(P.tickState(ids, new Set(["b"])), { checked: false, indeterminate: true });
  assert.deepStrictEqual(P.tickState(ids, new Set(["a", "b", "c"])), { checked: true, indeterminate: false });
  assert.deepStrictEqual(P.tickState([], new Set()), { checked: false, indeterminate: false });
  assert.deepStrictEqual(Array.from(P.toggleAll(ids, new Set(["b"]), true)).sort(), ["a", "b", "c"]);
  assert.deepStrictEqual(Array.from(P.toggleAll(ids, new Set(["a", "b"]), false)), []);
  // a session no longer listed is dropped from the selection (Remove selected never names an unseen session)
  assert.deepStrictEqual(Array.from(P.listedOnly(ids, new Set(["a", "gone"]))), ["a"]);
});

test("0.20.2: sessions sorted by start time, newest first, whatever order the server sends", () => {
  const s = (id, started_at) => ({ id, started_at });
  const got = P.sortSessions([s("old", "2026-12-01T08:00:00.000+00:00"), s("none", null), s("new", "2026-12-02T09:30:00.000+00:00"),
                              s("mid", "2026-12-01T21:15:00.000+00:00"), s("bad", "not a time"), s("mid2", "2026-12-01T21:15:00.000+00:00")]);
  assert.deepStrictEqual(got.map((x) => x.id), ["new", "mid", "mid2", "old", "bad", "none"]);
  // offsets are compared as instants, not as text
  assert.deepStrictEqual(P.sortSessions([s("a", "2026-12-01T10:00:00+00:00"), s("b", "2026-12-01T11:30:00+02:00")]).map((x) => x.id), ["a", "b"]);
});
