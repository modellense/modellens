// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.53.0 (plan): the Settings panel's DOM-free parts, the skin choice made outside New
// analysis, and a skin's own options.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");
const { M, h, STATIC } = require("./load.js");
const S = M.skins, P = M.settings;
const flat = (n) => (typeof n === "string" ? [] : [n, ...n.kids.flatMap(flat)]);
const find = (n, f) => flat(n).filter(f);

const DOC = { plugins: [{ name: "toy", label: "mll-toy", version: "1", settings: [] }, { name: "zed", label: "<img src=x>", version: "2", settings: [] }], problem: null };

test("the rail: the page's own sections, skins with options, then each plugin under Plugins", () => {
  const skins = [{ id: "classic", label: "Classic" }, { id: "x", label: "X", options: [{ id: "a" }] }, { id: "y", label: "Y", options: [] }];
  assert.deepStrictEqual(P.sections(skins, DOC).map((s) => [s.id, s.group || ""]),
    [["look", ""], ["running", ""], ["skin-x", ""], ["plugin-toy", "Plugins"], ["plugin-zed", "Plugins"]]);
  assert.deepStrictEqual(P.sections([], null).map((s) => s.id), ["look", "running"]);
});

test("rail keys move, wrap and jump; others are left alone", () => {
  assert.deepStrictEqual(["ArrowDown", "ArrowUp", "Home", "End", "x"].map((k) => P.railKey(k, 0, 4)), [1, 3, 0, 3, -1]);
  assert.strictEqual(P.railKey("ArrowDown", 3, 4), 0);
});

test("every kind has its control; a change sends the value; hostile text stays text", () => {
  const got = [], o = { id: "i", disabled: false, onSet: (v) => got.push(v), onReset: () => got.push("reset"), onError: (t) => got.push(t) };
  const base = { key: "k", label: "<b>L</b>", help: "<i>", default: 1, min: null, max: null, choices: [], changed: false };
  const ch = (n) => Array.from({ length: n }, (_, i) => ({ value: "v" + i, label: "V" + i }));
  const sw = P.rowNode(h, { ...base, kind: "switch", value: true }, o);
  assert.strictEqual(find(sw, (n) => n.props.role === "switch")[0].props["aria-checked"], "true");
  assert.ok(find(sw, (n) => n.props.text === "<b>L</b>").length === 1);
  const few = P.rowNode(h, { ...base, kind: "choice", choices: ch(3), value: "v1" }, o);
  const radios = find(few, (n) => n.props.role === "radio");
  radios[1].props.onclick(); radios[2].props.onclick();
  const many = P.rowNode(h, { ...base, kind: "choice", choices: ch(5), value: "v1" }, o);
  find(many, (n) => n.tag === "select")[0].props.onchange({ currentTarget: { value: "v4" } });
  const num = P.rowNode(h, { ...base, kind: "number", value: 2, min: 1, max: 5, whole: true, changed: true }, o);
  const box = find(num, (n) => n.tag === "input")[0];
  assert.deepStrictEqual([box.props.min, box.props.max, box.props.step], ["1", "5", "1"]);
  const el = (value) => ({ currentTarget: { value } });
  box.props.onchange(el("4")); box.props.onchange(el("2"));
  const bad = el(""); box.props.onchange(bad);
  assert.strictEqual(bad.currentTarget.value, "2");                       // what is kept is shown again
  find(num, (n) => n.props.text === "↺")[0].props.onclick();
  const txt = P.rowNode(h, { ...base, kind: "text", value: "a" }, o);
  find(txt, (n) => n.tag === "input")[0].props.onchange(el("b"));
  assert.deepStrictEqual(got, ["v2", "v4", 4, "<b>L</b>: type a number.", "reset", "b"]);
  assert.ok(find(num, (n) => /1 to 5/.test(n.props.text || "")).length);
});

test("with a damaged file every control is off and the reason names the file", () => {
  for (const kind of ["switch", "number", "text"]) {
    const n = P.rowNode(h, { key: "k", label: "L", help: "", kind, value: kind === "switch" ? false : 1, default: 1, min: null, max: null, choices: [], changed: true }, { id: "i", disabled: true });
    assert.ok(find(n, (x) => x.props.disabled === true).length === 1, kind);
    assert.ok(!find(n, (x) => x.props.text === "↺").length);
  }
  assert.match(P.problemText({ path: "/h/plugin-settings.json", reason: "it is not readable JSON" }), /cannot be saved: \/h\/plugin-settings\.json .*Repair or remove/);
});

test("the skin choice: a guard refuses with its reason, listeners hear a change once", () => {
  const heard = [];
  let why = "";
  S.register({ id: "other", label: "Other", modes: [], mount() {} });
  S.onBeforeChoose(() => why); S.onChoose((id) => heard.push(id));
  assert.strictEqual(S.SKIN_KEY, "mll-gui.new.skin");
  assert.strictEqual(S.current(), "classic");
  assert.strictEqual(S.choose("other"), "");                  // New analysis was never opened: nothing to redraw, nothing throws
  assert.strictEqual(S.choose("other"), "");
  why = "a run is on";
  assert.strictEqual(S.choose("classic"), "a run is on");
  assert.strictEqual(S.current(), "other");
  why = "";
  S.choose("nonsense");
  assert.strictEqual(S.current(), "classic");
  assert.deepStrictEqual(heard, ["other", "classic"]);
});

test("a skin's options: the default, a choice, junk refused, listeners told; a bad declaration is no skin", () => {
  const mk = (options) => ({ id: "opts", label: "Opts", modes: [], mount() {}, options });
  for (const bad of ["x", [{ id: "a" }], [{ id: "a", label: "A", choices: [["1", "One"]], def: "2" }], [{ id: "A!", label: "A", choices: [["1", "One"]], def: "1" }]]) assert.strictEqual(S.register(mk(bad)), false);
  const one = { id: "a", label: "A", choices: [["1", "One"], ["2", "Two"]], def: "1" };
  assert.strictEqual(S.register(mk([one, one])), false);
  assert.ok(S.register(mk([one])));
  const heard = [];
  S.onOption((...a) => heard.push(a));
  assert.strictEqual(S.option("opts", "a"), "1");
  assert.strictEqual(S.setOption("opts", "a", "9"), false);
  assert.strictEqual(S.setOption("opts", "b", "1"), false);
  assert.ok(S.setOption("opts", "a", "2"));
  assert.strictEqual(S.option("opts", "a"), "2");
  assert.strictEqual(S.option("opts", "b"), undefined);
  assert.strictEqual(S.option("ghost", "a"), undefined);
  assert.deepStrictEqual(heard, [["opts", "a", "2"]]);
});

test("keys: , opens Settings; while focus is in the panel only t and , reach the page", () => {
  assert.deepStrictEqual(M.keyAction({ key: "," }), { action: "settings" });
  for (const key of ["n", "j", "1", "Escape", "p", "/"]) assert.strictEqual(M.keyAction({ key, dialogOpen: true }), null, key);
  assert.deepStrictEqual(M.keyAction({ key: "t", dialogOpen: true }), { action: "theme" });
  assert.strictEqual(M.keyAction({ key: ",", dialogOpen: true, targetTag: "INPUT" }), null);
  const read = (f) => fs.readFileSync(path.join(STATIC, f), "utf8");
  for (const f of ["probe3d.js", "map.js", "keys.js"]) assert.match(read(f), /M\.settings && ?M\.settings\.hasFocus\(\)|M\.settings&&M\.settings\.hasFocus\(\)/, f);
});

test("the 3D skin's options are declared, and each one is read where it matters; the safeguards are no options", () => {
  const src = fs.readFileSync(path.join(STATIC, "probe3d.js"), "utf8"), decl = src.slice(src.indexOf("options: ["), src.indexOf("supported()"));
  const ids = Array.from(decl.matchAll(/\{ id: "([a-z-]+)"/g), (m) => m[1]);
  assert.deepStrictEqual(ids, ["motion", "sharpness"]);
  for (const id of ids) assert.ok(src.includes("opt('" + id + "')"), id);
  assert.match(src, /M\.skins\.onOption\(id=>\{if\(id==='probe3d'\)kick\(\)\}\)/);
});

test("the chosen button of a group stays readable under the pointer", () => {
  const css = fs.readFileSync(path.join(STATIC, "app.css"), "utf8");
  assert.match(css, /\nbutton[^{\n]*:not\(\[role="radio"\]\[aria-checked="true"\]\):hover:not\(:disabled\) \{ background: var\(--hover\); \}/);
});

test("app skins: a scope of their own, Classic first, a stored choice waits for a late skin, a broken one is refused", async () => {
  const kept = new Map([["mll-gui.app.skin", "late"]]), was = globalThis.localStorage;
  Object.defineProperty(globalThis, "localStorage", { configurable: true, value: { getItem: (k) => (kept.has(k) ? kept.get(k) : null), setItem: (k, v) => kept.set(k, v) } });
  try {
    const seen = [], came = [];
    S.onRegister((s) => came.push(s.id));
    assert.strictEqual(S.current("app"), "classic");
    assert.strictEqual(S.register({ scope: "page", id: "odd", label: "Odd" }), false);
    assert.strictEqual(S.register({ scope: "app", id: "other", label: "Taken" }), false);      // one id over both scopes
    assert.ok(S.register({ scope: "app", id: "late", label: "Late", title: "for one model", author: "<b>me</b>" }));
    assert.ok(S.register({ scope: "app", id: "bad", label: "Bad", broken: "no page" }));
    assert.deepStrictEqual(came, ["late", "bad"]);
    assert.deepStrictEqual(S.all("app").map((s) => s.id), ["classic", "late", "bad"]);
    assert.ok(!S.all().some((s) => s.id === "late"));
    assert.strictEqual(S.current("app"), "late");
    assert.strictEqual(S.current(), "classic");                                               // the other choice is untouched
    assert.match(S.choose("bad", "app"), /Bad cannot be used: no page/);
    S.onChoose((id, scope) => seen.push([id, scope]));
    assert.strictEqual(S.choose("classic", "app"), "");
    assert.strictEqual(kept.get("mll-gui.app.skin"), "classic");
    // a guard that asks first: nothing changes until it answers
    let answer, asking = true;
    S.onBeforeChoose((id, scope) => (asking && scope === "app" ? new Promise((r) => { answer = r; }) : ""));
    let p = S.choose("late", "app");
    assert.strictEqual(S.current("app"), "classic");
    answer("not allowed");
    assert.strictEqual(await p, "not allowed");
    p = S.choose("late", "app"); answer("");
    assert.strictEqual(await p, "");
    assert.strictEqual(S.current("app"), "late");
    assert.deepStrictEqual(seen, [["classic", "app"], ["late", "app"]]);
    asking = false;
    assert.strictEqual(P.skinText(S.byId("late", "app")), "Late: for one model; by <b>me</b>.");
  } finally { Object.defineProperty(globalThis, "localStorage", { configurable: true, value: was, writable: true }); }
});

test("a skin written by anyone: only short one-line texts; a null choice is refused, not thrown at the caller", () => {
  const ok = { scope: "app", id: "stranger", label: "Stranger" };
  for (const bad of [{ label: "x".repeat(41) }, { label: { a: 1 } }, { label: "a\nb" }, { label: "a\u202eb" }, { label: " " }, { title: "x".repeat(201) }, { author: ["me"] }, { broken: true },
                     { id: ["stranger"] }, { options: [{ id: "a", label: "A", choices: [null], def: "1" }] }, { options: [{ id: "a", label: "A", choices: [[{}, "One"]], def: "1" }] }])
    assert.strictEqual(S.register(Object.assign({}, ok, bad)), false, JSON.stringify(bad));
  assert.ok(S.register(ok));
});

test("choosing: a late answer to an older choice changes nothing, a guard that fails says so", async () => {
  for (const id of ["one", "two"]) assert.ok(S.register({ scope: "app", id, label: id }));
  assert.ok(S.register({ scope: "app", id: "nogo", label: "Nogo", supported: () => false }));
  const wait = {};
  let boom = false;
  S.onBeforeChoose((id, scope) => { if (boom) throw new Error("boom"); return scope === "app" && id === "one" ? new Promise((r) => { wait.one = r; }) : ""; });
  const first = S.choose("one", "app");
  assert.strictEqual(await S.choose("two", "app") || "", "");
  wait.one("");
  await first;
  assert.strictEqual(S.current("app"), "two");
  assert.match(S.choose("nogo", "app"), /does not work in this browser/);
  boom = true;
  const was = console.error; console.error = () => {};
  try { assert.match(S.choose("classic", "app"), /check failed/); } finally { console.error = was; }
  assert.strictEqual(S.current("app"), "two");
});

test("New analysis listens for a late skin; the header's words go before its button leaves the window", () => {
  assert.match(fs.readFileSync(path.join(STATIC, "newanalysis.js"), "utf8"), /M\.skins\.onRegister\(skinArrived\)/);
  const css = fs.readFileSync(path.join(STATIC, "app.css"), "utf8");
  assert.match(css, /@media \(max-width: 1220px\) \{\n  header#top \.wordmark, header#top \.hright \.wide \{ display: none; \}/);
  assert.match(css, /\n\.set-row \.tiny-btn \{ margin: -8px 0 -8px /);
  assert.match(css, /header#top::before \{ content: ""; order: 1; flex: 0 0 100%; \}/);
});
