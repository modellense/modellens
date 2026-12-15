// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.28.0 (plan with its revisions): the Overview endpoint line (URL parts, chips,
// badges, actions), the file path line, evidence in Overview, Modify under Weights, the "public listing" display label and
// the loading lens.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const path = require("path");
const { M, h, STATIC } = require("./load.js");
require(path.join(STATIC, "endpoints.js"));
require(path.join(STATIC, "contextmenu.js"));
require(path.join(STATIC, "map.js"));

const HTTPS = ["https", "//"].join(":"), HTTP = ["http", "//"].join(":");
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
const read = (f) => fs.readFileSync(path.join(STATIC, f), "utf8");

// ---------------------------------------------------------------- AT1 urlParts
test("AT1: urlParts splits the cleaned URL; the parts join back to the input exactly", () => {
  const p = M.urlParts(HTTPS + "api.example.com/v1");
  assert.deepStrictEqual(p, [{ text: HTTPS, cls: "u-dim" }, { text: "api.example.com", cls: "u-host" }, { text: "/v1", cls: "" }]);
  assert.deepStrictEqual(M.urlParts(HTTPS + "api.example.com:443/v1")[2], { text: ":443", cls: "u-dim" });
  assert.deepStrictEqual(M.urlParts(HTTPS + "api.example.com:8443/v1")[2], { text: ":8443", cls: "" });
  assert.deepStrictEqual(M.urlParts(HTTP + "127.0.0.1:80/v1")[2], { text: ":80", cls: "u-dim" });
  assert.deepStrictEqual(M.urlParts(HTTP + "127.0.0.1:443")[2], { text: ":443", cls: "" });       // 443 is not http's default
  const v6 = M.urlParts(HTTP + "[::1]:11434/v1");
  assert.deepStrictEqual(v6[1], { text: "[::1]", cls: "u-host" });
  assert.deepStrictEqual(v6[2], { text: ":11434", cls: "" });
  for (const s of [HTTPS + "api.example.com", HTTPS + "API.Example.com:443/a/b?c", HTTP + "[::1]:11434/v1", "HTTPS://x.y/z"]) {
    assert.strictEqual(M.urlParts(s).map((x) => x.text).join(""), s, s);                       // never an added part
  }
  for (const s of ["", "junk", "ftp://x.example/y", "/models/llama", HTTPS, null, undefined, 42]) {
    const parts = M.urlParts(s);
    assert.strictEqual(parts.length, 1, String(s));
    assert.strictEqual(parts[0].cls, "");
    assert.strictEqual(parts[0].text, typeof s === "string" ? s : "");
  }
});

// ---------------------------------------------------------------- AT2 chips and badges
const DOC = { endpoint: { name: "exapi", api_style: "openai", auth: "bearer", region: "China" },
              measured: { countries: ["HK"], compared: "same", looked_at: "2026-12-05" } };
test("AT2: endpointChips: name (known endpoint, else provider), style, auth header, measured region; absent ones left out", () => {
  const model = { api_style: "anthropic", flags: { "deployment.auth_header_used": "x-api-key" }, provider: { name: "Prov" } };
  const c = M.endpointChips(model, { available: true, doc: Object.assign({}, DOC, { endpoint: Object.assign({}, DOC.endpoint, { listed_countries: ["CN"] }) }) });
  assert.deepStrictEqual(c.map((x) => x.cls), ["ep-name", "ep-style", "ep-auth", "ep-region"]);
  assert.strictEqual(c[0].text, "exapi");
  assert.strictEqual(c[1].text, "anthropic");                         // the profile's own style wins
  assert.strictEqual(c[2].text, "auth: x-api-key");
  assert.ok(c[3].text.includes("CN") && c[3].text.includes("HK"), c[3].text);    // the CN/HK grouping of the Endpoints view
  assert.ok(/Hong Kong \(HK\) is part of China \(CN\)/.test(c[3].title), c[3].title);
  const bare = M.endpointChips({ provider: { name: "Prov" } }, { available: false, reason: "not looked up" });
  assert.deepStrictEqual(bare, [{ text: "Prov", title: "provider (catalogue link)", cls: "ep-provider" }]);
  const fromEp = M.endpointChips({}, { available: true, doc: { endpoint: { name: "x", api_style: "openai", auth: "none" } } });
  assert.deepStrictEqual(fromEp.map((x) => x.text), ["x", "openai", "auth: none"]);
  assert.deepStrictEqual(M.endpointChips(null, null), []);
  assert.deepStrictEqual(M.endpointChips({ api_style: "openai" }, { available: true, doc: { measured: { countries: [] } } }).map((x) => x.cls), ["ep-style"]);
});

test("AT2: endpointBadges: region differs and W2 from service_mismatch; none for same/unknown", () => {
  const b = M.endpointBadges({ available: true, doc: { measured: { countries: ["US"], compared: "differs" } },
                               service_mismatch: { service: "DeepSeek API", endpoint: "exapi" } }, {});
  assert.deepStrictEqual(b.map((x) => x.cls), ["badge-differs", "badge-w2"]);
  assert.ok(b[0].title.includes("registry country of the address holder, not where the servers are"));
  assert.ok(b[0].title.includes("evidence, not a verdict"));
  assert.strictEqual(b[1].text, "answered as DeepSeek API");
  assert.strictEqual(b[1].title, "The service that answered is not exapi (evidence, not a verdict)"   /* 0.32.0: no code */);
  for (const r of [{ available: true, doc: { measured: { countries: ["US"], compared: "same" } } },
                   { available: true, doc: { measured: { countries: ["US"], compared: null } } },
                   { available: false, reason: "not looked up" }, null]) {
    assert.deepStrictEqual(M.endpointBadges(r, {}), [], JSON.stringify(r));
  }
});

// ---------------------------------------------------------------- AT3 homePath
test("AT3: homePath: ~ only inside home by whole components", () => {
  assert.strictEqual(M.homePath("/Users/ann/models/x.safetensors", "/Users/ann"), "~/models/x.safetensors");
  assert.strictEqual(M.homePath("/Users/ann/models", "/Users/ann/"), "~/models");
  assert.strictEqual(M.homePath("/Users/ann", "/Users/ann"), "~");
  assert.strictEqual(M.homePath("/Users/annb/models", "/Users/ann"), "/Users/annb/models");
  assert.strictEqual(M.homePath("/opt/models", "/Users/ann"), "/opt/models");
  assert.strictEqual(M.homePath("/Users/ann/x", ""), "/Users/ann/x");
  assert.strictEqual(M.homePath("/Users/ann/x", "/"), "/Users/ann/x");
  assert.strictEqual(M.homePath("/Users/ann/x", undefined), "/Users/ann/x");
  assert.strictEqual(M.homePath(null, "/Users/ann"), "");
});

// ---------------------------------------------------------------- AT4 tabs
test("AT4: file + modify: no Modify tab, numbers without gaps; endpoint keeps it; the redirect", () => {
  assert.deepStrictEqual(M.tabsFor("file", true).map((t) => [t.id, t.n]),
    [["overview", 1], ["evidence", 2], ["weights", 3], ["evals", 4], ["chat", 5]]);
  assert.ok(M.tabsFor("endpoint", true).some((t) => t.id === "modify"));
  assert.ok(!M.tabsFor("endpoint", false).some((t) => t.id === "modify"));
  assert.strictEqual(M.tabByNumber("file", true, 5), "chat");
  assert.deepStrictEqual(M.parseHash("#/model/0123456789ab/modify"), { view: "model", id: "0123456789ab", tab: "modify" });
  assert.strictEqual(M.tabRedirect("file", "modify", true), "weights");
  assert.strictEqual(M.tabRedirect("file", "modify", false), null);
  assert.strictEqual(M.tabRedirect("endpoint", "modify", true), null);
  assert.strictEqual(M.tabRedirect("file", "weights", true), null);
});

// ---------------------------------------------------------------- D7 evidence in Overview
test("D7 (review m2): fieldEvidence filters one field; evidenceNext stops at 4 pages × 500 or the total; a cut is said", () => {
  const rows = [{ field: "a", value: 1 }, { field: "b", value: 2 }, { field: "a", value: 3 }];
  assert.deepStrictEqual(M.fieldEvidence(rows, "a").map((r) => r.value), [1, 3]);
  assert.deepStrictEqual(M.fieldEvidence(null, "a"), []);
  assert.strictEqual(M.EV_PAGE, 500);
  assert.strictEqual(M.EV_PAGES, 4);
  assert.strictEqual(M.evidenceNext(0, 0, 3000), 0);
  assert.strictEqual(M.evidenceNext(1, 500, 3000), 500);
  assert.strictEqual(M.evidenceNext(4, 2000, 3000), null);           // the page cap
  assert.strictEqual(M.evidenceNext(1, 120, 120), null);             // all in
  assert.strictEqual(M.evidenceCut(2000, 3000), true);
  assert.strictEqual(M.evidenceCut(120, 120), false);
  const view = M.renderFieldEvidence(h, [{ field: "a", value: "v", source: "s", method: "m", confidence: 0.5, note: "n" }],
                                     { conflicts: [{ value: "w", score: 0.4, sources: ["x"] }] }, true, "0123456789ab");
  const t = texts(view).join(" ");
  for (const w of ["v", "s", "m", "0.50", "n", "w", "more in Evidence ↗"]) assert.ok(t.includes(w), w);
  const link = find(view, (n) => n.tag === "a");
  assert.strictEqual(link[0].props.href, "#/model/0123456789ab/evidence");
  assert.ok(!texts(M.renderFieldEvidence(h, [], {}, false, "0123456789ab")).join(" ").includes("more in Evidence"));
});

test("D7: each Overview row's Field cell holds a disclosure whose summary is the field name", () => {
  const m = { model_id: "0123456789ab", fields: [{ field: "identity.name", value: "x", confidence: 0.9, sources: ["a"] }] };
  const node = M.renderOverview(h, m, new Set(), {});
  const det = find(node, (n) => n.tag === "details" && /fx-ev/.test(n.props.class || ""));
  assert.strictEqual(det.length, 1);
  assert.strictEqual(det[0].props["data-i"], "0");                   // the field is read from m.fields (never an attribute)
  assert.ok(texts(find(det[0], (n) => n.tag === "summary")[0]).includes("identity.name"));
});

// ---------------------------------------------------------------- AT8 the display label
test("AT8: displayName: name > model_hint > label > fallback; label true only for the label", () => {
  assert.deepStrictEqual(M.displayName({ name: "n", model_hint: "h", display_label: "public listing" }), { text: "n", label: false });
  assert.deepStrictEqual(M.displayName({ model_hint: "h", display_label: "public listing" }), { text: "h", label: false });
  assert.deepStrictEqual(M.displayName({ display_label: "public listing", model_id: "0123456789ab" }, "id"), { text: "public listing", label: true, title: M.NAME_LABEL_TITLE });   // 0.43.0: + its title
  assert.deepStrictEqual(M.displayName({ model_id: "0123456789ab" }, "0123456789ab"), { text: "0123456789ab", label: false });
  assert.deepStrictEqual(M.displayName({}), { text: "(no name)", label: false });
  assert.deepStrictEqual(M.displayName(null, "x"), { text: "x", label: false });
  assert.ok(/display label, not a name/.test(M.NAME_LABEL_TITLE));
  assert.strictEqual(M.ctxMenu.displayName({ display_label: "public listing", family: "f", model_id: "0123456789ab" }), "public listing");
  assert.strictEqual(M.ctxMenu.displayName({ family: "f", model_id: "0123456789ab" }), "f");
});

test("AT8: catalogue, Map search and rows: the label is in the haystack and drawn muted", () => {
  const m = { model_id: "0123456789ab", kind: "endpoint", location: HTTPS + "x.example/v1", display_label: "public listing" };
  assert.strictEqual(M.filterModels([m], { q: "public list" }).length, 1);
  assert.strictEqual(M.map.matchesQ(m, "public listing"), true);
  const row = M.renderCatalogueRow(h, { model: m, depth: 0 }, {});
  const nm = find(row, (n) => /\bnm\b/.test(n.props.class || ""))[0];
  assert.strictEqual(nm.props.text, "public listing");
  assert.ok(/name-label/.test(nm.props.class) && nm.props.title === M.NAME_LABEL_TITLE);
});

test("AT8 (review m3): no \"(no name)\" literal and no bare `.name ||` fallback outside core.js (allow-listed)", () => {
  const ALLOW = { "catalogue.js": ["n.name", "root.name", "k.name"], "endpoints.js": ["r.name", "o.name", "first.name"], "advanced.js": ["f.name"],
                  "watchlist.js": [], "proxy.js": [], "prompts.js": ["doc.name"], "widgets.js": ["e.name"], "tab_chat.js": ["f.name"] };
  for (const f of fs.readdirSync(STATIC).filter((x) => x.endsWith(".js") && x !== "core.js" && x !== "splash.js")) {
    const js = read(f);
    assert.ok(!js.includes('"(no name)"'), f + ": (no name)");
    for (const mm of js.matchAll(/([\w.]+\.name)\s*\|\|/g)) {
      assert.ok((ALLOW[f] || []).includes(mm[1]), f + ": " + mm[0]);
    }
  }
});

test("AT8: every former display-name site uses M.displayName", () => {
  for (const [f, n] of [["workspace.js", 1], ["catalogue.js", 1], ["compare.js", 1], ["contextmenu.js", 1], ["map.js", 6], ["tab_chat.js", 2], ["watchlist.js", 1]]) {
    const c = (read(f).match(/M\.displayName\(/g) || []).length + (read(f).match(/\bnameNode\(/g) || []).length;
    assert.ok(c >= n, f + ": " + c);
  }
});

// ---------------------------------------------------------------- AT9 the loading lens
function svgAttrs(svg) {
  return Array.from(svg.matchAll(/<(circle|line|path)\s([^>]*?)\/>/g), (mm) => {
    const a = {};
    for (const kv of mm[2].matchAll(/([\w-]+)="([^"]*)"/g)) a[kv[1]] = kv[2];
    return [mm[1], a];
  });
}
test("AT9: M.loading's tree: role=status, the visible text, the exact mark of the dark asset", () => {
  const asset = svgAttrs(fs.readFileSync(path.join(STATIC, "..", "..", "..", "..", "assets", "brand", "mll-mark-dark.svg"), "utf8"));
  const sv = (tag, props, ...kids) => ({ tag, props: props || {}, kids: kids.flat().filter(Boolean), svg: true });
  const tree = M.loadingTree(h, sv, "the catalogue");
  assert.strictEqual(tree.props.role, "status");
  assert.ok(/\blens-load\b/.test(tree.props.class));
  assert.ok(texts(tree).includes("Loading the catalogue…"));
  const svg = find(tree, (n) => n.tag === "svg")[0];
  assert.strictEqual(svg.props.viewBox, "0 0 240 240");
  assert.strictEqual(svg.props["aria-hidden"], "true");
  const marks = find(svg, (n) => ["circle", "line", "path"].includes(n.tag));
  assert.strictEqual(marks.length, asset.length);
  marks.forEach((n, i) => {
    assert.strictEqual(n.tag, asset[i][0]);
    for (const [k, v] of Object.entries(asset[i][1])) assert.strictEqual(n.props[k], v, n.tag + " " + k);
    for (const k of Object.keys(n.props)) assert.ok(k === "class" || k in asset[i][1], "extra attribute " + k);
    assert.ok(!("style" in n.props) && !("href" in n.props));
  });
  const spin = marks.filter((n) => /\bspin\b/.test(n.props.class || ""));
  assert.deepStrictEqual(spin.map((n) => n.props["stroke-dasharray"]), ["0.1 11", "0.1 11"]);   // the two dashed arcs turn
  assert.strictEqual(texts(M.loadingTree(h, sv, "")).includes("Loading…"), true);
});

test("AT9: app.css: a 150 ms delay, the spin, light-dark brand colours, a reduced-motion rule; no Loading… placeholders left", () => {
  const css = read("app.css");
  assert.ok(/\.lens-load\s*\{[^}]*animation:[^;}]*\b(0?\.15s|150ms)\b/.test(css), "visible after 150 ms");
  assert.ok(/@keyframes\s+lens-spin/.test(css));
  assert.ok(/light-dark\(#0F1720,\s*#F4F3EE\)/i.test(css) && /light-dark\(#B4690E,\s*#F2A541\)/i.test(css));
  assert.ok(/@media\s*\(prefers-reduced-motion:\s*reduce\)\s*\{[^@]*\.lens-load[^@]*animation:\s*none/.test(css));
  for (const f of fs.readdirSync(STATIC).filter((x) => x.endsWith(".js") && x !== "core.js" && x !== "splash.js")) {
    const js = read(f);
    assert.ok(!/text: "Loading…"/.test(js) && !/"loading…"/.test(js) && !/"loading details…"/.test(js), f);
  }
  for (const f of ["workspace.js", "advanced.js", "prompts.js", "map.js", "endpoints.js", "compare.js", "free.js", "watchlist.js", "tab_overview.js"]) {
    assert.ok(read(f).includes("M.loading("), f + " uses M.loading");
  }
  const idx = read("index.html");
  assert.ok(/<main id="work"[^>]*>\s*<div class="lens-load( screen)?" role="status">/.test(idx), "the initial placeholder is the lens");   // 0.28.1: screen
});

// ---------------------------------------------------------------- AT6 static
test("AT6: the line's actions use the existing helpers; no new run path; DOM via el(); no timers", () => {
  const ov = read("tab_overview.js"), ep = read("endpoints.js"), mp = read("map.js"), ws = read("workspace.js"), core = read("core.js");
  assert.ok(ep.includes("function locationLine("));
  assert.ok(/runLookup\(/.test(ep.slice(ep.indexOf("function locationLine("))) || /runLookup\(/.test(ov), "Fetch uses runLookup");
  assert.ok(/modelItems\(/.test(ep.slice(ep.indexOf("function locationLine("))), "Re-probe = the context menu's item");
  assert.ok(ov.includes("M.locationLine(") && mp.includes("M.locationLine("));
  assert.ok(ws.includes("M.tabRedirect(") && ws.includes("location.replace("));
  assert.ok(read("tab_weights.js").includes('id: "weights-modify"'));
  assert.ok(read("widgets.js").includes("readOnly"));
  for (const f of ["core.js", "endpoints.js", "tab_overview.js", "tab_weights.js", "workspace.js", "map.js"]) {
    const js = read(f);
    assert.ok(!/\bsetTimeout\b|\bsetInterval\b|requestAnimationFrame/.test(js), f);
    assert.ok(!/\/api\/(run|plan|confirm)"/.test(js.slice(js.indexOf("function locationLine(") >= 0 ? js.indexOf("function locationLine(") : js.length)), f);
  }
  assert.ok(/createElementNS/.test(core) && !/setAttribute\("style"/.test(core));
});

// ---------------------------------------------------------------- review M1, m2
test("review M1: no element call sits after a line comment (Prompt sets kept its #pr-remove box)", () => {
  for (const f of fs.readdirSync(STATIC).filter((n) => n.endsWith(".js"))) {
    const js = fs.readFileSync(path.join(STATIC, f), "utf8");
    js.split("\n").forEach((line, i) => {
      const c = line.indexOf("//");
      assert.ok(c < 0 || !/\bel\("[a-z0-9]+", \{/.test(line.slice(c)), f + ":" + (i + 1));
    });
  }
  const pr = fs.readFileSync(path.join(STATIC, "prompts.js"), "utf8");
  assert.ok(pr.split("\n").some((l) => /el\("div", \{ id: "pr-remove" \}\)/.test(l.split("//")[0])));
});

test("review m2: the workspace removes the lens even when a tab loader throws", () => {
  const ws = fs.readFileSync(path.join(STATIC, "workspace.js"), "utf8");
  assert.ok(/try \{ if \(loader\) await loader\(box, m, ctx\); \} finally \{ lens\.remove\(\); \}/.test(ws));
});

test("browser pass: a field's evidence opens in its own full-width row under the field (the columns stay put)", () => {
  const m = { model_id: "0123456789ab", fields: [{ field: "identity.name", value: "x", confidence: 0.9, sources: ["a"] }] };
  const node = M.renderOverview(h, m, new Set(), {});
  const det = find(node, (n) => n.tag === "details" && /fx-ev/.test(n.props.class || ""));
  assert.strictEqual(find(det[0], (n) => /fx-ev-body/.test((n.props && n.props.class) || "")).length, 0);
  const evRow = find(node, (n) => n.tag === "tr" && /fx-ev-row/.test(n.props.class || ""));
  assert.strictEqual(evRow.length, 1);
  assert.strictEqual(evRow[0].props.hidden, true);
  const td = find(evRow[0], (n) => n.tag === "td")[0];
  assert.strictEqual(td.props.colspan, "4");
  assert.strictEqual(find(td, (n) => /fx-ev-body/.test((n.props && n.props.class) || "")).length, 1);
});

test("browser pass: the lens is large as a view placeholder, small elsewhere (0.28.1: the size pin moved to v0281 AT2)", () => {
  const css = fs.readFileSync(path.join(STATIC, "app.css"), "utf8");
  assert.ok(/\.lens-load \.lens-mark \{ width: 40px; height: 40px; \}/.test(css));
  assert.ok(/\.lens-load\.screen \.lens-mark \{ width: clamp\(/.test(css));
});
