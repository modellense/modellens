// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.21.0: flags, search over the stored facts, the statistics panel, Look up new, bare
// hosts and IPs in the box, city/ASN/contacts in the pane; every node through `h`, no URL literal, no timer.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const path = require("path");
const { M, h, STATIC } = require("./load.js");
require(path.join(STATIC, "endpoints.js"));

function texts(node, out = []) {
  if (!node || typeof node !== "object") { if (typeof node === "string") out.push(node); return out; }
  if (node.props && node.props.text !== undefined) out.push(String(node.props.text));
  for (const k of node.kids || []) texts(k, out);
  return out;
}
function find(node, pred, out = []) {
  if (!node || typeof node !== "object") return out;
  if (pred(node)) out.push(node);
  for (const k of node.kids || []) find(k, pred, out);
  return out;
}
const HTTPS = ["https", "//"].join(":");

const STATS = {
  endpoints: {
    deepx: { host: "api.deepx.example", addresses: ["192.0.2.10"], networks: ["192.0.2.0/24"], countries: ["CN"], cities: ["Hangzhou, Zhejiang"],
             holders: ["Example Cloud Ltd"], asns: [64500], registries: ["apnic"], domain: "deepx.example", registrar: "Reg",
             nameservers: ["ns1.dns.example"], contacts: [{ role: "abuse", email: "abuse@cloud.example" }] },
    usone: { host: "api.usone.example", addresses: ["198.51.100.5"], networks: ["198.51.100.0/24"], countries: ["US"], cities: [],
             holders: ["Other Net"], asns: [], registries: ["arin"], contacts: [] },
  },
  by_country: [{ value: "CN", endpoints: ["deepx"] }, { value: "US", endpoints: ["usone"] }],
  by_city: [{ value: "Hangzhou, Zhejiang", endpoints: ["deepx"] }], by_holder: [{ value: "Example Cloud Ltd", endpoints: ["deepx"] }],
  by_asn: [{ value: 64500, endpoints: ["deepx"] }], by_registry: [], by_registrar: [],
  regions: { same: 1, differs: 1, not_compared: 0, not_looked_up: 2, local: 1 },
  shared: [{ kind: "address", value: "192.0.2.10", endpoints: ["deepx", "other"] }],
  contacts: [{ role: "abuse", email: "abuse@cloud.example", endpoints: ["deepx"] }], truncated: {},
};
const ROWS = [
  { name: "deepx", location: "https://api.deepx.example:443/v1", style: "openai", region: "China (Beijing)", listed_countries: ["CN"],
    measured: { countries: ["CN"], looked_at: "2026-12-01", compared: "same" }, local: false },
  { name: "usone", location: "https://api.usone.example:443/v1", style: "openai", region: "Singapore", listed_countries: ["SG"],
    measured: { countries: ["US"], looked_at: "2026-12-01", compared: "differs" }, local: false },
];

test("G4: flags from ISO codes only; country names; codes shown with flags", () => {
  assert.strictEqual(M.flag("CN"), "\u{1F1E8}\u{1F1F3}");
  for (const bad of ["cn", "C", "CHN", "", null, 12, "C1"]) assert.strictEqual(M.flag(bad), "");
  assert.strictEqual(M.ccText("DE"), "\u{1F1E9}\u{1F1EA} DE");
  assert.strictEqual(M.countryName("CN"), "China");
  assert.strictEqual(M.countryName("zz"), "zz");
});

test("G3: search by IP, country code and name, city, provider, ASN, contact, network; all words must match", () => {
  const q = (s) => M.endpointRows(ROWS, { q: s }, STATS).rows.map((r) => r.name);
  assert.deepStrictEqual(q("192.0.2.10"), ["deepx"]);
  assert.deepStrictEqual(q("china"), ["deepx"]);
  assert.deepStrictEqual(q("us"), ["usone"]);                        // the code US (and "usone"); never "deepx"
  assert.deepStrictEqual(q("hangzhou"), ["deepx"]);
  assert.deepStrictEqual(q("example cloud"), ["deepx"]);
  assert.deepStrictEqual(q("AS64500"), ["deepx"]);
  assert.deepStrictEqual(q("64500"), ["deepx"]);
  assert.deepStrictEqual(q("abuse@cloud"), ["deepx"]);
  assert.deepStrictEqual(q("198.51.100.0/24"), ["usone"]);
  assert.deepStrictEqual(q("singapore"), ["usone"]);                 // the listed region
  assert.deepStrictEqual(q("china arin"), []);
  assert.deepStrictEqual(M.endpointRows(ROWS, { q: "hangzhou" }).rows.map((r) => r.name), []);   // facts need the stats
  assert.deepStrictEqual(M.endpointRows(ROWS, { sort: "provider" }, STATS).rows.map((r) => r.name), ["deepx", "usone"]);
});

test("G2: statistics sections and the panel; a value click searches for it", () => {
  const s = M.statsSections(STATS);
  assert.deepStrictEqual(s.map((x) => x.title), ["Countries", "Providers", "ASNs", "Cities", "Listed vs measured", "Shared infrastructure", "Role mailboxes"]);
  assert.strictEqual(s[0].items[0].label, "\u{1F1E8}\u{1F1F3} CN");
  assert.strictEqual(s[2].items[0].search, "AS64500");   // 0.22.0: Providers, ASNs, Registrars, Cities
  assert.deepStrictEqual(s[4].items.map((x) => x.label), ["same", "differs", "not fetched", "local"]);
  const picked = [];
  const panel = M.renderStats(h, STATS, (v) => picked.push(v), { svg: h });
  const btn = find(panel, (n) => n.tag === "button" && n.props["data-search"] === "abuse@cloud.example")[0];
  btn.props.onclick();
  assert.deepStrictEqual(picked, ["abuse@cloud.example"]);
  assert.ok(texts(panel).join(" ").includes("Shared infrastructure (evidence, not a verdict)"));
  assert.deepStrictEqual(M.statsSections(null), []);
  assert.deepStrictEqual(M.statsSections({ by_country: [null, 3] }), []);
});

test("G1/G3: Look up new values; the box takes a bare host, an IPv4 or IPv6 address; a search is not a host", () => {
  assert.deepStrictEqual(M.lookupValues({ all: true, only_new: true }), { all_: true, only_new: true });
  assert.deepStrictEqual(M.lookupValues({ all: true }), { all_: true });
  assert.deepStrictEqual(M.typedTarget("API.Example.com"), { url: HTTPS + "api.example.com" });
  assert.deepStrictEqual(M.typedTarget("192.0.2.10"), { url: HTTPS + "192.0.2.10" });
  assert.deepStrictEqual(M.typedTarget("2001:db8::5"), { url: HTTPS + "[2001:db8::5]" });
  for (const s of ["999.1.1.1", "china beijing", "AS64500", "abuse@cloud.example", "1.2.3", "-"]) assert.strictEqual(M.typedTarget(s), null, s);
});

test("G5: table and cards show provider, ASN, flags; the pane gains city, ASN, contacts", () => {
  const view = M.endpointRows(ROWS, {}, STATS);
  const t = texts(M.renderEndpoints(h, view, {}, STATS)).join(" | ");
  assert.ok(t.includes("Example Cloud Ltd") && t.includes("AS64500") && t.includes("\u{1F1F8}\u{1F1EC} SG"), t);
  const c = texts(M.renderCards(h, view, STATS)).join(" | ");
  assert.ok(c.includes("Hangzhou, Zhejiang") && c.includes("listed: \u{1F1E8}\u{1F1F3} CN"), c);
  const doc = { host: "h", details: { looked_at: "2026-12-01", countries: ["CN"], addresses: [{ address: "192.0.2.10", class: "public",
    rdap: { holder: "Example Cloud Ltd", country: "CN", city: "Hangzhou", city_region: "Zhejiang", asns: [64500],
            contacts: [{ role: "abuse", email: "abuse@cloud.example" }] } }],
    domain: { domain: "d.example", registrar: "R", contacts: [{ role: "abuse", email: "abuse@reg.example" }, { role: "abuse", email: "abuse@cloud.example" }] } },
    endpoint: { region: "China (Beijing)", listed_countries: ["CN"] }, measured: { compared: "same" } };
  const f = M.hostFacts(doc);
  const get = (k) => f.filter(([x]) => x === k).map(([, v]) => v);
  assert.deepStrictEqual(get("city"), ["Hangzhou, Zhejiang (registry city of the address holder, not where the servers are)"]);
  assert.deepStrictEqual(get("asn"), ["AS64500"]);
  assert.deepStrictEqual(get("contact"), ["abuse@cloud.example (abuse)", "abuse@reg.example (abuse)"]);
  assert.ok(get("listed region")[0].startsWith("China (Beijing) [\u{1F1E8}\u{1F1F3} CN]"));
  assert.deepStrictEqual(M.hostSections(doc).map(([x]) => x), ["Host", "Addresses", "Domain", "Contacts", "Region"]);
});

test("static: endpoints.js has no URL literal, no timer, no innerHTML; the stats route and Look up new are wired", () => {
  const src = fs.readFileSync(path.join(STATIC, "endpoints.js"), "utf8");
  assert.ok(!/https?:\/\//.test(src) && !/setTimeout|setInterval|requestAnimationFrame|innerHTML/.test(src));
  assert.ok(src.includes('"/api/endpoint-stats"') && src.includes("only_new: true"));
});
