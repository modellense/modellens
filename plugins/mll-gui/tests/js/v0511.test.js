// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.51.1: the changing line under the splash's wordmark.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const path = require("path");
const { M, STATIC } = require("./load.js");
const S = M.splash;

const node = () => ({ textContent: "", className: "", kids: [], append(...k) { this.kids.push(...k); } });
const doc = { createElement: node };

test("every line is short plain text, unique, and a quotation names its author and source", () => {
  assert.ok(S.LINES.length >= 10);
  assert.strictEqual(new Set(S.LINES.map((l) => l[0])).size, S.LINES.length);
  for (const l of S.LINES) {
    assert.ok(l.length === 1 || l.length === 3, l[0]);
    assert.ok(l.every((x) => typeof x === "string" && x.trim() === x && x.length > 0), l[0]);
    assert.ok(l[0].replace("… ", "").split(" ").length <= 12, l[0]);
    assert.doesNotMatch(l.join(" "), /winamp|[<>\u0000-\u001f]/i);
  }
});

test("each round shows every line once, and no line twice in a row across rounds", () => {
  for (const rand of [Math.random, () => 0, () => 0.999999]) {
    let prev = null;
    for (let n = 0; n < 4; n++) {                                    // each pass starts at a round's first line
      const seen = new Set();
      for (let i = 0; i < S.LINES.length; i++) {
        const l = S.nextLine(rand);
        assert.notStrictEqual(l, prev);
        seen.add(l); prev = l;
      }
      assert.strictEqual(seen.size, S.LINES.length);
    }
  }
});

test("a quotation is painted in quotation marks with its author; an own line replaces the text alone", () => {
  const q = node(), own = node();
  S.paintLine(doc, q, ["Look.", "A. Author", "Book, 1900"]);
  assert.strictEqual(q.textContent, "“Look.”");
  assert.deepStrictEqual(q.kids.map((k) => [k.className, k.textContent]), [["by", "A. Author"]]);
  S.paintLine(doc, own, ["just text"]);
  assert.strictEqual(own.textContent, "just text");
  assert.strictEqual(own.kids.length, 0);
});

test("the page carries the element the script paints, with the default line for a failed script", () => {
  const html = fs.readFileSync(path.join(STATIC, "index.html"), "utf8");
  assert.ok(html.includes('<p class="tagline" id="splash-tagline">' + S.LINES[0][0] + "</p>"));
});
