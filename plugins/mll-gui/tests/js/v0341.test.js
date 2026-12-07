// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.34.1 (plan): Chat right after Evaluate in every model action row and
// menu forms section (it only navigates to the Chat tab, no API call); "Re-probe" is "Probe" everywhere the page shows it.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");
globalThis.location = globalThis.location || { hash: "" };
const { M, h, STATIC } = require("./load.js");
require(path.join(STATIC, "endpoints.js"));
require(path.join(STATIC, "contextmenu.js"));
const read = (f) => fs.readFileSync(path.join(STATIC, f), "utf8");
const A = "a1b2c3d4e5f6", F = "f1e2d3c4b5a6";
const EP = { model_id: A, kind: "endpoint", location: "https://api.example.test/v1", model_hint: "m", api_style: "openai" };
const FILE = { model_id: F, kind: "file", location: "/models/x" };

function noApi(fn) {
  const saved = M.api, calls = [];
  M.api = async (...a) => { calls.push(a); return { status: 500, data: {} }; };
  return Promise.resolve().then(fn).finally(() => { M.api = saved; }).then(() => calls);
}

// a minimal DOM for M.el (map.js's actionRow builds real nodes)
class N {
  constructor(tag) { this.tag = tag; this.children = []; this.attrs = {}; this.listeners = {}; this.className = ""; this.textContent = ""; this.style = {}; }
  setAttribute(k, v) { this.attrs[k] = v; }
  addEventListener(k, f) { (this.listeners[k] = this.listeners[k] || []).push(f); }
  append(...k) { this.children.push(...k); }
}
globalThis.document = globalThis.document || { createElement: (t) => new N(t), createTextNode: (s) => { const n = new N("#text"); n.textContent = s; return n; } };
require(path.join(STATIC, "map.js"));
const walk = (n, out = []) => { for (const c of n.children || []) { out.push(c); walk(c, out); } return out; };

test("AT1 (M2): Chat is no forms item; modelItems returns it apart; the menus keep Open Chat", () => {
  const s = M.ctxMenu.modelItems(EP, { ctx: {}, sel: null, modify: false, onMap: true });
  assert.deepStrictEqual(s.forms.map((x) => x.cmd), ["show", "probe", "drift", "evaluate"]);
  assert.deepStrictEqual(s.forms.map((x) => x.short), ["Show", "Probe", "Drift", "Evaluate"]);
  assert.deepStrictEqual(s.forms.map((x) => x.label), ["Show", "Plan a probe", "Plan a drift check", "Plan an evaluation"]);
  assert.strictEqual(s.chat.length, 1);
  assert.strictEqual(s.chat[0].label, "Chat");
  assert.ok(/nothing is sent/i.test(s.chat[0].title));
  assert.ok(s.open.flat().some((x) => x.label === "Open Chat"));
  assert.strictEqual(M.ctxMenu.modelItems(FILE, { ctx: {}, sel: null, modify: false }).chat.length, 1);
  assert.ok(!/\bs\.chat\b/.test(read("workspace.js")), "the workspace menu never draws s.chat");
  const mp = read("map.js"), row = mp.slice(mp.indexOf("function actionRow("), mp.indexOf("function fullModel("));
  assert.strictEqual(mp.split(/\bs\.chat\b/).length - 1, row.split(/\bs\.chat\b/).length - 1, "map.js: s.chat only in actionRow");
  assert.ok(/\bs\.chat\b/.test(row));
});

test("AT1 (m4): no Chat for a model whose tab list has no Chat tab", () => {
  const saved = M.tabsFor;
  M.tabsFor = (kind, mod) => saved(kind, mod).filter((t) => t.id !== "chat");
  try {
    assert.deepStrictEqual(M.ctxMenu.modelItems(EP, { ctx: {}, sel: null, modify: false }).chat, []);
    const row = M.map.actionRow(EP);
    assert.ok(!walk(row).some((n) => n.tag === "button" && /^Chat/.test(n.textContent)));
  } finally { M.tabsFor = saved; }
});

test("AT1 (M1): the map panel's action row reads Show · Probe · Drift · Evaluate · Chat; Chat navigates, no API call", async () => {
  const row = M.map.actionRow(EP);
  const texts = walk(row).filter((n) => n.tag === "button").map((n) => n.textContent);
  assert.deepStrictEqual(texts.slice(0, 5), ["Show", "Probe", "Drift", "Evaluate", "Chat"]);
  assert.strictEqual(texts.filter((t) => /^Chat/.test(t)).length, 1);
  const file = walk(M.map.actionRow(FILE)).filter((n) => n.tag === "button").map((n) => n.textContent);
  assert.deepStrictEqual(file.slice(0, 3), ["Show", "Evaluate", "Chat"]);
  location.hash = "#/models/map";
  const chat = walk(row).find((n) => n.tag === "button" && n.textContent === "Chat");
  const calls = await noApi(() => chat.listeners.click[0]());
  assert.strictEqual(location.hash, M.modelHash(A, "chat"));
  assert.deepStrictEqual(calls, []);
});

test("AT1 (M1): exactly one Chat button in the side panel: the lower row's Chat ↗ is gone", () => {
  const mp = read("map.js");
  assert.ok(!mp.includes('text: "Chat ↗"'));
  const ins = mp.slice(mp.indexOf('el("div", { class: "insp-actions" }'));
  assert.ok(!/Chat/.test(ins.slice(0, ins.indexOf("insp-compare"))));
});

test("AT1 (m3): the endpoint location line has Probe and no Chat", () => {
  const line = M.locationLine(h, { model: EP, row: {}, host: null, ctx: {} });
  const find = (n, out = []) => { if (n && n.tag === "button") out.push(n); for (const k of (n && n.kids) || []) if (k && typeof k === "object") find(k, out); return out; };
  const labels = find(line).map((b) => b.props["aria-label"]);
  assert.ok(labels.includes("Probe"), labels.join(", "));
  assert.ok(!labels.includes("Chat"));
});

test("AT2: menu labels read Probe, Plan a probe, Probe with prompts…", () => {
  const s = M.ctxMenu.modelItems(EP, { ctx: {}, sel: null, modify: false });
  assert.deepStrictEqual(s.guided.map((x) => x.label), ["Probe with prompts…"]);
  assert.strictEqual(M.ctxMenu.ACTIONS[0][0], "Probe");
});

test("AT2: no static file contains re-probe (any case)", () => {
  for (const f of fs.readdirSync(STATIC)) {
    const p = path.join(STATIC, f);
    if (!fs.statSync(p).isFile() || /\.(woff2|svg|png)$/.test(f)) continue;
    assert.ok(!/re-probe/i.test(fs.readFileSync(p, "utf8")), f);
  }
});
