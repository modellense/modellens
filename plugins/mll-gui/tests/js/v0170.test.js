// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.17.0 (plan, page side): the automatic keyless check (one Plan
// click, calls in order; skipped with --no-key, no key, list), switches and sliders (untouched = omitted, the box wins,
// host-interval 0-10/0.5), the folder browser's rows, Endpoints cards/pane/URL box, catalogue duplicates and their
// Deduplicate IDs, and the static rules of the new scripts.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const path = require("path");
const { M, h, STATIC } = require("./load.js");
require(path.join(STATIC, "endpoints.js"));

const W = M.widgets;
function find(node, pred, out = []) {
  if (!node || typeof node !== "object") return out;
  if (pred(node)) out.push(node);
  for (const k of node.kids || []) find(k, pred, out);
  return out;
}
function texts(node, out = []) {
  if (!node || typeof node !== "object") { if (typeof node === "string") out.push(node); return out; }
  if (node.props && node.props.text !== undefined) out.push(String(node.props.text));
  for (const k of node.kids || []) texts(k, out);
  return out;
}

// a fake transport recording every call in order
function fakeDeps(planStatus) {
  const calls = [];
  const api = async (method, url, body) => {
    calls.push([method, url, body]);
    if (url === "/api/keyless") return { status: 200, data: { check: "CHK", job: "J1", cmdline: "mll probe x --no-key", location: "https://h.example:443/v1" } };
    if (url.startsWith("/api/keyless/")) return { status: 200, data: { state: "done", result: { ok: true, auth: "required (bearer)" } } };
    if (url === "/api/plan") return { status: planStatus || 200, data: { token: "TOK", warnings: [], plan: {} } };
    return { status: 404, data: {} };
  };
  const results = [];
  return { calls, results, deps: { api, watchJob: async (id) => { calls.push(["WATCH", id]); return { done: true, exit: 0 }; },
                                   keylessResult: (s, r) => results.push([s.check, r.ok]) } };
}

// ---------------------------------------------------------------- AT1 the keyless check runs by itself
test("AT1: one Plan click with a key set = keyless check, its job, its result, then the plan with its token", async () => {
  const f = { base_url: "https://h.example/v1", model: "m", no_key: false };
  const t = fakeDeps();
  const res = await M.newAnalysis.endpointFlow(f, true, ["W3"], t.deps, null);
  assert.deepStrictEqual(t.calls.map((c) => c[0] + " " + c[1]),
    ["POST /api/keyless", "WATCH J1", "GET /api/keyless/CHK", "POST /api/plan"]);
  assert.deepStrictEqual(t.calls[0][2], { values: { base_url: "https://h.example/v1", model: "m" } });
  assert.deepStrictEqual(t.calls[3][2], { path: ["probe"], values: { base_url: "https://h.example/v1", model: "m" }, acks: ["W3"],
                                          keyless_check: true, check: "CHK" });
  assert.deepStrictEqual(t.results, [["CHK", true]]);
  assert.strictEqual(res.check, "CHK");
  // unknown key state (null) runs it too (the server decides)
  const u = fakeDeps();
  await M.newAnalysis.endpointFlow(f, null, [], u.deps, null);
  assert.strictEqual(u.calls[0][1], "/api/keyless");
});

test("AT1: no keyless call with --no-key or no key set; Plan again reuses the check", async () => {
  for (const [f, key] of [[{ base_url: "https://h.example/v1", no_key: true }, true], [{ base_url: "https://h.example/v1", no_key: false }, false]]) {
    const t = fakeDeps();
    await M.newAnalysis.endpointFlow(f, key, [], t.deps, null);
    assert.deepStrictEqual(t.calls.map((c) => c[1]), ["/api/plan"]);
    assert.strictEqual(t.calls[0][2].keyless_check, false);
    assert.strictEqual(t.calls[0][2].check, null);
  }
  const t = fakeDeps();
  await M.newAnalysis.endpointFlow({ base_url: "https://h.example/v1" }, true, ["W1"], t.deps, "KEPT");
  assert.deepStrictEqual(t.calls.map((c) => c[1]), ["/api/plan"]);
  assert.strictEqual(t.calls[0][2].check, "KEPT");
  // Advanced's probe uses the same helper with every form value
  const a = fakeDeps();
  await M.advanced.keylessThenPlan({ base_url: "https://h.example/v1", intensity: "2" }, true,
                                   (check) => M.advanced.planBody({ path: ["probe"], label: "probe" }, { base_url: "https://h.example/v1", intensity: "2" }, [], true, check), a.deps);
  assert.deepStrictEqual(a.calls.map((c) => c[0] + " " + c[1]), ["POST /api/keyless", "WATCH J1", "GET /api/keyless/CHK", "POST /api/plan"]);
  assert.deepStrictEqual(a.calls[0][2], { values: { base_url: "https://h.example/v1", intensity: "2" } });
});

test("AT1: a refused check stops before any plan; the list body carries no keyless fields", async () => {
  const calls = [];
  const deps = { api: async (m, u) => { calls.push(u); return { status: 409, data: { error: "no" } }; }, watchJob: async () => null };
  const res = await M.newAnalysis.endpointFlow({ base_url: "https://h.example/v1" }, true, [], deps, null);
  assert.deepStrictEqual(calls, ["/api/keyless"]);
  assert.strictEqual(res.refused.status, 409);
  const b = M.newAnalysis.listPlanBody({ targets_text: "x m", parallel: null, host_interval: null }, []);
  assert.ok(!("keyless_check" in b) && !("check" in b));
  assert.deepStrictEqual(b.values, {});
});

test("AT1: the hint under Plan names the host; --no-key is told apart from the check", () => {
  assert.strictEqual(M.newAnalysis.planHint({ base_url: "https://u:p@API.example.com:8443/v1", no_key: false }, true),
    "Plan first sends one GET /models without a key to api.example.com:8443 (the keyless check) and stores its answer; then it plans.");
  assert.match(M.newAnalysis.planHint({ base_url: "openai", no_key: false }, null), /to openai \(the keyless check\)/);
  assert.match(M.newAnalysis.planHint({ base_url: "x", no_key: true }, true), /^Plan sends nothing/);
  assert.match(M.newAnalysis.planHint({ base_url: "x", no_key: false }, false), /no key is set/);
  assert.match(M.newAnalysis.NOKEY_HINT, /no credential at all \(--auth anonymous\)/);     // 0.40.0 (core 0.60.0): the wizard's text
});

test("AT1: two buttons only in the endpoint form; acks stay checkboxes", () => {
  const src = fs.readFileSync(path.join(STATIC, "newanalysis.js"), "utf8");
  const ep = src.slice(src.indexOf('field("new-base"'), src.indexOf("function render("));
  // 0.26.0: one Plan/Run button (runbutton.js paints Show plan / Run / Run now / Stop on it)
  assert.deepStrictEqual(Array.from(ep.matchAll(/el\("button"/g)).length, 1);
  assert.ok(ep.includes('id: "new-confirm", text: "Plan", onclick: press'));
  assert.ok(src.includes('type: "checkbox", class: "new-ack"'));
  assert.ok(!/keyless-first|"Keyless check"/.test(src));
  const adv = fs.readFileSync(path.join(STATIC, "advanced.js"), "utf8");
  assert.ok(!/keyless-first|text: "Keyless check"|keyless check first/.test(adv));
  assert.ok(adv.includes('type: "checkbox", class: "ack"'));
});

// ---------------------------------------------------------------- AT2 switches and sliders
test("AT2: a switch is a type=button role=switch with aria-checked; a click flips it and reports", () => {
  const n = W.switchNode(h, { id: "f-no_key", checked: false, label: "--no-key" });
  assert.strictEqual(n.tag, "button");
  assert.strictEqual(n.props.type, "button");
  assert.strictEqual(n.props.role, "switch");
  assert.strictEqual(n.props["aria-checked"], "false");
  assert.strictEqual(typeof n.props.onclick, "function");
  const attrs = { "aria-checked": "false" };
  const node = { getAttribute: (k) => attrs[k], setAttribute: (k, v) => { attrs[k] = v; } };
  const seen = [];
  W.toggleSwitch(node, (on) => seen.push(on));
  assert.strictEqual(attrs["aria-checked"], "true");
  assert.ok(W.isOn(node));
  W.toggleSwitch(node, (on) => seen.push(on));
  assert.deepStrictEqual(seen, [true, false]);
  assert.strictEqual(W.switchNode(h, { checked: true }).props["aria-checked"], "true");
  // review m7: one-letter page keys stop at a focused switch; Space/Enter/Tab/Esc do not
  assert.ok(W.switchKeeps({ key: "j" }) && W.switchKeeps({ key: "t" }) && W.switchKeeps({ key: "1" }));
  assert.ok(!W.switchKeeps({ key: " " }) && !W.switchKeeps({ key: "Enter" }) && !W.switchKeeps({ key: "Escape" }) && !W.switchKeeps({ key: "k", metaKey: true }));
});

test("AT2: slider specs from the tree's bounds; host-interval 0-10 in 0.5 steps; none without both bounds", () => {
  assert.deepStrictEqual(W.sliderSpec({ name: "intensity", kind: "int", min: 0, max: 9, default: null }),
                         { min: 0, max: 9, step: 1, boxMin: 0, boxMax: 9, boxStep: "1", def: null });
  const hi = W.sliderSpec({ name: "host_interval", kind: "float", min: 0, max: 3600, default: null });
  assert.deepStrictEqual([hi.min, hi.max, hi.step, hi.boxMax], [0, 10, 0.5, 3600]);
  assert.strictEqual(W.sliderSpec({ name: "top", kind: "int", default: 20 }), null);
  assert.strictEqual(W.sliderSpec({ name: "x", kind: "text", min: 0, max: 3 }), null);
  const n = W.sliderNode(h, "f-intensity", W.sliderSpec({ name: "intensity", kind: "int", min: 0, max: 9 }), "--intensity");
  assert.strictEqual(n.props["data-touched"], "0");
  const range = find(n, (x) => x.tag === "input" && x.props.type === "range")[0];
  assert.deepStrictEqual([range.props.min, range.props.max, range.props.step], ["0", "9", "1"]);
  assert.ok(find(n, (x) => x.tag === "input" && x.props.type === "number").length === 1);
  assert.ok(find(n, (x) => x.tag === "button" && x.props.type === "button" && x.props.text === "↺").length === 1);
  assert.deepStrictEqual(texts(n).filter((t) => t.startsWith("(default)")), ["(default)"]);
});

test("AT2: untouched = omitted; moved = the slider's value; the box wins", () => {
  assert.strictEqual(W.sliderValue({ touched: false, range: "4", box: "" }), null);
  assert.strictEqual(W.sliderValue({ touched: true, range: "4", box: "" }), "4");
  assert.strictEqual(W.sliderValue({ touched: true, range: "4", box: " 2.25 " }), "2.25");
  assert.strictEqual(W.sliderValue({ touched: false, range: "0", box: "17" }), "17");
  assert.strictEqual(W.sliderText({ def: 8 }, { touched: false }), "(default) 8");
  // New → List takes probe's list-mode bounds from the tree, else the CLI's
  const sp = M.newAnalysis.listSpecs([{ commands: [{ label: "probe", list_mode: [{ name: "parallel", kind: "int", min: 1, max: 16 }] }] }]);
  assert.deepStrictEqual([sp.parallel.min, sp.parallel.max, sp.host_interval.max, sp.host_interval.step], [1, 16, 10, 0.5]);
  assert.strictEqual(M.newAnalysis.listSpecs([]).parallel.max, 32);
  assert.deepStrictEqual(M.newAnalysis.listPlanBody({ targets_text: "x m", parallel: "4", host_interval: "0" }, []).values,
                         { parallel: "4", host_interval: "0" });
});

test("AT2: drift's sweep-only options show only with --all or --provider", () => {
  const c = { label: "drift" };
  assert.strictEqual(M.advanced.sweepShown(c, {}), false);
  assert.strictEqual(M.advanced.sweepShown(c, { all_profiles: true }), true);
  assert.strictEqual(M.advanced.sweepShown(c, { provider: "acme" }), true);
  assert.strictEqual(M.advanced.sweepShown(c, { provider: "  " }), false);
  assert.strictEqual(M.advanced.sweepShown({ label: "probe" }, {}), true);
});

// ---------------------------------------------------------------- AT3/AT4 the folder browser (page side)
test("AT3/AT4: /api/fs URLs and rows: greyed entries carry no action; footer says what was cut", () => {
  assert.strictEqual(W.fsUrl(null, false), "/api/fs");
  assert.strictEqual(W.fsUrl("/a b/ü", true), "/api/fs?path=%2Fa%20b%2F%C3%BC&hidden=1");
  const rows = W.fsRows({ entries: [{ name: "m", kind: "folder", path: "/x/m", enter: true, choose: true },
                                    { name: "w.bin", kind: "file", size: 2048, path: "/x/w.bin", choose: true },
                                    { name: "cat.db", kind: "file", size: 1, path: null, choose: false, note: "the open catalogue" },
                                    { name: "sk-***", kind: "file", path: null, choose: true, note: "name masked: type the path" }] });
  assert.deepStrictEqual(rows.map((r) => [r.name, r.enter, r.choose]),
    [["m", true, true], ["w.bin", false, true], ["cat.db", false, false], ["sk-***", false, false]]);
  assert.strictEqual(rows[1].size, "2.0 KiB");
  assert.strictEqual(W.fsFooter({ more: 3, cut: true, scanned: 20000 }), "3 more not shown: type the path · listing cut after 20000 entries: type the path");
  assert.match(W.FS_HINT, /macOS may ask/);
});

// ---------------------------------------------------------------- AT5 Endpoints
function store() { const m = new Map(); return { getItem: (k) => (m.has(k) ? m.get(k) : null), setItem: (k, v) => m.set(k, String(v)) }; }

test("AT5: Cards by default; the switch persists; garbage = Cards", () => {
  const s = store();
  assert.strictEqual(M.loadEndpointsView(s), "cards");
  M.saveEndpointsView(s, "table");
  assert.strictEqual(M.loadEndpointsView(s), "table");
  s.setItem(M.ENDPOINTS_VIEW_KEY, "grid");
  assert.strictEqual(M.loadEndpointsView(s), "cards");
  assert.strictEqual(M.loadEndpointsView({ getItem() { throw new Error("x"); } }), "cards");
  assert.strictEqual(M.ENDPOINTS_VIEW_KEY, "mll-gui.endpoints.view");
});

const ROWS = [{ name: "zeta", location: "https://api.zeta.example:443/v1/a/very/long/path/that/goes/on", style: "openai", auth: "bearer", region: "US",
                measured: { countries: ["DE"], looked_at: "2026-11-29T00:00:00+00:00", compared: "differs", note: "n" }, local: false },
              { name: "alpha", location: "http://127.0.0.1:11434/v1", style: "openai", auth: "none", region: null, measured: null, local: true }];

test("AT5: cards share filter and sort with the table; differs badge; local marked; Show and Look up", () => {
  const view = M.endpointRows(ROWS, { q: "", sort: "name" });
  const cards = M.renderCards(h, view);
  const lis = find(cards, (n) => n.tag === "li");
  assert.strictEqual(lis.length, 2);
  assert.match(texts(lis[0]).join(" "), /alpha/);                   // sorted by name, as the table
  assert.ok(find(lis[0], (n) => n.props.text === "local").length === 1);
  assert.ok(find(lis[0], (n) => n.props["data-act"] === "lookup").length === 0);
  assert.ok(find(lis[1], (n) => n.props.class === "badge warn" && n.props.text === "differs").length === 1);
  assert.ok(find(lis[1], (n) => n.props["data-act"] === "show").length === 1 && find(lis[1], (n) => n.props["data-act"] === "lookup").length === 1);
  const url = find(lis[1], (n) => n.props.class === "ep-url")[0];
  assert.strictEqual(url.props.title, ROWS[0].location);
  assert.ok(url.props.text.length <= 48 && url.props.text.includes("…"));
  const filtered = M.renderCards(h, M.endpointRows(ROWS, { q: "zeta" }));
  assert.strictEqual(find(filtered, (n) => n.tag === "li").length, 1);
});

const DOC = { host: "api.example.com", note: "registry country of the address holder, not where the servers are",
  details: { looked_at: "2026-11-29T00:00:00+00:00", countries: ["US"],
             addresses: [{ address: "192.0.2.10", class: "public", rdap: { holder: "Ex", cidr: "192.0.2.0/24", name: "EX", country: "US", registry: "arin" } }],
             domain: { domain: "example.com", registrar: "Reg", created: "2001-01-01", nameservers: ["ns1"], status: ["active"] } },
  endpoint: { region: "US" }, measured: { compared: "same" } };

test("AT5: the pane lays the stored document out in sections, with Look up", () => {
  assert.deepStrictEqual(M.hostSections(DOC).map(([t]) => t), ["Host", "Addresses", "Domain", "Region"]);
  let clicked = 0;
  const p = M.hostPane(h, "exapi · https://api.example.com:443/v1", { available: true, doc: DOC }, { onLookup: () => { clicked++; } });
  assert.deepStrictEqual(find(p, (n) => n.tag === "h4").map((n) => n.props.text), ["Host", "Addresses", "Domain", "Region"]);
  const b = find(p, (n) => n.tag === "button" && /^Refresh host details$/.test(n.props.text))[0];   // 0.22.0: was "Look up again"
  b.props.onclick();
  assert.strictEqual(clicked, 1);
  assert.match(texts(p).join("\n"), /registrar[\s\S]*Reg/);
  const none = M.hostPane(h, "x", { available: false, reason: "local server" }, {});
  assert.match(texts(none).join(" "), /local server: no host details/);
});

test("AT5: the URL box names a URL or a known endpoint; Look up runs endpoints lookup <URL>", () => {
  assert.deepStrictEqual(M.typedTarget(" https://api.example.com/v1 "), { url: "https://api.example.com/v1" });
  assert.deepStrictEqual(M.typedTarget("openai"), { name: "openai", location: "" });
  // 0.21.0 (G3): a bare host is looked up over https (was null)
  assert.deepStrictEqual(M.typedTarget("api.example.com"), { url: ["https", "//api.example.com"].join(":") });
  assert.deepStrictEqual(M.lookupValues({ url: "https://api.example.com/v1" }), { targets: ["https://api.example.com/v1"] });
  const src = fs.readFileSync(path.join(STATIC, "endpoints.js"), "utf8");
  assert.ok(src.includes('"/api/endpoint-host?" + q') && src.includes('"url=" + encodeURIComponent('));
  assert.ok(src.includes('M.consoleRun(LOOKUP, v, "run")'));
});

// ---------------------------------------------------------------- AT6 duplicates
const A1 = "aaaaaaaaaaa1", A2 = "aaaaaaaaaaa2", A3 = "aaaaaaaaaaa3", C1 = "ccccccccccc1", C2 = "ccccccccccc2", C3 = "ccccccccccc3";
const CAT = { duplicates: [{ label: "https://host/v1 · m", kind: "endpoint", kept: A2, members: [A2, A1], held: [], remove: [A1] },
                           { label: "/models/llama", kind: "file", kept: C3, members: [C3, C2, C1], held: [C1], remove: [C2] },
                           { label: "bad", kept: "zz", members: ["zz", A3] }] };

test("AT6: sets checked; chip text; Deduplicate = all but the kept and the held (one set or all)", () => {
  const sets = M.dupes.dupSets(CAT);
  assert.strictEqual(sets.length, 2);
  assert.strictEqual(M.dupes.dupChip(sets), "duplicates: 2 sets");
  assert.strictEqual(M.dupes.dupChip(sets.slice(0, 1)), "duplicates: 1 set");
  assert.strictEqual(M.dupes.dupChip([]), "");
  assert.deepStrictEqual(M.dupes.dedupeIds(sets, null), [A1, C2]);
  assert.deepStrictEqual(M.dupes.dedupeIds(sets, 1), [C2]);
  assert.deepStrictEqual(M.dupes.dedupeIds(sets, 9), []);
});

test("AT6: the Duplicates filter groups the sets, newest first, marking kept and held", () => {
  const sets = M.dupes.dupSets(CAT);
  const models = [A1, A2, C1, C2, C3].map((id) => ({ model_id: id, kind: id[0] === "a" ? "endpoint" : "file", name: id }));
  const rows = M.dupes.dupRows(models, sets, {});
  assert.deepStrictEqual(rows.map((r) => (r.type === "group" ? "G:" + r.label : r.model.model_id + ":" + r.mark)),
    ["G:https://host/v1 · m · keep " + A2, A2 + ":kept (most detail)", A1 + ":duplicate: Deduplicate removes it",
     "G:/models/llama · keep " + C3, C3 + ":kept (most detail)", C2 + ":duplicate: Deduplicate removes it", C1 + ":kept (has children)"]);
  assert.strictEqual(rows[0].set, 0);
  assert.strictEqual(rows[0].providerText, "1 to remove");
  const closed = M.dupes.dupRows(models, sets, { closed: new Set(["dup:/models/llama"]) });
  assert.strictEqual(closed.length, 4);
  assert.ok(rows.every((r) => r.posinset >= 1 && r.setsize >= 1));        // aria positions, as the catalogue's rows
});

// ---------------------------------------------------------------- AT7 static rules
test("AT7: the new scripts: el()/h only, no timers or rAF, listed in index.html before advanced.js", () => {
  const html = fs.readFileSync(path.join(STATIC, "index.html"), "utf8");
  for (const name of ["widgets.js", "dupes.js"]) {
    const src = fs.readFileSync(path.join(STATIC, name), "utf8");
    for (const bad of ["innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "setTimeout", "setInterval", "requestAnimationFrame", "eval("]) {
      assert.ok(!src.includes(bad), name + ": " + bad);
    }
    assert.ok(html.indexOf("/" + name) > 0 && html.indexOf("/" + name) < html.indexOf("/advanced.js"), name);
  }
  assert.ok(!/document\.createElement/.test(fs.readFileSync(path.join(STATIC, "widgets.js"), "utf8")));
});
