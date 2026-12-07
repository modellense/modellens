// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.34.2 (plan addenda G3, G4–G6, G7 and; owner
// 2026-12-07): with Plan first off, Probe/Drift/Evaluate from menus, the Map panel, keys and the multi-select run in one
// press through shell.consoleRun (skip_plan; probe runs the keyless check first); removal keeps its dry run; a typed shell
// line never skips. Map keys p (probe, anywhere on the Map view) and h (= ?); the help window closes from anywhere; the
// help sheet and the handled keys match both ways.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");
globalThis.location = globalThis.location || { hash: "" };

// a minimal DOM: elements for M.el, and a document that records its listeners
class N {
  constructor(tag) { this.tag = tag; this.tagName = String(tag).toUpperCase(); this.children = []; this.attrs = {}; this.listeners = {}; this.className = ""; this.textContent = ""; this.style = {}; this.hidden = false; }
  setAttribute(k, v) { this.attrs[k] = v; }
  getAttribute(k) { return this.attrs[k]; }
  addEventListener(k, f) { (this.listeners[k] = this.listeners[k] || []).push(f); }
  append(...k) { this.children.push(...k); }
  focus() { this.focused = true; }
  insertBefore(n) { this.children.unshift(n); }
  querySelector() { return null; }
  removeAttribute(k) { delete this.attrs[k]; }
  removeChild(c) { this.children = this.children.filter((x) => x !== c); }
  get firstChild() { return this.children[0]; }
  get classList() { const n = this; return { add: (c) => { n.className += " " + c; }, remove() {}, toggle() {}, contains: () => false }; }
}
const docListeners = [];
globalThis.document = {
  createElement: (t) => new N(t),
  createTextNode: (s) => { const n = new N("#text"); n.textContent = s; return n; },
  getElementById: () => null,
  querySelectorAll: () => [],
  body: new N("body"),
  addEventListener: (type, f, capture) => { docListeners.push({ type, f, capture: Boolean(capture === true || (capture && capture.capture)) }); },
  removeEventListener: (type, f, capture) => {
    const c = Boolean(capture === true || (capture && capture.capture));
    const i = docListeners.findIndex((l) => l.type === type && l.f === f && l.capture === c);
    if (i >= 0) docListeners.splice(i, 1);
  },
};
const { M, h, STATIC } = require("./load.js");
require(path.join(STATIC, "endpoints.js"));
require(path.join(STATIC, "contextmenu.js"));
require(path.join(STATIC, "map.js"));
const read = (f) => fs.readFileSync(path.join(STATIC, f), "utf8");

const A = "a1b2c3d4e5f6";
const EP = { model_id: A, kind: "endpoint", location: "https://api.example.test/v1", model_hint: "m", api_style: "openai", updated_at: "x" };

// the page's console and API, recorded
function harness(reply) {
  const calls = [], entries = [], watched = [];
  const saved = { api: M.api, consoleEntry: M.consoleEntry, openDrawer: M.openDrawer, showHistoryTab: M.showHistoryTab,
                  watchJob: M.advanced.watchJob, keySet: M.advanced.keySet, pen: M.advanced.planEntryNodes, err: M.advanced.errorNodes,
                  dry: M.advanced.dryRunNodes, kn: M.advanced.keylessNodes, loadLists: M.advanced.loadLists };
  M.api = async (method, url, body) => {
    calls.push({ method, url, body });
    if (url.startsWith("/api/model/")) return { status: 200, data: EP };
    if (url === "/api/keyless") return { status: 200, data: { job: "kj", check: "chk1", cmdline: "", location: EP.location } };
    if (url.startsWith("/api/keyless/")) return { status: 200, data: { result: { ok: true } } };
    if (url === "/api/start") return { status: 200, data: { key_set: true } };
    return reply(url, body);
  };
  M.consoleEntry = (e) => { entries.push(e); return { id: entries.length }; };
  M.openDrawer = () => {}; M.showHistoryTab = () => {};
  M.advanced.watchJob = async (id) => { watched.push(id); };
  M.advanced.keySet = async () => true;
  M.advanced.planEntryNodes = () => new N("div"); M.advanced.errorNodes = () => new N("div");
  M.advanced.dryRunNodes = () => new N("div"); M.advanced.keylessNodes = () => new N("div");
  M.advanced.loadLists = () => {};
  const restore = () => {
    M.api = saved.api; M.consoleEntry = saved.consoleEntry; M.openDrawer = saved.openDrawer; M.showHistoryTab = saved.showHistoryTab;
    M.advanced.watchJob = saved.watchJob; M.advanced.keySet = saved.keySet; M.advanced.planEntryNodes = saved.pen;
    M.advanced.errorNodes = saved.err; M.advanced.dryRunNodes = saved.dry; M.advanced.keylessNodes = saved.kn; M.advanced.loadLists = saved.loadLists;
  };
  return { calls, entries, watched, restore };
}
const ranReply = (url) => (url === "/api/plan" ? { status: 200, data: { ran: true, job: "j1", cmdline: "mll x", plan: { targets: [] } } }
  : url === "/api/remove/dry-run" ? { status: 200, data: { token: "t", count: 1, cmdline: "" } }
  : { status: 200, data: { job: "r1", cmdline: "" } });
async function withPlanFirst(on, reply, fn) {
  M.runButton.setPlanFirst(on, false);
  const hs = harness(reply || ranReply);
  try { await fn(hs); } finally { hs.restore(); M.runButton.setPlanFirst(true, false); }
  return hs;
}
const plans = (hs) => hs.calls.filter((c) => c.url === "/api/plan");

test("AT-G3: Plan first off: a console drift posts skip_plan without expect_plan; a ran reply watches the job", async () => {
  await withPlanFirst(false, null, async (hs) => {
    const res = await M.consoleRun(["drift"], { pid: A }, "plan");
    const p = plans(hs);
    assert.strictEqual(p.length, 1);
    assert.strictEqual(p[0].body.skip_plan, true);
    assert.ok(!("expect_plan" in p[0].body));
    assert.strictEqual(res.done, "run");
    assert.deepStrictEqual(hs.watched, ["j1"]);
    assert.ok(hs.entries.some((e) => /\(run at once: Plan first is off\)/.test(e.title)), "m2: the entry says why it ran");
    assert.ok(!hs.entries.some((e) => /with your ticks/.test(e.title)));
  });
});

test("AT-G3 (m1): a stopped reply leaves a plan entry naming the reason, with the Run button's token", async () => {
  const stopped = (url) => (url === "/api/plan" ? { status: 200, data: { token: "tok", stopped: "the plan is large", cmdline: "", plan: { targets: [{ requests_min: 200, requests_max: 200 }] } } } : ranReply(url));
  await withPlanFirst(false, stopped, async (hs) => {
    const res = await M.consoleRun(["evaluate"], { target: A }, "plan");
    assert.strictEqual(res.done, "plan");
    assert.strictEqual(res.stopped, "the plan is large");
    const e = hs.entries.find((x) => x.kind === "plan");
    assert.ok(/\(stopped: the plan is large\)/.test(e.title), e.title);
    assert.deepStrictEqual(hs.watched, []);
    assert.strictEqual(M.pendingPlan().kind, "plan");
    M.discardPending();
  });
});

test("AT-G3 (M1): Plan first off: a console probe runs the keyless check first, then the skip with keyless_check and check", async () => {
  await withPlanFirst(false, null, async (hs) => {
    await M.consoleRun(["probe"], { base_url: EP.location, model: "m", style: "openai" }, "plan");
    const urls = hs.calls.map((c) => c.url);
    const k = urls.indexOf("/api/keyless"), p = urls.indexOf("/api/plan");
    assert.ok(k >= 0 && p > k, urls.join(" "));
    const body = hs.calls[p].body;
    assert.strictEqual(body.skip_plan, true);
    assert.strictEqual(body.keyless_check, true);
    assert.strictEqual(body.check, "chk1");
    assert.ok(hs.watched.includes("kj"));
  });
});

test("AT-G3 (M1): no keyless check for drift/evaluate, nor with no_key or a style without one", async () => {
  await withPlanFirst(false, null, async (hs) => {
    await M.consoleRun(["drift"], { pid: A }, "plan");
    await M.consoleRun(["probe"], { base_url: EP.location, model: "m", no_key: true }, "plan");
    await M.consoleRun(["probe"], { base_url: EP.location, model: "m", style: "gemini" }, "plan");
    assert.ok(!hs.calls.some((c) => c.url === "/api/keyless"));
    assert.ok(plans(hs).every((c) => c.body.skip_plan === true));
  });
});

test("AT-G3: Plan first on (control): no skip_plan, no keyless check from the console", async () => {
  const planned = (url) => (url === "/api/plan" ? { status: 200, data: { token: "tok", cmdline: "", plan: { targets: [] } } } : ranReply(url));
  await withPlanFirst(true, planned, async (hs) => {
    await M.consoleRun(["probe"], { base_url: EP.location, model: "m", style: "openai" }, "plan");
    await M.consoleRun(["drift"], { pid: A }, "plan");
    assert.strictEqual(plans(hs).length, 2);
    assert.ok(plans(hs).every((c) => !("skip_plan" in c.body)));
    assert.ok(!hs.calls.some((c) => c.url === "/api/keyless"));
    M.discardPending();
  });
});

test("AT-G3: removal keeps its dry run, Show stays /api/run, a typed shell line never skips (Plan first off)", async () => {
  const parsed = (url, body) => (url === "/api/shell/parse" ? { status: 200, data: { path: ["drift"], values: { pid: A }, route: "plan", kept: "drift " + A } } : ranReply(url, body));
  await withPlanFirst(false, parsed, async (hs) => {
    const s = M.ctxMenu.modelItems(EP, { ctx: {}, sel: null, modify: false });
    await s.remove[0].run();
    await s.forms.find((x) => x.cmd === "show").run();
    assert.ok(hs.calls.some((c) => c.url === "/api/remove/dry-run"));
    assert.ok(hs.calls.some((c) => c.url === "/api/run" && c.body.path[0] === "show"));
    M.discardPending();
    hs.calls.length = 0;
    const st = M.newShell();
    await M.shellSubmit("drift " + A, { api: M.api, consoleEntry: M.consoleEntry, watchJob: async () => {}, recall: M.newRecall(), state: st,
                                         nodes: { plan: () => ({}), refusal: () => ({}), dryrun: () => ({}) } });
    assert.strictEqual(plans(hs).length, 1);
    assert.ok(!("skip_plan" in plans(hs)[0].body));
  });
});

test("AT-G3: menu Probe, panel Drift, keys r/d/p and the endpoint line's Probe all skip with Plan first off", async () => {
  await withPlanFirst(false, null, async (hs) => {
    const s = M.ctxMenu.modelItems(EP, { ctx: {}, sel: null, modify: false, onMap: true });
    await s.forms.find((x) => x.cmd === "probe").run();
    const walk = (n, out = []) => { for (const c of n.children || []) { out.push(c); walk(c, out); } return out; };
    const drift = walk(M.map.actionRow(EP)).find((n) => n.tag === "button" && n.textContent === "Drift");
    await drift.listeners.click[0]();
    const S = M.map.state;
    S.models = [EP]; S.sel = A; S.multi = new Set();
    for (const k of ["r", "d", "p"]) {
      const ev = { key: k, preventDefault() {}, stopPropagation() { this.stopped = true; } };
      M.map.onKey(ev);
      assert.ok(ev.stopped, k);
      await new Promise((r) => setImmediate(r));
      await new Promise((r) => setImmediate(r));
    }
    const line = M.locationLine(h, { model: EP, row: {}, host: null, ctx: {} });
    const find = (n, out = []) => { if (n && n.tag === "button") out.push(n); for (const k of (n && n.kids) || []) if (k && typeof k === "object") find(k, out); return out; };
    const probe = find(line).find((b) => b.props["aria-label"] === "Probe");
    await probe.props.onclick();
    await new Promise((r) => setImmediate(r));
    const p = plans(hs);
    assert.strictEqual(p.length, 6, "menu, panel, r, d, p, endpoint line");
    assert.ok(p.every((c) => c.body.skip_plan === true && !("expect_plan" in c.body)));
    assert.deepStrictEqual(p.map((c) => c.body.path[0]), ["probe", "drift", "probe", "drift", "probe", "probe"]);
    S.sel = null; S.models = [];
  });
});

test("AT-G3 (n2): the multi-select marks a model done only after a plan, run or warnings result; it uses consoleRun", () => {
  const mp = read("map.js"), body = mp.slice(mp.indexOf("function renderMulti("), mp.indexOf("function focusNode("));
  assert.ok(/M\.consoleRun\(path, vals, "plan"\)/.test(body));
  const add = body.indexOf("S.visited.add("), run = body.indexOf("M.consoleRun(");
  assert.ok(add > run, "visited is marked after consoleRun returns");
  assert.ok(/"plan", "run", "warnings"/.test(body));
});

test("AT-G3 (G3.3, m4): labels and titles follow the switch", () => {
  const on = M.ctxMenu.modelItems(EP, { ctx: {}, sel: null, modify: false });
  assert.deepStrictEqual(on.forms.map((x) => x.label), ["Show", "Plan a probe", "Plan a drift check", "Plan an evaluation"]);
  assert.ok(on.forms.slice(1).every((x) => /nothing is sent until you press Run there/.test(x.title)));
  M.runButton.setPlanFirst(false, false);
  try {
    const off = M.ctxMenu.modelItems(EP, { ctx: {}, sel: null, modify: false });
    assert.deepStrictEqual(off.forms.map((x) => x.label), ["Show", "Probe", "Run drift", "Evaluate"]);
    for (const x of off.forms.slice(1)) assert.strictEqual(x.title, "Runs at once (Plan first is off); stops at the plan on a warning or a large plan");
    assert.ok(/dry run/.test(off.remove[0].title));
    const line = M.locationLine(h, { model: EP, row: {}, host: null, ctx: {} });
    const find = (n, out = []) => { if (n && n.tag === "button") out.push(n); for (const k of (n && n.kids) || []) if (k && typeof k === "object") find(k, out); return out; };
    const probe = find(line).find((b) => b.props["aria-label"] === "Probe");
    assert.ok(/Runs at once/.test(probe.props.title), probe.props.title);
  } finally { M.runButton.setPlanFirst(true, false); }
});

test("AT-G3 (n1): Look up's route is run", () => { assert.strictEqual(M.ctxMenu.ROUTE_OF.endpoints, "run"); });

// ------------------------------------------------------------------ G4–G6
const kev = (o) => Object.assign({ key: "", ctrlKey: false, metaKey: false, altKey: false, targetTag: "BODY", targetEditable: false, targetId: "", mod: false, paletteOpen: false, serverDown: false, view: "map" }, o);

test("AT-G4 (M4): p on the Map view probes from anywhere; elsewhere it is the palette; Cmd/Ctrl-K is the palette everywhere", () => {
  assert.deepStrictEqual(M.keyAction(kev({ key: "p" })), { action: "mapProbe" });
  assert.deepStrictEqual(M.keyAction(kev({ key: "p", view: "list" })), { action: "palette" });
  assert.deepStrictEqual(M.keyAction(kev({ key: "p", view: "discover" })), { action: "palette" });
  assert.strictEqual(M.keyAction(kev({ key: "p", targetTag: "INPUT" })), null);
  assert.deepStrictEqual(M.keyAction(kev({ key: "k", mod: true, metaKey: true })), { action: "palette" });
  assert.strictEqual(M.keyAction(kev({ key: "p", repeat: true })), null, "m3: a held p never repeats");
  assert.deepStrictEqual(M.keyAction(kev({ key: "h" })), { action: "mapHelp" });
  assert.deepStrictEqual(M.keyAction(kev({ key: "?" })), { action: "mapHelp" });
  assert.strictEqual(M.keyAction(kev({ key: "h", view: "list" })), null);
  const fe = M.fromEvent({ key: "p", target: { tagName: "BODY" }, repeat: true }, null, { platform: "MacIntel", paletteOpen: false, serverDown: false, view: "map" });
  assert.strictEqual(fe.view, "map");
  assert.strictEqual(fe.repeat, true);
  assert.ok(/a\.action === "mapProbe"/.test(read("workspace.js")) && /probeSelected\(\)/.test(read("workspace.js")));
  assert.ok(/a\.action === "mapHelp"/.test(read("workspace.js")));
});

function fakeEls() {
  return { helpBox: new N("div"), stage: new N("svg"), card: Object.assign(new N("div"), { hidden: true }), hintLine: new N("div"),
           search: new N("input"), insp: new N("aside"), helpNote: new N("p") };
}
function mapState(sel) {
  const S = M.map.state;
  S.els = fakeEls(); S.els.helpBox.hidden = true; S.mounted = true; S.models = [EP]; S.sel = sel; S.multi = new Set(); S.hintSticky = null;
  S.lay = { nodes: [], byId: new Map() };
  return S;
}

test("AT-G4: p with nothing selected sends nothing, says so, and never reaches the palette; repeat ignored", async () => {
  const hs = harness(ranReply);
  try {
    const S = mapState(null);
    const ev = { key: "p", preventDefault() { this.pd = true; }, stopPropagation() { this.stopped = true; } };
    M.map.onKey(ev);
    assert.ok(ev.stopped && ev.pd);
    assert.ok(/select a model first/.test(S.els.hintLine.textContent));
    assert.strictEqual(M.map.probeSelected(), false);
    S.sel = A;
    const rep = { key: "p", repeat: true, preventDefault() {}, stopPropagation() { this.stopped = true; } };
    M.map.onKey(rep);
    await new Promise((r) => setImmediate(r));
    assert.strictEqual(hs.calls.length, 0);
    assert.strictEqual(M.map.probeSelected(), true);
    await new Promise((r) => setImmediate(r)); await new Promise((r) => setImmediate(r));
    assert.ok(plans(hs).length === 1 && plans(hs)[0].body.path[0] === "probe");
    M.discardPending();
  } finally { hs.restore(); M.map.state.sel = null; }
});

test("AT-G5 (M2, M3): the help window: h = ?, closes from anywhere with ? h Esc, one toggle per key, listener gone after", () => {
  const S = mapState(null);
  const capture = () => docListeners.filter((l) => l.type === "keydown" && l.capture);
  assert.strictEqual(capture().length, 0);
  // h opens like ? (map focused)
  const ev = (k, target) => ({ key: k, target: target || document.body, ctrlKey: false, metaKey: false, altKey: false,
                               preventDefault() { this.pd = true; }, stopPropagation() { this.stopped = true; } });
  M.map.onKey(ev("h"));
  assert.strictEqual(S.els.helpBox.hidden, false);
  assert.strictEqual(capture().length, 1);
  // with the map focused the capture listener runs first and stops it: onKey never sees it (no reopen)
  for (const k of ["?", "h", "Escape"]) {
    if (S.els.helpBox.hidden) M.map.toggleHelp(true);
    assert.strictEqual(capture().length, 1);
    const e = ev(k);
    capture()[0].f(e);
    assert.ok(e.pd && e.stopped, k);
    assert.strictEqual(S.els.helpBox.hidden, true, k);
    assert.strictEqual(capture().length, 0, "removed on close: " + k);
  }
  // a ? in a text field does nothing
  M.map.toggleHelp(true);
  const inField = ev("?", new N("input"));
  capture()[0].f(inField);
  assert.strictEqual(S.els.helpBox.hidden, false);
  assert.ok(!inField.stopped);
  // Esc with a multi-selection: only the help closes (the listener stops it before onKey)
  S.multi = new Set([A, "b1b2c3d4e5f6"]);
  const esc = ev("Escape");
  capture()[0].f(esc);
  assert.strictEqual(S.multi.size, 2);
  S.multi = new Set();
  // open via the ? button path (toggleHelp), then unmount: no listener left, keys on the body throw nothing
  M.map.toggleHelp(true);
  assert.strictEqual(capture().length, 1);
  M.map.unmount();
  assert.strictEqual(capture().length, 0);
  assert.doesNotThrow(() => M.map.toggleHelp(false));
});

test("AT-G6, G7: the help sheet lists Cmd-K, p, r, h, i; Esc wording; the closing sentence follows the switch", () => {
  const all = M.map.KEYS.flatMap(([title, rows]) => rows.map((r) => [title, r[0].join(" "), r[1], r[2] || [], r[3]]));
  const has = (glyphs, re) => all.some((r) => r[1] === glyphs && re.test(r[2]));
  assert.ok(has("⌘ K", /palette/i));
  assert.ok(has("p", /probe/i));
  assert.ok(has("r", /alias|probe/i));
  assert.ok(all.some((r) => r[1].includes("h") && r[4] === undefined && /help/i.test(r[2])));
  assert.ok(all.some((r) => r[0] === "Clusters" && r[1] === "i" && /its cluster's facts/.test(r[2]) && /another i, Esc or a new selection/.test(r[2])));
  assert.ok(has("Esc", /closes this help, the hover card or the sticky facts first; otherwise shows \/ hides the console/));
  assert.ok(!all.some((r) => r[1] === "Esc" && r[2] === "clear the selection"), "a single selection is never cleared by Esc");
  const titles = M.map.KEYS.map((s) => s[0]);
  for (const t of ["Map", "Everywhere", "Menus and console"]) assert.ok(titles.includes(t), t);
  for (const k of ["one", "onePinned", "two"]) {
    const esc = M.map.HINTS[k].find((r) => r[0][0] === "Esc");
    assert.strictEqual(esc[1], "show / hide the console", k);
  }
  assert.strictEqual(M.map.HINTS.multi.find((r) => r[0][0] === "Esc")[1], "clear the selection");
  assert.ok(M.map.HINTS.one.some((r) => r[0].join("") === "p"));
  assert.ok(!/2026-12-07|Owner decision/.test(M.map.helpSentence(true)) && !/2026-12-07|Owner decision/.test(M.map.helpSentence(false)));
  assert.ok(/run at once/i.test(M.map.helpSentence(false)));
  assert.ok(/put their plan in the console/.test(M.map.helpSentence(true)));
  assert.ok(/dry run/.test(M.map.helpSentence(false)));
});

// ------------------------------------------------------------------ G7.2 / G7.4 / m5: the sheet and the handled keys match
const GLYPH = { "Esc": ["Escape"], "Enter": ["Enter"], "←↑→↓": ["ArrowLeft", "ArrowUp", "ArrowRight", "ArrowDown"], "−": ["-"] };
test("AT-G7 (m5): every key onKey handles is on the sheet, and every Map sheet key is handled by onKey", () => {
  const table = new Set(M.map.KEY_TABLE);
  const mapRows = M.map.KEYS.filter((s) => (s[2] || "map") === "map").flatMap((s) => s[1]);
  const sheet = new Set(mapRows.filter((r) => r[3] === undefined).flatMap((r) => r[2] || []));
  for (const k of table) assert.ok(sheet.has(k), "handled but not on the sheet: " + k);
  for (const k of sheet) assert.ok(table.has(k), "on the sheet but not handled by onKey: " + k);
  // every row naming a key says which ev.key values it means
  for (const r of mapRows) for (const g of r[0]) if (g.length === 1 && /[a-z0-9?/+]/i.test(g)) assert.ok((r[2] || []).length, "row without keys: " + r[0].join(" "));
  // onKey itself handles nothing outside the table (the source's literals)
  const src = read("map.js"), on = src.slice(src.indexOf("function onKey(ev)"), src.indexOf("function ensureVisible("));
  const lits = new Set(Array.from(on.matchAll(/k === "([^"]+)"/g)).map((x) => x[1]));
  for (const k of lits) if (k !== "Shift") assert.ok(table.has(k), "onKey literal missing from KEY_TABLE: " + k);
});

test("AT-G7 (m5): the Everywhere group covers keys.js's ACTION_KEYS (c and 1-6 act only in the List workspace)", () => {
  const ev = M.map.KEYS.filter((s) => s[2] === "everywhere").flatMap((s) => s[1]).flatMap((r) => r[2] || []);
  const set = new Set(ev);
  for (const [k, action] of Object.entries(M.ACTION_KEYS)) {
    if (k === "c" || /^[1-6]$/.test(k)) continue;
    assert.ok(set.has(k), "keys.js maps " + k + " (" + action + ") but the Everywhere group does not list it");
  }
  for (const k of set) if (k !== "mod+k") assert.ok(k in M.ACTION_KEYS, "Everywhere lists " + k + " which keys.js does not map");
  assert.ok(set.has("mod+k"));
  // keyAction dispatches from the table
  for (const [k, action] of Object.entries(M.ACTION_KEYS)) {
    if (/^[1-6]$/.test(k) || k === "t") continue;
    const a = M.keyAction(kev({ key: k, view: "list" }));
    assert.ok(a && a.action === action, k);
  }
});

test("AT-G7.2: each single-key entry in HINTS is handled by onKey or keys.js", () => {
  const table = new Set(M.map.KEY_TABLE), keysJs = new Set(Object.keys(M.ACTION_KEYS));
  for (const [name, rows] of Object.entries(M.map.HINTS)) {
    for (const [glyphs] of rows) {
      if (glyphs.length !== 1) continue;
      const g = glyphs[0];
      const ks = GLYPH[g] || (g.length === 1 ? [g] : null);
      if (!ks) continue;                     // mouse words (click, drag, release) and button names
      if (name === "search" || name === "lasso") continue;   // the find box's own keys; a held modifier
      for (const k of ks) assert.ok(table.has(k) || keysJs.has(k), name + ": " + g);
    }
  }
});

test("p on a selected local model says probe is for endpoint models", () => {
  const hs = harness(ranReply);
  try {
    const S = mapState(null);
    S.models = [{ model_id: "aaaaaaaaaaaa", kind: "file", name: "local" }];
    S.sel = "aaaaaaaaaaaa";
    assert.strictEqual(M.map.probeSelected(), false);
    assert.ok(/endpoint models only/.test(S.els.hintLine.textContent));
  } finally { hs.restore(); M.map.state.sel = null; }
});
