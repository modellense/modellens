// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.7.1 (plan mll-gui v0.7.1, lite): AT1 (B1 monograms), AT3 (B4 Copy on a list entry), AT4
// (B5 slot start in local time, B6 refused shell lines in the counts), AT6 (B8/B9 console sizing), AT7 (B10 the
// Advanced tree's expand/collapse-all).
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const { M } = require("./load.js");

// ---------------------------------------------------------------- AT1 (B1)
test("AT1: vowel-only names take the next letter; names with a consonant or digit keep 0.7.0's result", () => {
  for (const [name, want] of [["aeiou", "Ae"], ["a", "A"], ["Ai", "Ai"], ["  AE  ", "Ae"], ["é-o", "Eo"],
                              ["Llama", "Ll"], ["4o-mini", "4m"], ["claude", "Cl"], ["ÆON", "On"], ["oa1", "O1"]]) {
    assert.strictEqual(M.monogram(name), want, String(name));
  }
});

// ---------------------------------------------------------------- AT3 (B4)
const DOC = "/var/folders/xy/T/mll-gui-docs-abc";
test("AT3: Copy on a list entry puts --targets=targets.txt on the clipboard, never the server's path", async () => {
  const forms = [
    "mll probe --no-key --targets=" + DOC + "/targets-0123456789abcdef0123456789abcdef.txt",
    "mll probe '--targets=/tmp/with space/targets-00ff.txt' --parallel 2",
    "mll probe '--targets=/tmp/it'\"'\"'s/targets-1.txt'",             // shlex.join of a path with a quote
    "mll probe '--targets=/tmp/a b/'\"'\"'x'\"'\"'/targets-2.txt' --no-key",
  ];
  for (const cmdline of forms) {
    for (const kind of ["plan", "job"]) {               // the plan entry and the confirmed job entry
      M.resetConsole();
      const cs = M.consoleState();
      const e = M.addEntry(cs, { kind, title: "list", cmdline });
      M.selectEntry(cs, e.id);
      const written = [];
      const nav = { clipboard: { writeText: (t) => { written.push(t); return Promise.resolve(); } } };
      assert.strictEqual(await M.copyCommand(cs, nav), "list");
      assert.strictEqual(written.length, 1);
      assert.ok(written[0].includes("--targets=targets.txt"), written[0]);
      assert.ok(!/\/tmp|\/var|targets-[0-9a-f]/.test(written[0]), written[0]);
      assert.ok(!written[0].includes("'"), written[0]);
      assert.match(M.copyLabel(cs), /targets\.txt/);
      assert.strictEqual(M.copyLabel(cs), "Copied (save the list as targets.txt)");
    }
  }
  assert.strictEqual(M.copyText(forms[0]), "mll probe --no-key --targets=targets.txt");
  assert.strictEqual(M.copyText(forms[1]), "mll probe --targets=targets.txt --parallel 2");
});

test("AT3: other entries copy exactly as 0.7.0", async () => {
  for (const cmdline of ["mll probe http://127.0.0.1:9/v1 --model m", "mll drift --all", "mll show -- abcdef012345",
                         "mll probe 'http://h/v1?x=--targets=/a' --model m", "mll free list --all --json"]) {
    M.resetConsole();
    const cs = M.consoleState();
    const e = M.addEntry(cs, { kind: "plan", title: "x", cmdline });
    M.selectEntry(cs, e.id);
    const written = [];
    assert.strictEqual(await M.copyCommand(cs, { clipboard: { writeText: (t) => { written.push(t); return Promise.resolve(); } } }), "ok");
    assert.deepStrictEqual(written, [cmdline]);
    assert.strictEqual(M.copyLabel(cs), "Copied");
  }
});

// ---------------------------------------------------------------- AT4 (B5, B6)
function hhmmss(d) { return [d.getHours(), d.getMinutes(), d.getSeconds()].map((n) => String(n).padStart(2, "0")).join(":"); }
function texts(n, out = []) {
  if (!n || typeof n !== "object") { if (typeof n === "string") out.push(n); return out; }
  if (n.props && n.props.text !== undefined) out.push(String(n.props.text));
  for (const k of n.kids || []) texts(k, out);
  return out;
}
const { h } = require("./load.js");

test("AT4: the run slot's start shows as local HH:MM:SS (isoformat with microseconds and offset, and a Z form)", () => {
  for (const [started, utc] of [["2026-11-28T10:00:00.123456+00:00", Date.UTC(2026, 10, 28, 10, 0, 0, 123)],
                                ["2026-11-28T10:00:00Z", Date.UTC(2026, 10, 28, 10, 0, 0)],
                                ["2026-11-28T21:30:05.5+11:00", Date.UTC(2026, 10, 28, 10, 30, 5, 500)]]) {
    const want = hhmmss(new Date(utc));
    const t = texts(M.renderStatus(h, { run: { path: ["probe"], state: "running", started }, analysis: null })).join("");
    assert.ok(t.includes("(since " + want + ")"), t + " / " + want);
    assert.ok(!t.includes("2026-11-28"), t);
  }
  assert.strictEqual(M.slotTime("2026-11-28T10:00:00.123456+00:00"), hhmmss(new Date(Date.UTC(2026, 10, 28, 10, 0, 0, 123))));
  // an unparsable value shows as received (escaped, cut)
  const bad = texts(M.renderStatus(h, { run: { path: ["probe"], state: "running", started: "soon‮" + "x".repeat(80) }, analysis: null })).join("");
  assert.ok(bad.includes("(since soon\\u202e"), bad);
  assert.ok(!bad.includes("x".repeat(60)), bad);
});

function run(H, method, path, body, status, data, ms) { return M.historyFromApi(H, method, path, body, { status, data }, ms || 10); }

test("AT4: refused shell lines count as (refused input), not as a command; rows and texts stay", () => {
  const H = M.newHistory();
  run(H, "POST", "/api/shell/parse", { line: "!ls" }, 400, { error: "`!` runs a shell command: not in the GUI", secret: false, kept: "!ls" });
  run(H, "POST", "/api/shell/parse", { line: "probe --bogus" }, 400, { error: "no such option: --bogus", secret: false, kept: "probe --bogus" });
  run(H, "POST", "/api/run", { path: ["probe"] }, 200, { job: "J1", cmdline: "mll probe http://127.0.0.1:9/v1 --model m" });
  assert.deepStrictEqual(M.historyCounts(H.rows).commands, { "(refused input)": 2, probe: 1 });
  assert.deepStrictEqual(H.rows.map((r) => [r.route, r.outcome, r.command]),
    [["run", "running", "mll probe http://127.0.0.1:9/v1 --model m"], ["shell", "refused", "shell: probe --bogus"], ["shell", "refused", "shell: !ls"]]);
  run(H, "POST", "/api/shell/parse", { line: "x" }, 400, { error: "secret", secret: true, kept: null });
  assert.strictEqual(H.rows[0].command, "<refused: secret>");
  assert.deepStrictEqual(M.historyCounts(H.rows).commands, { "(refused input)": 3, probe: 1 });
  // a refusal on another route still counts under its command
  run(H, "POST", "/api/run", { path: ["show"] }, 403, { error: "not offered" });
  assert.strictEqual(M.historyCounts(H.rows).commands.show, 1);
});

// ---------------------------------------------------------------- AT6 (B8, B9)
function store(init) {
  const m = Object.assign({}, init || {});
  return { getItem: (k) => (k in m ? m[k] : null), setItem: (k, v) => { m[k] = String(v); }, m };
}
function fakeRoot() {
  const ls = [];
  return { ls, addEventListener(t, f) { ls.push([t, f]); },
           removeEventListener(t, f) { const i = ls.findIndex(([a, b]) => a === t && b === f); if (i >= 0) ls.splice(i, 1); },
           resizes() { return ls.filter(([t]) => t === "resize").length; } };
}

test("AT6: the first open over the cap: the whole panel (body + chrome) fits the cap at once", () => {
  const root = fakeRoot();
  let open = false, vh = 600;
  const applied = [];
  const z = M.consoleSizer({ root, storage: store({ [M.CONSOLE_HEIGHT_KEY]: "900" }), vh: () => vh, header: () => 60,
                             chrome: () => (open ? 44 : 0), apply: (px) => applied.push(px) });
  z.init();                                          // the console starts closed: chrome() reads 0
  open = true;
  z.open();
  const body = applied[applied.length - 1];
  assert.ok(body + 44 <= 340, String(body));
  assert.strictEqual(body, 296);
  // a window resized while closed: the stored height is read again on open
  z.close(); open = false;
  vh = 1000;
  open = true; z.open();
  assert.strictEqual(applied[applied.length - 1], 740 - 44);
  assert.strictEqual(store().getItem(M.CONSOLE_HEIGHT_KEY), null);
});

test("AT6: the resize listener exists only while the console is open", () => {
  const root = fakeRoot();
  let vh = 600;
  const applied = [];
  const st = store({ [M.CONSOLE_HEIGHT_KEY]: "900" });
  const z = M.consoleSizer({ root, storage: st, vh: () => vh, header: () => 60, chrome: () => 40, apply: (px) => applied.push(px) });
  z.init();
  assert.strictEqual(root.resizes(), 0);
  z.open();
  assert.strictEqual(root.resizes(), 1);
  z.open();                                          // opening twice adds no second listener
  assert.strictEqual(root.resizes(), 1);
  vh = 500;
  root.ls.find(([t]) => t === "resize")[1]();        // same clamp as 0.6.0: min(400, 500 − 60 − 200) = 240
  assert.strictEqual(applied[applied.length - 1], 240 - 40);
  assert.strictEqual(st.m[M.CONSOLE_HEIGHT_KEY], "900");    // a resize never rewrites the stored height
  z.close();
  assert.strictEqual(root.resizes(), 0);
  z.close();
  assert.strictEqual(root.resizes(), 0);
});

// ---------------------------------------------------------------- AT7 (B10) expand/collapse-all
function fakeNode(tag) {
  return { tag, kids: [], attrs: {}, style: {}, className: "", textContent: "",
           get firstChild() { return this.kids[0] || null; },
           append(...k) { for (const x of k) this.kids.push(x); }, removeChild(k) { this.kids.splice(this.kids.indexOf(k), 1); },
           setAttribute(k, v) { this.attrs[k] = v; }, removeAttribute(k) { delete this.attrs[k]; },
           getAttribute(k) { return k in this.attrs ? this.attrs[k] : null }, addEventListener() {} };
}

test("AT7: expand/collapse-all opens then closes every fold of a fixture tree and updates mll-gui.advanced.closed", () => {
  const ul = fakeNode("ul");
  const doc = { getElementById: (id) => (id === "nav-tree" ? ul : null), createElement: fakeNode,
                createTextNode: (t) => ({ text: t }) };
  const ls = store();
  const saved = { document: globalThis.document, localStorage: globalThis.localStorage };
  globalThis.document = doc;
  globalThis.localStorage = ls;
  try {
    const st = M.advanced.navState();
    st.tree = [
      { group: "Core", commands: [{ label: "free list" }, { label: "free show" }, { label: "probe" }, { label: "provider list" }, { label: "provider show" }] },
      { group: "mll-cost 0.1.2", commands: [{ label: "cost init" }, { label: "cost prices" }, { label: "cost" }] },
    ];
    st.navClosed = null; st.form = null; st.navCursor = -1;
    const keys = (r) => r.attrs["data-key"];
    M.advanced.navSetAll(true);
    const openRows = ul.kids;
    assert.deepStrictEqual(openRows.map(keys), ["s:Core", "f:Core/free", "c:Core/free list", "c:Core/free show", "c:Core/probe",
      "f:Core/provider", "c:Core/provider list", "c:Core/provider show", "s:mll-cost", "f:mll-cost/cost", "c:mll-cost/cost init",
      "c:mll-cost/cost prices", "c:mll-cost/cost"]);
    assert.ok(openRows.filter((r) => r.attrs["aria-expanded"] !== undefined).every((r) => r.attrs["aria-expanded"] === "true"));
    assert.deepStrictEqual(JSON.parse(ls.m[M.advanced.NAV_CLOSED_KEY]), []);
    M.advanced.navSetAll(false);
    assert.deepStrictEqual(ul.kids.map(keys), ["s:Core", "s:mll-cost"]);
    assert.ok(ul.kids.every((r) => r.attrs["aria-expanded"] === "false"));
    assert.deepStrictEqual(JSON.parse(ls.m[M.advanced.NAV_CLOSED_KEY]).sort(),
                           ["f:Core/free", "f:Core/provider", "f:mll-cost/cost", "s:Core", "s:mll-cost"]);
  } finally {
    if (saved.document === undefined) delete globalThis.document; else globalThis.document = saved.document;
    if (saved.localStorage === undefined) delete globalThis.localStorage; else globalThis.localStorage = saved.localStorage;
  }
});
