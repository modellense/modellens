// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.39.0 (plan, review M2): actions without a form (shell.consoleRun:
// menus, Map keys and buttons, the endpoint ↻) take the Options default intensity; a default of 2 or more never runs
// from one click with Plan first off: it stops at the plan. A typed console line is sent as typed. The DOM stub and the
// recorded console/API are 0.34.2's (v0342.test.js).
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
const I = M.intensity;
function mem(v) { const m = new Map(v === undefined ? [] : [[I.KEY, v]]); return { getItem: (k) => (m.has(k) ? m.get(k) : null), setItem: (k, x) => m.set(k, String(x)) }; }
async function withDefault(v, fn) {
  const saved = I.storage;
  I.storage = () => mem(v);
  try { await fn(); } finally { I.storage = saved; }
}
const planReply = (url) => (url === "/api/plan" ? { status: 200, data: { token: "t", warnings: [], cmdline: "mll probe", plan: { targets: [] }, intensity: 0 } }
  : { status: 200, data: { job: "r1", cmdline: "" } });

test("AT3: a console probe gets the Options default; drift and show never do; 0 sends nothing", async () => {
  await withDefault("3", async () => {
    const hs = await withPlanFirst(true, planReply, async () => {
      await M.consoleRun(["probe"], { base_url: EP.location, model: "m", no_key: true }, "plan");
      await M.consoleRun(["drift"], { pid: A }, "plan");
    });
    const p = plans(hs);
    assert.strictEqual(p[0].body.values.intensity, "3");
    assert.ok(!("intensity" in p[1].body.values));
  });
  await withDefault("0", async () => {
    const hs = await withPlanFirst(true, planReply, () => M.consoleRun(["probe"], { base_url: EP.location, no_key: true }, "plan"));
    assert.ok(!("intensity" in plans(hs)[0].body.values));
  });
  await withDefault("2", async () => {          // a menu prefill that names a level keeps it
    const hs = await withPlanFirst(true, planReply, () => M.consoleRun(["probe"], { base_url: EP.location, no_key: true, intensity: "1" }, "plan"));
    assert.strictEqual(plans(hs)[0].body.values.intensity, "1");
  });
});

test("review M2: Plan first off: a default of 2 or more stops at the plan (no skip_plan); 1 still runs now", async () => {
  await withDefault("2", async () => {
    const hs = await withPlanFirst(false, planReply, () => M.consoleRun(["probe"], { base_url: EP.location, no_key: true }, "plan"));
    const p = plans(hs);
    assert.strictEqual(p.length, 1);
    assert.ok(!p[0].body.skip_plan, "planned first");
    assert.strictEqual(p[0].body.values.intensity, "2");
  });
  await withDefault("1", async () => {
    const hs = await withPlanFirst(false, ranReply, () => M.consoleRun(["probe"], { base_url: EP.location, no_key: true }, "plan"));
    assert.strictEqual(plans(hs)[0].body.skip_plan, true);
  });
  await withDefault("8", async () => {          // drift is not a probe: Run now as before
    const hs = await withPlanFirst(false, ranReply, () => M.consoleRun(["drift"], { pid: A }, "plan"));
    assert.strictEqual(plans(hs)[0].body.skip_plan, true);
  });
});
