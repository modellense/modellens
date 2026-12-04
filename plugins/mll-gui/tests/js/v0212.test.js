// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.21.2 (core 0.48.0 D8, review m11): files and spoken replies only for OpenAI/Anthropic-style endpoints.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const path = require("path");
const { STATIC } = require("./load.js");
const chat = require(path.join(STATIC, "tab_chat.js"));

test("m11: media only for openai, anthropic or no stored style", () => {
  for (const s of [null, undefined, "", "openai", "anthropic"]) assert.strictEqual(chat.mediaStyle(s), true, String(s));
  for (const s of ["responses", "gemini", "ollama", "tgi", "llamacpp", "other"]) assert.strictEqual(chat.mediaStyle(s), false, s);
});
