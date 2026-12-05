// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.8.0: the Chat tab's DOM-free parts: settings, status text, transcript nodes (built
// through `h`, never HTML), the job result reading, key 8 and the deep link.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const { M, h } = require("./load.js");
const C = M.chatTab;
const A = "0123456789ab";

test("settings: blanks are not given, numbers are checked", () => {
  assert.deepStrictEqual(C.settingsFrom({ system: "", max_tokens: "", temperature: "", max_requests: "" }).settings,
                         { system: null, max_tokens: null, temperature: null, max_requests: null });
  assert.deepStrictEqual(C.settingsFrom({ system: "be brief", max_tokens: "77", temperature: "0.5", max_requests: "3" }).settings,
                         { system: "be brief", max_tokens: 77, temperature: 0.5, max_requests: 3 });
  assert.ok(C.settingsFrom({ max_tokens: "1.5" }).error);
  assert.ok(C.settingsFrom({ temperature: "x" }).error);
});

test("status text follows the session state", () => {
  assert.match(C.sessionText({}), /Plan first/);
  assert.match(C.sessionText({ token: "t" }), /Start chat/);           // 0.26.0: one rail button
  assert.match(C.sessionText({ session: "s", remaining: 7 }), /7 request\(s\) left/);
});

test("transcript: text only, hostile replies stay text", () => {
  const nodes = C.transcriptNodes(h, [{ role: "user", text: "hi" },
                                      { role: "model", text: "<img src=x onerror=alert(1)>‮", finish: "stop" },
                                      { role: "error", text: "HTTP 500" }]);
  assert.strictEqual(nodes.length, 3);
  assert.strictEqual(nodes[0].kids[0].props.text, "you");
  const pre = nodes[1].kids[1];
  assert.strictEqual(pre.tag, "pre");
  assert.strictEqual(pre.props.text, "<img src=x onerror=alert(1)>\\u202e");
  assert.strictEqual(nodes[2].props.class, "turn bad");
});

test("a job's result: the reply, else the reason; the session's end", () => {
  assert.deepStrictEqual(C.turnResult({ result: { reply: "echo 1: hi", finish_reason: "stop" }, chat: { remaining: 4, ended: null } }),
                         { ok: true, reply: "echo 1: hi", finish: "stop", remaining: 4, ended: null });
  const bad = C.turnResult({ result: null, exit: 1, lastError: "Error: HTTP 500", chat: { remaining: 0, ended: "used up" } });
  assert.strictEqual(bad.ok, false);
  assert.strictEqual(bad.error, "Error: HTTP 500");
  assert.strictEqual(bad.ended, "used up");
});

test("the Chat tab is the last number key (owner 2026-11-29: tabs numbered without gaps); the deep link parses", () => {
  assert.deepStrictEqual(M.keyAction({ key: "6" }), { action: "tab", n: 6 });
  assert.strictEqual(M.keyAction({ key: "7" }), null);
  assert.strictEqual(M.tabByNumber("endpoint", false, 5), "chat");
  assert.strictEqual(M.tabByNumber("endpoint", true, 6), "chat");      // 0.28.0 (D8): a file model's Modify is under Weights
  assert.deepStrictEqual(M.parseHash(`#/model/${A}/actions`), { view: "model", id: A, tab: "overview" });
  assert.deepStrictEqual(M.parseHash(`#/model/${A}/chat`), { view: "model", id: A, tab: "chat" });
  assert.strictEqual(M.modelHash(A, "chat"), `#/model/${A}/chat`);
});

test("the tab registers its loader and keeps the session id out of the module's exports", () => {
  assert.strictEqual(typeof M.tabLoaders.chat, "function");
  C.resetState();
  assert.strictEqual(C.state.session, null);
  assert.ok(!("session" in C) && !("token" in C));
});
