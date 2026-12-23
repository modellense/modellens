// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.52.0 (plan): the skins of New analysis and the
// DOM-free parts of the 3D probe skin (what it reads from a plan, from a job's lines and from the Probe all parts).
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");
const { M, h, STATIC } = require("./load.js");
const S = M.skins, P = M.probe3d, NA = M.newAnalysis;
const read = (f) => fs.readFileSync(path.join(STATIC, f), "utf8");
const mem = (init) => { const m = new Map(Object.entries(init || {})); return { getItem: (k) => (m.has(k) ? m.get(k) : null), setItem: (k, v) => m.set(k, String(v)) }; };

test("AT1 the choice: Classic until another skin is chosen; junk and a broken storage read Classic", () => {
  assert.strictEqual(S.readSkin(mem()), "classic");
  assert.strictEqual(S.readSkin(null), "classic");
  assert.strictEqual(S.readSkin(mem({ [S.SKIN_KEY]: "<b>" })), "classic");
  assert.strictEqual(S.readSkin({ getItem() { throw new Error("private"); } }), "classic");
  const st = mem();
  assert.ok(S.saveSkin(st, "probe3d"));
  assert.strictEqual(S.readSkin(st), "probe3d");
  S.saveSkin(st, "nonsense");
  assert.strictEqual(S.readSkin(st), "classic");
  assert.strictEqual(S.saveSkin({ setItem() { throw new Error("full"); } }, "probe3d"), false);
});

test("AT1 the registry: more skins can join; a bad or repeated one is refused; the switch lists them all", () => {
  const n = S.all().length;
  assert.deepStrictEqual(S.all().map((s) => s.id).slice(0, 2), ["classic", "probe3d"]);
  for (const bad of [null, {}, { id: "probe3d", modes: [], mount() {} }, { id: "Bad Id", modes: [], mount() {} }, { id: "x", modes: [] }, { id: "x", mount() {} }])
    assert.strictEqual(S.register(bad), false);
  assert.strictEqual(S.all().length, n);
  assert.ok(S.register({ id: "later", label: "Later", modes: ["list"], mount() {} }));
  assert.strictEqual(S.forMode("later", "list").id, "later");
  assert.strictEqual(S.forMode("later", "endpoint"), null);
  assert.match(S.note("later", "endpoint"), /no Later view yet/);
  const picks = [], node = M.widgets.radioNode(h, { label: "Skin", items: S.all().map((s) => ({ value: s.id, label: s.label })), current: "probe3d", onPick: (id) => picks.push(id) });
  const radios = node.kids.filter((k) => k.props.role === "radio");
  assert.strictEqual(node.props.role, "radiogroup");
  assert.deepStrictEqual(radios.map((r) => r.props["aria-checked"]), ["false", "true", "false"]);
  assert.deepStrictEqual(radios.map((r) => r.props.tabindex), ["-1", "0", "-1"]);
  const ev = (key) => ({ key, preventDefault() {}, stopPropagation() {} });
  radios[0].props.onclick();
  radios[1].props.onkeydown(ev("ArrowRight"));
  radios[2].props.onkeydown(ev("ArrowRight"));
  radios[1].props.onkeydown(ev("x"));
  assert.deepStrictEqual(picks, ["classic", "later", "classic"]);
});

test("AT1 a skin that cannot draw falls back to Classic and says why", () => {
  assert.strictEqual(S.forMode("classic", "endpoint"), null);
  assert.strictEqual(S.note("classic", "endpoint"), "");
  S.register({ id: "nogl", label: "No GL", modes: ["endpoint"], supported: () => false, mount() {} });
  assert.strictEqual(S.forMode("nogl", "endpoint"), null);
  assert.match(S.note("nogl", "endpoint"), /WebGL/);
  S.register({ id: "lost", label: "Lost", modes: ["endpoint"], mount() {} });
  assert.strictEqual(S.forMode("lost", "endpoint").id, "lost");
  S.markBroken("lost");
  assert.strictEqual(S.forMode("lost", "endpoint"), null);
  assert.match(S.note("lost", "endpoint"), /stopped working/);
});

test("AT2 the choices become probe options; with the key off nothing that needs it is asked for", () => {
  const on = { url: " https://a.example/v1 ", model: "m", auth: 1, guard: 1, img: false, ain: false, aout: false, prompts: "" };
  assert.deepStrictEqual(NA.endpointValues(P.choices(on)), { base_url: "https://a.example/v1", model: "m", verbose: true });
  assert.deepStrictEqual(NA.endpointValues(P.choices({ ...on, guard: 0, img: true, aout: true, prompts: "mine" })),
    { base_url: "https://a.example/v1", model: "m", guardrail_level: "0", prompts: "mine", media_names: "image-in,audio-out", verbose: true });
  assert.deepStrictEqual(NA.endpointValues(P.choices({ ...on, auth: 0, img: true, prompts: "mine" })),
    { base_url: "https://a.example/v1", model: "m", no_key: true, verbose: true });
  assert.strictEqual(NA.needsCheck(P.choices({ ...on, auth: 0 }), true), false);       // no keyless check before a keyless probe
});

test("AT3 the plan's stages, as they are: names, ranges, an open end, which part of the picture", () => {
  const doc = { targets: [{ stages: [{ name: "keyless", requests_min: 1, requests_max: 1 }, { name: "sampling", requests_min: 11, requests_max: 11 },
    { name: "guardrails:2", requests_min: 9, requests_max: 11 }, { name: "custom prompts mine@0123456789ab", requests_min: 2, requests_max: null }, { name: "media", requests_min: 1, requests_max: 1 }] }] };
  assert.deepStrictEqual(P.planStages(doc).map((s) => [s[0], s[1], s[2], s[3]]),
    [["Keyless", 1, 1, "anon"], ["Sampling", 11, 11, "core"], ["Guardrails, level 2", 9, 11, "guard"], ["Prompt set mine", 2, null, "prompts"], ["Media", 1, 1, "media"]]);
  assert.deepStrictEqual(P.planStages(null), []);
  assert.deepStrictEqual([P.span(1, 1), P.span(1, 3), P.span(2, null)], ["1", "1–3", "2+"]);
  assert.strictEqual(P.stageAt(P.planStages(doc), "media", 1), 4);
  assert.strictEqual(P.stageAt(P.planStages(doc), "keyless", 1), -1);                  // never back
});

test("AT3 the job's own lines move the picture; anything else is left alone", () => {
  assert.deepStrictEqual(P.readLine("[5/12] service probes (8 requests)"), { kind: "stage", i: 5, n: 12, name: "service probes", host: null });
  assert.deepStrictEqual(P.readLine("[2/5] listing paths (no key) (3 requests)").name, "listing paths (no key)");
  assert.deepStrictEqual(P.readLine("[127.0.0.1:8931] [1/5] keyless (1 request)"), { kind: "stage", i: 1, n: 5, name: "keyless", host: "127.0.0.1:8931" });
  assert.deepStrictEqual(P.readLine("  POST /chat/completions 200 4 ms in=41 out=1"), { kind: "request", host: null });
  assert.deepStrictEqual(P.readLine("[api.example.com]   GET /models 200 4 ms"), { kind: "request", host: "api.example.com" });
  assert.deepStrictEqual(P.readLine("probe: done, 50 HTTP requests in 0.6 s"), { kind: "done", sent: 50 });
  assert.deepStrictEqual(P.readLine("1/3  0123456789ab  ok  http://127.0.0.1:8931/v1  m  (38 API calls)"), { kind: "row", ok: true, url: "http://127.0.0.1:8931/v1" });
  for (const t of ["1/3  -  stopped  http://127.0.0.1:8931/v1  m", "1/3  -  not run  http://127.0.0.1:8931/v1  m", "", null, "  license: x", "guardrails: refused", "[x] y"]) assert.strictEqual(P.readLine(t), null, String(t));
});

test("AT4 Probe all in one picture: every host once over all parts, whole counts, the key only where the server offers it", () => {
  const parts = [{ n: 1, kind: "anonymous", hosts: [{ host: "a.example", lines: 256 }] },
    { n: 2, kind: "anonymous", hosts: [{ host: "a.example", lines: 44 }, { host: "b.example", lines: 3 }] },
    { n: 3, kind: "keyed", hosts: [{ host: "127.0.0.1:8931", lines: 2 }] }];
  const q = P.allSites(parts, [{ origin: "https://b.example:443" }, { origin: "http://127.0.0.1:8931" }]);
  assert.deepStrictEqual(q.map((x) => [x.name, x.lines, x.by, x.key, x.origin]), [["a.example", 300, { 1: 256, 2: 44 }, false, null],
    ["b.example", 3, { 2: 3 }, false, "https://b.example:443"], ["127.0.0.1:8931", 2, { 3: 2 }, true, "http://127.0.0.1:8931"]]);
  assert.deepStrictEqual([P.allSites(null, null), P.allSites([{}, null], [])], [[], []]);
  assert.deepStrictEqual([P.originHost("https://a.example:443"), P.originHost("http://a.example:80"), P.originHost("http://127.0.0.1:8931"), P.originHost("https://[::1]:8443")],
    ["a.example", "a.example", "127.0.0.1:8931", "::1:8443"]);
  assert.deepStrictEqual(["https://a.example/v1", "https://a.example:443/v1", "http://127.0.0.1:8931/v1", "http://a.example", "", null].map(P.rowHost),
    ["a.example", "a.example", "127.0.0.1:8931", "a.example", "", ""]);
  const h = { lines: 5, done: 2, cur: 3, begun: 0, rows: 0 };
  assert.deepStrictEqual([P.finished(h), P.finished({ ...h, begun: 1 }), P.finished({ ...h, begun: 3 }), P.finished({ ...h, rows: 9 }), P.finished(h, true)], [2, 2, 4, 5, 5]);
});

test("AT4 every target has its own place in the picture: none outside it, none on another, one block for several past the cap", () => {
  const area = [612, 34, 1640, 482], big = [500, 177, 142, 109, 52].concat(Array.from({ length: 198 }, (_, i) => 1 + (i % 2))).map((n, i) => ({ n, name: "host" + i + ".example" }));
  for (const [hosts, cap] of [[big, 4000], [[{ n: 1, name: "a" }], 4000], [[{ n: 5, name: "a.example" }, { n: 2, name: "b.example" }], 4000], [[{ n: 9000, name: "a.example" }, { n: 3, name: "b" }], 4000]]) {
    const k = P.packHosts(hosts, area, cap, 11), total = hosts.reduce((a, h) => a + h.n, 0);
    assert.strictEqual(k.blocks.length, hosts.reduce((a, h) => a + Math.ceil(h.n / k.per), 0));
    assert.ok(k.blocks.length <= cap && (total > cap) === (k.per > 1));
    const half = k.size / 2, seen = new Map();
    for (const [x, y] of k.blocks) {
      assert.ok(x - half >= area[0] - 1 && x + half <= area[2] + 1 && y - half >= area[1] - 1 && y + half <= area[3] + 1, x + "," + y);
      const cx = Math.floor(x / k.size), cy = Math.floor(y / k.size);
      for (let i = -1; i < 2; i++) for (let j = -1; j < 2; j++) for (const [a, b] of seen.get((cx + i) + ":" + (cy + j)) || [])
        assert.ok(Math.abs(a - x) >= k.size - 0.01 || Math.abs(b - y) >= k.size - 0.01, "two blocks meet");
      const id = cx + ":" + cy;
      seen.set(id, (seen.get(id) || []).concat([[x, y]]));
    }
  }
});

test("AT4 one Run over several batches: the plans are summed, and a batch planned again stays inside what was approved", () => {
  const N = M.newAnalysis, t = (max, extra) => ({ provider: "openai", model: "m", host_class: "public", credentials: { sent: false }, requests_max: max,
    stages: [{ name: "models", requests_max: max, max_output_tokens: 1, credentials: null }], ...extra });
  const d = (...ts) => ({ command: "probe", targets: ts }), cost = (a, b) => ({ plugins: { cost: { priced: true, usd: [a, b] } } });
  assert.strictEqual(N.mergePlans([d(t(1)), d(t(2), t(3))]).targets.length, 3);
  assert.deepStrictEqual(N.mergePlans([{ ...d(t(1)), ...cost(1, 2) }, { ...d(t(1)), ...cost(3, 4) }]).plugins.cost.usd, [4, 6]);
  assert.strictEqual(N.mergePlans([{ ...d(t(1)), ...cost(1, 2) }, d(t(1))]).plugins, undefined);        // one batch without a price: no total
  assert.strictEqual(N.within(d(t(5)), d(t(5))), true);
  assert.strictEqual(N.within(d(t(4)), d(t(5))), true);
  for (const now of [d(t(6)), d(t(null)), d(), d(t(5), t(5)), d(t(5, { model: "other" })), d(t(5, { credentials: { sent: true, host: "x" } })),
    { ...d(t(5)), command: "drift" }, d(t(5, { stages: [{ name: "new stage", requests_max: 1 }] }))]) assert.strictEqual(N.within(now, d(t(5))), false, JSON.stringify(now));
});

test("AT4 the 3D skin never talks to the server, and the plan it approves is the one drawn in the page", () => {
  const js = read("probe3d.js"), na = read("newanalysis.js");
  for (const w of ["M.api", "fetch(", "/api/", "localStorage", "sessionStorage", "innerHTML", "XMLHttpRequest"]) assert.ok(!js.includes(w), w);
  assert.match(na, /if \(ns\.view\) return Boolean\(token\) && Boolean\(ns\.drawn\);/);
  assert.match(na, /if \(!planShown\(ns\.token\)\) return;/);
  assert.match(na, /canSkip: !viewAll\(\)/);                                            // Probe all in a skin is always planned first
  assert.ok(!/Previous|Next part/.test(js));                                          // one picture, no paging
  assert.match(js, /if\(pressed\)ranAt=now\(\)/);                                       // coming back to the tab never blocks Stop
});

test("AT8 the frame of the picture: inside its box at every size, no crossing edges, the inner line inside it", () => {
  const { edgeOf, inset } = M.probe3d;
  const area = (P) => P.reduce((a, [x, y], i) => { const [u, v] = P[(i + 1) % P.length]; return a + x * v - u * y; }, 0) / 2;
  const cross = (a, b, c) => (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]);
  const meet = (a, b, c, d) => cross(a, b, c) * cross(a, b, d) < 0 && cross(c, d, a) * cross(c, d, b) < 0;
  for (const [w, h, tall] of [[1392, 664, false], [1900, 900, false], [900, 480, false], [761, 548, false], [760, 2005, true], [358, 945, true], [280, 739, true]]) {
    for (const P of [edgeOf(w, h, tall), inset(edgeOf(w, h, tall), 8)]) {
      const at = `${w}x${h}`, n = P.length;
      assert.ok(P.every(([x, y]) => x >= -0.01 && y >= -0.01 && x <= w + 0.01 && y <= h + 0.01), at);
      assert.ok(area(P) > 0.6 * w * h, at);                                // clockwise, and most of the picture stays
      for (let i = 0; i < n; i++) for (let j = i + 2; j < n; j++) if (i || j < n - 1) assert.ok(!meet(P[i], P[i + 1], P[j], P[(j + 1) % n]), at);
    }
    assert.ok(area(inset(edgeOf(w, h, tall), 8)) < area(edgeOf(w, h, tall)));
  }
});
