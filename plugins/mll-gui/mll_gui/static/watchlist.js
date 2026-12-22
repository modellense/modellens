// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.10.0: the Watchlist tab of the Special view. Rows come from `mll watchlist --json`, run in
// the analysis slot (kind watchlist, no model ID), whose cached document is stamped with the catalogue's version: the
// view asks for it on mount (refresh false: served from the cache while no profile changed) and re-runs it after Update listings.
// Evidence, not a verdict: every row says which rule matched, from what source and when; nothing is sent until
// Run (Check and Probe open in the row, stepbutton.js `rows`). Report URLs are shown as text, never as links. Every
// element through `h`/`el` and textContent; links only #/model/<id> and #/models/map/<id> (0.25.0; was #/map/<id>).
// 0.11.0: rows of kind `listing` (offers of the local free store, `id` null) get no link; their
// Check and Probe use free.js's `checkValues` and `probeValues` (plan, then Run). The cached
// document is also stamped with the free store and the overlay.
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};
  const INTRO = [["Evidence, not a verdict", "each row says which rule matched, from what source and when."],
                 ["Nothing goes out with your key", "until you press Run: Check and Probe show what they send in the row first. With Plan first off they run at once."],
                 ["Listing rows", "ids the local free store lists (as of its last `free update`); free tiers change."]];
  M.WATCHLIST_INTRO = INTRO;
  const KINDS = ["file", "endpoint", "listing"];

  function str(v) { return typeof v === "string" ? v : ""; }
  function list(v) { return Array.isArray(v) ? v : []; }

  // the rows shown: filter by category and kind; the server's order (confidence, date, id) is kept
  function watchlistRows(doc, f) {
    const opt = f || {};
    return list(doc && doc.rows).filter((r) => r && typeof r === "object"
      && (!opt.category || list(r.categories).includes(opt.category))
      && (!opt.kind || str(r.kind) === opt.kind));
  }

  // the category ids to filter by: the rules' order when the document carries them, else the rows' (sorted)
  function watchlistCategories(doc) {
    const rules = doc && doc.rules && typeof doc.rules === "object" ? doc.rules : null;
    const fromRules = rules ? list(rules.categories).map((c) => c && str(c.id)).filter(Boolean) : [];
    if (fromRules.length) return fromRules;
    return Array.from(new Set(list(doc && doc.rows).flatMap((r) => r && typeof r === "object" ? list(r.categories) : [])
      .filter((c) => typeof c === "string"))).sort();
  }

  // one line per item: category/signal: text [source]
  function whyLines(r) {
    return list(r && r.items).filter((i) => i && typeof i === "object").map((i) =>
      M.show(i.category, 40) + "/" + M.show(i.signal, 40) + ": " + M.show(i.text, 400) + " [" + M.show(i.source, 120) + "]");
  }

  function isListing(r) {
    return Boolean(r && r.kind === "listing" && r.listing && typeof r.listing === "object");
  }

  // a listing row's probe form values (free.js's probeValues of its offer), only when the row carries `free show`'s
  // command; else null
  function listingProbe(r) {
    if (!isListing(r) || !str(r.listing.probe) || typeof M.probeValues !== "function") return null;
    return M.probeValues(r.listing);
  }

  // core 0.63.0: an endpoint row (`id` null, kind endpoint) holds the ids an endpoint lists,
  // once per endpoint instead of once per model saved there
  function isEndpointRow(r) {
    return Boolean(r && r.kind === "endpoint" && r.id === null && typeof r.endpoint === "string");
  }
  function endpointLine(r) {
    const n = typeof r.profiles === "number" ? r.profiles : 0;
    return "endpoint: what it lists, not a model; " + M.show(n, 20) + (n === 1 ? " saved model" : " saved models") + " there";
  }

  function listingLine(r) {
    const li = r.listing;
    return "listing: " + M.show(str(li.source) || "-", 40) + " via " + M.show(str(li.provider) || "-", 120) +
      " (" + M.show(str(li.status) || "-", 20) + ")";
  }

  // 0.28.0 (review m3): rowOf(id) = the catalogue row of a profile row (the label "public listing" when it has no
  // name); optional
  // a row's actions as in Free models (stepbutton.js `rows`)
  function watchSpec(h, r, keySet, rowOf) {
    if (isListing(r)) {
      const probe = listingProbe(r), li = r.listing, c = probe ? M.checkControl(li, keySet) : null, cmd = M.showCommand(li);
      return { key: ["offer", li.source, li.model, li.provider].map(str).join(" "), name: M.show(str(li.model), 80), probe, link: null,
               main: c ? Object.assign({ path: ["free", "check"], values: M.checkValues(li) }, c) : null,
               items: probe && cmd ? [{ label: "Copy `mll free show` command", run: () => M.ctxMenu.copy(cmd) }] : [] };
    }
    const id = M.isModelId(r.id) ? r.id : null;
    return { key: "id " + (id || str(r.endpoint)), name: M.show(str(r.name) || id || "", 80), main: null, link: M.onMapLink(h, id),
             probe: id ? M.savedProbe(id, rowOf) : null, items: [] };
  }
  function shownAs(r, rowOf) {
    const id = !isListing(r) && M.isModelId(r.id) ? r.id : null, cm = id && typeof rowOf === "function" ? rowOf(id) : null;
    return M.displayName(Object.assign({}, cm || {}, { name: str(r.name) }), str(r.id) || "-");
  }
  // what each header sorts by (sorttable.js), in the table's order
  function watchSort(rowOf) {
    return [(r) => M.nameText(shownAs(r, rowOf), 300), (r) => str(r.kind), (r) => list(r.categories).join(", "),
            { desc: true, get: (r) => r.confidence }, { desc: true, get: (r) => str(r.date).slice(0, 10) }, (r) => whyLines(r)[0], null];
  }
  function renderWatchlist(h, rows, rowOf, keySet) {
    const head = ["Model", "Kind", "Categories", "Confidence", "Date", "Why", "Actions"];
    return M.evTable(h, h("tr", {}, head.map((t) => h("th", { text: t }))),
      list(rows).filter((r) => r && typeof r === "object").map((r, i) => {
        const listing = isListing(r);
        const id = !listing && M.isModelId(r.id) ? r.id : null;
        const dn = shownAs(r, rowOf);
        const name = M.nameText(dn, 300);
        const nameAttrs = dn.label ? { class: "name-label", title: M.show(dn.title, 400) } : {};
        return h("tr", {},
          listing ? h("td", {}, h("div", { text: name }), h("div", { class: "muted small", text: listingLine(r) }))
            : isEndpointRow(r) ? h("td", {}, h("div", { text: name }), h("div", { class: "muted small", text: endpointLine(r) }))
                  : h("td", {}, id ? h("a", Object.assign({ href: "#/model/" + id, text: name }, nameAttrs)) : name),
          h("td", { text: M.show(r.kind, 20) }),
          h("td", { text: M.show(Array.isArray(r.categories) ? r.categories.join(", ") : r.categories, 200) }),
          h("td", {}, M.confidence(h, r.confidence)),
          h("td", { text: M.show(str(r.date).slice(0, 10), 20) }),
          h("td", { class: "long" }, h("div", { class: "cell" }, whyLines(r).map((l) => h("div", { text: M.show(l, 600) })))),
          M.stepButton.rowCell(h, watchSpec(h, r, keySet, rowOf), i));
      }));
  }

  // the line above the table: rows shown, profiles without a match, and (0.11.0) the free store's offers
  function summaryLine(doc, shown) {
    const d = doc && typeof doc === "object" ? doc : {};
    const all = list(d.rows);
    let line = shown + " of " + all.length + " listed shown; " + M.show(d.unlisted, 20) + " of " + M.show(d.profiles, 20) +
      " profiles with no match (not listed)";
    const ends = all.filter((r) => isEndpointRow(r)).length;    // core 0.63.0 (review M2): endpoint rows counted apart
    if (ends > 0) line += "; " + ends + (ends === 1 ? " endpoint row" : " endpoint rows") + " (what an endpoint lists)";
    if (typeof d.listings === "number" && d.listings > 0) {
      line += "; " + M.show(d.listings, 20) + " offer(s) read from the free store, " +
        all.filter((r) => isListing(r)).length + " as listing rows, " + M.show(d.listings_linked, 20) +
        " shown with their stored profile (free tiers change)";
    }
    return line;
  }

  // 0.35.0 (core 0.54.0): the summary with the "no match" count as a button that opens the Models list
  // filtered to those profiles (every catalogue model but the ones with a watchlist row); without a handler, plain text
  function profileIds(doc) {
    return list(doc && doc.rows).filter((r) => r && !isListing(r) && M.isModelId(r.id)).map((r) => r.id);
  }
  function summaryNode(h, doc, shown, onUnlisted) {
    const d = doc && typeof doc === "object" ? doc : {};
    const line = summaryLine(d, shown);
    const n = typeof d.unlisted === "number" ? d.unlisted : 0;
    const cut = M.show(d.unlisted, 20) + " of " + M.show(d.profiles, 20) + " profiles with no match";
    const at = line.indexOf(cut);
    if (!n || typeof onUnlisted !== "function" || at < 0) return h("p", { class: "muted", text: line });
    return h("p", { class: "muted" }, line.slice(0, at),
      h("button", { type: "button", class: "linkish wl-unlisted", text: cut, title: "Show these profiles in the Models list",
                    onclick: () => onUnlisted(profileIds(d)) }),
      line.slice(at + cut.length));
  }

  function overlayState(ov) {
    const state = str(ov.state);
    if (state === "applied") return "applied: " + M.show(ov.tokens, 20) + " token(s), " + M.show(ov.reports, 20) + " report(s) added";
    if (state === "ignored") return "ignored: " + M.show(ov.reason, 300) + "; the shipped rules still apply";
    return M.show(state || "unknown", 40);
  }

  // the rules document (`mll watchlist --rules --json`); the indicator signal is named as such, report URLs are text
  function renderRules(h, rules) {
    const r = rules && typeof rules === "object" ? rules : {};
    const cats = list(r.categories).filter((c) => c && typeof c === "object");
    const reps = list(r.reports).filter((x) => x && typeof x === "object");
    const ov = r.overlay && typeof r.overlay === "object" ? r.overlay : {};
    const line = (k, v) => h("div", { class: "small", text: k + ": " + v });
    return h("div", { class: "wl-rules" },
      h("p", { class: "muted small", text: "watchlist rules version " + M.show(r.watchlist_version, 20) +
        " (evidence, not a verdict). A token matches whole words of a name, never a part of one; every row names the " +
        "token or rule, the evidence source and the date." }),
      cats.map((c) => h("div", { class: "wl-rule" },
        h("div", {}, h("b", { text: M.show(c.id, 40) + ": " + M.show(c.title, 200) })),
        line("signals", M.show(Array.isArray(c.signals) ? c.signals.join(", ") : c.signals, 200)),
        Array.isArray(c.tokens) ? line("tokens", M.show(c.tokens.join(", "), 2000)) : null,
        c.confidence !== undefined ? line("confidence", M.show(c.confidence, 100)) : null,
        c.refusal_rate_max !== undefined ? line("refusal_rate_max", M.show(c.refusal_rate_max, 20)) : null,
        Array.isArray(c.indicators) ? line("indicators", M.show(c.indicators.join(", "), 400)) : null,
        Array.isArray(c.edit_types) ? line("edit_types", M.show(c.edit_types.join(", "), 400)) : null)),
      h("h4", { text: "Reports" }),
      reps.length
        ? M.evTable(h, h("tr", {}, ["Publisher", "Date", "URL (text)", "Models", "Origin"].map((t) => h("th", { text: t }))),
            reps.map((x) => h("tr", {},
              h("td", { text: M.show(x.publisher, 200) }), h("td", { text: M.show(str(x.date).slice(0, 10), 20) }),
              M.longCell(h, M.show(x.url, 300)),
              M.longCell(h, M.show(Array.isArray(x.models) ? x.models.join(", ") : x.models, 2000)),
              h("td", { text: M.show(x.origin, 20) }))))
        : h("p", { class: "muted small", text: "none shipped yet: rows need a public URL and a date each (CONTRIBUTING-DATA.md item 7); " +
                                               "your own go in the overlay file" }),
      h("p", { class: "muted small", text: "overlay: " + M.show(ov.path, 300) + " (" + overlayState(ov) + ")" }));
  }

  // ---------------------------------------------------------------- the view (browser only)
  const st = { ra: null, sort: { by: null }, keySet: undefined, doc: null, as_of: null, note: "", filter: { category: "", kind: "" }, ctx: null, box: null };

  async function fetchAll(name) {
    const items = [];
    for (let offset = 0; ; offset += 1000) {
      const r = await M.api("GET", "/api/analysis/watchlist?list=" + name + "&limit=1000&offset=" + offset);
      if (r.status !== 200 || !r.data.page) return items;
      items.push(...r.data.page.items);
      if (offset + r.data.page.items.length >= r.data.page.total || !r.data.page.items.length) return items;
    }
  }

  // refresh false: the cached document while no profile changed (the catalogue stamp), else a run; true: a run
  // 0.28.1 (review M1): an early exit never leaves the lens: the stored list comes back, else the lens goes
  function unwait() {
    const out = M.$("wl-out");
    if (!out || !out.querySelector(".lens-load")) return;
    if (st.doc) paint(); else out.querySelectorAll(".lens-load").forEach((x) => x.remove());
  }
  // the window's lens over the view while `watchlist` runs, drawn once (0.28.1 review m1); added over rows already shown
  // (app.css: the screen lens is a plate in the page colour), which paint() replaces and unwait() removes
  function showRunning() {
    const out = M.$("wl-out");
    if (out && !out.querySelector(".lens-load")) out.append(M.loading(null, "the watchlist", { screen: true, label: "watchlist: running…" }));
  }
  async function load(refresh) {
    try { return await loadOnce(refresh); } finally { unwait(); }
  }
  async function loadOnce(refresh) {
    const msg = M.$("wl-msg");
    if (!msg) return;
    // a busy slot keeps a lens beside the line (its text alone looked like nothing was happening)
    const s = await M.slotStart(M, "watchlist", Boolean(refresh), (b) => {
      M.loading(msg, "the watchlist", { inline: true, label: "waiting: " + M.show(b, 200) + " is running…" });
    });
    if (s.status === 429) {
      st.note = "waiting: " + M.show(s.data.busy, 200) + " is running; showing the stored list";
    } else if (s.status !== 200) {
      msg.textContent = M.show(s.data.error);
      return;
    } else {
      st.note = "";
      // as Free models: the window's lens from the start of the run. It was drawn only when a long-poll
      // came back still running, i.e. after 25 s: a `watchlist` that ends sooner never showed it
      if (s.data && s.data.state === "running") showRunning();
    }
    let d;
    for (;;) {                                 // a long poll on the slot (the server holds the GET up to 25 s), never a
      const g = await M.api("GET", "/api/analysis/watchlist?wait=25");   // timer and never a zero wait (review m1)
      if (g.status !== 200) { msg.textContent = M.show(g.data.error); return; }
      d = g.data;
      if (d.state !== "running") break;
      showRunning();
    }
    if (d.state === "none") { msg.textContent = st.note || "Nothing to show yet."; return; }
    if (d.state === "error") { msg.textContent = "watchlist failed: " + M.show(d.error); return; }
    const sum = d.summary || {};
    const rows = Array.isArray(sum.rows) ? sum.rows : (sum.rows && sum.rows.list ? await fetchAll("rows") : []);
    st.doc = Object.assign({}, sum, { rows });
    const sb = M.$("wl-stale");                 // the listing rows' age (the free store)
    if (sb && Object.prototype.hasOwnProperty.call(sum, "free_last_update")) {
      M.clear(sb);
      const n = M.staleNotice(M, "watchlist", sum.free_last_update, () => { if (st.box && st.box.isConnected) load(true); }, { noButton: true });
      if (n) sb.append(n);
    }
    st.as_of = d.as_of;
    const last = str(sum.free_last_update);
    msg.textContent = [st.note, last ? "Listings updated " + M.show(last.slice(0, 16).replace("T", " "), 20) + " UTC" : "",
      d.state === "stale" ? "a profile, the free store or the overlay changed since: open this tab again" : ""].filter(Boolean).join(" · ");
    msg.title = "list read " + M.show(d.as_of, 40) + " by " + M.show(d.cmdline, 200);
    paint();
  }

  function fillSelect(sel, values, keep) {
    M.clear(sel).append(M.el("option", { value: "", text: "all" }));
    for (const v of values) sel.append(M.el("option", { value: v, text: M.show(v, 80) }));
    sel.value = values.includes(keep) ? keep : "";
  }

  function paint() {
    if (!st.box || !st.doc) return;
    fillSelect(M.$("wl-category"), watchlistCategories(st.doc), st.filter.category);
    st.filter.category = M.$("wl-category").value;
    const all = list(st.doc.rows);
    const rows = watchlistRows(st.doc, st.filter);
    const out = M.clear(M.$("wl-out"));
    const showList = st.ctx && typeof st.ctx.showList === "function" ? st.ctx.showList : null;
    out.append(summaryNode(M.el, st.doc, rows.length, showList
      ? (ids) => showList({ except: ids, label: "with no watchlist match" }) : null));
    const rowOf = st.ctx && st.ctx.row, t = renderWatchlist(M.el, rows, rowOf, st.keySet);
    out.append(M.sortable(t, rows, watchSort(rowOf), { state: st.sort }));
    st.ra.attach(t, rows.map((r) => watchSpec(M.el, r, st.keySet, rowOf)));
    for (const w of list(st.doc.warnings)) out.append(M.el("p", { class: "warn small", text: M.show(w, 400) }));
    out.append(M.el("details", { class: "wl-details" }, M.el("summary", { text: "Rules" }), renderRules(M.el, st.doc.rules)));
  }

  function mount(container, ctx) {
    st.ctx = ctx;
    st.box = container;
    const el = M.el;
    const kind = el("select", { id: "wl-kind", "aria-label": "kind" });
    kind.append(el("option", { value: "", text: "all" }));
    for (const k of KINDS) kind.append(el("option", { value: k, text: k }));
    kind.value = st.filter.kind;
    const upd = el("span", { class: "free-update" }), updDetail = el("div", { class: "step-detail panel" });
    st.ra = st.ra || M.stepButton.rows({ id: "wl", onDone: () => {} });
    container.append(M.titleTip(el, "h3", "Watchlist", INTRO),
      el("div", { class: "actions" },
        el("label", {}, "Category ", el("select", { id: "wl-category", "aria-label": "category" })),
        el("label", {}, "Kind ", kind), el("span", { class: "bar-end" }, upd)), updDetail,
      el("p", { id: "wl-msg", class: "muted" }), el("div", { id: "wl-stale" }), el("div", { id: "wl-out" }));
    M.stepButton.plan(upd, { path: ["free", "update"], values: () => ({}), name: "Update listings", firstLabel: "Update listings",
                             inline: { detail: updDetail, cancel: true }, onDone: () => { if (st.box && st.box.isConnected) load(true); } });
    const start = M.header && M.header.startShared ? M.header.startShared(M) : M.api("GET", "/api/start");
    Promise.resolve(start).then((r) => {
      const k = r && r.status === 200 && r.data && typeof r.data.key_set === "boolean" ? r.data.key_set : undefined;
      if (k !== st.keySet) { st.keySet = k; if (st.box && st.box.isConnected) paint(); }
    }).catch(() => {});
    const changed = () => {
      st.filter = { category: M.$("wl-category").value, kind: kind.value };
      paint();
    };
    for (const id of ["wl-category", "wl-kind"]) M.$(id).addEventListener("change", changed);
    if (st.doc) paint();
    else M.loading(M.$("wl-out"), "the watchlist", { screen: true });     // 0.28.0; 0.28.1: screen
    return load(false);
  }

  const out = { watchSort, watchSpec, isEndpointRow, endpointLine, watchlistRows, watchlistCategories, whyLines, renderWatchlist, renderRules, listingProbe, summaryLine, summaryNode, profileIds };
  Object.assign(M, out);
  M.watchlist = { mount, load };
  if (typeof module !== "undefined") module.exports = out;
})(typeof window !== "undefined" ? window : globalThis);
