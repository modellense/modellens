// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.12.0: the map keeps its view after a save. AT5: M.mapChange decides none /
// update / remount from a per-model layout signature. AT6: M.map.update(models) on a mounted map (a small DOM stub) keeps
// the view transform, pins, collapsed bubbles, selection and cluster counts, updates the changed node and re-reads the
// open side panel.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const path = require("path");

// ---------------------------------------------------------------- a small DOM stub (enough for map.js's mount)
const storage = new Map();
globalThis.localStorage = { getItem: (k) => (storage.has(k) ? storage.get(k) : null), setItem: (k, v) => storage.set(k, String(v)),
                            removeItem: (k) => storage.delete(k) };
class N {
  constructor(tag) {
    this.tagName = tag; this.children = []; this.attrs = {}; this.parentNode = null; this.listeners = {}; this.hidden = false;
    this.style = { setProperty(k, v) { this[k] = v; } };
    const self = this;
    this.classList = {
      list() { return (self.attrs.class || "").split(/\s+/).filter(Boolean); },
      set(l) { self.attrs.class = l.join(" "); },
      add(...c) { const l = this.list(); for (const x of c) if (!l.includes(x)) l.push(x); this.set(l); },
      remove(...c) { this.set(this.list().filter((x) => !c.includes(x))); },
      contains(c) { return this.list().includes(c); },
      toggle(c, force) { const on = force === undefined ? !this.contains(c) : Boolean(force); if (on) this.add(c); else this.remove(c); return on; },
    };
  }
  get className() { return this.attrs.class || ""; }
  set className(v) { this.attrs.class = String(v); }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  hasAttribute(k) { return k in this.attrs; }
  removeAttribute(k) { delete this.attrs[k]; }
  get firstChild() { return this.children[0] || null; }
  removeChild(c) { const i = this.children.indexOf(c); if (i >= 0) { this.children.splice(i, 1); c.parentNode = null; } return c; }
  _adopt(c) {
    if (c === null || c === undefined || typeof c !== "object") c = doc.createTextNode(String(c));   // as ParentNode.append does
    if (c.tagName === "#frag") { const kids = c.children.slice(); c.children = []; return kids.map((k) => this._adopt(k)).flat(); }
    if (c.parentNode) c.parentNode.removeChild(c);
    c.parentNode = this;
    return [c];
  }
  append(...kids) { for (const k of kids) this.children.push(...this._adopt(k)); }
  appendChild(k) { this.append(k); return k; }
  insertBefore(k, ref) {
    const add = this._adopt(k), i = ref ? this.children.indexOf(ref) : -1;
    if (i < 0) this.children.push(...add); else this.children.splice(i, 0, ...add);
  }
  replaceWith(k) {
    const p = this.parentNode; if (!p) return;
    const i = p.children.indexOf(this), add = p._adopt(k), j = p.children.indexOf(this);
    p.children.splice(j >= 0 ? j : i, 1, ...add); this.parentNode = null;
  }
  remove() { if (this.parentNode) this.parentNode.removeChild(this); }
  get textContent() { return this.tagName === "#text" ? this._text : this.children.map((c) => c.textContent).join(""); }
  set textContent(v) { if (this.tagName === "#text") { this._text = String(v); return; } this.children = []; if (v !== "") this.append(doc.createTextNode(String(v))); }
  addEventListener(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); }
  removeEventListener() {}
  matches(sel) {
    if (sel === "*") return true;
    const m = /^([a-zA-Z]*)((?:\.[\w-]+)*)((?:\[[\w-]+(?:="[^"]*")?\])*)$/.exec(sel.trim());
    if (!m) throw new Error("selector not supported by the stub: " + sel);
    if (m[1] && m[1] !== this.tagName) return false;
    for (const c of m[2].split(".").filter(Boolean)) if (!this.classList.contains(c)) return false;
    for (const a of m[3].match(/\[[^\]]+\]/g) || []) {
      const [, k, v] = /^\[([\w-]+)(?:="([^"]*)")?\]$/.exec(a);
      if (!(k in this.attrs) || (v !== undefined && this.attrs[k] !== v)) return false;
    }
    return true;
  }
  *walk() { for (const c of this.children) { if (c.tagName !== "#text") { yield c; yield* c.walk(); } } }
  querySelectorAll(sel) { return Array.from(this.walk()).filter((n) => n.matches(sel)); }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  closest(sel) { for (let n = this; n && n.tagName !== "#document"; n = n.parentNode) if (n.matches && n.matches(sel)) return n; return null; }
  contains(n) { for (; n; n = n.parentNode) if (n === this) return true; return false; }
  get isConnected() { return doc.body.contains(this); }
  getBoundingClientRect() { return { left: 0, top: 0, right: 1000, bottom: 700, width: 1000, height: 700 }; }
  getBBox() { return { x: 0, y: 0, width: 0, height: 0 }; }
  focus() {}
}
const doc = {
  createElement: (t) => new N(t), createElementNS: (ns, t) => new N(t), createDocumentFragment: () => new N("#frag"),
  createTextNode: (s) => { const n = new N("#text"); n._text = String(s); return n; },
  body: new N("body"), ids: {},
  getElementById(id) { return this.ids[id] || this.body.querySelectorAll("*").find((n) => n.attrs.id === id) || null; },
};
globalThis.document = doc;
globalThis.CSS = { escape: (s) => String(s) };
globalThis.ResizeObserver = class { observe() {} disconnect() {} };
globalThis.location = { hash: "#/map" };

const { M } = require("./load.js");
const STATIC = path.join(__dirname, "..", "..", "mll_gui", "static");
require(path.join(STATIC, "contextmenu.js"));
require(path.join(STATIC, "map.js"));
require(path.join(STATIC, "palette.js"));

const A = "aaaaaaaaaaa1", B = "bbbbbbbbbbb2", C = "ccccccccccc3", D = "ddddddddddd4";
const base = () => [
  { model_id: A, name: "llama-a", family: "llama", kind: "endpoint", location: "https://api.example.test/v1", updated_at: "2026-11-29T01:00:00", badges: [], special: [] },
  { model_id: B, name: "llama-b", family: "llama", kind: "file", location: "/m/b", parent_model_id: A, updated_at: "2026-11-29T01:00:00", badges: [], special: [] },
  { model_id: C, name: "qwen-c", family: "qwen", kind: "endpoint", location: "https://api.example.test/v1", updated_at: "2026-11-29T01:00:00", badges: [], special: [] },
  { model_id: D, name: "mistral-d", family: "mistral", kind: "file", location: "/m/d", updated_at: "2026-11-29T01:00:00", badges: [], special: [] },
];
const edit = (models, id, patch) => models.map((m) => (m.model_id === id ? Object.assign({}, m, patch) : m));
const FAM = { group: "family" };

// ---------------------------------------------------------------- AT5 the decision
test("AT5: same list → none; one updated_at → update; id added or removed → remount", () => {
  const ms = base();
  assert.strictEqual(M.mapChange(ms, base(), FAM), "none");
  assert.strictEqual(M.mapChange(ms, edit(ms, A, { updated_at: "2026-11-29T02:00:00" }), FAM), "update");
  assert.strictEqual(M.mapChange(ms, ms.slice(1), FAM), "remount");
  assert.strictEqual(M.mapChange(ms, ms.concat([{ model_id: "eeeeeeeeeee5", kind: "file", updated_at: "x" }]), FAM), "remount");
  assert.strictEqual(M.mapChange(ms, ms.slice().reverse(), FAM), "none");             // order alone changes nothing
});

test("AT5: family changed → remount under family grouping, update under one that ignores it", () => {
  const ms = base(), next = edit(ms, A, { family: "qwen", updated_at: "2026-11-29T02:00:00" });
  assert.strictEqual(M.mapChange(ms, next, FAM), "remount");
  assert.strictEqual(M.mapChange(ms, next, { group: "kind" }), "update");
  assert.strictEqual(M.mapChange(ms, next, { group: "kind", within: "family" }), "remount");   // the sub-bubble moves
});

test("AT5 (M3): parent corrected → remount; special set changed → remount; label only → update", () => {
  const ms = base(), at = { updated_at: "2026-11-29T02:00:00" };
  assert.strictEqual(M.mapChange(ms, edit(ms, B, Object.assign({ parent_model_id: C }, at)), { group: "kind" }), "remount");
  assert.strictEqual(M.mapChange(ms, edit(ms, B, Object.assign({ parent_model_id: null }, at)), { group: "kind" }), "remount");
  assert.strictEqual(M.mapChange(ms, edit(ms, C, Object.assign({ special: ["free"] }, at)), FAM), "remount");
  assert.strictEqual(M.mapChange(ms, edit(ms, C, Object.assign({ name: "qwen-c2" }, at)), FAM), "update");
});

test("AT5 (M3): membership in an active filter decides; an inactive filter does not", () => {
  const ms = base(), next = edit(ms, A, { badges: ["drift"], updated_at: "2026-11-29T02:00:00" });
  assert.strictEqual(M.mapChange(ms, next, FAM), "update");                              // a new badge: redrawn in place
  assert.strictEqual(M.mapChange(ms, next, { group: "family", flagged: true }), "remount");   // Badges only: now shown
  const kind = edit(ms, D, { kind: "endpoint", updated_at: "2026-11-29T02:00:00" });
  assert.strictEqual(M.mapChange(ms, kind, { group: "family", kind: "file" }), "remount");
  const named = edit(ms, C, { name: "llama-imposter", updated_at: "2026-11-29T02:00:00" });
  assert.strictEqual(M.mapChange(ms, named, { group: "family", q: "llama" }), "remount");   // search membership
  assert.strictEqual(M.mapChange(ms, named, FAM), "update");
  const sp = edit(ms, C, { special: ["free"], updated_at: "2026-11-29T02:00:00" });
  assert.strictEqual(M.mapChange(ms, sp, { group: "kind", special: true }), "remount");
});

// ---------------------------------------------------------------- AT6 state kept on a mounted map
test("AT6: update keeps view, pins, collapsed bubbles, selection and counts; the node and the side panel follow", async () => {
  storage.clear();
  storage.set("mll-gui.map.group", JSON.stringify("family"));
  storage.set("mll-gui.map.pins.family", JSON.stringify({ [C]: [640, 410] }));
  storage.set("mll-gui.map.collapsed.family", JSON.stringify(["mistral"]));
  const reads = [];
  M.api = async (method, p) => { reads.push(p); return { status: 200, data: { fields: [], evidence_count: 1, refinement_rounds: 0 } }; };
  const S = M.map.state;
  S.group = "family"; S.within = ""; S.kind = ""; S.flagged = false; S.special = false; S.q = "";
  const work = new N("div"); doc.body.append(work);
  M.map.mount(work, { onSelect() {} }, base());
  M.map.select(A);
  await new Promise((r) => setImmediate(r));
  assert.ok(!/null|undefined/.test(S.els.insp.textContent), "a model without badges: no 'null' text (ParentNode.append)");
  S.view = { k: 0.8, x: 12, y: 34 };
  const stage = S.els.stage, lay = S.lay;
  const counts = () => S.els.lLabels.querySelectorAll("tspan.cl-count").map((t) => t.textContent).concat(
    S.els.lNodes.querySelectorAll("text.ccount").map((t) => t.textContent));
  const before = { view: JSON.stringify(S.view), pins: storage.get("mll-gui.map.pins.family"), counts: counts(),
                   collapsed: lay.clusters.filter((c) => c.collapsed).map((c) => c.key), c: [lay.byId.get(C).x, lay.byId.get(C).y] };
  assert.deepStrictEqual(before.collapsed, ["mistral"]);
  assert.ok(lay.byId.get(C).pinned);
  const n0 = reads.length;

  const next = edit(base(), A, { name: "llama-renamed", badges: ["drift"], updated_at: "2026-11-29T02:00:00" });
  assert.strictEqual(M.mapChange(S.models, next), "update");
  const savedPending = M.pendingPlan;
  M.pendingPlan = () => ({ kind: "dryrun", cmdline: "remove " + B, title: "remove" });     // the pending strip, dry run
  M.map.update(next);
  await new Promise((r) => setImmediate(r));
  M.pendingPlan = savedPending;
  assert.ok(S.els.insp.querySelector("div.insp-pending").textContent.includes("remove " + B));
  // the strip only shows the plan; Confirm / Remove live on the console entry's own bar (0.5.0 rule)
  const strip = S.els.insp.querySelector("div.insp-pending");
  assert.deepStrictEqual(strip.querySelectorAll("button").map((b) => b.textContent), ["Show plan", "Discard"]);
  assert.strictEqual(strip.querySelectorAll("button[data-confirm]").length, 0);

  assert.strictEqual(S.els.stage, stage, "not remounted");
  assert.strictEqual(S.lay, lay, "the layout object is kept");
  assert.strictEqual(JSON.stringify(S.view), before.view);
  assert.strictEqual(storage.get("mll-gui.map.pins.family"), before.pins);
  assert.deepStrictEqual(S.lay.clusters.filter((c) => c.collapsed).map((c) => c.key), before.collapsed);
  assert.deepStrictEqual([S.lay.byId.get(C).x, S.lay.byId.get(C).y], before.c);
  assert.ok(S.lay.byId.get(C).pinned);
  assert.deepStrictEqual(counts(), before.counts);
  assert.strictEqual(S.sel, A);
  const g = S.lay.byId.get(A).g;
  assert.ok(g.classList.contains("sel") && g.isConnected);
  assert.strictEqual(g.querySelector("text.nlabel").textContent, "llama-renamed");
  assert.ok(g.querySelector("g.badge.b-drift"), "the new badge is drawn");
  assert.strictEqual(S.lay.byId.get(A).model.name, "llama-renamed");
  assert.strictEqual(S.els.lNodes.querySelectorAll("g.node").length, 3);           // A, B, C (D sits in its collapsed bubble)
  assert.ok(S.els.insp.querySelector("strong").textContent.includes("llama-renamed"), "the side panel shows the new value");
  assert.ok(!/null|undefined/.test(S.els.insp.textContent), "no stray null/undefined text in the side panel");
  assert.ok(reads.slice(n0).includes("/api/model/" + A), "the open model is read again");
  assert.strictEqual(M.mapChange(S.models, next), "none");
  M.map.unmount();
});

// ---------------------------------------------------------------- AT7 (page side) the busy slot
test("AT7 (m4): a busy job slot is said plainly in the Overview editor; other refusals keep the server's words", async () => {
  assert.match(M.refineError(409, { error: "a job is running (stop it or wait for it)" }), /^another command is running \(see the console\); save again when it has finished$/);
  assert.strictEqual(M.refineError(403, { error: "refused: x" }), "refused: x");
  assert.strictEqual(M.refineError(500, null), "HTTP 500");
  const saved = M.api, calls = [];
  M.api = async (method, p, body) => { calls.push([method, p, body]); return { status: 409, data: { error: "a job is running (stop it or wait for it)" } }; };
  try {
    const res = await M.runRefine(A, ['identity.vendor="X"'], []);
    assert.deepStrictEqual(res, { ok: false, error: M.refineError(409, {}) });
    assert.deepStrictEqual(calls, [["POST", "/api/run", { path: ["refine"], values: { pid: A, sets: ['identity.vendor="X"'] } }]]);
  } finally { M.api = saved; }
});

// ---------------------------------------------------------------- AT8 console and menus
test("AT8: menu Show runs `show MODEL_ID` in the console; Re-probe puts a plan entry with Confirm and run / Discard at its top", async () => {
  const m = base()[0], calls = [], entries = [], watched = [];
  const PLAN = { token: "T".repeat(43), cmdline: "mll probe --model=m -- https://api.example.test/v1",
                 plan: { command: "probe", targets: [{ provider: "openai", model: "m", host_class: "public", requests_min: 3, requests_max: 5,
                   credentials: { sent: false, reason: "no key set" }, stages: [{ name: "metadata", requests_min: 1, requests_max: 1, max_output_tokens: 1 }] }],
                   notes: [], plugins_ran: [] } };
  const saved = { api: M.api, entry: M.consoleEntry, state: M.consoleState, watch: M.advanced.watchJob, lists: M.advanced.loadLists };
  M.advanced.loadLists = () => {};                                          // the page's pick-lists (DOM), not under test
  let cs = { open: true, shown: null, entries: [] };
  for (const id of ["shell-acks", "shell-confirm", "shell-status"]) doc.ids[id] = new N(id === "shell-confirm" ? "button" : "div");
  M.api = async (method, p, body) => {
    calls.push([method, p, body]);
    if (p === "/api/run") return { status: 200, data: { job: "j1", cmdline: "mll show -- " + A } };
    if (p === "/api/plan") return { status: 200, data: PLAN };
    if (p === "/api/model/" + A) return { status: 200, data: { location: m.location, model_hint: "m", api_style: "openai" } };
    return { status: 404, data: {} };
  };
  M.consoleEntry = (e) => { const entry = Object.assign({ id: 7 + entries.length }, e); entries.push(entry); cs = { open: true, shown: entry.id, entries: [entry] }; return entry; };
  M.consoleState = () => cs;
  M.advanced.watchJob = async (id, cmdline, title) => { watched.push([id, cmdline, title]); };
  try {
    const items = M.ctxMenu.modelItems(m, { ctx: {}, sel: null, modify: false, onMap: true });
    assert.deepStrictEqual(items.forms.map((x) => x.cmd), ["show", "probe", "drift", "evaluate"]);
    await items.forms.find((x) => x.cmd === "show").run();
    assert.deepStrictEqual(calls.filter((c) => c[1] === "/api/run").map((c) => c[2]), [{ path: ["show"], values: { pid: A } }]);
    assert.deepStrictEqual(watched, [["j1", "mll show -- " + A, "mll show"]]);

    await items.forms.find((x) => x.cmd === "probe").run();
    const plan = calls.find((c) => c[1] === "/api/plan");
    assert.ok(plan && plan[2].path[0] === "probe");
    const e = entries[entries.length - 1];
    assert.strictEqual(e.kind, "plan");
    const top = e.node.children[0];                                           // the bar sits first in the entry
    assert.ok(top.classList.contains("plan-confirm") && !top.hidden);
    const buttons = top.querySelectorAll("button");
    // 0.26.0: the one button reads Run: N requests; armed once its run-arm animation ends (review M1)
    assert.deepStrictEqual(buttons.map((b) => b.textContent), ["Run: 3–5 requests", "Discard"]);
    assert.ok(buttons[0].disabled, "not armed yet");
    const arm = buttons[0].children.find((c) => c.className === "run-arm");
    arm.listeners.animationend[0]({ animationName: "run-arm" });
    const armed = e.node.children[0].querySelectorAll("button")[0];
    assert.ok(!armed.disabled && armed.getAttribute("data-confirm") === "1", "enabled while the console shows this plan's entry");
    const pend = M.pendingPlan();
    assert.strictEqual(pend.kind, "plan");
    assert.strictEqual(pend.entry, e.id);
    // the 0.5.0 rule: Confirm only on the token's current entry, with the console open, never on a stale one
    const st = { token: PLAN.token, entry: e.id };
    assert.strictEqual(M.shellConfirmState(st, { open: true, shown: e.id, entries: [{ id: e.id }] }).enabled, true);
    assert.strictEqual(M.shellConfirmState(st, { open: true, shown: e.id + 1, entries: [{ id: e.id }, { id: e.id + 1 }] }).enabled, false);
    assert.strictEqual(M.shellConfirmState(st, { open: false, shown: e.id, entries: [{ id: e.id }] }).enabled, false);
    assert.strictEqual(M.shellConfirmState(st, { open: true, shown: e.id, entries: [{ id: e.id, stale: true }] }).enabled, false);
    M.discardPending();
    assert.strictEqual(M.pendingPlan(), null);
  } finally {
    M.api = saved.api; M.consoleEntry = saved.entry; M.consoleState = saved.state; M.advanced.watchJob = saved.watch; M.advanced.loadLists = saved.lists;
    doc.ids = {};
  }
});

// ---------------------------------------------------------------- AT9 conflict wording
test("AT9: runner-up 0.6 vs 0.8 is a Conflict, 0.3 is weaker, a CDN next to the provider host is two layers", () => {
  const f = (field, value, confidence, alt) => ({ field, value, confidence, sources: ["x"], conflicts: alt ? [alt] : [] });
  assert.strictEqual(M.conflictKind(f("identity.family", "llama", 0.8, { value: "qwen", score: 0.6, sources: ["probe:tokenizer"] })), "conflict");
  assert.strictEqual(M.conflictKind(f("identity.family", "llama", 0.8, { value: "qwen", score: 0.3, sources: ["probe:tokenizer"] })), "weak");
  assert.strictEqual(M.conflictKind(f("deployment.host", "OpenAI", 0.7, { value: "Cloudflare (CDN)", score: 0.8, sources: ["endpoint:header:cf-ray"] })), "layer");
  const node = M.renderOverview(require("./load.js").h, { model_id: A, kind: "endpoint", fields: [
    f("identity.family", "llama", 0.8, { value: "qwen", score: 0.6, sources: ["p"] }),
    f("identity.version", "1", 0.8, { value: "2", score: 0.3, sources: ["p"] }),
    f("deployment.host", "OpenAI", 0.7, { value: "Cloudflare (proxy)", score: 0.8, sources: ["h"] })] }, new Set(), {});
  const text = JSON.stringify(node);
  assert.ok(text.includes("Conflict") && text.includes("Also reported, weaker") && text.includes("Two layers"), text.slice(0, 400));
});

// ----------------------------------------------------------------: the palette never confirms
test("B1: opening the palette (and its theme action) with a plan waiting from a menu sends nothing", async () => {
  const m = base()[0], calls = [];
  const saved = { api: M.api, entry: M.consoleEntry, state: M.consoleState, lists: M.advanced.loadLists };
  let cs = { open: true, shown: null, entries: [] };
  for (const id of ["shell-acks", "shell-confirm", "shell-status"]) doc.ids[id] = new N(id === "shell-confirm" ? "button" : "div");
  M.advanced.loadLists = () => {};
  M.api = async (method, p, body) => {
    calls.push([method, p]);
    if (p === "/api/plan") return { status: 200, data: { token: "T".repeat(43), cmdline: "mll probe", plan: { command: "probe", targets: [], notes: [], plugins_ran: [] } } };
    if (p === "/api/model/" + A) return { status: 200, data: { location: m.location, model_hint: "m", api_style: "openai" } };
    return { status: 404, data: { error: "not in this test" } };           // a confirm would be recorded, then end
  };
  M.consoleEntry = (e) => { const entry = Object.assign({ id: 41 }, e); cs = { open: true, shown: 41, entries: [entry] }; doc.body.append(entry.node); return entry; };
  M.consoleState = () => cs;
  try {
    await M.ctxMenu.modelItems(m, { ctx: {}, sel: null, modify: false, onMap: true }).forms.find((x) => x.cmd === "probe").run();
    assert.ok(M.pendingPlan() && M.pendingPlan().kind === "plan");
    const before = calls.length;
    assert.strictEqual(typeof M.confirmPending(doc), "boolean");                // keys.js's check, never a confirm
    M.openPalette();
    await new Promise((r) => setImmediate(r));
    M.closePalette();
    await new Promise((r) => setImmediate(r));
    assert.deepStrictEqual(calls.slice(before), [], "nothing is sent");
    assert.ok(M.pendingPlan(), "the plan still waits for its own Confirm");
    assert.strictEqual(typeof M.confirmShellPlan, "function");
    M.discardPending();
  } finally {
    M.api = saved.api; M.consoleEntry = saved.entry; M.consoleState = saved.state; M.advanced.loadLists = saved.lists;
    doc.ids = {};
  }
});

test("n1: an edited value is one line: trailing line breaks dropped, inner ones refused plainly", () => {
  assert.deepStrictEqual(M.editValue("Corrected\n"), { text: "Corrected" });
  assert.deepStrictEqual(M.editValue("[1, 2]\r\n\n"), { text: "[1, 2]" });
  assert.match(M.editValue("a\nb").error, /^one line only/);
  assert.deepStrictEqual(M.editValue("plain"), { text: "plain" });
});

// ---------------------------------------------------------------- 0.48.0 (core): the Host group filter on a mounted map
test("0.48.0: the map's Host group filter, its counts after an update, a model opened from elsewhere, and an older core", async () => {
  storage.clear();
  M.api = async () => ({ status: 200, data: { fields: [], evidence_count: 1, refinement_rounds: 0 } });
  const S = M.map.state, GROUPS = ["lab", "cloud", "inference", "router"].map((id) => ({ id, label: id, help: "" }));
  const ms = edit(edit(base(), A, { host_groups: ["lab"] }), C, { host_groups: ["inference", "router"] });
  const docOf = (models) => ({ models, host_groups: GROUPS });
  const fire = (n, t) => { for (const f of n.listeners[t] || []) f({ target: n }); };
  const labels = () => S.els.hostSel.children.map((o) => o.textContent);
  const shown = () => S.lay.nodes.map((n) => n.id).sort();
  Object.assign(S, { group: "hostgroup", within: "", kind: "", hostGroup: "", flagged: false, special: false, q: "", sel: null });
  let work = new N("div"); doc.body.append(work);
  M.map.mount(work, { onSelect() {} }, ms, null, docOf(ms));
  assert.strictEqual(S.els.hostSel.hidden, false);
  assert.deepStrictEqual(S.lay.outers.map((o) => o.key).sort(), ["Inference hosts + Routers", "Labs", "Local"]);
  assert.ok(labels()[0] === "Host group: all" && labels().includes("Routers (1)") && labels().includes("Local (2)"), labels().join());
  S.els.hostSel.value = "router"; fire(S.els.hostSel, "change");
  assert.deepStrictEqual(shown(), [C]);
  const next = edit(ms, C, { host_groups: ["router"], updated_at: "x2" });
  assert.strictEqual(M.mapChange(ms, next), "remount");                    // the default options carry the grouping and the filter
  S.group = "family";
  assert.strictEqual(M.mapChange(ms, next), "update");
  M.map.update(next, docOf(next));
  assert.ok(labels().includes("More than one group (0)"));     // counts follow
  assert.strictEqual(S.els.hostSel.value, "router");
  M.map.focusNode(A);                                                      // hidden by the filter: the filter gives way
  assert.match(S.els.insp.textContent, /Host groupLabs/);
  assert.strictEqual(S.hostGroup, ""); assert.strictEqual(S.els.hostSel.value, "");
  assert.strictEqual(S.sel, A); assert.strictEqual(shown().length, 4);
  M.map.unmount && M.map.unmount();
  work.remove(); work = new N("div"); doc.body.append(work);
  Object.assign(S, { group: "hostgroup", within: "hostgroup", hostGroup: "router" });
  M.map.mount(work, { onSelect() {} }, base(), null, { models: base() });  // no groups from the core
  assert.strictEqual(S.group, "family"); assert.strictEqual(S.within, ""); assert.strictEqual(S.els.hostSel.hidden, true);
  assert.strictEqual(shown().length, 4);
  assert.ok(!S.els.groupBar.querySelectorAll("button").some((b) => b.attrs["data-g"] === "hostgroup"));
  assert.ok(!S.els.withinSel.children.some((o) => o.attrs.value === "hostgroup" || o.value === "hostgroup"));
  S.group = "host";
  M.map.onKey({ key: "g", preventDefault() {}, stopPropagation() {} });
  assert.strictEqual(S.group, "kind");                                     // the g key skips it too
  work.remove();
});
