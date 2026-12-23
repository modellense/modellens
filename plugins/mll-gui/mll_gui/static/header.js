// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.23.0 (plan): the "local only" badge (#key-set: a dot for
// whether MODELLENS_API_KEY is set, words for screen readers, a link to #/status). It is filled from the one /api/start reply
// the page asks for (`startShared`: the splash's shared promise when splash.js is loaded, else one in-flight call of its own;
// never two concurrent calls, review M1). No timers, no HTML parsing. 0.53.0: the Options menu became Settings (settings.js).
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};

  // ---------------------------------------------------------------- badge (DOM-free)
  function badgeState(r) {
    const ok = r && typeof r === "object" && r.status === 200 && r.data && typeof r.data.key_set === "boolean";
    if (!ok) return { dot: "hollow", sr: "key status unknown", known: false };
    return r.data.key_set ? { dot: "filled", sr: "API key set", known: true } : { dot: "hollow", sr: "API key not set", known: true };
  }

  // ---------------------------------------------------------------- one /api/start call
  // env = M (tests pass their own): splash.js's startInflight joins or starts the one shared call (and keeps the reply
  // for a replay's boot lines); without splash.js (--no-splash) an in-flight promise of our own, cleared when settled.
  // Resolves to api()'s {status, data}; never rejects.
  let own = null;
  function startShared(env) {
    const e = env || M;
    if (typeof e.startInflight === "function") return e.startInflight();
    if (own) return own;
    const p = Promise.resolve()
      .then(() => (typeof e.api === "function" ? e.api("GET", "/api/start") : null))
      .then((r) => (r && typeof r === "object" && typeof r.status === "number" ? r : { status: 0, data: { error: "no reply" } }),
            () => ({ status: 0, data: { error: "the GUI server is not answering" } }))
      .then((r) => { if (own === p) own = null; return r; });
    own = p;
    return p;
  }
  function resetShared() { own = null; }

  const BADGE_TITLE = "single-user machine only (O3): see Status";

  // ---------------------------------------------------------------- page (browser only)
  function paintBadge(r, doc) {
    const d = doc || (typeof document !== "undefined" ? document : null);
    if (!d) return;
    const s = badgeState(r);
    const dot = d.getElementById("key-dot"), sr = d.getElementById("key-sr"), a = d.getElementById("key-set");
    if (dot) { dot.classList.toggle("filled", s.dot === "filled"); dot.classList.toggle("hollow", s.dot !== "filled"); }
    if (sr) sr.textContent = " · " + s.sr;
    if (a) a.setAttribute("title", BADGE_TITLE + " · " + s.sr);
  }

  function init(doc) {
    const d = doc || document;
    startShared(M).then((r) => {
      paintBadge(r, d);
      if (r && r.status === 200 && M.runButton) M.runButton.learnDefault(r.data);   // 0.26.0 (review m6)
    }, () => {});
  }

  const out = { badgeState, startShared, resetShared, paintBadge, init, BADGE_TITLE };
  M.header = out;
  if (typeof module !== "undefined") module.exports = out;
})(typeof window !== "undefined" ? window : globalThis);
