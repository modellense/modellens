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

  // ---------------------------------------------------------------- 0.35.0 (core 0.54.0)
  // Two words only, never mixed: "Free" (no cost) and "Anonymous" (usable with no key or
  // other authorization). How and when we know go only in the title (tooltip); a model can carry both.
  const ANON = "Anonymous", FREE = "Free";
  const ANON_WHAT = "Anonymous: works with no credentials at all: no API key, and no OAuth, Bearer token or other authorization header";   // = specialcat.js ANON_HELP (a test pins them equal)
  const FREE_WHAT = "Free: no cost";
  const NO_OFFERS = "No offers stored yet. Run Update.";   // 0.35.0 (browser check): no empty table, no listing note
  function day(v) { return str(v).slice(0, 10); }
  // 0.35.0 (browser check): a core reason continues a tooltip as its own sentence ("Free: no cost. The gateway ...")
  function sentence(v) { const t = str(v).trim(); return t ? t.charAt(0).toUpperCase() + t.slice(1) : ""; }
  function okId(v) { return typeof v === "string" && /^[0-9a-f]{12}$/.test(v); }
  function limitsText(v) {
    if (v === undefined || v === null || v === "") return "";
    return typeof v === "string" ? v : JSON.stringify(v);
  }
  // the core's kind of an offer or saved row (`anonymous`): "documented" | "measured" | null
  function anonKind(o) {
    const k = o && o.anonymous;
    return k === "documented" || k === "measured" ? k : null;
  }
  // the tooltip: what Anonymous means, then one short how-we-know line
  function anonTitle(o) {
    const nk = o && o.nokey && typeof o.nokey === "object" ? o.nokey : null;
    const at = day((nk && nk.at) || (o && o.at));
    if (anonKind(o) === "documented" && !(nk && nk.outcome === "answered")) {
      const lim = limitsText(o.limits);
      return ANON_WHAT + ". Per the provider's guide" + (lim ? ": " + M.show(lim, 300) : "") + ".";
    }
    return ANON_WHAT + ". Answered an anonymous check" + (at ? " on " + M.show(at, 20) : "") + ".";
  }

  // an offer's cell: Anonymous (documented or measured) or, for any other anonymous check result, a dash whose title says
  // what happened; {text, title, anon} or null when nothing is known
  function nokeyBadge(o) {
    const nk = o && o.nokey && typeof o.nokey === "object" && typeof o.nokey.outcome === "string" ? o.nokey : null;
    if (anonKind(o) || (nk && nk.outcome === "answered")) return { text: ANON, title: anonTitle(o), anon: true };
    if (!nk) return null;
    const when = day(nk.at) ? " on " + M.show(day(nk.at), 20) : "";
    if (nk.outcome === "refused") return { text: "-", title: "A key is needed: the anonymous check was refused" + when + ".", anon: false };
    return { text: "-", title: "Anonymous check: " + M.show(nk.outcome, 40) + when + ".", anon: false };
  }

  // the saved models the core puts in the free category and no listed offer links (`saved`: [{id, name, model, host,
  // reason, source}]); a linked one is named under its offer (`offers[i].saved`), never twice
  // 0.35.0 (browser check): Where = the full base URL (the catalogue row's location), else the core's host
  function whereOf(r, rowsOrFn) {
    const m = !r || !okId(r.id) ? null : typeof rowsOrFn === "function" ? rowsOrFn(r.id)
      : (Array.isArray(rowsOrFn) ? rowsOrFn : []).find((x) => x && x.model_id === r.id);
    return (m && str(m.location)) || str(r && r.host);
  }
  function savedFree(doc) {
    return (Array.isArray(doc && doc.saved) ? doc.saved : []).filter((r) => r && okId(r.id));
  }

  // the Anonymous group: the core's list (`anonymous`: offer rows usable without credentials that are not free,
  // each with `saved` [{id, name}]), the free offers that are also anonymous (a model can carry both), and the saved models
  // the catalogue marks Anonymous (nokey_chat/nokey_media, with the core's reason) that no row above names
  function anonRows(doc, models) {
    const d = doc && typeof doc === "object" ? doc : {};
    const list = Array.isArray(d.anonymous) ? d.anonymous : [];
    const offers = (Array.isArray(d.offers) ? d.offers : []).filter((o) => o && o.status !== "gone" && nokeyBadge(o) && nokeyBadge(o).anon);
    const out = [], seen = new Set();
    for (const o of list.filter((x) => x && typeof x === "object").concat(offers)) {
      const saved = (Array.isArray(o.saved) ? o.saved : []).filter((x) => x && okId(x.id));
      for (const x of saved) seen.add(x.id);
      out.push({ model: str(o.model), where: str(o.target) || str(o.endpoint) || [str(o.provider), str(o.source)].filter(Boolean).join(" · "), title: anonTitle(o),
                 saved, id: null, free: list.indexOf(o) < 0 });
    }
    for (const r of savedFree(d).filter((x) => anonKind(x))) {     // a saved free model that is also anonymous
      if (seen.has(r.id)) continue;
      seen.add(r.id);
      out.push({ model: str(r.model), where: whereOf(r, models), title: anonTitle(r), saved: [], id: r.id, name: str(r.name) || str(r.model), free: true });
    }
    for (const m of Array.isArray(models) ? models : []) {
      if (!m || !okId(m.model_id) || seen.has(m.model_id)) continue;
      const sp = Array.isArray(m.special) ? m.special : [];
      const k = sp.includes("nokey_chat") ? "nokey_chat" : sp.includes("nokey_media") ? "nokey_media" : null;
      if (!k) continue;
      seen.add(m.model_id);
      const why = m.special_why && typeof m.special_why[k] === "string" ? m.special_why[k] : "";
      out.push({ model: str(m.model_hint), where: str(m.location), title: ANON_WHAT + (why ? ". " + M.show(sentence(why), 200) + "." : "."),
                 saved: [], id: m.model_id, name: M.displayName(m, m.model_id).text, free: sp.includes("free") });
    }
    return out;
  }

  // a saved model's name as a link to its workspace, plus On the map
  function savedLinks(h, id, name) {
    return [h("a", { href: "#/model/" + id, text: M.show(name || id, 200) }), " ",
            h("a", { class: "muted small", href: "#/models/map/" + id, text: "On the map" })];
  }
  function iconsFor(h, rowOf, id, sv) {
    const m = okId(id) && typeof rowOf === "function" ? rowOf(id) : null;
    return m && M.inputItems(m.inputs).length ? M.inputIcons(h, sv, m.inputs) : null;
  }
  function badge(h, text, title) { return h("span", { class: "badge", text, title }); }
  // rows: savedFree(doc); rowOf(id) = the catalogue row (for the input icons); sv = the SVG builder
  function renderSaved(h, rows, rowOf, sv) {
    const head = ["Saved model", "Where", "Model ID", "", "Inputs"];
    return M.evTable(h, h("tr", {}, head.map((t) => h("th", { text: t }))),
      rows.map((r) => {
        const m = typeof rowOf === "function" ? rowOf(r.id) : null;
        const anon = anonKind(r) || (m && Array.isArray(m.special) && (m.special.includes("nokey_chat") || m.special.includes("nokey_media")));
        return h("tr", {},
          h("td", {}, savedLinks(h, r.id, str(r.name) || str(r.model))),
          M.longCell(h, M.show(whereOf(r, rowOf), 300)), M.longCell(h, M.show(r.model || "", 300)),
          h("td", {}, badge(h, FREE, FREE_WHAT + (r.reason ? ". " + M.show(sentence(r.reason), 300) : "") + "."),
            anon ? [" ", badge(h, ANON, anonKind(r) ? anonTitle(r) : ANON_WHAT + ".")] : null),
          h("td", {}, iconsFor(h, rowOf, r.id, sv)));
      }));
  }
  function renderAnon(h, rows, rowOf, sv) {
    const head = ["Model", "Where", "", "Inputs"];
    return M.evTable(h, h("tr", {}, head.map((t) => h("th", { text: t }))),
      rows.map((r) => h("tr", {},
        h("td", {}, r.id ? savedLinks(h, r.id, M.displayName({ name: r.name, model_hint: r.model }, r.id).text) : h("div", { text: M.show(r.model || "-", 300) }),
          r.saved.length ? h("div", { class: "small" }, "saved: ", r.saved.flatMap((x, k) =>
            [k ? ", " : null, h("a", { href: "#/model/" + x.id, text: M.show(str(x.name) || x.id, 120) })])) : null),
        M.longCell(h, M.show(r.where || "", 300)),
        h("td", {}, r.free ? [badge(h, FREE, FREE_WHAT + "."), " "] : null, badge(h, ANON, r.title)),   // 0.35.0: Free · Anonymous everywhere
        h("td", {}, iconsFor(h, rowOf, r.id, sv)))));
  }

  function renderFree(h, rows) {
    const head = ["Model", "Source", "Provider", "Basis", "Context", "Last checked", "Status", "Usable", ANON, ""];
    return M.evTable(h, h("tr", {}, head.map((t) => h("th", { text: t }))),
      rows.map((o, i) => h("tr", { class: o.status === "gone" ? "gone" : "" },
        // 0.35.0: a saved model this offer links is named under it (never again in the saved list)
        Array.isArray(o.saved) && o.saved.some((x) => x && okId(x.id))
          ? h("td", { class: "long" }, h("div", { class: "cell", text: M.show(o.model, 300) }),
              h("div", { class: "small" }, "saved: ", o.saved.filter((x) => x && okId(x.id))
                .flatMap((x, k) => [k ? ", " : null, h("a", { href: "#/model/" + x.id, text: M.show(str(x.name) || x.id, 120) })])))
          : M.longCell(h, M.show(o.model, 300)),
        h("td", { text: M.show(o.source, 40) }),
        M.longCell(h, M.show(o.provider || "-", 200)), h("td", { text: M.show(o.basis, 20) }),
        h("td", { text: typeof o.context === "number" ? String(o.context) : "?" }),
        h("td", { text: M.show(str(o.last_checked).slice(0, 10), 20) }),
        h("td", { text: o.status === "gone" ? "gone " + M.show(str(o.gone_at).slice(0, 10), 20) :
                          (o.stale ? "current (stale tier)" : M.show(o.status, 20)) }),
        h("td", { text: usableText(o.usable) }),
        (() => { const b = nokeyBadge(o); return h("td", b ? { text: b.text, title: b.title, "aria-label": b.title,
                                                              class: b.anon ? "anon" : "muted" } : { text: "" }); })(),
        h("td", {}, probeValues(o) ? h("button", { type: "button", "data-tab": "probe", "data-id": String(i),
                                                   text: "Probe this" }) : null,
          checkValues(o) ? h("button", { type: "button", "data-tab": "check", "data-id": String(i),
                                         text: "Check" }) : null))));
  }

  // ---------------------------------------------------------------- the view (browser only)
  const st = { offers: null, doc: null, as_of: null, filter: { provider: "", source: "", showGone: false,
                                                               sort: "model" }, ctx: null, box: null };

  async function fetchAll(name) {
    const items = [];
    for (let offset = 0; ; offset += 1000) {
      const r = await M.api("GET", "/api/analysis/free-list?list=" + (name || "offers") + "&limit=1000&offset=" + offset);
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
    st.doc = Object.assign({}, sum);
    for (const k of ["saved", "anonymous"]) {           // 0.35.0: a long list comes in pages, as the offers do
      if (sum[k] && !Array.isArray(sum[k]) && sum[k].list) st.doc[k] = (await fetchAll(k)) || [];
    }
    st.doc.offers = st.offers;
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
    // 0.35.0: two groups, "Free models" (no cost) and "Anonymous models" (no key
    // or other authorization); the saved models first; showing a row sends nothing
    const rowOf = st.ctx && st.ctx.row ? st.ctx.row : null;
    const saved = savedFree(st.doc);
    out.append(M.el("h4", { text: "Free models", title: FREE_WHAT + "." }));
    if (saved.length) out.append(M.el("p", { class: "muted small", text: saved.length + " saved " + (saved.length === 1 ? "model" : "models") }),
                                 renderSaved(M.el, saved, rowOf, M.svgEl));
    if (!st.offers.length) out.append(M.el("p", { class: "muted", text: NO_OFFERS }));
    else out.append(M.el("p", { class: "muted", text: rows.length + " of " + st.offers.length + " offers" }));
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
    if (st.offers.length) out.append(t);
    out.append(M.el("div", { class: "free-act" }));
    for (const a of (st.offers.length && st.doc && st.doc.attribution) || []) out.append(M.el("p", { class: "muted small", text: M.show(a, 400) }));
    if (st.offers.length && st.doc && st.doc.note) out.append(M.el("p", { class: "warn small", text: M.show(st.doc.note, 400) }));
    const models = st.ctx && st.ctx.ids && rowOf ? Array.from(st.ctx.ids()).map(rowOf).filter(Boolean) : [];
    const an = anonRows(st.doc, models);
    out.append(M.el("h4", { text: "Anonymous models", title: ANON_WHAT + "." }),
      M.el("p", { class: "muted small", text: an.length ? ANON_WHAT + ". Often rate limited; not the same as Free." :
                                                         "No anonymous model is known yet." }),
      an.length ? renderAnon(M.el, an, rowOf, M.svgEl) : null);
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
    container.append(el("h3", { text: "Free and anonymous models" }),   // 0.24.0: inside Discover's panel; 0.35.0: two groups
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

  const out = { freeRows, freeFilters, probeValues, checkValues, renderFree, SORTS,
                ANON_WHAT, NO_OFFERS, sentence, whereOf, nokeyBadge, anonKind, savedFree, anonRows, renderSaved, renderAnon };
  Object.assign(M, out);
  M.free = { mount, load };
  if (typeof module !== "undefined") module.exports = out;
})(typeof window !== "undefined" ? window : globalThis);
