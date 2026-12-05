// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.4.0: the "Free models" view (#/free). Rows come from `mll free list
// --all --json`, run in the analysis slot (kind free-list, no model ID) only on an explicit Refresh and after an Update
// job ends; nothing is read or sent when the view opens but the cached result. 0.26.1: "Update", "Probe this" and "Check"
// are the one Plan/Run button in place (stepbutton.js: Plan → Show plan → Run, Plan first off = Run now). Every
// element through `h`/`el` and textContent. 0.10.0: mounted as the Free tab of the Special view
// (#/special/free; #/free redirects there); nothing below this comment changed. 0.19.2: the poll always waits (G1).
// 0.24.0: Discover's Free models tab (#/discover/free; the old links redirect there), heading h3 inside its panel.
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};
  const SORTS = { model: "model", checked: "last checked (newest first)" };
  const NOT_CHECKED = "not checked";

  function str(v) { return typeof v === "string" ? v : ""; }

  // the offers shown: filter by provider and source, `gone` rows only when asked, sorted by model or last checked
  function freeRows(offers, f) {
    const opt = f || {};
    const rows = (Array.isArray(offers) ? offers : []).filter((o) => o && typeof o === "object"
      && (opt.showGone || o.status !== "gone")
      && (!opt.provider || str(o.provider) === opt.provider)
      && (!opt.source || str(o.source) === opt.source));
    const byModel = (a, b) => str(a.model).localeCompare(str(b.model)) || str(a.source).localeCompare(str(b.source))
      || str(a.provider).localeCompare(str(b.provider));
    if (opt.sort === "checked") {
      return rows.sort((a, b) => str(b.last_checked).localeCompare(str(a.last_checked)) || byModel(a, b));
    }
    return rows.sort(byModel);
  }

  function freeFilters(offers) {
    const uniq = (k) => Array.from(new Set((Array.isArray(offers) ? offers : []).map((o) => str(o && o[k]))
      .filter(Boolean))).sort();
    return { providers: uniq("provider"), sources: uniq("source") };
  }

  function usableProvider(o) {
    const p = str(o.provider);
    return p && !p.startsWith(NOT_CHECKED) ? p : "";
  }

  // the probe form's values for one offer (the command `free show` prints), or null (gone, or a tier of `all`)
  function probeValues(o) {
    if (!o || o.status !== "current" || !str(o.endpoint) || !str(o.model) || o.model === "all") return null;
    const v = { base_url: str(o.target) || o.endpoint, model: o.model };
    if (o.source === "openrouter" && o.basis === "free_id" && usableProvider(o) && str(o.pin)) {
      v.route_pref = ["pin:" + o.pin];
    }
    return v;
  }

  // `free check MODEL --source S [--provider P]` for one current offer, or null
  function checkValues(o) {
    if (!o || o.status !== "current" || !str(o.model) || o.model === "all" || !str(o.source)) return null;
    const v = { model: o.model, source: o.source };
    if (usableProvider(o)) v.provider = o.provider;
    return v;
  }

  function usableText(u) {
    if (!u || typeof u !== "object") return "";
    return M.show(u.status, 20) + (u.at ? " (" + M.show(String(u.at).slice(0, 10), 20) + ")" : "");
  }

  function renderFree(h, rows) {
    const head = ["Model", "Source", "Provider", "Basis", "Context", "Last checked", "Status", "Usable", ""];
    return M.evTable(h, h("tr", {}, head.map((t) => h("th", { text: t }))),
      rows.map((o, i) => h("tr", { class: o.status === "gone" ? "gone" : "" },
        M.longCell(h, M.show(o.model, 300)), h("td", { text: M.show(o.source, 40) }),
        M.longCell(h, M.show(o.provider || "-", 200)), h("td", { text: M.show(o.basis, 20) }),
        h("td", { text: typeof o.context === "number" ? String(o.context) : "?" }),
        h("td", { text: M.show(str(o.last_checked).slice(0, 10), 20) }),
        h("td", { text: o.status === "gone" ? "gone " + M.show(str(o.gone_at).slice(0, 10), 20) :
                          (o.stale ? "current (stale tier)" : M.show(o.status, 20)) }),
        h("td", { text: usableText(o.usable) }),
        h("td", {}, probeValues(o) ? h("button", { type: "button", "data-tab": "probe", "data-id": String(i),
                                                   text: "Probe this" }) : null,
          checkValues(o) ? h("button", { type: "button", "data-tab": "check", "data-id": String(i),
                                         text: "Check" }) : null))));
  }

  // ---------------------------------------------------------------- the view (browser only)
  const st = { offers: null, doc: null, as_of: null, filter: { provider: "", source: "", showGone: false,
                                                               sort: "model" }, ctx: null, box: null };

  async function fetchAll() {
    const items = [];
    for (let offset = 0; ; offset += 1000) {
      const r = await M.api("GET", "/api/analysis/free-list?list=offers&limit=1000&offset=" + offset);
      if (r.status !== 200 || !r.data.page) return null;
      items.push(...r.data.page.items);
      if (offset + r.data.page.items.length >= r.data.page.total || !r.data.page.items.length) return items;
    }
  }

  // 0.28.1 (review M1): an early exit never leaves the lens: the stored offers come back, else the lens goes
  function unwait() {
    const out = M.$("free-out");
    if (!out || !out.querySelector(".lens-load")) return;
    if (st.offers) paint(); else out.querySelectorAll(".lens-load").forEach((x) => x.remove());
  }
  async function load(peek) {
    try { return await loadOnce(peek); } finally { unwait(); }
  }
  async function loadOnce(peek) {
    const msg = M.$("free-msg");
    if (!peek) {
      const s = await M.api("POST", "/api/analysis", { kind: "free-list", refresh: true });
      if (s.status === 429) { msg.textContent = "waiting: " + M.show(s.data.busy, 200) + " is running (Refresh again)"; return; }
      if (s.status !== 200) { msg.textContent = M.show(s.data.error); return; }
    }
    let d;
    for (;;) {
      // 0.19.2 (G1): always the long-poll, also when the view opens on a running list (a zero wait looped)
      const g = await M.api("GET", "/api/analysis/free-list?wait=25");
      if (g.status !== 200) { msg.textContent = M.show(g.data.error); return; }
      d = g.data;
      if (d.state !== "running") break;
      const out = M.$("free-out");          // 0.28.1 (review m1): drawn once, not again each long-poll round
      if (out && !out.querySelector(".lens-load")) M.loading(out, "free models", { screen: true, label: "free list: running…" });
    }
    if (d.state === "none") { msg.textContent = "Press Refresh to read the stored free offers (no request is sent)."; return; }
    if (d.state === "error") { msg.textContent = "free list failed: " + M.show(d.error); return; }
    const sum = d.summary || {};
    st.offers = Array.isArray(sum.offers) ? sum.offers : (sum.offers && sum.offers.list ? await fetchAll() : []);
    st.doc = sum;
    st.as_of = d.as_of;
    msg.textContent = "as of " + M.show(d.as_of, 40) + " · " + M.show(d.cmdline, 200);
    paint();
  }

  function fillSelect(sel, values, keep) {
    M.clear(sel).append(M.el("option", { value: "", text: "all" }));
    for (const v of values) sel.append(M.el("option", { value: v, text: M.show(v, 80) }));
    sel.value = values.includes(keep) ? keep : "";
  }

  function paint() {
    if (!st.box || !st.offers) return;
    const f = freeFilters(st.offers);
    fillSelect(M.$("free-provider"), f.providers, st.filter.provider);
    fillSelect(M.$("free-source"), f.sources, st.filter.source);
    st.filter.provider = M.$("free-provider").value;
    st.filter.source = M.$("free-source").value;
    const rows = freeRows(st.offers, st.filter);
    const out = M.clear(M.$("free-out"));
    out.append(M.el("p", { class: "muted", text: rows.length + " of " + st.offers.length + " offers" }));
    const t = renderFree(M.el, rows);
    t.addEventListener("click", (ev) => {
      const b = ev.target.closest("button");
      if (!b) return;
      const o = rows[Number(b.getAttribute("data-id"))];
      if (!o) return;
      const probe = b.getAttribute("data-tab") === "probe";
      const v = probe ? probeValues(o) : checkValues(o);
      if (v) rowAction(probe ? ["probe"] : ["free", "check"], v, (probe ? "Probe " : "Check ") + M.show(o.model, 80) +
                       (o.provider ? " (" + M.show(o.provider, 40) + ")" : "") + ":");
    });
    out.append(t, M.el("div", { class: "free-act" }));
    for (const a of (st.doc && st.doc.attribution) || []) out.append(M.el("p", { class: "muted small", text: M.show(a, 400) }));
    if (st.doc && st.doc.note) out.append(M.el("p", { class: "warn small", text: M.show(st.doc.note, 400) }));
  }

  // 0.26.1: a row's Probe this / Check puts the one Plan/Run button under the table, labelled with the offer;
  // nothing is sent until Run (or Run now with Plan first off)
  function rowAction(path, values, prefix) {
    const strip = st.box && st.box.querySelector(".free-act");
    if (!strip) return;
    M.clear(strip);
    const c = M.stepButton.plan(strip, { path, values: () => values, prefix, name: prefix.replace(/:$/, "") });
    c.btn.focus();
  }

  function mount(container, ctx) {
    st.ctx = ctx;
    st.box = container;
    const el = M.el;
    const sort = el("select", { id: "free-sort", "aria-label": "sort" });
    for (const [k, label] of Object.entries(SORTS)) sort.append(el("option", { value: k, text: label }));
    sort.value = st.filter.sort;
    const gone = el("input", { type: "checkbox", id: "free-gone", checked: st.filter.showGone });
    // 0.26.1 (review m3): Update keeps its source choice (the strict free_sources list; empty = every source)
    const src = el("select", { "aria-label": "update source" }, el("option", { value: "", text: "all sources" }));
    M.api("GET", "/api/reads/lists").then((r) => {
      const vals = r && r.status === 200 && r.data && Array.isArray(r.data.free_sources) ? r.data.free_sources : [];
      for (const v of vals) src.append(el("option", { value: v, text: M.show(v, 40) }));
    });
    const upd = el("div", { class: "actions free-update" }, el("label", {}, "Update ", src));
    container.append(el("h3", { text: "Free models" }),   // 0.24.0: inside Discover's panel
      el("p", { class: "muted", text: "What the provider listings mark as free, as stored by `mll free update`. Free " +
        "tiers change and may log or train on prompts (see each offer's data policy in `mll free show`). Refresh " +
        "reads the stored rows (no request); Update, Probe this and Check plan first, then run when you press Run." }),
      el("div", { class: "actions" },
        el("button", { type: "button", class: "primary", text: "Refresh", onclick: () => load(false) }),
        el("label", {}, "Provider ", el("select", { id: "free-provider" })),
        el("label", {}, "Source ", el("select", { id: "free-source" })),
        el("label", {}, gone, " show gone"), el("label", {}, "Sort ", sort)),
      upd, el("p", { id: "free-msg", class: "muted" }), el("div", { id: "free-out" }));
    M.stepButton.plan(upd, { path: ["free", "update"], values: () => (src.value ? { source: src.value } : {}), name: "Update",
                             watch: [src], onDone: () => { if (st.box && st.box.isConnected) load(false); } });
    const changed = () => {
      st.filter = { provider: M.$("free-provider").value, source: M.$("free-source").value, showGone: gone.checked,
                    sort: sort.value };
      paint();
    };
    for (const id of ["free-provider", "free-source", "free-gone", "free-sort"]) M.$(id).addEventListener("change", changed);
    if (st.offers) paint();
    else M.loading(M.$("free-out"), "free models", { screen: true });     // 0.28.0; 0.28.1: screen
    return load(true);
  }

  // an Update job that ends re-reads the rows (the only automatic read: S4 allows no automatic update)
  M.onConfirmDone = function (path) {
    if (st.box && st.box.isConnected && Array.isArray(path) && path.join(" ") === "free update") load(false);
  };

  const out = { freeRows, freeFilters, probeValues, checkValues, renderFree, SORTS };
  Object.assign(M, out);
  M.free = { mount, load };
  if (typeof module !== "undefined") module.exports = out;
})(typeof window !== "undefined" ? window : globalThis);
