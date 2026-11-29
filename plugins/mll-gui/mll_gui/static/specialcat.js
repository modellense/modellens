// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// The "In catalogue" tab of the Special view (#/special/catalogue, the default tab): the catalogue's models that have
// a special category (the catalogue's `special`, reads.SPECIAL): a free offer, chat or media without a key (a known
// endpoint that takes no key) or a watchlist category. Evidence for a closer look, never a
// verdict; nothing is sent from here. Chips filter by category (counts per chip); rows link to the model and to the
// map. The same categories are the map's "Special" cluster. Every element through `el` and textContent.
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};
  const INTRO = "Models in this catalogue worth a closer look: a free offer (per the listing; free tiers change), chat or " +
                "media without a key (a known endpoint that takes no key; media = measured image/audio input), a watchlist " +
                "category. Evidence, not a verdict; nothing is sent from here. The same " +
                "categories cluster the Map (Cluster: Special).";
  const st = { filter: "", doc: null };

  function list(v) { return Array.isArray(v) ? v : []; }

  // [{id, label, n}] for the categories present, in the catalogue's order (DOM-free)
  function specialCounts(doc) {
    const cats = list(doc && doc.special).filter((c) => c && typeof c.id === "string");
    const n = new Map();
    for (const m of list(doc && doc.models)) for (const k of list(m && m.special)) n.set(k, (n.get(k) || 0) + 1);
    return cats.filter((c) => n.has(c.id)).map((c) => ({ id: c.id, label: String(c.label || c.id), n: n.get(c.id) }));
  }

  // the models shown: those with a special category (or the one filtered), in the catalogue's order of categories
  function specialRows(doc, filter) {
    const order = list(doc && doc.special).map((c) => c && c.id);
    const rank = (m) => Math.min(...list(m.special).map((k) => { const i = order.indexOf(k); return i < 0 ? 99 : i; }));
    return list(doc && doc.models).filter((m) => m && list(m.special).length && (!filter || list(m.special).includes(filter)))
      .map((m, i) => [rank(m), i, m]).sort((a, b) => a[0] - b[0] || a[1] - b[1]).map((x) => x[2]);
  }

  function paint() {
    const el = M.el, box = M.$("sc-out"), bar = M.$("sc-chips");
    if (!box || !bar || !st.doc) return;
    const counts = specialCounts(st.doc);
    const labels = new Map(list(st.doc.special).map((c) => [c.id, String(c.label || c.id)]));
    if (st.filter && !counts.some((c) => c.id === st.filter)) st.filter = "";
    const total = specialRows(st.doc, "").length;
    M.clear(bar).append(
      el("button", { type: "button", class: "tog", "aria-pressed": st.filter ? "false" : "true", text: "All " + total,
                     onclick: () => { st.filter = ""; paint(); } }),
      ...counts.map((c) => el("button", { type: "button", class: "tog sc-chip " + chipClass(c.id), "aria-pressed": st.filter === c.id ? "true" : "false",
                                       text: c.label + " " + c.n, onclick: () => { st.filter = st.filter === c.id ? "" : c.id; paint(); } })));
    const rows = specialRows(st.doc, st.filter);
    const shown = rows.slice(0, 1000);
    M.$("sc-msg").textContent = total ? (rows.length + " of " + list(st.doc.models).length + " models" +
      (rows.length > shown.length ? " (first " + shown.length + " shown)" : "")) : "No model in this catalogue has a special category.";
    M.clear(box);
    if (!shown.length) return;
    const h = el;
    box.append(M.evTable(h, h("tr", {}, ["Model", "Kind", "Special", "Where", ""].map((t) => h("th", { text: t }))),
      shown.map((m) => h("tr", {},
        h("td", {}, M.isModelId(m.model_id) ? h("a", { href: "#/model/" + m.model_id, text: M.show(m.name || m.model_id, 200) }) : M.show(m.name, 200)),
        h("td", { text: M.show(m.kind, 20) }),
        h("td", {}, list(m.special).map((k) => h("span", { class: "chip-b " + chipClass(k), text: M.show(labels.get(k) || k, 60) }))),
        h("td", { class: "muted small", text: M.show(m.location, 200) }),
        h("td", {}, M.isModelId(m.model_id) ? h("a", { href: "#/map/" + m.model_id, title: "Show on the map", text: "Map" }) : null)))));
  }

  function chipClass(k) { return k.startsWith("watch:") ? "b-watchlist" : "s-" + k; }

  async function load() {
    const r = await M.api("GET", "/api/catalogue");
    if (!M.$("sc-out")) return;
    if (r.status !== 200) { M.$("sc-msg").textContent = "Could not read the catalogue (" + r.status + ")."; return; }
    st.doc = r.data;
    paint();
  }

  function mount(container) {
    const el = M.el;
    container.append(el("h3", { text: "Special models in the catalogue" }), el("p", { class: "muted", text: INTRO }),
      el("div", { id: "sc-chips", class: "actions sc-chips", role: "group", "aria-label": "Filter by category" }),
      el("p", { id: "sc-msg", class: "muted", text: "loading…" }), el("div", { id: "sc-out", class: "special-cat" }));
    if (st.doc) paint();
    return load();
  }

  const out = { specialCounts, specialRows };
  Object.assign(M, out);
  M.specialcat = { mount };
  if (typeof module !== "undefined") module.exports = out;
})(typeof window !== "undefined" ? window : globalThis);
