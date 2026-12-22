// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.43.0 (core): input icons of the Free and Anonymous rows (AT2), "public listing (host)" names (AT3),
// the intros behind a "?" beside each heading (AT4), New analysis as sub-tabs (AT5; its page in v0430_new.test.js).
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const path = require("path");
globalThis.location = globalThis.location || { hash: "" };
const { M, h, STATIC } = require("./load.js");
require(path.join(STATIC, "endpoints.js"));
require(path.join(STATIC, "map.js"));
const read = (f) => fs.readFileSync(path.join(STATIC, f), "utf8");
const sv = (tag, props, ...kids) => ({ tag, props: props || {}, kids: kids.flat().filter(Boolean) });
const find = (n, p) => !n || typeof n !== "object" ? [] : (p(n) ? [n] : []).concat((n.kids || []).flatMap((k) => find(k, p)));
const textOf = (n) => (n && typeof n === "object" ? (n.props.text || "") + (n.kids || []).map(textOf).join("") : typeof n === "string" ? n : "");
const A = "0123456789ab", B = "ba9876543210", C = "cccccccccccc";
const yes = (kind, source) => ({ kind, state: "yes", source });
const brief = (xs) => xs.map((i) => [i.kind, i.state, i.source]);

// ---------------------------------------------------------------- AT2
test("AT2: per kind a measurement wins, then what the reference data lists, then a chat", () => {
  const rowOf = (id) => ({ [A]: { inputs: [yes("text", "chat"), { kind: "image", state: "no", source: "measured" }] } })[id];
  const offer = { model: "m:free", inputs: [yes("text", "models.dev"), yes("image", "models.dev"), yes("pdf", "models.dev"), { kind: "smell", state: "yes" }, null, { kind: "audio", state: "no" }] };
  assert.deepStrictEqual(brief(M.rowInputs({ model: "m:free", saved: [{ id: A }], offer }, rowOf)),
                         [["text", "yes", "models.dev"], ["image", "no", "measured"], ["pdf", "yes", "models.dev"]]);
  assert.deepStrictEqual(brief(M.rowInputs({ model: "m:free", saved: [{ id: A }], offer: { model: "m:free" } }, rowOf)),
                         [["text", "yes", "chat"], ["image", "no", "measured"]]);                // an older core: no `inputs`
  assert.deepStrictEqual(M.rowInputs({ model: "m", saved: [], offer: { inputs: "x" } }, null), []);
});

test("AT2: a row for every model counts the saved ones that take a kind; a measured no is no yes", () => {
  const inputs = { [A]: [yes("text", "chat"), yes("image", "models.dev")], [B]: [yes("text", "chat"), { kind: "image", state: "no", source: "measured" }], [C]: [] };
  const r = { model: "all", saved: [A, B, C].map((id) => ({ id })), offer: { inputs: [] } };
  const items = M.rowInputs(r, (id) => ({ inputs: inputs[id] }));
  assert.deepStrictEqual(items.map(M.inputLabel), ["Input: text (2 of 3 saved models)", "Input: image (1 of 3 saved models)"]);
});

test("AT2: both tabs draw the icons; an unknown row reads - and says why; the column explains its icons", () => {
  const offer = { model: "m:free", source: "openrouter", provider: "P", status: "current", inputs: [yes("image", "models.dev")] };
  const anon = { model: "all", source: "tiers", provider: "ovh", status: "current", anonymous: "documented", inputs: [] };
  const doc = { offers: [offer], anonymous: [anon], saved: [] };
  const free = M.renderRows(h, M.freeTabRows(doc, doc.offers, {}, null), null, sv, {});
  assert.deepStrictEqual(find(free, (n) => /in-icon/.test(n.props.class || "")).map((n) => n.props.title), ["Input: image"]);
  const at = M.renderRows(h, M.anonTabRows(doc, [], {}, null), null, sv, {});
  const cell = find(at, (n) => n.props.class === "in-cell")[0];
  assert.strictEqual(textOf(cell), "-");
  assert.strictEqual(cell.kids[0].props.title, M.INPUTS_UNKNOWN);
  assert.strictEqual(find(at, (n) => n.tag === "th" && n.props.text === "Inputs")[0].props.title, M.INPUT_LEGEND);
});

// ---------------------------------------------------------------- AT3
const LLM7 = { model_id: A, kind: "endpoint", location: "https://api.llm7.io/v1", display_label: "public listing", display_id: "api.llm7.io",
               provider: { name: "llm7" }, updated_at: "2026-12-14T10:00:00+00:00", special: ["nokey_chat"] };
test("AT3: a public listing names its endpoint; the title has the full URL; a real name still wins", () => {
  const d = M.displayName(LLM7, A);
  assert.strictEqual(d.text, "public listing (api.llm7.io)");
  const p = M.nameProps(d, "x", 120);
  assert.ok(p.class === "x name-label" && p.title.startsWith("https://api.llm7.io/v1") && p.title.includes(M.NAME_LABEL_TITLE));
  assert.strictEqual(M.displayName(Object.assign({ name: "n" }, LLM7)).text, "n");
  assert.notStrictEqual(M.displayName({ display_label: "weights.bytenn", opaque: true }).title, M.NAME_LABEL_TITLE);
});

test("AT3: a long host keeps its first label and its end; hosts of one provider stay apart", () => {
  const ovh = "oai.endpoints.kepler.ai.cloud.ovh.net", s = M.shortId(ovh);
  assert.ok(s === ovh, s);                              // 40 characters fit whole
  const t = M.shortId(ovh, 24);
  assert.ok(t.startsWith("oai.endpoints…") && t.endsWith("ovh.net") && t.length <= 24, t);
  assert.strictEqual(M.displayName({ display_label: "public listing", display_id: ovh }).full, "public listing (" + ovh + ")");
  assert.strictEqual(M.nameProps(M.displayName({ display_label: "public listing", display_id: ovh }), "", 200, { full: true }).text, "public listing (" + ovh + ")");
  const yaml = fs.readFileSync(path.join(STATIC, "../../../../modellens/endpoints.yaml"), "utf8");      // review W1, W2: every shipped base
  const bases = Array.from(new Set(Array.from(yaml.matchAll(/base_url: *["']?https?:\/\/([^\s"'#]+)/g), (m) => m[1].replace(/^([^/]+)\/v1$/, "$1"))));
  assert.ok(bases.length > 200 && bases.includes("api.fireworks.ai/inference/v1"));
  for (const x of ["api.fireworks.ai/inference", "openrouter.ai/api", "openrouter.ai/api/v1", "ollama.com/", "ollama.com"]) if (!bases.includes(x)) bases.push(x);
  for (const n of [24, 26, 30, 40]) assert.strictEqual(new Set(bases.map((x) => M.shortId(x, n))).size, bases.length, "two bases read the same at " + n);
  const hosts = ["coding", "coding-intl", "cn-hongkong", "token-plan.ap-southeast-1"].map((x) => x + ".dashscope.aliyuncs.com");
  for (const n of [26, 28, 32]) assert.strictEqual(new Set(hosts.map((x) => M.shortId(x, n))).size, 4, String(n));
  assert.strictEqual(M.shortId("a".repeat(40)), "a".repeat(40));
  assert.strictEqual(M.shortId("a".repeat(41)).length, 40);
  assert.strictEqual(M.shortId(null), "");
});

test("AT3: where room is short the host stays and the generic words go", () => {
  const d = M.displayName(LLM7);
  assert.strictEqual(M.nameText(d, 40), "public listing (api.llm7.io)");
  assert.strictEqual(M.nameText(d, 26), "api.llm7.io");
  assert.ok(M.nameText({ text: "a name", label: false }, 4).startsWith("a"));
  const row = M.renderCatalogueRow(h, { model: LLM7, depth: 0 }, {});
  const nm = find(row, (n) => /\bnm\b/.test(n.props.class || ""))[0];
  assert.ok(nm.props.text === "api.llm7.io" && /name-label/.test(nm.props.class));
  assert.strictEqual(M.filterModels([LLM7], { q: "llm7.io" }).length, 1);
  assert.ok(M.map.matchesQ(Object.assign({}, LLM7, { location: "" }), "llm7.io"));
});

test("AT3: the Anonymous row of a saved endpoint reads like an offer's: name, provider, day", () => {
  const rowOf = (id) => (id === A ? LLM7 : null);
  const rows = M.anonTabRows({ offers: [], anonymous: [], saved: [] }, [LLM7], {}, rowOf);
  assert.deepStrictEqual(rows.map((r) => [r.provider, r.last_checked, r.source, r.where]), [["llm7", "2026-12-14", "saved", "https://api.llm7.io/v1"]]);
  const a = find(M.renderRows(h, rows, rowOf, sv, {}), (n) => n.tag === "a" && n.props.href === "#/model/" + A)[0];
  assert.ok(a.props.text === "public listing (api.llm7.io)" && a.props.title.startsWith("https://api.llm7.io/v1"));
  assert.strictEqual(M.anonTabRows({}, [LLM7], { provider: "llm7" }, rowOf).length, 1);
  assert.strictEqual(M.anonTabRows({}, [LLM7], { provider: "ovh" }, rowOf).length, 0);
  assert.strictEqual(M.anonTabRows({}, [LLM7], { source: "tiers" }, rowOf).length, 0);
});

// ---------------------------------------------------------------- AT4
test("AT4: helpTip takes lines: the term bold, commands as code, spans only; nothing = no tip", () => {
  const t = M.helpTip(h, [["Filter", "only filters"], null, ["", "as stored by `mll x`."], ["x", "  "], "bad"]);
  const pop = find(t, (n) => n.props.role === "tooltip")[0];
  assert.strictEqual(pop.props.id, t.props["aria-describedby"]);
  assert.deepStrictEqual(pop.kids.map(textOf), ["Filter: only filters", "as stored by mll x."]);
  assert.deepStrictEqual(find(pop, (n) => n.tag === "code").map(textOf), ["mll x"]);
  assert.ok(find(pop, () => true).every((n) => ["span", "strong", "code"].includes(n.tag)));
  assert.strictEqual(M.helpTip(h, []), null);
  assert.strictEqual(M.helpTip(h, [["a", ""]]), null);
  const row = M.titleTip(h, "h3", "Free", [["a", "b"]]);
  assert.deepStrictEqual(row.kids.map((k) => k.tag), ["h3", "span"]);
  assert.strictEqual(textOf(row.kids[0]), "Free");                          // the help is no part of the heading's name
  assert.strictEqual(row.kids[1].props["aria-label"], "About Free");
});

test("AT4: every view has its introduction behind the ?, with its facts", () => {
  const facts = [
    ["endpoints.js", '"Endpoints"', M.ENDPOINTS_INTRO, ["$MODELLENS_HOME/endpoints.yaml", "shipped", "mll endpoints lookup", "registry country of the address holder, not where the servers are",
                     "evidence, not a verdict", "sends nothing", "DNS and RDAP queries to public registries", "no key", "at once in the console"]],
    ["newanalysis.js", '"New analysis"', M.newAnalysis.INTRO, ["planned first", "GET /models, no key", "only when you press Run", "Plan first off", "one click", "warning", "large plan", "import a scan", "local model"]],
    ["proxy.js", '"Proxy"', M.PROXY_INTRO, ["between an agent and its LLM API", "unchanged", "agent's own key", "hashes and counts only", "live", "report"]],
    ["free.js", '"Free"', M.FREE_INTRO, ["mll free update", "may log or train on prompts", "mll free show", "no request", "press Run"]],
    ["watchlist.js", '"Watchlist"', M.WATCHLIST_INTRO, ["not a verdict", "which rule matched, from what source and when", "Nothing goes out with your key", "Check and Probe show what they send in the row", "mll free update".slice(4), "free tiers change"]],
    ["opaque.js", '"Unreadable models"', M.OPAQUE_INTRO, ["cannot read", "SHA-256", "first bytes", "encrypted or compressed", "Nothing is decrypted or run"]],
    ["monitor.js", '"Drift sweep"', M.SWEEP_INTRO, ["mll drift --all", "one provider's", "Plan shows what would be sent", "Run sends it", "Commands → drift"]],
    ["monitor.js", '"Triage"', M.TRIAGE_INTRO, ["tier 1 exposures", "tier 2 measured contradictions", "tier 3 claims", "by confidence, then date", "not a verdict", "mll triage", "no request"]]];
  for (const [f, title, intro, want] of facts) {
    assert.ok(intro.every(([a, b]) => (a + ": " + b).length <= 190), title + ": short lines");       // 0.42.0's rule
    const tip = M.helpTip(h, intro), text = textOf(tip);
    for (const w of want) assert.ok(text.includes(w), title + " lost: " + w);
    const src = read(f);
    assert.match(src, new RegExp("M\\.titleTip\\(el, [^,]+, " + title + ", "), title);
    assert.ok(!/class: "muted", text: \w*INTRO/.test(src) && !src.includes("introLines"), f + ": no intro left in the page");
  }
});

// ---------------------------------------------------------------- AT5
test("AT5: every New analysis sub-tab is a route and an allowed link; nothing else is", () => {
  const ids = M.newAnalysis.MODES.map((m) => m.id);
  assert.deepStrictEqual(ids, ["endpoint", "local", "list", "all", "import"]);
  for (const id of ids) {
    assert.deepStrictEqual(M.parseHash("#/new/" + id), { view: "new", mode: id });
    assert.ok(M.okHref("#/new/" + id), id);
  }
  assert.deepStrictEqual(M.parseHash("#/new"), { view: "new" });
  for (const bad of ["#/new/nope", "#/new/list/x", "#/new/"]) { assert.strictEqual(M.parseHash(bad).view, "error", bad); assert.ok(!M.okHref(bad), bad); }
  const src = read("newanalysis.js");
  assert.ok(src.includes("M.subTabs(el, ") && !src.includes("radiogroup"));
});
