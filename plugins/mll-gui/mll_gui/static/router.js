// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.2.0: deep links (#/model/<id>/<tab>, #/compare/<a>/<b>, #/advanced[/<command path>], 0.4.0 #/free) and
// tab numbers.
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};
  // tab order and numbers; `kind` limits a tab to file or endpoint models, `modify` to mll-modify loaded
  const TABS = [{ id: "overview", n: 1, label: "Overview" }, { id: "evidence", n: 2, label: "Evidence" },
                { id: "history", n: 3, label: "History & drift", kind: "endpoint" },
                { id: "weights", n: 4, label: "Weights", kind: "file" }, { id: "evals", n: 5, label: "Evaluations" },
                { id: "modify", n: 6, label: "Modify", modify: true },
                { id: "chat", n: 7, label: "Chat" }];      // 0.8.0: Actions tab removed, Chat is 7
  const HEX12 = /^[0-9a-f]{12}$/;
  const PREFIX = /^[0-9a-f]{4,11}$/;
  const BAD = { view: "error", error: "not a valid link" };

  // owner (2026-11-29): the number keys follow the tabs this model shows, 1, 2, 3, … with no gaps
  function tabsFor(kind, modifyLoaded) {
    return TABS.filter((t) => (!t.kind || t.kind === kind) && (!t.modify || modifyLoaded))
      .map((t, i) => Object.assign({}, t, { n: i + 1 }));
  }

  function tabByNumber(kind, modifyLoaded, n) {
    const t = tabsFor(kind, modifyLoaded).find((x) => x.n === n);
    return t ? t.id : null;
  }

  function parseHash(hash) {
    const h = String(hash || "");
    if (h === "" || h === "#" || h === "#/") return { view: "home" };
    if (h === "#/work") return { view: "work" };
    if (h === "#/map") return { view: "map" };
    { const mm = /^#\/map\/([0-9a-f]{12})$/.exec(h); if (mm) return { view: "map", id: mm[1] }; }
    if (!h.startsWith("#/") || /%|\.\.|\/\/|\\/.test(h)) return BAD;
    const seg = h.slice(2).split("/");
    if (seg[seg.length - 1] === "") return BAD;
    if (seg[0] === "model" && (seg.length === 2 || seg.length === 3)) {
      const tab = seg[2] === "actions" ? "overview" : (seg[2] || "overview");   // the removed Actions tab: old links open Overview
      if (!TABS.some((t) => t.id === tab)) return BAD;
      if (HEX12.test(seg[1])) return { view: "model", id: seg[1], tab };
      if (PREFIX.test(seg[1])) return { view: "resolve", prefix: seg[1], tab };
      return BAD;
    }
    if (seg[0] === "compare" && seg.length === 3) {
      if (!HEX12.test(seg[1]) || !HEX12.test(seg[2])) return BAD;
      if (seg[1] === seg[2]) return { view: "error", error: "pick two different models" };
      return { view: "compare", a: seg[1], b: seg[2] };
    }
    if (seg[0] === "free" && seg.length === 1) return { view: "free" };      // 0.4.0
    if (seg[0] === "special" && seg.length <= 2) {                             // 0.10.0: Special view
      const tab = seg.length === 1 ? "catalogue" : seg[1];
      if (tab !== "free" && tab !== "watchlist" && tab !== "catalogue") return BAD;
      return { view: "special", tab };
    }
    if (seg[0] === "endpoints" && seg.length === 1) return { view: "endpoints" };   // 0.15.0: host details
    if (seg[0] === "new" && seg.length === 1) return { view: "new" };        // 0.7.0: New analysis
    if (seg[0] === "prompts" && seg.length === 1) return { view: "prompts" }; // 0.19.0: Prompt sets
    if (seg[0] === "proxy" && seg.length === 1) return { view: "proxy" };     // 0.20.0: the Proxy view (mll-proxy)
    if (seg[0] === "advanced") {
      const path = seg.slice(1);
      if (!path.every((p) => /^[a-z0-9][a-z0-9-]{0,40}$/.test(p))) return BAD;
      return { view: "advanced", path };
    }
    return BAD;
  }

  function resolveText(r) {
    if (r && r.model_id) return r.model_id;
    if (r && r.ambiguous) return "ambiguous: " + r.ambiguous + " models";
    return "not in this catalogue";
  }

  const out = { TABS, tabsFor, tabByNumber, parseHash, resolveText };
  Object.assign(M, out);
  if (typeof module !== "undefined") module.exports = out;
})(typeof window !== "undefined" ? window : globalThis);
