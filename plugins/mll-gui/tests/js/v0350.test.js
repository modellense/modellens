// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.35.0 (core 0.54.0 train, plan): input icons through the
// shared M.svgEl; the Special filter's Free and Anonymous (the only two words shown, never mixed;
// nokey_listing kept in the data only); Discover → Free's "Free models" and "Anonymous models" groups with saved models;
// Endpoints' saved counts and "Saved endpoints"; the Watchlist's clickable no-match count; the Models list filtered.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const path = require("path");
const { M, h, STATIC } = require("./load.js");
require(path.join(STATIC, "endpoints.js"));
require(path.join(STATIC, "map.js"));

const sv = (tag, props, ...kids) => ({ tag, props: props || {}, kids: kids.flat().filter(Boolean), svg: true });
function find(node, pred, out = []) {
  if (!node || typeof node !== "object") return out;
  if (pred(node)) out.push(node);
  for (const k of node.kids || []) find(k, pred, out);
  return out;
}
function texts(node, out = []) {
  if (typeof node === "string") { out.push(node); return out; }
  if (!node || typeof node !== "object") return out;
  if (node.props && node.props.text !== undefined) out.push(String(node.props.text));
  for (const k of node.kids || []) texts(k, out);
  return out;
}
const read = (f) => fs.readFileSync(path.join(STATIC, f), "utf8");
const ANON = "Anonymous: works with no credentials at all: no API key, and no OAuth, Bearer token or other authorization header";
const A = "aaaaaaaaaaaa", B = "bbbbbbbbbbbb", C = "cccccccccccc";

// ---------------------------------------------------------------- S5 input icons
test("AT10: input icons: role img, aria-label = title, our own glyphs, a measured no struck through", () => {
  const items = [{ kind: "text", state: "yes", source: "chat" }, { kind: "image", state: "yes", source: "models.dev" },
                 { kind: "audio", state: "no", source: "measured" }, { kind: "smell", state: "yes", source: "x" },
                 { kind: "pdf", state: "maybe", source: "x" }];
  const node = M.inputIcons(h, sv, items);
  const icons = find(node, (n) => n.props.role === "img");
  assert.deepStrictEqual(icons.map((n) => n.props["aria-label"]),
    ["Input: text (chat)", "Input: image", "Input: no audio (measured)"]);
  for (const n of icons) assert.strictEqual(n.props.title, n.props["aria-label"]);
  const no = icons[2];
  assert.ok(/\bno\b/.test(no.props.class));
  assert.strictEqual(find(no, (n) => n.svg && n.tag === "line" && n.props.class === "strike").length, 1);
  assert.strictEqual(find(icons[1], (n) => n.props.class === "strike").length, 0);
  for (const svgNode of find(node, (n) => n.svg && n.tag === "svg")) assert.strictEqual(svgNode.props["aria-hidden"], "true");
  assert.strictEqual(M.inputIcons(h, sv, []), null);
  assert.strictEqual(M.inputIcons(h, sv, null), null);
  assert.ok(!/verdict/i.test(M.INPUT_LEGEND));
});

test("AT10: svgEl lives in core.js (M.svgEl); endpoints.js uses it and creates no element itself", () => {
  assert.strictEqual(typeof M.svgEl, "function");
  const core = read("core.js"), eps = read("endpoints.js");
  assert.ok(core.includes("function svgEl(") && !eps.includes("function svgEl(") && eps.includes("M.svgEl"));
});

test("AT10: icons on a Models list row, only when the row has inputs", () => {
  const m = { model_id: A, kind: "endpoint", name: "x", location: "https://h/v1",
              inputs: [{ kind: "image", state: "yes", source: "measured" }] };
  const row = M.renderCatalogueRow(h, { model: m, depth: 0 }, { sv });
  assert.deepStrictEqual(find(row, (n) => n.props.role === "img").map((n) => n.props["aria-label"]), ["Input: image (measured)"]);
  const bare = M.renderCatalogueRow(h, { model: Object.assign({}, m, { inputs: undefined }), depth: 0 }, {});
  assert.strictEqual(find(bare, (n) => n.props.role === "img").length, 0);
});

test("AT10: the legend is a caption under the Map Info tab and in Overview's title, never a help-sheet row", () => {
  const map = read("map.js");
  assert.ok(map.includes('class: "muted small in-legend", text: M.INPUT_LEGEND'));
  const mapOut = require(path.join(STATIC, "map.js"));
  assert.ok(!mapOut.KEY_TABLE.some((k) => /input/i.test(k)) && !/INPUT_LEGEND/.test(map.slice(map.indexOf("function helpKeys"), map.indexOf("function helpKeys") + 3000)));
  assert.ok(read("tab_overview.js").includes("M.inputIcons(M.el, M.svgEl, m.inputs)"));
});

// ---------------------------------------------------------------- S4 the Special filter
const CAT = {
  special: [{ id: "nokey_media", label: "Anonymous" }, { id: "nokey_chat", label: "Anonymous" },
            { id: "nokey_listing", label: "Lists models without a key" }, { id: "free", label: "Free" }],
  models: [
    { model_id: A, special: ["nokey_media", "nokey_chat"], special_why: { nokey_chat: "answered without a key 2026-12-08", nokey_media: "image-in measured; chat without a key" } },
    { model_id: B, special: ["nokey_chat", "nokey_listing", "free"], special_why: { nokey_chat: "endpoint documented as keyless", nokey_listing: "lists models without a key", free: "free on openrouter (listing, as of 2026-12-01)" } },
    { model_id: C, special: ["nokey_listing"], special_why: { nokey_listing: "lists models without a key" } }],
};

test("AT10: the Special filter offers Free and Anonymous only (nokey_listing and nokey_media stay in the data)", () => {
  const opts = M.specialOptions(CAT);
  assert.deepStrictEqual(opts.map((o) => o.label), ["all", "any special (3)", "Anonymous (2)", "Free (1)"]);
  const an = opts.find((o) => o.value === "nokey_chat");
  assert.strictEqual(an.title, ANON + ". answered without a key 2026-12-08; endpoint documented as keyless");
  assert.ok(opts.find((o) => o.value === "free").title.startsWith("Free: no cost."));
  assert.strictEqual(M.ANON_HELP, ANON);
  assert.strictEqual(M.ANON_WHAT, ANON);                       // free.js's copy, pinned equal
  assert.deepStrictEqual(M.filterModels(CAT.models, { special: "nokey_chat" }).map((m) => m.model_id), [A, B]);
});

test("AT10: a row's title names each category's reason (never the listing-only one)", () => {
  const t = M.specialTitle(CAT.models[1], CAT);
  assert.strictEqual(t, "\nAnonymous: endpoint documented as keyless\nFree: free on openrouter (listing, as of 2026-12-01)");
  assert.strictEqual(M.specialTitle(CAT.models[2], CAT), "");
  assert.strictEqual(M.specialTitle({ model_id: A }, CAT), "");
});

// ---------------------------------------------------------------- the Models list filtered from Discover
test("AT10: listOnly / filterModels / onlyNote: by an endpoint's location_key or all but a list", () => {
  const ms = [{ model_id: A, location_key: "https://h/v1" }, { model_id: B, location_key: "https://h/v1" }, { model_id: C }];
  const loc = M.listOnly({ loc: "https://h/v1", label: "https://h/v1" });
  assert.deepStrictEqual(M.filterModels(ms, { only: loc }).map((m) => m.model_id), [A, B]);
  const ex = M.listOnly({ except: [A, "nope"], label: "with no watchlist match" });
  assert.deepStrictEqual(M.filterModels(ms, { only: ex }).map((m) => m.model_id), [B, C]);
  assert.strictEqual(M.listOnly({}), null);
  assert.strictEqual(M.onlyNote(loc, 2), "2 models saved at https://h/v1.");
  assert.strictEqual(M.onlyNote(ex, 1), "1 model with no watchlist match.");
});

// ---------------------------------------------------------------- S4 Discover → Free
const OFFER = { model: "a/b:free", source: "openrouter", provider: "P", basis: "free_id", status: "current", last_checked: "2026-12-08" };
test("AT10: Free tab: saved models link to their workspace; an offer names its own saved model under it", () => {
  const doc = { saved: [{ id: A, name: "gw model", model: "a/b", host: "gw.example.com", reason: "the gateway reported cost 0 on 3 replies", source: "measure:cost" },
                        { id: "bad", name: "x" }],
                offers: [Object.assign({}, OFFER, { saved: [{ id: B, name: "linked" }] })] };
  const rows = M.savedFree(doc);
  assert.deepStrictEqual(rows.map((r) => r.id), [A]);
  const t = M.renderSaved(h, rows, (id) => (id === A ? { inputs: [{ kind: "text", state: "yes", source: "chat" }] } : null), sv);
  const hrefs = find(t, (n) => n.props.href).map((n) => n.props.href);
  assert.deepStrictEqual(hrefs, ["#/model/" + A, "#/models/map/" + A]);
  const free = find(t, (n) => n.props.class === "badge" && n.props.text === "Free")[0];
  assert.strictEqual(free.props.title, "Free: no cost. The gateway reported cost 0 on 3 replies.");   // browser check: capital after "."
  assert.strictEqual(find(t, (n) => n.props.role === "img").length, 1);
  const ft = M.renderFree(h, M.freeRows(doc.offers, {}));
  assert.deepStrictEqual(find(ft, (n) => n.props.href).map((n) => n.props.href), ["#/model/" + B]);
});

test("AT10: Free tab offer cell: Anonymous with the how in the title; a refused check is a dash; words never mixed", () => {
  const meas = M.nokeyBadge(Object.assign({}, OFFER, { nokey: { outcome: "answered", at: "2026-12-08T10:00:00Z" } }));
  assert.deepStrictEqual(meas, { text: "Anonymous", title: ANON + ". Answered an anonymous check on 2026-12-08.", anon: true });
  const doc = M.nokeyBadge(Object.assign({}, OFFER, { anonymous: "documented", limits: "2 requests per minute per IP and model" }));
  assert.strictEqual(doc.text, "Anonymous");
  assert.strictEqual(doc.title, ANON + ". Per the provider's guide: 2 requests per minute per IP and model.");
  const ref = M.nokeyBadge(Object.assign({}, OFFER, { nokey: { outcome: "refused", at: "2026-12-08" } }));
  assert.strictEqual(ref.text, "-");
  assert.ok(ref.title.includes("anonymous check was refused on 2026-12-08"));
  assert.strictEqual(M.nokeyBadge(OFFER), null);
  for (const b of [meas, doc, ref]) assert.ok(!/free|unauth|needs a key|\(documented\)|\(measured/i.test(b.text));
  const t = M.renderFree(h, M.freeRows([Object.assign({}, OFFER, { nokey: { outcome: "answered", at: "2026-12-08" } })], {}));
  // 0.37.0: one Labels column holds Free and Anonymous (was an "Anonymous" column)
  assert.ok(find(t, (n) => n.tag === "th").some((n) => n.props.text === "Labels"));
  // the outcome is read out, not only in the title ("-" alone says nothing to a screen reader)
  const rt = M.renderFree(h, M.freeRows([Object.assign({}, OFFER, { nokey: { outcome: "refused", at: "2026-12-08" } })], {}));
  const dash = find(rt, (n) => n.tag === "span" && n.props.text === "-")[0];
  assert.ok(dash && dash.props["aria-label"] === dash.props.title && dash.props.title.includes("refused"));
  assert.ok(find(t, (n) => n.props.class === "badge" && n.props.text === "Anonymous" && n.props.title.startsWith(ANON)).length === 1);
});

test("AT10: the Anonymous models group: the core's list, free offers that are also anonymous, saved Anonymous models", () => {
  const doc = {
    anonymous: [{ model: "all", provider: "ovhcloud", source: "tiers", anonymous: "documented", limits: "2/min", saved: [{ id: B, name: "ovh one" }] }],
    offers: [Object.assign({}, OFFER, { nokey: { outcome: "answered", at: "2026-12-08" } })],
  };
  const models = [{ model_id: A, name: "kept", location: "https://gw/v1", special: ["nokey_chat", "free"], special_why: { nokey_chat: "answered without a key 2026-12-07" } },
                  { model_id: B, name: "ovh one", special: ["nokey_chat"] }, { model_id: C, special: ["free"] }];
  const rows = M.anonRows(doc, models);
  assert.deepStrictEqual(rows.map((r) => [r.model, r.id, r.free]), [["all", null, false], ["a/b:free", null, true], ["", A, true]]);
  assert.ok(rows[0].title.endsWith("Per the provider's guide: 2/min."));
  assert.strictEqual(rows[2].title, ANON + ". Answered without a key 2026-12-07.");
  const t = M.renderAnon(h, rows, () => null, sv);
  assert.deepStrictEqual(find(t, (n) => n.props.href).map((n) => n.props.href), ["#/model/" + B, "#/model/" + A, "#/models/map/" + A]);
  assert.strictEqual(find(t, (n) => n.props.text === "Anonymous").length, 3);
  assert.strictEqual(find(t, (n) => n.props.text === "Free").length, 2);       // a model can carry both
  // a saved free model the core marks anonymous is in both groups
  const both = M.anonRows({ saved: [{ id: C, name: "kilo", model: "x:free", host: "gw", anonymous: "documented", limits: "" }] }, []);
  assert.deepStrictEqual(both.map((r) => [r.id, r.free]), [[C, true]]);
  assert.strictEqual(M.anonRows({ unauth: [{ model: "m" }] }, []).length, 0);      // only the core's `anonymous` key
  const free = read("free.js");
  // 0.37.0: two sub-tabs, Free and Anonymous (were two headings, one under the other)
  assert.deepStrictEqual(M.SUBTABS.map((t) => t.label), ["Free models", "Anonymous models"]);   // 0.38.0 (O8): the tab is "Free"
  assert.ok(!free.includes('h4", { text: "Free models"') && !free.includes('"Anonymous models", title'));
});

// ---------------------------------------------------------------- S4 Discover → Endpoints and Watchlist
test("AT10: Endpoints: a saved count per row (table and cards) and the Saved endpoints section", () => {
  const rows = [{ name: "anthropic", location: "https://api.anthropic.com/v1", location_key: "https://api.anthropic.com/v1", saved: 2 },
                { name: "zai", location: "https://api.z.ai/v1", location_key: "https://api.z.ai/v1", saved: 0 },
                { name: "old", location: "https://o/v1" }];
  const view = M.endpointRows(rows, {});
  for (const t of [M.renderEndpoints(h, view, {}), M.renderCards(h, view)]) {
    const b = find(t, (n) => n.props["data-act"] === "saved");
    assert.deepStrictEqual(b.map((n) => n.props.text), ["2 saved"]);
  }
  const se = M.savedEndpointRows({ saved_endpoints: [{ location: "https://mine/v1", location_key: "https://mine/v1", saved: 3 }, { location: "x", saved: 1 }] });
  assert.strictEqual(se.length, 1);
  const node = M.renderSavedEndpoints(h, se);
  assert.ok(texts(node).includes("Saved endpoints") && texts(node).includes("3 saved"));
  assert.strictEqual(M.renderSavedEndpoints(h, []), null);
});

test("AT10: Watchlist: the no-match count is a button that opens the Models list without the listed profiles", () => {
  const doc = { rows: [{ id: A, kind: "endpoint" }, { id: null, kind: "listing" }], unlisted: 4, profiles: 5 };
  const got = [];
  const p = M.summaryNode(h, doc, 2, (ids) => got.push(ids));
  const b = find(p, (n) => n.tag === "button")[0];
  assert.strictEqual(b.props.text, "4 of 5 profiles with no match");
  b.props.onclick();
  assert.deepStrictEqual(got, [[A]]);
  assert.strictEqual(find(M.summaryNode(h, doc, 2, null), (n) => n.tag === "button").length, 0);
  assert.strictEqual(find(M.summaryNode(h, Object.assign({}, doc, { unlisted: 0 }), 2, () => {}), (n) => n.tag === "button").length, 0);
});

// ---------------------------------------------------------------- static rules
test("AT10: no timers, no HTML strings, no 'Unauth' label, no verdict words in the changed scripts", () => {
  for (const f of ["core.js", "catalogue.js", "specialcat.js", "free.js", "endpoints.js", "watchlist.js", "map.js", "tab_overview.js", "workspace.js"]) {
    const src = read(f);
    assert.ok(!/setTimeout|setInterval|requestAnimationFrame|innerHTML|outerHTML|insertAdjacentHTML/.test(src), f);
    assert.ok(!/"[^"]*\bUnauth\b[^"]*"/.test(src), f + ": the old label");
    assert.ok(!/"[^"]*(chat without a key|measured without a key|anonymous access)[^"]*"/i.test(src.replace(/\/\/.*$/gm, "")), f);
  }
  for (const f of ["free.js", "specialcat.js", "core.js"]) {
    const src = read(f), at = src.indexOf("0.35.0");
    assert.ok(at > 0 && !/verdict/i.test(src.slice(at).replace(/\/\/.*$/gm, "")), f);
  }
});
