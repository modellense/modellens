// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// G7: keyboard (plan §3.8): ignored in inputs and with modifier keys.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const { M } = require("./load.js");

const ev = (key, extra) => Object.assign({ key, ctrlKey: false, metaKey: false, altKey: false, targetTag: "BODY",
                                          targetEditable: false }, extra || {});

test("keys map to actions", () => {
  assert.deepStrictEqual(M.keyAction(ev("/")), { action: "search" });
  assert.deepStrictEqual(M.keyAction(ev("j")), { action: "next" });
  assert.deepStrictEqual(M.keyAction(ev("k")), { action: "prev" });
  assert.deepStrictEqual(M.keyAction(ev("4")), { action: "tab", n: 4 });
  assert.deepStrictEqual(M.keyAction(ev("c")), { action: "compare" });
  assert.deepStrictEqual(M.keyAction(ev("Escape")), { action: "toggleConsole" });   // 0.5.0 (A4)
  assert.deepStrictEqual(M.keyAction(ev("6")), { action: "tab", n: 6 });     // owner 2026-11-29: at most six tabs
  assert.strictEqual(M.keyAction(ev("7")), null);
  assert.strictEqual(M.keyAction(ev("9")), null);
  assert.strictEqual(M.keyAction(ev("x")), null);
});

test("ignored in inputs, textareas, selects, contenteditable and with modifiers", () => {
  for (const t of ["INPUT", "TEXTAREA", "SELECT"]) assert.strictEqual(M.keyAction(ev("j", { targetTag: t })), null);
  assert.strictEqual(M.keyAction(ev("j", { targetEditable: true })), null);
  for (const m of ["ctrlKey", "metaKey", "altKey"]) assert.strictEqual(M.keyAction(ev("1", { [m]: true })), null);
});

// T5 (plan mll-gui 0.2.3): t cycles the theme; never with modifiers, while typing or with a confirm pending (D5).
test("t maps to the theme action", () => {
  assert.deepStrictEqual(M.keyAction(ev("t")), { action: "theme" });
  assert.deepStrictEqual(M.keyAction(ev("t", { confirmOpen: false })), { action: "theme" });
  assert.strictEqual(M.keyAction(ev("T")), null);
});

test("t is ignored with modifiers, in fields and while a confirm is pending", () => {
  for (const m of ["ctrlKey", "metaKey", "altKey"]) assert.strictEqual(M.keyAction(ev("t", { [m]: true })), null);
  for (const t of ["INPUT", "TEXTAREA", "SELECT", "input", "textarea"]) assert.strictEqual(M.keyAction(ev("t", { targetTag: t })), null);
  assert.strictEqual(M.keyAction(ev("t", { targetEditable: true })), null);
  assert.strictEqual(M.keyAction(ev("t", { confirmOpen: true })), null);
});

test("the other keys are unchanged when a confirm is pending", () => {
  const c = { confirmOpen: true };
  assert.deepStrictEqual(M.keyAction(ev("/", c)), { action: "search" });
  assert.deepStrictEqual(M.keyAction(ev("j", c)), { action: "next" });
  assert.deepStrictEqual(M.keyAction(ev("k", c)), { action: "prev" });
  assert.deepStrictEqual(M.keyAction(ev("4", c)), { action: "tab", n: 4 });
  assert.deepStrictEqual(M.keyAction(ev("c", c)), { action: "compare" });
  assert.deepStrictEqual(M.keyAction(ev("Escape", c)), { action: "toggleConsole" });   // 0.5.0 (A4)
});

test("fromEvent computes confirmOpen from enabled, visible data-confirm buttons", () => {
  const btn = (o) => Object.assign({ disabled: false, hidden: false, getClientRects: () => [1] }, o || {});
  const doc = (buttons) => ({ querySelectorAll: (sel) => (sel === "button[data-confirm]" ? buttons : []) });
  const e = { key: "t", target: { tagName: "BODY" } };
  assert.strictEqual(M.fromEvent(e, doc([])).confirmOpen, false);
  assert.strictEqual(M.fromEvent(e, doc([btn({ disabled: true })])).confirmOpen, false);
  assert.strictEqual(M.fromEvent(e, doc([btn({ hidden: true })])).confirmOpen, false);
  assert.strictEqual(M.fromEvent(e, doc([btn({ getClientRects: () => [] })])).confirmOpen, false);   // not rendered
  assert.strictEqual(M.fromEvent(e, doc([btn({ disabled: true }), btn()])).confirmOpen, true);
  assert.strictEqual(M.fromEvent(e, null).confirmOpen, false);
  assert.strictEqual(M.fromEvent(e).confirmOpen, false);                               // node: no document
  assert.strictEqual(M.keyAction(M.fromEvent(e, doc([btn()]))), null);
  assert.deepStrictEqual(M.keyAction(M.fromEvent(e, doc([]))), { action: "theme" });
});

test("R3: fromEvent looks for confirm buttons only for t outside typing fields", () => {
  let queries = 0;
  const doc = { querySelectorAll: () => { queries++; return [{ disabled: false, hidden: false, getClientRects: () => [1] }]; } };
  for (const key of ["j", "k", "/", "1", "c", "Escape", "a"]) M.fromEvent({ key, target: { tagName: "BODY" } }, doc);
  for (const tag of ["INPUT", "TEXTAREA", "SELECT"]) M.fromEvent({ key: "t", target: { tagName: tag } }, doc);
  M.fromEvent({ key: "t", target: { tagName: "DIV", isContentEditable: true } }, doc);
  assert.strictEqual(queries, 0);
  assert.strictEqual(M.fromEvent({ key: "t", target: { tagName: "BODY" } }, doc).confirmOpen, true);
  assert.strictEqual(queries, 1);
});
