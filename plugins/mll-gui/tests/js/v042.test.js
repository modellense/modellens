// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.4.2 (2, 3, 5): group toggles during a search, the newest closed
// keys kept, aria-setsize/posinset in one pass, the theme back to Auto, stale tab replies dropped, evTable results.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const { M, h } = require("./load.js");
const A = M.advanced;

const hex = (i) => i.toString(16).padStart(12, "0");
const m = (i, kind, location, extra) => Object.assign({ model_id: hex(i), kind, family: "f", name: "m" + i, location,
  updated_at: "2026-11-21T00:00:00+00:00", parent_model_id: null, parent_missing: false }, extra || {});

function store(init) {
  const data = new Map(Object.entries(init || {}));
  return { data, getItem: (k) => (data.has(k) ? data.get(k) : null), setItem: (k, v) => data.set(k, String(v)) };
}
const stored = (s) => JSON.parse(s.getItem(M.CLOSED_KEY) || "[]");

// ----------------------------------------------------------------: G1 + G2
test("G1: toggles and Collapse all during a search leave the stored state; clearing the search shows it again", () => {
  const s = store({ [M.CLOSED_KEY]: JSON.stringify(["e:api.example.com/v1"]) });
  const models = [m(1, "endpoint", "https://api.example.com/v1"), m(2, "endpoint", "http://127.0.0.1:8080/v1"),
                  m(3, "file", "/data/a/x.gguf")];
  const t = { closed: M.loadClosed(s), view: null };
  const rows = (q) => { M.treeSearch(t, Boolean(q)); return M.catalogueRows(models, { closed: t.closed, viewClosed: t.view, searching: Boolean(q) }); };
  const open = (rs, key) => rs.find((r) => r.key === key).open;
  assert.strictEqual(open(rows(""), "e:api.example.com/v1"), false);
  assert.strictEqual(open(rows("1"), "e:api.example.com/v1"), true);            // a search opens every group
  M.treeToggle(t, "e:http://127.0.0.1:8080/v1", false, s);
  assert.strictEqual(open(rows("1"), "e:http://127.0.0.1:8080/v1"), false);     // the search's view changed
  M.treeSetAll(t, false, M.allGroupKeys(models, {}), s);
  assert.ok(rows("1").filter((r) => r.type === "group").every((r) => !r.open));
  M.treeSetAll(t, true, [], s);
  assert.deepStrictEqual(stored(s), ["e:api.example.com/v1"]);                   // storage untouched throughout
  assert.deepStrictEqual(Array.from(t.closed), ["e:api.example.com/v1"]);
  const after = rows("");                                                        // search cleared: the stored state
  assert.strictEqual(open(after, "e:api.example.com/v1"), false);
  assert.strictEqual(open(after, "e:http://127.0.0.1:8080/v1"), true);
  assert.strictEqual(t.view, null);
  assert.strictEqual(open(rows("x"), "e:http://127.0.0.1:8080/v1"), true);       // a new search starts all open
  M.treeSearch(t, false);
  M.treeToggle(t, "e:http://127.0.0.1:8080/v1", false, s);                       // outside a search: stored
  assert.deepStrictEqual(stored(s), ["e:api.example.com/v1", "e:http://127.0.0.1:8080/v1"]);
});

test("G2: the newest MAX_CLOSED keys are kept; re-closing moves a key to the end; a long stored list loads its tail", () => {
  assert.strictEqual(M.MAX_CLOSED, 500);
  const s = store();
  const t = { closed: new Set(), view: null };
  for (let i = 0; i <= 500; i++) M.treeToggle(t, "k" + i, false, s);           // 501 keys closed
  let got = stored(s);
  assert.strictEqual(got.length, 500);
  assert.strictEqual(got[0], "k1");
  assert.strictEqual(got[499], "k500");
  M.treeToggle(t, "k1", false, s);                                               // re-closed: now the newest
  got = stored(s);
  assert.strictEqual(got[499], "k1");
  assert.strictEqual(got[0], "k2");
  const long = store({ [M.CLOSED_KEY]: JSON.stringify(Array.from({ length: 600 }, (_, i) => "s" + i)) });
  const loaded = Array.from(M.loadClosed(long));
  assert.strictEqual(loaded.length, 500);
  assert.strictEqual(loaded[0], "s100");
  assert.strictEqual(loaded[499], "s599");
  M.saveClosed(null, new Set(["x"]));                                           // no storage: no throw
});

// ----------------------------------------------------------------: G3
function checkPositions(rows) {
  // the reference rule, quadratic on purpose (small trees only): siblings = same depth, same nearest shallower row
  const parent = (i) => { for (let j = i - 1; j >= 0; j--) if (rows[j].depth < rows[i].depth) return j; return -1; };
  const ps = rows.map((_, i) => parent(i));
  rows.forEach((r, i) => {
    const sibs = rows.map((x, j) => j).filter((j) => rows[j].depth === r.depth && ps[j] === ps[i]);
    assert.strictEqual(r.setsize, sibs.length, "setsize of row " + i);
    assert.strictEqual(r.posinset, sibs.indexOf(i) + 1, "posinset of row " + i);
  });
}

test("G3: every row's aria-setsize/posinset matches its siblings (3 groups × nested lineage), rendered on both kinds", () => {
  const models = [];
  let n = 1;
  for (const host of ["https://a.example/v1", "https://b.example/v1", "https://c.example/v1"]) {
    const root = m(n++, "endpoint", host);
    const kid = m(n++, "endpoint", host, { parent_model_id: root.model_id });
    const grand = m(n++, "endpoint", host, { parent_model_id: kid.model_id });
    const kid2 = m(n++, "endpoint", host, { parent_model_id: root.model_id });
    models.push(root, kid, grand, kid2, m(n++, "endpoint", host));
  }
  models.push(m(n++, "file", "/data/x/a.gguf"), m(n++, "file", "/data/x/y/b.gguf"), m(n++, "file", "/data/z/c.gguf"));
  for (const opts of [{}, { group: false }, { lineage: false }]) {
    const rows = M.catalogueRows(models, opts);
    checkPositions(rows);
  }
  const rows = M.catalogueRows(models, {});
  const g = rows.find((r) => r.type === "group" && r.depth === 1);
  const gr = M.renderGroupRow(h, g, {});
  assert.strictEqual(gr.props["aria-setsize"], String(g.setsize));
  assert.strictEqual(gr.props["aria-posinset"], String(g.posinset));
  const mr = rows.find((r) => r.model);
  const r = M.renderCatalogueRow(h, mr, {});
  assert.strictEqual(r.props["aria-setsize"], String(mr.setsize));
  assert.strictEqual(r.props["aria-posinset"], String(mr.posinset));
});

test("G3: a 5 000-deep folder chain builds in linear time (counts and positions in one pass each)", () => {
  const models = [];
  let path = "";
  for (let i = 0; i < 5000; i++) { path += "/d"; models.push(m(i + 1, "file", path + "/m.gguf")); }
  const t0 = Date.now();
  const rows = M.catalogueRows(models, {});
  const ms = Date.now() - t0;
  assert.strictEqual(rows.length, 1 + 5000 * 2);
  const groups = rows.filter((r) => r.type === "group");
  assert.strictEqual(groups[0].count, 5000);                                    // Files
  assert.strictEqual(groups[1].count, 5000);                                    // the chain's top folder
  assert.strictEqual(groups[groups.length - 1].count, 1);
  // each folder holds one model and one sub-folder: two siblings per level, one at the top and the deepest level
  assert.strictEqual(rows[0].setsize, 1);                                      // Files
  assert.strictEqual(rows[1].setsize, 1);                                      // the only top folder
  assert.ok(rows.slice(2, -1).every((r) => r.setsize === 2));
  assert.strictEqual(rows[rows.length - 1].setsize, 1);
  assert.ok(ms < 5000, "took " + ms + " ms");
  checkPositions(M.catalogueRows(models.slice(0, 60), {}));                    // the reference rule on a shorter chain
});

// ----------------------------------------------------------------: G4
test("G4: toggling to the system's own theme removes the choice (Auto); away from it stores light/dark", () => {
  // system dark
  assert.strictEqual(M.toggledTheme("auto", true), "light");
  assert.strictEqual(M.toggledTheme("light", true), "auto");
  assert.strictEqual(M.toggledTheme("dark", true), "light");
  // system light, mirrored
  assert.strictEqual(M.toggledTheme("auto", false), "dark");
  assert.strictEqual(M.toggledTheme("dark", false), "auto");
  assert.strictEqual(M.toggledTheme("light", false), "dark");
  const calls = [];
  const s = { getItem: () => null, setItem: (k, v) => calls.push(["set", k, v]), removeItem: (k) => calls.push(["remove", k]) };
  let cur = "auto";
  cur = M.toggledTheme(cur, true); M.writeTheme(s, cur);
  cur = M.toggledTheme(cur, true); M.writeTheme(s, cur);
  assert.deepStrictEqual(calls, [["set", M.THEME_KEY, "light"], ["remove", M.THEME_KEY]]);
});

// ----------------------------------------------------------------: G6, G7
test("G6: j during a pending tab load selects the next model once; the stale reply is dropped", async () => {
  const rows = [0, 1, 2].map((i) => ({ model: m(i + 1, "file", "/x/" + i) }));
  const guard = M.latestOnly();
  const st = { cursor: 0, painted: [] };
  const pending = [];
  function open(id) {                                   // openModel's shape: start, await the reply, paint if newest
    const current = guard();
    return new Promise((resolve) => pending.push({ id, resolve })).then((reply) => { if (current()) st.painted.push(reply); });
  }
  function j() { st.cursor = M.stepCursor(rows, st.cursor, 1); return open(rows[st.cursor].model.model_id); }
  const a = j();                                        // → model 2, its reply still pending
  const b = j();                                        // → model 3 (once: from the cursor, not the stale selection)
  assert.strictEqual(st.cursor, 2);
  pending[1].resolve(pending[1].id);
  pending[0].resolve(pending[0].id);                    // the old tab answers late
  await Promise.all([a, b]);
  assert.deepStrictEqual(st.painted, [hex(3)]);
});

function find(node, pred, out) {
  out = out || [];
  if (node && typeof node === "object") {
    if (pred(node)) out.push(node);
    for (const k of node.kids || []) find(k, pred, out);
  }
  return out;
}

test("G7: the keyless result and the removal dry run render through evTable with long cells", () => {
  const k = A.keylessTable(h, { ok: true, profile_id: "aaaaaaaaaaa1", location: "https://h.example/v1", auth: "public listing",
                                listing_public: true, model_listed: null, signatures: ["s1"], known: null,
                                listing: { "deployment.context": 8192 } });
  assert.strictEqual(k.tag, "div");
  assert.strictEqual(k.props.class, "tscroll");
  assert.strictEqual(k.kids[0].tag, "table");
  assert.strictEqual(k.kids[0].props.class, "ev");
  assert.ok(find(k, (n) => n.tag === "td" && n.props.class === "long").length >= 8);
  const r = A.removeTable(h, [{ id: "aaaaaaaaaaa1", kind: "file", family: null, name: "n", location: "/m/x", history: 2,
                                evals: 0, jobs: 1 }]);
  assert.strictEqual(r.props.class, "tscroll");
  assert.strictEqual(r.kids[0].props.class, "ev");
  const tds = find(r, (n) => n.tag === "td");
  assert.strictEqual(tds.length, 10);                                             // 0.17.0: + corrections (review M5c); 0.18.3: + fields
  assert.strictEqual(find(r, (n) => n.tag === "td" && n.props.class === "long").length, 2);
  assert.strictEqual(tds[2].props.text, "");                                      // null family: empty, not "null"
});
