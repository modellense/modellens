// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.43.0 (core E, AT5, reviews M3, m2, m3, m5): the real newanalysis.js page over a minimal DOM (one
// process per test file, so the globals here reach no other test).
"use strict";
const test = require("node:test"), assert = require("node:assert");
class N{constructor(t){this.tag=t;this.c=[];this.a={};this.l={};this.p=null;this.style={};this.hidden=false;this.disabled=false;this._v=undefined}
 set className(v){this.a.class=v} get className(){return this.a.class||""}
 set textContent(v){this.c=[];if(v!=="")this.c.push({t:String(v)})} get textContent(){return this.c.map(x=>x.t!==undefined?x.t:x.textContent).join("")}
 set value(v){this._v=v} get value(){return this._v} 
 get firstChild(){return this.c[0]} removeChild(x){this.c.splice(this.c.indexOf(x),1);x.p=null}
 append(...k){for(let x of k){if(x==null)continue;if(typeof x==="string")x={t:x};else x.p=this;this.c.push(x)}}
 setAttribute(k,v){this.a[k]=String(v)} getAttribute(k){return k in this.a?this.a[k]:null}
 addEventListener(e,f){(this.l[e]=this.l[e]||[]).push(f)}
 get classList(){const n=this,l=()=>n.className.split(' ').filter(Boolean);return{contains:c=>l().includes(c),add:(...c)=>{n.className=[...new Set(l().concat(c))].join(' ')},remove:(...c)=>{n.className=l().filter(x=>!c.includes(x)).join(' ')},toggle:(c,f)=>{const on=f===undefined?!l().includes(c):f;n.className=l().filter(x=>x!==c).concat(on?[c]:[]).join(' ');return on}}}
 removeAttribute(k){delete this.a[k]} get parentNode(){return this.p} get options(){return this.c} get dataset(){return{}}
 get id(){return this.a.id} get isConnected(){let n=this;while(n.p)n=n.p;return n===body}
 all(){return this.c.flatMap(x=>x instanceof N?[x,...x.all()]:[])}
 m(s){return s.split(",").some(q=>{q=q.trim();const r=/^([a-z]*)((?:\.[\w-]+)*)((?:\[[^\]]+\])*)$/.exec(q);if(!r)return false;if(r[1]&&r[1]!==this.tag)return false;
  for(const c of r[2].split(".").filter(Boolean))if(!this.className.split(" ").includes(c))return false;
  for(const b of r[3].match(/\[[^\]]+\]/g)||[]){const[k,v]=b.slice(1,-1).split("=");if(!(k in this.a))return false;if(v!==undefined&&this.a[k]!==v.replace(/['"]/g,""))return false}return true})}
 querySelectorAll(s){return this.all().filter(x=>x.m(s))} querySelector(s){return this.querySelectorAll(s)[0]||null}
 closest(s){let n=this;while(n){if(n.m(s))return n;n=n.p}return null} focus(){} scrollIntoView(){} getBoundingClientRect(){return{top:0,bottom:0}} get offsetHeight(){return 100}
 click(){if(this.disabled)return;let n=this;while(n){for(const f of n.l.click||[])f({target:this});n=n.p}}}
const body = new N("body");
globalThis.location = { hash: "#/new" };
globalThis.history = { replaceState(a, b, h) { location.hash = h; } };
globalThis.document = { createElement: (t) => new N(t), createElementNS: (x, t) => new N(t), createTextNode: (t) => ({ t }), addEventListener() {},
                        getElementById: (i) => body.all().find((x) => x.a.id === i) || null, querySelectorAll: (s) => body.querySelectorAll(s) };
const { M } = require("./load.js");
const NA = M.newAnalysis, $ = (i) => document.getElementById(i);
let gate = null, open = null, plan = null, entries = [], stale = [], posts = [];
const hold = () => { gate = new Promise((r) => { open = () => { gate = null; r(); }; }); };
M.api = async (m, p, b) => {
  if (m === "POST") posts.push(p);
  if (p === "/api/plan") { if (gate) await gate; return plan; }
  if (p.startsWith("/api/probe-all")) return { status: 200, data: { parts: [], key_hosts: [], profiles: 0, skipped: {}, digest: "x" } };
  return { status: 200, data: { key_set: false } };
};
M.advanced.loadTree = async () => {}; M.advanced.loadLists = async () => {}; M.advanced.tree = () => []; M.advanced.keySet = async () => false;
M.advanced.planEntryNodes = M.advanced.errorNodes = () => new N("div");
let watched = [];
M.advanced.watchJob = async (id) => { watched.push(id); return { exit: 0 }; };
M.consoleEntry = (e) => { entries.push(e); return { id: "e" + entries.length }; };
M.staleEntry = (id) => stale.push(id);
M.consoleState = () => ({ open: true, shown: "e" + entries.length, entries: entries.map((e, i) => ({ id: "e" + (i + 1), stale: stale.includes("e" + (i + 1)) })) });
const arm = () => { for (const x of $("new-confirm").querySelectorAll("span.run-arm")) for (const f of x.l.animationend) f({ animationName: "run-arm" }); };
M.saveOffer = () => {};
const ticks = async () => { for (let i = 0; i < 30; i++) await new Promise((r) => setImmediate(r)); };
const ok = (over) => ({ status: 200, data: Object.assign({ token: "T", plan: { requests: { min: 1, max: 1 } }, warnings: [] }, over) });
const tab = (id) => $("new-tab-" + id);
const on = () => ["endpoint", "local", "list", "all", "import"].filter((i) => tab(i).getAttribute("aria-selected") === "true");
const open_ = async (mode) => { M.clear(body); location.hash = mode ? "#/new/" + mode : "#/new"; await NA.mount(body, mode); await ticks(); };

test("AT5: a switch fills the panel, follows the link and keeps the strip node; a bare link opens the last sub-tab", { timeout: 10000 }, async () => {
  await open_("endpoint");
  const strip = $("new-tabs");
  tab("list").click(); await ticks();
  assert.ok($("new-targets") && !$("new-base"));
  assert.deepStrictEqual([location.hash, on().join(), $("new-panel").getAttribute("aria-labelledby")], ["#/new/list", "list", "new-tab-list"]);
  assert.strictEqual($("new-tabs"), strip);
  for (const f of strip.l.keydown) f({ key: "ArrowLeft", preventDefault() {} });
  assert.deepStrictEqual([on().join(), $("new-tabs") === strip], ["local", true]);
  await open_(null);
  assert.strictEqual(on().join(), "local");
  await open_("import");
  assert.strictEqual(on().join(), "import");
});

test("AT5 (review m3): #/new on the open page keeps what was typed; another mode, a prefill or a closed page mounts", { timeout: 10000 }, async () => {
  await open_("list");
  $("new-targets").value = "https://a.test/v1 m";
  location.hash = "#/new";
  assert.strictEqual(NA.keepOpen(undefined), true);
  assert.deepStrictEqual([location.hash, $("new-targets").value], ["#/new/list", "https://a.test/v1 m"]);
  assert.strictEqual(NA.keepOpen("all"), false);
  M.clear(body);
  assert.strictEqual(NA.keepOpen(undefined), false);
});

test("AT5 (review m2): in the empty catalogue the link is not touched, and #/new mounts the real page", { timeout: 10000 }, async () => {
  M.clear(body); location.hash = "#/models/list";
  await NA.mount(body); await ticks();
  tab("endpoint").click(); tab("list").click(); await ticks();
  assert.strictEqual(location.hash, "#/models/list");
  assert.strictEqual(NA.keepOpen(undefined), false);
});

test("AT5 (review M3): a plan that returns after a switch never arms the other sub-tab's button", { timeout: 10000 }, async () => {
  await open_("endpoint"); plan = ok(); entries = []; stale = []; posts = [];
  $("new-base").value = "https://a.test/v1";
  hold(); $("new-confirm").click(); await ticks();
  assert.deepStrictEqual(posts, ["/api/plan"]);
  tab("list").click(); open(); await ticks();
  assert.match(entries[0].title, /the form changed since/);
  assert.deepStrictEqual(stale, ["e1"]);
  arm(); await ticks();
  assert.doesNotMatch($("new-confirm").textContent, /^Run/);
  $("new-confirm").click(); await ticks();
  assert.ok(!posts.includes("/api/confirm"));
});

test("AT5 (review M3): a plan that already ran is still followed after a switch", { timeout: 10000 }, async () => {
  await open_("endpoint"); plan = ok({ token: null, ran: true, job: "J" }); watched = [];
  $("new-base").value = "https://a.test/v1";
  hold(); $("new-confirm").click(); await ticks();
  tab("local").click(); open(); await ticks();
  assert.deepStrictEqual(watched, ["J"]);
});

test("AT5 (review W4): a run refused after a switch goes to the console, never under the other sub-tab; no save offer for another form", { timeout: 10000 }, async () => {
  await open_("endpoint"); plan = ok(); entries = []; stale = []; let offers = 0; M.saveOffer = () => { offers += 1; };
  $("new-base").value = "https://a.test/v1";
  $("new-confirm").click(); await ticks();
  const api = M.api;
  M.api = async (m, p, b) => { if (p !== "/api/confirm") return api(m, p, b); if (gate) await gate; return { status: 409, data: { error: "busy" } }; };
  arm(); await ticks();
  assert.match($("new-confirm").textContent, /^Run/);
  hold(); $("new-confirm").click(); await ticks();
  tab("list").click(); open(); await ticks();
  M.api = api;
  assert.match(entries[entries.length - 1].title, /Run refused/);
  assert.strictEqual($("new-status").textContent, "");
  plan = ok({ token: null, ran: true, job: "J2" });
  await open_("endpoint"); $("new-base").value = "https://a.test/v1";
  hold(); $("new-confirm").click(); await ticks();
  tab("list").click(); open(); await ticks();
  assert.strictEqual(offers, 0);
  M.saveOffer = () => {};
});
