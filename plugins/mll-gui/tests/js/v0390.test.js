// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.39.0 (plan): the probe intensity in every place that starts a
// probe: one control (intensity.js), the Options default for actions without a form, the plan's intensity line.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");
globalThis.location = globalThis.location || { hash: "" };
const { M, h, STATIC } = require("./load.js");
const read = (f) => fs.readFileSync(path.join(STATIC, f), "utf8");
const I = M.intensity;

function mem(init) {
  const m = new Map(Object.entries(init || {}));
  return { getItem: (k) => (m.has(k) ? m.get(k) : null), setItem: (k, v) => m.set(k, String(v)), removeItem: (k) => m.delete(k), m };
}
const flat = (n, out = []) => { if (n && typeof n === "object") { out.push(n); for (const k of n.kids || []) flat(k, out); } return out; };

test("AT1 the levels: every level 0-9 has a text; level 2 names the API routes and the WebSocket handshake", () => {
  for (let n = 0; n <= 9; n++) {
    assert.ok(I.levelText(n).length > 20, "level " + n);
    assert.ok(I.shortText(n));
  }
  // 0.39.1 (core 0.60.0's ladder): 0 runs every check, 1-9 are the same as 0 for now (reserved)
  assert.match(I.levelText(0), /default/i);
  assert.match(I.levelText(0), /API.route/i);
  assert.match(I.levelText(0), /WebSocket/);
  assert.match(I.levelText(0), /\/realtime/);
  assert.match(I.levelText(0), /\/live/);
  for (let n = 1; n <= 9; n++) assert.strictEqual(I.levelText(n), I.levelText(1));
  assert.match(I.levelText(1), /same as 0 for now/);
  assert.match(I.levelText(1), /HTTP\/2/);
  assert.match(I.levelText(7), /plan shows the exact counts/);
});

test("AT1 the Options default: round trip, junk reads 0, storage failures never throw", () => {
  const s = mem();
  assert.strictEqual(I.stored(s), 0);
  I.save(s, 2);
  assert.strictEqual(s.getItem(I.KEY), "2");
  assert.strictEqual(I.stored(s), 2);
  for (const junk of ["10", "-1", "x", "2.5", " 2", "", "02"]) assert.strictEqual(I.stored(mem({ [I.KEY]: junk })), 0, junk);
  const broken = { getItem() { throw new Error("private"); }, setItem() { throw new Error("private"); } };
  assert.strictEqual(I.stored(broken), 0);
  I.save(broken, 3);
  assert.strictEqual(I.stored(null), 0);
  assert.strictEqual(I.KEY, "mll-gui.probe.intensity");
});

test("AT1 formValue and withDefault: 0 is never sent; a set value or another command is left alone", () => {
  assert.strictEqual(I.formValue(0), "");
  assert.strictEqual(I.formValue("0"), "");
  assert.strictEqual(I.formValue(3), "3");
  assert.strictEqual(I.formValue("x"), "");
  const s2 = mem({ [I.KEY]: "2" }), s0 = mem();
  assert.deepStrictEqual(I.withDefault(["probe"], { base_url: "u" }, s2), { base_url: "u", intensity: "2" });
  assert.deepStrictEqual(I.withDefault(["probe"], { base_url: "u" }, s0), { base_url: "u" });
  assert.deepStrictEqual(I.withDefault(["probe"], { base_url: "u", intensity: "0" }, s2), { base_url: "u", intensity: "0" });
  assert.deepStrictEqual(I.withDefault(["drift"], { pid: "a" }, s2), { pid: "a" });
  assert.deepStrictEqual(I.withDefault(["show"], { pid: "a" }, s2), { pid: "a" });
  const v = { base_url: "u" };
  I.withDefault(["probe"], v, s2);
  assert.deepStrictEqual(v, { base_url: "u" }, "the caller's values are not changed");
  assert.strictEqual(I.withDefault(["probe"], null, s2), null);
});

test("AT1 the control: the shared slider 0-9 with the level in words, its text behind the ?", () => {
  const all = flat(I.node(h, { id: "x-int", value: 2, def: 0 }));
  assert.ok(!all.some((x) => x.tag === "select"));
  const sl = all.find((x) => x.props && x.props["data-slider"] === "1");
  assert.strictEqual(sl.props.id, "x-int");
  const range = all.find((x) => x.tag === "input" && x.props.type === "range");
  assert.deepStrictEqual([range.props.id, range.props.min, range.props.max, range.props.step, range.props.value], ["x-int-range", "0", "9", "1", "2"]);
  assert.strictEqual(all.find((x) => x.tag === "output").props.text, "2");
  assert.strictEqual(all.find((x) => x.props && /int-words/.test(x.props.class || "")).props.text, I.shortText(2));
  assert.ok(all.some((x) => x.props && x.props.class && /int-hint/.test(x.props.class) && /same as 0 for now/.test(JSON.stringify(x))));   // 0.39.1: level 2 = 0 for now
});

test("AT2 New analysis: the endpoint, list and Probe all bodies carry the intensity, never 0", () => {
  const NA = M.newAnalysis;
  assert.strictEqual(NA.endpointValues({ base_url: "u", intensity: "2" }).intensity, "2");
  assert.ok(!("intensity" in NA.endpointValues({ base_url: "u", intensity: "" })));
  const lb = NA.listPlanBody({ targets_text: "u m\n", intensity: "3" }, []);
  assert.strictEqual(lb.values.intensity, "3");
  assert.ok(!("intensity" in NA.listPlanBody({ targets_text: "u m\n", intensity: "" }, []).values));
  assert.strictEqual(NA.probeAllBody({ keyed: false, doc: { digest: "d" }, intensity: 2 }, 1).intensity, 2);
  assert.ok(!("intensity" in NA.probeAllBody({ keyed: false, doc: { digest: "d" }, intensity: 0 }, 1)));
});

test("AT2 the guided probe starts from the Options default unless a prefill names one", () => {
  const saved = I.storage;
  I.storage = () => mem({ [I.KEY]: "2" });
  try {
    assert.strictEqual(M.wizard.initial().intensity, "2");
    assert.strictEqual(M.wizard.initial({ intensity: "1" }).intensity, "1");
  } finally { I.storage = saved; }
  assert.strictEqual(M.wizard.intensityText(2), I.levelText(2));
});

test("AT3 stepButton.plan applies the default (no own body or strip control); a typed line never gets it", () => {
  const src = read("stepbutton.js");
  assert.match(src, /intensity\.withDefault\(o\.path, given\)/);
  assert.doesNotMatch(read("shell.js").split("async function shellSubmit")[1].split("async function consoleRun")[0], /withDefault/,
    "a typed line is sent as typed");
});

test("AT4 the plan entry names the intensity only when the reply carries one", () => {
  const withI = flat(M.advanced.planEntryNodes(h, { intensity: 2, plan: null }));
  const line = withI.find((x) => x.props && x.props.class && /int-line/.test(x.props.class));
  assert.ok(line, "an intensity line");
  assert.match(JSON.stringify(line), /Intensity 2/);
  assert.match(JSON.stringify(line), /Options/);
  const without = flat(M.advanced.planEntryNodes(h, { plan: null }));
  assert.ok(!without.some((x) => x.props && x.props.class && /int-line/.test(x.props.class)));
});

test("AT5 Commands: probe's --intensity is the shared control with the Options default; drift's is the plain slider", () => {
  const A = M.advanced;
  assert.strictEqual(typeof A.isProbeIntensity, "function");
  assert.ok(A.isProbeIntensity(["probe"], { name: "intensity" }));
  assert.ok(!A.isProbeIntensity(["drift"], { name: "intensity" }));
  assert.ok(!A.isProbeIntensity(["probe"], { name: "parallel" }));
});

test("AT6 Options: the menu item names the default; keys are inert while the dialog is open", () => {
  assert.strictEqual(I.menuLabel(0), "Default probe intensity: 0…");
  assert.strictEqual(I.menuLabel(2), "Default probe intensity: 2…");
  const html = read("index.html");
  assert.match(html, /id="umenu-intensity"[^>]*role="menuitem"/);
  assert.match(html, /<dialog id="intensity-dialog"/);
  assert.strictEqual(M.keyAction({ key: "n", dialogOpen: true }), null);
  assert.strictEqual(M.keyAction({ key: "Escape", dialogOpen: true }), null);
  assert.ok(M.keyAction({ key: "n" }));
});

test("the script is served and loaded before its users", () => {
  const order = require("./load.js").ORDER;
  assert.ok(order.indexOf("intensity.js") > order.indexOf("widgets.js"));
  assert.ok(order.indexOf("intensity.js") < order.indexOf("advanced.js"));
  assert.match(read("index.html"), /src="\/intensity\.js"/);
});

test("0.39.1 ladder: two bands; level 0 names the cost and the families; option labels", () => {
  assert.notStrictEqual(I.levelText(0), I.levelText(1));
  assert.match(I.levelText(0), /cost/);
  assert.match(I.levelText(0), /--no-key/);
  assert.match(I.levelText(0), /empty chat/);
  assert.match(I.levelText(0), /ollama/);
  assert.match(I.shortText(0), /^every check$/);
  assert.match(I.shortText(8), /^same as 0/);
});

test("0.39.1 ladder: the Options default no longer decides Run now (the level sends nothing more)", () => {
  const before = { base_url: "u" };
  for (const v of ["1", "2", "8", "9"]) assert.ok(!I.stopsRunNow(before, { base_url: "u", intensity: v }), v);
  assert.ok(!I.stopsRunNow(before, before));
});

test("withLevel: the strip's level replaces any value; 0 leaves the key out; the caller's object stays", () => {
  const v = { base_url: "u", intensity: "5" };
  assert.deepStrictEqual(I.withLevel(v, 2), { base_url: "u", intensity: "2" });
  assert.deepStrictEqual(I.withLevel(v, 0), { base_url: "u" });
  assert.strictEqual(v.intensity, "5");
});
