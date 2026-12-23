// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.2.0: deep links (#/model/<id>/<tab>, #/compare/<a>/<b>, 0.23.0 #/commands[/<command path>] and #/status (old
// #/advanced links redirect), 0.24.0 #/discover[/<tab>] and #/work/special[/<id>] (old #/endpoints, #/free, #/special links
// redirect), 0.25.0 #/models[/map[/<id>]|/list[/special[/<id>]]] (old #/, #/map, #/work links redirect)) and tab numbers;
// 0.25.0: the remembered Models view; 0.29.0: #/monitor[/proxy|/drift] (old #/proxy redirects), the Map | List switch's pure helpers and the catalogue pane per view.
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
  const DISCOVER_TABS = ["endpoints", "free", "watchlist", "opaque"];   // 0.24.0: discover.js's TABS, same order; 0.38.0: opaque
  const EP_SUBTABS = ["list", "stats", "saved"];               // 0.42.0: endpoints.js's EP_TABS
  const FREE_SUBTABS = ["free", "anonymous"];                  // 0.37.0: free.js's SUBTABS
  const NEW_MODES = ["endpoint", "local", "list", "all", "import"];   // 0.43.0: newanalysis.js's MODES, same order
  const SPECIAL_ID = "[a-z_]+(?::[a-z_]+)?";                   // 0.24.0: a catalogue special category id (watch:cyber)
  const MONITOR_TABS = ["proxy", "drift"];                     // 0.29.0: monitor.js's TABS, same order
  function monitorHash(tab) { return MONITOR_TABS.includes(tab) ? "#/monitor/" + tab : "#/monitor"; }

  // owner (2026-11-29): the number keys follow the tabs this model shows, 1, 2, 3, … with no gaps
  // 0.28.0: a file model's Modify is a section of its Weights tab, not a tab
  // 0.38.0 (core, review 5): an opaque file shows no Weights (nothing can be read)
  function tabsFor(kind, modifyLoaded, opaque) {
    return TABS.filter((t) => (!t.kind || t.kind === kind) && (!t.modify || (modifyLoaded && kind !== "file"))
                              && !(opaque && t.id === "weights"))
      .map((t, i) => Object.assign({}, t, { n: i + 1 }));
  }
  // 0.28.0 (review n1): the tab an old link names that this model draws elsewhere (file + modify → weights),
  // replaced once by the workspace before the tabs are drawn; null = keep the link as it is
  function tabRedirect(kind, tab, modifyLoaded, opaque) {
    if (opaque && (tab === "weights" || tab === "modify")) return "overview";   // 0.38.0: an opaque file has neither
    return kind === "file" && tab === "modify" && modifyLoaded ? "weights" : null;
  }

  function tabByNumber(kind, modifyLoaded, n, opaque) {
    const t = tabsFor(kind, modifyLoaded, opaque).find((x) => x.n === n);
    return t ? t.id : null;
  }

  function parseHash(hash) {
    const h = String(hash || "");
    // 0.25.0: #/ and #/models open the remembered Models view (the workspace replaces the hash once)
    if (h === "" || h === "#" || h === "#/" || h === "#/models") return { view: "home" };
    if (h === "#/skin") return { view: "skin" };             // 0.55.0: the app skin (skinhost.js); without one the workspace opens Models
    if (h === "#/models/map") return { view: "map" };
    { const mm = /^#\/models\/map\/([0-9a-f]{12})$/.exec(h); if (mm) return { view: "map", id: mm[1] }; }
    if (h === "#/models/list") return { view: "list" };
    // 0.24.0, 0.25.0: the List with the catalogue pane's Special filter on (any category, or one catalogue category id)
    if (h === "#/models/list/special") return { view: "list", special: "*" };
    { const ms = new RegExp("^#/models/list/special/(" + SPECIAL_ID + ")$").exec(h); if (ms) return { view: "list", special: ms[1] }; }
    // 0.25.0: the old Map and Workbench links, each replaced once (the targets never redirect)
    if (h === "#/map") return { view: "redirect", to: "#/models/map" };
    { const mm = /^#\/map\/([0-9a-f]{12})$/.exec(h); if (mm) return { view: "redirect", to: "#/models/map/" + mm[1] }; }
    if (h === "#/work") return { view: "redirect", to: "#/models/list" };
    if (h === "#/work/special") return { view: "redirect", to: "#/models/list/special" };
    { const ms = new RegExp("^#/work/special/(" + SPECIAL_ID + ")$").exec(h); if (ms) return { view: "redirect", to: "#/models/list/special/" + ms[1] }; }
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
    // 0.24.0: Discover = Endpoints and hosts (default), Free models, Watchlist
    if (seg[0] === "discover" && seg.length <= 3) {
      const tab = seg.length === 1 ? "endpoints" : seg[1];
      if (!DISCOVER_TABS.includes(tab)) return BAD;
      // 0.37.0: Free and anonymous has two sub-tabs, #/discover/free[/free|/anonymous]
      if (seg.length === 3) return (tab === "free" && FREE_SUBTABS.includes(seg[2])) || (tab === "endpoints" && EP_SUBTABS.includes(seg[2])) ? { view: "discover", tab, sub: seg[2] } : BAD;
      return { view: "discover", tab };
    }
    // 0.24.0: the old Endpoints, Free and Special links, each replaced once (the targets never redirect)
    if (seg[0] === "endpoints" && seg.length === 1) return { view: "redirect", to: "#/discover/endpoints" };
    if (seg[0] === "free" && seg.length === 1) return { view: "redirect", to: "#/discover/free" };
    if (seg[0] === "special" && seg.length <= 2) {
      const tab = seg.length === 1 ? "catalogue" : seg[1];
      if (tab === "free" || tab === "watchlist") return { view: "redirect", to: "#/discover/" + tab };
      if (tab === "catalogue") return { view: "redirect", to: "#/models/list/special" };   // 0.25.0: straight to the target
      return BAD;
    }
    if (seg[0] === "new" && seg.length === 1) return { view: "new" };        // 0.7.0: New analysis
    if (seg[0] === "new" && seg.length === 2 && NEW_MODES.includes(seg[1])) return { view: "new", mode: seg[1] };   // 0.37.0 (P5): all = Probe all; 0.43.0: every sub-tab
    if (seg[0] === "prompts" && seg.length === 1) return { view: "prompts" }; // 0.19.0: Prompt sets
    // 0.29.0: Monitor = Proxy, Drift & triage; a bare #/monitor picks its default tab (not rewritten); the old
    // #/proxy link is replaced once (the target never redirects)
    if (seg[0] === "monitor" && seg.length <= 2) {
      if (seg.length === 1) return { view: "monitor", tab: null };
      if (!MONITOR_TABS.includes(seg[1])) return BAD;
      return { view: "monitor", tab: seg[1] };
    }
    if (seg[0] === "proxy" && seg.length === 1) return { view: "redirect", to: monitorHash("proxy") };
    if (seg[0] === "status" && seg.length === 1) return { view: "status" };   // 0.23.0: the old start page
    // 0.23.0 (a bare #/advanced opens Commands too): Advanced is Commands in the UI; an old
    // #/advanced link is replaced once (the targets never redirect)
    if (seg[0] === "commands" || seg[0] === "advanced") {
      const path = seg.slice(1);
      if (!path.every((p) => /^[a-z0-9][a-z0-9-]{0,40}$/.test(p))) return BAD;
      if (seg[0] === "advanced") return { view: "redirect", to: commandsHash(path) };
      return { view: "commands", path };
    }
    return BAD;
  }

  // 0.24.0 (review M2): Discover shows no catalogue pane; its keys (/ search, j/k) do nothing there.
  // 0.25.0: the pane only on Models views (hidden, not collapsed, on the others)
  const NO_CATALOGUE = new Set(["discover", "prompts", "monitor", "commands", "status", "new", "skin"]);   // 0.29.0: monitor (was proxy)
  function catalogueHidden(view) { return NO_CATALOGUE.has(view); }
  function catalogueKeyOff(action, view) { return catalogueHidden(view) && (action === "search" || action === "next" || action === "prev"); }

  // 0.25.0: Models = Map | List; the model workspace, Compare and a prefix lookup count as the List
  const MODELS_VIEW_KEY = "mll-gui.models.view";
  const MODELS_DEFAULT = "map";
  const MODELS_VIEWS = ["map", "list"];
  function modelsView(storage) {
    try { const v = storage ? storage.getItem(MODELS_VIEW_KEY) : null; return MODELS_VIEWS.includes(v) ? v : MODELS_DEFAULT; }
    catch (e) { return MODELS_DEFAULT; }
  }
  function saveModelsView(storage, v) {
    if (!storage || !MODELS_VIEWS.includes(v)) return;
    try { storage.setItem(MODELS_VIEW_KEY, v); } catch (e) { /* blocked storage: the default next time */ }
  }
  function modelsHash(v) { return "#/models/" + (MODELS_VIEWS.includes(v) ? v : MODELS_DEFAULT); }
  const LIST_LIKE = new Set(["list", "model", "compare", "resolve", "error"]);   // review m5: error too
  function isModelsView(view) { return view === "map" || LIST_LIKE.has(view); }
  function switchState(view) {
    return isModelsView(view) ? { shown: true, checked: view === "map" ? "map" : "list" } : { shown: false, checked: null };
  }
  function toggleTarget(view) { return !isModelsView(view) ? null : modelsHash(view === "map" ? "list" : "map"); }
  // the switch is a two-radio group: every arrow moves to the other one, Home = Map, End = List
  function switchKey(cur, key) {
    if (key === "ArrowRight" || key === "ArrowDown" || key === "ArrowLeft" || key === "ArrowUp") return cur === "map" ? "list" : "map";
    if (key === "Home") return "map";
    if (key === "End") return "list";
    return null;
  }

  // 0.23.0: the deep link of a command's form (palette, context menus, ctx.advanced)
  function commandsHash(path) { return path && path.length ? "#/commands/" + path.join("/") : "#/commands"; }

  function resolveText(r) {
    if (r && r.model_id) return r.model_id;
    if (r && r.ambiguous) return "ambiguous: " + r.ambiguous + " models";
    return "not in this catalogue";
  }

  const out = { TABS, tabsFor, tabRedirect, tabByNumber, parseHash, resolveText, commandsHash, monitorHash, catalogueHidden, catalogueKeyOff,
                MODELS_VIEW_KEY, MODELS_DEFAULT, modelsView, saveModelsView, modelsHash, isModelsView, switchState, toggleTarget, switchKey };
  Object.assign(M, out);
  if (typeof module !== "undefined") module.exports = out;
})(typeof window !== "undefined" ? window : globalThis);
