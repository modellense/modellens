// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.29.0 (plan): the Monitor view (#/monitor) with
// the tabs Proxy and Drift & triage. Router, the tab strip's pure helpers, the triage rows/summary/paging, the sweep values,
// the palette, okHref, proxy.mount's nested heading, the long poll's stop rule and the verdict-word ban.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const path = require("path");
const { M, h, STATIC, ORDER } = require("./load.js");
require(path.join(STATIC, "palette.js"));

const read = (f) => fs.readFileSync(path.join(STATIC, f), "utf8");
const BAD = { view: "error", error: "not a valid link" };
const A = "aaaaaaaaaaa1", B = "bbbbbbbbbbb2", C = "ccccccccccc3";
const WITH_PROXY = [{ group: "Core", commands: [{ path: ["show"] }] }, { group: "mll-proxy 0.1.7", commands: [{ path: ["proxy", "sessions"] }] }];

function texts(t) {
  const out = [];
  const walk = (n) => { if (n === null || n === undefined) return; if (typeof n === "string") { out.push(n); return; }
    if (n.props && typeof n.props.text === "string") out.push(n.props.text); if (n.props && typeof n.props.title === "string") out.push(n.props.title);
    (n.kids || []).forEach(walk); };
  walk(t);
  return out;
}
function hrefs(t) {
  const out = [];
  const walk = (n) => { if (!n || typeof n !== "object") return; if (n.props && n.props.href !== undefined) out.push(n.props.href); (n.kids || []).forEach(walk); };
  walk(t);
  return out;
}

const DOC = {
  rules: [{ tier: 1, kind: "exposure", rule: "a canary of yours was reported as used" },
          { tier: 2, kind: "listing_contradiction", rule: "the listing contradicts a measurement" }],
  rows: [{ id: B, name: "", tier: 2, confidence: 0.7, date: "2026-12-01", why: ["listing_contradiction: listing differs"], kinds: ["listing_contradiction"], rank: 2 },
         { id: A, name: "alpha-model", tier: 1, confidence: 0.9, date: "2026-12-02", why: ["exposure: canary used"], kinds: ["exposure"], rank: 1 },
         "junk", null, { name: "no id", rank: 3, why: ["x"] },
         { id: C, name: "gamma", tier: 3, confidence: 0.3, date: "", why: "not a list", kinds: [], rank: 3 }],
  unlisted: 4, profiles: 7,
};

// ---------------------------------------------------------------- AT1 router
test("AT1: #/monitor and its two tabs; anything else BAD; #/proxy redirects once; no catalogue pane", () => {
  assert.deepStrictEqual(M.parseHash("#/monitor"), { view: "monitor", tab: null });
  assert.deepStrictEqual(M.parseHash("#/monitor/proxy"), { view: "monitor", tab: "proxy" });
  assert.deepStrictEqual(M.parseHash("#/monitor/drift"), { view: "monitor", tab: "drift" });
  for (const x of ["#/monitor/x", "#/monitor/drift/x", "#/monitor/", "#/proxy/x"]) assert.deepStrictEqual(M.parseHash(x), BAD, x);
  assert.deepStrictEqual(M.parseHash("#/proxy"), { view: "redirect", to: "#/monitor/proxy" });
  assert.notStrictEqual(M.parseHash(M.parseHash("#/proxy").to).view, "redirect", "the target never redirects");
  assert.strictEqual(M.catalogueHidden("monitor"), true);
  assert.strictEqual(M.catalogueHidden("proxy"), false, "proxy is no longer a view");
  for (const a of ["search", "next", "prev"]) assert.strictEqual(M.catalogueKeyOff(a, "monitor"), true, a);
  assert.strictEqual(M.paneForView("monitor"), null);
  assert.strictEqual(M.monitorHash("proxy"), "#/monitor/proxy");
  assert.strictEqual(M.monitorHash("drift"), "#/monitor/drift");
  assert.strictEqual(M.monitorHash("x"), "#/monitor");
  assert.strictEqual(M.monitorHash(null), "#/monitor");
  assert.strictEqual(M.switchState("monitor").shown, false);
});

test("m3: okHref takes the Monitor hashes and no other tab", () => {
  for (const x of ["#/monitor", "#/monitor/proxy", "#/monitor/drift"]) assert.ok(M.okHref(x), x);
  for (const x of ["#/monitor/x", "#/monitors", "#/monitor/drift/x"]) assert.ok(!M.okHref(x), x);
});

// ---------------------------------------------------------------- AT2 tab strip
test("AT2: monitorNextTab wraps, Home/End, unknown; monitorDefault", () => {
  const ids = M.monitor.TABS.map((t) => t.id);
  assert.deepStrictEqual(ids, ["proxy", "drift"]);
  assert.deepStrictEqual(M.monitor.TABS.map((t) => t.label), ["Proxy", "Drift & triage"]);
  assert.strictEqual(M.monitorNextTab(ids, "proxy", "ArrowRight"), "drift");
  assert.strictEqual(M.monitorNextTab(ids, "drift", "ArrowRight"), "proxy");
  assert.strictEqual(M.monitorNextTab(ids, "proxy", "ArrowLeft"), "drift");
  assert.strictEqual(M.monitorNextTab(ids, "drift", "Home"), "proxy");
  assert.strictEqual(M.monitorNextTab(ids, "proxy", "End"), "drift");
  assert.strictEqual(M.monitorNextTab(ids, "proxy", "x"), null);
  assert.strictEqual(M.monitorNextTab(ids, "nope", "ArrowRight"), null);
  assert.strictEqual(M.monitorDefault(true), "proxy");
  assert.strictEqual(M.monitorDefault(false), "drift");
  assert.strictEqual(M.monitorDefault(undefined), "drift", "n1: a failed tree read = Drift & triage");
});

// ---------------------------------------------------------------- AT3 load order
test("AT3: monitor.js loads after proxy.js and watchlist.js", () => {
  assert.ok(ORDER.indexOf("monitor.js") > ORDER.indexOf("proxy.js") && ORDER.indexOf("monitor.js") > ORDER.indexOf("watchlist.js"));
  const html = read("index.html");
  assert.ok(html.indexOf("/monitor.js") > html.indexOf("/proxy.js") && html.indexOf("/monitor.js") < html.indexOf("/workspace.js"));
});

// ---------------------------------------------------------------- AT4 triage rows
test("AT4: triageRows orders by rank, skips malformed rows, why non-array → []", () => {
  const rows = M.triageRows(DOC, "");
  assert.deepStrictEqual(rows.map((r) => r.id), [A, B, C]);
  assert.deepStrictEqual(rows[2].why, []);
  assert.deepStrictEqual(M.triageRows(null, ""), []);
  assert.deepStrictEqual(M.triageRows({ rows: "x" }, ""), []);
});

test("AT4: the filter matches name, id and why, case-insensitive; m1: the shown name via the catalogue row", () => {
  assert.deepStrictEqual(M.triageRows(DOC, "ALPHA").map((r) => r.id), [A]);
  assert.deepStrictEqual(M.triageRows(DOC, B.slice(0, 6)).map((r) => r.id), [B]);
  assert.deepStrictEqual(M.triageRows(DOC, "LISTING DIFFERS").map((r) => r.id), [B]);
  assert.deepStrictEqual(M.triageRows(DOC, "  ").map((r) => r.id), [A, B, C]);
  const rowOf = (id) => (id === B ? { model_id: B, name: "", model_hint: "beta-hint" } : null);
  assert.deepStrictEqual(M.triageRows(DOC, "beta-hint", rowOf).map((r) => r.id), [B]);
  assert.deepStrictEqual(M.triageRows(DOC, "beta-hint").map((r) => r.id), []);
});

test("AT4: triageSummary text says evidence, not a verdict", () => {
  assert.strictEqual(M.triageSummary(DOC), "7 endpoint profiles; 3 ranked; 4 with nothing to rank (evidence, not a verdict)");
  assert.strictEqual(M.triageSummary({ rows: [], unlisted: 0, profiles: 0 }), "0 endpoint profiles; 0 ranked; 0 with nothing to rank (evidence, not a verdict)");
});

test("AT4b (review M3): a 60-row document arrives paged; every page is read before filtering", async () => {
  const all = Array.from({ length: 60 }, (_, i) => ({ id: (i < 10 ? "d" : "e") + String(i).padStart(11, "0"), name: "m" + i, tier: 2,
                                                     confidence: 0.5, date: "", why: [i === 55 ? "needle here" : "x"], kinds: [], rank: i + 1 }));
  const calls = [];
  const api = async (method, url) => {
    calls.push(url);
    const q = new URLSearchParams(url.split("?")[1]);
    const off = Number(q.get("offset")), lim = Number(q.get("limit"));
    return { status: 200, data: { page: { items: all.slice(off, off + Math.min(lim, 25)), total: 60 } } };
  };
  const doc = await M.triageDocument(api, { rules: [], rows: { list: "rows", total: 60 }, unlisted: 0, profiles: 60 });
  assert.strictEqual(doc.rows.length, 60);
  assert.ok(calls.every((u) => u.startsWith("/api/analysis/triage?list=rows&")), calls.join(" "));
  assert.deepStrictEqual(M.triageRows(doc, "needle").map((r) => r.name), ["m55"]);
  assert.strictEqual(M.triageSummary(doc), "60 endpoint profiles; 60 ranked; 0 with nothing to rank (evidence, not a verdict)");
  const inline = await M.triageDocument(async () => { throw new Error("no call"); }, DOC);
  assert.strictEqual(inline.rows.length, DOC.rows.length);
  const failed = await M.triageDocument(async () => ({ status: 500, data: {} }), { rows: { list: "rows", total: 60 } });
  assert.deepStrictEqual(failed.rows, []);
});

test("AT4: renderTriage: escaped text, links only to the model's History, display names from the catalogue", () => {
  const rows = M.triageRows(DOC, "");
  const rowOf = (id) => (id === B ? { model_id: B, name: "", display_label: "public listing" } : null);
  const t = M.renderTriage(h, rows, rowOf);
  assert.deepStrictEqual(hrefs(t), rows.map((r) => M.modelHash(r.id, "history")));
  const all = texts(t);
  for (const w of ["Rank", "Tier", "Model", "Why", "Confidence", "Date", "alpha-model", "public listing", "exposure: canary used", "gamma"]) {
    assert.ok(all.includes(w), w);
  }
  const evil = M.renderTriage(h, [{ id: A, name: "a‮b<script>", tier: 1, confidence: 1, date: "x", why: ["\u0007bell"], rank: 1 }], null);
  assert.ok(!texts(evil).some((s) => /[‮\u0007]/.test(s)));
  const rules = M.renderTriageRules(h, DOC.rules);
  assert.ok(texts(rules).some((s) => s.includes("exposure")));
  assert.deepStrictEqual(hrefs(rules), []);
  assert.deepStrictEqual(hrefs(M.renderTriageRules(h, "junk")), []);
});

test("AT4: the empty states", () => {
  assert.strictEqual(M.triageEmpty({ rows: [], profiles: 0 }), "no endpoint profiles yet: probe one with + New analysis");
  assert.match(M.triageEmpty({ rows: [], profiles: 3 }), /^no profile matches a triage rule/);
  assert.strictEqual(M.triageEmpty(DOC), "");
});

// ---------------------------------------------------------------- AT5 sweep values (review B1)
test("AT5: sweepValues: blank → all_profiles; a name → provider; never both, never same_key/parallel", () => {
  assert.deepStrictEqual(M.sweepValues(""), { all_profiles: true });
  assert.deepStrictEqual(M.sweepValues("   "), { all_profiles: true });
  assert.deepStrictEqual(M.sweepValues(null), { all_profiles: true });
  assert.deepStrictEqual(M.sweepValues("openrouter"), { provider: "openrouter" });
  for (const v of [M.sweepValues(""), M.sweepValues("x")]) {
    assert.ok(!("all_profiles" in v && "provider" in v));
    for (const k of ["same_key_all_hosts", "same_key", "parallel", "repeat", "prune", "all"]) assert.ok(!(k in v), k);
  }
});

// ---------------------------------------------------------------- m2 the long poll ends with the view
test("m2: pollTriage stops when the view is gone; returns the finished document", async () => {
  let n = 0;
  const running = async () => { n++; return { status: 200, data: { state: "running" } }; };
  let alive = 3;
  const r = await M.pollTriage(running, () => alive-- > 0, () => {});
  assert.strictEqual(r, null);
  assert.strictEqual(n, 3);
  let k = 0, drawn = 0;
  const done = await M.pollTriage(async (m, url) => { assert.strictEqual(url, "/api/analysis/triage?wait=25"); k++;
    return { status: 200, data: { state: k < 2 ? "running" : "done", summary: {} } }; }, () => true, () => { drawn++; });
  assert.strictEqual(done.data.state, "done");
  assert.strictEqual(drawn, 1);
  const err = await M.pollTriage(async () => ({ status: 404, data: { error: "x" } }), () => true, () => {});
  assert.strictEqual(err.status, 404);
});

// ---------------------------------------------------------------- AT7 palette
test("AT7: palette: Monitor and Drift & triage always, Monitor: Proxy only with mll-proxy; no #/proxy hash", () => {
  const views = (g) => M.paletteItems(g, {}).filter((i) => i.kind === "view");
  const plain = views([]).map((v) => [v.label, v.hash]);
  const iw = plain.findIndex((v) => v[0] === "Discover: Unreadable models");
  assert.deepStrictEqual(plain.slice(iw + 1, iw + 3), [["Monitor", "#/monitor"], ["Monitor: Drift & triage", "#/monitor/drift"]]);
  assert.ok(!plain.some((v) => v[0] === "Monitor: Proxy"));
  const wp = views(WITH_PROXY).map((v) => [v.label, v.hash]);
  const jw = wp.findIndex((v) => v[0] === "Discover: Unreadable models");
  assert.deepStrictEqual(wp.slice(jw + 1, jw + 4), [["Monitor", "#/monitor"], ["Monitor: Proxy", "#/monitor/proxy"],
                                                   ["Monitor: Drift & triage", "#/monitor/drift"]]);
  for (const g of [[], WITH_PROXY]) {
    assert.ok(!views(g).some((v) => v.hash === "#/proxy" || v.label === "Proxy"));
    assert.ok(views(g).every((v) => M.okHref(v.hash)));
  }
});

// ---------------------------------------------------------------- AT8 proxy nested heading (source scan; n1: every heading)
test("AT8: proxy.mount draws its view heading through one helper: h3 when nested, h2 by default", () => {
  const js = read("proxy.js");
  const body = js.slice(js.indexOf("async function mount("), js.indexOf("M.proxyView = {"));
  assert.ok(/async function mount\(container, opts\)/.test(body));
  assert.ok(!/el\("h2"/.test(body), "no literal h2 left in mount");
  const heads = body.match(/el\(head, \{ text: "Proxy" \}\)/g) || [];
  assert.strictEqual(heads.length, 1, "the heading of available: false uses the helper");
  assert.ok(body.includes('M.titleTip(el, head, "Proxy", PROXY_INTRO)'), "0.43.0: the normal heading too, with its ?");
  assert.ok(/const head = opts && opts\.nested \? "h3" : "h2";/.test(body));
});

// ---------------------------------------------------------------- AT9/AT11 guards
test("AT9: monitor.js waits only through M.loading with a label", () => {
  const js = read("monitor.js");
  assert.ok(/M\.loading\([^;\n]*screen: true, label: "triage: running…"/.test(js));
  for (const w of ["setTimeout", "setInterval", "requestAnimationFrame", "innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"]) {
    assert.ok(!js.includes(w), w);
  }
  assert.ok(js.includes("wait=25") && !js.includes("wait=0"));
});

test("AT11 (review m7): no string in monitor.js, and no rendered text, says hidden/rogue/malicious/fraud", () => {
  const js = read("monitor.js");
  for (const mm of js.matchAll(/"((?:[^"\\]|\\.)*)"/g)) assert.doesNotMatch(mm[1].toLowerCase(), /hidden|rogue|malicious|fraud/, mm[1]);
  const all = [...texts(M.renderTriage(h, M.triageRows(DOC, ""), null)), ...texts(M.renderTriageRules(h, DOC.rules)),
               M.triageSummary(DOC), M.triageEmpty({ rows: [], profiles: 0 }), M.triageEmpty({ rows: [], profiles: 2 }), M.SWEEP_NOTE].join("\n");
  assert.doesNotMatch(all.toLowerCase(), /hidden|rogue|malicious|fraud/);
  assert.match(M.SWEEP_NOTE, /A keyed sweep over more than one host is refused before any plan: pick a provider, or use Commands → drift\./);
});

test("review R1: a 429 caused by triage itself adds no waiting note; another kind does", () => {
  assert.strictEqual(M.triageBusyNote("triage"), "");
  assert.ok(/^waiting: watchlist is running; showing the stored list/.test(M.triageBusyNote("watchlist")));
});

test("review R2: summary, rows and table agree on what a row is (a model ID)", () => {
  const doc = { rows: [{ id: "abcdef012345", rank: 1 }, { id: "not-hex", rank: 2 }], profiles: 2, unlisted: 0 };
  assert.strictEqual(M.triageRows(doc, "").length, 1);
  assert.ok(M.triageSummary(doc).includes("; 1 ranked;"));
  assert.strictEqual(M.triageEmpty({ rows: [{ id: "x" }], profiles: 1 }), "no profile matches a triage rule (evidence, not a verdict)");
});
