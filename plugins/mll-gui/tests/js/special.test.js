// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.10.0: the Special view's page side. parseHash for #/special and its tabs, #/free
// unchanged; okHref; the tab strip's key moves; watchlistRows filters keeping the server's order; renderWatchlist and
// renderRules over the escaping corpus (text nodes only, links only #/model/<hex12> and #/models/map/<hex12>, a report URL never an
// href); the palette's VIEWS order and hashes.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const path = require("path");
const { M, h, STATIC } = require("./load.js");
require(path.join(STATIC, "palette.js"));

const ID = "3f9a1c22b7e0";
const ID2 = "aaaaaaaaaaa1";
const BAD = { view: "error", error: "not a valid link" };
const BIDI = /[\u202a-\u202e\u2066-\u2069\u200b-\u200f\u2028\u2029\ufeff\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/;
const CORPUS = ["<script>alert(1)</script>", "javascript:alert(1)", "a\u202eevil\u2066x", "zero\u200bwidth",
                "x".repeat(70000), ID, "https://example.test/report", "\u0007\u001b[31m", "", 7, null];

function item(cat, sig, text) {
  return { category: cat, signal: sig, text, source: "model_card:title", confidence: 0.7, date: "2026-11-21" };
}
const ROWS = [
  { id: ID, name: "x-abliterated", kind: "file", categories: ["abliterated"], confidence: 0.8, date: "2026-11-25",
    items: [item("abliterated", "name", "token 'abliterated' in identity.name 'x-abliterated'")] },
  { id: ID2, name: "cyber-m", kind: "endpoint", categories: ["cyber", "resale"], confidence: 0.7, date: "2026-11-24",
    items: [item("cyber", "name", "token 'cyber' in identity.name 'cyber-m'"), item("resale", "indicator", "listed below")] },
  { id: "bbbbbbbbbbb2", name: "edited", kind: "file", categories: ["weight_edited"], confidence: 1.0, date: "2026-11-01",
    items: [item("weight_edited", "forensics", "surgical vs aaaaaaaaaaa1")] },
];
const RULES = { watchlist_version: 1,
  categories: [{ id: "cyber", title: "cybersecurity / offensive capability", signals: ["name", "tag"], tokens: ["cyber", "red team"],
                 confidence: { name: 0.6, tag: 0.7 } },
               { id: "weak_guardrails", title: "weak guardrails measured", signals: ["measured"], refusal_rate_max: 0.4 },
               { id: "reported", title: "reported in abuse", signals: ["name"], confidence: 0.5 },
               { id: "resale", title: "suspicious resale", signals: ["indicator"], indicators: ["price_below_reference", "substitution"] }],
  reports: [{ publisher: "Example CERT", title: "Abuse of hosted models", url: "https://example.test/report", date: "2026-11-20",
              models: ["deepseek-v4-pro"], note: null, origin: "user" }],
  overlay: { path: "/h/watchlist.yaml", state: "applied", tokens: 0, reports: 1, reason: null } };

function walk(node, visit) {
  if (typeof node === "string") { visit({ text: node }); return; }
  if (!node || typeof node !== "object") return;
  visit(node);
  for (const k of node.kids || []) walk(k, visit);
}

function hrefs(tree) {
  const out = [];
  walk(tree, (n) => { if (n.props && n.props.href !== undefined) out.push(n.props.href); });
  return out;
}

function texts(tree) {
  const out = [];
  walk(tree, (n) => {
    if (n.text !== undefined) out.push(n.text);
    for (const v of Object.values(n.props || {})) if (typeof v === "string") out.push(v);
  });
  return out;
}

// ---------------------------------------------------------------- G1: routes
test("AT7: #/special and its tabs parse; #/special/x is bad; #/free is unchanged", () => {
  // 0.24.0: the Special links are replaced once by Discover's tabs and the catalogue's Special filter
  assert.deepStrictEqual(M.parseHash("#/special"), { view: "redirect", to: "#/models/list/special" });   // 0.25.0
  assert.deepStrictEqual(M.parseHash("#/special/catalogue"), { view: "redirect", to: "#/models/list/special" });
  assert.deepStrictEqual(M.parseHash("#/special/free"), { view: "redirect", to: "#/discover/free" });
  assert.deepStrictEqual(M.parseHash("#/special/watchlist"), { view: "redirect", to: "#/discover/watchlist" });
  assert.deepStrictEqual(M.parseHash("#/special/x"), BAD);
  assert.deepStrictEqual(M.parseHash("#/special/free/x"), BAD);
  assert.deepStrictEqual(M.parseHash("#/special/"), BAD);
  assert.deepStrictEqual(M.parseHash("#/free"), { view: "redirect", to: "#/discover/free" });
  assert.deepStrictEqual(M.parseHash("#/free/x"), BAD);
  for (const ok of ["#/special", "#/special/catalogue", "#/special/free", "#/special/watchlist", "#/free", "#/model/" + ID + "/actions"]) assert.ok(M.okHref(ok), ok);
  for (const no of ["#/special/x", "#/special/", "#/specials", "#/special/free/x", "https://example.test/"]) assert.ok(!M.okHref(no), no);
});

test("AT7: the tab strip's key moves (DOM-free): ←/→ wrap, Home/End, anything else is nothing", () => {
  // 0.24.0: the strip is Discover's (discover.js; was special.js), same behaviour
  const ids = M.discover.TABS.map((t) => t.id);
  assert.deepStrictEqual(ids, ["endpoints", "free", "watchlist", "opaque"]);   // 0.38.0: opaque
  assert.strictEqual(M.discoverNextTab(ids, "endpoints", "ArrowRight"), "free");
  assert.strictEqual(M.discoverNextTab(ids, "free", "ArrowRight"), "watchlist");
  assert.strictEqual(M.discoverNextTab(ids, "opaque", "ArrowRight"), "endpoints");
  assert.strictEqual(M.discoverNextTab(ids, "endpoints", "ArrowLeft"), "opaque");
  assert.strictEqual(M.discoverNextTab(ids, "watchlist", "Home"), "endpoints");
  assert.strictEqual(M.discoverNextTab(ids, "free", "End"), "opaque");
  assert.strictEqual(M.discoverNextTab(ids, "free", "Enter"), null);
  assert.strictEqual(M.discoverNextTab(ids, "nope", "ArrowRight"), null);
  assert.strictEqual(M.discoverHash("watchlist"), "#/discover/watchlist");
});

// ---------------------------------------------------------------- G3: rows and renderers
test("AT7: watchlistRows filters by category and kind and keeps the server's order", () => {
  const doc = { rows: ROWS };
  assert.deepStrictEqual(M.watchlistRows(doc, {}).map((r) => r.id), [ID, ID2, "bbbbbbbbbbb2"]);
  assert.deepStrictEqual(M.watchlistRows(doc, { category: "cyber" }).map((r) => r.id), [ID2]);
  assert.deepStrictEqual(M.watchlistRows(doc, { category: "resale" }).map((r) => r.id), [ID2]);
  assert.deepStrictEqual(M.watchlistRows(doc, { kind: "file" }).map((r) => r.id), [ID, "bbbbbbbbbbb2"]);
  assert.deepStrictEqual(M.watchlistRows(doc, { kind: "file", category: "weight_edited" }).map((r) => r.id), ["bbbbbbbbbbb2"]);
  assert.deepStrictEqual(M.watchlistRows(doc, { category: "nope" }), []);
  assert.deepStrictEqual(M.watchlistRows({}, {}), []);
  assert.deepStrictEqual(M.watchlistRows({ rows: [null, 1, "x", { id: ID }] }, {}).length, 1);
  assert.deepStrictEqual(M.watchlistCategories(doc), ["abliterated", "cyber", "resale", "weight_edited"]);
  assert.deepStrictEqual(M.whyLines(ROWS[1]), ["cyber/name: token 'cyber' in identity.name 'cyber-m' [model_card:title]",
                                               "resale/indicator: listed below [model_card:title]"]);
});

test("AT7: renderWatchlist links only #/model/<id> and #/map/<id>; text nodes only", () => {
  const t = M.renderWatchlist(h, ROWS);
  assert.deepStrictEqual(hrefs(t), [`#/model/${ID}`, `#/models/map/${ID}`, `#/model/${ID2}`, `#/models/map/${ID2}`,
                                    "#/model/bbbbbbbbbbb2", "#/models/map/bbbbbbbbbbb2"]);
  const all = texts(t).join("\n");
  assert.match(all, /x-abliterated/);
  assert.match(all, /cyber, resale/);
  assert.match(all, /surgical vs aaaaaaaaaaa1/);
  // a row whose id is not a model id gets no link at all
  assert.deepStrictEqual(hrefs(M.renderWatchlist(h, [{ ...ROWS[0], id: "../x" }])), []);
  assert.deepStrictEqual(hrefs(M.renderWatchlist(h, [{ ...ROWS[0], id: "https://e.test" }])), []);
});

test("AT7: renderRules never makes a report URL a link", () => {
  const t = M.renderRules(h, RULES);
  assert.deepStrictEqual(hrefs(t), []);
  const all = texts(t).join("\n");
  assert.match(all, /https:\/\/example\.test\/report/);
  assert.match(all, /cyber, red team/);
  assert.match(all, /refusal_rate_max: 0\.4/);
  assert.match(all, /price_below_reference, substitution/);
  assert.match(all, /applied/);
  assert.doesNotMatch(all.toLowerCase(), /hidden|rogue|malicious|fraud/);
  assert.deepStrictEqual(hrefs(M.renderRules(h, null)), []);
});

test("AT7: every corpus string through both renderers: no raw control or bidi character, no foreign href", () => {
  for (const s of CORPUS) {
    const rows = [{ id: s, name: s, kind: s, categories: [s], confidence: s, date: s,
                    items: [{ category: s, signal: s, text: s, source: s, confidence: s, date: s }] },
                  { id: ID, name: s, kind: s, categories: s, confidence: 0.5, date: s, items: s }];
    const rules = { watchlist_version: s, categories: [{ id: s, title: s, signals: [s], tokens: [s], confidence: { name: s, tag: s },
                                                         refusal_rate_max: s, indicators: [s], edit_types: s }, s],
                    reports: [{ publisher: s, title: s, url: s, date: s, models: [s], note: s, origin: s }, s],
                    overlay: { path: s, state: s, tokens: s, reports: s, reason: s } };
    for (const [tree, where] of [[M.renderWatchlist(h, M.watchlistRows({ rows }, {})), "watchlist"], [M.renderRules(h, rules), "rules"]]) {
      walk(tree, (n) => {
        const ts = [];
        if (n.text !== undefined) ts.push(n.text);
        for (const [k, v] of Object.entries(n.props || {})) {
          if (typeof v === "string") ts.push(v);
          if (k === "href") assert.match(v, /^#\/(model|models\/map)\/[0-9a-f]{12}$/, where);
        }
        for (const t of ts) {
          assert.ok(!BIDI.test(t), `${where}: raw control/bidi/zero-width character`);
          assert.ok(t.length <= M.MAX_TEXT + 40, `${where}: text not cut (${t.length})`);
        }
      });
    }
    const links = [`#/model/${ID}`, `#/models/map/${ID}`];
    assert.deepStrictEqual(hrefs(M.renderWatchlist(h, M.watchlistRows({ rows }, {}))), s === ID ? [...links, ...links] : links);
  }
});

// ---------------------------------------------------------------- G1: the palette's views
test("AT7: palette VIEWS: Map, Workbench, Special and its tabs, Commands with their hashes", () => {
  const shown = M.paletteFilter(M.paletteItems([], {}), "");
  const views = shown.filter((i) => i.kind === "view");
  assert.deepStrictEqual(views.map((i) => [i.label, i.hash]),
    [["Models", "#/models"], ["Map", "#/models/map"], ["List", "#/models/list"],   // 0.25.0: Models (was Map, Workbench)
     ["Discover", "#/discover"], ["Discover: Endpoints", "#/discover/endpoints"],
     ["Discover: Free", "#/discover/free"], ["Discover: Watchlist", "#/discover/watchlist"],
     ["Discover: Unreadable models", "#/discover/opaque"],
     ["Monitor", "#/monitor"], ["Monitor: Drift & triage", "#/monitor/drift"],   // 0.29.0: Monitor
     ["Special models in the catalogue", "#/models/list/special"],   // 0.24.0
     ["Prompt sets", "#/prompts"],     // 0.19.0
     ["New analysis", "#/new"], ["Probe all", "#/new/all"], ["Status", "#/status"], ["Commands", "#/commands"]]);   // 0.23.0: was Advanced
  assert.ok(views.every((v) => M.okHref(v.hash)));
  assert.strictEqual(shown.findIndex((i) => i.kind === "action"), 16);   // 0.38.0: + Discover: Unreadable models; 0.37.0: + Probe all; 0.29.0: + Monitor, Monitor: Drift & triage
});

// ---------------------------------------------------------------- 0.11.0: listing rows
const OFFER = { source: "openrouter", model: "stub/cyber-helper:free", provider: "Nvidia", endpoint: "openrouter",
                target: "openrouter", basis: "free_id", pin: "nvidia", status: "current", last_seen: "2026-11-27",
                price_in: "0", price_out: "0", first_seen: "2026-11-27T00:00:00+00:00" };   // a `free list` offer
function listingRow(over) {
  const li = { source: OFFER.source, model: OFFER.model, provider: OFFER.provider, endpoint: OFFER.endpoint,
               target: OFFER.target, basis: OFFER.basis, pin: OFFER.pin, status: OFFER.status, last_seen: OFFER.last_seen,
               probe: "mll probe openrouter --model stub/cyber-helper:free --route-pref pin:nvidia", ...(over || {}) };
  return { id: null, listing: li, name: li.model, kind: "listing", categories: ["cyber"], confidence: 0.6,
           date: "2026-11-27", items: [{ category: "cyber", signal: "name", source: "free:openrouter", confidence: 0.6,
                                         date: "2026-11-27", text: "token 'cyber' in listing id 'stub/cyber-helper:free'" }] };
}
function buttons(tree) {
  const out = [];
  walk(tree, (n) => { if (n.tag === "button") out.push(n); });
  return out;
}

test("AT7 (0.11.0): watchlistRows filters kind listing", () => {
  const doc = { rows: [...ROWS, listingRow(), listingRow({ model: "x/abliterated", status: "gone", probe: null })] };
  assert.deepStrictEqual(M.watchlistRows(doc, { kind: "listing" }).map((r) => r.listing.model),
                         ["stub/cyber-helper:free", "x/abliterated"]);
  assert.strictEqual(M.watchlistRows(doc, { kind: "listing", category: "cyber" }).length, 2);
  assert.deepStrictEqual(M.watchlistRows(doc, { kind: "file" }).map((r) => r.id), [ID, "bbbbbbbbbbb2"]);
  assert.strictEqual(M.watchlistRows(doc, {}).length, 5);
});

test("AT7 (0.11.0): listing rows have no href; Check and Probe only with listing.probe, equal to probeValues of the offer", () => {
  const live = listingRow();
  const t = M.renderWatchlist(h, [...ROWS, live, listingRow({ status: "gone", probe: null }), listingRow({ probe: null }),
                                  listingRow({ status: "gone" }), listingRow({ model: "all" })]);
  assert.deepStrictEqual(hrefs(t), [`#/model/${ID}`, `#/models/map/${ID}`, `#/model/${ID2}`, `#/models/map/${ID2}`,
                                    "#/model/bbbbbbbbbbb2", "#/models/map/bbbbbbbbbbb2"]);
  assert.deepStrictEqual(buttons(t).map((b) => [b.props.text, b.props["data-act"], b.props["data-i"]]), [["Check", "main", "3"], ["⋯", "menu", "3"]]);
  assert.deepStrictEqual(M.listingProbe(live), M.probeValues(OFFER));
  assert.deepStrictEqual(M.listingProbe(live), { base_url: "openrouter", model: "stub/cyber-helper:free",
                                                  route_pref: ["pin:nvidia"] });
  assert.strictEqual(M.listingProbe(listingRow({ probe: null })), null);
  assert.strictEqual(M.listingProbe(listingRow({ status: "gone" })), null);
  assert.strictEqual(M.listingProbe(ROWS[0]), null);
  assert.strictEqual(M.listingProbe({ ...live, kind: "file" }), null);
  const all = texts(t).join("\n");
  assert.match(all, /listing: openrouter via Nvidia \(current\)/);
  assert.match(all, /listing: openrouter via Nvidia \(gone\)/);
  assert.doesNotMatch(all.toLowerCase(), /hidden|rogue|malicious|fraud/);
});

test("AT7 (0.11.0): listing rows over the escaping corpus: text nodes only, no foreign href, no raw control character", () => {
  for (const s of CORPUS) {
    const rows = [{ id: s, kind: "listing", name: s, categories: [s], confidence: s, date: s,
                    listing: { source: s, model: s, provider: s, endpoint: s, target: s, basis: s, pin: s, status: s,
                               last_seen: s, probe: s },
                    items: [{ category: s, signal: s, text: s, source: s, confidence: s, date: s }] },
                  { id: ID, kind: "listing", name: s, listing: s, items: s }];
    const shown = M.watchlistRows({ rows }, { kind: "listing" });
    const tree = M.renderWatchlist(h, shown);
    assert.deepStrictEqual(hrefs(tree).filter((x) => x !== `#/model/${ID}` && x !== `#/models/map/${ID}`), []);
    walk(tree, (n) => {
      for (const v of [n.text, ...Object.values(n.props || {})]) {
        if (typeof v !== "string") continue;
        assert.ok(!BIDI.test(v), "raw control/bidi/zero-width character");
        assert.ok(v.length <= M.MAX_TEXT + 40, `text not cut (${v.length})`);
      }
    });
    for (const b of buttons(tree)) assert.ok(M.listingProbe(shown[Number(b.props["data-i"])]));
  }
});

test("AT7 (0.11.0): the summary line names the free store's offers and the linked count", () => {
  const doc = { rows: [ROWS[0], listingRow()], unlisted: 2, profiles: 3, listings: 7, listings_linked: 3 };
  assert.strictEqual(M.summaryLine(doc, 2), "2 of 2 listed shown; 2 of 3 profiles with no match (not listed); 7 offer(s) " +
    "read from the free store, 1 as listing rows, 3 shown with their stored profile (free tiers change)");
  assert.strictEqual(M.summaryLine({ rows: [ROWS[0]], unlisted: 0, profiles: 1, listings: 0, listings_linked: 0 }, 1),
                     "1 of 1 listed shown; 0 of 1 profiles with no match (not listed)");
  assert.strictEqual(M.summaryLine({ rows: [], unlisted: 0, profiles: 0 }, 0),
                     "0 of 0 listed shown; 0 of 0 profiles with no match (not listed)");
});
