// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.2.0: the workbench: catalogue pane, the selected model's workspace with its tabs, compare, Advanced,
// deep links, keys and the analysis panel. Loaded last; boots the page. 0.25.0: Models = Map | List (the Workbench is
// the List), the switch and the catalogue pane only on Models views.
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};
  const { el, $, clear, api, show } = M;
  const ROW_H = 44;
  const st = { models: [], rows: [], version: null, sel: null, second: null, model: null, tab: "overview",
               modify: { ok: false, loaded: false, reason: "loading" }, prefill: null, filter: { q: "", kind: "", family: "", special: "", hostGroup: "", dups: false, only: null },   // 0.24.0: special
               dupSets: [],                    // 0.17.0: the catalogue's duplicate sets
               lineage: true, group: true, home: "", closed: M.loadClosed(storage()), view: null, cursor: -1,
               sort: M.loadSort(storage()) };      // 0.32.0
  const openGuard = M.latestOnly();          // 0.4.2 (G6): a model left with j/k while loading is never painted

  // 0.3.0: the tree's open/closed state; a storage that cannot be read means "all open"
  function storage() { try { return root.localStorage; } catch (e) { return null; } }

  // ---------------------------------------------------------------- catalogue
  const reloadCatalogue = M.makeReloader(() => api("GET", "/api/catalogue"), applyCatalogue,
                                         (msg) => { $("cat-note").textContent = msg; });
  M.reloadCatalogue = reloadCatalogue;

  function applyCatalogue(data) {
    $("cat-note").textContent = catNote(data);
    st.models = data.models || [];
    st.version = data.version;
    st.home = typeof data.home === "string" ? data.home : "";
    st.dupSets = M.dupes.dupSets(data);
    paintDupChip();
    const fam = $("f-family"), keep = fam.value;
    clear(fam).append(el("option", { value: "", text: "all" }));
    for (const f of Array.from(new Set(st.models.map((m) => m.family).filter(Boolean))).sort()) {
      fam.append(el("option", { value: f, text: show(f, 60), selected: f === keep }));
    }
    if (M.skinHost) M.skinHost.catalogueChanged();                 // 0.55.0
    st.catDoc = data;                          // 0.24.0: the Special filter's options and counts
    paintSpecial();
    paintHostGroup();
    renderCatalogue();
    if (onMap()) {                             // 0.12.0: a save keeps the map's view; new or gone models remount
      const change = M.mapChange(M.map.state.models, st.models);
      if (change === "remount") route();
      else if (change === "update") M.map.update(st.models, st.catDoc);
    }
    if (st.model && $("changed-bar")) {        // only while the List shows that model (not on the map)
      const row = st.models.find((m) => m.model_id === st.model.model_id);
      const bar = $("changed-bar");
      if (!row) { bar.hidden = false; bar.textContent = "removed from this catalogue"; }
      else if (row.updated_at !== st.model.updated_at) {
        bar.hidden = false; clear(bar).append("this model changed — ", el("button", { type: "button", text: "reload", onclick: () => openModel(st.model.model_id, st.tab) }));
      }
    }
    if (!st.models.length && M.parseHash(location.hash).view === "home") showEmpty();   // 0.25.0 (review m4): parsed, not ""
  }

  // 0.24.0: the catalogue pane's Special filter: all, any special (N), the categories present with counts; a
  // category that left the catalogue falls back to any special
  function paintSpecial() {
    const sel = $("f-special");
    if (!sel) return;
    const opts = M.specialOptions(st.catDoc);
    st.filter.special = M.specialValue(opts, st.filter.special);
    clear(sel).append(...opts.map((o) => el("option", { value: o.value, text: show(o.label, 80), title: o.title ? show(o.title, 800) : undefined,
                                                         selected: o.value === st.filter.special })));
    sel.value = st.filter.special;
  }

  // 0.48.0 (core): the Host group filter: options and counts from the catalogue; hidden on an older core
  function paintHostGroup() {
    const sel = $("f-hostgroup");
    if (!sel) return;
    st.filter.hostGroup = M.paintHostGroups(el, sel, st.catDoc, st.filter.hostGroup);
    $("f-hostgroup-box").hidden = !M.hasHostGroups(st.catDoc);
  }
  // a host_groups.yaml that could not be used says so above the list
  function catNote(doc) { return doc && typeof doc.host_group_note === "string" ? show(doc.host_group_note, 400) : ""; }

  // 0.17.0: the "duplicates: N sets" chip toggles the Duplicates filter; Deduplicate all shows with it
  function paintDupChip() {
    const chip = $("cat-dups"), all = $("cat-dedupe");
    if (!chip || !all) return;
    const text = M.dupes.dupChip(st.dupSets);
    if (!text) st.filter.dups = false;
    chip.hidden = !text;
    chip.textContent = text;
    chip.setAttribute("aria-checked", st.filter.dups ? "true" : "false");
    const n = M.dupes.dedupeIds(st.dupSets, null).length;
    all.hidden = !st.filter.dups;
    all.disabled = !n;
    all.textContent = "Deduplicate all (" + n + ")…";
  }

  // the existing removal dry run in the console (then the typed count where it asks, then Remove); nothing removed here
  function dedupe(which) {
    const ids = M.dupes.dedupeIds(st.dupSets, which);
    if (!ids.length) { $("cat-note").textContent = "nothing to remove: each set keeps its newest profile and any profile with children"; return; }
    if (M.consoleRun) M.consoleRun(["remove"], { model_ids: ids }, "remove");
  }

  function paintSort() {
    const p = M.sortParts(st.sort);
    $("f-sort").value = p.field;
    const b = $("f-sort-dir");
    b.textContent = M.sortDirLabel(p.dir);
    b.setAttribute("aria-label", "Sort direction: " + (p.dir === "desc" ? "newest" : "oldest") + " first");
  }

  function setSort(key) {
    st.sort = key;
    M.saveSort(storage(), key);
    paintSort();
    renderCatalogue();
  }

  // 0.35.0: the Models list opened from Discover (an endpoint's saved models, the watchlist's
  // unlisted ones): one note with Show all; the search box, the other filters and the sort still apply on top
  function paintOnly(n) {
    const note = $("cat-note");
    if (!st.filter.only) { if (st.onlyShown) { clear(note).append(catNote(st.catDoc)); st.onlyShown = false; } return; }
    st.onlyShown = true;
    clear(note).append(M.onlyNote(st.filter.only, n) + " ",
      el("button", { type: "button", class: "linkish", text: "Show all", onclick: () => { st.filter.only = null; renderCatalogue(); } }));
  }
  function showList(spec) {
    st.filter.only = M.listOnly(spec);
    if (!st.filter.only) return;
    st.filter.special = "";
    st.filter.hostGroup = "";
    paintSpecial();
    paintHostGroup();
    M.openPane("catalogue");
    if (location.hash !== "#/models/list") location.hash = "#/models/list";
    renderCatalogue();
  }

  // 0.41.0: Probe all's "Show them" opens the Models list on the Duplicates filter (Deduplicate all is
  // there: the removal dry run in the console, nothing removed without its confirm)
  function showDuplicates() {
    st.filter.only = null;
    st.filter.hostGroup = "";
    st.filter.dups = true;
    paintHostGroup();
    M.openPane("catalogue");
    if (location.hash !== "#/models/list") location.hash = "#/models/list";
    paintDupChip();
    renderCatalogue();
  }
  M.showDuplicates = showDuplicates;

  function renderCatalogue() {
    let shown = M.sortModels(M.filterModels(st.models, st.filter), st.sort);   // 0.32.0: the date sort
    const key = st.rows[st.cursor] && st.rows[st.cursor].type === "group" ? st.rows[st.cursor].key : null;
    const searching = String(st.filter.q || "").trim() !== "";
    M.treeSearch(st, searching);               // 0.4.2 (G1): a search's toggles change only its own view
    if (st.filter.dups) {
      shown = shown.filter((m) => m.dup);
      st.rows = M.dupes.dupRows(shown, st.dupSets, { closed: st.view || st.closed });
    } else {
      st.rows = M.catalogueRows(shown, { group: st.group, lineage: st.lineage, home: st.home, closed: st.closed,
                                         viewClosed: st.view, searching });
    }
    for (const r of st.rows) if (r.model) r.date = M.sortDate(r.model, st.sort);      // 0.32.0: the sorted field's day
    st.cursor = key ? st.rows.findIndex((r) => r.key === key) : st.rows.findIndex((r) => r.model && r.model.model_id === st.sel);
    $("cat-count").textContent = shown.length + " of " + st.models.length + " models · " + M.sortText(st.sort);
    paintOnly(shown.length);
    const all = M.allButton(st.rows);                // 0.5.0 (A3): one button, its label follows the closed set
    $("cat-all").textContent = all.label;
    $("cat-all").disabled = !st.rows.some((r) => r.type === "group");
    paintRows();
  }

  function paintRows() {
    const list = $("cat-list");
    const w = M.virtualWindow(st.rows.length, list.scrollTop, ROW_H, list.clientHeight || 600);
    const nodes = [el("li", { class: "spacer", "aria-hidden": "true", "style-height": (w.start * ROW_H) + "px" })];
    for (let i = w.start; i < w.end; i++) {
      const r = st.rows[i];
      if (r.type === "group") nodes.push(M.renderGroupRow(el, r, { cursor: i === st.cursor }));
      else nodes.push(M.renderCatalogueRow(el, r, { selected: r.model.model_id === st.sel, second: r.model.model_id === st.second,
                                                    cursor: i === st.cursor }));
    }
    nodes.push(el("li", { class: "spacer", "aria-hidden": "true", "style-height": ((st.rows.length - w.end) * ROW_H) + "px" }));
    clear(list).append(...nodes);
    const cur = st.rows[st.cursor];
    if (cur && st.cursor >= w.start && st.cursor < w.end) list.setAttribute("aria-activedescendant", M.rowId(cur));
    else list.removeAttribute("aria-activedescendant");
  }

  function toggleGroup(row, open) {
    const want = open === undefined ? !row.open : open;
    M.treeToggle(st, row.key, want, storage());
    st.cursor = st.rows.indexOf(row);
    renderCatalogue();
  }

  function setAll(open) {
    M.treeSetAll(st, open, open ? [] : M.allGroupKeys(M.filterModels(st.models, st.filter), { lineage: st.lineage, home: st.home }),
                 storage());
    renderCatalogue();
  }

  function scrollTo(i) {
    const list = $("cat-list");
    if (i * ROW_H < list.scrollTop || (i + 1) * ROW_H > list.scrollTop + list.clientHeight) list.scrollTop = Math.max(0, i * ROW_H - 2 * ROW_H);
  }

  // ←/→, Enter and Space only while focus is in the list (review M5): never taken from the rest of the page
  function onListKey(ev) {
    if (ev.ctrlKey || ev.metaKey || ev.altKey) return;
    const row = st.rows[st.cursor];
    if (ev.key === "ArrowDown" || ev.key === "ArrowUp") { ev.preventDefault(); move(ev.key === "ArrowDown" ? 1 : -1); return; }
    if (!row) return;
    if (ev.key === "ArrowLeft") {
      ev.preventDefault();
      if (row.type === "group" && row.open) toggleGroup(row, false);
      else { const p = M.parentGroup(st.rows, st.cursor); if (p >= 0) { st.cursor = p; scrollTo(p); paintRows(); } }
    } else if (ev.key === "ArrowRight") {
      ev.preventDefault();
      if (row.type === "group" && !row.open) toggleGroup(row, true);
      else if (row.type === "group") move(1);
    } else if (ev.key === "Enter" || ev.key === " ") {
      ev.preventDefault();
      if (row.type === "group") toggleGroup(row);
      else pick(row.model.model_id);
    }
  }

  function onRowClick(ev) {
    const g = ev.target.closest("li.group");
    if (g) { const row = st.rows.find((r) => r.type === "group" && M.rowId(r) === g.id); if (row) toggleGroup(row); return; }
    const li = ev.target.closest("li[data-id]");
    if (!li) return;
    const id = li.getAttribute("data-id");
    if (!M.isModelId(id)) return;
    if ((ev.shiftKey || ev.ctrlKey || ev.metaKey) && st.sel && st.sel !== id) {
      st.second = id; paintRows(); location.hash = M.compareHash(st.sel, id); return;
    }
    st.second = null;
    pick(id);
  }

  // right click on a catalogue row (or Shift-F10 / the menu key on the cursor row): the model's or the group's menu
  function onRowMenu(ev) {
    const CM = M.ctxMenu; if (!CM) return;
    let li = ev.target.closest && ev.target.closest("li.row");
    if (CM.fromKeyboard(ev) || !li) {
      const cur = st.rows[st.cursor];
      li = cur ? document.getElementById(M.rowId(cur)) : null;
      if (!li) return;
    }
    ev.preventDefault();
    const [x, y] = CM.fromKeyboard(ev) ? CM.anchorOf(li) : [ev.clientX, ev.clientY];
    if (li.classList.contains("group")) {
      const row = st.rows.find((r) => r.type === "group" && M.rowId(r) === li.id);
      if (!row) return;
      st.cursor = st.rows.indexOf(row); paintRows();
      CM.show(x, y, [{ heading: show(row.label, 60) + " (" + row.count + ")" },
        { label: row.open ? "Collapse" : "Expand", hint: row.open ? "←" : "→", run: () => toggleGroup(row) },
        row.set !== undefined ? { label: "Deduplicate this set…", title: "removal dry run of all but the newest (and any with children)",
                                  run: () => dedupe(row.set) } : null,
        { sep: true },
        { label: "Expand all", run: () => setAll(true) },
        { label: "Collapse all", run: () => setAll(false) }], { label: "group menu" });
      return;
    }
    const id = li.getAttribute("data-id");
    const m = st.models.find((x) => x.model_id === id);
    if (!m) return;
    const selM = st.sel && st.sel !== id ? st.models.find((x) => x.model_id === st.sel) : null;
    const s = CM.modelItems(m, { ctx, sel: st.sel, selName: selM && CM.displayName(selM), selLabel: selM && M.displayName(selM, selM.family || selM.model_id), modify: st.modify.loaded });
    CM.show(x, y, [{ heading: CM.displayName(m) }, s.open,
      { label: "Show on the map", run: () => { if (onMap()) pick(id); else location.hash = "#/models/map/" + id; } },
      { sep: true }, s.compare,
      st.sel !== id ? { label: "Set as second model", hint: "⇧click", title: "Marks it for Compare (c)",
                        run: () => { st.second = id; paintRows(); } } : null,
      // 0.26.1: with a second model set, both go in one removal dry run (the console's Remove N profiles)
      st.second && st.sel && st.second !== st.sel && (id === st.sel || id === st.second) && M.consoleRun
        ? { label: "Remove both…", danger: true, hint: "dry run", title: "Puts the removal dry run of the selected and the second model in the console",
            run: () => M.consoleRun(["remove"], { model_ids: [st.sel, st.second] }, "remove") } : null,
      { sep: true }, s.forms, s.guided, s.more, { sep: true }, s.copy, { sep: true }, s.remove], { label: "model menu" });
  }

  function move(delta) {
    if (!st.rows.length) return;
    // 0.3.0: a cursor over every visible row (closed groups have none below them); a group row only highlights
    if (st.cursor < 0) st.cursor = st.rows.findIndex((r) => r.model && r.model.model_id === st.sel);
    const i = M.stepCursor(st.rows, st.cursor, delta);
    st.cursor = i;
    scrollTo(i);
    const row = st.rows[i];
    if (row.type === "group") { paintRows(); return; }
    pick(row.model.model_id);
  }

  // ---------------------------------------------------------------- views
  function work() { if (M.map) M.map.unmount(); const w = $("work"); w.classList.remove("full"); return clear(w); }
  function onMap() { return Boolean(M.map && M.map.isMounted() && M.parseHash(location.hash).view === "map"); }   // 0.25.0 (review m4)
  // on the map, the catalogue pane picks a node instead of leaving the map
  function pick(id, tab) { if (onMap()) { st.sel = id; paintRows(); M.map.focusNode(id); } else location.hash = M.modelHash(id, tab || st.tab); }

  function setNav(which) {
    if ($("nav-models")) $("nav-models").classList.toggle("active", which === "models");           // 0.25.0: Map + Workbench
    if ($("settings-btn")) $("settings-btn").classList.toggle("active", which === "adv" || which === "status" || which === "prompts");   // 0.23.0: Commands, Status; 0.24.0 (owner): Prompt sets
    if ($("nav-discover")) $("nav-discover").classList.toggle("active", which === "discover");      // 0.24.0: Special + Endpoints
    $("nav-new").classList.toggle("active", which === "new");          // 0.7.0 (N1)
    if ($("nav-skin")) $("nav-skin").classList.toggle("active", which === "skin");                  // 0.55.0
    if ($("nav-monitor")) $("nav-monitor").classList.toggle("active", which === "monitor");         // 0.29.0: Monitor (was the Proxy item, 0.20.0)
  }

  // ---------------------------------------------------------------- 0.25.0: the Map | List switch
  // shown (its slot kept either way) on Models views; the checked radio follows the view; only a click or arrow on it and
  // the v key save the choice (review m1): links, the nav and the palette never change the remembered view
  function paintSwitch(view) {
    const box = $("models-switch");
    if (!box) return;
    const s = M.switchState(view);
    box.setAttribute("data-off", s.shown ? "false" : "true");
    for (const b of Array.from(box.querySelectorAll("button[role=radio]"))) {
      const on = b.getAttribute("data-v") === s.checked;
      b.setAttribute("aria-checked", on ? "true" : "false");
      b.tabIndex = on || (!s.checked && b.getAttribute("data-v") === "map") ? 0 : -1;
    }
  }
  function chooseModelsView(v) {
    M.saveModelsView(storage(), v);
    if (M.parseHash(location.hash).view === v) return;    // already there: nothing to re-route
    location.hash = M.modelsHash(v);
  }
  // after an arrow on the switch the focus stays on the switch, whichever view it opened (radio group pattern)
  function refocusSwitch() {
    const v = st.switchFocus;
    st.switchFocus = null;
    const b = v && $("models-switch") && $("models-switch").querySelector("button[data-v='" + v + "']");
    if (b) b.focus({ preventScroll: true });
  }
  function initSwitch() {
    const box = $("models-switch");
    if (!box) return;
    box.addEventListener("click", (ev) => {
      const b = ev.target.closest && ev.target.closest("button[role=radio]");
      if (b) chooseModelsView(b.getAttribute("data-v"));
    });
    box.addEventListener("keydown", (ev) => {
      if (ev.ctrlKey || ev.metaKey || ev.altKey) return;
      const b = ev.target.closest && ev.target.closest("button[role=radio]");
      if (!b) return;
      const to = M.switchKey(b.getAttribute("data-v"), ev.key);
      if (!to) return;
      ev.preventDefault();
      ev.stopPropagation();
      const nb = box.querySelector("button[data-v='" + to + "']");
      if (nb) nb.focus();
      st.switchFocus = to;                     // the Map focuses its stage on mount: give the focus back (browser pass)
      chooseModelsView(to);
    });
  }

  // 0.7.0: the empty List (was the Workbench) is the New analysis pane
  function showEmpty() {
    setNav("models");
    const w = work();
    const pane = el("div");
    w.append(el("div", { class: "empty" }, el("h2", { text: "The catalogue is empty" }),
      el("p", { text: "scan a local model or probe an endpoint (or a list of them)" })), pane);
    M.newAnalysis.mount(pane);
  }

  function showMessage(text, cls) {
    setNav("models");
    work().append(el("p", { class: cls || "bad", text: show(text) }));
  }

  const ctx = {
    ids: () => new Set(st.models.map((m) => m.model_id)),
    get modify() { return st.modify; },
    onSelect: (id) => { st.sel = id || st.sel; st.cursor = st.rows.findIndex((x) => x.model && x.model.model_id === id); paintRows(); },
    reloadCatalogue,
    advanced: (path, values) => { st.prefill = values || null; location.hash = M.commandsHash(path); },   // 0.23.0: #/commands
    analysis: (box, kind, id, opts) => analysisPanel(box, kind, id, opts || {}),
    reloadModel: () => { if (st.model) openModel(st.model.model_id, st.tab); },     // after an inline correction
    row: (id) => st.models.find((m) => m.model_id === id) || null,   // 0.28.0 (review m6): the provider link
    takeJump: (id) => { const hit = st.jump === id && st.sel === id && st.tab === "overview"; st.jump = null; return hit; },
    home: () => st.home,                                              // 0.28.0 (review m5): the catalogue's home for `~`
    showList,                                                         // 0.35.0: the Models list filtered from Discover
  };

  // the header's indicators chip: Overview, scrolled to the list (at once when it is already drawn)
  function goIndicators(id) {
    st.jump = null;
    if (st.tab === "overview" && M.showIndicators($("work"))) return;
    st.jump = id;
    if (st.tab !== "overview") location.hash = M.modelHash(id, "overview");
  }

  async function openModel(id, tab) {
    if (st.jump !== id || tab !== "overview") st.jump = null;      // a jump is for the very next Overview of its model
    const current = openGuard();
    setNav("models");
    const r = await api("GET", "/api/model/" + id);
    if (!current()) return;                    // 0.4.2 (G6): another model was asked for meanwhile
    if (r.status !== 200) { showMessage(r.status === 404 ? "not in this catalogue" : r.data.error); return; }
    const m = r.data;
    st.model = m; st.sel = id;
    st.cursor = st.rows.findIndex((x) => x.model && x.model.model_id === id);
    paintRows();
    const moved = M.tabRedirect(m.kind, tab, st.modify.loaded, m.opaque === true);   // 0.28.0 (review n1): replaced once, before the tabs
    if (moved) { tab = moved; history.replaceState(null, "", M.modelHash(id, moved)); if (moved === "weights") st.scrollTo = "weights-modify"; }
    const tabs = M.tabsFor(m.kind, st.modify.loaded, m.opaque === true);   // 0.38.0: no Weights for an opaque file
    if (!tabs.some((t) => t.id === tab)) tab = "overview";
    st.tab = tab;
    const w = work(), nInd = M.indicatorsOf(m).length;
    const abl = M.renderAblSwitch ? M.renderAblSwitch(el, M.ablPair(m)) : null;   // 0.56.0: Original | Abliterated
    const copy = el("button", { type: "button", text: "Copy ID", onclick: () => navigator.clipboard && navigator.clipboard.writeText(m.model_id) });
    // 0.26.1: Remove… beside Copy ID: the one button for removal (Dry run → Show dry run →
    // Remove 1 profile, always two steps; the dry run in the console); after it, back to the list
    const rm = el("span", { class: "mhead-remove" });
    w.append(el("div", { id: "changed-bar", class: "flag", hidden: true }),
      el("div", { class: "mhead" }, M.monoBadge(el, m), el("h2", M.nameProps(M.displayName(m, ""), "", 200, { full: true })), el("code", { text: m.model_id }), copy, rm,
        abl,
        el("span", { class: "chip", text: show(m.kind, 20) }),
        m.opaque === true ? el("span", { class: "chip chip-opaque", title: "mll cannot read this file's format", text: "opaque" }) : null, m.family ? el("span", { class: "chip", text: "family: " + show(m.family, 60) }) : null,
        nInd ? el("button", { type: "button", class: "chip b-indicators chip-ind", title: "Show the indicators", text: "! " + M.indicatorCount(nInd), onclick: () => goIndicators(id) }) : null,
        el("span", { class: "muted", text: show(m.location, 400) })),
      el("p", { class: "muted small", text: "updated " + show(m.updated_at, 40) }));
    if (M.stepButton) {
      M.stepButton.remove(rm, { modelIds: () => [m.model_id], name: "Remove " + m.model_id, firstLabel: "Remove…", firstCls: "danger",
        onDone: (done) => { if (!done || done.exit !== 0) return; reloadCatalogue(); if (st.model && st.model.model_id === m.model_id) location.hash = "#/models/list"; } });
    }
    const nav = el("nav", { class: "tabs", role: "tablist", "aria-label": "model tabs" });
    for (const t of tabs) {
      nav.append(el("a", { href: M.modelHash(id, t.id), class: t.id === tab ? "active" : "", role: "tab",
                           "aria-selected": t.id === tab ? "true" : "false" }, t.label, el("span", { class: "k", text: String(t.n) })));
    }
    const box = el("div", { class: "tabbox" });
    w.append(nav, box);
    const loader = M.tabLoaders[tab];
    // 0.28.0: the lens while the tab reads its data (app.css hides it once the tab has drawn anything)
    const lens = M.loading(null, (tabs.find((t) => t.id === tab) || {}).label, { screen: true });   // 0.28.1: window-centred
    box.append(lens);
    try { if (loader) await loader(box, m, ctx); } finally { lens.remove(); }   // review m2: never a lens left behind
    const target = st.scrollTo && document.getElementById(st.scrollTo);
    st.scrollTo = null;
    if (target) target.scrollIntoView({ block: "start" });
  }

  async function route() {
    const r = M.parseHash(location.hash);
    if (r.view !== "model") openGuard();     // 0.4.2 (G6): a model still loading is dropped
    // 0.25.0: #/ and #/models open the remembered Models view, replaced once (the target never redirects)
    // 0.55.0: with an app skin on, it is the start page; #/models still opens the Models view
    if (r.view === "home" && !location.hash.startsWith("#/models") && M.skinHost && M.skinHost.home()) { location.replace(M.skinHost.home()); return; }
    if (r.view === "home") { location.replace(M.modelsHash(M.modelsView(storage()))); return; }
    if (r.view === "redirect") {                // 0.23.0, 0.24.0 (D5), 0.25.0: an old link, replaced once
      location.replace(r.to);                   // review m3: before the pane is touched, so nothing flashes
      return;
    }
    // 0.24.0 (review m3), 0.25.0: the catalogue pane only on Models views; its keys (/ search, j/k) do
    // nothing elsewhere; showing it again repaints the virtual list drawn while hidden
    const hide = M.catalogueHidden(r.view), wasHidden = document.body.classList.contains("no-catalogue");
    document.body.classList.toggle("no-catalogue", hide);
    if (wasHidden && !hide) paintRows();
    paintSwitch(r.view);
    if (r.view === "skin") { setNav("skin"); work(); M.skinHost.show(); return; }
    if (M.skinHost) M.skinHost.hide();
    if (r.view === "map") {
      if (!st.models.length) return showEmpty();
      setNav("models");
      const w = work();
      M.map.mount(w, ctx, st.models, r.id || st.sel, st.catDoc);
      refocusSwitch();
      return;
    }
    if (r.view === "list") {                   // 0.25.0: the List (was the Workbench, #/work)
      if (r.special) {                         // 0.24.0: #/models/list/special[/<id>] sets the Special filter once
        const opts = M.specialOptions(st.catDoc), want = r.special;
        st.filter.special = M.specialValue(opts, want);
        paintSpecial();
        renderCatalogue();
        if (st.filter.special !== want) $("cat-note").textContent = "no model in this catalogue has that special category: showing any special";   // review m3: never blanks another note
        M.openPane("catalogue");                 // review n1: the filter it set is visible
        history.replaceState(null, "", "#/models/list");         // 0.24.0 review m4, 0.25.0 review m2: not left stale
      }
      st.switchFocus = null;                   // the List never moves the focus off the switch
      if (st.sel) return openModel(st.sel, st.tab);
      if (!st.models.length) return showEmpty();
      return openModel(st.models[0].model_id, "overview");
    }
    if (r.view === "error") return showMessage(r.error);
    if (r.view === "resolve") {
      const x = await api("GET", "/api/resolve?prefix=" + encodeURIComponent(r.prefix));
      if (x.status === 200 && x.data.model_id) { location.replace(M.modelHash(x.data.model_id, r.tab)); return; }
      return showMessage(M.resolveText(x.status === 200 ? x.data : null));
    }
    if (r.view === "model") return openModel(r.id, r.tab);
    if (r.view === "compare") {
      setNav("models");
      st.sel = r.a; st.second = r.b; paintRows();
      return M.showCompare(work(), r.a, r.b, ctx);
    }
    if (r.view === "new") {                     // 0.7.0 (N1): New analysis
      if (M.newAnalysis.keepOpen(r.mode)) return;         // 0.43.0: #/new on the open page keeps the form
      setNav("new");
      return M.newAnalysis.mount(work(), r.mode);
    }
    if (r.view === "discover") {                // 0.24.0: Endpoints and hosts, Free models, Watchlist
      setNav("discover");
      return M.discover.mount(work(), ctx, r.tab, r.sub);
    }
    if (r.view === "monitor") {                 // 0.29.0: Proxy (0.20.0's view, nested) and Drift & triage
      setNav("monitor");
      return M.monitor.mount(work(), ctx, r.tab);
    }
    if (r.view === "prompts") {                 // 0.19.0: prompt sets (list, editor, remove)
      setNav("prompts");
      return M.promptsView.mount(work());
    }
    if (r.view === "status") {                  // 0.23.0: the old start page
      setNav("status");
      return M.advanced.showStatus(work());
    }
    if (r.view === "commands") {                // 0.23.0: Advanced is Commands in the UI
      setNav("adv");
      const values = st.prefill; st.prefill = null;
      return M.advanced.mount(work(), r.path, values);
    }
  }

  // ---------------------------------------------------------------- analysis panel (one slot; waits are long-polls)
  function kvTable(obj) {
    const tb = el("table", { class: "kv" });
    for (const [k, v] of Object.entries(obj || {})) {
      if (v && typeof v === "object" && !Array.isArray(v) && v.list !== undefined && v.total !== undefined) continue;
      if (k === "tensors" && Array.isArray(v)) continue;                      // shown as its own table below
      tb.append(el("tr", {}, el("th", { text: show(k, 80) }), el("td", { text: show(v, 4000) })));
    }
    return tb;
  }

  async function analysisPanel(box, kind, id, opts) {
    let panel = box.querySelector(".analysis[data-tab='" + kind + "']");
    if (!panel) { panel = el("div", { class: "panel analysis", "data-tab": kind }); box.append(panel); }
    const q = opts.other ? "&other_model_id=" + opts.other : "";
    if (!opts.peek) {
      const body = { kind, model_id: id, refresh: Boolean(opts.refresh) };
      if (opts.other) body.other_model_id = opts.other;
      if (kind === "inspect" && $("no-spectral") && $("no-spectral").checked) body.options = { no_spectral: true };
      const s = await api("POST", "/api/analysis", body);
      if (s.status === 429) {
        clear(panel).append(el("p", { class: "warn", text: "waiting: " + show(s.data.busy, 200) + " is running" }),
          el("button", { type: "button", text: "Retry", onclick: () => analysisPanel(box, kind, id, opts) }));
        return;
      }
      if (s.status !== 200) { clear(panel).append(el("p", { class: "bad", text: show(s.data.error) })); return; }
    }
    M.loading(panel, kind, { label: kind + ": running…" });      // 0.28.1: the small lens with the panel's wording
    let d;
    for (;;) {
      const g = await api("GET", "/api/model/" + id + "/analysis/" + kind + "?wait=25" + q);
      if (g.status !== 200) { clear(panel).append(el("p", { class: "bad", text: show(g.data.error) })); return; }
      d = g.data;
      if (d.state !== "running") break;
      const pre = panel.querySelector("pre") || panel.appendChild(el("pre"));   // 0.28.1 (review m1): the lens stays, the progress updates in place
      pre.textContent = show((d.progress || []).join("\n"), 4000);
    }
    clear(panel);
    if (d.state === "none") return;
    const rerun = el("button", { type: "button", text: "Re-run", onclick: () => analysisPanel(box, kind, id, Object.assign({}, opts, { peek: false, refresh: true })) });
    panel.append(el("h3", { text: kind }), el("p", { class: "muted" }, "as of " + show(d.as_of, 40) + (d.state === "stale" ? " (the model changed since: re-run)" : "") + " · ", el("code", { text: show(d.cmdline, 400) }), " ", rerun));
    if (d.state === "error") { panel.append(el("p", { class: "bad", text: show(d.error) }), d.stderr ? el("pre", { text: show(d.stderr, 8000) }) : ""); return; }
    const sum = d.summary;
    if (sum && typeof sum === "object" && !Array.isArray(sum)) {
      panel.append(kvTable(sum));
      for (const [k, v] of Object.entries(sum)) if (v && typeof v === "object" && v.list !== undefined) panel.append(await listView(id, kind, k, v.total, q));
      for (const [k, v] of Object.entries(sum)) if (Array.isArray(v) && k === "tensors") panel.append(M.sortable(M.renderTensorRows(el, v), v, M.TENSOR_SORT));
    } else panel.append(el("pre", { text: show(sum, 20000) }));
  }

  async function listView(id, kind, name, total, q) {
    const wrap = el("div", { class: "listview" });
    const tensors = name === "tensors", heads = { by: null };       // the tensors sort by their headers, on the server (all pages)
    const sort = tensors ? null : el("select", { "aria-label": "sort " + name }, el("option", { value: "", text: "stored order" }),
      ["name", "-numel", "layer", "-fro_norm", "-abs_max", "-spectral_norm"].map((s) => el("option", { value: s, text: s })));
    let offset = 0, gen = 0;
    const body = el("div"), info = el("span", { class: "muted" }), bad = el("p", { class: "bad", hidden: true });
    const prev = el("button", { type: "button", text: "◀" }), next = el("button", { type: "button", text: "▶" });
    // draws the page at `off`; a failed read keeps the page, its sort and its headers, and only the newest press is drawn
    async function load(off, order) {
      const g = ++gen, by = tensors ? M.tensorSortKey(order) : sort.value;
      const r = await api("GET", "/api/model/" + id + "/analysis/" + kind + "?list=" + encodeURIComponent(name) + "&offset=" + off + "&limit=200" + (by ? "&sort=" + encodeURIComponent(by) : "") + q);
      if (g !== gen) return false;
      const p = r.status === 200 ? r.data.page : null;
      bad.hidden = Boolean(p);
      if (!p) { bad.textContent = show(r.data.error || "this result is no longer kept: re-run"); return false; }
      offset = off; heads.by = order;
      clear(body);
      info.textContent = name + ": " + (p.offset + 1) + "–" + (p.offset + p.items.length) + " of " + p.total;
      body.append(tensors ? M.sortable(M.renderTensorRows(el, p.items), p.items, M.TENSOR_SORT, { state: heads, paged: true, before: sortPages }) : el("pre", { text: show(p.items.map((x) => JSON.stringify(x)).join("\n"), 40000) }));
      prev.disabled = p.offset === 0; next.disabled = p.offset + p.items.length >= p.total;
      return true;
    }
    async function sortPages(order) {
      const key = (order || heads.by).key;
      if (await load(0, order)) M.focusSort(body, key);
      return false;
    }
    prev.addEventListener("click", () => load(Math.max(0, offset - 200), heads.by));
    next.addEventListener("click", () => load(offset + 200, heads.by));
    if (sort) sort.addEventListener("change", () => load(0, null));
    wrap.append(el("div", { class: "actions" }, el("strong", { text: name + " (" + total + ")" }), sort, prev, next, info), bad, body);
    await load(0, null);
    return wrap;
  }

  // ---------------------------------------------------------------- boot
  async function boot() {
    M.loading($("work"), "the catalogue", { screen: true });     // 0.28.0: the lens until the first view is drawn
    M.consoleInit();
    M.historyInit();                           // 0.7.0 (N2): the console's History tab
    M.shellInit();                             // 0.7.0 (N3): the shell line
    if (M.runButton) M.runButton.init();             // 0.26.0: the Plan first switch
    if (M.header) M.header.init(document, window);   // 0.23.0: the local-only badge (/api/start once)
    if (M.settings) M.settings.init(document, window);   // 0.53.0: the Settings panel
    const replayBtn = $("brand-replay");       // 0.13.0 (S1/S3): the brand replays the splash (native click only)
    if (replayBtn) {
      replayBtn.setAttribute("title", M.brandTitle(""));
      replayBtn.addEventListener("click", () => { M.replaySplash(replayBtn, document, window); });
    }
    $("cat-list").addEventListener("click", onRowClick);
    // owner (2026-11-29): hovering a model row highlights and enlarges it on the map when the map is the active view
    const catHover = (id) => { if (M.map && M.map.catHover && M.map.isMounted()) M.map.catHover(id); };
    $("cat-list").addEventListener("mouseover", (ev) => {
      const li = ev.target.closest && ev.target.closest("li[data-id]");
      const id = li ? li.getAttribute("data-id") : null;
      catHover(M.isModelId(id) ? id : null);
    });
    $("cat-list").addEventListener("mouseleave", () => catHover(null));
    $("cat-list").addEventListener("contextmenu", onRowMenu);
    $("cat-list").addEventListener("scroll", paintRows);
    $("search").addEventListener("input", () => { st.filter.q = $("search").value; renderCatalogue(); });
    $("f-kind").addEventListener("change", () => { st.filter.kind = $("f-kind").value; renderCatalogue(); });
    $("f-family").addEventListener("change", () => { st.filter.family = $("f-family").value; renderCatalogue(); });
    $("f-special").addEventListener("change", () => { st.filter.special = $("f-special").value; renderCatalogue(); });   // 0.24.0
    $("f-hostgroup").addEventListener("change", () => { st.filter.hostGroup = $("f-hostgroup").value; renderCatalogue(); });   // 0.48.0
    $("cat-dups").addEventListener("click", () => { st.filter.dups = !st.filter.dups; paintDupChip(); renderCatalogue(); });   // 0.17.0
    $("cat-dedupe").addEventListener("click", () => dedupe(null));
    paintSort();                                     // 0.32.0: the date sort, kept in localStorage
    $("f-sort").addEventListener("change", () => { setSort(M.sortWith(st.sort, $("f-sort").value)); });
    $("f-sort-dir").addEventListener("click", () => { setSort(M.sortToggle(st.sort)); });
    $("f-lineage").addEventListener("change", () => { st.lineage = $("f-lineage").checked; renderCatalogue(); });
    $("f-group").addEventListener("change", () => { st.group = $("f-group").checked; renderCatalogue(); });
    $("cat-all").addEventListener("click", () => setAll(M.allButton(st.rows).open));
    $("cat-list").addEventListener("keydown", onListKey);
    $("cat-collapse").addEventListener("click", () => M.togglePaneNamed("catalogue"));      // 0.6.0 (P2)
    M.applyPanes();
    initSwitch();                              // 0.25.0
    document.addEventListener("keydown", (e) => {
      const a = M.keyAction(M.fromEvent(e));
      if (!a) return;
      if (M.catalogueKeyOff(a.action, M.parseHash(location.hash).view)) return;   // 0.24.0 (review M2): no hidden pane's keys
      // 0.6.0 (P1): preventDefault only when the palette opens or closes (Ctrl-K's browser binding otherwise stays)
      if (a.action === "palette") { e.preventDefault(); M.togglePalette(); }
      // 0.34.2: on the Map view p probes the selected model and h / ? open or close
      // the map's help, wherever focus is (the map's own handler takes them first while it has focus)
      else if (a.action === "mapProbe") { e.preventDefault(); if (M.map && M.map.isMounted()) M.map.probeSelected(); }
      else if (a.action === "mapHelp") { e.preventDefault(); if (M.map && M.map.isMounted()) M.map.toggleHelp(); }
      else if (a.action === "closePalette") { e.preventDefault(); M.closePalette(); }
      else if (a.action === "pane") {                     // 0.6.0 (P2): the current view's side pane
        e.preventDefault();
        M.togglePaneNamed(M.paneForView(M.parseHash(location.hash).view));
      }
      else if (a.action === "search") { e.preventDefault(); M.openPane("catalogue"); $("search").focus(); }
      else if (a.action === "next") move(1);
      else if (a.action === "prev") move(-1);
      else if (a.action === "toggleConsole") { e.preventDefault(); M.toggleConsole(); }    // 0.5.0 (A4)
      else if (a.action === "modelsView") {              // 0.25.0: v = Map ↔ List on Models views (saved)
        const to = M.toggleTarget(M.parseHash(location.hash).view);
        if (to) { e.preventDefault(); chooseModelsView(to === M.modelsHash("map") ? "map" : "list"); }
      }
      else if (a.action === "newAnalysis") { e.preventDefault(); location.hash = "#/new"; }  // 0.23.0
      else if (a.action === "settings" && M.settings) { e.preventDefault(); M.settings.toggle(); }   // 0.53.0
      else if (a.action === "blur" && e.target && typeof e.target.blur === "function") e.target.blur();
      else if (a.action === "theme" && M.toggleTheme) M.toggleTheme();
      else if (a.action === "compare" && st.sel && st.second) location.hash = M.compareHash(st.sel, st.second);
      else if (a.action === "tab" && st.model) {
        const t = M.tabByNumber(st.model.kind, st.modify.loaded, a.n, st.model.opaque === true);
        if (t) location.hash = M.modelHash(st.model.model_id, t);
      }
    });
    window.addEventListener("hashchange", route);
    // 0.5.0 (A2): the logo's title names the core and mll-gui (an attribute; the in-process /api/tree, never doctor)
    const v = await M.advanced.loadTree();
    $("brand").setAttribute("title", M.advanced.versionTitle(v));
    if (replayBtn) replayBtn.setAttribute("title", M.brandTitle(M.advanced.versionTitle(v)));
    const ms = await api("GET", "/api/modify/status");
    if (ms.status === 200) st.modify = ms.data;
    await reloadCatalogue();
    if (M.skinHost) {                          // 0.55.0: before the first view, so a chosen skin is what opens
      await M.skinHost.init({ ids: ctx.ids, row: ctx.row, version: () => st.version, reload: reloadCatalogue });
    }
    route();
  }

  M.workspace = { st, openModel, route, analysisPanel, paintRows, setAll };    // 0.6.0: paintRows, setAll (palette)
  document.addEventListener("DOMContentLoaded", boot);
})(window);
