// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.42.0: short intro lines, one sub-tab strip for Discover → Endpoints and Free, the
// routes and links of the Endpoints sections. DOM-free parts; the view itself is covered by the browser check.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const path = require("path");
globalThis.location = globalThis.location || { hash: "" };
const { M, h, STATIC } = require("./load.js");
require(path.join(STATIC, "endpoints.js"));
const read = (f) => fs.readFileSync(path.join(STATIC, f), "utf8");
const textOf = (n) => (n && typeof n === "object" ? (n.props.text || "") + (n.kids || []).map(textOf).join("") : typeof n === "string" ? n : "");
// a fake builder whose nodes can be updated in place
function live(tag, props, ...kids) {
  const n = h(tag, Object.assign({}, props), ...kids);
  n.setAttribute = (k, v) => { n.props[k] = String(v); };
  n.focus = () => { n.focused = true; };
  Object.defineProperty(n, "textContent", { set(v) { n.props.text = v; }, get() { return n.props.text; } });
  return n;
}

// 0.43.0: the intro lines moved behind the "?" beside each heading; AT1 is in v0430.test.js

test("AT3 the Endpoints sections are routes and allowed links; nothing else is", () => {
  assert.deepStrictEqual(M.parseHash("#/discover/endpoints"), { view: "discover", tab: "endpoints" });
  for (const s of ["list", "stats", "saved"]) {
    assert.deepStrictEqual(M.parseHash("#/discover/endpoints/" + s), { view: "discover", tab: "endpoints", sub: s });
    assert.ok(M.okHref("#/discover/endpoints/" + s), s);
  }
  for (const bad of ["#/discover/endpoints/nope", "#/discover/watchlist/saved", "#/discover/free/saved", "#/discover/endpoints/anonymous"]) {
    assert.strictEqual(M.parseHash(bad).view, "error", bad);
    assert.ok(!M.okHref(bad), bad);
  }
  assert.strictEqual(M.epHash("stats"), "#/discover/endpoints/stats");
  assert.strictEqual(M.epHash("list"), "#/discover/endpoints");
  assert.strictEqual(M.epHash("x"), "#/discover/endpoints");
});

test("AT4 nextTab: arrows wrap, Home and End jump, other keys nothing", () => {
  const ids = ["a", "b", "c"];
  assert.strictEqual(M.nextTab(ids, "c", "ArrowRight"), "a");
  assert.strictEqual(M.nextTab(ids, "a", "ArrowLeft"), "c");
  assert.strictEqual(M.nextTab(ids, "b", "Home"), "a");
  assert.strictEqual(M.nextTab(ids, "b", "End"), "c");
  assert.strictEqual(M.nextTab(ids, "b", "x"), null);
  assert.strictEqual(M.nextTab(ids, "zz", "ArrowRight"), null);
});

test("AT4 subTabs: a tablist with one tab stop, updated in place, keys move and focus", () => {
  const picked = [];
  const s = M.subTabs(live, { id: "t", label: "Parts", current: "a", onPick: (id) => picked.push(id),
                              tabs: [{ id: "a", label: "A", controls: "pa" }, { id: "b", label: "B", controls: "pb" }] });
  const btns = s.node.kids.slice();
  assert.strictEqual(s.node.props.role, "tablist");
  assert.strictEqual(s.node.props["aria-label"], "Parts");
  assert.deepStrictEqual(btns.map((b) => [b.props.role, b.props.id, b.props["aria-controls"], b.props["aria-selected"], b.props.tabindex]),
                         [["tab", "t-tab-a", "pa", "true", "0"], ["tab", "t-tab-b", "pb", "false", "-1"]]);
  s.update({ current: "b", labels: { a: "A (3)" } });
  assert.deepStrictEqual(s.node.kids, btns, "the same buttons");
  assert.deepStrictEqual(btns.map((b) => [b.props.text, b.props["aria-selected"], b.props.tabindex]), [["A (3)", "false", "-1"], ["B", "true", "0"]]);
  btns[0].props.onclick();
  let stopped = 0;
  s.node.props.onkeydown({ key: "ArrowRight", preventDefault: () => { stopped += 1; } });   // from b: wraps to a
  s.node.props.onkeydown({ key: "q", preventDefault: () => { stopped += 1; } });
  assert.deepStrictEqual(picked, ["a", "a"]);
  assert.strictEqual(stopped, 1);
  assert.ok(btns[0].focused);
});

test("AT4 Endpoints and Free build their strip with subTabs in the same sticky bar; no jump bar left", () => {
  for (const f of ["endpoints.js", "free.js"]) {
    assert.match(read(f), /M\.subTabs\(el, /, f);
    assert.match(read(f), /class: "sub-nav"/, f);
    assert.match(read(f), /M\.scrollUnder\(/, f);
  }
  assert.doesNotMatch(read("endpoints.js"), /Go to:|ep-navbar|jumpTo|Show as table lists/);
  assert.match(read("app.css"), /\.sub-nav \{ position: sticky;/);
});

test("AT5 labels: counts only after a read", () => {
  assert.deepStrictEqual(M.epSubLabels(null), { list: "All endpoints", stats: "Statistics and map", saved: "Saved endpoints" });
  assert.deepStrictEqual(M.epSubLabels({ total: 10, shown: 4, saved: 2 }),
                         { list: "All endpoints (4 of 10)", stats: "Statistics and map", saved: "Saved endpoints (2)" });
  assert.strictEqual(M.epSubLabels({ total: 10, shown: 10, saved: 0 }).list, "All endpoints (10)");
  assert.match(read("endpoints.js"), /href: epHash\("saved"\)/);
});
