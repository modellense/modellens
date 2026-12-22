// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.28.1 (plan): the loading lens centred in the window and larger for whole views
// (`screen`), page wording kept as its label, and no plain-text whole-view/panel wait outside M.loading.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const path = require("path");
const { M, h, STATIC } = require("./load.js");

const read = (f) => fs.readFileSync(path.join(STATIC, f), "utf8");
const sv = (tag, props, ...kids) => ({ tag, props: props || {}, kids: kids.flat().filter(Boolean), svg: true });
function texts(node, out = []) {
  if (!node || typeof node !== "object") return out;
  if (node.props && node.props.text !== undefined) out.push(String(node.props.text));
  for (const k of node.kids || []) texts(k, out);
  return out;
}

// ---------------------------------------------------------------- AT1 the tree
test("AT1: screen adds the class; label replaces the text exactly; blank label = the default", () => {
  assert.strictEqual(M.loadingTree(h, sv, "x").props.class, "lens-load");
  assert.strictEqual(M.loadingTree(h, sv, "x", { screen: true }).props.class, "lens-load screen");
  assert.strictEqual(M.loadingTree(h, sv, "x", { screen: false }).props.class, "lens-load");
  assert.deepStrictEqual(texts(M.loadingTree(h, sv, "x", { label: "reading the known endpoints…" })), ["reading the known endpoints…"]);
  assert.deepStrictEqual(texts(M.loadingTree(h, sv, "x", { label: "  " })), ["Loading x…"]);
  assert.deepStrictEqual(texts(M.loadingTree(h, sv, "x", { label: 7 })), ["Loading x…"]);
  assert.deepStrictEqual(texts(M.loadingTree(h, sv, "the catalogue", null)), ["Loading the catalogue…"]);
  assert.strictEqual(M.loadingTree(h, sv, "x", { screen: true }).props.role, "status");
});

// ---------------------------------------------------------------- AT2 CSS
test("AT2: .lens-load.screen is fixed in the centre of the window on a plate, click-through, sized by clamp(); the small lens stays 40 px", () => {
  const css = read("app.css");
  const rule = (css.match(/\.lens-load\.screen\s*\{([^}]*)\}/) || [])[1] || "";
  assert.ok(/position:\s*fixed/.test(rule), "fixed");
  assert.ok(/top:\s*50%/.test(rule) && /left:\s*50%/.test(rule) && /translate:\s*-50% -50%/.test(rule), "centred on the window");
  assert.ok(/background:\s*var\(--bg\)/.test(rule), "its own plate (browser pass)");
  assert.ok(/pointer-events:\s*none/.test(rule), "click-through");
  assert.ok(/justify-content:\s*center/.test(rule) && /align-items:\s*center/.test(rule), "centred");
  assert.ok(/margin:\s*0/.test(rule), "no margin offset");
  const mark = (css.match(/\.lens-load\.screen \.lens-mark\s*\{([^}]*)\}/) || [])[1] || "";
  const m = mark.match(/width:\s*clamp\((\d+)px,\s*[\d.]+vmin,\s*(\d+)px\)/);
  assert.ok(m, "a clamp() width");
  assert.ok(Number(m[1]) >= 112 && Number(m[2]) <= 240 && Number(m[1]) < Number(m[2]));
  assert.ok(/height:\s*clamp\(/.test(mark));
  assert.ok(/\.lens-load \.lens-mark \{ width: 40px; height: 40px; \}/.test(css), "small lens unchanged");
  assert.ok(!/#work > \.lens-load|\.tabbox > \.lens-load \.lens-mark/.test(css), "the 0.28.0 placement rule is gone");
  assert.ok(/\.lens-load\s*\{[^}]*animation:[^;}]*\b150ms\b/.test(css), "the 150 ms delay applies to every lens");
});

// ---------------------------------------------------------------- AT3 whole-view call sites
test("AT3: every whole-view wait passes screen: true; index.html's placeholder is a screen lens", () => {
  const sites = { "workspace.js": 2, "advanced.js": 2, "compare.js": 1, "endpoints.js": 1, "free.js": 2, "watchlist.js": 2, "prompts.js": 1 };   // free/watchlist: mount + the running loop
  for (const [f, n] of Object.entries(sites)) {
    const calls = read(f).match(/M\.loading\([^;\n]*screen: true/g) || [];
    assert.ok(calls.length >= n, f + ": " + calls.length + " screen lens call(s), want " + n);
  }
  assert.ok(/<main id="work"[^>]*>\s*<div class="lens-load screen" role="status">/.test(read("index.html")));
  // panels stay small
  for (const f of ["map.js", "tab_overview.js"]) assert.ok(!/M\.loading\([^;\n]*screen: true/.test(read(f)), f + " keeps the small lens");
});

// ---------------------------------------------------------------- AT4 endpoints
test("AT4: Endpoints always shows the screen lens while reading; the message line never says it is reading", () => {
  const ep = read("endpoints.js");
  const load = ep.slice(ep.indexOf("async function loadOnce()"), ep.indexOf("async function showPane("));
  assert.ok(/M\.loading\(M\.\$\("ep-wait"\), "the known endpoints", \{ screen: true, label: "reading the known endpoints…" \}\)/.test(load));
  assert.ok(!/textContent = "reading the known endpoints…"/.test(load));
  assert.ok(!/st\.rows === null && M\.\$\("ep-out"\)/.test(load), "not only on the first load");
});

// ---------------------------------------------------------------- AT5 the guard
// a wait placeholder: a string literal starting with reading/loading/running, or ending in ": running…", ending in "…"
const WAIT = /^(reading|loading|running)\b.*…$|: running…$/i;
const ALLOWED = [
  { file: "map.js", text: "reading…", why: "one cell of the Map Info list (in-row; stays text)" },
  { file: "prompts.js", text: "reading ", why: "the Prompt sets editor status line under an open form, not a placeholder" },
];
test("AT5: no plain-text whole-view or panel wait outside M.loading (core.js and splash.js excepted)", () => {
  for (const f of fs.readdirSync(STATIC).filter((x) => x.endsWith(".js") && x !== "core.js" && x !== "splash.js")) {
    read(f).split("\n").forEach((line, i) => {
      const code = line.split("//")[0];
      for (const mm of code.matchAll(/"((?:[^"\\]|\\.)*)"/g)) {
        const s = mm[1];
        if (!WAIT.test(s) && !/^(reading|loading|running) $/i.test(s)) continue;   // whole text, or the start of a concatenation
        if (ALLOWED.some((a) => a.file === f && s === a.text)) continue;
        assert.ok(/M\.loading\(/.test(code) && /label:/.test(code), f + ":" + (i + 1) + " plain-text wait " + JSON.stringify(s) + " (use M.loading with label)");
      }
    });
  }
});

test("AT5: the guard catches a plain-text wait (self-check on samples)", () => {
  assert.ok(WAIT.test("reading the known endpoints…"));
  assert.ok(WAIT.test("watchlist: running…"));
  assert.ok(!WAIT.test("Dry run…") && !WAIT.test("Planning…") && !WAIT.test("Remove…"));
});

test("D3: the analysis panel and the endpoint pane use the small lens with their wording", () => {
  const ws = read("workspace.js"), ep = read("endpoints.js");
  assert.ok(/M\.loading\([^;\n]*label: kind \+ ": running…"/.test(ws));
  assert.ok(!/text: kind \+ ": running…"/.test(ws));
  assert.ok(/M\.loading\([^;\n]*label: "reading " \+ M\.show\(title, 200\) \+ "…"/.test(ep));
});

// ---------------------------------------------------------------- review M1 (source level; the browser pass runs the paths)
test("review M1: every exit of the Endpoints, Free and Watchlist reads clears the lens (cached list back, else removed)", () => {
  const ep = read("endpoints.js");
  // 0.42.0: Endpoints' lens has its own box above the sub-tab panels; one finally clears it on every exit and throw, once no
  // read is running
  const load = ep.slice(ep.indexOf("async function loadOnce()"), ep.indexOf("function paintAll()"));
  assert.ok(/st\.reading \+= 1;\s+try \{/.test(load) && /\} finally \{\s+st\.reading -= 1;\s+const w = M\.\$\("ep-wait"\);\s+if \(w && st\.reading <= 0\) M\.clear\(w\);/.test(load), "endpoints load()");
  for (const [f, cached, box] of [["free.js", "st.offers", "free-out"], ["watchlist.js", "st.doc", "wl-out"]]) {
    const js = read(f);
    const u = js.slice(js.indexOf("function unwait()"), js.indexOf("function unwait()") + 400);
    assert.ok(u.includes('M.$("' + box + '")') && u.includes("if (" + cached + ") paint(); else") && u.includes('querySelectorAll(".lens-load")'), f);
  }
  for (const f of ["free.js", "watchlist.js"]) assert.ok(/try \{ return await loadOnce\([a-z, ]+\); \} finally \{ unwait\(\); \}/.test(read(f)), f);
  const adv = read("advanced.js");
  assert.ok(/finally \{ page\.querySelectorAll\("\.lens-load"\)/.test(adv), "Status");
  assert.ok(/main\.querySelectorAll\("\.lens-load"\)\.forEach/.test(adv), "Commands");
  assert.ok(/finally \{ wait\.remove\(\); \}/.test(read("compare.js")), "Compare");
});

test("review m1: the console sits above the window-centred lens", () => {
  const css = read("app.css");
  assert.ok(/#console \{ position: relative; z-index: 2;/.test(css));
  assert.ok(/\.lens-load\.screen \{[^}]*z-index: 1;/.test(css));
});

test("review m1: a long poll draws the lens once (no blink each round); the analysis progress updates in place", () => {
  for (const [f, box] of [["free.js", "out"], ["watchlist.js", "out"]]) assert.ok(new RegExp("if \\(" + box + " && !" + box + "\\.querySelector\\(\"\\.lens-load\"\\)\\) (out\\.append\\()?M\\.loading\\(").test(read(f)), f);
  const ws = read("workspace.js");
  assert.ok(ws.includes('const pre = panel.querySelector("pre") || panel.appendChild(el("pre"));'));
  assert.strictEqual((ws.match(/label: kind \+ ": running…"/g) || []).length, 1, "one lens per analysis run");
});

test("browser pass: the Evidence tab draws nothing before its first page (its lens would be hidden by the tab rule)", () => {
  const ev = read("tab_evidence.js");
  const load = ev.slice(ev.indexOf("async function load(box, m)"));
  assert.ok(load.indexOf("box.append(holder, bad, more)") > load.indexOf("await page(200);"));
});

test("browser pass: the Map panel keeps its small lens while a tab's loader reads, removed in a finally", () => {
  const mp = read("map.js");
  const pt = mp.slice(mp.indexOf("async function paintTab("), mp.indexOf("function el0("));
  assert.ok(/finally \{ lens\.remove\(\); \}/.test(pt) && !/screen: true/.test(pt));
  assert.ok(/\.insp-body > \.lens-load:not\(:only-child\)/.test(read("app.css")));
});
