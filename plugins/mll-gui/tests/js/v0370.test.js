// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.37.0: Probe all (P5/P6), Free | Anonymous sub-tabs with one column set (G1/G2), the shared
// "On the map" link (G3), Check without a key (C2), the endpoints view switch (G4), the map highlight (G5) and input
// tooltips without "(models.dev)" (G6).
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const path = require("path");
const { M, h, STATIC } = require("./load.js");
require(path.join(STATIC, "endpoints.js"));
require(path.join(STATIC, "palette.js"));

const read = (f) => fs.readFileSync(path.join(STATIC, f), "utf8");
const A = "aaaaaaaaaaaa", B = "bbbbbbbbbbbb";
function find(n, pred, out = []) {
  if (!n || typeof n !== "object") return out;
  if (n.props && pred(n)) out.push(n);
  for (const k of n.kids || []) find(k, pred, out);
  return out;
}
const sv = (tag, props, ...kids) => h(tag, props, ...kids);
function mem() { const m = new Map(); return { getItem: (k) => (m.has(k) ? m.get(k) : null), setItem: (k, v) => m.set(k, String(v)) }; }

// ---------------------------------------------------------------- P5/P6 Probe all
test("P5: the Use my key switch is kept per browser, off by default; a broken storage reads off", () => {
  const N = M.newAnalysis, s = mem();
  assert.strictEqual(N.keyedStored(s), false);
  N.saveKeyed(s, true);
  assert.strictEqual(s.getItem(N.KEYED_KEY), "on");
  assert.strictEqual(N.keyedStored(s), true);
  N.saveKeyed(s, false);
  assert.strictEqual(N.keyedStored(s), false);
  assert.strictEqual(N.keyedStored({ getItem: () => { throw new Error("x"); } }), false);
  assert.strictEqual(N.keyedStored(null), false);
});

test("P5: the parts query and a part's plan body: never the lines; hosts only with the key, sorted", () => {
  const N = M.newAnalysis;
  assert.strictEqual(N.probeAllQuery(false, []), "/api/probe-all?keyed=0");
  assert.strictEqual(N.probeAllQuery(true, ["https://b:443", "http://a:80"]), "/api/probe-all?keyed=1&host=https%3A%2F%2Fb%3A443&host=http%3A%2F%2Fa%3A80");
  // 0.40.0 (core 0.60.0): no chat_check and no hosts in the body: ticks are stored bindings, the chat check is automatic
  const anon = N.probeAllBody({ keyed: false, chat: true, hosts: new Set(["x"]), doc: { digest: "d1" } }, 2, ["w"]);
  assert.deepStrictEqual(anon, { keyed: false, part: 2, digest: "d1", acks: ["w"] });
  const keyed = N.probeAllBody({ keyed: true, chat: false, hosts: new Set(["https://b:443", "https://a:443"]), doc: { digest: "d2" } }, 1);
  assert.deepStrictEqual(keyed, { keyed: true, part: 1, digest: "d2", acks: [] });
  assert.ok(!("lines" in keyed) && !("targets_text" in keyed));
});

test("P5: the summary says how many lines go with and without the key, what was skipped and why", () => {
  const t = M.newAnalysis.probeAllSummary({ profiles: 7, parts: [{ kind: "anonymous", count: 3 }, { kind: "anonymous", count: 1 }, { kind: "keyed", count: 2 }],
                                            skipped: { imported: 1, duplicate: 0, unclean: 2 }, key_elsewhere: 1, key_vendor: "openai" });
  assert.ok(t.startsWith("7 endpoint profiles: 4 probed without a key in 2 parts, 2 with your key in 1 part"), t);
  assert.ok(t.includes("Skipped: 1 imported only (never measured by mll), 2 a location that cannot be sent to"));
  assert.ok(!t.includes("0 duplicates"));
  assert.ok(t.includes("Your key looks like a openai key"));
  assert.strictEqual(M.newAnalysis.probeAllSummary(null), "");
});

test("P5: #/new/all opens Probe all; the palette names it; the link is allowed", () => {
  assert.deepStrictEqual(M.parseHash("#/new/all"), { view: "new", mode: "all" });
  assert.ok(M.okHref("#/new/all") && !M.okHref("#/new/other"));
  assert.ok(M.newAnalysis.MODES.some((m) => m.id === "all" && m.label === "Probe all"));
  assert.ok(read("palette.js").includes('{ id: "view-probe-all", label: "Probe all", hash: "#/new/all" }'));
  assert.ok(read("workspace.js").includes("M.newAnalysis.mount(work(), r.mode)"));
});

test("P6: the list form's chat check goes only with --no-key", () => {
  const N = M.newAnalysis;
  const withKey = N.listPlanBody({ targets_text: "x m\n", chat_check: true }, []);
  assert.ok(!("chat_check" in withKey.values));
  const noKey = N.listPlanBody({ targets_text: "x m\n", no_key: true, chat_check: true }, []);
  assert.strictEqual(noKey.values.chat_check, true);
});

test("P5: a keyed part is always planned first (the step button never offers Run now for it)", () => {
  const na = read("newanalysis.js");
  assert.ok(na.includes('canSkip: p.kind !== "keyed"'));
  assert.ok(read("stepbutton.js").includes('canSkip: kind === "plan" && o.canSkip !== false'));
  assert.ok(na.includes('route: "/api/probe-all/plan"'));
});

// ---------------------------------------------------------------- G1/G2 Free | Anonymous
const OFFER = { model: "a/b:free", source: "openrouter", provider: "P", basis: "free_id", status: "current", last_checked: "2026-12-08T09:00:00Z",
                endpoint: "https://or.example/api/v1", context: 8192, usable: { status: "yes", at: "2026-12-08" } };
const COLS = ["Model", "Context", "Inputs", "Last check", "Actions"];   // 2026-12-22: was 11
const heads = (t) => find(t, (n) => n.tag === "th").map((n) => n.props.text);

test("G1: two sub-tabs, Free and Anonymous; #/discover/free/anonymous is a route and an allowed link", () => {
  assert.deepStrictEqual(M.SUBTABS.map((t) => t.id), ["free", "anonymous"]);
  const r = (x) => M.parseHash(x);
  assert.deepStrictEqual(r("#/discover/free/anonymous"), { view: "discover", tab: "free", sub: "anonymous" });
  assert.deepStrictEqual(r("#/discover/free/free"), { view: "discover", tab: "free", sub: "free" });
  assert.strictEqual(r("#/discover/watchlist/anonymous").view, "error");
  assert.ok(M.okHref("#/discover/free/anonymous") && M.okHref("#/discover/free/free") && !M.okHref("#/discover/watchlist/anonymous"));
  assert.strictEqual(M.subtabHash("anonymous"), "#/discover/free/anonymous");
  assert.strictEqual(M.subtabHash("free"), "#/discover/free");
  assert.strictEqual(M.nextSubtab("free", "ArrowRight"), "anonymous");
  assert.strictEqual(M.nextSubtab("free", "ArrowLeft"), "anonymous");
  assert.strictEqual(M.nextSubtab("anonymous", "Home"), "free");
  assert.strictEqual(M.nextSubtab("free", "x"), null);
  const free = read("free.js");        // 0.42.0: the strip (tablist, tabs) is M.subTabs', tested in v0420
  assert.ok(/M\.subTabs\(el, \{ id: "free"/.test(free) && free.includes('role: "tabpanel"'));
});

test("G2: Free and Anonymous tables have the same columns, in one order", () => {
  assert.deepStrictEqual(M.COLUMNS, COLS);
  const doc = { saved: [{ id: A, name: "kept", model: "a/b", host: "gw" }], offers: [OFFER],
                anonymous: [{ model: "all", provider: "ovh", source: "tiers", anonymous: "documented", status: "current" }] };
  const ft = M.renderRows(h, M.freeTabRows(doc, doc.offers, {}, () => null), () => null, sv, {});
  const at = M.renderRows(h, M.anonTabRows(doc, [], {}), () => null, sv, {});
  assert.deepStrictEqual(heads(ft), COLS);
  assert.deepStrictEqual(heads(at), COLS);
  for (const fn of [M.renderFree(h, [OFFER]), M.renderSaved(h, M.savedFree(doc), () => null, sv), M.renderAnon(h, M.anonRows(doc, []), () => null, sv)]) {
    assert.deepStrictEqual(heads(fn), COLS);
  }
  // an offer row fills every offer column
  const r = M.fromOffer(OFFER);
  assert.deepStrictEqual([r.where, r.source, r.provider, r.context, r.last_checked, r.status, r.usable],
                         ["https://or.example/api/v1", "openrouter", "P", "8192", "2026-12-08", "current", "yes (2026-12-08)"]);
});

test("G2: the Free tab lists saved models first, then the filtered offers; Anonymous filters its offer rows too", () => {
  const doc = { saved: [{ id: A, name: "kept", model: "a/b", host: "gw" }],
                offers: [OFFER, Object.assign({}, OFFER, { model: "c/d:free", provider: "Q" })] };
  const rows = M.freeTabRows(doc, doc.offers, { provider: "Q" }, () => null);
  assert.deepStrictEqual(rows.map((r) => [r.id, r.model]), [[null, "c/d:free"]]);      // 0.43.0: a saved row has a provider and follows the filter
  const named = () => ({ provider: { name: "Q" }, updated_at: "2026-12-14T01:00:00Z" });
  assert.deepStrictEqual(M.freeTabRows(doc, doc.offers, { provider: "Q" }, named).map((r) => [r.id, r.model]), [[A, "a/b"], [null, "c/d:free"]]);
  assert.deepStrictEqual(M.freeTabRows(doc, doc.offers, {}, () => null).map((r) => r.id), [A, null, null]);
  const an = { offers: [Object.assign({}, OFFER, { nokey: { outcome: "answered" } }), Object.assign({}, OFFER, { model: "x", provider: "Q", nokey: { outcome: "answered" } })] };
  assert.deepStrictEqual(M.anonTabRows(an, [], { provider: "Q" }).map((r) => r.model), ["x"]);
  assert.deepStrictEqual(M.anonTabRows(an, [], {}).map((r) => r.model), ["a/b:free", "x"]);
  // an anonymous offer keeps its actions (Check, and Probe in the menu)
  const t = M.renderRows(h, M.anonTabRows(an, [], {}), null, null, {});
  assert.strictEqual(find(t, (n) => n.tag === "button" && n.props["data-act"] === "menu").length, 2);
});

test("G2: Labels: Free before Anonymous; a refused anonymous check says a key is needed, never mixed words", () => {
  const t = M.renderRows(h, [M.fromOffer(Object.assign({}, OFFER, { nokey: { outcome: "answered", at: "2026-12-08" } }))], null, null, {});
  assert.deepStrictEqual(find(t, (n) => n.props.class === "badge").map((n) => n.props.text), ["Free", "Anonymous"]);
  const rt = M.renderRows(h, [M.fromOffer(Object.assign({}, OFFER, { nokey: { outcome: "refused", at: "2026-12-09" } }))], null, null, {});
  const cell = find(rt, (n) => n.tag === "td" && String(n.props.text).startsWith("needs a key"))[0];
  assert.ok(cell && cell.props.title.includes("refused"));
});

// ---------------------------------------------------------------- G3 On the map
test("G3: one On the map link, in the Actions column of Free, Anonymous and the Watchlist", () => {
  const link = M.onMapLink(h, A);
  assert.deepStrictEqual([link.tag, link.props.href, link.props.text, link.props.class], ["a", "#/models/map/" + A, "On the map", "map-link"]);
  assert.strictEqual(link.props.title, M.ON_MAP_TITLE);
  assert.strictEqual(M.onMapLink(h, "nope"), null);
  const last = (t) => { const tr = find(t, (n) => n.tag === "tr")[1]; return tr.kids[tr.kids.length - 1]; };
  const ft = M.renderSaved(h, [{ id: A, name: "kept", model: "a/b", host: "gw" }], () => null, sv);
  assert.ok(find(last(ft), (n) => n.props.class === "map-link").length === 1);
  const at = M.renderAnon(h, [{ model: "m", where: "w", title: "t", saved: [], id: B, name: "n", free: false }], () => null, sv);
  assert.ok(find(last(at), (n) => n.props.class === "map-link").length === 1);
  const wt = M.renderWatchlist(h, M.watchlistRows({ rows: [{ id: A, name: "x", kind: "endpoint", categories: ["cyber"], confidence: 0.5, date: "2026-12-08", items: [] }] }, {}));
  const wl = find(wt, (n) => n.props.class === "map-link");
  assert.strictEqual(wl.length, 1);
  assert.strictEqual(wl[0].props.title, M.ON_MAP_TITLE);
  assert.ok(!read("watchlist.js").includes('text: "On the map"') && !read("free.js").includes('text: "On the map"'));
});

// ---------------------------------------------------------------- C2 Check without a key
test("C2: Check says what it sends: keyed, known anonymous, no key = the anonymous check, needs a key = no button", () => {
  const keyed = M.checkControl(OFFER, true);
  assert.deepStrictEqual([keyed.text, keyed.none], ["Check", undefined]);
  assert.ok(keyed.title.includes("with your key"));
  const anon = M.checkControl(Object.assign({}, OFFER, { anonymous: "documented" }), true);
  assert.ok(anon.text === "Check" && anon.title.includes("no credentials"));
  const nokey = M.checkControl(OFFER, false);
  assert.strictEqual(nokey.text, "Check");
  assert.ok(nokey.title.includes("anonymous check"));
  const needs = M.checkControl(Object.assign({}, OFFER, { source: "tiers", facts: { needs_key: true } }), false);
  assert.deepStrictEqual([needs.text, needs.none], ["needs a key", true]);
  assert.ok(needs.title.includes("MODELLENS_API_KEY"));
  // a tier that needs a key but is known anonymous is not refused
  assert.strictEqual(M.checkControl(Object.assign({}, OFFER, { facts: { needs_key: true }, anonymous: "measured" }), false).text, "Check");
  assert.strictEqual(M.checkControl(Object.assign({}, OFFER, { status: "gone" }), false), null);
  // unknown key state = the 0.35.0 keyed wording
  assert.strictEqual(M.checkControl(OFFER, undefined).text, "Check");
  const t = M.renderRows(h, [M.fromOffer(Object.assign({}, OFFER, { facts: { needs_key: true }, source: "tiers" }))], null, null, { keySet: false });
  assert.strictEqual(find(t, (n) => n.tag === "button" && n.props["data-act"] === "main").length, 0);
  assert.strictEqual(find(t, (n) => n.props.text === "needs a key").length, 1);
});

// ---------------------------------------------------------------- G4 endpoints view switch
test("G4: Cards/Table is one role=switch with track and knob, as the Statistics switch; the stored key is unchanged", () => {
  const ep = read("endpoints.js");
  const i = ep.indexOf('id: "ep-view-switch"');
  assert.ok(i > 0);
  const block = ep.slice(i - 200, i + 700);
  assert.ok(block.includes('class: "switch", role: "switch"') && block.includes('class: "track"') && block.includes('class: "knob"'));
  assert.ok(!ep.includes('role: "radiogroup", "aria-label": "endpoints view"'));
  assert.strictEqual(M.ENDPOINTS_VIEW_KEY, "mll-gui.endpoints.view");
});

// ---------------------------------------------------------------- G5 map highlight
function fakeNode(attrs, cls) {
  const set = new Set(cls || []);
  return { attrs, getAttribute: (k) => (k in attrs ? attrs[k] : null), classList: { toggle: (c, on) => (on ? set.add(c) : set.delete(c)), has: (c) => set.has(c) },
           closest() { return this; } };
}
test("G5: a country's bar lights its shape and a shape lights its bar; leaving clears it", () => {
  const de = fakeNode({ "data-cc": "DE" }), us = fakeNode({ "data-cc": "US" });
  const barDe = fakeNode({ "data-search": "de" }), barUs = fakeNode({ "data-search": "US" });
  const wrap = { querySelectorAll: () => [de, us, barDe, barUs] };
  assert.strictEqual(M.hlCode(barDe), "DE");
  assert.strictEqual(M.hlCode(null), "");
  assert.strictEqual(M.mapHighlight(wrap, "DE"), 2);
  assert.ok(de.classList.has("hl") && barDe.classList.has("hl") && !us.classList.has("hl"));
  const p = M.hlProps();
  p.onmouseover({ currentTarget: wrap, target: us });
  assert.ok(us.classList.has("hl") && barUs.classList.has("hl") && !de.classList.has("hl"));
  p.onmouseout({ currentTarget: wrap, target: us, relatedTarget: null });
  assert.ok(![de, us, barDe, barUs].some((n) => n.classList.has("hl")));
  assert.strictEqual(typeof p.onfocusin, "function");
  // the counted shapes carry their code; the wrap carries the handlers
  const world = { viewBox: "0 0 10 10", countries: [{ cc: "DE", name: "Germany", d: "M0 0" }, { cc: "FR", name: "France", d: "M1 1" }] };
  const doc = { by_country: [{ value: "DE", endpoints: ["a"] }], endpoints: 1 };
  const node = M.renderStats(h, doc, () => {}, { svg: sv, world });
  assert.deepStrictEqual(find(node, (n) => n.props["data-cc"]).map((n) => n.props["data-cc"]), ["DE"]);
  const w = find(node, (n) => n.props.class === "ep-map-wrap")[0];
  assert.ok(w && typeof w.props.onmouseover === "function" && typeof w.props.onfocusout === "function");
  assert.ok(read("app.css").includes(".ep-country.hl") && read("app.css").includes(".ep-bar.hl"));
});

// ---------------------------------------------------------------- G6 input tooltips
test("G6: input tooltips never name models.dev; measured and chat sources stay", () => {
  assert.strictEqual(M.inputLabel({ kind: "image", state: "yes", source: "models.dev" }), "Input: image");
  assert.strictEqual(M.inputLabel({ kind: "audio", state: "no", source: "measured" }), "Input: no audio (measured)");
  assert.strictEqual(M.inputLabel({ kind: "text", state: "yes", source: "chat" }), "Input: text (chat)");
});

test("browser check: a missing value reads '-'; Probe all's key hint follows the switch; key hosts one per line", () => {
  const t = M.renderRows(h, [M.fromSaved({ id: A, name: "kept", model: "a/b", host: "gw" }, () => null)], () => null, sv, {});
  const tds = find(t, (n) => n.tag === "td" && n.props.text === "-");
  assert.ok(tds.length >= 2);      // context and last check
  const na = read("newanalysis.js");
  // 0.40.0 (core 0.60.0): no Use my key switch any more; a tick is stored (`mll keys bind`)
  assert.ok(!na.includes("Use my key\"") && na.includes("A tick is kept (`mll keys bind`)"));
  assert.ok(read("newanalysis.js").includes("el(\"tr\", { class: \"pa-host-row\" }"));   // one table row per host
});

test("review n3: the Free/Anonymous panel is named by its selected tab", () => {
  const free = read("free.js");
  assert.ok(free.includes('"aria-labelledby": "free-tab-" + st.sub')
            && free.includes('panel.setAttribute("aria-labelledby", "free-tab-" + st.sub)'));
});

// 0.57.0 screenshots: the key hosts one per row in an outlined table, with a Tick all switch
test("owner: Tick all ticks exactly the offered hosts and nothing else; off clears", () => {
  const N = M.newAnalysis;
  const kh = [{ origin: "https://a:443", profiles: 2 }, { origin: "https://b:443", profiles: 1 }];
  const on = N.tickAll(kh, true);
  assert.deepStrictEqual(Array.from(on).sort(), ["https://a:443", "https://b:443"]);
  assert.strictEqual(N.tickAll(kh, false).size, 0);
  assert.strictEqual(N.allTicked(on, kh), true);
  assert.strictEqual(N.allTicked(new Set(["https://a:443"]), kh), false);
  assert.strictEqual(N.allTicked(new Set(), []), false);
  // 0.40.0 (core 0.60.0): a tick is a stored binding, so the body names no host; never a same-key-all-hosts flag
  const b = N.probeAllBody({ keyed: true, chat: false, hosts: on, doc: { digest: "d" } }, 1);
  assert.ok(!("hosts" in b));
  assert.ok(!("same_key" in b) && !("same_key_all_hosts" in b));
});

test("owner: the host list is a table inside an outlined box with a Tick all switch", () => {
  const na = fs.readFileSync(path.join(STATIC, "newanalysis.js"), "utf8");
  assert.match(na, /class: "pa-host-box"/);
  assert.match(na, /class: "pa-host-table"/);
  assert.match(na, /id: "pa-tick-all", text: "Tick all"/);
  const css = fs.readFileSync(path.join(STATIC, "app.css"), "utf8");
  assert.match(css, /\.pa-host-box \{[^}]*border: 1px solid var\(--line\)/);
});
