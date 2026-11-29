// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.14.0: files and audio in the Chat tab: media settings, chips with detach, the audio
// line + player + Save link built through `h`, and el() keeping only internal hash links and the audio token route.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const path = require("path");
const { M, h, STATIC } = require("./load.js");
const C = M.chatTab;
const TOKEN = "Abc_DEF-0123456789abcdefghijklmn";          // 32 urlsafe characters
const SAVED = "20261129T101112Z_0123456789abcdef.wav";

function fakeNode(tag) {
  return { tag, kids: [], attrs: {}, style: {}, className: "", textContent: "",
           append(...k) { for (const x of k) this.kids.push(x); },
           setAttribute(k, v) { this.attrs[k] = v; }, addEventListener() {} };
}
function withDoc(fn) {
  const saved = globalThis.document;
  globalThis.document = { createElement: fakeNode, createTextNode: (t) => ({ text: t }) };
  try { return fn(); } finally { globalThis.document = saved; }
}

test("settings: media options only when given; voice needs spoken replies", () => {
  assert.deepStrictEqual(C.settingsFrom({ system: "", max_tokens: "", temperature: "", max_requests: "", attach_kinds: [], audio_out: false, voice: "", max_input_bytes: "" }).settings,
                         { system: null, max_tokens: null, temperature: null, max_requests: null });
  assert.deepStrictEqual(C.settingsFrom({ attach_kinds: ["audio", "image"], audio_out: true, voice: "verse", max_input_bytes: "4096" }).settings,
                         { system: null, max_tokens: null, temperature: null, max_requests: null, attach_kinds: ["image", "audio"],
                           audio_out: true, voice: "verse", max_input_bytes: 4096 });
  assert.ok(C.settingsFrom({ voice: "alloy" }).error);
  assert.ok(C.settingsFrom({ audio_out: true, voice: "Bad Voice" }).error);
  assert.ok(C.settingsFrom({ max_input_bytes: "1.5" }).error);
});

test("chips: escaped name, kind, size, digest; ✕ detaches that id", () => {
  const got = [];
  const chips = C.chipNodes(h, [{ id: "a".repeat(32), name: "<b>‮x.png", kind: "image", bytes: 2048, sha256: "f".repeat(64) }], (id) => got.push(id));
  assert.strictEqual(chips.length, 1);
  assert.strictEqual(chips[0].kids[0].props.text, "<b>\\u202ex.png");
  assert.match(chips[0].kids[1].props.text, /image · 2\.0 KiB · f{16}$/);
  chips[0].kids[2].props.onclick();
  assert.deepStrictEqual(got, ["a".repeat(32)]);
});

test("audio reply: the line, a player and a Save link on the token route", () => {
  const nodes = C.transcriptNodes(h, [{ role: "model", text: "spoken", audio: [{ token: TOKEN, bytes: 3244, sha256: "e".repeat(64), name: SAVED }] },
                                      { role: "user", text: "look", files: [{ name: "x.png", kind: "image", type: "image/png", bytes: 67, sha256: "d".repeat(64) }] }]);
  const box = nodes[0].kids.find((k) => k.props.class === "turn-audio");
  assert.strictEqual(box.kids[0].props.text, "audio: wav, 3244 bytes, sha256 " + "e".repeat(64));
  assert.strictEqual(box.kids[1].tag, "audio");
  assert.strictEqual(box.kids[1].props.src, "/api/chat/audio/" + TOKEN);
  assert.strictEqual(box.kids[2].tag, "a");
  assert.strictEqual(box.kids[2].props.href, "/api/chat/audio/" + TOKEN);
  assert.strictEqual(box.kids[2].props.download, SAVED);
  assert.match(nodes[1].kids[2].props.text, /^attached x\.png \(image: image\/png, 67 bytes, sha256 d{16}\)$/);
});

test("el(): href and src keep only #/… or the audio token route; download only the saved-name pattern", () => {
  withDoc(() => {
    const ok = M.el("audio", { src: "/api/chat/audio/" + TOKEN });
    assert.strictEqual(ok.attrs.src, "/api/chat/audio/" + TOKEN);
    const a = M.el("a", { href: "/api/chat/audio/" + TOKEN, download: SAVED });
    assert.strictEqual(a.attrs.href, "/api/chat/audio/" + TOKEN);
    assert.strictEqual(a.attrs.download, SAVED);
    assert.strictEqual(M.el("a", { href: "#/work" }).attrs.href, "#/work");
    for (const bad of ["javascript:alert(1)", "blob:http://127.0.0.1/x", "data:audio/wav;base64,AA", "https://evil.example/a.wav",
                       "/api/chat/audio/" + TOKEN + "/x", "/api/chat/audio/short", "//evil.example/api/chat/audio/" + TOKEN,
                       "/api/jobs/x", "#/model/zz"]) {
      assert.ok(!("href" in M.el("a", { href: bad }).attrs), bad);
      assert.ok(!("src" in M.el("audio", { src: bad }).attrs), bad);
      assert.ok(!("src" in M.el("img", { src: bad }).attrs), bad);
    }
    assert.ok(!("src" in M.el("audio", { src: "#/work" }).attrs));
    for (const bad of ["../x.wav", "x.wav", "a/" + SAVED, SAVED + "\n"]) assert.ok(!("download" in M.el("a", { download: bad }).attrs), bad);
  });
});

test("file checks before reading; accept from the declared kinds; data: URL → base64", () => {
  assert.strictEqual(C.fileTooBig(4 * 1024 * 1024), false);
  assert.strictEqual(C.fileTooBig(4 * 1024 * 1024 + 1), true);
  assert.strictEqual(C.acceptOf([]), "");
  assert.match(C.acceptOf(["image"]), /^image\/png/);
  assert.ok(!C.acceptOf(["image"]).includes("audio"));
  assert.ok(C.acceptOf(["image", "audio"]).includes("audio/wav"));
  assert.strictEqual(C.base64Of("data:image/png;base64,iVBORw=="), "iVBORw==");
  assert.strictEqual(C.base64Of("data:text/plain,hi"), null);
  assert.match(C.budgetText({ pending: 5 * 1024 * 1024, max: 8 * 1024 * 1024 }), /5\.0 MiB .* 8\.0 MiB/);
});

test("an answered turn with a save error is a reply with a note; audio passed through", () => {
  const r = C.turnResult({ exit: 1, result: { reply: "hi", finish_reason: "stop" }, chat_error: "Error: audio not saved",
                           chat: { remaining: 3, ended: null, turns: 1, audio: [] } });
  assert.strictEqual(r.ok, true);
  assert.strictEqual(r.warn, "Error: audio not saved");
  const a = C.turnResult({ exit: 0, result: { reply: "hi" }, chat: { audio: [{ token: TOKEN, bytes: 1, sha256: "a", name: SAVED }] } });
  assert.strictEqual(a.audio[0].token, TOKEN);
});

test("tab_chat.js builds with el()/textContent only (no HTML sink, no blob: URL, no microphone)", () => {
  const js = fs.readFileSync(path.join(STATIC, "tab_chat.js"), "utf8");
  for (const w of ["innerHTML", "outerHTML", "insertAdjacentHTML", "createObjectURL", "getUserMedia", "blob:", "setAttribute(\"src\"", ".src ="]) {
    assert.ok(!js.includes(w), w);
  }
});

test("a spent session (last request on an audio turn) keeps the reply and says so", () => {
  const r = C.turnResult({ exit: 0, result: { reply: "hi" }, chat: { remaining: 0, ended: null, spent: "session spent: Stop or start a new one; its audio stays until then",
                                                                    audio: [{ token: TOKEN, bytes: 1, sha256: "a", name: SAVED }] } });
  assert.strictEqual(r.ok, true);
  assert.match(r.spent, /^session spent/);
  assert.match(r.warn, /session spent/);
  assert.strictEqual(r.ended, null);
});
