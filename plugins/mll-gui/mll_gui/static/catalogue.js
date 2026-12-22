// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.2.0: the catalogue pane: search and filters, the lineage tree (children under parents; a removed parent,
// a cycle or a chain deeper than MAX_DEPTH is marked and never followed), a virtual list, and N2 reloads.
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};
  const MAX_DEPTH = 64;

  function filterModels(models, f) {
    const q = String((f && f.q) || "").trim().toLowerCase();
    return (models || []).filter((m) => {
      if (f && f.kind && m.kind !== f.kind) return false;
      if (f && f.family && m.family !== f.family) return false;
      if (f && f.special) {                    // 0.24.0: "*" = any special category, else that category id
        const sp = Array.isArray(m.special) ? m.special : [];
        if (f.special === "*" ? !sp.length : !sp.includes(f.special)) return false;
      }
      if (f && f.hostGroup && !M.inHostGroup(m, f.hostGroup)) return false;   // 0.48.0
      if (f && f.only && !inOnly(m, f.only)) return false;   // 0.35.0: opened from Discover (an endpoint, unlisted)
      if (!q) return true;
      return [m.model_id, m.name, m.family, m.location, m.display_label, m.display_id].some((v) => String(v || "").toLowerCase().includes(q));
    });
  }

  // 0.35.0: the Models list opened from Discover, filtered to the saved models at one endpoint
  // (`loc` = the server's location_key of that endpoint; catalogue rows carry theirs) or to those not in a list
  // (`except` = model IDs, e.g. the watchlist's rows: its "no match" count). Null for anything else.
  function listOnly(spec) {
    const s = spec && typeof spec === "object" ? spec : {};
    const label = typeof s.label === "string" ? s.label : "";
    if (typeof s.loc === "string" && s.loc) return { loc: s.loc, label };
    if (Array.isArray(s.except)) return { except: new Set(s.except.filter(isId)), label };
    return null;
  }
  function isId(v) { return typeof v === "string" && /^[0-9a-f]{12}$/.test(v); }
  function inOnly(m, o) {
    if (o.loc) return m.location_key === o.loc;
    if (o.except) return !o.except.has(m.model_id);
    return true;
  }
  // the line above the list while such a filter is on
  function onlyNote(o, n) {
    if (!o) return "";
    const what = o.loc ? "saved at " + M.show(o.label || o.loc, 200) : M.show(o.label || "not in that list", 200);
    return n + (n === 1 ? " model " : " models ") + what + ".";
  }

  // rows [{model, depth, mark}] in display order; iterative (a 1000-deep chain never recurses)
  function buildTree(models, opts) {
    const list = models || [];
    if (opts && opts.lineage === false) {
      return list.map((m) => ({ model: m, depth: 0, mark: m.parent_missing ? "(removed)" : null }));
    }
    const byId = new Map(list.map((m) => [m.model_id, m]));
    const kids = new Map();
    const roots = [];
    for (const m of list) {
      const p = m.parent_model_id;
      if (p && byId.has(p) && p !== m.model_id) {
        if (!kids.has(p)) kids.set(p, []);
        kids.get(p).push(m);
      } else {
        roots.push(m);
      }
    }
    const rows = [];
    const placed = new Set();
    function place(start) {
      const stack = [[start, 0]];
      while (stack.length) {
        const [m, depth] = stack.pop();
        if (placed.has(m.model_id)) { rows.push({ model: m, depth, mark: "…(cycle)" }); continue; }
        placed.add(m.model_id);
        const children = kids.get(m.model_id) || [];
        let mark = m.parent_missing ? "(removed)" : null;
        if (depth >= MAX_DEPTH && children.length) mark = "…(deeper)";
        rows.push({ model: m, depth, mark });
        if (depth >= MAX_DEPTH) continue;
        for (let i = children.length - 1; i >= 0; i--) stack.push([children[i], depth + 1]);
      }
    }
    for (const r of roots) place(r);
    // what is left sits only on cycles: one row each, marked, nothing followed
    for (const m of list) {
      if (!placed.has(m.model_id)) { placed.add(m.model_id); rows.push({ model: m, depth: 0, mark: "…(cycle)" }); }
    }
    return rows;
  }

  function virtualWindow(total, scrollTop, rowH, viewH) {
    const start = Math.max(0, Math.floor(scrollTop / rowH) - 5);
    const end = Math.min(total, Math.ceil((scrollTop + viewH) / rowH) + 5);
    return { start: Math.min(start, total), end };
  }

  function acceptAnswer(appliedSeq, answerSeq) { return answerSeq > appliedSeq; }

  // 0.4.2 (G6): the newest of several overlapping loads wins: each start() returns a check that stays true only until
  // the next start(), so a late reply of an older load (a model left with j/k) is dropped, never painted
  function latestOnly() {
    let seq = 0;
    return function start() { const mine = ++seq; return () => mine === seq; };
  }

  // N2: at most one request in flight per list; a reload asked for meanwhile runs once after it; answers older than
  // the newest applied are dropped; a non-200 keeps the last good list and says so
  function makeReloader(fetchFn, apply, onError) {
    let inFlight = null, queued = false, seq = 0, applied = 0;
    async function runOnce() {
      const mine = ++seq;
      let r;
      try { r = await fetchFn(); } catch (e) { r = { status: 0, data: {} }; }
      if (r.status === 200) {
        if (acceptAnswer(applied, mine)) { applied = mine; apply(r.data); }
      } else {
        onError("list not refreshed (HTTP " + r.status + ")");
      }
    }
    function reload() {
      if (inFlight) { queued = true; return inFlight; }
      inFlight = (async () => {
        try {
          await runOnce();
          while (queued) { queued = false; await runOnce(); }
        } finally { inFlight = null; }
      })();
      return inFlight;
    }
    return reload;
  }

  // ---------------------------------------------------------------- 0.3.0: groups
  const CLOSED_KEY = "mll-gui.catalogue.closed";
  const MAX_CLOSED = 500;
  const DEFAULT_PORT = { https: "443", http: "80" };
  const URL_RE = /^([a-z][a-z0-9+.-]*):\/\/([^/?#]*)([^?#]*)/i;

  // base URL → group label: no user info, the https scheme and default ports dropped, host lower-case, no trailing `/`
  function endpointLabel(location) {
    const mt = URL_RE.exec(String(location || ""));
    if (!mt) return null;
    const scheme = mt[1].toLowerCase();
    let auth = mt[2];
    const at = auth.lastIndexOf("@");
    if (at >= 0) auth = auth.slice(at + 1);
    let host = auth, port = "";
    const v6 = /^(\[[^\]]*\])(?::(\d*))?$/.exec(auth);
    if (v6) { host = v6[1]; port = v6[2] || ""; }
    else { const c = auth.lastIndexOf(":"); if (c >= 0) { host = auth.slice(0, c); port = auth.slice(c + 1); } }
    host = host.toLowerCase();
    if (!host) return null;
    if (port === DEFAULT_PORT[scheme]) port = "";
    const path = mt[3].replace(/\/+$/, "");
    return (scheme === "https" ? "" : scheme + "://") + host + (port ? ":" + port : "") + path;
  }

  // a file's folder as [root, ...segments] (root "/" or "~"), or null
  function folderOf(location, home) {
    const s = String(location || "");
    const cut = s.lastIndexOf("/");
    if (cut < 0 || !s.startsWith("/")) return null;
    const dir = s.slice(0, cut);
    const h = String(home || "").replace(/\/+$/, "");
    if (h && (dir === h || dir.startsWith(h + "/"))) return ["~"].concat(dir.slice(h.length).split("/").filter(Boolean));
    return ["/"].concat(dir.split("/").filter(Boolean));
  }

  function joinLabel(prefix, name) {
    if (!prefix) return name;
    return prefix === "/" ? "/" + name : prefix + "/" + name;
  }

  function providerOf(models) {
    const seen = new Map();
    for (const m of models) if (m.provider && m.provider.name) seen.set(String(m.provider.name), m.provider);
    if (seen.size === 1) { const p = Array.from(seen.values())[0]; return { provider: p, text: M.show(p.name, 80) + " (" + M.show(p.kind, 20) + ")" }; }
    return seen.size ? { provider: null, text: seen.size + " providers" } : { provider: null, text: null };
  }

  // rows of group nodes and model rows; iterative throughout (a 3000-deep folder never recurses)
  function groupRows(models, opts) {
    const o = opts || {};
    // 0.4.2 (G1): during a search every group starts open; toggles then change only that search's view (viewClosed)
    const closed = o.searching ? (o.viewClosed || new Set()) : (o.closed || new Set());
    const lineage = o.lineage !== false;
    const list = models || [];
    const eps = new Map(), epOther = [], fileOther = [];
    const froot = { name: "", full: "", models: [], kids: new Map() };
    for (const m of list) {
      if (m.kind === "endpoint") {
        const l = endpointLabel(m.location);
        if (l === null) epOther.push(m); else { if (!eps.has(l)) eps.set(l, []); eps.get(l).push(m); }
      } else {
        const segs = folderOf(m.location, o.home);
        if (!segs) { fileOther.push(m); continue; }
        let node = froot;
        for (const seg of segs) {
          if (!node.kids.has(seg)) node.kids.set(seg, { name: seg, full: joinLabel(node.full, seg), models: [], kids: new Map() });
          node = node.kids.get(seg);
        }
        node.models.push(m);
      }
    }
    // display groups: each {key, label, full, depth, models, kids[]} in order; the root ("/" or "~") is merged into
    // its children's labels, and a folder with one child folder and no models of its own is merged with that child
    const groupOf = new Map();
    function collapse(node, label) {
      let n = node, l = label;
      while (!n.models.length && n.kids.size === 1) { n = Array.from(n.kids.values())[0]; l = joinLabel(l, n.name); }
      return { node: n, label: l };
    }
    const byLabel = (a, b) => (a.label < b.label ? -1 : a.label > b.label ? 1 : 0);
    function fileGroups() {
      const tops = [];
      for (const root of Array.from(froot.kids.values()).sort((a, b) => (a.name < b.name ? -1 : 1))) {
        if (root.models.length) tops.push({ label: root.name, node: { name: root.name, full: root.full, models: root.models, kids: new Map() } });
        for (const k of root.kids.values()) tops.push(collapse(k, joinLabel(root.name, k.name)));
      }
      return tops.sort(byLabel);
    }
    const tree = [];   // flat list of groups in display order with depth
    function pushFolders(tops, depth) {
      const stack = tops.slice().reverse().map((t) => [t, depth]);
      while (stack.length) {
        const [t, d] = stack.pop();
        const g = { kind: "f", label: t.label, full: t.node.full, depth: d, models: t.node.models, count: 0, sub: [] };
        tree.push(g);
        for (const m of g.models) groupOf.set(m.model_id, g.full);
        const kids = Array.from(t.node.kids.values()).map((k) => collapse(k, k.name)).sort(byLabel);
        for (let i = kids.length - 1; i >= 0; i--) stack.push([kids[i], d + 1]);
      }
    }
    const rows = [];
    const sections = [];
    const epCount = list.filter((m) => m.kind === "endpoint").length;
    if (epCount) {
      const groups = Array.from(eps.keys()).sort().map((l) => ({ kind: "e", label: l, full: l, depth: 1, models: eps.get(l) }));
      if (epOther.length) groups.push({ kind: "e", label: "(other)", full: "(other)", depth: 1, models: epOther });
      for (const g of groups) for (const m of g.models) groupOf.set(m.model_id, g.full);
      sections.push({ key: "top:endpoints", label: "Endpoints", count: epCount, groups });
    }
    if (list.length - epCount) {
      pushFolders(fileGroups(), 1);
      if (fileOther.length) {
        tree.push({ kind: "f", label: "(other)", full: "(other)", depth: 1, models: fileOther });
        for (const m of fileOther) groupOf.set(m.model_id, "(other)");
      }
      // subtree counts: a group's own models plus its child groups' counts; one backward pass (0.4.2, G3: a deep
      // chain is linear), acc[d] = the counts of the depth-d groups seen since the last shallower one
      const acc = [];
      for (let i = tree.length - 1; i >= 0; i--) {
        const d = tree[i].depth;
        tree[i].count = tree[i].models.length + (acc[d + 1] || 0);
        acc[d + 1] = 0;
        acc[d] = (acc[d] || 0) + tree[i].count;
      }
      sections.push({ key: "top:files", label: "Files", count: list.length - epCount, groups: tree });
    }
    for (const sec of sections) {
      const open = !closed.has(sec.key);
      rows.push({ type: "group", n: rows.length, key: sec.key, label: sec.label, full: sec.label, depth: 0, count: sec.count, open, provider: null, providerText: null });
      if (!open) continue;
      let hideBelow = Infinity;
      for (const g of sec.groups) {
        if (g.depth > hideBelow) continue;
        hideBelow = Infinity;
        const key = g.kind + ":" + g.full;
        const gopen = !closed.has(key);
        const pv = g.kind === "e" ? providerOf(g.models) : { provider: null, text: null };
        rows.push({ type: "group", n: rows.length, key, label: g.label, full: g.full, depth: g.depth, count: g.count !== undefined ? g.count : g.models.length,
                    open: gopen, provider: pv.provider, providerText: pv.text,
                    hostTag: g.kind === "e" && M.hostGroupTag ? M.hostGroupTag(g.models) : "" });     // 0.48.0
        if (!gopen) { hideBelow = g.depth; continue; }
        for (const r of buildTree(g.models, { lineage })) {
          const p = r.model.parent_model_id;
          const pg = p && groupOf.get(p);
          const note = lineage && pg && pg !== g.full && p !== r.model.model_id ? "↖ parent in " + pg : null;
          rows.push({ model: r.model, depth: g.depth + 1 + r.depth, lin: r.depth, mark: r.mark, note });
        }
      }
    }
    return rows;
  }

  // 0.4.2 (G3): aria-setsize/aria-posinset of every row among its siblings (the rows at its depth under the same
  // nearest shallower row), in one pass with a stack of open levels: linear in the row count, never per paint
  function withPositions(rows) {
    const stack = [];
    const close = (lv) => { for (let k = 0; k < lv.members.length; k++) { lv.members[k].setsize = lv.members.length; lv.members[k].posinset = k + 1; } };
    for (const r of rows) {
      while (stack.length && stack[stack.length - 1].depth > r.depth) close(stack.pop());
      const top = stack[stack.length - 1];
      if (top && top.depth === r.depth) top.members.push(r); else stack.push({ depth: r.depth, members: [r] });
    }
    while (stack.length) close(stack.pop());
    return rows;
  }

  // Group off = 0.2.4's rows (0.4.2: plus setsize/posinset)
  function catalogueRows(models, opts) {
    const o = opts || {};
    if (o.group === false) return withPositions(buildTree(models, { lineage: o.lineage !== false }));
    return withPositions(groupRows(models, o));
  }

  // 0.4.2 (G1): the tree's open/closed state `t` = {closed: the stored Set, view: null | the current search's Set}.
  // A search starts with every group open (a fresh view); toggles and Collapse/Expand all during a search change only
  // the view, never `closed` or storage; clearing the search drops the view and the stored state shows again.
  function treeSearch(t, searching) {
    if (searching && !t.view) t.view = new Set();
    if (!searching) t.view = null;
  }

  // G2: re-closing a key moves it to the end (the newest), so a trimmed list keeps the most recently closed
  function treeToggle(t, key, open, storage) {
    const set = t.view || t.closed;
    set.delete(key);
    if (!open) set.add(key);
    if (!t.view) saveClosed(storage, t.closed);
  }

  function treeSetAll(t, open, keys, storage) {
    const set = open ? new Set() : new Set(keys || []);
    if (t.view) { t.view = set; return; }
    t.closed = set;
    saveClosed(storage, t.closed);
  }

  // 0.5.0 (A3): the one open/close-all button: "Expand all" while any shown group is closed, else "Collapse all";
  // `open` is what a click does (treeSetAll's argument)
  function allButton(rows) {
    const closed = (rows || []).some((r) => r.type === "group" && !r.open);
    return closed ? { label: "Expand all", open: true } : { label: "Collapse all", open: false };
  }

  function stepCursor(rows, i, delta) {
    if (!rows.length) return -1;
    if (i < 0) return delta > 0 ? 0 : rows.length - 1;
    return Math.max(0, Math.min(rows.length - 1, i + delta));
  }

  // the index of the group row a row sits in (-1 for a top node)
  function parentGroup(rows, i) {
    const d = rows[i] ? rows[i].depth : 0;
    for (let j = i - 1; j >= 0; j--) if (rows[j].type === "group" && rows[j].depth < d) return j;
    return -1;
  }

  function allGroupKeys(models, opts) {
    return groupRows(models, Object.assign({}, opts, { closed: new Set(), searching: false }))
      .filter((r) => r.type === "group").map((r) => r.key);
  }

  function loadClosed(storage) {
    try {
      const v = JSON.parse(storage.getItem(CLOSED_KEY) || "[]");
      if (!Array.isArray(v)) return new Set();
      return new Set(v.filter((x) => typeof x === "string").slice(-MAX_CLOSED));      // 0.4.2 (G2): the newest
    } catch (e) { return new Set(); }
  }

  function saveClosed(storage, closed) {
    if (!storage) return;
    try { storage.setItem(CLOSED_KEY, JSON.stringify(Array.from(closed).slice(-MAX_CLOSED))); } catch (e) { /* all open next time */ }
  }

  // element ids for aria-activedescendant: groups by their place in the rows (never their label: it can be long or
  // hold any character), models by a valid ID
  function rowId(row) {
    if (row.type === "group") return "cg-" + (Number.isInteger(row.n) ? row.n : 0);
    return "cm-" + (M.isModelId(row.model.model_id) ? row.model.model_id : "x");
  }

  function renderGroupRow(h, row, st) {
    const sub = [row.hostTag, row.providerText].filter(Boolean).join(" · ");       // 0.48.0: the host group first (the pane cuts the end)
    return h("li", { class: ["row", "group", st && st.cursor ? "cur" : ""].filter(Boolean).join(" "), role: "treeitem",
                     id: rowId(row), "aria-expanded": row.open ? "true" : "false", "aria-level": String(row.depth + 1),
                     "aria-setsize": row.setsize ? String(row.setsize) : null, "aria-posinset": row.posinset ? String(row.posinset) : null,
                     title: M.show(row.full, 300) + (row.hostTag ? "\n" + sub : "") },
      h("span", { class: "indent d" + Math.min(row.depth, 8), text: row.open ? "▾" : "▸" }),
      h("span", { class: "nm", text: M.show(row.label, 160) + " (" + row.count + ")" }),
      h("span", { class: "id", text: sub }));
  }

  // 0.43.0 (C): the 300 px pane fits about 22 characters after the badges: a public listing is its host alone there
  function nameOf(m) {
    const d = M.displayName(m, m.family), p = M.nameProps(d, "nm", 120);
    return d.id ? Object.assign(p, { text: M.show(M.shortId(d.id, 24), 24) }) : p;
  }
  function renderCatalogueRow(h, row, st) {
    const m = row.model;
    const cls = ["row", st && st.selected ? "sel" : "", st && st.second ? "sel2" : "", st && st.cursor ? "cur" : ""].filter(Boolean).join(" ");
    const lin = row.lin !== undefined ? row.lin : row.depth;
    const tail = (row.mark ? "  " + M.show(row.mark, 40) : "") + (row.note ? "  " + M.show(row.note, 120) : "");
    return h("li", { class: cls, role: "treeitem", id: rowId(row), "aria-selected": st && st.selected ? "true" : "false",
                     "aria-level": String(row.depth + 1), "data-id": M.isModelId(m.model_id) ? m.model_id : "",
                     "aria-setsize": row.setsize ? String(row.setsize) : null, "aria-posinset": row.posinset ? String(row.posinset) : null,
                     title: M.show(m.location, 300) + (M.specialTitle ? M.specialTitle(m) : "") + (M.hostGroupTitle ? M.hostGroupTitle(m) : "") },
      h("span", { class: "indent d" + Math.min(row.depth, 8), text: lin ? "└" : "" }),
      h("span", { class: "kind", text: M.show(m.kind, 20) }),
      M.monoBadge ? M.monoBadge(h, m) : null,                // 0.7.0 (N4): aria-hidden; the name stays in the text
      h("span", nameOf(m)),    // 0.28.0: the "public listing" label
      h("span", { class: "id", text: M.show(m.model_id, 40) + tail + (row.date ? "  · " + row.date : "") }),
      // 0.35.0: the input icons, only when something is known (st.sv: a test's SVG builder)
      Array.isArray(m.inputs) && m.inputs.length ? M.inputIcons(h, (st && st.sv) || M.svgEl, m.inputs) : null);
  }

  // 0.32.0: sort the list by a stored date. "updated" = the profile's updated_at (its last
  // save: the catalogue's order until now), "added" = its created_at (when it was first saved). Never another date.
  // Stable: equal dates keep the catalogue's order; a model with no readable date goes last in both directions.
  const SORT_KEY = "mll-gui.catalogue.sort";
  const SORT_DEFAULT = "updated-desc";
  const SORT_FIELDS = { updated: { prop: "updated_at", word: "last updated", day: "updated" },
                        added: { prop: "created_at", word: "added", day: "added" } };
  const SORT_KEYS = ["updated-desc", "updated-asc", "added-desc", "added-asc"];

  function sortParts(key) {
    const k = SORT_KEYS.includes(key) ? key : SORT_DEFAULT;
    const i = k.lastIndexOf("-");
    return { field: k.slice(0, i), dir: k.slice(i + 1) };
  }
  function sortWith(key, field) {
    return Object.prototype.hasOwnProperty.call(SORT_FIELDS, field) ? field + "-" + sortParts(key).dir : sortParts(key).field + "-" + sortParts(key).dir;
  }
  function sortToggle(key) { const p = sortParts(key); return p.field + "-" + (p.dir === "desc" ? "asc" : "desc"); }
  function sortText(key) {
    const p = sortParts(key);
    return SORT_FIELDS[p.field].word + ", " + (p.dir === "desc" ? "newest" : "oldest") + " first";
  }
  function sortDirLabel(dir) { return dir === "asc" ? "↑ Oldest first" : "↓ Newest first"; }
  function dateValue(v) {
    if (typeof v !== "string" || !/^\d{4}-\d{2}-\d{2}/.test(v)) return null;
    const t = Date.parse(v);
    return Number.isFinite(t) ? t : null;
  }
  function sortModels(models, key) {
    const list = Array.isArray(models) ? models.slice() : [];
    if (!SORT_KEYS.includes(key)) return list;
    const p = sortParts(key), prop = SORT_FIELDS[p.field].prop, sign = p.dir === "desc" ? -1 : 1;
    const keyed = list.map((m, i) => ({ m, i, t: dateValue(m && m[prop]) }));
    keyed.sort((a, b) => {
      if (a.t === null || b.t === null) return a.t === null && b.t === null ? a.i - b.i : a.t === null ? 1 : -1;
      return a.t !== b.t ? sign * (a.t - b.t) : a.i - b.i;
    });
    return keyed.map((x) => x.m);
  }
  // the row's date for the chosen sort ("added 2026-12-01"), "" when the stored value is missing or unreadable
  function sortDate(m, key) {
    const f = SORT_FIELDS[sortParts(key).field];
    const v = m ? m[f.prop] : null;
    return dateValue(v) === null ? "" : f.day + " " + v.slice(0, 10);
  }
  function loadSort(storage) {
    try {
      const v = storage ? storage.getItem(SORT_KEY) : null;
      return SORT_KEYS.includes(v) ? v : SORT_DEFAULT;
    } catch (e) { return SORT_DEFAULT; }
  }
  function saveSort(storage, key) {
    if (!SORT_KEYS.includes(key) || !storage) return false;
    try { storage.setItem(SORT_KEY, key); return true; } catch (e) { return false; }
  }

  const out = { MAX_DEPTH, filterModels, buildTree, virtualWindow, acceptAnswer, makeReloader, renderCatalogueRow,
                CLOSED_KEY, endpointLabel, folderOf, groupRows, catalogueRows, stepCursor, parentGroup, allGroupKeys,
                loadClosed, saveClosed, renderGroupRow, rowId, MAX_CLOSED, latestOnly, withPositions, treeSearch, treeToggle,
                treeSetAll, allButton, SORT_KEY, SORT_DEFAULT, sortParts, sortWith, sortToggle, sortText, sortDirLabel,
                sortModels, sortDate, loadSort, saveSort, listOnly, onlyNote };
  Object.assign(M, out);
  if (typeof module !== "undefined") module.exports = out;
})(typeof window !== "undefined" ? window : globalThis);
