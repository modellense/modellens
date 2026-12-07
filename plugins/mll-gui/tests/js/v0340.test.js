// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.34.0 (plan): the "GUI stopped" screen's state machine,
// core.js's hook, and the static rules (one-shot clock with two names, keys inert, a11y attributes).
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");
const { M, STATIC } = require("./load.js");
const S = M.server;
const src = (f) => fs.readFileSync(path.join(STATIC, f), "utf8");
const run = (s, ...evs) => { let out = { state: s }; const acts = []; for (const e of evs) { out = S.next(out.state, e); acts.push(out.action); } return { state: out.state, acts, last: out }; };
const OK = (instance) => ({ type: "ping", ok: true, instance });
const FAIL = { type: "ping", ok: false, instance: null };

test("AT1: lost sends one confirming ping; an answer means nothing happened", () => {
  const r = run(S.initial(), { type: "boot", ok: true, instance: "aaaaaaaaaaaa" }, { type: "lost" }, OK("aaaaaaaaaaaa"));
  assert.deepStrictEqual(r.acts, [null, "ping", null]);
  assert.strictEqual(r.state.shown, false);
});

test("AT1: a confirming ping that fails shows the screen with a 2 s wait; a second lost does nothing", () => {
  const r = run(S.initial(), { type: "boot", ok: true, instance: "aaaaaaaaaaaa" }, { type: "lost" }, { type: "lost" }, FAIL, { type: "lost" });
  assert.deepStrictEqual(r.acts, [null, "ping", null, "show", null]);
  assert.strictEqual(r.state.shown, true);
});

test("AT1: abort and unload are ignored (M3)", () => {
  assert.strictEqual(run(S.initial(), { type: "lost", abort: true }).acts[0], null);
  const r = run(S.initial(), { type: "leaving" }, { type: "lost" });
  assert.deepStrictEqual(r.acts, [null, null]);
  const r2 = run(S.initial(), { type: "lost" }, { type: "leaving" }, FAIL);
  assert.deepStrictEqual(r2.acts, ["ping", null, null]);
  assert.strictEqual(r2.state.shown, false);
  assert.strictEqual(S.isAbort({ name: "AbortError" }), true);
  assert.strictEqual(S.isAbort(new TypeError("Failed to fetch")), false);
});

test("AT1: waits step 2, 2, 4, 6, 10, 10 s; a tick while a check waits is not doubled", () => {
  let s = run(S.initial(), { type: "boot", ok: true, instance: "aaaaaaaaaaaa" }, { type: "lost" }, FAIL).state;
  const waits = [];
  for (let i = 0; i < 6; i++) {
    let o = S.next(s, { type: "tick" }); assert.strictEqual(o.action, "ping");
    const dup = S.next(o.state, { type: "tick" }); assert.strictEqual(dup.action, null);
    o = S.next(o.state, FAIL); assert.strictEqual(o.action, "wait"); waits.push(o.wait); s = o.state;
  }
  assert.deepStrictEqual(waits, [2, 4, 6, 10, 10, 10]);
  assert.deepStrictEqual(S.WAIT_STEPS, [2, 2, 4, 6, 10]);
  assert.strictEqual(S.waitFor(0), 2);
});

test("AT1: back with the same instance hides; another or unknown instance reloads", () => {
  const down = (boot) => run(S.initial(), boot, { type: "lost" }, FAIL, { type: "tick" }).state;
  const booted = { type: "boot", ok: true, instance: "aaaaaaaaaaaa" };
  let o = S.next(down(booted), OK("aaaaaaaaaaaa"));
  assert.strictEqual(o.action, "hide"); assert.strictEqual(o.state.shown, false); assert.strictEqual(o.state.step, 0);
  assert.strictEqual(S.next(down(booted), OK("bbbbbbbbbbbb")).action, "reload");
  assert.strictEqual(S.next(down({ type: "boot", ok: false, instance: null }), OK("bbbbbbbbbbbb")).action, "reload");
  // a confirming ping with another instance (a quick restart between two requests) reloads too
  assert.strictEqual(run(S.initial(), booted, { type: "lost" }, OK("bbbbbbbbbbbb")).last.action, "reload");
});

test("AT1: a reply of the wrong shape is not back (never reloads into a foreign server)", () => {
  const good = { ok: true, version: "0.34.0", instance: "Ab-_0123456z" };
  assert.deepStrictEqual(S.pingResult(200, good), { ok: true, instance: "Ab-_0123456z" });
  for (const [st, d] of [[500, good], [200, null], [200, "x"], [200, { ...good, ok: 1 }], [200, { ...good, instance: "short" }],
                         [200, { ...good, instance: "aaaaaaaaaaa/" }], [200, { ok: true, instance: "aaaaaaaaaaaa" }]]) {
    assert.deepStrictEqual(S.pingResult(st, d), { ok: false, instance: null }, JSON.stringify([st, d]));
  }
});

test("S2/M2: the hint names the restart command for this port; texts", () => {
  assert.match(S.hint("8765"), /mll gui --port 8765/);
  assert.match(S.hint("8765"), /about 30 seconds/);
  assert.doesNotMatch(S.hint("87;65"), /--port/);
  assert.doesNotMatch(S.hint(""), /--port/);
  assert.strictEqual(S.checkText(4, true), "Still not answering. Next check in 4 s.");
  assert.strictEqual(S.checkText(2, false), "Next check in 2 s.");
  assert.strictEqual(S.TITLE, "The ModelLens GUI process has stopped.");
  assert.strictEqual(S.WAITING, "Waiting for it to start again…");
});

test("AT2: api() calls lost once when fetch throws and returns the 0.33.0 reply; a 500 does not", async () => {
  const saved = { fetch: globalThis.fetch, lost: S.lost };
  const calls = [];
  S.lost = (e) => calls.push(e);
  try {
    globalThis.fetch = async () => { throw new TypeError("Failed to fetch"); };
    const r = await M.api("GET", "/api/status");
    assert.deepStrictEqual(r, { status: 0, data: { error: "the GUI server is not answering (was it stopped?)" } });
    assert.strictEqual(calls.length, 1);
    globalThis.fetch = async () => ({ status: 500, json: async () => ({ error: "x" }) });
    const r2 = await M.api("GET", "/api/status");
    assert.strictEqual(r2.status, 500); assert.strictEqual(calls.length, 1);
    S.lost = () => { throw new Error("boom"); };
    globalThis.fetch = async () => { throw new TypeError("Failed to fetch"); };
    assert.strictEqual((await M.api("GET", "/api/status")).status, 0);
  } finally { globalThis.fetch = saved.fetch; S.lost = saved.lost; }
});

test("AT4: keys are inert while the screen is shown (Esc included)", () => {
  for (const key of ["Escape", "n", "/", "k", "t"]) {
    assert.strictEqual(M.keyAction({ key, serverDown: true }), null, key);
  }
});

test("AT4: one-shot clock with two keyframe names (M1); dim and blur; reduced motion; above splash and menus", () => {
  const css = src("app.css");
  assert.match(css, /@keyframes server-wait-a/); assert.match(css, /@keyframes server-wait-b/);
  const clock = css.slice(css.indexOf(".server-clock.wait-a"));
  assert.match(clock.slice(0, 300), /server-wait-a[^;]*\b1\b/);
  assert.doesNotMatch(css.slice(css.indexOf(".server-lost")), /server-wait-[ab][^;]*infinite/);
  const lostRule = css.slice(css.indexOf(".server-lost {"), css.indexOf("}", css.indexOf(".server-lost {")));
  assert.match(lostRule, /position:\s*fixed/); assert.match(lostRule, /backdrop-filter:\s*blur\(/);
  const z = Number((lostRule.match(/z-index:\s*(\d+)/) || [])[1]);
  assert.ok(z > 100, "above #splash (100) and .ctx-menu (50)");
  assert.match(css.slice(css.indexOf(".server-lost")), /prefers-reduced-motion/);
  const js = src("serverwatch.js");
  assert.match(js, /addEventListener\("animationend"/);
  assert.doesNotMatch(js, /setTimeout|setInterval|requestAnimationFrame|innerHTML/);
});

test("AT5: the screen is an alertdialog with label, description, focus and inert siblings", () => {
  const js = src("serverwatch.js");
  for (const s of ['role: "alertdialog"', '"aria-modal": "true"', '"aria-labelledby": "server-lost-title"',
                   '"aria-describedby": "server-lost-desc"', 'tabindex: "-1"', "c.inert = true", "c.inert = false",
                   "ui.box.focus()", "back.focus()", '"aria-live": "polite"']) {
    assert.ok(js.includes(s), s);
  }
});

test("AT2: before init (no screen built) lost changes nothing", () => {
  S.lost(new TypeError("Failed to fetch"));
  assert.strictEqual(S.isShown(), false);
});

test("S2: the hint's command is its own part (shown as code); the waiting line is under the title", () => {
  assert.deepStrictEqual(S.hintParts("8765")[1], "mll gui --port 8765");
  assert.strictEqual(S.hintParts("8765").join(""), S.hint("8765"));
  assert.strictEqual(S.hintParts("x")[1], "mll gui");
  const js = src("serverwatch.js");
  assert.ok(js.indexOf('id: "server-lost-title"') < js.indexOf('class: "server-waiting"'));
  assert.match(src("app.css"), /\.server-lens\.lens-load \.lens-text \{ display: none; \}/);
});

test("review m1-m3: a check is bounded; a restored page counts again; focus after the re-read", () => {
  assert.strictEqual(S.PING_LIMIT_MS, 5000);
  const r = run(S.initial(), { type: "leaving" }, { type: "restored" }, { type: "lost" });
  assert.deepStrictEqual(r.acts, [null, null, "ping"]);
  const js = src("serverwatch.js");
  assert.match(js, /AbortSignal\.timeout\(PING_LIMIT_MS\)/);
  assert.match(js, /addEventListener\("pageshow"/);
  assert.ok(js.indexOf('new win.HashChangeEvent("hashchange")') < js.indexOf("back.focus()"));
});
