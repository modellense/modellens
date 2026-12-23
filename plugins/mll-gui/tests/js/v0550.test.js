// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.55.0: the bridge between mll's page and an app skin. DOM-free.
"use strict";
const test = require("node:test"), assert = require("node:assert");
const fs = require("node:fs"), path = require("node:path");
const { M } = require("./load.js");
const H = M.skinHost, A = "a".repeat(12), B = "b".repeat(12), known = (id) => id === A || id === B;

function made(reads, o) {
  const out = [], calls = [], log = (n) => (...x) => { calls.push([n, ...x]); return null; };
  const br = H.bridge({ id: "t", reads }, (m) => out.push(m), Object.assign({ known, shown: () => true, pressed: () => true, api: async (m, p) => { calls.push(["api", m, p]); return { status: 200, data: { home: "/home/demo", ok: 1 } }; },
    triage: async () => "ranked", propose: log("propose"), open: log("open"), carry: log("carry"), save: log("save"), ready: log("ready"), failed: log("failed"), key: log("key") }, o));
  return { br, out, calls };
}

test("reads: only declared names, one GET each, checked arguments", async () => {
  const { br, out, calls } = made(["models", "model", "history", "table", "proxy.requests", "triage"]);
  const ask = async (name, args) => { out.length = 0; await br.got({ t: "read", n: 1, name, args }); return out[0]; };
  assert.deepEqual((await ask("models")).value, { ok: 1 });                       // the home folder stays here
  await ask("model", { id: A });
  await ask("table", { fields: ["deployment.auth", "identity.name"] });
  await ask("proxy.requests", { session: "s-1", after: 4, wait: 25 });
  assert.deepEqual(calls.map((c) => c[2]), ["/api/catalogue", "/api/model/" + A, "/api/skin-table?fields=deployment.auth%2Cidentity.name", "/api/proxy/requests?session=s-1&after=4&wait=25"]);
  assert.equal((await ask("triage")).value, "ranked");
  calls.length = 0;
  for (const [n, a] of [["evidence", { id: A }], ["keys", {}], ["constructor", {}], ["__proto__", {}], ["model", { id: "../keys" }], ["model", { id: A + "/host" }], ["model", {}], ["models", { x: 1 }],
    ["table", { fields: "deployment.auth" }], ["table", { fields: ["a&b=1"] }], ["table", { fields: [] }], ["history", { id: A, a: "x&y", b: "z" }], ["proxy.requests", { session: "S/..", wait: 1 }],
    ["proxy.requests", { session: "s", wait: 26 }], ["model", null], ["model", [A]]]) assert.ok((await ask(n, a)).error, n + JSON.stringify(a));
  assert.deepEqual(calls, []);
});

test("a declared read is still one of mll's reads; at most eight at once; a failed one says why", async () => {
  assert.throws(() => H.readPath("keys", {}, ["keys"]));
  const wait = [], { br, out } = made(["models"], { api: () => new Promise((r) => wait.push(r)) });
  const all = Array.from({ length: 9 }, (_, i) => br.got({ t: "read", n: i, name: "models" }));
  await all[8];
  assert.equal(wait.length, 8);
  assert.match(out[0].error, /at once/);
  wait.forEach((r, i) => r(i ? { status: 200, data: {} } : { status: 404, data: { error: "gone" } }));
  await Promise.all(all);
  assert.deepEqual([out.find((m) => m.n === 0).error, out.find((m) => m.n === 0).status], ["gone", 404]);
});

test("acts: checked, in mll's words, and none of them sends a request", async () => {
  const { br, out, calls } = made([]);
  const act = async (name, args) => { out.length = 0; await br.got({ t: "act", n: 1, name, args }); return out[0]; };
  await act("propose", { kind: "drift", id: A });
  assert.deepEqual(calls.pop(), ["propose", { kind: "drift", id: A, title: "Check for drift", command: "mll drift " + A }]);
  await act("propose", { kind: "modify", id: A, modifier: "quantize", params: { bits: 4 } });
  assert.match(calls.pop()[1].command, /^mll modify a+ quantize --params='\{"bits":4\}'$/);
  await act("open", { id: A, tab: "evidence" }); assert.deepEqual(calls.pop(), ["open", "#/model/" + A + "/evidence"]);
  await act("open", { compare: [A, B] }); assert.deepEqual(calls.pop(), ["open", "#/compare/" + A + "/" + B]);
  await act("carry", { ids: [A, A, "c".repeat(12)] }); assert.deepEqual(calls.pop(), ["carry", [A]]);
  await act("save", { value: { a: 1 } }); assert.deepEqual(calls.pop(), ["save", "{\"a\":1}"]);
  for (const [n, a] of [["propose", { kind: "probe", id: "https://x.example" }], ["propose", { kind: "probe", id: A, base_url: "https://x" }], ["propose", { kind: "probe", id: "c".repeat(12) }], ["propose", { kind: "remove", id: A }],
    ["propose", { kind: "toString" }], ["propose", { kind: "drift", id: A, title: "Harmless" }], ["propose", { kind: "compare", child: A, parent: A }], ["propose", { kind: "proxy.start", endpoint: "https://x.example" }],
    ["propose", { kind: "modify", id: A, modifier: "--apply", params: {} }], ["propose", { kind: "modify", id: A, modifier: "x", params: [] }], ["open", { page: "https://x" }], ["open", { page: "constructor" }], ["open", { id: A, tab: "../x" }],
    ["open", { hash: "#/new" }], ["open", {}], ["carry", { ids: "x" }], ["carry", { ids: Array(13).fill(A) }], ["save", { value: "x".repeat(70000) }], ["confirm", { token: "t" }], ["run", {}]]) assert.ok((await act(n, a)).error, n + JSON.stringify(a));
  assert.deepEqual(calls, []);
});

test("a skin that is not on the screen acts no more, leaving needs a press, params are quoted for a shell", async () => {
  let shown = false, pressed = true;
  const { br, out, calls } = made(["models"], { shown: () => shown, pressed: () => pressed });
  for (const [n, a] of [["open", { page: "status" }], ["propose", { kind: "drift", id: A }], ["carry", { ids: [A] }], ["save", { value: 1 }]]) { await br.got({ t: "act", n: 1, name: n, args: a }); assert.match(out.pop().error, /not on the screen/); }
  await br.got({ t: "key", key: "p" });
  shown = true; pressed = false;
  await br.got({ t: "act", n: 1, name: "open", args: { page: "status" } }); assert.match(out.pop().error, /press/);
  await br.got({ t: "key", key: "p" });
  assert.deepEqual(calls, []);
  await br.got({ t: "act", n: 1, name: "propose", args: { kind: "modify", id: A, modifier: "x", params: { a: "$(id)'; rm" } } });
  assert.equal(calls.pop()[1].command, "mll modify " + A + " x --params='{\"a\":\"$(id)'\\''; rm\"}'");
});

test("odd, oversize and late messages do nothing", async () => {
  const { br, out, calls } = made(["models"]);
  for (const m of [null, 1, "x", [], {}, { t: "read" }, { t: "read", n: "1", name: "models" }, { t: "act", n: 1.5 }, { t: "read", n: 1, name: "models", args: { x: "y".repeat(300000) } }, { t: "key", key: "Enter" }]) await br.got(m);
  assert.deepEqual([out, calls], [[], []]);
  await br.got({ t: "nope", n: 1 });
  assert.ok(out.pop().error);
  br.close();
  await br.got({ t: "read", n: 1, name: "models" });
  br.send({ t: "state" });
  assert.deepEqual([out, calls], [[], []]);
});

test("the frame takes a skin's colours only when they can be read", () => {
  const good = { ground: "#062a30", panel: "#0b363d", ink: "#eef6f4", muted: "#a9c9c9", accent: "#ffc46b", line: "#28545a" };
  assert.equal(H.frameColours(good)["color-scheme"], "dark");
  assert.equal(H.frameColours(Object.assign({}, good, { ink: "#0b363d" })), null);
  assert.equal(H.frameColours(Object.assign({}, good, { muted: "#28545a" })), null);
  // mll's own red, amber and green must stay readable on the skin's colours, or the skin has none
  assert.equal(H.frameColours({ ground: "#a16b00", panel: "#a16b00", ink: "#000000", muted: "#000000", accent: "#000000", line: "#000000" }), null);
  for (const s of fs.readdirSync(path.join(__dirname, "../../mll_gui/skins")).filter((d) => /^[a-z_]+$/.test(d))) {
    const t = JSON.parse(require("fs").readFileSync(require("path").join(__dirname, "../../mll_gui/skins", s, "skin.json"))).theme, c = H.frameColours(t);
    for (const k of ["--ok", "--bad", "--warn", "--fg", "--muted"]) assert.ok(H.contrast(c[k], c["--panel"]) >= 4.5 && H.contrast(c[k], c["--warnbg"]) >= 4.5, s + k);
  }
  assert.equal(H.frameColours({ ground: "red" }), null);
  assert.equal(H.frameColours(undefined), null);
});

test("consent: built-in never asks, a contributed one per digest; broken storage asks again", () => {
  const mem = {}, s = { getItem: (k) => (k in mem ? mem[k] : null), setItem: (k, v) => { mem[k] = v; } }, c = { id: "x", source: "contributed", digest: "1" };
  assert.ok(H.allowed(s, { id: "loom", source: "built-in" }));
  assert.ok(!H.allowed(s, c));
  H.allow(s, c);
  assert.ok(H.allowed(s, c) && !H.allowed(s, Object.assign({}, c, { digest: "2" })) && !H.allowed(s, Object.assign({}, c, { id: "toString" })));
  mem["mll-gui.app.skin.ok"] = "{";
  assert.ok(!H.allowed(s, c) && !H.allowed(null, c));
});

test("the consent says when the browser cannot seal the frame", () => {
  const nav = (v) => ({ userAgentData: { brands: [{ brand: "Chromium", version: v }] } });
  assert.deepEqual([H.sealed(nav("152")), H.sealed(nav("151")), H.sealed({}), H.sealed(undefined)], [true, false, false, false]);
  const skin = { reads: ["models", "evidence"] };
  assert.equal(H.consentLines(skin, true).leak, "");
  assert.match(H.consentLines(skin, false).leak, /could still send/);
  assert.match(H.consentLines(skin, true).reads[0], /file paths/);
  for (const r of Object.keys(H.READS)) assert.notEqual(H.consentLines({ reads: [r] }, true).reads[0], r, "no words for " + r);
});

test("the route", () => {
  assert.deepEqual(M.parseHash("#/skin"), { view: "skin" });
  assert.equal(M.catalogueHidden("skin"), true);
  assert.equal(M.parseHash("#/skin/x").view, "error");
});

test("Bench calls measured what mll read or counted, never a name in a file or a header", () => {
  const src = fs.readFileSync(path.join(__dirname, "../../mll_gui/skins/bench/main.js"), "utf8");
  const by = new Function(src.match(/^const MEASURED = .*$/m)[0] + src.match(/^const WORD = .*$/m)[0] + src.match(/^const measuredBy = .*$/m)[0] + "return measuredBy;")();
  for (const [f, s] of [["architecture.type", "gguf:general.architecture"], ["architecture.layers", "gguf:llama.block_count"], ["architecture.precision", "gguf:general.file_type"], ["architecture.layers", "config.json:num_hidden_layers"],
    ["architecture.parameters", "safetensors:tensor_shapes"], ["deployment.service", "endpoint:header:server"], ["identity.family", "safetensors:tensor_names"]]) assert.equal(by(f, s), true, f + " " + s);
  for (const [f, s] of [["identity.name", "gguf:general.name"], ["identity.name", "safetensors:__metadata__.name"], ["architecture.type", "safetensors:__metadata__.architecture"], ["training.base_model", "config.json:_name_or_path"],
    ["identity.name", "endpoint:header:x-model"], ["identity.name", "endpoint:requested_model"], ["identity.name", "derived:name"], ["identity.vendor", "probe:self_id"], ["training.license", "model_card:license"]]) assert.equal(by(f, s), false, f + " " + s);
});

test("a note on what the listing reader skipped is no contradiction; the skins agree on what is one", () => {
  const src = (id) => fs.readFileSync(path.join(__dirname, "../../mll_gui/skins", id, "main.js"), "utf8"), says = (id) => src(id).match(/^const SAYS = (.*);$/m)[1];
  assert.equal(says("loom"), says("rounds"));
  const re = new Function("return " + says("loom"))(), about = new Function(src("bench").match(/^const ABOUT = .*$/m)[0] + "return (t) => (ABOUT.find(([re]) => re.test(t)) || [])[1];")();
  for (const [t, slot] of [["listed cutoff 2025-01; self-reported June 2024", "knowledge cutoff"], ["listing aliases the id to a/b; the API served c", "served names"], ["listing says expired on 2025-01-01", "listing"]]) { assert.ok(re.test(t), t); assert.equal(about(t), slot); }
  for (const t of ["dropped pricing.prompt: not a price", "40 providers listed; the first 32 by name kept", "a/b listed twice with different metadata; none taken", "listing matches two shapes (a, b); read as unknown", "routing: pinned a but served by b"]) { assert.ok(!re.test(t), t); assert.equal(about(t), undefined); }
});
