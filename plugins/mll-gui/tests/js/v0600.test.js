// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
"use strict";
// core 0.60.0: Saved endpoints → Save to endpoints.yaml (a name field and Save per row, Save all)
const test = require("node:test");
const assert = require("node:assert");
const path = require("path");
const { M, h, STATIC } = require("./load.js");
require(path.join(STATIC, "endpoints.js"));


const sv = (tag, props, ...kids) => ({ tag, props: props || {}, kids: kids.flat().filter(Boolean), svg: true });
function find(node, pred, out = []) {
  if (!node || typeof node !== "object") return out;
  if (pred(node)) out.push(node);
  for (const k of node.kids || []) find(k, pred, out);
  return out;
}
function texts(node, out = []) {
  if (typeof node === "string") { out.push(node); return out; }
  if (!node || typeof node !== "object") return out;
  if (node.props && node.props.text !== undefined) out.push(String(node.props.text));
  for (const k of node.kids || []) texts(k, out);
  return out;
}
const read = (f) => fs.readFileSync(path.join(STATIC, f), "utf8");
const ANON = "Anonymous: works with no credentials at all: no API key, and no OAuth, Bearer token or other authorization header";
const A = "aaaaaaaaaaaa", B = "bbbbbbbbbbbb", C = "cccccccccccc";

const OK = { location: "https://mine/v1", location_key: "https://mine/v1", saved: 2,
             suggest: { name: "mine", api_style: "openai", auth: "bearer", problem: null } };
const BAD = { location: "https://bad/v1", location_key: "https://bad/v1", saved: 1,
              suggest: { name: null, api_style: "openai", auth: "bearer", problem: "base_url must be https" } };

test("a row with a suggestion gets a name field and Save; a refused one says why; Save all only when one can save", () => {
  const node = M.renderSavedEndpoints(h, [OK, BAD]);
  const inputs = find(node, (n) => n.tag === "input");
  assert.deepStrictEqual(inputs.map((n) => n.props.value), ["mine"]);
  assert.strictEqual(find(node, (n) => n.props["data-act"] === "save-ep").length, 1);
  assert.strictEqual(find(node, (n) => n.props["data-act"] === "save-all-ep").length, 1);
  assert.ok(texts(node).includes("base_url must be https"));
  const none = M.renderSavedEndpoints(h, [BAD, { location: "x", location_key: "x", saved: 1 }]);
  assert.strictEqual(find(none, (n) => n.props["data-act"] === "save-all-ep").length, 0);
});

test("the save values: the typed name trimmed, the stored style and auth header, the row's URL; never a key", () => {
  assert.strictEqual(M.canSaveEndpoint(OK), true);
  assert.strictEqual(M.canSaveEndpoint(BAD), false);
  assert.strictEqual(M.canSaveEndpoint({ location: "x" }), false);
  assert.deepStrictEqual(M.saveEndpointValues(OK, "  my-name "), { name: "my-name", url: "https://mine/v1", style: "openai", auth: "bearer" });
});

// Free and Watchlist show the stored rows on every visit; data over a day old gets a notice that asks
require(path.join(STATIC, "stepbutton.js"));
const fs = require("fs");

test("staleText: null under a day; days and the time over it; never updated without a time", () => {
  const now = Date.parse("2026-12-11T03:00:00Z");
  assert.strictEqual(M.staleText("2026-12-10T12:00:00Z", now), null);
  assert.strictEqual(M.staleText("2026-12-08T02:00:00Z", now), "The free listings are 3 days old (last update 2026-12-08 02:00 UTC).");
  assert.strictEqual(M.staleText("2026-12-10T02:00:00Z", now), "The free listings are 1 day old (last update 2026-12-10 02:00 UTC).");
  assert.strictEqual(M.staleText(null, now), "The free listings were never updated here.");
  assert.ok(/keyless GETs/.test(M.STALE_SENDS) && !/plans first/.test(M.STALE_SENDS));
});

test("the notice never starts an update by itself: Update is the Plan/Run button of free update; Not now hides it per view", () => {
  const src = fs.readFileSync(path.join(STATIC, "core.js"), "utf8");
  const body = src.slice(src.indexOf("function staleNotice"), src.indexOf("function ackId"));
  assert.ok(body.includes('stepButton.plan(row, { path: ["free", "update"]'));
  assert.ok(!/api\(\s*"POST"/.test(body) && !/setTimeout|setInterval/.test(body));
  M.staleHidden.add("free");
  assert.strictEqual(M.staleNotice(M, "free", null, () => {}), null);
  M.staleHidden.delete("free");
});

test("Free mounts with a peek, then a fresh local read; both views call staleNotice; neither runs free update itself", () => {
  const free = fs.readFileSync(path.join(STATIC, "free.js"), "utf8");
  assert.ok(free.includes("return load(true).then(() => (st.box && st.box.isConnected ? load(false) : undefined));"));
  for (const f of ["free.js", "watchlist.js"]) {
    const s = fs.readFileSync(path.join(STATIC, f), "utf8");
    assert.ok(s.includes("M.staleNotice(M, "), f);
    assert.ok(s.includes("M.slotStart(M, "), f);
  }
});

test("slotStart waits for a busy slot through the long poll (idle=1), then starts again", async () => {
  const calls = [];
  let busy = 2;
  const Mx = { api: async (m, u) => {
    calls.push(m + " " + u);
    if (m === "POST") return busy-- > 0 ? { status: 429, data: { busy: "inspect" } } : { status: 200, data: { state: "running" } };
    return { status: 200, data: { state: "none" } };
  } };
  const r = await M.slotStart(Mx, "watchlist", false, null, 8);
  assert.strictEqual(r.status, 200);
  assert.deepStrictEqual(calls.filter((c) => c.startsWith("GET")), ["GET /api/analysis/watchlist?wait=25&idle=1", "GET /api/analysis/watchlist?wait=25&idle=1"]);
});
