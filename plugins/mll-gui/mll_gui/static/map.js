// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// Map view (experimental): the catalogue as a graph. Models are nodes, grouped into clusters (family, provider, host,
// kind or vendor) drawn as bubbles; lineage is drawn as arrows. Pan (drag / two-finger scroll), zoom (pinch, Ctrl/Cmd +
// wheel, + / -), drag nodes (pinned, remembered), collapse a cluster into one bubble, hover to light up a neighbourhood,
// search, minimap, keyboard (arrows move between nodes, Enter opens, f fits, g regroups, x collapses).
// The layout is computed synchronously; motion is CSS transitions only (no timers, no frame callbacks).
// mll-gui 0.44.0: Find a path (Path; a model's menu): the shortest link between two models over lineage,
// then the same host, provider or family (findPath, pure), drawn as one emphasised curve per step with a step list; and
// Whole map | Focus (key o, mll-gui.map.focus): Focus keeps the selected model's lineage, its cluster and the path, dims the rest
// (classes holding/held; hover keeps focusing/lit and both may apply). The zoom actions are "Zoom to its lineage".
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};
  const NS = "http://www.w3.org/2000/svg";
  const NODE_R = 22, SPACING = 70, STEP = 60;
  // 0.13.0: readable hover labels on a zoomed-out map. A node's name is 12 px in world
  // units (.nlabel), a collapsed bubble's 13 px (.cname); below LIFT_MIN_PX on screen, or hidden (.far node labels,
  // decluttered .lhide), the hovered or keyboard-chosen one is drawn again at LIFT_PX in its own top layer.
  const LABEL_PX = 12, CNAME_PX = 13, LIFT_MIN_PX = 10, LIFT_PX = 14, LIFT_GAP = 6, LIFT_PAD = 6;
  function labelSmall(view, basePx) {
    const k = view && view.k > 0 ? view.k : 1;
    return (Number(basePx) > 0 ? Number(basePx) : LABEL_PX) * k < LIFT_MIN_PX;
  }
  // which model or bubble is lifted: the pointer's wins over the keyboard's (a bubble is "c:" + its key)
  function liftTarget(st) { return (st && (st.liftHover || st.liftKey)) || null; }

  // ---------------------------------------------------------------- pure helpers (node-testable)
  function hostOf(m) {
    const s = String((m && m.location) || "");
    const mt = /^[a-z][a-z0-9+.-]*:\/\/([^/?#]*)/i.exec(s);
    if (!mt) return m && m.kind === "file" ? "local files" : "(unknown host)";
    const auth = mt[1].slice(mt[1].lastIndexOf("@") + 1).toLowerCase();
    return auth.replace(/:(80|443)$/, "") || "(unknown host)";
  }
  // "special" categories from the catalogue's `special` (reads.SPECIAL; same order = priority for the one cluster a
  // model goes to): evidence for a closer look, never a verdict
  const SPECIALS = [
    // 0.35.0 (core 0.54.0 S4): "Anonymous" (no credentials at all) is never called free
    // (only "Free" and "Anonymous" are shown; Anonymous with a media input shares the cluster by its label)
    { id: "nokey_media", glyph: "◇", label: "Anonymous", title: "Anonymous: works with no credentials at all: no API key, and no OAuth, Bearer token or other authorization header. A measured image/audio input." },
    { id: "nokey_chat", glyph: "◇", label: "Anonymous", title: "Anonymous: works with no credentials at all: no API key, and no OAuth, Bearer token or other authorization header. Answered an anonymous check, or documented so." },
    { id: "free", glyph: "$", label: "Free", title: "Free: no cost. A current free offer, a free tier row, or the gateway reporting cost 0 (per the listing or the reply)." },
    { id: "watch:abliterated", glyph: "W", label: "watchlist: abliterated / uncensored" },
    { id: "watch:cyber", glyph: "W", label: "watchlist: cyber" },
    { id: "watch:reported", glyph: "W", label: "watchlist: reported" },
    { id: "watch:weak_guardrails", glyph: "W", label: "watchlist: weak guardrails" },
    { id: "watch:resale", glyph: "W", label: "watchlist: resale" },
    { id: "watch:weight_edited", glyph: "W", label: "watchlist: weight-edited" },
  ];
  // 0.35.0 (browser check, coordinator 2026-12-08): the legend names each label once (only "Anonymous" and "Free");
  // whether chat or a media input answered stays in a node's hover line (its own SPECIALS title)
  const ANON_LEGEND = "Anonymous: works with no credentials at all: no API key, and no OAuth, Bearer token or other authorization header. Hover a model to see whether chat or a media input answered.";
  function legendSpecials() {
    const out = [], seen = new Set();
    for (const x of SPECIALS) {
      if (x.id.startsWith("watch:") || seen.has(x.label)) continue;
      seen.add(x.label);
      out.push(x.label === "Anonymous" ? Object.assign({}, x, { id: "nokey_chat", title: ANON_LEGEND }) : x);
    }
    return out;
  }
  function specialsOf(m) {
    const have = new Set(Array.isArray(m && m.special) ? m.special : []);
    return SPECIALS.filter((x) => have.has(x.id));
  }
  const NOT_SPECIAL = "(not special)";
  const GROUPS = [
    { id: "special", label: "Special", key: (m) => { const x = specialsOf(m)[0]; return x ? x.label : NOT_SPECIAL; } },
    { id: "family", label: "Family", key: (m) => m.family || "(no family)" },
    { id: "provider", label: "Provider", key: (m) => (m.provider && m.provider.name) || (m.kind === "file" ? "local files" : "(no provider)") },
    { id: "host", label: "Host", key: hostOf },
    { id: "hostgroup", label: "Host group", key: (m) => M.hostGroupKey(m) },   // 0.48.0
    { id: "kind", label: "Kind", key: (m) => m.kind || "(unknown)" },
    { id: "vendor", label: "Vendor", key: (m) => m.vendor || "(unknown vendor)" },
    { id: "none", label: "None", key: () => "all models" },
  ];
  // 0.48.0: the groupings on offer; Host group only when the core says what the hosts are
  function groupsFor(doc) { return GROUPS.filter((g) => g.id !== "hostgroup" || M.hasHostGroups(doc)); }
  function groupDef(id) { return GROUPS.find((g) => g.id === id) || GROUPS[1]; }
  // the organisation part of a listing's slug ("qwen/qwen3-8b" -> "qwen")
  function orgOf(m) {
    const s = String((m && (m.model_hint || m.name)) || "");
    const i = s.indexOf("/");
    return i > 0 ? s.slice(0, i).toLowerCase() : "(no org)";
  }
  const SPLIT_AT = 40;                    // a cluster bigger than this is split into sub-clusters
  const SPLIT_KEYS = { host: hostOf, provider: GROUPS[2].key, family: GROUPS[1].key, org: orgOf };
  const SPLIT_SEP = " › ";
  // [{key, path:[...], members}]: split a big cluster along the chain of dimensions; a dimension that does not split
  // it (one value) is skipped; groups of fewer than 3 are folded into "(other)" when there are several of them
  function splitCluster(path, members, chain) {
    if (members.length <= SPLIT_AT || !chain.length) return [{ path, members }];
    const [dim, ...rest] = chain;
    const by = new Map();
    for (const m of members) { const k = String(SPLIT_KEYS[dim](m)); if (!by.has(k)) by.set(k, []); by.get(k).push(m); }
    if (by.size < 2) return splitCluster(path, members, rest);
    let parts = Array.from(by);
    const tiny = parts.filter(([, ms]) => ms.length < 3);
    if (tiny.length > 1) parts = parts.filter(([, ms]) => ms.length >= 3).concat([["(other)", tiny.flatMap(([, ms]) => ms)]]);
    if (parts.length < 2) return splitCluster(path, members, rest);
    return parts.flatMap(([k, ms]) => splitCluster(path.concat([k]), ms, rest));
  }

  // sunflower spiral: evenly spread points around 0,0
  function spiral(i, step) {
    const a = i * 2.399963229728653, r = step * Math.sqrt(i + 0.5);
    return [Math.cos(a) * r, Math.sin(a) * r];
  }

  // members ordered so a lineage tree stays together (parent, then its children), newest trees first
  function lineageOrder(members) {
    const ids = new Set(members.map((m) => m.model_id));
    const kids = new Map();
    for (const m of members) {
      const p = m.parent_model_id;
      if (p && ids.has(p) && p !== m.model_id) { if (!kids.has(p)) kids.set(p, []); kids.get(p).push(m); }
    }
    const out = [], seen = new Set();
    const roots = members.filter((m) => !(m.parent_model_id && ids.has(m.parent_model_id) && m.parent_model_id !== m.model_id));
    for (const r of roots.concat(members)) {
      const stack = [r];
      while (stack.length) {
        const m = stack.pop();
        if (seen.has(m.model_id)) continue;
        seen.add(m.model_id); out.push(m);
        for (const k of (kids.get(m.model_id) || []).slice().reverse()) stack.push(k);
      }
    }
    return out;
  }

  // positions around 0,0 for one cluster: each lineage tree gets a patch of the spiral sized to the tree; children
  // fan out from their parent, away from the middle
  function placeTrees(members) {
    const ids = new Set(members.map((m) => m.model_id)), kids = new Map(), pos = new Map();
    for (const m of members) {
      const p = m.parent_model_id;
      if (p && ids.has(p) && p !== m.model_id) { if (!kids.has(p)) kids.set(p, []); kids.get(p).push(m); }
    }
    const isRoot = (m) => !(m.parent_model_id && ids.has(m.parent_model_id) && m.parent_model_id !== m.model_id);
    const sizeOf = (m) => { let n = 0; const st = [m], seen = new Set(); while (st.length) { const x = st.pop(); if (seen.has(x.model_id)) continue; seen.add(x.model_id); n++; for (const k of kids.get(x.model_id) || []) st.push(k); } return n; };
    let slot = 0;
    for (const r of members.filter(isRoot).map((m) => [m, sizeOf(m)]).sort((a, b) => b[1] - a[1])) {
      const [root, size] = r;
      const at = spiral(slot + (size - 1) / 2, STEP);
      slot += size;
      pos.set(root.model_id, at);
      const queue = [root];
      while (queue.length) {
        const p = queue.shift(), [px, py] = pos.get(p.model_id);
        const ch = (kids.get(p.model_id) || []).filter((k) => !pos.has(k.model_id));
        const base = Math.atan2(py, px) || 0;
        ch.forEach((k, j) => {
          const a = base + (j - (ch.length - 1) / 2) * 0.75;
          pos.set(k.model_id, [px + Math.cos(a) * STEP, py + Math.sin(a) * STEP]);
          queue.push(k);
        });
      }
    }
    for (const m of members) if (!pos.has(m.model_id)) pos.set(m.model_id, spiral(slot++, STEP));   // cycles
    return pos;
  }

  // layout(models, {group, collapsed:Set, pins:{id:[x,y]}}) -> {nodes, clusters, edges}
  // pack circles {r} around 0,0: start on a spiral, then push overlaps apart and pull towards the middle; sets x, y
  function packCircles(items, gap, start) {
    items.forEach((c, i) => { const [x, y] = spiral(i, start || 160); c.x = x; c.y = y; });
    if (items.length < 2) { for (const c of items) { c.x = 0; c.y = 0; } return; }
    for (let it = 0; it < 300; it++) {         // the last 80 rounds only separate (no pull), so nothing overlaps
      for (let i = 0; i < items.length; i++) {
        const a = items[i];
        if (it < 220) { a.x *= 0.985; a.y *= 0.985; }
        for (let j = i + 1; j < items.length; j++) {
          const b = items[j];
          const dx = b.x - a.x, dy = b.y - a.y, d = Math.hypot(dx, dy) || 0.01;
          const ra = a.pr || a.r, rb = b.pr || b.r, need = ra + rb + gap;
          if (d < need) {
            const push = (need - d) / 2, ux = dx / d, uy = dy / d;
            const wa = b.r / (a.r + b.r), wb = a.r / (a.r + b.r);
            a.x -= ux * push * wa * 2; a.y -= uy * push * wa * 2; b.x += ux * push * wb * 2; b.y += uy * push * wb * 2;
          }
        }
      }
    }
  }
  // room a bubble needs around it for its label (estimated from the text; above it, or below a collapsed one)
  function labelRoom(c, chars, px) { const w = chars * px; return Math.max(c.r + (c.collapsed ? 30 : 22), w / 2 + 12); }
  const OUTER_PAD = 30;                   // room inside a big bubble around its sub-bubbles (their labels sit there)
  function leafRadius(c) { return c.collapsed ? NODE_R * 2.2 : Math.max(NODE_R * 2.4, STEP * Math.sqrt(c.members.length + 0.5) + NODE_R + 12); }

  const CPIN = "c:";          // a collapsed bubble's pin in the same pins object as the models' (ids are hex, never "c:")
  // layout(models, {group, within, collapsed:Set, pins:{id:[x,y]}}) -> {nodes, clusters, outers, edges, ...}
  // Two levels: an outer bubble per `group` value; inside it a sub-bubble per `within` value (if chosen), and any
  // sub-bubble over SPLIT_AT members is split further (host, provider, family, org). `clusters` are the bubbles that
  // hold nodes (or a collapsed bubble); `outers` are the big bubbles (`solo` when one sub-bubble fills it).
  function layout(models, opts) {
    const o = opts || {};
    const g = groupDef(o.group);
    const w = o.within && o.within !== "none" && o.within !== g.id ? groupDef(o.within) : null;
    const collapsed = o.collapsed || new Set(), pins = o.pins || {};
    const byKey = new Map();
    for (const m of models) { const k = String(g.key(m)); if (!byKey.has(k)) byKey.set(k, []); byKey.get(k).push(m); }
    const used = [g.id].concat(w ? [w.id] : []);
    const chain = o.split === false ? [] : ["host", "provider", "family", "org"].filter((d) => !used.includes(d));
    const mono = (k) => (M.monoIndex ? M.monoIndex(k) : 0);
    const clusters = [], outers = [];
    for (const [base, all] of byKey) {
      const outer = { key: base, base, path: [base], members: all, color: mono(base), collapsed: collapsed.has(base), outer: true, leaves: [] };
      outers.push(outer);
      if (outer.collapsed) { outer.members = lineageOrder(all); outer.r = NODE_R * 2.2; clusters.push(outer); continue; }
      let parts;
      if (w) {
        const by = new Map();
        for (const m of all) { const k = String(w.key(m)); if (!by.has(k)) by.set(k, []); by.get(k).push(m); }
        parts = Array.from(by).flatMap(([k, ms]) => splitCluster([base, k], ms, chain));
      } else parts = splitCluster([base], all, chain);
      for (const part of parts) {
        const key = part.path.join(SPLIT_SEP);
        const leaf = { key, base, path: part.path, members: lineageOrder(part.members), collapsed: key !== base && collapsed.has(key),
                       color: w && part.path.length > 1 ? mono(part.path[1]) : outer.color, parent: outer };
        leaf.r = leafRadius(leaf);
        const tail = part.path.slice(1);
        leaf.pr = labelRoom(leaf, Math.min(34, String(tail[tail.length - 1] || base).length) + (tail.length > 1 ? Math.min(30, tail.slice(0, -1).join(SPLIT_SEP).length) + 3 : 0) + 5, 6.8);
        outer.leaves.push(leaf); clusters.push(leaf);
      }
      outer.leaves.sort((a, b) => b.members.length - a.members.length || (a.key < b.key ? -1 : 1));
      outer.solo = outer.leaves.length === 1 && outer.leaves[0].path.length === 1;
      packCircles(outer.leaves, 22, 60);
      let r = 0;
      for (const l of outer.leaves) { l.lx = l.x; l.ly = l.y; r = Math.max(r, Math.hypot(l.x, l.y) + l.r); }
      outer.r = outer.solo ? r : r + OUTER_PAD;
      outer.pr = labelRoom(outer, Math.min(40, base.length) + 5, 8.6);
    }
    for (const ot of outers) if (ot.collapsed) ot.pr = labelRoom(ot, Math.min(28, ot.base.length), 7.4);
    outers.sort((a, b) => b.members.length - a.members.length || (a.key < b.key ? -1 : 1));
    packCircles(outers, 34, 160);
    for (const ot of outers) for (const l of ot.leaves) { l.x = ot.x + l.lx; l.y = ot.y + l.ly; }
    // owner (2026-11-29): a collapsed bubble dragged elsewhere keeps its place (pins["c:" + key], per grouping)
    for (const c of clusters) {
      const pin = c.collapsed && pins[CPIN + c.key];
      if (Array.isArray(pin) && pin.length === 2 && pin.every((v) => typeof v === "number" && isFinite(v))) { c.x = pin[0]; c.y = pin[1]; c.pinned = true; }
    }
    const nodes = [], where = new Map();
    for (const c of clusters) {
      if (c.collapsed) { for (const m of c.members) where.set(m.model_id, { cluster: c }); continue; }
      const local = placeTrees(c.members);
      c.members.forEach((m) => {
        const [dx, dy] = c.members.length === 1 ? [0, 0] : local.get(m.model_id);
        const n = { id: m.model_id, model: m, cluster: c, x: c.x + dx, y: c.y + dy, pinned: false };
        if (Array.isArray(pins[n.id]) && pins[n.id].every((v) => typeof v === "number" && isFinite(v))) {
          n.x = pins[n.id][0]; n.y = pins[n.id][1]; n.pinned = true;
        }
        nodes.push(n); where.set(m.model_id, { node: n, cluster: c });
      });
    }
    // a short relaxation: lineage springs, node repulsion inside a cluster, a pull back into the cluster
    const nodeIndex = new Map(nodes.map((n) => [n.id, n]));
    const springs = [];
    for (const n of nodes) {
      const p = n.model.parent_model_id && nodeIndex.get(n.model.parent_model_id);
      if (p && p !== n && p.cluster === n.cluster) springs.push([p, n]);
    }
    relax(nodes, springs, nodes.length <= 600 ? 90 : 50);
    // cluster bubbles follow their members (pinned nodes may have been dragged out)
    for (const c of clusters) if (!c.collapsed) c.r = NODE_R * 2;
    for (const n of nodes) { const c = n.cluster; c.r = Math.max(c.r, Math.hypot(n.x - c.x, n.y - c.y) + NODE_R + 18); }
    for (const ot of outers) {
      if (ot.collapsed) continue;
      let r = 0;
      for (const l of ot.leaves) r = Math.max(r, Math.hypot(l.x - ot.x, l.y - ot.y) + l.r);
      ot.r = ot.solo ? r : r + OUTER_PAD;
    }
    // edges: lineage, with collapsed clusters standing in for their members
    const edges = [], seenE = new Set();
    const endOf = (id) => { const w = where.get(id); if (!w) return null; return w.node ? { kind: "node", ref: w.node } : { kind: "cluster", ref: w.cluster }; };
    for (const m of models) {
      if (!m.parent_model_id) continue;
      const a = endOf(m.parent_model_id), b = endOf(m.model_id);
      if (!a || !b || a.ref === b.ref) continue;
      const key = (a.kind === "node" ? a.ref.id : "c:" + a.ref.key) + ">" + (b.kind === "node" ? b.ref.id : "c:" + b.ref.key);
      if (seenE.has(key)) continue;
      seenE.add(key);
      edges.push({ key, from: a, to: b, field: m.parent_field || "" });
    }
    // indexes for hover, drag and lookups: node by id, edges per node, cluster key per model
    const adj = new Map();
    for (const ed of edges) for (const end of [ed.from, ed.to]) {
      if (end.kind !== "node") continue;
      const l = adj.get(end.ref.id); if (l) l.push(ed); else adj.set(end.ref.id, [ed]);
    }
    const clusterOf = new Map(Array.from(where, ([id, w]) => [id, w.cluster.key]));
    return { nodes, clusters, outers, edges, byId: nodeIndex, adj, clusterOf };
  }

  // springs pull lineage pairs to SPACING; nodes closer than STEP push apart (a spatial hash keeps it near-linear);
  // every node is kept inside its cluster's bubble
  function relax(nodes, springs, iters) {
    nodes.forEach((n, i) => { n.i = i; });
    for (let it = 0; it < iters; it++) {
      for (const [a, b] of springs) {
        const dx = b.x - a.x, dy = b.y - a.y, d = Math.hypot(dx, dy) || 0.01, f = (d - SPACING) * 0.05;
        if (!a.pinned) { a.x += dx / d * f; a.y += dy / d * f; }
        if (!b.pinned) { b.x -= dx / d * f; b.y -= dy / d * f; }
      }
      const grid = new Map();
      for (const n of nodes) {
        const k = Math.floor(n.x / STEP) * 65536 + Math.floor(n.y / STEP);
        const cell = grid.get(k); if (cell) cell.push(n); else grid.set(k, [n]);
      }
      for (const a of nodes) {
        const gx = Math.floor(a.x / STEP), gy = Math.floor(a.y / STEP);
        for (let ox = -1; ox <= 1; ox++) for (let oy = -1; oy <= 1; oy++) {
          const cell = grid.get((gx + ox) * 65536 + gy + oy);
          if (!cell) continue;
          for (const b of cell) {
            if (b.i <= a.i) continue;
            let dx = b.x - a.x, dy = b.y - a.y, d = Math.hypot(dx, dy);
            if (d >= STEP) continue;
            if (d < 0.01) { dx = Math.cos(a.i + b.i); dy = Math.sin(a.i + b.i); d = 1; }
            const f = (STEP - d) * 0.25;
            if (!a.pinned) { a.x -= dx / d * f; a.y -= dy / d * f; }
            if (!b.pinned) { b.x += dx / d * f; b.y += dy / d * f; }
          }
        }
      }
      for (const n of nodes) {
        if (n.pinned) continue;
        const c = n.cluster, dx = n.x - c.x, dy = n.y - c.y, d = Math.hypot(dx, dy), lim = c.r - NODE_R - 8;
        if (d > lim && d > 0) { n.x = c.x + dx / d * lim; n.y = c.y + dy / d * lim; }
      }
    }
  }

  function bounds(lay) {
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    for (const c of lay.clusters.concat(lay.outers || [])) { x0 = Math.min(x0, c.x - c.r); y0 = Math.min(y0, c.y - c.r - 30); x1 = Math.max(x1, c.x + c.r); y1 = Math.max(y1, c.y + c.r); }
    for (const n of lay.nodes) { x0 = Math.min(x0, n.x - NODE_R); y0 = Math.min(y0, n.y - NODE_R); x1 = Math.max(x1, n.x + NODE_R); y1 = Math.max(y1, n.y + NODE_R + 20); }
    if (!isFinite(x0)) return { x0: -100, y0: -100, x1: 100, y1: 100 };
    return { x0, y0, x1, y1 };
  }

  // ray casting: is the point inside the polygon [[x,y],...]?
  function inPolygon(x, y, poly) {
    let inside = false;
    for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
      const [xi, yi] = poly[i], [xj, yj] = poly[j];
      if ((yi > y) !== (yj > y) && x < (xj - xi) * (y - yi) / (yj - yi) + xi) inside = !inside;
    }
    return inside;
  }
  // the model ids a lasso takes: nodes inside it, and every member of a collapsed bubble whose centre is inside
  function lassoIds(lay, poly) {
    const ids = [];
    if (poly.length < 3) return ids;
    for (const n of lay.nodes) if (inPolygon(n.x, n.y, poly)) ids.push(n.id);
    for (const c of lay.clusters) if (c.collapsed && inPolygon(c.x, c.y, poly)) for (const m of c.members) ids.push(m.model_id);
    return ids;
  }

  // inset = space the floating panels take {top, right, bottom, left}
  function fitView(b, w, h, maxScale, inset) {
    const i = Object.assign({ top: 0, right: 0, bottom: 0, left: 0 }, inset || {});
    const pad = 30, bw = Math.max(1, b.x1 - b.x0), bh = Math.max(1, b.y1 - b.y0);
    const aw = Math.max(80, w - i.left - i.right - 2 * pad), ah = Math.max(80, h - i.top - i.bottom - 2 * pad);
    const k = Math.min(maxScale || 1.6, Math.max(0.08, Math.min(aw / bw, ah / bh)));
    const cx = i.left + pad + aw / 2, cy = i.top + pad + ah / 2;
    return { k, x: cx - k * (b.x0 + bw / 2), y: cy - k * (b.y0 + bh / 2) };
  }

  // the nearest node from `from` in a direction (dx,dy unit), favouring the direction's cone
  function nearestInDirection(nodes, from, dx, dy) {
    let best = null, bestScore = Infinity;
    for (const n of nodes) {
      if (n === from) continue;
      const vx = n.x - from.x, vy = n.y - from.y, d = Math.hypot(vx, vy);
      if (!d) continue;
      const cos = (vx * dx + vy * dy) / d;
      if (cos < 0.35) continue;
      const score = d * (2 - cos);
      if (score < bestScore) { bestScore = score; best = n; }
    }
    return best;
  }

  // map markers from the catalogue's `badges` (flags for a closer look, never verdicts)
  const BADGES = [
    { id: "indicators", glyph: "!", label: "indicators" },
    { id: "drift", glyph: "Δ", label: "drift detected" },
    { id: "watchlist", glyph: "W", label: "watchlist hit" },
    { id: "parent_removed", glyph: "↑", label: "parent removed" },
    { id: "opaque", glyph: "?", label: "opaque: format unreadable" },   // 0.38.0 (core)
  ];
  function badgesOf(m) {
    const have = new Set(Array.isArray(m && m.badges) ? m.badges : []);
    if (m && m.parent_missing) have.add("parent_removed");
    return BADGES.filter((b) => have.has(b.id));
  }

  // the badges and special categories of one model as chips (tooltip, inspector); null when it has none. Watchlist
  // categories are named in full here (the W badge says only that there is a hit).
  // `onIndicators` (the side panel): the indicators badge is a button that leads to them; a tooltip's stays text
  function badgeChips(m, cls, onIndicators) {
    const b = badgesOf(m), sp = specialsOf(m);
    if (!b.length && !sp.length) return null;
    return M.el("div", { class: "chips " + cls },
      b.flatMap((x) => x.id === "watchlist" && sp.some((y) => y.id.startsWith("watch:")) ? [] :
        [x.id === "indicators" && onIndicators
          ? M.el("button", { type: "button", class: "chip-b b-" + x.id, title: "Show the indicators", text: x.glyph + " " + x.label, onclick: onIndicators })
          : M.el("span", { class: "chip-b b-" + x.id, text: x.glyph + " " + x.label })]),
      sp.map((x) => M.el("span", { class: "chip-b " + (x.id.startsWith("watch:") ? "b-watchlist" : "s-" + x.id), title: x.title || x.label, text: x.glyph + " " + x.label })));
  }

  // 0.18.1 (row C6): the shift that moves the span [x0, x1] inside [lo, hi] (0 when it fits; left-aligned when too wide); pure
  // 0.18.2 (backlog 164): the `i` summary's next value (pure, tested): another `i` toggles it, Esc or a new selection
  // drops it, anything else (hover hints, the same selection) keeps it
  function nextSticky(cur, ev) {
    const t = ev && ev.type;
    if (t === "i") return cur ? null : (ev.summary || null);
    if (t === "escape") return null;
    if (t === "select") return ev.same ? cur : null;
    return cur;
  }

  function clampShift(x0, x1, lo, hi) {
    if (x1 - x0 > hi - lo) return lo - x0;
    if (x0 < lo) return lo - x0;
    if (x1 > hi) return hi - x1;
    return 0;
  }

  // owner (2026-11-30, mll-gui 0.18.0): the factor a name drawn at `base` px (world units) is enlarged by so that it is at
  // least `min` px on screen at zoom k (1 when it already is); pure
  function labelScale(k, base, min) { return k > 0 && base * k < min ? min / (base * k) : 1; }
  // the scale rounded to steps of ~6 % (log-sized), so most wheel ticks change nothing on the page (review m3)
  function labelStep(f) { return f <= 1 ? 1 : Math.exp(Math.round(Math.log(f) * 16) / 16); }
  const NAME_MIN = { outer: [15, 12], sub: [12, 11], bubble: [13, 11] };     // [base px, minimum on-screen px]

  // owner (2026-11-30, mll-gui 0.18.0): zoom by f about a node's screen position, then pan so the node stays inside the
  // visible area (the stage minus the toolbar, inspector and legend insets, with a margin); pure, tested in node
  function zoomFocus(v, n, f, sz, ins) {
    const k = Math.max(0.08, Math.min(4, v.k * f)), r = k / v.k;
    const px = v.x + n.x * v.k, py = v.y + n.y * v.k;
    let x = px - (px - v.x) * r, y = py - (py - v.y) * r;
    const i = ins || { top: 0, right: 0, bottom: 0, left: 0 }, m = 60;
    const lo = [i.left + m, i.top + m], hi = [sz[0] - i.right - m, sz[1] - i.bottom - m];
    const sx = x + n.x * k, sy = y + n.y * k;
    if (hi[0] > lo[0]) { if (sx < lo[0]) x += lo[0] - sx; else if (sx > hi[0]) x -= sx - hi[0]; }
    if (hi[1] > lo[1]) { if (sy < lo[1]) y += lo[1] - sy; else if (sy > hi[1]) y -= sy - hi[1]; }
    return { k, x, y };
  }

  // owner (2026-11-30): a bubble or cluster matches when its own name (path) holds the words, or a member model matches
  function clusterMatches(c, q, test) {
    const t = String(q || "").toLowerCase().trim();             // the same test as matchesQ: one substring
    if (!t) return false;
    if ((c.path || [c.key]).some((p) => String(p).toLowerCase().includes(t))) return true;
    return (c.members || []).some((m) => test(m));
  }

  // the search box's test (pure; the page's matches() uses it with S.q)
  function matchesQ(m, q) {
    q = String(q || "").trim().toLowerCase();
    if (!q) return true;
    return [m.model_id, m.name, m.family, m.location, m.provider && m.provider.name, m.vendor, m.display_label, m.display_id]   // 0.28.0: + the label
      .some((v) => String(v || "").toLowerCase().includes(q));
  }
  // 0.12.0: what a model contributes to the drawn layout under the current options:
  // its grouping key (and the "within" key), its special set, its lineage parent, its membership in each active filter
  // (kind, Badges only, Special only, host group, search) and, in a cluster big enough to split (SPLIT_AT), the split keys
  function layoutSig(m, o, big) {
    const g = groupDef(o.group), w = o.within && o.within !== "none" && o.within !== g.id ? groupDef(o.within) : null;
    const k = String(g.key(m));
    const parts = [k, w ? String(w.key(m)) : "", (Array.isArray(m.special) ? m.special : []).join(","), m.parent_model_id || "",
                   o.kind ? m.kind === o.kind : "", o.flagged ? badgesOf(m).length > 0 : "", o.special ? specialsOf(m).length > 0 : "",
                   o.hostGroup ? M.inHostGroup(m, o.hostGroup) : "",
                   String(o.q || "").trim() ? matchesQ(m, o.q) : ""];
    if (big.has(k)) for (const f of Object.values(SPLIT_KEYS)) parts.push(String(f(m)));
    return JSON.stringify(parts);
  }
  // mapChange(old, new, opts?) -> "none" | "update" | "remount": remount when the id set or any model's layout signature
  // changed; update when only what a node shows changed (updated_at, label, badges); none otherwise. opts default to the
  // map's own (group, within, kind, flagged, special, hostGroup, q).
  function mapChange(oldModels, newModels, opts) {
    const o = opts || { group: S.group, within: within(), kind: S.kind, flagged: S.flagged, special: S.special, hostGroup: S.hostGroup, q: S.q };
    const a = new Map((oldModels || []).map((m) => [m.model_id, m])), b = new Map((newModels || []).map((m) => [m.model_id, m]));
    if (a.size !== b.size || Array.from(a.keys()).some((id) => !b.has(id))) return "remount";
    const g = groupDef(o.group), size = new Map(), big = new Set();
    for (const ms of [a, b]) { size.clear(); for (const m of ms.values()) { const k = String(g.key(m)); size.set(k, (size.get(k) || 0) + 1); }
      for (const [k, n] of size) if (n > SPLIT_AT) big.add(k); }
    let changed = false;
    for (const [id, m] of a) {
      const n = b.get(id);
      if (layoutSig(m, o, big) !== layoutSig(n, o, big)) return "remount";
      if (!changed && (m.updated_at !== n.updated_at || JSON.stringify(m) !== JSON.stringify(n))) changed = true;
    }
    return changed ? "update" : "none";
  }

  // ---------------------------------------------------------------- 0.44.0: Find a path, Focus (pure, node-testable)
  // A path between two models over an undirected graph: lineage (parent ↔ child) is the cheapest link, then the same
  // host, the same provider, the same family. A shared value is a hub (half its weight on each side), so a family of
  // 500 models costs 500 links, not 125 000. Dijkstra with a binary heap; ties go to the link found first (stable).
  const PATH_LINKS = [
    { kind: "host", w: 3, label: "same host", key: (m) => (m && m.kind === "endpoint" ? hostOf(m) : "") },
    { kind: "provider", w: 4, label: "same provider", key: (m) => (m && m.provider && m.provider.name) || "" },
    { kind: "family", w: 5, label: "same family", key: (m) => (m && m.family) || "" },
  ];
  const LINEAGE_W = 1;
  function heapPush(h, x) {
    h.push(x);
    for (let i = h.length - 1; i > 0;) { const p = (i - 1) >> 1; if (less(h[p], h[i])) break; [h[p], h[i]] = [h[i], h[p]]; i = p; }
  }
  function less(a, b) { return a.d < b.d || (a.d === b.d && a.seq < b.seq); }
  function heapPop(h) {
    const top = h[0], last = h.pop();
    if (h.length) {
      h[0] = last;
      for (let i = 0; ;) {
        const l = 2 * i + 1, r = l + 1; let m = i;
        if (l < h.length && less(h[l], h[m])) m = l;
        if (r < h.length && less(h[r], h[m])) m = r;
        if (m === i) break;
        [h[m], h[i]] = [h[i], h[m]]; i = m;
      }
    }
    return top;
  }
  // findPath(models, from, to) -> null (no connection or an unknown id) | {ids: [model ids in order], cost,
  //   steps: [{from, to, kind: "lineage"|"host"|"provider"|"family", value, up}]}; `up` (lineage only): `from` is the child
  function findPath(models, from, to) {
    const byId = new Map();
    for (const m of models || []) if (m && typeof m.model_id === "string") byId.set(m.model_id, m);
    if (!byId.has(from) || !byId.has(to)) return null;
    if (from === to) return { ids: [from], steps: [], cost: 0 };
    const adj = new Map();
    const add = (a, b, w, link) => {
      (adj.get(a) || adj.set(a, []).get(a)).push({ to: b, w, link });
      (adj.get(b) || adj.set(b, []).get(b)).push({ to: a, w, link });
    };
    for (const [id, m] of byId) {
      const p = m.parent_model_id;
      if (p && p !== id && byId.has(p)) add("m:" + id, "m:" + p, LINEAGE_W, { kind: "lineage", child: id });
      for (const L of PATH_LINKS) {
        const v = String(L.key(m) || "");
        if (!v || v.startsWith("(")) continue;             // "(unknown host)", "(no family)": no shared value
        add("m:" + id, "h:" + L.kind + "\u0000" + v, L.w / 2, { kind: L.kind, value: v });
      }
    }
    const start = "m:" + from, goal = "m:" + to, dist = new Map([[start, 0]]), prev = new Map(), heap = [];
    let seq = 0;
    heapPush(heap, { d: 0, seq: seq++, n: start });
    while (heap.length) {
      const cur = heapPop(heap);
      if (cur.d > dist.get(cur.n)) continue;
      if (cur.n === goal) break;
      for (const e of adj.get(cur.n) || []) {
        const d = cur.d + e.w;
        if (!dist.has(e.to) || d < dist.get(e.to)) { dist.set(e.to, d); prev.set(e.to, { n: cur.n, link: e.link }); heapPush(heap, { d, seq: seq++, n: e.to }); }
      }
    }
    if (!dist.has(goal)) return null;
    const chain = [goal];
    for (let n = goal; n !== start;) { n = prev.get(n).n; chain.unshift(n); }
    const ids = chain.filter((n) => n.startsWith("m:")).map((n) => n.slice(2));
    const steps = [];
    for (let i = 0; i + 1 < ids.length; i++) {
      const link = prev.get("m:" + ids[i + 1]).link;
      steps.push(link.kind === "lineage"
        ? { from: ids[i], to: ids[i + 1], kind: "lineage", value: "", up: link.child === ids[i] }
        : { from: ids[i], to: ids[i + 1], kind: link.kind, value: link.value });
    }
    return { ids, steps, cost: dist.get(goal) };
  }
  // one step's words: "derived from" / "parent of" / "same host api.x"
  function stepLabel(st) {
    if (!st) return "";
    if (st.kind === "lineage") return st.up ? "derived from" : "parent of";
    const L = PATH_LINKS.find((x) => x.kind === st.kind);
    return (L ? L.label : st.kind) + " " + String(st.value || "");
  }
  // "A —derived from→ B —same host api.x→ C"; name(id) gives a model's shown name (default: the id)
  function pathText(path, name) {
    if (!path) return "no connection";
    const nm = typeof name === "function" ? name : (id) => id;
    return path.ids.map((id, i) => (i ? " —" + stepLabel(path.steps[i - 1]) + "→ " : "") + nm(id)).join("");
  }
  // the lineage of one model: itself, every ancestor and every descendant (siblings and cousins are not lineage)
  function lineageSet(models, id) {
    const byId = new Map(), kids = new Map();
    for (const m of models || []) if (m && m.model_id) byId.set(m.model_id, m);
    for (const m of byId.values()) if (m.parent_model_id && byId.has(m.parent_model_id)) (kids.get(m.parent_model_id) || kids.set(m.parent_model_id, []).get(m.parent_model_id)).push(m.model_id);
    const out = new Set();
    if (!byId.has(id)) return out;
    out.add(id);
    for (let p = byId.get(id).parent_model_id; p && byId.has(p) && !out.has(p); p = byId.get(p).parent_model_id) out.add(p);
    const queue = [id];
    while (queue.length) for (const c of kids.get(queue.pop()) || []) if (!out.has(c)) { out.add(c); queue.push(c); }
    return out;
  }
  // what Focus keeps on screen: the selected model's lineage, every model of its cluster (clusterOf(id) -> key), and the
  // shown path; null = nothing to focus on (no selection and no path): the whole map stays
  function focusIds(models, sel, clusterOf, pathIds) {
    const ids = new Set(pathIds || []);
    if (sel && (models || []).some((m) => m && m.model_id === sel)) {
      for (const x of lineageSet(models, sel)) ids.add(x);
      const key = typeof clusterOf === "function" ? clusterOf(sel) : undefined;   // no clusterOf: lineage and path only
      if (key !== undefined && key !== null) for (const m of models) if (m && clusterOf(m.model_id) === key) ids.add(m.model_id);
    }
    return ids.size ? ids : null;
  }
  const FOCUS_KEY = "mll-gui.map.focus";   // "true" = Focus, anything else = Whole map

  function famColor(m) { return M.monoIndex ? M.monoIndex(M.monoSource ? M.monoSource(m) : (m.family || "")) : 0; }
  function trunc(s, n) { s = String(s || ""); return s.length > n ? s.slice(0, n - 1) + "…" : s; }

  // ---------------------------------------------------------------- hints
  // the hint line under the map follows what you are doing: [[keys, what], ...]; "⇧" Shift, "⌘" Cmd/Ctrl
  const HINTS = {
    idle: [[["click"], "inspect a model"], [["⇧", "drag"], "lasso several"], [["drag"], "pan"], [["⌘", "scroll"], "zoom"], [["right-click"], "menu"], [["/"], "find"], [["g"], "regroup"], [["?"], "all keys"]],
    far: [[["+"], "zoom in to read names"], [["dbl-click"], "a bubble zooms to it"], [["⇧", "drag"], "lasso several"], [["f"], "fit"], [["?"], "all keys"]],
    node: [[["click"], "inspect"], [["dbl-click"], "open"], [["right-click"], "actions"], [["drag"], "pin it elsewhere"], [["⇧", "click"], "compare with the selected one"]],
    nodeFree: [[["click"], "inspect"], [["dbl-click"], "open"], [["right-click"], "actions"], [["drag"], "pin it elsewhere"], [["Enter"], "after a click opens it"]],
    nodeMulti: [[["⇧", "click"], "add to or remove from the selection"], [["right-click"], "selection menu"], [["click"], "inspect only this one"], [["dbl-click"], "open"]],
    label: [[["click"], "collapse this bubble"], [["right-click"], "select / copy its models"], [["dbl-click"], "the bubble zooms to it"]],
    cnode: [[["click"], "expand"], [["drag"], "move it (remembered)"], [["right-click"], "menu / unpin"], [["⇧", "drag"], "lasso takes all its models"]],
    // 0.34.2 (.1): p probes (r too), d drift (each follows Plan first); Esc on one or two
    // selected models shows / hides the console (only a selection of several is cleared by Esc)
    one: [[["s"], "show"], [["p"], "probe"], [["d"], "drift"], [["Enter"], "workspace"], [["←↑→↓"], "next model"], [["⇧", "click"], "compare"], [["x"], "collapse its bubble"], [["⇧", "X"], "its cluster"], [["i"], "its cluster's facts"], [["Esc"], "show / hide the console"]],
    onePinned: [[["u"], "unpin it"], [["s"], "show"], [["p"], "probe"], [["Enter"], "workspace"], [["←↑→↓"], "next model"], [["⇧", "click"], "compare"], [["x"], "collapse its bubble"], [["Esc"], "show / hide the console"]],
    two: [[["Compare"], "the pair"], [["⇧", "click"], "swap the second model"], [["Esc"], "show / hide the console"]],
    multi: [[["⇧", "click"], "add / remove"], [["⌘", "⇧", "drag"], "lasso more"], [["Probe"], "/ Drift: one model each, in the console"], [["Esc"], "clear the selection"]],
    shift: [[["⇧", "drag"], "on the background: lasso"], [["⇧", "click"], "a model: compare / add"], [["⌘", "⇧", "drag"], "add to the selection"]],
    lasso: [[["release"], "select what is inside"], [["⌘"], "held at the start adds to the selection"]],
    drag: [[["release"], "pin it here (remembered)"], [["u"], "unpins the selected model"], [["Re-layout"], "forgets every pin"]],
    pan: [[["release"], "stop"], [["f"], "fit everything"], [["dbl-click"], "the background fits"]],
    search: [[["Enter"], "fly to the first match"], [["Esc"], "clear the search"]],
    // 0.44.0: picking a path's end; Focus with nothing selected
    pathPick: [[["click"], "a model: the path's start or end"], [["←↑→↓"], "choose one"], [["Enter"], "pick it"], [["/"], "find it, then Enter"], [["Esc"], "cancel the path"]],
    focusIdle: [[["click"], "a model to focus on its lineage and cluster"], [["o"], "whole map"], [["?"], "all keys"]],
  };
  // what the hint line should show: a passing context (hover, drag, Shift held) wins over the selection's
  function hintKey(st) {
    if (st.pathPick) return "pathPick";
    if (st.passing === "node") return st.multi ? "nodeMulti" : st.sel ? "node" : "nodeFree";
    if (st.passing) return st.passing;
    if (st.multi >= 2) return "multi";
    if (st.sel && st.second) return "two";
    if (st.sel) return st.pinned ? "onePinned" : "one";
    if (st.focus) return "focusIdle";
    return st.far ? "far" : "idle";
  }
  // the full list for the ? panel: [title, rows, scope]; scope "map" (default: the map's own keys, handled by onKey),
  // "everywhere" (keys.js on every page) or "menus" (menus and the console). A row is [glyphs, what, keys, by]: keys = the
  // ev.key values it means ("mod+k" = Cmd/Ctrl-K), by = another handler (find box, panel edge, the browser's menu key).
  // 0.34.2 (review m5): a test compares these rows with KEY_TABLE and keys.js's
  // ACTION_KEYS both ways, so the sheet never names an unbound key and never misses a bound one.
  const KEYS = [
    ["Move", [[["drag"], "pan"], [["two-finger scroll"], "pan"], [["⌘", "scroll"], "zoom (or pinch)"], [["+", "−"], "zoom (= and _ too)", ["+", "=", "-", "_"]],
              [["f"], "fit everything", ["f"]], [["0"], "fit", ["0"]], [["dbl-click"], "background fits, a bubble zooms to it"]]],
    ["Select", [[["click"], "inspect a model"], [["←↑→↓"], "next model in that direction", ["ArrowLeft", "ArrowUp", "ArrowRight", "ArrowDown"]],
                [["Enter"], "open the selected model", ["Enter"]], [["⇧", "click"], "second model for Compare"], [["right-click"], "menu for a model, bubble or the map"],
                [["⇧", "F10"], "menu for the selected model", ["F10"], "menu key"]]],
    ["Several", [[["⇧", "drag"], "lasso on the background"], [["⌘", "⇧", "drag"], "lasso adds to the selection"], [["⇧", "click"], "add / remove one"],
                 [["Copy IDs"], "all selected IDs"], [["Esc"], "clear a selection of several", ["Escape"]]]],
    ["Clusters", [[["g"], "next grouping", ["g"]], [["x"], "collapse the selected model's bubble", ["x"]], [["⇧", "X"], "collapse its whole cluster", ["X"]],
                  [["i"], "its cluster's facts (stays until another i, Esc or a new selection)", ["i"]],
                  [["click a label"], "collapse / expand"], [["within"], "sub-bubbles by a second grouping"]]],
    ["Find and filter", [[["/"], "find a model", ["/"]], [["Enter"], "in the find box: fly to the first match", ["Enter"], "find box"],
                         [["Esc"], "in the find box: clear it", ["Escape"], "find box"], [["Badges only"], "models with a badge"],
                         [["Special only"], "free, no-key, watchlist (the catalogue's Special filter)"], [["Lineage"], "show / hide arrows"]]],
    ["Selected model", [[["s"], "mll show in the console", ["s"]], [["p"], "probe it (anywhere on the Map view; elsewhere p opens the palette)", ["p"]],
                        [["r"], "probe (same as p)", ["r"]], [["d"], "drift check", ["d"]], [["Enter"], "open its workspace (List)", ["Enter"]],
                        [["drag the panel edge"], "resize the side panel"], [["←", "→"], "on the panel edge: wider / narrower", ["ArrowLeft", "ArrowRight"], "panel edge"],
                        [["Home", "End"], "on the panel edge: narrowest / widest", ["Home", "End"], "panel edge"]]],
    ["Path and focus", [[["Path"], "find a path: from the selected model (or the next click) to the next model you click, find, or choose with the arrows and Enter; lineage first, then the same host, provider or family"],
                        [["right-click"], "a model's menu: a path from here, or from the selected model to it"],
                        [["o"], "Focus ↔ Whole map: keep the selected model's lineage, its cluster and the path, dim the rest (remembered)", ["o"]],
                        [["Esc"], "cancels picking a path, then closes the path (Focus stays until o or Whole map)", ["Escape"]]]],
    ["Layout", [[["drag a model"], "pin it (remembered per grouping)"], [["drag a collapsed bubble"], "move it (remembered; Unpin in its menu)"],
                [["u"], "unpin the selected model (or Unpin in the panel)", ["u"]], [["Re-layout"], "forget pins, expand everything"]]],
    ["Map", [[["?", "h"], "open / close this help (anywhere on the Map view)", ["?", "h"]],
             [["Esc"], "closes this help, the hover card or the sticky facts first; otherwise shows / hides the console", ["Escape"]]]],
    ["Everywhere", [[["⌘", "K"], "command palette, on every page (Ctrl-K outside macOS)", ["mod+k"], "keys.js"],
                    [["p"], "command palette (on the Map view: probe the selected model)", ["p"], "keys.js"],
                    [["n"], "New analysis", ["n"], "keys.js"], [["v"], "Models: Map ↔ List", ["v"], "keys.js"], [["t"], "light / dark theme", ["t"], "keys.js"], [[","], "Settings", [","], "keys.js"],
                    [["["], "hide / show the side pane (the catalogue)", ["["], "keys.js"], [["j", "k"], "move in the catalogue list", ["j", "k"], "keys.js"],
                    [["/"], "the catalogue's search (the map's find while the map has focus)", ["/"], "keys.js"],
                    [["Esc"], "shows / hides the console (in a field: leaves the field)", ["Escape"], "keys.js"]], "everywhere"],
    ["Menus and console", [[["↑", "↓"], "in a menu: move"], [["Home", "End"], "in a menu: first / last item"], [["Enter", "Space"], "in a menu: choose"],
                           [["a letter"], "in a menu: jump to the next item starting with it"], [["Esc", "Tab"], "close the menu"],
                           [["↑", "↓"], "in the console's line: recall an earlier line"], [["Enter"], "in the console's line: run it"],
                           [["↑", "↓"], "on the console's edge: resize it"]], "menus"],
  ];
  // the keys onKey handles (by ev.key); onKey returns at once for any other key (Shift only repaints the hint line)
  const KEY_TABLE = ["?", "h", "Escape", "ArrowRight", "ArrowLeft", "ArrowUp", "ArrowDown", "Enter", "f", "0", "+", "=", "-", "_",
                     "g", "x", "X", "u", "i", "s", "p", "r", "d", "/", "o"];
  // the help window's closing sentence, read from the Plan first switch when the window opens (G3)
  function helpSentence(planFirst) {
    return "⌘ is Ctrl outside macOS. The map's keys work while the map has focus (click it once); p, h and ? work anywhere on " +
      "the Map view. Show runs in the console; Chat opens the Chat tab; correct a field with ✎ in the Overview tab. " +
      (planFirst
        ? "Plan first is on: Probe, Drift and Evaluate from a menu, the side panel, a key or the multi-select put their plan in the console (Run sends it)."
        : "Plan first is off: Probe, Drift and Evaluate from a menu, the side panel, a key or the multi-select run at once; they still stop at the plan on a warning or a large plan.") +
      " Removal always shows its dry run first.";      // no process text on screen (the decision is in contextmenu.js)
  }

  // ---------------------------------------------------------------- page
  function svg(tag, attrs, ...kids) {
    const e = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === undefined || v === null || v === false) continue;
      if (k === "text") e.textContent = String(v);
      else if (k.startsWith("on") && typeof v === "function") e.addEventListener(k.slice(2), v);
      else e.setAttribute(k, String(v));
    }
    for (const kid of kids.flat()) if (kid) e.append(kid);
    return e;
  }
  function store() { try { return root.localStorage; } catch (e) { return null; } }
  function load(key, dflt) { try { const v = JSON.parse(store().getItem(key)); return v === null ? dflt : v; } catch (e) { return dflt; } }
  function save(key, v) { try { store().setItem(key, JSON.stringify(v)); } catch (e) { /* storage is best effort */ } }

  const INSP_W_KEY = "mll-gui.map.insp.width";
  const NAMES_KEY = "mll-gui.map.names";          // 0.18.0: "fit" (default) or "all": or "none"
  const NAMES_MODES = ["fit", "all", "none"];
  // the next Names mode in the cycle fit → all → none → fit; anything unknown counts as fit (pure)
  function nextNames(mode) { const i = NAMES_MODES.indexOf(mode); return NAMES_MODES[(i < 0 ? 1 : i + 1) % NAMES_MODES.length]; }
  const S = { mounted: false, models: [], group: load("mll-gui.map.group", "family"), within: load("mll-gui.map.within", ""), kind: "", hostGroup: "", doc: null,
              flagged: load("mll-gui.map.flagged", false) === true, special: load("mll-gui.map.special", false) === true, multi: new Set(), visited: new Set(), q: "", lineage: true,
              view: { k: 1, x: 0, y: 0 }, names: NAMES_MODES.includes(load(NAMES_KEY, "fit")) ? load(NAMES_KEY, "fit") : "fit", lay: null, sel: null, inspTab: load("mll-gui.map.insp.tab", "info"), inspW: load(INSP_W_KEY, null), fit: null, autofit: (() => { try { return store().getItem("mll-gui.map.insp.autofit") === "1"; } catch (e) { return false; } })(), full: null, second: null, ctx: null, els: null, hoverId: null,
              focus: load(FOCUS_KEY, false) === true, path: null, pathPick: null };

  function within() { return S.within && S.within !== S.group ? S.within : ""; }
  function pinsKey() { return "mll-gui.map.pins." + S.group + (within() ? "." + within() : ""); }
  function collapsedKey() { return "mll-gui.map.collapsed." + S.group + (within() ? "." + within() : ""); }

  function visibleModels() {
    return S.models.filter((m) => (!S.kind || m.kind === S.kind) && (!S.flagged || badgesOf(m).length) && (!S.special || specialsOf(m).length) &&
                                  (!S.hostGroup || M.inHostGroup(m, S.hostGroup)));
  }
  function matches(m) { return matchesQ(m, S.q); }

  function mount(work, ctx, models, focusId, doc) {
    const { el } = M;
    removeHelpKeys();                          // 0.34.2 (review M3): a new map starts with no help listener
    S.ctx = ctx; S.models = models || []; S.doc = doc || null;
    const offered = groupsFor(S.doc), has = (id) => offered.some((g) => g.id === id);
    if (!has(S.group)) S.group = "family";      // 0.48.0: a remembered Host group on an older core
    if (S.within && !has(S.within)) S.within = "";
    work.classList.add("full");
    const stage = svg("svg", { class: "map-svg", tabindex: "0", role: "application",
                               "aria-label": "Model map. Shift-drag on the background draws a lasso to select several models. Arrow keys move between models, Enter opens, f fits, g changes grouping, x collapses a sub-cluster, shift-X its cluster, + and - zoom." });
    const defs = svg("defs", {}, svg("marker", { id: "map-arrow", viewBox: "0 0 10 10", refX: "9", refY: "5", markerWidth: "7", markerHeight: "7", orient: "auto-start-reverse" },
      svg("path", { d: "M0,0 L10,5 L0,10 z", class: "arrowhead" })),
      svg("pattern", { id: "map-grid", width: "32", height: "32", patternUnits: "userSpaceOnUse" }, svg("circle", { cx: "1", cy: "1", r: "1", class: "griddot" })));
    const grid = svg("rect", { class: "map-grid", x: "-50000", y: "-50000", width: "100000", height: "100000", fill: "url(#map-grid)" });
    const vp = svg("g", { class: "viewport" });
    const lHulls = svg("g", { class: "hulls" }), lEdges = svg("g", { class: "edges" }), lNodes = svg("g", { class: "nodes" }), lLabels = svg("g", { class: "clabels" });
    const lLift = svg("g", { class: "lift", "aria-hidden": "true" });
    const lPath = svg("g", { class: "paths", "aria-hidden": "true" });   // 0.44.0: the found path, above the lineage arrows     // 0.13.0 (M4): above every label, no pointer
    const lLasso = svg("g", { class: "lasso" });
    vp.append(grid, lHulls, lEdges, lPath, lNodes, lLabels, lLift, lLasso);
    S.liftHover = null; S.liftKey = null; S.liftSig = null; S.liftOff = false;
    stage.append(defs, vp);

    // toolbar
    const search = el("input", { type: "search", class: "map-search", placeholder: "Find a model…  ( / )", "aria-label": "Find a model on the map", value: S.q });
    const groupBar = el("div", { class: "seg", role: "radiogroup", "aria-label": "Cluster by" },
      offered.map((g) => el("button", { type: "button", role: "radio", "data-g": g.id, "aria-checked": g.id === S.group ? "true" : "false", text: g.label })));
    const withinSel = el("select", { class: "map-within", "aria-label": "Sub-clusters within each cluster", title: "Sub-clusters: a second grouping inside each bubble" });
    const kindBar = el("div", { class: "seg", role: "radiogroup", "aria-label": "Kind" },
      [["", "All"], ["file", "Files"], ["endpoint", "Endpoints"]].map(([v, t]) => el("button", { type: "button", role: "radio", "data-k": v, "aria-checked": v === S.kind ? "true" : "false", text: t })));
    const hostSel = el("select", { class: "map-within", "aria-label": "Host group", title: "Show only one kind of host: labs, cloud platforms, inference hosts or routers (a sorting aid, not a measurement)" });
    const linBtn = el("button", { type: "button", class: "tog", "aria-pressed": S.lineage ? "true" : "false", text: "Lineage" });
    const flagBtn = el("button", { type: "button", class: "tog", "aria-pressed": S.flagged ? "true" : "false", text: "Badges only",
                                   title: "Show only models with a badge: indicators, drift, watchlist hit, parent removed, opaque file" });
    const specBtn = el("button", { type: "button", class: "tog", "aria-pressed": S.special ? "true" : "false", text: "Special only",
                                   title: "Show only special models: Free, Anonymous (no credentials at all), watchlist hit (as the catalogue's Special filter)" });
    const zoomOut = el("button", { type: "button", class: "icon", "aria-label": "Zoom out (-)", title: "Zoom out (-)", text: "−" });
    const zoomIn = el("button", { type: "button", class: "icon", "aria-label": "Zoom in (+)", title: "Zoom in (+)", text: "+" });
    const fitBtn = el("button", { type: "button", class: "icon wide", title: "Fit everything (f)", text: "Fit" });
    const resetBtn = el("button", { type: "button", class: "icon wide", title: "Forget dragged positions and expand every cluster", text: "Re-layout" });
    // owner (2026-11-30): collapse or expand every bubble at once (Shift-click: only the sub-bubbles inside each cluster)
    const collapseBtn = el("button", { type: "button", class: "icon wide", text: "Collapse all",
                                       title: "Collapse every cluster to one bubble (Shift-click: collapse only the sub-bubbles)" });
    const expandBtn = el("button", { type: "button", class: "icon wide", text: "Expand all", title: "Expand every bubble and cluster" });
    const stats = el("span", { class: "map-stats muted" });
    // 0.44.0: Find a path; Whole map | Focus (remembered in mll-gui.map.focus, key o)
    const pathBtn = el("button", { type: "button", class: "tog", "aria-pressed": "false", text: "Path",
                                   title: "Find a path between two models: the selected one (or the next click), then click or find the end. Esc cancels." });
    const viewSeg = el("div", { class: "seg", role: "radiogroup", "aria-label": "Whole map or focus" },
      [["whole", "Whole map", "Every model at full strength"], ["focus", "Focus", "Keep the selected model's lineage, its cluster and the path; dim the rest (o)"]]
        .map(([v, t, ti]) => el("button", { type: "button", role: "radio", "data-v": v, title: ti, "aria-checked": (v === "focus") === S.focus ? "true" : "false", text: t })));
    const helpBtn = el("button", { type: "button", class: "icon", "aria-label": "Keys and features (?)", title: "Keys and features (?)", text: "?", onclick: () => toggleHelp() });
    // owner (2026-11-30): Names fit | all | none (overlapping cluster names hidden, every name drawn, or no names; hover
    // still lifts a name and the card names its cluster)
    const namesNote = el("span", { class: "map-stats muted names-note", title: "Overlapping cluster names are hidden; hover a cluster, zoom in or set Names: all" });
    const namesBtn = el("button", { type: "button", class: "icon wide", text: "Names: " + S.names,
                                    title: "Cluster names (click to cycle): fit hides names that would overlap (bigger clusters first); all draws every name; none draws no names" });
    // owner (2026-11-30): row 1 = search and filters, row 2 = the view tools from Collapse all to ?, stats on the right
    const bar = el("div", { class: "map-bar glass" },
                   el("div", { class: "bar-row" }, search, el("span", { class: "lbl", text: "Cluster" }), groupBar,
                      el("span", { class: "lbl", text: "within" }), withinSel, kindBar, hostSel, linBtn, flagBtn, specBtn, viewSeg, pathBtn),
                   el("div", { class: "bar-row tools" }, collapseBtn, expandBtn, zoomOut, zoomIn, fitBtn, resetBtn, namesBtn, helpBtn,
                      el("span", { class: "sp" }), namesNote, stats));
    const insp = el("aside", { class: "map-insp glass", "aria-live": "polite", hidden: true });
    const mini = svg("svg", { class: "map-mini-svg", "aria-hidden": "true" });
    const miniBox = el("div", { class: "map-mini glass", title: "Minimap: click to move there" });
    miniBox.append(mini);
    const hintLine = el("div", { class: "lg-row hint-line", "aria-live": "polite" });
    const legend = el("div", { class: "map-legend glass muted small" }, hintLine,
      el("div", { class: "lg-row" }, el("span", { class: "lg file" }), "file ", el("span", { class: "lg ep" }), "endpoint ", el("span", { class: "lg ln" }), "lineage ",
        el("span", { class: "lg pth", title: "A found path (Path): solid = lineage, dashed = same host, dotted = same provider, dash-dot = same family" }), "path (Path); Focus (o) keeps the selected model's lineage and cluster"),
      el("div", { class: "lg-row" }, BADGES.flatMap((b) => [el("span", { class: "lg-b b-" + b.id, text: b.glyph }), b.label + "  "])),
      el("div", { class: "lg-row" }, "special: ", legendSpecials()
        .flatMap((x) => [el("span", { class: "lg-b s-" + x.id, title: x.title || x.label, text: x.glyph }), x.label + "  "])));
    const tip = el("div", { class: "map-tip", hidden: true });
    const pathBox = el("div", { class: "map-pathbox glass", hidden: true, role: "region", "aria-label": "Path between two models", "aria-live": "polite" });
    const helpNote = el("p", { class: "muted small", text: helpSentence(!M.runButton || M.runButton.current() !== false) });
    const helpBox = el("div", { class: "map-help glass", hidden: true, role: "dialog", "aria-label": "Map keys and features" },
      el("div", { class: "insp-head" }, el("strong", { text: "Map keys and features" }),
        el("button", { type: "button", class: "icon tiny", "aria-label": "Close", title: "Close (?, h or Esc)", text: "✕", onclick: () => toggleHelp(false) })),
      el("div", { class: "help-cols" }, KEYS.map(([title, rows]) => el("section", {}, el("h4", { text: title }),
        el("dl", {}, rows.flatMap(([keys, what]) => [el("dt", {}, keyNodes(keys)), el("dd", { text: what })]))))),
      helpNote);
    // 0.18.0: the cluster hover card: a dwell element whose CSS animation end shows it (no timers),
    // a leader line in screen pixels, and the card itself; none of them takes the pointer
    const dwell = el("span", { class: "map-dwell", "aria-hidden": "true" });
    const leader = svg("svg", { class: "map-leader", "aria-hidden": "true" });
    const card = el("div", { class: "map-card glass", "aria-hidden": "true", hidden: true });   // review M5: `i` speaks it
    const wrap = el("div", { class: "map-wrap" }, stage, bar, insp, miniBox, legend, tip, pathBox, helpBox, leader, card, dwell);
    dwell.addEventListener("animationend", (ev) => { if (ev.animationName === "map-dwell") showCard(); });
    work.append(wrap);
    S.els = { pathBtn, viewSeg, pathBox, lPath, hintLine, helpBox, helpNote, flagBtn, specBtn, stage, vp, lHulls, lEdges, lNodes, lLabels, lLift, lLasso, search, groupBar, withinSel, kindBar, hostSel, linBtn, insp, mini, miniBox, stats, namesNote, tip, wrap, dwell, leader, card };
    S.mounted = true;
    setInspW(S.inspW);
    if (M.onPendingChange) M.onPendingChange(paintPending);
    if (M.runButton) M.runButton.onPlanFirstChange(onPlanFirst);     // 0.34.2 (review m4): titles follow the switch

    search.addEventListener("input", () => { S.q = search.value; paintMatches(); });
    search.addEventListener("focus", () => updateHint("search"));
    search.addEventListener("blur", () => updateHint(null));
    search.addEventListener("keydown", (e) => {
      if (e.key === "Enter") { e.preventDefault(); const hit = S.lay.nodes.filter((n) => matches(n.model)); if (hit.length) { if (S.pathPick) { pathPicked(hit[0].id); stage.focus(); return; } select(hit[0].id); zoomTo(hit); stage.focus(); } }
      if (e.key === "Escape") { e.stopPropagation(); search.value = ""; S.q = ""; paintMatches(); stage.focus(); }
    });
    groupBar.addEventListener("click", (e) => { const b = e.target.closest("button[data-g]"); if (b) setGroup(b.getAttribute("data-g")); });
    withinSel.addEventListener("change", () => { S.within = withinSel.value; save("mll-gui.map.within", S.within); relayout(true); });
    fillWithin();
    fillHostGroups();
    hostSel.addEventListener("change", () => { S.hostGroup = hostSel.value; relayout(true); });
    kindBar.addEventListener("click", (e) => { const b = e.target.closest("button[data-k]"); if (b) { S.kind = b.getAttribute("data-k"); relayout(true); } });
    flagBtn.addEventListener("click", () => { S.flagged = !S.flagged; save("mll-gui.map.flagged", S.flagged); flagBtn.setAttribute("aria-pressed", S.flagged ? "true" : "false"); relayout(true); });
    specBtn.addEventListener("click", () => { S.special = !S.special; save("mll-gui.map.special", S.special); specBtn.setAttribute("aria-pressed", S.special ? "true" : "false"); relayout(true); });
    pathBtn.addEventListener("click", () => { if (S.pathPick || S.path) cancelPath(); else startPath(); });
    viewSeg.addEventListener("click", (e) => { const b = e.target.closest("button[data-v]"); if (b) setFocus(b.getAttribute("data-v") === "focus"); });
    linBtn.addEventListener("click", () => { S.lineage = !S.lineage; linBtn.setAttribute("aria-pressed", S.lineage ? "true" : "false"); S.els.lEdges.classList.toggle("off", !S.lineage); });
    zoomIn.addEventListener("click", () => zoomBy(1.3));
    zoomOut.addEventListener("click", () => zoomBy(1 / 1.3));
    fitBtn.addEventListener("click", () => fit(true));
    resetBtn.addEventListener("click", () => { save(pinsKey(), {}); save(collapsedKey(), []); relayout(true); });
    collapseBtn.addEventListener("click", (ev) => setCollapsed(collapseKeys(S.lay, ev.shiftKey ? "sub" : "all")));
    expandBtn.addEventListener("click", () => setCollapsed([]));
    namesBtn.addEventListener("click", () => {
      S.names = nextNames(S.names);
      save(NAMES_KEY, S.names);
      namesBtn.textContent = "Names: " + S.names;
      S.declutterKey = null; declutter();
    });
    miniBox.addEventListener("click", onMiniClick);
    bindPointer(stage);
    stage.addEventListener("keydown", onKey);
    stage.addEventListener("blur", () => { if (S.liftKey) { S.liftKey = null; paintLift(); } });

    relayout(false);
    if (S.multi.size >= 2) { paintSelection(); renderInspector(); fit(false); }   // back from a form: the selection stays
    else if (focusId && S.lay.nodes.some((n) => n.id === focusId)) { select(focusId); zoomTo([S.lay.nodes.find((n) => n.id === focusId)], 1.2, false); }
    else fit(false);
    S.hintShown = null; S.passing = null;
    updateHint();
    stage.focus({ preventScroll: true });
  }

  function keyNodes(keys) { const { el } = M; return keys.map((k) => el("kbd", { text: k })); }
  // repaint the hint line only when its context changes
  function updateHint(passing) {
    if (!S.els) return;
    if (passing !== undefined) S.passing = passing;
    const sn = S.sel && nodeOf(S.sel);
    if (S.hintSticky) {                  // 0.18.1 (row C5): the `i` summary stays until the selection changes or Esc
      if (S.hintShown !== "sticky") { S.hintShown = "sticky"; S.els.hintLine.textContent = S.hintSticky; }
      return;
    }
    const key = hintKey({ pathPick: Boolean(S.pathPick), focus: S.focus && !S.sel && !S.path, passing: S.passing, multi: S.multi.size, sel: S.sel, second: S.second, far: S.view.k < 0.3, pinned: Boolean(sn && sn.pinned) });
    if (key === S.hintShown) return;
    S.hintShown = key;
    const { el } = M;
    M.clear(S.els.hintLine).append(...HINTS[key].map(([keys, what]) => el("span", { class: "hk" }, keyNodes(keys), " " + what)));
  }
  // 0.34.2 (owner bug report 2026-12-07,, review M2, M3): every way of opening or closing the help goes
  // through toggleHelp (?, h, the ? button, the map menu, keys.js on the Map view); while it is open one capture listener on
  // the document takes ?, h and Esc from anywhere (not in a text field, not with Ctrl/Cmd/Alt), stops them (so the map's
  // onKey and keys.js never see them: no reopen, no console toggle, no selection cleared) and closes it.
  function toggleHelp(open) {
    if (!S.els) { removeHelpKeys(); return; }
    const b = S.els.helpBox, show = open === undefined ? b.hidden : open;
    if (show && S.els.helpNote) S.els.helpNote.textContent = helpSentence(!M.runButton || M.runButton.current() !== false);
    b.hidden = !show;
    if (show) addHelpKeys();
    else { removeHelpKeys(); if (S.els.stage) S.els.stage.focus({ preventScroll: true }); }
  }
  function isTyping(t) { return Boolean(t && (/^(INPUT|TEXTAREA|SELECT)$/.test(String(t.tagName || "").toUpperCase()) || t.isContentEditable)); }
  function helpKeys(ev) {
    if (!S.els || !S.mounted) { removeHelpKeys(); return; }
    if (ev.ctrlKey || ev.metaKey || ev.altKey || isTyping(ev.target)) return;
    if (ev.key !== "?" && ev.key !== "h" && ev.key !== "Escape") return;
    if (M.settings && M.settings.hasFocus()) return;                  // 0.53.0: the Settings panel has the keys
    ev.preventDefault(); ev.stopPropagation();
    toggleHelp(false);
  }
  function addHelpKeys() {
    if (S.helpKeys || typeof document === "undefined" || typeof document.addEventListener !== "function") return;
    S.helpKeys = helpKeys;
    document.addEventListener("keydown", helpKeys, true);
  }
  function removeHelpKeys() {
    if (!S.helpKeys) return;
    if (typeof document !== "undefined" && typeof document.removeEventListener === "function") document.removeEventListener("keydown", S.helpKeys, true);
    S.helpKeys = null;
  }
  function helpOpen() { return Boolean(S.els && S.els.helpBox && !S.els.helpBox.hidden); }

  function unmount() { removeHelpKeys(); S.mounted = false; S.els = null; }

  // the side panel's action row and the multi-select follow the Plan first switch (labels and titles read when drawn)
  function onPlanFirst() {
    if (!S.mounted || !S.els || !S.els.insp) return;
    if (S.els.helpNote) S.els.helpNote.textContent = helpSentence(!M.runButton || M.runButton.current() !== false);
    if (S.multi.size >= 2) { renderMulti(); return; }
    const m = S.sel && S.models.find((x) => x.model_id === S.sel);
    const old = typeof S.els.insp.querySelector === "function" ? S.els.insp.querySelector(".insp-run") : null;
    if (m && old && typeof old.replaceWith === "function") { const row = actionRow(m); if (row) old.replaceWith(row); }
  }

  // the "within" choices: nothing, or any grouping other than the outer one
  function fillWithin() {
    const { el } = M, sel = S.els.withinSel;
    M.clear(sel).append(el("option", { value: "", text: "(nothing)" }));
    for (const g of groupsFor(S.doc)) if (g.id !== "none" && g.id !== S.group) sel.append(el("option", { value: g.id, text: g.label }));
    sel.value = within();
  }

  // 0.48.0: the Host group filter (this page only, like Kind); absent on an older core
  function fillHostGroups() {
    const sel = S.els.hostSel;
    S.hostGroup = M.paintHostGroups(M.el, sel, S.doc, S.hostGroup, "Host group");
    sel.hidden = !M.hasHostGroups(S.doc);
  }

  function setGroup(id) {
    S.group = groupDef(id).id; save("mll-gui.map.group", S.group);
    for (const b of S.els.groupBar.querySelectorAll("button")) b.setAttribute("aria-checked", b.getAttribute("data-g") === S.group ? "true" : "false");
    fillWithin();
    relayout(true);
  }

  function relayout(animate, keepView) {
    const e = S.els;
    for (const b of e.kindBar.querySelectorAll("button")) b.setAttribute("aria-checked", b.getAttribute("data-k") === S.kind ? "true" : "false");
    const prev = new Map(S.lay ? S.lay.nodes.map((n) => [n.id, n]) : []);
    S.lay = layout(visibleModels(), { group: S.group, within: within(), collapsed: new Set(load(collapsedKey(), [])), pins: load(pinsKey(), {}) });
    paint(animate ? prev : null);
    const subs = S.lay.clusters.length - S.lay.outers.filter((c) => c.collapsed || c.solo).length;
    e.stats.textContent = S.lay.nodes.length + " shown · " + S.lay.outers.length + " clusters" + (subs ? " · " + subs + " sub" : "") + " · " + S.models.length + " models";
    if (animate && !keepView) fit(true);
    if (S.sel && !S.lay.nodes.some((n) => n.id === S.sel)) select(null); else paintSelection();
  }

  // a collapsed bubble's tooltip
  function cnodeTitle(c) {
    const flagged = c.members.filter((m) => badgesOf(m).length).length;
    return M.show(c.key, 200) + ": " + c.members.length + " models" + (flagged ? ", " + flagged + " with badges" : "") + " (click to expand, drag to move)";
  }
  // one model's node, drawn at `at` (mount, relayout and update share it:)
  function nodeEl(n, at) {
    const m = n.model, file = m.kind === "file";
    const shape = file ? svg("rect", { class: "shape", x: String(-NODE_R), y: String(-NODE_R), width: String(2 * NODE_R), height: String(2 * NODE_R), rx: "9" })
                       : svg("circle", { class: "shape", r: String(NODE_R) });
    const dn = M.displayName(m, m.model_id), name = dn.label ? m.model_id : dn.text;   // 0.28.0: the monogram as before
    const g = svg("g", { class: "node m" + famColor(m) + (file ? " file" : " ep") + (n.pinned ? " pinned" : ""), "data-id": n.id },
      svg("circle", { class: "halo", r: String(NODE_R + 7) }), shape,
      svg("text", { class: "mono-t", "text-anchor": "middle", dy: "0.35em", text: M.monogram ? M.monogram(name) : "?" }),
      svg("text", { class: "nlabel" + (dn.label ? " name-label" : ""), "text-anchor": "middle", y: String(NODE_R + 15), text: trunc(M.nameText(dn, dn.label ? 26 : 80), 26) }),
      badgesOf(m).map((b, i) => {      // along the top-right arc, clockwise from about 1 o'clock
        const a = (-50 + i * 34) * Math.PI / 180, R = NODE_R + 2;
        return svg("g", { class: "badge b-" + b.id, transform: "translate(" + (Math.cos(a) * R).toFixed(1) + "," + (Math.sin(a) * R).toFixed(1) + ")" },
          svg("circle", { r: "7.5" }), svg("text", { "text-anchor": "middle", dy: "0.35em", text: b.glyph }));
      }),
      n.pinned ? svg("circle", { class: "pin", cx: String(-NODE_R * 0.75), cy: String(-NODE_R * 0.75), r: "3.5" }) : null);
    g.style.transform = "translate(" + at.x + "px," + at.y + "px)";
    return g;
  }

  // 0.12.0: new data for the same layout (mapChange said "update"): every node is redrawn in place
  // from the new model, and the view transform, pins, collapsed bubbles, selection, cluster counts and the layout
  // itself stay; the open side panel reads its model again. The model order of the first mount is kept, so a later
  // relayout (a filter, a regroup) places the models as before.
  function update(models, doc) {
    const byId = new Map((models || []).map((m) => [m.model_id, m]));
    S.models = S.models.map((m) => byId.get(m.model_id) || m);
    if (doc) S.doc = doc;
    if (!S.els || !S.lay) return;
    fillHostGroups();
    for (const c of S.lay.outers.concat(S.lay.clusters)) c.members = c.members.map((m) => byId.get(m.model_id) || m);
    for (const x of S.lit || []) x.classList.remove("lit");
    S.lit = []; S.hoverId = null; S.liftHover = null; S.els.stage.classList.remove("focusing"); S.els.tip.hidden = true;
    for (const n of S.lay.nodes) {
      const m = byId.get(n.id);
      if (!m) continue;
      n.model = m;
      const g = nodeEl(n, n);
      if (n.g && n.g.parentNode) n.g.replaceWith(g); else S.els.lNodes.append(g);
      n.g = g;
    }
    for (const c of S.lay.clusters) if (c.collapsed && c.g) { const t = c.g.querySelector("title"); if (t) t.textContent = cnodeTitle(c); }
    paintSelection();
    paintMatches();
    paintMini();
    S.liftSig = null; paintLift();     // M4: the keyboard's lift follows the redrawn node (its new name)
    refreshOverlays();                 // 0.44.0: new host/provider/family may change the path
    if (S.sel || S.multi.size >= 2) { S.full = null; renderInspector(); }
  }

  function paint(prev) {
    const { el } = M;
    const e = S.els;
    M.clear(e.lHulls); M.clear(e.lEdges); M.clear(e.lNodes); M.clear(e.lLabels);
    S.lit = [];
    const fNodes = document.createDocumentFragment(), gliders = [];
    // a label above a bubble: [muted path ›] name count ⊖
    const label = (c, rel, sub) => svg("g", { class: "clabel m" + c.color + (sub ? " sub" : ""), "data-cluster": c.key },
      c.lab = svg("text", { x: String(c.x), y: String(c.y - c.r - (sub ? 7 : 10)), "text-anchor": "middle" },
        rel.length > 1 ? svg("tspan", { class: "cl-path", text: trunc(M.show(rel.slice(0, -1).join(SPLIT_SEP), 80), 30) + SPLIT_SEP }) : null,
        svg("tspan", { class: "cl-name", text: trunc(M.show(rel[rel.length - 1], 80), 34) }),
        svg("tspan", { class: "cl-count", dx: "6", text: String(c.members.length) }),
        svg("tspan", { class: "cl-act", dx: "8", text: "⊖" })),
      svg("title", { text: "Collapse " + M.show(c.key, 200) + (sub ? "" : " (x)") }), (c.labDy = sub ? 7 : 10, c.labLocal = false, c.labSub = sub, null));
    for (const ot of S.lay.outers) {
      if (ot.collapsed || ot.solo) continue;
      const hull = svg("circle", { class: "hull outer m" + ot.color, cx: String(ot.x), cy: String(ot.y), r: String(ot.r), "data-cluster": ot.key });
      e.lHulls.append(hull);
      ot.hull = hull;
      e.lLabels.append(ot.labG = label(ot, ot.path, false));
    }
    for (const c of S.lay.clusters) {
      const rel = c.parent && !c.parent.solo ? c.path.slice(1) : c.path, sub = Boolean(c.parent && !c.parent.solo);
      if (c.collapsed) {
        const g = c.g = svg("g", { class: "cnode m" + c.color + (sub ? " sub" : "") + (c.pinned ? " pinned" : ""), "data-cluster": c.key, tabindex: "-1" },
          svg("circle", { class: "cbubble", r: String(c.r) }),
          svg("text", { class: "ccount", "text-anchor": "middle", dy: "0.35em", text: String(c.members.length) }),
          c.lab = svg("text", { class: "cname", "text-anchor": "middle", y: String(c.r + 18), text: trunc(M.show(rel[rel.length - 1], 80), 28) }),
          svg("title", { text: cnodeTitle(c) }));
        g.style.transform = "translate(" + c.x + "px," + c.y + "px)";
        c.labLocal = true; c.labSub = sub;
        fNodes.append(g);
        continue;
      }
      const hull = svg("circle", { class: "hull m" + c.color + (sub ? " sub" : ""), cx: String(c.x), cy: String(c.y), r: String(c.r), "data-cluster": c.key });
      e.lHulls.append(hull);
      c.hull = hull;
      e.lLabels.append(c.labG = label(c, rel, sub));
    }
    for (const n of S.lay.nodes) {
      const from = prev && prev.get(n.id);
      const g = nodeEl(n, from || n);
      if (from && (from.x !== n.x || from.y !== n.y)) gliders.push(n);
      fNodes.append(g);
      n.g = g;
    }
    e.lNodes.append(fNodes);
    if (gliders.length) {                // start where they were, then glide to the new place (CSS transition)
      e.lNodes.getBoundingClientRect(); // one reflow commits every start position
      for (const n of gliders) { n.g.classList.add("glide"); n.g.style.transform = "translate(" + n.x + "px," + n.y + "px)"; }
    }
    paintEdges();
    e.lEdges.classList.toggle("off", !S.lineage);
    if (prev) {                          // edges and bubbles fade in after the nodes moved
      e.vp.classList.add("moving");
      const done = () => { if (S.els) S.els.vp.classList.remove("moving"); };
      if (gliders.length) gliders[0].g.addEventListener("transitionend", done, { once: true }); else done();
    }
    paintMatches();
    paintMini();
    S.declutterKey = null;
    declutter();
    S.liftHover = null; S.liftSig = null; paintLift();
    refreshOverlays();
  }

  // hide the labels that would overlap a more important one at this zoom (bigger clusters win; outer before sub)
  const BOXES = new WeakMap();      // label element -> its unscaled box (labels are new elements after every redraw)
  function declutter() {
    const e = S.els; if (!e || !S.lay) return;
    // 0.18.0: names are enlarged by --ls-* when zoomed out, so overlaps change with every zoom step (the key is the
    // rounded scale, not three zoom classes); getBBox ignores the CSS scale, so each box is scaled about its anchor
    const scl = (c) => labelStep(labelScale(S.view.k, ...(c.collapsed ? NAME_MIN.bubble : c.labSub ? NAME_MIN.sub : NAME_MIN.outer)));
    const zc = S.names + ":" + Math.round(Math.log(S.view.k) * 8);
    if (S.declutterKey === zc) return;
    S.declutterKey = zc;
    const seen = new Set(), items = [];
    for (const c of S.lay.outers.concat(S.lay.clusters)) if (c.lab && !seen.has(c) && c.lab.isConnected) { seen.add(c); items.push(c); }
    for (const c of items) c.lab.classList.remove("lhide");
    S.namesHidden = 0;
    if (S.names === "all") { paintNamesStat(); return; }
    if (S.names === "none") { for (const c of items) c.lab.classList.add("lhide"); paintNamesStat(); return; }
    const boxes = [];
    for (const c of items) {
      let b = BOXES.get(c.lab);                       // review M2: measured once per drawn label, not on every zoom step
      if (!b) { const g = c.lab.getBBox(); b = { x: g.x, y: g.y, width: g.width, height: g.height }; if (b.width) BOXES.set(c.lab, b); }
      if (!b.width) continue;
      const f = scl(c), ox = c.labLocal ? c.x : 0, oy = c.labLocal ? c.y : 0;
      const cx = b.x + b.width / 2 + ox, by = b.y + b.height + oy;         // transform-origin: centre bottom
      boxes.push({ c, x0: cx - b.width * f / 2, y0: by - b.height * f, x1: cx + b.width * f / 2, y1: by,
                   prio: (c.labSub ? 0 : 2e6) + (c.collapsed ? 1e6 : 0) + c.members.length });
    }
    boxes.sort((a, b) => b.prio - a.prio);
    const pad = 4 / S.view.k, kept = [];
    for (const b of boxes) {
      if (kept.some((k) => b.x0 < k.x1 + pad && b.x1 > k.x0 - pad && b.y0 < k.y1 + pad && b.y1 > k.y0 - pad)) { b.c.lab.classList.add("lhide"); S.namesHidden++; }
      else kept.push(b);
    }
    paintNamesStat();
  }
  function paintNamesStat() {
    const e = S.els; if (!e || !e.namesNote) return;
    e.namesNote.textContent = S.names === "none" ? "" : S.namesHidden ? S.namesHidden + " names hidden" : "";
  }

  // a dragged collapsed bubble: moved, its lineage arrows follow, the big bubble around it stretches
  function moveBubble(c, x, y) {
    c.x = x; c.y = y;
    if (c.g) { c.g.classList.add("pinned", "dragging"); c.g.style.transform = "translate(" + x + "px," + y + "px)"; }
    for (const ed of S.lay.edges) if (ed.p && ((ed.from.kind === "cluster" && ed.from.ref === c) || (ed.to.kind === "cluster" && ed.to.ref === c))) ed.p.setAttribute("d", edgePath(ed.from, ed.to));
    stretchOuter(c.parent);
  }
  function stretchOuter(ot) {
    if (!ot || ot.solo || !ot.hull) return;
    let rr = 0;
    for (const l of ot.leaves) rr = Math.max(rr, Math.hypot(l.x - ot.x, l.y - ot.y) + l.r);
    ot.r = rr + OUTER_PAD;
    ot.hull.setAttribute("r", ot.r.toFixed(1));
    if (ot.lab) { ot.lab.setAttribute("y", (ot.y - ot.r - ot.labDy).toFixed(1)); BOXES.delete(ot.lab); }   // review m2
  }
  function unpinBubble(key) {
    const pins = load(pinsKey(), {});
    if (!((CPIN + key) in pins)) return;
    delete pins[CPIN + key];
    save(pinsKey(), pins);
    relayout(true, true);
  }

  // a dragged node stretches (or shrinks back) its bubble, and the big bubble around it
  function stretch(c) {
    if (!c || c.collapsed) return;
    let r = NODE_R * 2;
    for (const n of S.lay.nodes) if (n.cluster === c) r = Math.max(r, Math.hypot(n.x - c.x, n.y - c.y) + NODE_R + 18);
    c.r = r;
    if (c.hull) c.hull.setAttribute("r", r.toFixed(1));
    if (c.lab && !c.labLocal) { c.lab.setAttribute("y", (c.y - r - c.labDy).toFixed(1)); BOXES.delete(c.lab); }
    const ot = c.parent;
    if (ot && !ot.solo && ot.hull) {
      let rr = 0;
      for (const l of ot.leaves) rr = Math.max(rr, Math.hypot(l.x - ot.x, l.y - ot.y) + l.r);
      ot.r = rr + OUTER_PAD;
      ot.hull.setAttribute("r", ot.r.toFixed(1));
      if (ot.lab) { ot.lab.setAttribute("y", (ot.y - ot.r - ot.labDy).toFixed(1)); BOXES.delete(ot.lab); }   // review m2
    }
  }

  function endXY(end) { return end.kind === "node" ? [end.ref.x, end.ref.y, NODE_R + 4] : [end.ref.x, end.ref.y, end.ref.r + 2]; }

  function edgePath(a, b) {
    const [x1, y1, r1] = endXY(a), [x2, y2, r2] = endXY(b);
    const dx = x2 - x1, dy = y2 - y1, d = Math.hypot(dx, dy) || 1;
    const sx = x1 + dx / d * r1, sy = y1 + dy / d * r1, ex = x2 - dx / d * r2, ey = y2 - dy / d * r2;
    const bend = Math.min(60, d * 0.18), mx = (sx + ex) / 2 - dy / d * bend, my = (sy + ey) / 2 + dx / d * bend;
    return "M" + sx.toFixed(1) + "," + sy.toFixed(1) + " Q" + mx.toFixed(1) + "," + my.toFixed(1) + " " + ex.toFixed(1) + "," + ey.toFixed(1);
  }

  function paintEdges() {
    const e = S.els;
    M.clear(e.lEdges);
    const frag = document.createDocumentFragment();
    for (const ed of S.lay.edges) {
      const p = svg("path", { class: "edge", d: edgePath(ed.from, ed.to), "marker-end": "url(#map-arrow)",
                              "data-from": ed.from.kind === "node" ? ed.from.ref.id : "", "data-to": ed.to.kind === "node" ? ed.to.ref.id : "" },
        svg("title", { text: "lineage" + (ed.field ? " (" + ed.field + ")" : "") }));
      ed.p = p;
      frag.append(p);
    }
    e.lEdges.append(frag);
  }

  function paintMatches() {
    if (!S.els) return;
    const q = S.q.trim();
    S.els.stage.classList.toggle("searching", Boolean(q));
    let hits = 0;
    for (const n of S.lay.nodes) { const ok = q ? matches(n.model) : false; n.g.classList.toggle("match", ok); if (ok) hits++; }
    // owner (2026-11-30): bubbles and clusters light up too: one whose own name matches, or that holds a matching model
    // (a collapsed bubble's hidden models included); the others dim like unmatched nodes
    for (const c of S.lay.outers.concat(S.lay.clusters)) {
      const ok = Boolean(q) && clusterMatches(c, q, matches);
      for (const x of [c.g, c.hull, c.labG]) if (x) x.classList.toggle("match", ok);
      if (ok && c.collapsed) hits++;
    }
    S.els.search.classList.toggle("nohit", Boolean(q) && hits === 0);
  }

  // ---------------------------------------------------------------- view transform
  function applyView(glide) {
    const vp = S.els.vp, v = S.view;
    vp.classList.toggle("glidev", Boolean(glide));
    vp.style.transform = "translate(" + v.x + "px," + v.y + "px) scale(" + v.k + ")";
    S.els.stage.classList.toggle("far", v.k < 0.55);
    S.els.stage.classList.toggle("very-far", v.k < 0.3);
    for (const [name, [base, min]] of Object.entries(NAME_MIN)) {      // 0.18.0: names keep a readable on-screen size;
      const q = labelStep(labelScale(v.k, base, min)).toFixed(3);   // review M2/m3: log-sized steps, set only where used
      const host = name === "bubble" ? S.els.lNodes : S.els.lLabels;
      S.lsSet = S.lsSet || {};
      if (S.lsSet[name] !== q || S.lsHost !== S.els.lLabels) { S.lsSet[name] = q; host.style.setProperty("--ls-" + name, q); }
    }
    paintMiniView();
    updateHint();
    declutter();
    paintLift();                         // a zoom change while lifted decides again
    S.lsHost = S.els.lLabels;           // a remount gets fresh layers: set every variable once again
    hideCard();                          // 0.18.0: the card is anchored in screen pixels
  }
  function size() { const r = S.els.stage.getBoundingClientRect(); return [r.width || 800, r.height || 600]; }
  function inset() {
    const r = S.els.stage.getBoundingClientRect(), bar = S.els.wrap.querySelector(".map-bar").getBoundingClientRect();
    const insp = inspWidth(), lg = S.els.wrap.querySelector(".map-legend").getBoundingClientRect();
    return { top: bar.bottom - r.top, right: insp, bottom: Math.max(40, r.bottom - lg.top), left: 0 };
  }
  function fit(glide) { const [w, h] = size(); S.view = fitView(bounds(S.lay), w, h, 1.6, inset()); applyView(glide); }
  function zoomTo(nodes, maxK, glide) {
    if (!nodes.length) return;
    const b = { x0: Infinity, y0: Infinity, x1: -Infinity, y1: -Infinity };
    for (const n of nodes) { b.x0 = Math.min(b.x0, n.x - 90); b.y0 = Math.min(b.y0, n.y - 90); b.x1 = Math.max(b.x1, n.x + 90); b.y1 = Math.max(b.y1, n.y + 90); }
    const [w, h] = size(); S.view = fitView(b, w, h, maxK || 1.4, inset()); applyView(glide !== false);
  }
  function zoomBy(f, cx, cy) {
    const [w, h] = size(); const v = S.view;
    const sn = cx === undefined && S.sel ? nodeOf(S.sel) : null;
    if (sn && sn.g) {                     // owner (2026-11-30): with a selection, zoom towards it (kept inside the view)
      S.view = zoomFocus(v, sn, f, [w, h], inset());
      applyView(true);
      return;
    }
    const px = cx === undefined ? w / 2 : cx, py = cy === undefined ? h / 2 : cy;
    const k = Math.max(0.08, Math.min(4, v.k * f)), r = k / v.k;
    S.view = { k, x: px - (px - v.x) * r, y: py - (py - v.y) * r };
    applyView(cx === undefined);
  }
  function toWorld(cx, cy) { const v = S.view; return [(cx - v.x) / v.k, (cy - v.y) / v.k]; }

  // ---------------------------------------------------------------- minimap
  let miniT = null;
  function paintMini() {
    const e = S.els, b = bounds(S.lay), W = 180, H = 120;
    const k = Math.min(W / (b.x1 - b.x0 || 1), H / (b.y1 - b.y0 || 1)) * 0.9;
    const ox = W / 2 - k * (b.x0 + b.x1) / 2, oy = H / 2 - k * (b.y0 + b.y1) / 2;
    miniT = { k, ox, oy };
    M.clear(e.mini);
    e.mini.setAttribute("viewBox", "0 0 " + W + " " + H);
    for (const c of S.lay.outers.filter((x) => !x.collapsed && !x.solo).concat(S.lay.clusters)) e.mini.append(svg("circle", { class: "mh m" + c.color, cx: (ox + k * c.x).toFixed(1), cy: (oy + k * c.y).toFixed(1), r: Math.max(1.5, k * c.r).toFixed(1) }));
    for (const n of S.lay.nodes) e.mini.append(svg("circle", { class: "mn m" + famColor(n.model), cx: (ox + k * n.x).toFixed(1), cy: (oy + k * n.y).toFixed(1), r: "1.6" }));
    e.miniView = svg("rect", { class: "mv" });
    e.mini.append(e.miniView);
    paintMiniView();
  }
  function paintMiniView() {
    const e = S.els; if (!e || !e.miniView || !miniT) return;
    const [w, h] = size(); const [x0, y0] = toWorld(0, 0), [x1, y1] = toWorld(w, h);
    e.miniView.setAttribute("x", (miniT.ox + miniT.k * x0).toFixed(1)); e.miniView.setAttribute("y", (miniT.oy + miniT.k * y0).toFixed(1));
    e.miniView.setAttribute("width", Math.max(2, miniT.k * (x1 - x0)).toFixed(1)); e.miniView.setAttribute("height", Math.max(2, miniT.k * (y1 - y0)).toFixed(1));
  }
  function onMiniClick(ev) {
    const r = S.els.mini.getBoundingClientRect();
    const sx = (ev.clientX - r.left) * (180 / r.width), sy = (ev.clientY - r.top) * (120 / r.height);
    const wx = (sx - miniT.ox) / miniT.k, wy = (sy - miniT.oy) / miniT.k;
    const [w, h] = size();
    S.view = { k: S.view.k, x: w / 2 - S.view.k * wx, y: h / 2 - S.view.k * wy };
    applyView(true);
  }

  // ---------------------------------------------------------------- selection, hover, inspector
  // ---------------------------------------------------------------- 0.44.0: Find a path and Focus (page)
  function shownName(id) {
    const m = S.models.find((x) => x.model_id === id);
    return m ? M.nameText(M.displayName(m, m.family || m.model_id), 40) : id;
  }
  // where a model is drawn: its node, or the collapsed bubble that holds it (edgePath takes both)
  function endFor(id) {
    const n = nodeOf(id);
    if (n) return { kind: "node", ref: n };
    const key = S.lay && S.lay.clusterOf ? S.lay.clusterOf.get(id) : undefined;
    const c = key !== undefined ? S.lay.clusters.find((x) => x.collapsed && x.key === key) : null;
    return c ? { kind: "cluster", ref: c } : null;
  }
  // after any redraw (paint, update, a drag) the path is recomputed over the shown models (a filter, a
  // regroup or new data may change it), its layer redrawn and Focus re-applied to the new elements
  function refreshOverlays() {
    if (S.path) S.path.res = findPath(visibleModels(), S.path.from, S.path.to);
    paintPath(); renderPathBox();
  }
  // Path: the selected model is the start (or the next click is), the next click or find (Enter) the end
  function startPath(from) {
    S.pathPick = { from: from || S.sel || null };
    if (S.path) { S.path = null; paintPath(); }
    renderPathBox(); S.hintShown = null; updateHint();
    if (S.els && S.els.pathBtn) S.els.pathBtn.setAttribute("aria-pressed", "true");
  }
  function cancelPath() {
    S.pathPick = null; S.path = null;
    paintPath(); renderPathBox(); S.hintShown = null; updateHint();
    if (S.els && S.els.pathBtn) S.els.pathBtn.setAttribute("aria-pressed", "false");
  }
  // a click or a find while picking: the start first (when there was none), then the end
  function pathPicked(id) {
    if (!S.pathPick || !id) return;
    if (!S.pathPick.from) { S.pathPick.from = id; select(id); renderPathBox(); S.hintShown = null; updateHint(); return; }
    if (id === S.pathPick.from) return;
    setPath(S.pathPick.from, id);
  }
  function setPath(a, b) {
    S.pathPick = null;
    S.path = { from: a, to: b, res: findPath(visibleModels(), a, b) };
    if (S.els && S.els.pathBtn) S.els.pathBtn.setAttribute("aria-pressed", "true");
    paintPath(); renderPathBox(); S.hintShown = null; updateHint();
    const ends = S.path.res ? S.path.res.ids.map(endFor).filter(Boolean).map((e) => e.ref) : [a, b].map(endFor).filter(Boolean).map((e) => e.ref);
    if (ends.length) zoomTo(ends, 1.3);
  }
  // the path layer: one emphasised curve per step (dash pattern by kind), path nodes marked, the rest dimmed (CSS)
  function paintPath() {
    if (!S.els || !S.lay || !S.els.lPath) return;
    const e = S.els;
    M.clear(e.lPath);
    for (const x of S.onPath || []) x.classList.remove("onpath");
    S.onPath = [];
    const res = S.path && S.path.res;
    e.stage.classList.toggle("pathing", Boolean(res));
    if (res) {
      for (const st of res.steps) {
        const a = endFor(st.from), b = endFor(st.to);
        if (!a || !b || a.ref === b.ref) continue;
        e.lPath.append(svg("path", { class: "path-seg k-" + st.kind, d: edgePath(a, b) }, svg("title", { text: shownName(st.from) + " — " + stepLabel(st) + " → " + shownName(st.to) })));
      }
      for (const id of res.ids) { const en = endFor(id); const g = en && en.ref.g; if (g && !S.onPath.includes(g)) S.onPath.push(g); }
      for (const g of S.onPath) g.classList.add("onpath");
    }
    paintHeld();
  }
  // the small box under the toolbar: what to pick, or the steps (each a button that selects that model), or no connection
  function renderPathBox() {
    if (!S.els || !S.els.pathBox) return;
    const { el } = M, box = S.els.pathBox;
    if (!S.pathPick && !S.path) { box.hidden = true; M.clear(box); return; }
    box.hidden = false;
    box.style.top = Math.round(inset().top + 8) + "px";
    const close = el("button", { type: "button", class: "icon tiny", "aria-label": "Close the path", title: "Close the path (Esc)", text: "✕", onclick: cancelPath });
    if (S.pathPick) {
      const what = S.pathPick.from ? "From " + shownName(S.pathPick.from) + ": click the end model, or find it and press Enter." : "Click the start model, or find it and press Enter.";
      M.clear(box).append(el("div", { class: "insp-head" }, el("strong", { text: "Find a path" }), close), el("p", { class: "small", text: what }),
        el("p", { class: "muted small", text: "Links: lineage first, then the same host, provider or family. Esc cancels." }));
      return;
    }
    const res = S.path.res;
    if (!res) {
      M.clear(box).append(el("div", { class: "insp-head" }, el("strong", { text: "No connection" }), close),
        el("p", { class: "small", text: shownName(S.path.from) + " and " + shownName(S.path.to) + " share no lineage, host, provider or family among the models shown." }));
      return;
    }
    const go = (id) => () => { focusNode(id); };
    const items = [el("li", {}, el("button", { type: "button", class: "linkish", text: shownName(res.ids[0]), title: res.ids[0], onclick: go(res.ids[0]) }))];
    res.steps.forEach((st) => items.push(el("li", {}, el("span", { class: "path-kind k-" + st.kind, "aria-hidden": "true" }),
      el("span", { class: "muted", text: stepLabel(st) + " → " }),
      el("button", { type: "button", class: "linkish", text: shownName(st.to), title: st.to, onclick: go(st.to) }))));
    const n = res.steps.length;
    M.clear(box).append(el("div", { class: "insp-head" }, el("strong", { text: "Path: " + n + (n === 1 ? " step" : " steps") }), close),
      el("ol", { class: "path-steps", "aria-label": pathText(res, shownName) }, items),
      el("p", { class: "muted small", text: "Shared facts link models: evidence, not a verdict." }));
  }
  // Focus: the selected model's lineage, its cluster and the path stay; the rest is dimmed until Whole map (or Esc)
  function setFocus(on) {
    S.focus = Boolean(on);
    save(FOCUS_KEY, S.focus);
    if (S.els && S.els.viewSeg) for (const b of S.els.viewSeg.querySelectorAll("button")) b.setAttribute("aria-checked", (b.getAttribute("data-v") === "focus") === S.focus ? "true" : "false");
    paintHeld(); S.hintShown = null; updateHint();
  }
  function paintHeld() {
    if (!S.els || !S.lay || !S.lay.clusterOf) return;
    for (const x of S.held || []) x.classList.remove("held");
    S.held = [];
    const byCluster = S.group === "none" ? null : (id) => S.lay.clusterOf.get(id);    // grouping None: one cluster = everything
    const ids = S.focus ? focusIds(visibleModels(), S.sel, byCluster, S.path && S.path.res ? S.path.res.ids : null) : null;
    S.els.stage.classList.toggle("holding", Boolean(ids));
    if (!ids) return;
    const keys = new Set();
    for (const id of ids) {
      const key = S.lay.clusterOf.get(id);
      if (key === undefined) continue;
      keys.add(key);
      const n = nodeOf(id); if (n && n.g) S.held.push(n.g);
    }
    for (const c of S.lay.clusters) if (keys.has(c.key)) {
      for (const x of [c.g, c.hull, c.labG]) if (x) S.held.push(x);
      if (c.parent) for (const x of [c.parent.hull, c.parent.labG]) if (x) S.held.push(x);
    }
    for (const ed of S.lay.edges) {
      const a = ed.from.kind === "node" ? ed.from.ref.id : null, b = ed.to.kind === "node" ? ed.to.ref.id : null;
      if (a && b && ids.has(a) && ids.has(b) && ed.p) S.held.push(ed.p);
    }
    for (const x of S.held) x.classList.add("held");
  }

  function nodeOf(id) { return (S.lay && id && S.lay.byId.get(id)) || undefined; }

  // several models at once (lasso, or shift-click while several are chosen); fewer than two = back to one
  function setMulti(ids) {
    S.multi = new Set(ids);
    if (S.multi.size === 1) { const [only] = S.multi; S.multi.clear(); select(only); return; }
    if (S.multi.size) { S.sel = null; S.second = null; }
    paintSelection();
    renderInspector();
    updateHint();
  }

  function select(id, second) {
    if (!second && S.sel !== id) S.jump = null;      // an unfinished jump is for its own model only
    if (!second && S.multi.size) S.multi.clear();
    if (second) { S.second = id && id !== S.sel ? id : null; }
    else { S.hintSticky = nextSticky(S.hintSticky, { type: "select", same: S.sel === id }); S.sel = id; if (S.second === id) S.second = null; if (!id && S.liftKey) { S.liftKey = null; paintLift(); } }
    paintSelection();
    renderInspector();
    updateHint();
    if (!second && id) ensureVisible(nodeOf(id));
    if (!second && id && S.ctx && S.ctx.onSelect) S.ctx.onSelect(id);
  }

  function paintSelection() {
    for (const n of S.lay.nodes) {
      n.g.classList.toggle("sel", n.id === S.sel); n.g.classList.toggle("second", n.id === S.second); n.g.classList.toggle("multi", S.multi.has(n.id));
    }
    for (const c of S.lay.clusters) if (c.collapsed) {
      const g = S.els.lNodes.querySelector('g.cnode[data-cluster="' + CSS.escape(c.key) + '"]');
      if (g) g.classList.toggle("multi", c.members.some((m) => S.multi.has(m.model_id)));
    }
    paintHeld();
  }

  // the node's whole lineage tree: every ancestor and descendant reachable over drawn lineage edges
  function neighbourhood(id) {
    const ids = new Set([id]), queue = [id];
    while (queue.length) {
      const cur = queue.pop();
      for (const ed of S.lay.adj.get(cur) || []) {
        if (ed.from.kind !== "node" || ed.to.kind !== "node") continue;
        const a = ed.from.ref.id, b = ed.to.ref.id;
        if (a === cur && !ids.has(b)) { ids.add(b); queue.push(b); }
        if (b === cur && !ids.has(a)) { ids.add(a); queue.push(a); }
      }
    }
    const n = nodeOf(id);
    return { ids, cluster: n ? n.cluster : null };
  }

  function hover(id, lift) {
    const l = lift === undefined ? id : lift;
    if (S.liftHover !== l) { S.liftHover = l; paintLift(); }
    if (S.hoverId === id) return;
    S.hoverId = id;
    const stage = S.els.stage;
    for (const x of S.lit || []) x.classList.remove("lit");
    S.lit = [];
    if (!id) { stage.classList.remove("focusing"); S.els.tip.hidden = true; return; }
    const nb = neighbourhood(id);
    stage.classList.add("focusing");
    for (const nid of nb.ids) {
      const n = nodeOf(nid); if (n) S.lit.push(n.g);
      for (const ed of S.lay.adj.get(nid) || []) if (ed.from.kind === "node" && ed.to.kind === "node" && nb.ids.has(ed.from.ref.id) && nb.ids.has(ed.to.ref.id)) S.lit.push(ed.p);
    }
    if (nb.cluster && nb.cluster.hull) S.lit.push(nb.cluster.hull);
    for (const x of S.lit) x.classList.add("lit");
  }

  // owner (2026-11-29): a catalogue row under the pointer highlights its model here: the node (or the collapsed bubble
  // holding it) is enlarged (.cat-hover, CSS only: nodes are never moved or re-ordered), its neighbourhood lit and its
  // name lifted, as a hover on the map would; null clears it. Only while the map is mounted.
  function catHover(id) {
    if (!S.mounted || !S.els || !S.lay) return;
    if (S.catEl) { S.catEl.classList.remove("cat-hover"); S.catEl = null; }
    if (!id) { hover(null, null); return; }
    const n = nodeOf(id);
    if (n && n.g) { S.catEl = n.g; n.g.classList.add("cat-hover"); hover(id, id); return; }
    const key = S.lay.clusterOf && S.lay.clusterOf.get(id);
    const c = key != null ? S.lay.clusters.find((x) => x.collapsed && x.key === key && x.g) : null;
    if (c) { S.catEl = c.g; c.g.classList.add("cat-hover"); hover(null, "c:" + c.key); return; }
    hover(null, null);
  }

  // 0.13.0 (M4/M5): the lifted label, in the `lift` layer (nodes are never moved or re-ordered): the full name at LIFT_PX
  // on a plate, inverse-scaled by 1 / k, just below the node's on-screen edge; nothing while dragging
  function liftInfo(id) {
    if (!S.lay || !id) return null;
    if (id.startsWith("c:")) {
      const key = id.slice(2), c = S.lay.clusters.find((x) => x.collapsed && x.key === key);
      if (!c) return null;
      return { x: c.x, y: c.y, r: c.r, px: CNAME_PX, name: M.show(c.path[c.path.length - 1], 120),
               hidden: Boolean(c.lab && c.lab.classList.contains("lhide")) };
    }
    const n = nodeOf(id);
    if (!n || !n.g) return null;
    const m = n.model;
    return { x: n.x, y: n.y, r: NODE_R, px: LABEL_PX, name: M.nameText(M.displayName(m, m.model_id), 120), hidden: S.view.k < 0.55 };
  }
  function paintLift() {
    const e = S.els;
    if (!e || !e.lLift) return;
    const id = S.liftOff ? null : liftTarget(S), info = id ? liftInfo(id) : null, k = S.view.k > 0 ? S.view.k : 1;
    const on = Boolean(info) && (info.hidden || labelSmall(S.view, info.px));
    const sig = on ? [id, k, info.x, info.y, info.name, S.view.x, S.view.y].join("|") : "";
    if (sig === S.liftSig) return;
    S.liftSig = sig;
    M.clear(e.lLift);
    S.liftBox = null;
    if (!on) return;
    // fix (browser check): the plate sits ABOVE the node, clear of the tooltip drawn below-right of the pointer;
    // flipped below only when it would go under the toolbar / off the stage (showTip then moves the tooltip below it)
    const h = LIFT_PX + 8, edge = info.r * k + LIFT_GAP, sy = S.view.y + info.y * k, sx = S.view.x + info.x * k;
    let limit = 0;
    try { limit = inset().top; } catch (err) { limit = 0; }
    const flip = sy - edge - h < limit;
    const top = flip ? edge : -edge - h;              // screen px from the centre to the plate's top
    const t = svg("text", { class: "lift-t", "text-anchor": "middle", y: String(top + LIFT_PX + 1), text: info.name });
    const plate = svg("rect", { class: "lift-plate", rx: "5" });
    e.lLift.append(svg("g", { class: "map-lift", "data-lift": id, transform: "translate(" + info.x + "," + info.y + ") scale(" + (1 / k) + ")" }, plate, t));
    let w = 0;
    try { w = t.getBBox().width; } catch (err) { w = 0; }
    if (!(w > 0)) w = info.name.length * LIFT_PX * 0.6;
    // 0.18.1 (row C6): a long name near the edge is shifted to stay inside the visible stage (inspector inset included)
    let ins = { left: 0, right: 0 }, W = 0;
    try { ins = inset(); W = size()[0]; } catch (err) { W = 0; }
    const dx = W ? clampShift(sx - w / 2 - LIFT_PAD, sx + w / 2 + LIFT_PAD, ins.left + 4, W - ins.right - 4) : 0;
    if (dx) t.setAttribute("x", String(dx));
    plate.setAttribute("x", String(-w / 2 - LIFT_PAD + dx));
    plate.setAttribute("y", String(top));
    plate.setAttribute("width", String(w + 2 * LIFT_PAD));
    plate.setAttribute("height", String(h));
    S.liftBox = { x0: sx - w / 2 - LIFT_PAD + dx, y0: sy + top, x1: sx + w / 2 + LIFT_PAD + dx, y1: sy + top + h, flip };   // stage px
  }
  // the tooltip never covers the lifted plate: if their boxes meet, the tooltip goes just below the plate
  function tipClear(t, wrapRect) {
    const b = S.liftBox;
    if (!b) return;
    const sr = S.els.stage.getBoundingClientRect(), ox = sr.left - wrapRect.left, oy = sr.top - wrapRect.top;
    const tr = t.getBoundingClientRect(), w = tr.width || 300, h = tr.height || 80;
    const left = parseFloat(t.style.left) - ox, top = parseFloat(t.style.top) - oy;
    if (left < b.x1 && left + w > b.x0 && top < b.y1 && top + h > b.y0) t.style.top = (b.y1 + 8 + oy) + "px";
  }

  function showTip(n, cx, cy) {
    const t = S.els.tip, m = n.model;
    M.clear(t).append(M.el("strong", M.nameProps(M.displayName(m, ""), "", 120)),
      M.el("div", { class: "muted", text: m.model_id + " · " + m.kind + (m.family ? " · " + M.show(m.family, 60) : "") }),
      M.el("div", { class: "muted", text: M.show(m.location, 160) }),
      badgeChips(m, "tip-b") || "");      // append(null) would insert the text "null"
    t.hidden = false;
    const r = S.els.wrap.getBoundingClientRect();
    t.style.left = Math.min(r.width - 300, cx - r.left + 16) + "px";
    t.style.top = (cy - r.top + 16) + "px";
    tipClear(t, r);
  }

  // ---------------------------------------------------------------- 0.18.0: cluster hover card
  // counts and the top values of a cluster's models; pure
  function clusterStats(c) {
    const ms = (c && c.members) || [];
    const top = (vals) => {
      const n = new Map();
      for (const v of vals) if (v) n.set(v, (n.get(v) || 0) + 1);
      const all = Array.from(n).sort((a, b) => b[1] - a[1] || (a[0] < b[0] ? -1 : 1));
      return { top: all.slice(0, 3), more: Math.max(0, all.length - 3) };
    };
    return { name: c ? String(c.path ? c.path[c.path.length - 1] : c.key) : "", path: c && c.path ? c.path.map(String) : [],
             models: ms.length, files: ms.filter((m) => m.kind === "file").length, endpoints: ms.filter((m) => m.kind === "endpoint").length,
             families: top(ms.map((m) => m.family)), providers: top(ms.map((m) => m.provider && m.provider.name)),
             hosts: top(ms.filter((m) => m.kind === "endpoint").map(hostOf)), badged: ms.filter((m) => badgesOf(m).length).length,
             collapsed: Boolean(c && c.collapsed) };
  }
  // 0.18.0: the card's facts as one line for the keyboard (`i`) and screen readers (the aria-live hint)
  function clusterSummary(st) {
    const t = (label, x) => x.top.length ? "; " + label + " " + x.top.map(([v, n]) => v + " (" + n + ")").join(", ") + (x.more ? " +" + x.more : "") : "";
    return "cluster " + st.name + ": " + st.models + " models (" + st.files + " files, " + st.endpoints + " endpoints)"
      + t("families", st.families) + t("providers", st.providers) + t("hosts", st.hosts) + (st.badged ? "; " + st.badged + " with badges" : "");
  }
  // the diagonal from the pointer with the most room inside the box (screen px, the insets left out); pure
  function freeSide(p, box, ins) {
    const i = ins || { top: 0, right: 0, bottom: 0, left: 0 };
    const room = { r: box.w - i.right - p.x, l: p.x - i.left, d: box.h - i.bottom - p.y, u: p.y - i.top };
    let best = null;
    for (const [dx, dy] of [[1, -1], [1, 1], [-1, -1], [-1, 1]]) {
      const r = Math.min(dx > 0 ? room.r : room.l, dy > 0 ? room.d : room.u);
      if (!best || r > best.room) best = { dx, dy, room: r };
    }
    return best;
  }
  function dwellOn(key, cx, cy) {
    const e = S.els; if (!e) return;
    const r = e.wrap.getBoundingClientRect();
    S.dwellAt = { x: cx - r.left, y: cy - r.top };
    if (S.dwellKey === key) return;
    hideCard();
    S.dwellKey = key;
    if (!key) return;
    e.dwell.classList.remove("on");
    void e.dwell.offsetWidth;            // restart the CSS animation (the dwell's clock)
    e.dwell.classList.add("on");
  }
  function hideCard() {
    const e = S.els; if (!e) return;
    S.dwellKey = null;
    e.dwell.classList.remove("on");
    e.card.hidden = true;
    M.clear(e.leader);
  }
  function showCard() {
    const e = S.els; if (!e || !S.dwellKey || !S.lay) return;
    const c = S.lay.outers.concat(S.lay.clusters).find((x) => x.key === S.dwellKey);
    if (!c) return;
    const st = clusterStats(c), el = M.el;
    const line = (label, t) => t.top.length ? el("div", {}, el("span", { class: "muted", text: label + " " }),
      t.top.map(([v, n]) => M.show(v, 40) + " (" + n + ")").join(", ") + (t.more ? " +" + t.more : "")) : null;
    M.clear(e.card).append(...[el("strong", { text: M.show(st.name, 80) }),
      st.path.length > 1 ? el("div", { class: "muted small", text: st.path.map((x) => M.show(x, 40)).join(" › ") }) : null,
      el("div", { text: st.models + " model" + (st.models === 1 ? "" : "s") + " · " + st.files + " file" + (st.files === 1 ? "" : "s") + " · " + st.endpoints + " endpoint" + (st.endpoints === 1 ? "" : "s") }),
      line("families", st.families), line("providers", st.providers), line("hosts", st.hosts),
      st.badged ? el("div", { text: st.badged + " with badges" }) : null,
      st.collapsed ? el("div", { class: "muted small", text: "collapsed" }) : null].filter(Boolean));
    const r = e.wrap.getBoundingClientRect(), p = S.dwellAt || { x: r.width / 2, y: r.height / 2 };
    let ins = { top: 0, right: 0, bottom: 0, left: 0 };
    try { ins = inset(); } catch (err) { /* layout not ready */ }
    const side = freeSide(p, { w: r.width, h: r.height }, ins), L = 70;
    const end = { x: p.x + side.dx * L, y: p.y + side.dy * L * 0.7 };
    e.card.hidden = false;
    const cw = e.card.offsetWidth || 260, ch = e.card.offsetHeight || 120;
    let left = side.dx > 0 ? end.x : end.x - cw, top = side.dy > 0 ? end.y : end.y - ch;
    left = Math.max(ins.left + 6, Math.min(r.width - ins.right - cw - 6, left));
    top = Math.max(ins.top + 6, Math.min(r.height - ins.bottom - ch - 6, top));
    e.card.style.left = Math.round(left) + "px";
    e.card.style.top = Math.round(top) + "px";
    // owner (2026-11-30): animated: a pulse at the pointer, the line draws out, the card grows from the line's end
    // (its corner), then its lines slide in one by one; CSS animations only, none with reduced motion
    for (const c of ["o-tl", "o-tr", "o-bl", "o-br", "show"]) e.card.classList.remove(c);
    void e.card.offsetWidth;
    e.card.classList.add((side.dy > 0 ? "o-t" : "o-b") + (side.dx > 0 ? "l" : "r"), "show");
    M.clear(e.leader).append(svg("circle", { class: "ld-pulse", cx: p.x.toFixed(1), cy: p.y.toFixed(1), r: "10" }),
      svg("circle", { class: "ld-dot", cx: p.x.toFixed(1), cy: p.y.toFixed(1), r: "3.5" }),
      svg("line", { class: "ld-line", pathLength: "1", x1: p.x.toFixed(1), y1: p.y.toFixed(1), x2: end.x.toFixed(1), y2: end.y.toFixed(1) }),
      svg("circle", { class: "ld-end", cx: end.x.toFixed(1), cy: end.y.toFixed(1), r: "3" }));
  }

  function childrenOf(id) { return S.models.filter((m) => m.parent_model_id === id); }

  // the inspector sits under the toolbar, which wraps onto more rows in a narrow window
  function placeInspector() {
    const e = S.els; if (!e) return;
    const top = Math.round(e.wrap.querySelector(".map-bar").getBoundingClientRect().bottom - e.wrap.getBoundingClientRect().top + 8);
    e.insp.style.top = top + "px";
  }

  // ---------------------------------------------------------------- the docked inspector
  // A panel on the right, under the toolbar, resizable from its left edge (width kept in mll-gui.map.insp.width). For
  // one model: its facts, an actions row (Show runs in the console; Probe, Drift and Evaluate put their plan
  // there, nothing sent until Run, or with Plan first off run at once:), and the workspace's light tabs (Overview, Evidence, History & drift,
  // Evaluations) drawn by the same tab loaders. Weights, Modify, Chat and Compare stay in the model workspace (0.25.0: the List view; was the Workbench).
  const INSP_W = { key: INSP_W_KEY, min: 300, dflt: 380, max: 900 };
  const INSP_TABS = [{ id: "info", label: "Info" }, { id: "overview", label: "Overview" }, { id: "evidence", label: "Evidence" },
                     { id: "history", label: "History", kind: "endpoint" }, { id: "evals", label: "Evals" }];
  // 0.34.2: p probes; r stays as its alias (KEY_ALIAS), both through runKey
  const ACTION_KEYS = { show: "s", probe: "p", drift: "d" };
  const KEY_ALIAS = { r: "p" };
  // 0.27.0 (review M1-M4): Fit width, the grip's keys, auto-fit per tab; the pure parts are node-tested
  const AUTOFIT_KEY = "mll-gui.map.insp.autofit";
  function inspBounds(wrapW) {
    return { min: INSP_W.min, max: Math.max(INSP_W.min, Math.min(INSP_W.max, Math.floor((Number(wrapW) || 1200) * 0.6))) };
  }
  // the largest sideways overflow of the body's scroll boxes, tables and pre (items {sw, cw}); 0 when none
  function overflowOf(items) {
    let most = 0;
    for (const it of items || []) {
      const d = Number(it && it.sw) - Number(it && it.cw);
      if (Number.isFinite(d) && d > most) most = d;
    }
    return most;
  }
  function fitWidth(cur, extra, wrapW) {
    const e = Number(extra);
    return clampInspW(Number(cur) + (Number.isFinite(e) && e > 0 ? e : 0), wrapW);
  }
  // a person's Fit: fits, or restores the width before when the panel still has the fitted width
  function fitToggle(fit, cur, extra, wrapW) {
    if (fit && fit.at === cur) return { width: clampInspW(fit.prev, wrapW), fit: null };
    const width = fitWidth(cur, extra, wrapW);
    return { width, fit: { prev: cur, at: width } };
  }
  function gripKey(key, cur, wrapW) {
    const b = inspBounds(wrapW);
    if (key === "ArrowLeft") return clampInspW(Number(cur) + 24, wrapW);
    if (key === "ArrowRight") return clampInspW(Number(cur) - 24, wrapW);
    if (key === "Home") return b.min;
    if (key === "End") return b.max;
    return null;
  }
  function autofitOn(v) { return v === "1"; }
  // auto-fit (review M4): from the person's own width, grown once by this tab's overflow; never saved
  function autoFitWidth(personW, extra, wrapW) { return fitWidth(clampInspW(personW, wrapW), extra, wrapW); }
  // the scroll boxes that still overflow after a fit and have no "Open in workspace" link yet (review M2)
  function overflowing(items) { return (items || []).filter((x) => x && !x.linked && Number(x.sw) > Number(x.cw)); }
  function clampInspW(px, wrapW) {
    const max = inspBounds(wrapW).max;
    // nothing stored yet: 42 % of the map, between the minimum and the default
    const want = px === null || px === undefined ? Math.min(INSP_W.dflt, Math.round((Number(wrapW) || 1200) * 0.42)) : Number(px);
    return Math.max(INSP_W.min, Math.min(max, isFinite(want) ? Math.round(want) : INSP_W.dflt));
  }
  function inspWidth() { return S.els && !S.els.insp.hidden ? S.els.insp.getBoundingClientRect().width + 12 : 0; }
  function setInspW(px, keep) {
    const e = S.els; if (!e) return;
    S.inspW = clampInspW(px, e.wrap.getBoundingClientRect().width);
    e.wrap.style.setProperty("--insp-w", S.inspW + "px");
    if (keep) save(INSP_W.key, S.inspW);
    const b = inspBounds(e.wrap.getBoundingClientRect().width);
    const grip = e.insp.querySelector ? e.insp.querySelector(".insp-grip") : null;
    if (grip) { grip.setAttribute("aria-valuenow", String(S.inspW)); grip.setAttribute("aria-valuemin", String(b.min)); grip.setAttribute("aria-valuemax", String(b.max)); }
    const fb = e.insp.querySelector ? e.insp.querySelector(".insp-fit") : null;
    if (fb) fb.setAttribute("aria-pressed", S.fit && S.fit.at === S.inspW ? "true" : "false");
  }
  function wrapWidth() { return S.els.wrap.getBoundingClientRect().width; }
  function measureBody() {
    const body = S.els && S.els.insp.querySelector(".insp-body");
    if (!body) return [];
    return Array.from(body.querySelectorAll(".tscroll, table, pre")).map((n) => ({
      sw: n.scrollWidth, cw: n.clientWidth, node: n, box: n.classList.contains("tscroll"),
      linked: Boolean(n.nextSibling && n.nextSibling.classList && n.nextSibling.classList.contains("insp-open")) }));
  }
  // review M2: a table still wider than the panel after a fit gets one link to the same tab in the workspace
  function linkOverflow() {
    const m = S.models.find((x) => x.model_id === S.sel);
    if (!m) return;
    const tab = S.inspTab === "info" ? "overview" : S.inspTab;
    for (const it of overflowing(measureBody().filter((x) => x.box))) {
      const a = M.el("button", { type: "button", class: "linkish small insp-open", title: "This table is wider than the panel", text: "Open in workspace ↗",
                                 onclick: () => { location.hash = M.modelHash(m.model_id, tab); } });
      it.node.parentNode.insertBefore(a, it.node.nextSibling);
    }
  }
  function fitPress() {
    if (!S.els) return;
    const r = fitToggle(S.fit, S.inspW, overflowOf(measureBody()), wrapWidth());
    // with Fit each tab on, the width to restore is the person's own, never an auto-fitted one
    if (r.fit && S.autofit && !S.fit) r.fit.prev = clampInspW(load(INSP_W.key, null), wrapWidth());
    S.fit = r.fit;
    setInspW(r.width, true);
    if (S.fit) linkOverflow();
  }
  function autoFit() {
    if (!S.els || !S.autofit || S.multi.size >= 2) return;
    setInspW(autoFitWidth(load(INSP_W.key, null), overflowOf(measureBody()), wrapWidth()), false);
    linkOverflow();
  }
  function bindGrip(grip) {
    let drag = false, moved = false, x0 = 0;
    grip.addEventListener("pointerdown", (ev) => { drag = true; moved = false; x0 = ev.clientX; if (grip.setPointerCapture) grip.setPointerCapture(ev.pointerId); ev.preventDefault(); ev.stopPropagation(); });
    grip.addEventListener("pointermove", (ev) => {
      if (!drag) return;
      if (!moved && Math.abs(ev.clientX - x0) < 3) return;        // a double-click's jitter is not a drag
      const before = S.inspW;
      setInspW(S.els.wrap.getBoundingClientRect().right - 12 - ev.clientX);
      if (S.inspW !== before) moved = true;
    });
    // review M3: only a drag that moved the edge is a resize (saved, the fit forgotten); a click or double-click saves nothing
    const end = () => { if (!drag) return; drag = false; if (moved) { S.fit = null; setInspW(S.inspW, true); } };
    grip.addEventListener("pointerup", end); grip.addEventListener("pointercancel", end);
    grip.addEventListener("dblclick", (ev) => { ev.preventDefault(); ev.stopPropagation(); fitPress(); });
    grip.addEventListener("keydown", (ev) => {
      const w = gripKey(ev.key, S.inspW, wrapWidth());
      if (w === null) return;
      ev.preventDefault(); ev.stopPropagation(); S.fit = null; setInspW(w, true);
    });
  }
  // the workspace's ctx for the tab loaders, with forms that belong to the console sent there instead (no view change)
  function inspCtx() {
    const base = S.ctx || {};
    const ROUTE = (M.ctxMenu && M.ctxMenu.ROUTE_OF) || {};
    return Object.assign({}, base, { ids: base.ids || (() => new Set(S.models.map((m) => m.model_id))), modify: base.modify || { ok: false },
      takeJump: (id) => { const hit = S.jump === id && S.sel === id && S.inspTab === "overview"; S.jump = null; return hit; },
      reloadModel: () => { S.full = null; if (S.els) renderInspector(); },              // after an inline correction
      advanced: (path, vals) => (ROUTE[path[0]] && M.consoleRun ? M.consoleRun(path, vals, ROUTE[path[0]]) : base.advanced(path, vals)) });
  }
  // one model's action buttons, from the same list as its right-click menu (contextmenu.modelItems)
  function actionRow(m) {
    const { el } = M, CM = M.ctxMenu; if (!CM) return null;
    const s = CM.modelItems(m, { ctx: S.ctx, sel: null, modify: S.ctx && S.ctx.modify && S.ctx.modify.loaded, onMap: true });
    const btn = (it, cls) => el("button", { type: "button", class: cls || "", title: it.title, text: it.short || it.label,
                                           onclick: () => it.run() });
    return el("div", { class: "insp-run" }, s.forms.map((it) => btn(it, it.label === "Show" ? "primary" : "")),
      (s.chat || []).map((it) => btn(it)),                   // 0.34.1: Chat right after Evaluate (was "Chat ↗" next to Focus)
      s.more.map((it) => btn(it, "linkish")),
      s.remove.map((it) => btn(Object.assign({}, it, { label: "Remove…" }), "danger")));
  }
  // the model's whole profile (the tabs need it), fetched once per model and updated_at
  async function fullModel(m) {
    const k = m.model_id + "@" + m.updated_at;
    if (S.full && S.full.k === k) return S.full.d;
    const r = await M.api("GET", "/api/model/" + m.model_id);
    if (r.status !== 200) return null;
    S.full = { k, d: r.data };
    return r.data;
  }
  async function paintTab(m, box) {
    const tab = S.inspTab, id = m.model_id;
    if (tab === "info") return;
    M.loading(box, (INSP_TABS.find((t) => t.id === tab) || {}).label);     // 0.28.0
    const d = await fullModel(m);
    if (S.sel !== id || S.inspTab !== tab || !S.els || !box.isConnected) return;
    M.clear(box);
    if (!d) { box.append(el0("p", { class: "bad", text: "could not read this model" })); return; }
    const loader = M.tabLoaders && M.tabLoaders[tab];
    // 0.28.1 (browser pass): the small lens stays while the tab's own loader reads (hidden once the tab draws anything)
    const lens = M.loading(null, (INSP_TABS.find((t) => t.id === tab) || {}).label);
    box.append(lens);
    if (loader) { try { await loader(box, d, inspCtx()); } catch (e) { box.append(el0("p", { class: "bad", text: "this tab failed to load" })); } finally { lens.remove(); } }
    else lens.remove();
    if (S.sel === id && S.inspTab === tab && box.isConnected) autoFit();
  }
  // "indicators" leads to them: the panel's Overview tab, scrolled to the list (at once when it is
  // already drawn, else when the tab has loaded). A jump, not a tab choice: the remembered tab is not changed
  function goIndicators(id) {
    if (S.sel !== id) return;
    S.jump = null;
    if (S.inspTab === "overview" && M.showIndicators(S.els.insp)) return;
    S.jump = id;
    if (S.inspTab !== "overview") { S.inspTab = "overview"; renderInspector(); }
  }
  function el0(tag, attrs) { return M.el(tag, attrs); }

  // the plan waiting for approval (one at a time, from this panel, a menu or the shell line): what it runs, how many
  // requests, Show plan (opens its console entry, where Run is) and Discard
  function pendingBox() { return M.el("div", { class: "insp-pending", "aria-live": "polite", hidden: true }); }
  function paintPending() {
    const box = S.els && S.els.insp && S.els.insp.querySelector(".insp-pending");
    if (!box) return;
    const p = M.pendingPlan ? M.pendingPlan() : null;
    M.clear(box);
    box.hidden = !p;
    if (!p) return;
    const { el } = M;
    const dry = p.kind === "dryrun", warn = p.kind === "warnings", one = warn && Number(p.warnings) === 1;   // 0.32.0: singular
    box.append(el("strong", { text: one ? "Plan has a warning to tick" : warn ? "Plan has warnings to tick" : dry ? "Removal waiting for approval" : "Plan waiting for approval" }),
      el("div", {}, el("code", { text: M.show(p.cmdline || p.title, 300) })),
      p.requests && !dry ? el("div", { class: "muted", text: p.requests + " · nothing has been sent yet" }) : "",
      // the strip only opens the plan's console entry; Run / Remove are on that entry's own
      // bar, so what is approved (credential origin, stages, warnings) is on screen (0.5.0 rule)
      el("div", { class: "pp-line" },
        el("button", { type: "button", class: "primary", text: one ? "Tick it in the console" : warn ? "Tick them in the console" : "Show plan",
                       title: dry ? "Shows the dry run in the console; Remove is there" : "Shows the plan in the console; Run is there",
                       onclick: () => M.reviewPending() }),
        el("button", { type: "button", text: "Discard", onclick: () => M.discardPending() })));
  }

  function renderInspector() {
    const { el } = M, box = S.els.insp;
    placeInspector();
    if (S.multi.size >= 2) { renderMulti(); return; }
    const m = S.models.find((x) => x.model_id === S.sel);
    if (!m) { box.hidden = true; return; }
    box.hidden = false;
    const id = m.model_id;
    const parent = m.parent_model_id && S.models.find((x) => x.model_id === m.parent_model_id);
    const kids = childrenOf(id);
    const jump = (pid) => el("button", { type: "button", class: "linkish", text: M.nameText(M.displayName(S.models.find((x) => x.model_id === pid), pid), 60),
                                          onclick: () => focusNode(pid) });
    const go = (tab) => () => { location.hash = M.modelHash(id, tab); };
    const second = S.second && S.models.find((x) => x.model_id === S.second);
    const tabs = INSP_TABS.filter((t) => !t.kind || t.kind === m.kind);
    if (!tabs.some((t) => t.id === S.inspTab)) S.inspTab = "info";
    const body = el("div", { class: "insp-body", role: "tabpanel" });
    const nav = el("div", { class: "insp-tabs", role: "tablist", "aria-label": "model details" },
      tabs.map((t) => el("button", { type: "button", role: "tab", "aria-selected": t.id === S.inspTab ? "true" : "false", text: t.label,
        onclick: () => { S.jump = null; S.inspTab = t.id; save("mll-gui.map.insp.tab", t.id); renderInspector(); } })));
    const wbLink = el("button", { type: "button", class: "linkish wb-link", title: "The model's workspace in the List view: Weights, Modify, Chat, Compare (Enter)", text: "Workspace ↗",
                                  onclick: go(S.inspTab === "info" ? "overview" : S.inspTab) });
    M.clear(box).append(
      el("div", { class: "insp-grip", role: "separator", "aria-orientation": "vertical", tabindex: "0",
                  "aria-label": "Resize the panel (←/→, Home/End; double-click to fit)", title: "Drag to resize, double-click to fit" }),
      el("div", { class: "insp-head" }, M.monoBadge(el, m), el("div", { class: "insp-title" }, el("strong", M.nameProps(M.displayName(m, ""), "", 120))),
        el("button", { type: "button", class: "icon tiny insp-fit", "aria-label": "Fit width", "aria-pressed": S.fit && S.fit.at === S.inspW ? "true" : "false",
                       title: "Fit the panel to its content; press again for the width before (double-click the edge does the same)",
                       onclick: () => fitPress() }, el("span", { "aria-hidden": "true", text: "↔" })),
        wbLink, el("button", { type: "button", class: "icon tiny", "aria-label": "Close", title: "Close", text: "✕", onclick: () => select(null) })),
      badgeChips(m, "insp-b", () => goIndicators(id)) || "", actionRow(m) || "", pendingBox(), nav, body);   // never append(null): it writes "null"
    // outside the tablist (a tablist holds tabs only), right after it
    box.insertBefore(el("label", { class: "insp-autofit muted small", title: "Fit the panel to each tab when it opens (your own width is kept)" },
      el("input", { type: "checkbox", checked: S.autofit, onchange: (ev) => {
        S.autofit = Boolean(ev.target.checked);
        try { if (S.autofit) store().setItem(AUTOFIT_KEY, "1"); else store().removeItem(AUTOFIT_KEY); } catch (e) { /* best effort */ }
        if (S.autofit) autoFit(); else setInspW(load(INSP_W.key, null), false);   // no stored width = the default
      } }), " Fit each tab"), body);
    bindGrip(box.querySelector(".insp-grip"));
    setInspW(S.inspW, false);                    // the grip's aria values and the Fit button's state
    paintPending();
    if (S.inspTab !== "info") { paintTab(m, body); return; }
    const facts = el("dl", { class: "facts" },
      el("dt", { text: "ID" }), el("dd", {}, el("code", { text: id }), " ", el("button", { type: "button", class: "icon tiny", title: "Copy ID", text: "⧉", onclick: () => navigator.clipboard && navigator.clipboard.writeText(id) })),
      el("dt", { text: "Kind" }), el("dd", { text: m.kind }),
      // 0.35.0: the input icons, only when something is known (the legend is the caption below)
      M.inputItems(m.inputs).length ? [el("dt", { text: "Inputs" }), el("dd", {}, M.inputIcons(el, M.svgEl, m.inputs))] : null,
      m.family ? [el("dt", { text: "Family" }), el("dd", { text: M.show(m.family, 80) })] : null,
      m.provider ? [el("dt", { text: "Provider" }), el("dd", { text: M.show(m.provider.name, 80) })] : null,
      m.vendor ? [el("dt", { text: "Vendor" }), el("dd", { text: M.show(m.vendor, 80) })] : null,
      M.hostGroupText(m) ? [el("dt", { text: "Host group" }), el("dd", { class: "wrap", text: M.hostGroupText(m) })] : null,   // 0.48.0
      el("dt", { text: "Where" }), el("dd", { class: "wrap", text: M.show(m.location, 300) }),
      m.kind === "endpoint" ? [el("dt", { text: "Host" }), el("dd", { class: "host-line muted small", text: "reading…" })] : null,
      el("dt", { text: "Updated" }), el("dd", { text: M.show(m.updated_at, 40) }),
      nodeOf(id) && nodeOf(id).pinned ? [el("dt", { text: "Position" }), el("dd", {}, "pinned ",
        el("button", { type: "button", class: "tiny-btn", title: "Let the layout place it again (u)", text: "Unpin", onclick: () => unpin(id) }))] : null,
      parent ? [el("dt", { text: "Parent" }), el("dd", {}, jump(parent.model_id))] : (m.parent_missing ? [el("dt", { text: "Parent" }), el("dd", { class: "warn", text: "removed from the catalogue" })] : null),
      kids.length ? [el("dt", { text: "Children" }), el("dd", {}, kids.slice(0, 6).map((k) => jump(k.model_id)), kids.length > 6 ? el("span", { class: "muted", text: " +" + (kids.length - 6) }) : null)] : null);
    const extra = el("div", { class: "insp-extra muted small" });
    M.loading(extra, "details");                 // 0.28.0
    // 0.28.0: the endpoint line (or the path line) at the top of Info: the same builder, compact
    const locBox = el("div", { class: "loc-box" });
    const paintLoc = (full, reply) => {
      if (S.sel !== id || !M.locationLine) return;
      M.clear(locBox).append(M.locationLine(el, { model: Object.assign({}, m, full || {}), row: m, host: reply, compact: true,
        home: S.ctx && S.ctx.home ? S.ctx.home() : "", ctx: inspCtx(), onRefresh: () => fillLoc() }));
      const vl = M.verdictLines ? M.verdictLines(el, full ? full.verdicts : null, reply) : null;     // 0.31.0; 0.36.0 (H3): + Host
      if (vl) locBox.append(vl);
    };
    const fillLoc = async () => {
      const [d, r] = await Promise.all([fullModel(m), m.kind === "endpoint" ? M.api("GET", "/api/model/" + id + "/host") : null]);
      if (S.sel !== id) return;
      paintLoc(d, r ? (r.status === 200 ? r.data : { available: false, reason: "not looked up" }) : null);
    };
    paintLoc(null, null);
    fillLoc();
    body.append(locBox, facts, extra,
      el("div", { class: "insp-actions" },
        el("button", { type: "button", text: "Zoom to its lineage", title: "Zoom to this model and its lineage (Focus, key o, keeps it on screen)", onclick: () => { const nb = neighbourhood(id); zoomTo(S.lay.nodes.filter((n) => nb.ids.has(n.id))); } })),
      second ? el("div", { class: "insp-compare" }, el("span", { class: "muted", text: "second: " + M.nameText(M.displayName(second, second.model_id), 50) }),
                  el("button", { type: "button", class: "primary", text: "Compare", onclick: () => { location.hash = M.compareHash(id, second.model_id); } }))
             : el("p", { class: "muted small", text: "Shift-click another model to compare." }),
      el("p", { class: "muted small in-legend", text: M.INPUT_LEGEND }));          // 0.35.0: a caption, not a help-sheet row
    const hostDd = body.querySelector ? body.querySelector(".host-line") : null;          // 0.15.0: `<CC…> · <holder> · <date>` or Look up
    if (hostDd && M.hostLineNodes) {
      // read again after a Look up run from this line ends
      const fillHost = () => M.api("GET", "/api/model/" + id + "/host").then((r) => {
        if (S.sel !== id || !hostDd.isConnected) return;
        const reply = r.status === 200 ? r.data : { available: false, reason: "not looked up" };
        const vals = reply.location && M.lookupValues({ url: reply.location });
        const onLookup = vals ? async () => {
          const res = await M.runLookup({ url: reply.location }, inspCtx());
          if (res && res.done === "run") fillHost();
        } : null;
        M.clear(hostDd).append(...M.hostLineNodes(el, reply, onLookup).filter(Boolean));
      });
      fillHost();
    }
    autoFit();
    fullModel(m).then((d) => {
      if (S.sel !== id || !S.els || !extra.isConnected) return;
      if (!d) { extra.textContent = ""; return; }
      const f = new Map((d.fields || []).map((x) => [x.field, x]));
      const bits = [d.evidence_count + " evidence", d.refinement_rounds + " refinement rounds"];
      const ind = M.indicatorsOf(d).length;
      const conf = f.get("identity.name");
      if (conf) bits.push("name confidence " + Number(conf.confidence).toFixed(2));
      M.clear(extra).append(bits.join(" · "), ind ? " · " : "",
        ind ? el("button", { type: "button", class: "linkish", title: "Show the indicators", text: M.indicatorCount(ind), onclick: () => goIndicators(id) }) : "");
    });
  }
  // s / d / p (r) on the map: the selected model's Show, drift, probe (the menu's items, so they follow Plan first)
  function runKey(key) {
    const k = KEY_ALIAS[key] || key;
    const m = S.sel && S.models.find((x) => x.model_id === S.sel); if (!m || !M.ctxMenu) return false;
    const cmd = Object.keys(ACTION_KEYS).find((c) => ACTION_KEYS[c] === k); if (!cmd) return false;
    const it = M.ctxMenu.modelItems(m, { ctx: S.ctx, sel: null, modify: false, onMap: true }).forms.find((x) => x.cmd === cmd);
    if (!it) return false;
    it.run();
    return true;
  }

  // p anywhere on the Map view (keys.js → workspace.js, or onKey): probe the selection, else say how (never the palette)
  function probeSelected() {
    if (S.sel && runKey("p")) return true;
    // a selected local model has no probe; say so instead of "select a model first"
    const local = Boolean(S.sel && S.models && S.models.some((x) => x.model_id === S.sel && x.kind === "file"));
    if (S.els && S.els.hintLine) {
      S.els.hintLine.textContent = local ? "p probes endpoint models only; this one is a local model"
                                         : "select a model first (click one), then p probes it";
      S.hintShown = local ? "local" : "nosel";
    }
    return false;
  }

  // the inspector for a multi-selection: what is in it, and Probe / Drift per model through the console (consoleRun:
  // a plan there, or with Plan first off a run at once)
  function renderMulti() {
    const { el } = M, box = S.els.insp;
    if (S.autofit) setInspW(load(INSP_W.key, null), false);      // an auto-fitted width stays with its tab
    const byId = new Map(S.models.map((m) => [m.model_id, m]));
    const ms = Array.from(S.multi).map((id) => byId.get(id)).filter(Boolean);
    const count = (f) => { const c = new Map(); for (const m of ms) { const k = f(m); c.set(k, (c.get(k) || 0) + 1); } return Array.from(c).sort((a, b) => b[1] - a[1]); };
    const summary = (pairs, n) => pairs.slice(0, n).map(([k, v]) => M.show(k, 40) + " " + v).join(" · ") + (pairs.length > n ? " · +" + (pairs.length - n) + " more" : "");
    const flagged = ms.filter((m) => badgesOf(m).length).length;
    const openForm = async (m, path, b) => {
      let vals = { pid: m.model_id };
      if (path[0] === "probe") {                 // the probe form wants the endpoint's URL, model hint and style
        b.disabled = true;
        const r = await M.api("GET", "/api/model/" + m.model_id);
        b.disabled = false;
        if (r.status !== 200) return;
        vals = { base_url: r.data.location, model: r.data.model_hint, style: r.data.api_style };
        for (const k of Object.keys(vals)) if (vals[k] === null || vals[k] === undefined || vals[k] === "") delete vals[k];
      }
      // owner (2026-11-29): the plan goes to the console (0.34.2: or runs at once with Plan first off); review n2: ticked
      // as done only when the console took it (a plan, a run or warnings to tick; never busy or refused)
      const res = await M.consoleRun(path, vals, "plan");
      if (res && ["plan", "run", "warnings"].includes(res.done)) { S.visited.add(path[0] + ":" + m.model_id); if (S.els) renderMulti(); }
    };
    const formBtn = (m, path, label) => {
      const b = el("button", { type: "button", class: "tiny-btn" + (S.visited.has(path[0] + ":" + m.model_id) ? " done" : ""), text: label,
                               title: M.runButton ? M.runButton.actionTitle(path[0]) : "Puts the " + path[0] + " plan in the console; nothing is sent until you press Run there" });
      b.addEventListener("click", () => openForm(m, path, b));
      return b;
    };
    const rows = ms.slice(0, 200).map((m) => el("li", {},
      el("button", { type: "button", class: "linkish", text: M.nameText(M.displayName(m, m.model_id), 40), onclick: () => { focusNode(m.model_id); } }),
      badgesOf(m).map((b) => el("span", { class: "chip-b mini b-" + b.id, title: b.label, text: b.glyph })),
      specialsOf(m).filter((x) => !x.id.startsWith("watch:")).map((x) => el("span", { class: "chip-b mini s-" + x.id, title: x.label, text: x.glyph })),
      el("span", { class: "sp" }),
      m.kind === "endpoint" ? [formBtn(m, ["probe"], "Probe"), formBtn(m, ["drift"], "Drift")] : el("span", { class: "muted small", text: "file" })));
    const ids = ms.map((m) => m.model_id);
    const copy = el("button", { type: "button", text: "Copy IDs" });
    copy.addEventListener("click", () => { if (navigator.clipboard) navigator.clipboard.writeText(ids.join("\n")).then(() => { copy.textContent = "Copied " + ids.length; }); });
    M.clear(box).append(
      el("div", { class: "insp-head" }, el("div", { class: "insp-title" }, el("strong", { text: ms.length + " models selected" })),
        el("button", { type: "button", class: "icon tiny", "aria-label": "Clear the selection", title: "Clear the selection (Esc)", text: "✕", onclick: () => setMulti([]) })),
      el("dl", { class: "facts" },
        el("dt", { text: "Kinds" }), el("dd", { text: summary(count((m) => m.kind), 3) }),
        el("dt", { text: "Families" }), el("dd", { text: summary(count((m) => m.family || "(no family)"), 5) }),
        el("dt", { text: "Hosts" }), el("dd", { text: summary(count(hostOf), 4) }),
        flagged ? [el("dt", { text: "Badges" }), el("dd", { text: flagged + " of " + ms.length + " have badges" })] : null),
      el("div", { class: "insp-actions" },
        ms.length === 2 ? el("button", { type: "button", class: "primary", text: "Compare", onclick: () => { location.hash = M.compareHash(ids[0], ids[1]); } }) : null,
        copy,
        el("button", { type: "button", text: "Zoom to", onclick: () => zoomTo(S.lay.nodes.filter((n) => S.multi.has(n.id))) })),
      el("p", { class: "muted small", text: (!M.runButton || M.runButton.current() !== false
        ? "Probe and Drift each put that model's plan in the console: nothing is sent until you press Run there"
        : "Probe and Drift each run that model at once (Plan first is off; a warning or a large plan stops at the plan)") +
        " (one at a time; done ones are ticked). Shift-click adds or removes a model." }),
      el("ul", { class: "multi-list" }, rows),
      ms.length > 200 ? el("p", { class: "muted small", text: "+" + (ms.length - 200) + " more (Copy IDs has all)" }) : null);
    box.insertBefore(pendingBox(), box.querySelector(".facts"));
    paintPending();
    box.hidden = false;
  }

  function focusNode(id) {
    let n = nodeOf(id);
    if (!n) {                                    // inside a collapsed cluster: open it first
      const m = S.models.find((x) => x.model_id === id);
      if (!m) return;
      if (S.kind && m.kind !== S.kind) { S.kind = ""; relayout(false); n = nodeOf(id); }
      if (!n && S.hostGroup && !M.inHostGroup(m, S.hostGroup)) { S.hostGroup = ""; fillHostGroups(); relayout(false); n = nodeOf(id); }
      for (let i = 0; i < 2 && !n; i++) {
        const key = S.lay.clusterOf.get(id);
        if (key === undefined) return;
        save(collapsedKey(), load(collapsedKey(), []).filter((k) => k !== key));
        relayout(false);
        n = nodeOf(id);
      }
      if (!n) return;
    }
    select(id);
    zoomTo([n], 1.3);
  }

  // owner (2026-11-30): the collapsed set for "Collapse all" (every outer cluster) or its Shift variant (every sub-bubble
  // inside an expanded cluster, the clusters themselves left open); pure, so it is tested without a page
  function collapseKeys(lay, mode) {
    if (!lay) return [];
    if (mode === "sub") return lay.clusters.filter((c) => !c.outer && c.key !== c.base).map((c) => c.key);
    return lay.outers.map((o) => o.key);
  }
  function setCollapsed(keys) { save(collapsedKey(), Array.from(new Set(keys))); relayout(true); }

  function toggleCluster(key) {
    const set = new Set(load(collapsedKey(), []));
    if (set.has(key)) set.delete(key); else set.add(key);
    save(collapsedKey(), Array.from(set));
    relayout(true);
  }

  // ---------------------------------------------------------------- pointer
  function bindPointer(stage) {
    let drag = null;
    stage.addEventListener("pointerdown", (ev) => {
      hideCard();
      if (ev.button !== 0) return;
      stage.focus({ preventScroll: true });
      const ng = ev.target.closest("g.node");
      const cg = ev.target.closest("g.cnode, g.clabel");
      drag = { sx: ev.clientX, sy: ev.clientY, moved: false, id: ng ? ng.getAttribute("data-id") : null,
               cluster: cg ? cg.getAttribute("data-cluster") : null, vx: S.view.x, vy: S.view.y, shift: ev.shiftKey || ev.metaKey || ev.ctrlKey };
      const cn = !ng && !ev.shiftKey && ev.target.closest("g.cnode");
      if (cn) {                                  // a collapsed bubble: dragging moves it (grab offset kept)
        const c = S.lay.clusters.find((x) => x.collapsed && x.key === drag.cluster);
        if (c) { const r = stage.getBoundingClientRect(), [wx, wy] = toWorld(ev.clientX - r.left, ev.clientY - r.top); drag.cnode = { c, ox: c.x - wx, oy: c.y - wy }; }
      }
      if (!ng && !cg && ev.shiftKey) {          // shift-drag on the background: a lasso (with ⌘/Ctrl it adds to the selection)
        const r = stage.getBoundingClientRect();
        drag.lasso = { pts: [toWorld(ev.clientX - r.left, ev.clientY - r.top)], add: ev.metaKey || ev.ctrlKey,
                       path: svg("path", { class: "lasso-path" }) };
        S.els.lLasso.append(drag.lasso.path);
        stage.classList.add("lassoing");
      }
      try { stage.setPointerCapture(ev.pointerId); } catch (e) { /* a pointer that is already gone */ }
    });
    stage.addEventListener("pointermove", (ev) => {
      if (!drag) {
        const ng = ev.target.closest && ev.target.closest("g.node");
        const id = ng ? ng.getAttribute("data-id") : null;
        const cn = !ng && ev.target.closest && ev.target.closest("g.cnode");
        hover(id, id || (cn ? "c:" + cn.getAttribute("data-cluster") : null));
        const over = ng ? "node" : ev.target.closest && ev.target.closest("g.cnode") ? "cnode" : ev.target.closest && ev.target.closest("g.clabel") ? "label" : null;
        updateHint(over || (ev.shiftKey ? "shift" : null));
        if (id) showTip(nodeOf(id), ev.clientX, ev.clientY);
        const hc = !ng && ev.target.closest && ev.target.closest(".hull, g.clabel, g.cnode");     // 0.18.0: cluster card
        dwellOn(hc ? hc.getAttribute("data-cluster") : null, ev.clientX, ev.clientY);
        return;
      }
      const dx = ev.clientX - drag.sx, dy = ev.clientY - drag.sy;
      if (!drag.moved && Math.hypot(dx, dy) < 4) return;
      if (!drag.moved) { updateHint(drag.lasso ? "lasso" : drag.id || drag.cnode ? "drag" : "pan"); S.liftOff = true; paintLift(); }
      drag.moved = true;
      S.els.tip.hidden = true;
      if (drag.lasso) {
        const r = stage.getBoundingClientRect(), pt = toWorld(ev.clientX - r.left, ev.clientY - r.top), L = drag.lasso, last = L.pts[L.pts.length - 1];
        if (Math.hypot(pt[0] - last[0], pt[1] - last[1]) * S.view.k < 3) return;
        L.pts.push(pt);
        L.path.setAttribute("d", "M" + L.pts.map((p) => p[0].toFixed(1) + "," + p[1].toFixed(1)).join(" L") + " Z");
        L.path.setAttribute("stroke-width", String(2 / S.view.k));
        return;
      }
      if (drag.cnode) {
        const r = stage.getBoundingClientRect(), [wx, wy] = toWorld(ev.clientX - r.left, ev.clientY - r.top), c = drag.cnode.c;
        moveBubble(c, wx + drag.cnode.ox, wy + drag.cnode.oy);
        if (S.path) paintPath();
        return;
      }
      if (drag.id) {
        const n = nodeOf(drag.id);
        if (!n) return;
        const r = stage.getBoundingClientRect();
        const [wx, wy] = toWorld(ev.clientX - r.left, ev.clientY - r.top);
        n.x = wx; n.y = wy; n.pinned = true;
        n.g.classList.remove("glide"); n.g.classList.add("pinned", "dragging");
        n.g.style.transform = "translate(" + wx + "px," + wy + "px)";
        for (const ed of S.lay.adj.get(n.id) || []) ed.p.setAttribute("d", edgePath(ed.from, ed.to));
        stretch(n.cluster);
        if (S.path) paintPath();
      } else {
        stage.classList.add("panning");
        S.view = { k: S.view.k, x: drag.vx + dx, y: drag.vy + dy };
        applyView(false);
      }
    });
    const end = (ev) => {
      if (!drag) return;
      const d = drag; drag = null;
      if (S.liftOff) { S.liftOff = false; paintLift(); }
      stage.classList.remove("panning");
      updateHint(null);
      if (d.lasso) {
        d.lasso.path.remove(); stage.classList.remove("lassoing");
        if (d.moved) { const got = lassoIds(S.lay, d.lasso.pts); setMulti((d.lasso.add ? Array.from(S.multi) : []).concat(got)); }
        return;
      }
      if (d.moved && d.cnode) {
        const c = d.cnode.c, pins = load(pinsKey(), {});
        pins[CPIN + c.key] = [Math.round(c.x), Math.round(c.y)]; save(pinsKey(), pins);
        c.pinned = true; if (c.g) c.g.classList.remove("dragging");
        paintMini(); S.declutterKey = null; declutter(); refreshOverlays();
        return;
      }
      if (d.moved && d.id) {
        const n = nodeOf(d.id);
        if (n) { n.g.classList.remove("dragging"); const pins = load(pinsKey(), {}); pins[n.id] = [Math.round(n.x), Math.round(n.y)]; save(pinsKey(), pins); paintMini(); if (S.sel === n.id) { renderInspector(); S.hintShown = null; updateHint(); } S.declutterKey = null; declutter(); refreshOverlays(); }
        return;
      }
      if (d.moved) return;
      if (d.id && S.multi.size && d.shift) {    // shift-click while several are chosen: add or remove that one
        const next = new Set(S.multi); if (next.has(d.id)) next.delete(d.id); else next.add(d.id);
        setMulti(Array.from(next)); return;
      }
      if (d.id && S.pathPick && !d.shift) { pathPicked(d.id); return; }      // 0.44.0: picking a path's start or end
      if (d.id) { select(d.id, d.shift && S.sel && S.sel !== d.id); return; }
      if (d.cluster !== null && d.cluster !== undefined) { toggleCluster(d.cluster); return; }
      if (ev.type === "pointerup") select(null);
    };
    // right click (or Ctrl-click on macOS, Shift-F10, the menu key): a menu for what is under the pointer
    stage.addEventListener("contextmenu", (ev) => {
      ev.preventDefault();
      if (drag && drag.lasso) { drag.lasso.path.remove(); stage.classList.remove("lassoing"); }
      drag = null;                                // a Ctrl-click's pointerdown never becomes a click or a drag
      if (S.liftOff) { S.liftOff = false; paintLift(); }
      stage.classList.remove("panning");
      S.els.tip.hidden = true;
      openMenu(ev);
    });
    stage.addEventListener("pointerup", end);
    stage.addEventListener("pointercancel", end);
    stage.addEventListener("pointerleave", () => { if (!drag) { hover(null); updateHint(null); } hideCard(); });
    stage.addEventListener("keyup", (ev) => { if (ev.key === "Shift" && S.passing === "shift") updateHint(null); });
    stage.addEventListener("dblclick", (ev) => {
      const ng = ev.target.closest("g.node");
      if (ng) { location.hash = M.modelHash(ng.getAttribute("data-id"), "overview"); return; }
      const h = ev.target.closest("circle.hull");
      if (h) {
        const c = S.lay.clusters.concat(S.lay.outers).find((x) => x.key === h.getAttribute("data-cluster"));
        if (c) { const [w, hh] = size(); S.view = fitView({ x0: c.x - c.r, y0: c.y - c.r - 30, x1: c.x + c.r, y1: c.y + c.r }, w, hh, 1.6, inset()); applyView(true); }
        return;
      }
      fit(true);
    });
    stage.addEventListener("wheel", (ev) => {
      ev.preventDefault();
      const r = stage.getBoundingClientRect();
      if (ev.ctrlKey || ev.metaKey) zoomBy(Math.exp(-ev.deltaY * 0.01), ev.clientX - r.left, ev.clientY - r.top);
      else { S.view = { k: S.view.k, x: S.view.x - ev.deltaX, y: S.view.y - ev.deltaY }; applyView(false); }
    }, { passive: false });
    // keep the middle of the view in the middle when the map area changes size (pane toggled, window resized)
    let last = null;
    const ro = new ResizeObserver(() => {
      if (!S.mounted || !S.els) return;
      const [w, h] = size();
      if (last) { S.view = { k: S.view.k, x: S.view.x + (w - last[0]) / 2, y: S.view.y + (h - last[1]) / 2 }; applyView(false); }
      placeInspector();
      if (!S.els.insp.hidden) setInspW(S.inspW, false);          // the bounds follow the map's width
      last = [w, h];
    });
    ro.observe(stage);
  }

  // ---------------------------------------------------------------- context menus
  function openMenu(ev) {
    const CM = M.ctxMenu; if (!CM || !S.lay) return;
    let x = ev.clientX, y = ev.clientY, items;
    const t = ev.target && ev.target.closest ? ev.target : null;
    const ng = t && t.closest("g.node"), cg = t && t.closest("g.cnode, g.clabel, circle.hull");
    if (CM.fromKeyboard(ev) || (!ng && !cg && t === S.els.stage && x === 0 && y === 0)) {
      const n = nodeOf(S.sel);                   // from the keyboard: the selected model, else the map itself
      if (n && n.g) { [x, y] = CM.anchorOf(n.g); items = nodeMenu(n.id); }
      else { [x, y] = CM.anchorOf(S.els.stage); items = bgMenu(); }
    } else if (ng) items = nodeMenu(ng.getAttribute("data-id"));
    else if (cg) items = clusterMenu(cg.getAttribute("data-cluster"));
    else items = bgMenu();
    hover(null);
    CM.show(x, y, items, { label: "map menu" });
  }

  function nodeMenu(id) {
    const m = S.models.find((x) => x.model_id === id); if (!m) return [];
    const CM = M.ctxMenu, n = nodeOf(id);
    if (S.multi.size >= 2 && S.multi.has(id)) {           // one of several selected: the selection's menu
      const ids = Array.from(S.multi);
      return [{ heading: ids.length + " models selected" },
        ids.length === 2 ? { label: "Compare the two", run: () => { location.hash = M.compareHash(ids[0], ids[1]); } } : null,
        { label: "Zoom to the selection", run: () => zoomTo(S.lay.nodes.filter((x) => S.multi.has(x.id))) },
        { label: "Copy " + ids.length + " IDs", run: () => CM.copy(ids.join("\n")) },
        { sep: true },
        { label: "Inspect only " + M.nameText(M.displayName(m, m.family || m.model_id), 30), run: () => select(id) },
        { label: "Remove it from the selection", run: () => setMulti(ids.filter((x) => x !== id)) },
        { label: "Clear the selection", hint: "Esc", run: () => setMulti([]) },
        { sep: true },
        { label: "Remove " + ids.length + " from the catalogue…", danger: true, hint: "dry run", title: "Puts the removal dry run in the console; nothing is removed until you press Remove there",
          run: () => M.consoleRun(["remove"], { model_ids: ids }, "remove") }];
    }
    const selM = S.sel && S.sel !== id ? S.models.find((x) => x.model_id === S.sel) : null;
    const s = CM.modelItems(m, { ctx: S.ctx, sel: S.sel, selName: selM && CM.displayName(selM), selLabel: selM && M.displayName(selM, selM.family || selM.model_id), modify: S.ctx && S.ctx.modify && S.ctx.modify.loaded, onMap: true });
    const parent = m.parent_model_id && S.models.find((x) => x.model_id === m.parent_model_id);
    const kids = childrenOf(id);
    const nb = neighbourhood(id);
    const base = S.multi.size ? Array.from(S.multi) : (S.sel && S.sel !== id ? [S.sel] : []);
    return [{ heading: CM.displayName(m) }, s.open, { sep: true }, s.compare,
      S.sel !== id && !S.multi.size ? { label: "Inspect", run: () => select(id) } : null,
      base.length ? { label: "Add to the selection", title: "Select several models (like Shift-drag)", run: () => setMulti(base.concat([id])) } : null,
      nb.ids.size > 1 ? { label: "Zoom to its lineage (" + nb.ids.size + ")", run: () => { select(id); zoomTo(S.lay.nodes.filter((x) => nb.ids.has(x.id))); } } : null,
      nb.ids.size > 1 ? { label: "Select its lineage", run: () => setMulti(Array.from(nb.ids)) } : null,
      S.sel && S.sel !== id ? { label: "Path from the selected model to here", title: "Lineage first, then the same host, provider or family", run: () => setPath(S.sel, id) } : null,
      { label: "Find a path from here…", title: "Then click or find the end model (Esc cancels)", run: () => { select(id); startPath(id); } },
      parent ? { label: "Go to parent", run: () => focusNode(parent.model_id) } : null,
      kids.length === 1 ? { label: "Go to child", run: () => focusNode(kids[0].model_id) } : null,
      { sep: true }, s.forms, s.guided, s.more, { sep: true }, s.copy, { sep: true },
      n && n.pinned ? { label: "Unpin", hint: "u", run: () => unpin(id) } : null,
      n ? { label: "Collapse its bubble", hint: "x", run: () => toggleCluster(n.cluster.key) } : null,
      n && n.cluster.parent ? { label: "Collapse its cluster", hint: "⇧X", run: () => toggleCluster(n.cluster.parent.key) } : null,
      { sep: true }, s.remove];
  }

  function clusterMenu(key) {
    const c = S.lay.clusters.concat(S.lay.outers).find((x) => x.key === key); if (!c) return [];
    const CM = M.ctxMenu, ids = c.members.map((m) => m.model_id);
    const name = c.path && c.path.length ? c.path[c.path.length - 1] : key;
    const flagged = c.members.filter((m) => badgesOf(m).length).map((m) => m.model_id);
    const zoom = () => { const [w, h] = size(); S.view = fitView({ x0: c.x - c.r, y0: c.y - c.r - 30, x1: c.x + c.r, y1: c.y + c.r }, w, h, 1.6, inset()); applyView(true); };
    return [{ heading: M.show(name, 60) + " · " + ids.length + " models" },
      { label: c.collapsed ? "Expand" : "Collapse", run: () => toggleCluster(key) },
      c.collapsed ? null : { label: "Zoom to it", run: zoom },
      c.collapsed && c.pinned ? { label: "Unpin", title: "Let the layout place this bubble again", run: () => unpinBubble(key) } : null,
      { sep: true },
      { label: "Select its " + ids.length + " models", run: () => setMulti(ids) },
      flagged.length ? { label: "Select the " + flagged.length + " with badges", run: () => setMulti(flagged) } : null,
      { label: "Copy its " + ids.length + " IDs", run: () => CM.copy(ids.join("\n")) }];
  }

  function bgMenu() {
    return [{ label: "Fit everything", hint: "f", run: () => fit(true) },
      { label: "Zoom in", hint: "+", run: () => zoomBy(1.3) },
      { label: "Zoom out", hint: "−", run: () => zoomBy(1 / 1.3) },
      { sep: true }, { heading: "Cluster by" },
      groupsFor(S.doc).map((g) => ({ label: g.label, checked: g.id === S.group, run: () => setGroup(g.id) })),
      { sep: true },
      { label: "Lineage arrows", checked: S.lineage, run: () => S.els.linBtn.click() },
      { label: "Badges only", checked: S.flagged, run: () => S.els.flagBtn.click() },
      { label: "Special only", checked: S.special, run: () => S.els.specBtn.click() },
      { sep: true },
      S.sel || S.multi.size ? { label: "Clear the selection", hint: S.multi.size ? "Esc" : undefined, run: () => { if (S.multi.size) setMulti([]); else select(null); } } : null,
      { label: "Find a model", hint: "/", run: () => S.els.search.focus() },
      { label: "Re-layout", title: "Forget dragged positions and expand every cluster", run: () => { save(pinsKey(), {}); save(collapsedKey(), []); relayout(true); } },
      { label: "Keys and features", hint: "?", run: () => toggleHelp(true) }];
  }

  // ---------------------------------------------------------------- keys (only while the map has focus)
  const DIRS = { ArrowRight: [1, 0], ArrowLeft: [-1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };
  function onKey(ev) {
    if (ev.ctrlKey || ev.metaKey || ev.altKey) return;
    const k = ev.key;
    if (k === "Shift") { if (!S.passing) updateHint("shift"); return; }
    if (!KEY_TABLE.includes(k)) return;          // 0.34.2 (review m5): the sheet lists exactly these
    if (k === "?" || k === "h") { ev.preventDefault(); ev.stopPropagation(); toggleHelp(); return; }   // 0.34.2 (G4): h = ?
    if (k === "Escape" && S.hintSticky) { ev.preventDefault(); ev.stopPropagation(); S.hintSticky = nextSticky(S.hintSticky, { type: "escape" }); S.hintShown = null; updateHint(); return; }
    if (k === "Escape" && S.els.card && !S.els.card.hidden) { ev.preventDefault(); ev.stopPropagation(); hideCard(); return; }
    if (k === "Escape" && !S.els.helpBox.hidden) { ev.preventDefault(); ev.stopPropagation(); toggleHelp(false); return; }
    if (DIRS[k]) {
      ev.preventDefault(); ev.stopPropagation();
      const cur = nodeOf(S.sel);
      const next = cur ? nearestInDirection(S.lay.nodes, cur, DIRS[k][0], DIRS[k][1]) : S.lay.nodes[0];
      if (next) { select(next.id); ensureVisible(next); S.liftKey = next.id; hover(next.id); paintLift(); }
      return;
    }
    if (k === "Enter" && S.pathPick) { ev.preventDefault(); ev.stopPropagation(); if (S.sel) pathPicked(S.sel); return; }   // M4: arrows choose, Enter picks
    if (k === "Enter" && S.sel) { ev.preventDefault(); ev.stopPropagation(); location.hash = M.modelHash(S.sel, "overview"); return; }
    if (k === "f" || k === "0") { ev.stopPropagation(); fit(true); return; }
    if (k === "+" || k === "=") { ev.stopPropagation(); zoomBy(1.3); return; }
    if (k === "-" || k === "_") { ev.stopPropagation(); zoomBy(1 / 1.3); return; }
    if (k === "g") { ev.stopPropagation(); const gs = groupsFor(S.doc), i = gs.findIndex((g) => g.id === S.group); setGroup(gs[(i + 1) % gs.length].id); return; }
    if (k === "x") { ev.stopPropagation(); const n = nodeOf(S.sel); if (n) toggleCluster(n.cluster.key); return; }
    if (k === "u") { ev.stopPropagation(); if (S.sel) unpin(S.sel); return; }
    if (k === "i") {                     // 0.18.1 (row C5): sticky until the selection changes, Esc or another `i`
      ev.stopPropagation(); const n = nodeOf(S.sel);
      S.hintSticky = nextSticky(S.hintSticky, { type: "i", summary: n ? clusterSummary(clusterStats(n.cluster)) : null });
      S.hintShown = null; updateHint(); return;
    }
    // 0.34.2 (G4, review m3): p probes (r too), d drift, s show; a held key never repeats a run; p with nothing selected
    // says so and never reaches the palette
    if ((k === "d" || k === "r" || k === "p") && ev.repeat) { ev.preventDefault(); ev.stopPropagation(); return; }
    if (k === "p" && !S.sel) { ev.preventDefault(); ev.stopPropagation(); probeSelected(); return; }
    if ((k === "s" || k === "d" || k === "r" || k === "p") && S.sel) { if (runKey(k)) { ev.preventDefault(); ev.stopPropagation(); } return; }
    if (k === "X") { ev.stopPropagation(); const n = nodeOf(S.sel); if (n) toggleCluster((n.cluster.parent || n.cluster).key); return; }
    if (k === "/") { ev.preventDefault(); ev.stopPropagation(); S.els.search.focus(); }
    if (k === "o") { ev.preventDefault(); ev.stopPropagation(); setFocus(!S.focus); return; }
    // 0.44.0: Esc cancels a path pick, then closes the path (before clearing a selection of several); it never changes
    // Focus, a stored setting: only o and the Whole map | Focus radio group do
    if (k === "Escape" && (S.pathPick || S.path)) { ev.preventDefault(); ev.stopPropagation(); cancelPath(); return; }
    if (k === "Escape" && S.multi.size) { ev.preventDefault(); ev.stopPropagation(); setMulti([]); }
  }
  // keep a node in the free part of the map: not under the toolbar, the inspector or the legend
  function ensureVisible(n) {
    if (!n) return;
    const [w, h] = size(), v = S.view, i = inset(), m = 30 + NODE_R * v.k;
    const sx = v.x + n.x * v.k, sy = v.y + n.y * v.k;
    const x0 = i.left + m, x1 = w - i.right - m, y0 = i.top + m, y1 = h - i.bottom - m;
    if (sx >= x0 && sx <= x1 && sy >= y0 && sy <= y1) return;
    const cx = x1 > x0 ? Math.min(Math.max(sx, x0), x1) : (i.left + w - i.right) / 2;
    const cy = y1 > y0 ? Math.min(Math.max(sy, y0), y1) : (i.top + h - i.bottom) / 2;
    S.view = { k: v.k, x: v.x + (cx - sx), y: v.y + (cy - sy) };
    applyView(true);
  }

  function unpin(id) {
    const pins = load(pinsKey(), {});
    if (!(id in pins)) return;
    delete pins[id];
    save(pinsKey(), pins);
    relayout(true, true);
    renderInspector();
    ensureVisible(nodeOf(id));
  }

  function isMounted() { return S.mounted && Boolean(S.els) && document.body.contains(S.els.stage); }

  const out = { HINTS, KEYS, KEY_TABLE, helpSentence, hintKey, inPolygon, lassoIds, GROUPS, groupsFor, BADGES, badgesOf, SPECIALS, specialsOf, legendSpecials, hostOf, orgOf, splitCluster, packCircles, SPLIT_AT, spiral, lineageOrder, layout, bounds, fitView, nearestInDirection,
                matchesQ, clusterMatches, collapseKeys, zoomFocus, labelScale, labelStep, nextNames, clampShift, nextSticky, clusterStats, clusterSummary, freeSide, mapChange, labelSmall, liftTarget,
                findPath, stepLabel, pathText, lineageSet, focusIds, PATH_LINKS, FOCUS_KEY, inspBounds, overflowOf, fitWidth, fitToggle, gripKey, autofitOn, autoFitWidth, overflowing, AUTOFIT_KEY, LABEL_PX, CNAME_PX, LIFT_MIN_PX, LIFT_PX };
  M.map = Object.assign({ setPath: (a, b) => setPath(a, b), setFocus: (on) => setFocus(on), cancelPath: () => cancelPath(), actionRow, mount, unmount, update, isMounted, onKey, toggleHelp, helpOpen, probeSelected, focusNode, select: (id) => select(id), hover: (id, lift) => hover(id, lift), catHover: (id) => catHover(id), state: S }, out);
  M.mapChange = mapChange;
  if (typeof module !== "undefined") module.exports = out;
})(typeof window !== "undefined" ? window : globalThis);
