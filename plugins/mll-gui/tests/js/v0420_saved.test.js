// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.42.0: the real endpoints.js over a minimal DOM (one process per test file, so the globals
// here reach no other test).
"use strict";
const test = require("node:test"), assert = require("node:assert");
const { M } = require("./load.js");
require("../../mll_gui/static/endpoints.js");
class N{constructor(t){this.tag=t;this.c=[];this.a={};this.l={};this.p=null;this.style={};this.hidden=false;this.disabled=false;this._v=undefined}
 set className(v){this.a.class=v} get className(){return this.a.class||""}
 set textContent(v){this.c=[];if(v!=="")this.c.push({t:String(v)})} get textContent(){return this.c.map(x=>x.t!==undefined?x.t:x.textContent).join("")}
 set value(v){this._v=v} get value(){return this._v} 
 get firstChild(){return this.c[0]} removeChild(x){this.c.splice(this.c.indexOf(x),1);x.p=null}
 append(...k){for(let x of k){if(x==null)continue;if(typeof x==="string")x={t:x};else x.p=this;this.c.push(x)}}
 setAttribute(k,v){this.a[k]=String(v)} getAttribute(k){return k in this.a?this.a[k]:null}
 addEventListener(e,f){(this.l[e]=this.l[e]||[]).push(f)}
 get id(){return this.a.id} get isConnected(){let n=this;while(n.p)n=n.p;return n===body}
 all(){return this.c.flatMap(x=>x instanceof N?[x,...x.all()]:[])}
 m(s){return s.split(",").some(q=>{q=q.trim();const r=/^([a-z]*)((?:\.[\w-]+)*)((?:\[[^\]]+\])*)$/.exec(q);if(!r)return false;if(r[1]&&r[1]!==this.tag)return false;
  for(const c of r[2].split(".").filter(Boolean))if(!this.className.split(" ").includes(c))return false;
  for(const b of r[3].match(/\[[^\]]+\]/g)||[]){const[k,v]=b.slice(1,-1).split("=");if(!(k in this.a))return false;if(v!==undefined&&this.a[k]!==v.replace(/['"]/g,""))return false}return true})}
 querySelectorAll(s){return this.all().filter(x=>x.m(s))} querySelector(s){return this.querySelectorAll(s)[0]||null}
 closest(s){let n=this;while(n){if(n.m(s))return n;n=n.p}return null} focus(){} scrollIntoView(){} getBoundingClientRect(){return{top:0,bottom:0}} get offsetHeight(){return 100}
 click(){if(this.disabled)return;let n=this;while(n){for(const f of n.l.click||[])f({target:this});n=n.p}}}
const body = new N("body");
globalThis.location = { hash: "" };
globalThis.document = { createElement: (t) => new N(t), createElementNS: (x, t) => new N(t), createTextNode: (t) => ({ t }),
                        getElementById: (i) => body.all().find((x) => x.a.id === i) || null };
const row = (n) => ({ location: "https://" + n + ".test/v1", location_key: "https://" + n + ".test/v1", saved: 1,
                      suggest: { name: n, api_style: "openai", auth: "bearer" } });
let store = [], posts = [], gate = null, open = null, fail = false, reads = 0;
function hold() { gate = new Promise((r) => { open = () => { gate = null; r(); }; }); }
M.api = async (m, p, b) => {
  if (p === "/api/reads/endpoints") { reads += 1; return fail ? { status: 500, data: { error: "no" } } : { status: 200, data: { endpoints: [], saved_endpoints: store.map(row) } }; }
  if (p === "/api/endpoint-stats") { if (gate) await gate; return { status: 200, data: { available: false, reason: "none" } }; }
  if (p === "/api/run") { posts.push(b.values); store = store.filter((n) => b.values.url !== row(n).location); return { status: 200, data: { job: "j" } }; }
  return { status: 200, data: { done: true, exit: 0, next: 0, lines: [] } };
};
const ticks = async () => { for (let i = 0; i < 40; i++) await new Promise((r) => setImmediate(r)); };
const btn = (i) => body.querySelector("button[data-act=save-ep][data-i='" + i + "']");
const inp = (i) => body.querySelector("input.ep-save-name[data-i='" + i + "']");
test.beforeEach(() => { if (gate) open(); });          // a failed test leaves no read waiting for the next one
const mount = () => { body.c = []; return M.endpointsView.mount(body, {}, "saved"); };

test("W5: a first read that fails says so in Statistics and Saved endpoints", { timeout: 10000 }, async () => {
  fail = true; await mount(); fail = false;
  for (const id of ["ep-stats", "ep-saved-box"]) assert.match(document.getElementById(id).textContent, /press Refresh/, id);
});

test("W1, W2: a save while the list is read again never writes another row's URL; the buttons stay off until the new rows show", { timeout: 10000 }, async () => {
  store = ["aa1", "bb1", "cc1"]; posts = []; await mount();
  inp(1).value = "my-b"; hold();
  btn(0).click(); await ticks();
  assert.strictEqual(inp(1).value, "my-b");            // the old rows are still drawn
  assert.ok(btn(1).disabled && btn(2).disabled);
  open(); await ticks();
  assert.strictEqual(inp(0).value, "my-b");            // the typed name moved with its endpoint
  btn(0).click(); await ticks();
  assert.deepStrictEqual(posts.map((v) => [v.name, v.url]), [["aa1", row("aa1").location], ["my-b", row("bb1").location]]);
  assert.match(body.querySelector(".ep-save-msg").textContent, /1 saved/);
});

test("W1: a Refresh in flight (the server's rows changed): a save takes the row that was drawn", { timeout: 10000 }, async () => {
  store = ["dd1", "ee1", "ff1"]; posts = []; await mount();
  store = ["ee1", "ff1"]; hold();
  body.all().find((x) => x.tag === "button" && x.textContent === "Refresh").click(); await ticks();
  btn(1).click(); open(); await ticks();
  assert.deepStrictEqual(posts.map((v) => [v.name, v.url]), [["ee1", row("ee1").location]]);
});

test("W2, W3: reads run one at a time, waiting ones are one; typed names survive a Refresh and the read after a mount", { timeout: 10000 }, async () => {
  store = ["x1", "y1"]; await mount();
  inp(1).value = "typed"; hold(); reads = 0;
  const refresh = body.all().find((x) => x.tag === "button" && x.textContent === "Refresh");
  refresh.click(); await ticks(); refresh.click(); refresh.click(); await ticks();
  assert.strictEqual(reads, 1); open(); await ticks(); assert.strictEqual(reads, 2);
  assert.strictEqual(inp(1).value, "typed");
  const p = mount(); inp(0).value = "typed2"; await p;
  assert.strictEqual(inp(0).value, "typed2"); assert.strictEqual(inp(1).value, "typed");
  assert.strictEqual(body.querySelectorAll(".lens-load").length, 0);
});
