// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.41.0 (core): Probe all's hosts and host finder, help behind "?", the Free
// models lens, the save offer after a probe. DOM-free parts.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const path = require("path");
globalThis.location = globalThis.location || { hash: "" };
const { M, h, STATIC } = require("./load.js");
require(path.join(STATIC, "endpoints.js"));
const read = (f) => fs.readFileSync(path.join(STATIC, f), "utf8");
const NA = M.newAnalysis;
const flat = (n, out = []) => { if (n && typeof n === "object") { out.push(n); for (const k of n.kids || []) flat(k, out); } return out; };

const P1 = { n: 1, hosts: [{ host: "openrouter.ai", lines: 92 }, { host: "api.deepinfra.com", lines: 32 }, { host: "api.venice.ai", lines: 24 },
                            { host: "api.novita.ai", lines: 3 }] };
const P2 = { n: 2, hosts: [{ host: "router.huggingface.co", lines: 40 }] };
const K = { n: 3, origin: "https://api.example.test:443", hosts: [] };

test("AT4 partHosts: the count, the first three with lines, the rest counted; one host plain; keyed = its origin", () => {
  assert.strictEqual(NA.partHosts(P1), "4 hosts: openrouter.ai (92), api.deepinfra.com (32), api.venice.ai (24), +1 more");
  assert.strictEqual(NA.partHosts(P2), "router.huggingface.co (40)");
  assert.strictEqual(NA.partHosts(K), "https://api.example.test:443");
  assert.strictEqual(NA.partHosts({}), "-");
  assert.deepStrictEqual(NA.partHostList({ hosts: [null, { host: 1, lines: 2 }, { host: "a", lines: "x" }, { host: "b", lines: 2 }] }),
                         [{ host: "b", lines: 2 }]);
});

test("AT4 findHosts: every word, case folded; no words = null; no match = []", () => {
  assert.strictEqual(NA.findHosts([P1, P2], "  "), null);
  assert.deepStrictEqual(NA.findHosts([P1, P2], "ROUTER").map((x) => [x.n, x.hosts.map((y) => y.host)]),
                         [[1, ["openrouter.ai"]], [2, ["router.huggingface.co"]]]);
  assert.deepStrictEqual(NA.findHosts([P1, P2], "router hugging").map((x) => x.n), [2]);
  assert.deepStrictEqual(NA.findHosts([P1, P2], "nothing-here"), []);
});

test("AT5 helpTip: a focusable tip with a tooltip it describes; blank text = none; Esc blurs it", () => {
  const t = M.helpTip(h, "  what it does ");
  assert.strictEqual(t.props.class, "help-tip");
  assert.strictEqual(t.props.tabindex, "0");
  assert.ok(!("role" in t.props), "no button role: it has no action");
  const pop = flat(t).find((x) => x.props && x.props.role === "tooltip");
  assert.strictEqual(pop.props.id, t.props["aria-describedby"]);
  assert.strictEqual(pop.props.text, "what it does");
  assert.strictEqual(M.helpTip(h, ""), null);
  assert.strictEqual(M.helpTip(h, null), null);
  const head = M.fieldHead(h, h("label", { text: "X" }), "help");
  assert.strictEqual(head.props.class, "field-head");
  const bare = h("label", { text: "Y" });
  assert.strictEqual(M.fieldHead(h, bare, ""), bare);
  assert.deepStrictEqual(M.keyAction({ key: "Escape", helpTip: true }), { action: "blur" });
  assert.deepStrictEqual(M.keyAction({ key: "Escape" }), { action: "toggleConsole" });
});

test("AT5 field help is a tip, never a paragraph in the page (New analysis, the guided probe, Commands, intensity)", () => {
  for (const f of ["newanalysis.js", "wizard.js"]) assert.doesNotMatch(read(f), /hint \? M\.el\("div", \{ class: "hint"|hint \? el\("div", \{ class: "hint"/, f);
  assert.doesNotMatch(read("advanced.js"), /f\.help \? el\("div", \{ class: "hint"/);
  assert.doesNotMatch(read("intensity.js"), /h\("p", \{ class: "muted small int-hint"/);
  const n = M.intensity.node(h, { id: "x-int", value: 0 });
  const tip = flat(n).find((x) => x.props && x.props.class === "help-tip");
  assert.ok(tip, "the level text sits behind a ?");
  assert.ok(flat(tip).some((x) => x.props && /int-hint/.test(x.props.class || "") && x.props.text === M.intensity.levelText(0)));
});

test("AT5 Probe all: the column help is a legend above the table, not inside it; the duplicates tip is not in <summary>", () => {
  const src = read("newanalysis.js");
  assert.match(src, /pa-legend/);
  assert.doesNotMatch(src, /th\("Lines", LINES_HELP\)/);
  assert.doesNotMatch(src, /el\("summary", \{\}, [^)]*M\.helpTip/);
});

test("AT7 Free models: a lens beside the status line for every read, removed on every exit", () => {
  const src = read("free.js");
  assert.match(src, /M\.loading\(msg, "free models", \{ inline: true/);
  assert.match(src, /msg && msg\.querySelectorAll\) msg\.querySelectorAll\("\.lens-load\.inline"\)\.forEach\(\(x\) => x\.remove\(\)\)/);
  const lens = M.loadingTree(h, h, "free models", { inline: true, label: "reading…" });
  assert.strictEqual(lens.tag, "span");
  assert.strictEqual(lens.props.class, "lens-load inline");
  assert.match(read("app.css"), /\.lens-load\.inline \{/);
});

test("AT8 the save offer: a typed URL that is a savable row; a NAME or nothing savable = the general line or none", () => {
  const row = { location: "https://llm.example.test/v1", location_key: "https://llm.example.test/v1", saved: 2,
                suggest: { name: "example", api_style: "openai", auth: "bearer", problem: null } };
  const bad = { location: "https://x.example.test/v1", location_key: "https://x.example.test/v1", saved: 1,
                suggest: { name: null, api_style: "openai", auth: "bearer", problem: "the name is taken" } };
  assert.strictEqual(M.baseKey("HTTPS://LLM.example.test:443/v1/chat/completions"), "https://llm.example.test/v1");
  assert.strictEqual(M.baseKey("https://p.example.test/v1/messages/"), "https://p.example.test/v1");
  assert.strictEqual(M.baseKey("http://h.test:80/v1"), "http://h.test/v1");
  assert.strictEqual(M.baseKey("openrouter"), null);
  assert.deepStrictEqual(M.saveOfferFor([row], "https://llm.example.test:443/v1/chat/completions"), { kind: "one", row });
  assert.deepStrictEqual(M.saveOfferFor([row], "openrouter"), { kind: "some", n: 1 });
  assert.deepStrictEqual(M.saveOfferFor([bad], "https://x.example.test/v1"), { kind: "some", n: 1 });
  assert.strictEqual(M.saveOfferFor([], "https://llm.example.test/v1"), null);
  assert.deepStrictEqual(Object.keys(M.jumpLabels(10, 4, 2)), ["stats", "list", "saved"]);
  assert.strictEqual(M.jumpLabels(10, 4, 2).list, "Endpoints (4 of 10)");
  assert.strictEqual(M.jumpLabels(10, 10, 0).saved, "Saved endpoints (0)");
});

test("a stale save offer is never drawn", async () => {
  const saved = M.api;
  const host = h("div", {});
  M.api = async () => ({ status: 200, data: { saved_endpoints: [{ location: "https://x.example.test/v1", location_key: "https://x.example.test/v1", saved: 1 }] } });
  try {
    await M.saveOffer(host, "", { current: () => false });
    assert.strictEqual((host.kids || host.childNodes || []).length, 0);
    // the current path draws with the page's el(), covered by the browser check (no document in node)
  } finally { M.api = saved; }
  const na = read("newanalysis.js");
  assert.match(na, /const typed = ns\.mode === "endpoint" \? form\(\)\.base_url : "", gen = ns\.offerGen/);
  assert.match(na, /current: \(\) => gen === ns\.offerGen/);
});
