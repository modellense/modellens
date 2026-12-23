// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.6.0: the command palette and the collapsible side panes.
// The palette lists what the page already has (the command tree from /api/tree, the views, a few page actions;
// no new read). A command item only sets the existing deep link #/commands/<path joined by "/"> (0.23.0), which opens its form:
// nothing is planned or sent from here. Every element is built with el() (or the tests' fake `h`) and textContent.
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};
  const HAS_DOM = typeof document !== "undefined";
  const MAX_SHOWN = 50;

  // ---------------------------------------------------------------- items (DOM-free)
  // 0.10.0: the Special view and its two tabs
  // 0.25.0: Models (the remembered view), its Map and List
  const VIEWS = [{ id: "view-models", label: "Models", hash: "#/models" }, { id: "view-map", label: "Map", hash: "#/models/map" },
                 { id: "view-list", label: "List", hash: "#/models/list" },
                 { id: "view-discover", label: "Discover", hash: "#/discover" },        // 0.24.0: was Special + Endpoints
                 { id: "view-endpoints", label: "Discover: Endpoints", hash: "#/discover/endpoints" },      // 0.38.0 (O8): shorter names
                 { id: "view-free", label: "Discover: Free", hash: "#/discover/free" },
                 { id: "view-watchlist", label: "Discover: Watchlist", hash: "#/discover/watchlist" },
                 { id: "view-opaque", label: "Discover: Unreadable models", hash: "#/discover/opaque" },   // 0.38.0 (O7)
                 { id: "view-special-cat", label: "Special models in the catalogue", hash: "#/models/list/special" },   // 0.24.0 (D3): the filter; 0.25.0: under the List
                 { id: "view-prompts", label: "Prompt sets", hash: "#/prompts" },       // 0.19.0: custom probe prompts
                 { id: "view-new", label: "New analysis", hash: "#/new" },              // 0.23.0: key n
                 { id: "view-probe-all", label: "Probe all", hash: "#/new/all" },       // 0.37.0
                 { id: "view-status", label: "Status", hash: "#/status" },              // 0.23.0
                 { id: "view-commands", label: "Commands", hash: "#/commands" }];       // 0.23.0: was Advanced
  // 0.29.0: Monitor and its tabs, after Discover's views; Monitor: Proxy only with mll-proxy (was "Proxy", #/proxy)
  const MONITOR_VIEWS = [{ id: "view-monitor", label: "Monitor", hash: "#/monitor" },
                         { id: "view-monitor-proxy", label: "Monitor: Proxy", hash: "#/monitor/proxy", proxy: true },
                         { id: "view-monitor-drift", label: "Monitor: Drift & triage", hash: "#/monitor/drift" }];
  const ACTIONS = [{ id: "settings", label: "Settings" }, { id: "theme", label: "Toggle theme" }, { id: "console", label: "Toggle console" },
                   { id: "pane-catalogue", label: "Toggle catalogue pane" },
                   { id: "pane-advanced", label: "Toggle Commands tree pane" },
                   { id: "expand-catalogue", label: "Expand all catalogue groups" },
                   { id: "collapse-catalogue", label: "Collapse all catalogue groups" },
                   { id: "expand-advanced", label: "Expand all Commands tree folds" },
                   { id: "collapse-advanced", label: "Collapse all Commands tree folds" }];

  // views, then actions, then every command of the tree in its order; excluded commands stay, disabled with the reason.
  // opts.confirmOpen: the theme action follows the `t` rule (not while a plan → confirm button is pending)
  function paletteItems(groups, opts) {
    const o = opts || {};
    // 0.20.0: the Proxy view only when mll-proxy's commands are in the tree; 0.29.0: under Monitor, after Discover's views
    const at = VIEWS.findIndex((v) => v.id === "view-opaque") + 1   // 0.38.0: after the last Discover view;
    const proxy = Boolean(M.proxyView && M.proxyView.proxyLoaded(groups));
    const views = [...VIEWS.slice(0, at), ...MONITOR_VIEWS.filter((v) => proxy || !v.proxy), ...VIEWS.slice(at)];
    const items = views.map((v) => ({ kind: "view", id: v.id, label: v.label, hint: "view", hash: v.hash }));
    for (const a of ACTIONS) {
      const off = a.id === "theme" && Boolean(o.confirmOpen);
      items.push({ kind: "action", id: a.id, label: a.label, hint: "action", disabled: off,
                   reason: off ? "a confirm is pending" : "" });
    }
    for (const g of groups || []) {
      for (const c of g.commands || []) {
        if (!c || !Array.isArray(c.path)) continue;
        items.push({ kind: "command", id: "c:" + c.path.join("/"), label: String(c.label || c.path.join(" ")),
                     path: c.path.slice(), hint: String(g.group || ""), disabled: Boolean(c.excluded),
                     reason: c.excluded ? String(c.excluded) : "" });
      }
    }
    return items;
  }

  function words(s) { return String(s || "").toLowerCase().split(/[^a-z0-9]+/).filter(Boolean); }

  // every typed word must prefix-match a word of the label (case-insensitive); ranked by the first matching word's
  // position, then the label; at most MAX_SHOWN. An empty query keeps the items' own order.
  function paletteFilter(items, query, max) {
    const cap = max || MAX_SHOWN;
    const q = words(query);
    if (!q.length) return (items || []).slice(0, cap);
    const hits = [];
    (items || []).forEach((it, i) => {
      const lw = words(it.label);
      let first = Infinity;
      for (const w of q) {
        const j = lw.findIndex((x) => x.startsWith(w));
        if (j < 0) return;
        first = Math.min(first, j);
      }
      hits.push({ it, i, first, key: String(it.label).toLowerCase() });
    });
    hits.sort((a, b) => a.first - b.first || (a.key < b.key ? -1 : a.key > b.key ? 1 : a.i - b.i));
    return hits.slice(0, cap).map((x) => x.it);
  }

  // the next selectable item from i in direction delta (disabled ones are skipped); stays put at the ends; -1 = none
  function paletteStep(shown, i, delta) {
    const list = shown || [];
    for (let j = i + delta; j >= 0 && j < list.length; j += delta) if (!list[j].disabled) return j;
    return i >= 0 && i < list.length && !list[i].disabled ? i : -1;
  }

  // env: { hash(), setHash(h), rerender(), actions: { id: fn } }. A command or view sets its hash; the one already shown
  // re-renders (no hashchange would fire). Nothing is fetched here.
  function paletteRun(item, env) {
    if (!item || item.disabled || !env) return null;
    if (item.kind === "command" || item.kind === "view") {
      const hash = paletteHash(item);
      if (env.hash() === hash) { env.rerender(); return { rerender: hash }; }
      env.setHash(hash);
      return { hash };
    }
    const f = env.actions && env.actions[item.id];
    if (typeof f !== "function") return null;
    f();
    return { action: item.id };
  }

  // 0.23.0: a command opens its form at #/commands/<path>, a view its own hash
  function paletteHash(item) { return item.kind === "command" ? M.commandsHash(item.path) : item.hash; }

  // ---------------------------------------------------------------- open / close state (DOM-free)
  function paletteNewState() { return { open: false, opener: null, items: [], query: "", shown: [], cursor: -1 }; }

  function paletteSetQuery(st, q) {
    st.query = String(q || "");
    st.shown = paletteFilter(st.items, st.query);
    st.cursor = paletteStep(st.shown, -1, 1);
  }

  function paletteOpenState(st, opener, items) {
    st.open = true;
    st.opener = opener || null;
    st.items = items || [];
    paletteSetQuery(st, "");
  }

  // focus goes back to the element that opened it
  function paletteCloseState(st) {
    const o = st.opener;
    st.open = false;
    st.opener = null;
    if (o && typeof o.focus === "function") { try { o.focus(); } catch (e) { /* gone from the page */ } }
    return o;
  }

  // the palette input's own keys: ↑/↓ move, Enter closes then runs the item; true when handled
  function paletteKey(st, key, env) {
    if (key === "ArrowDown" || key === "ArrowUp") {
      const d = key === "ArrowDown" ? 1 : -1;
      st.cursor = st.cursor < 0 ? paletteStep(st.shown, -1, 1) : paletteStep(st.shown, st.cursor, d);
      return true;
    }
    if (key === "Enter") {
      const item = st.shown[st.cursor];
      if (!item || item.disabled) return true;
      paletteCloseState(st);
      paletteRun(item, env);
      return true;
    }
    return false;
  }

  // ---------------------------------------------------------------- renderers (`h` is el or the tests' fake)
  function optionId(i) { return "pal-" + i; }

  function renderPaletteList(h, shown, cursor) {
    return (shown || []).map((it, i) => h("li", {
      role: "option", id: optionId(i), "data-i": String(i), class: "pal-item" + (i === cursor ? " cur" : "") + (it.disabled ? " disabled" : ""),
      "aria-selected": i === cursor ? "true" : "false", "aria-disabled": it.disabled ? "true" : null,
      title: it.disabled ? M.show(it.reason, 300) : null },
      h("span", { class: "pal-label", text: M.show(it.label, 120) }),
      h("span", { class: "pal-hint", text: M.show(it.disabled && it.reason ? it.hint + " · " + it.reason : it.hint, 120) })));
  }

  function renderPaletteDialog(h) {
    return h("div", { id: "palette", class: "palette", role: "dialog", "aria-modal": "true", "aria-label": "Command palette" },
      h("input", { id: "palette-input", type: "text", role: "combobox", "aria-expanded": "true", "aria-controls": "palette-list",
                   "aria-autocomplete": "list", "aria-label": "Search commands, views and actions", autocomplete: "off",
                   spellcheck: "false", placeholder: "Type a command, view or action  (↑/↓, Enter, Esc)" }),
      h("ul", { id: "palette-list", role: "listbox", "aria-label": "results" }),
      h("p", { class: "muted small pal-foot", text: "Opens a form or a view only: nothing is planned or sent from here." }));
  }

  // ---------------------------------------------------------------- panes (DOM-free part)
  const PANES_KEY = "mll-gui.panes.closed";
  const PANES = ["catalogue", "advanced"];
  const PANE_INFO = { catalogue: { controls: "cat-body", label: "catalogue" },
                      advanced: { controls: "nav-tree", label: "Commands tree" } };

  // a missing, unreadable or unknown value = all open
  function loadPanes(storage) {
    try {
      const raw = storage ? storage.getItem(PANES_KEY) : null;
      if (raw === null || raw === undefined) return new Set();
      const v = JSON.parse(raw);
      if (!Array.isArray(v) || !v.every((x) => PANES.includes(x))) return new Set();
      return new Set(v);
    } catch (e) { return new Set(); }
  }

  function savePanes(storage, set) {
    if (!storage) return;
    try { storage.setItem(PANES_KEY, JSON.stringify(PANES.filter((p) => set.has(p)))); } catch (e) { /* all open next time */ }
  }

  // flips one pane; returns true when it is now closed. Only the set and PANES_KEY change (selection, search text and
  // the open form live elsewhere and are hidden, never removed)
  function togglePane(set, name, storage) {
    if (!PANES.includes(name)) return set.has(name);
    if (set.has(name)) set.delete(name); else set.add(name);
    savePanes(storage, set);
    return set.has(name);
  }

  function paneAttrs(name, closed) {
    const info = PANE_INFO[name];
    return { "aria-expanded": closed ? "false" : "true", "aria-controls": info.controls,
             "aria-label": (closed ? "Show the " : "Hide the ") + info.label + " ( [ )",
             title: (closed ? "Show the " : "Hide the ") + info.label + " ( [ )", text: closed ? "»" : "«" };
  }

  // [ toggles the command tree on Advanced and the catalogue elsewhere
  // 0.23.0: the command tree's view is "commands" (its pane keeps the stored name "advanced")
  function paneForView(view) { return view === "commands" ? "advanced" : M.catalogueHidden && M.catalogueHidden(view) ? null : "catalogue"; }   // 0.24.0: none on Discover

  // ---------------------------------------------------------------- the page (no-ops without a document)
  const ps = paletteNewState();
  let panes = null;
  function storage() { try { return root.localStorage; } catch (e) { return null; } }
  function paneSet() { if (!panes) panes = loadPanes(storage()); return panes; }
  function paneClosed(name) { return paneSet().has(name); }
  function paletteIsOpen() { return ps.open; }

  function setButton(btn, name, closed) {
    if (!btn) return;
    const a = paneAttrs(name, closed);
    for (const k of ["aria-expanded", "aria-controls", "aria-label", "title"]) btn.setAttribute(k, a[k]);
    btn.textContent = a.text;
  }

  // classes and button states from the stored set; the catalogue repaints when it opens (its list is virtualised)
  function applyPanes() {
    if (!HAS_DOM) return;
    const cat = M.$("catalogue");
    if (cat) {
      const was = cat.classList.contains("collapsed");
      cat.classList.toggle("collapsed", paneClosed("catalogue"));
      setButton(M.$("cat-collapse"), "catalogue", paneClosed("catalogue"));
      if (was && !paneClosed("catalogue") && M.workspace && M.workspace.paintRows) M.workspace.paintRows();
    }
    const adv = document.querySelector(".adv");
    if (adv) {
      adv.classList.toggle("nav-closed", paneClosed("advanced"));
      setButton(M.$("adv-collapse"), "advanced", paneClosed("advanced"));
    }
  }

  function togglePaneNamed(name) { togglePane(paneSet(), name, storage()); applyPanes(); }
  function openPane(name) { if (paneClosed(name)) togglePaneNamed(name); }

  function paintList() {
    const ul = M.$("palette-list"), input = M.$("palette-input");
    if (!ul || !input) return;
    M.clear(ul).append(...renderPaletteList(M.el, ps.shown, ps.cursor));
    if (!ps.shown.length) ul.append(M.el("li", { class: "muted pal-empty", text: "no match" }));
    if (ps.cursor >= 0) {
      input.setAttribute("aria-activedescendant", optionId(ps.cursor));
      const li = M.$(optionId(ps.cursor));
      if (li && li.scrollIntoView) li.scrollIntoView({ block: "nearest" });
    } else input.removeAttribute("aria-activedescendant");
  }

  function pageEnv() {
    const w = M.workspace || {};
    return {
      hash: () => location.hash,
      setHash: (h) => { location.hash = h; },
      rerender: () => { if (w.route) w.route(); },
      actions: {
        theme: () => { if (M.toggleTheme && !M.confirmPending(document)) M.toggleTheme(); },
        settings: () => { if (M.settings) M.settings.open(); },
        console: () => { if (M.toggleConsole) M.toggleConsole(); },
        "pane-catalogue": () => togglePaneNamed("catalogue"),
        "pane-advanced": () => togglePaneNamed("advanced"),
        "expand-catalogue": () => { if (w.setAll) w.setAll(true); },
        "collapse-catalogue": () => { if (w.setAll) w.setAll(false); },
        "expand-advanced": () => { if (M.advanced && M.advanced.navSetAll) M.advanced.navSetAll(true); },
        "collapse-advanced": () => { if (M.advanced && M.advanced.navSetAll) M.advanced.navSetAll(false); },
      },
    };
  }

  function overlay() { return M.$("palette-overlay"); }

  function ensureDialog() {
    if (overlay()) return overlay();
    const ov = M.el("div", { id: "palette-overlay", class: "palette-overlay", hidden: true }, renderPaletteDialog(M.el));
    ov.addEventListener("mousedown", (e) => { if (e.target === ov) { e.preventDefault(); closePalette(); } });
    document.body.append(ov);
    const input = M.$("palette-input");
    input.addEventListener("input", () => { paletteSetQuery(ps, input.value); paintList(); });
    input.addEventListener("keydown", (e) => {
      if (e.key === "Tab") { e.preventDefault(); return; }             // focus stays in the modal dialog
      if (e.key !== "ArrowDown" && e.key !== "ArrowUp" && e.key !== "Enter") return;
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      e.preventDefault();
      e.stopPropagation();
      const enter = e.key === "Enter";
      paletteKey(ps, e.key, pageEnv());
      if (enter && !ps.open) hide(); else paintList();
    });
    const ul = M.$("palette-list");
    ul.addEventListener("mousedown", (e) => e.preventDefault());       // the input keeps focus
    ul.addEventListener("click", (e) => {
      const li = e.target.closest("li[data-i]");
      if (!li) return;
      const i = Number(li.getAttribute("data-i"));
      const item = ps.shown[i];
      if (!item || item.disabled) return;
      ps.cursor = i;
      paletteKey(ps, "Enter", pageEnv());
      hide();
    });
    return ov;
  }

  function hide() { const ov = overlay(); if (ov) ov.hidden = true; }

  function openPalette() {
    if (!HAS_DOM) return;
    const ov = ensureDialog();
    const tree = M.advanced && M.advanced.tree ? M.advanced.tree() : [];
    paletteOpenState(ps, document.activeElement, paletteItems(tree, { confirmOpen: M.confirmPending(document) }));
    const input = M.$("palette-input");
    input.value = "";
    ov.hidden = false;
    paintList();
    input.focus();
  }

  function closePalette() {
    if (!ps.open) return;
    hide();
    paletteCloseState(ps);
  }

  function togglePalette() { if (ps.open) closePalette(); else openPalette(); }

  const out = { MAX_SHOWN, paletteItems, paletteHash, paletteFilter, paletteStep, paletteRun, paletteNewState, paletteSetQuery,
                paletteOpenState, paletteCloseState, paletteKey, renderPaletteList, renderPaletteDialog, PANES_KEY,
                loadPanes, savePanes, togglePane, paneAttrs, paneForView, paletteIsOpen, paneClosed, applyPanes,
                togglePaneNamed, openPane, openPalette, closePalette, togglePalette };
  Object.assign(M, out);
  if (typeof module !== "undefined") module.exports = out;
})(typeof window !== "undefined" ? window : globalThis);
