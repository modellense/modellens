// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.15.0: host details: the Overview block, the Map line, the Endpoints table
// (filter, sort, differs badge, not looked up, local rows), Look up's form values, the router and okHref; the region note
// wherever a measured region is shown; every node through `h`.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const path = require("path");
const { M, h, STATIC } = require("./load.js");
require(path.join(STATIC, "endpoints.js"));

const NOTE = "registry country of the address holder, not where the servers are";
const DOC = {
  endpoint: { name: "exapi", base_url: "https://api.example.com/v1", region: "Singapore" }, host: "api.example.com", note: NOTE,
  details: { host: "api.example.com", looked_at: "2026-11-29T01:02:03+00:00", status: "ok", note: null, countries: ["US"],
             addresses: [{ address: "192.0.2.10", class: "public", rdap: { cidr: "192.0.2.0/24", name: "EX-NET", holder: "Ex <b>Org</b>‮",
                                                                          country: "US", country_source: "holder", registry: "arin",
                                                                          registered: "2001-02-03", looked_at: "2026-11-29" } },
                         { address: "10.0.0.1", class: "private", rdap: null }],
             domain: { domain: "example.com", registrar: "Reg", created: "2001-01-01", expires: "2030-01-01", nameservers: ["ns1.example.com"],
                       status: ["active"], looked_at: "2026-11-29" } },
  measured: { countries: ["US"], looked_at: "2026-11-29", compared: "differs", note: NOTE },
};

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

test("router, okHref and Look up values", () => {
  assert.deepStrictEqual(M.parseHash("#/endpoints"), { view: "redirect", to: "#/discover/endpoints" });   // 0.24.0: Discover
  assert.deepStrictEqual(M.parseHash("#/endpoints/x"), { view: "error", error: "not a valid link" });
  assert.ok(M.okHref("#/endpoints") && !M.okHref("#/endpoints/x"));
  assert.deepStrictEqual(M.lookupValues({ name: "exapi" }), { targets: ["exapi"] });
  assert.deepStrictEqual(M.lookupValues({ url: "https://api.example.com:443/v1" }), { targets: ["https://api.example.com:443/v1"] });
  assert.deepStrictEqual(M.lookupValues({ all: true }), { all_: true });
  assert.strictEqual(M.lookupValues({}), null);
});

test("hostFacts: every stored fact with its date; the region note and the comparison", () => {
  const f = Object.fromEntries(M.hostFacts(DOC).map(([k, v]) => [k + (k === "address" ? ":" + v.split(" ")[0] : ""), v]));
  assert.strictEqual(f["address:10.0.0.1"], "10.0.0.1 (private): no RDAP query");
  assert.strictEqual(f.network, "EX-NET 192.0.2.0/24");
  assert.strictEqual(f["registry country"], "US (" + NOTE + "; from the holder's registration address)");
  assert.strictEqual(f.registry, "arin");
  assert.strictEqual(f.dates, "registered 2001-02-03, looked up 2026-11-29");
  assert.strictEqual(f.registrar, "Reg");
  assert.strictEqual(f["domain dates"], "created 2001-01-01, expires 2030-01-01, looked up 2026-11-29");
  assert.strictEqual(f.nameservers, "ns1.example.com");
  assert.strictEqual(f["measured region"], "\u{1F1FA}\u{1F1F8} US (" + NOTE + ")");    // 0.21.0 (G4): the flag first
  assert.strictEqual(f["listed region"], "Singapore: differs from the listed region (evidence, not a verdict)");
  assert.match(f["looked up"], /^2026-11-29 \(addresses the resolver gave on that date\)$/);
  assert.deepStrictEqual(M.hostFacts(null), []);
});

test("Overview block: a table built with h, hostile text escaped, the note; not looked up = one line and Look up", () => {
  const node = M.hostBlock(h, { available: true, doc: DOC });
  const all = texts(node).join("\n");
  assert.ok(all.includes("Host details") && all.includes(NOTE) && all.includes("Ex <b>Org</b>\\u202e"));
  assert.strictEqual(find(node, (n) => n.tag === "button").length, 0);
  let clicked = 0;
  const off = M.hostBlock(h, { available: false, reason: "not looked up", location: "https://x.example:443/v1" }, { onLookup: () => clicked++ });
  assert.ok(texts(off).join(" ").includes("host details not fetched"));   // 0.22.0 wording
  const b = find(off, (n) => n.tag === "button");
  assert.strictEqual(b.length, 1);
  assert.strictEqual(b[0].props.text, "Fetch host details");
  b[0].props.onclick();
  assert.strictEqual(clicked, 1);
  assert.strictEqual(M.hostBlock(h, { available: false, reason: "file profile" }), null);
  const loc = M.hostBlock(h, { available: false, reason: "local server" }, { onLookup: () => clicked++ });
  assert.strictEqual(find(loc, (n) => n.tag === "button").length, 0);
});

test("Map line: CC · holder · date with the note; else not looked up with Look up, local without", () => {
  assert.strictEqual(M.hostLine({ available: true, doc: DOC }), "US · Ex <b>Org</b>‮ · 2026-11-29");
  const nodes = M.hostLineNodes(h, { available: true, doc: DOC }, () => {}).filter(Boolean);
  assert.strictEqual(nodes[0].props.text, "US · Ex <b>Org</b>\\u202e · 2026-11-29");
  assert.strictEqual(nodes[1].props.text, "(" + NOTE + ")");
  const off = M.hostLineNodes(h, { available: false, reason: "not looked up" }, () => {}).filter(Boolean);
  assert.deepStrictEqual(off.map((n) => n.props.text), ["host details not fetched", "Fetch host details"]);
  const loc = M.hostLineNodes(h, { available: false, reason: "local server" }, () => {}).filter(Boolean);
  assert.deepStrictEqual(loc.map((n) => n.props.text), ["local server"]);
});

const ROWS = [
  { name: "zeta", location: "https://z.example:443/v1", style: "openai", region: "US", local: false,
    measured: { countries: ["US"], looked_at: "2026-11-20T00:00:00+00:00", compared: "same", note: NOTE } },
  { name: "alpha", location: "https://a.example:443/v1", style: "openai", region: "Singapore", local: false,
    measured: { countries: ["NL"], looked_at: "2026-11-28T00:00:00+00:00", compared: "differs", note: NOTE } },
  { name: "ollama", location: "http://127.0.0.1:11434/v1", style: "openai", region: null, local: true, measured: null },
  { name: "mid", location: "https://m.example:443/api", style: "anthropic", region: null, local: false, measured: null },
];

test("Endpoints table: filter, sort, differs badge, not looked up, local rows without Look up, the 500 cap", () => {
  assert.deepStrictEqual(M.endpointRows(ROWS, {}).rows.map((r) => r.name), ["alpha", "mid", "ollama", "zeta"]);
  assert.deepStrictEqual(M.endpointRows(ROWS, { q: "EXAMPLE" }).rows.map((r) => r.name), ["alpha", "mid", "zeta"]);
  assert.deepStrictEqual(M.endpointRows(ROWS, { sort: "looked" }).rows.map((r) => r.name), ["zeta", "alpha", "mid", "ollama"]);
  assert.deepStrictEqual(M.endpointRows(ROWS, { sort: "looked", desc: true }).rows.map((r) => r.name), ["alpha", "zeta", "mid", "ollama"]);
  assert.deepStrictEqual(M.endpointRows(ROWS, { sort: "measured" }).rows.map((r) => r.name).slice(0, 2), ["alpha", "zeta"]);
  const many = Array.from({ length: 503 }, (_, i) => ({ name: "e" + String(i).padStart(3, "0"), location: "https://x/" }));
  const v = M.endpointRows(many, {});
  assert.strictEqual(v.rows.length, 500);
  assert.strictEqual(v.rest, 3);
  const t = M.renderEndpoints(h, M.endpointRows(ROWS, {}), { sort: "name" });
  const trs = find(t, (n) => n.tag === "tr").slice(1);
  const row = (name) => trs.find((tr) => texts(tr).includes(name));
  const badge = find(row("alpha"), (n) => n.props.class === "badge warn");
  assert.strictEqual(badge.length, 1);
  assert.strictEqual(badge[0].props.text, "differs");
  assert.strictEqual(find(row("zeta"), (n) => n.props.class === "badge warn").length, 0);
  assert.ok(texts(row("mid")).includes("not fetched"));
  const acts = (name) => find(row(name), (n) => n.tag === "button").map((b) => b.props["data-act"]);
  assert.deepStrictEqual(acts("alpha"), ["show", "lookup"]);
  assert.deepStrictEqual(acts("mid"), ["lookup"]);
  assert.deepStrictEqual(acts("ollama"), []);
  assert.ok(texts(row("ollama")).includes("local server"));
  assert.deepStrictEqual(find(t, (n) => n.props["data-sort"]).map((b) => b.props["data-sort"]),
                         ["name", "location", "style", "region", "measured", "provider", "asn", "looked"]);   // + 0.21.0
});

test("static: endpoints.js through el()/textContent only, no timers; the view is wired", () => {
  const src = fs.readFileSync(path.join(STATIC, "endpoints.js"), "utf8");
  for (const bad of ["innerHTML", "outerHTML", "insertAdjacentHTML", "setTimeout", "setInterval", "requestAnimationFrame", "eval(", ".href ="]) {
    assert.ok(!src.includes(bad), bad);
  }
  // 0.24.0: the view is Discover's default tab (discover.js mounts it; workspace routes #/discover)
  const ws = fs.readFileSync(path.join(STATIC, "workspace.js"), "utf8");
  const dv = fs.readFileSync(path.join(STATIC, "discover.js"), "utf8");
  assert.ok(ws.includes('r.view === "discover"') && dv.includes("M.endpointsView.mount"));
  const ov = fs.readFileSync(path.join(STATIC, "tab_overview.js"), "utf8");
  assert.ok(ov.includes('"/host"') && ov.includes("M.hostBlock"));
  const map = fs.readFileSync(path.join(STATIC, "map.js"), "utf8");
  assert.ok(map.includes('"/host"') && map.includes("M.hostLineNodes"));
});
