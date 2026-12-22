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
                 saved, id: null, free: list.indexOf(o) < 0, offer: o });     // 0.37.0: the offer, for the shared columns and actions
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
                 saved: [], id: m.model_id, name: str(m.name), free: sp.includes("free") });
    }
    return out;
  }

  // ---------------------------------------------------------------- 0.37.0: one table shape
  // Owner 2026-12-08: Free and Anonymous are two sub-tabs with the same columns; "On the map" sits in Actions, as in the
  // Watchlist. A unified row: {model, id, name, saved, where, source, provider, context, last_checked, status, usable,
  // free, freeTitle, anon ({text, title, anon} | null), offer (the listed offer, for Probe this / Check) | null, gone}
  const COLUMNS = ["Model", "Where", "Source", "Provider", "Context", "Last checked", "Status", "Usable", "Labels", "Inputs", "Actions"];
  const SUBTABS = [{ id: "free", label: "Free models" }, { id: "anonymous", label: "Anonymous models" }];   // 0.38.0 (O8): the tab is "Free"
  const NO_KEY_CHECK = "Check (no key)";
  const CHECK_TITLE = "Sends one request with your key (1 output token) to the offer's provider; plan first.";
  const CHECK_ANON_TITLE = "Known anonymous: Check runs the anonymous check (one request, no credentials sent); plan first.";
  const CHECK_NOKEY_TITLE = "No API key is set: Check runs the anonymous check instead (one request, no credentials sent); plan first.";
  const NEEDS_KEY = "needs a key";
  const NEEDS_KEY_TITLE = "This offer needs an API key: set MODELLENS_API_KEY and start mll gui again. Nothing is sent without one.";

  function needsKey(o) { return !!(o && o.facts && typeof o.facts === "object" && o.facts.needs_key === true) && !anonKind(o); }
  // the Check control of one offer: {text, title} for a button, or {text, title, none: true} for plain text; null = no Check
  // keySet: true | false | undefined (unknown: the plain keyed wording)
  function checkControl(o, keySet) {
    if (!checkValues(o)) return null;
    if (keySet === false && needsKey(o)) return { text: NEEDS_KEY, title: NEEDS_KEY_TITLE, none: true };
    if (keySet === false) return { text: NO_KEY_CHECK, title: CHECK_NOKEY_TITLE };
    if (anonKind(o)) return { text: "Check", title: CHECK_ANON_TITLE };
    return { text: "Check", title: CHECK_TITLE };
  }

  function statusText(o) {
    return o.status === "gone" ? "gone " + M.show(str(o.gone_at).slice(0, 10), 20) : (o.stale ? "current (stale tier)" : M.show(o.status, 20));
  }
  function fromOffer(o) {
    return { model: str(o.model), id: null, name: "", saved: (Array.isArray(o.saved) ? o.saved : []).filter((x) => x && okId(x.id)),
             where: str(o.target) || str(o.endpoint), source: str(o.source), provider: str(o.provider),
             context: typeof o.context === "number" ? String(o.context) : "", last_checked: day(o.last_checked),
             status: statusText(o), usable: usableText(o.usable), free: true, freeTitle: FREE_WHAT + ".",
             anon: nokeyBadge(o), offer: o, gone: o.status === "gone" };
  }
  // 0.43.0: a saved model's row names its provider and day as an offer's row does
  const LAST_SAVED = "the day mll last saved this profile";
  function provOf(m) { return m && m.provider && typeof m.provider === "object" ? str(m.provider.name) : ""; }
  function fromSaved(r, rowOf) {
    const m = typeof rowOf === "function" ? rowOf(r.id) : null;
    const anon = anonKind(r) ? { text: ANON, title: anonTitle(r), anon: true }
      : (m && Array.isArray(m.special) && (m.special.includes("nokey_chat") || m.special.includes("nokey_media")))
        ? { text: ANON, title: ANON_WHAT + ".", anon: true } : null;
    return { model: str(r.model), id: r.id, name: str(r.name) || str(r.model), saved: [], where: whereOf(r, rowOf), source: "saved",
             provider: provOf(m), context: "", last_checked: m ? day(m.updated_at) : "", checkedTitle: LAST_SAVED, status: "", usable: "", free: true,
             freeTitle: FREE_WHAT + (r.reason ? ". " + M.show(sentence(r.reason), 300) : "") + ".", anon, offer: null, gone: false };
  }
  // an anonRows() row
  function fromAnon(r, rowOf) {
    const m = r.id && typeof rowOf === "function" ? rowOf(r.id) : null;
    const base = r.offer ? fromOffer(r.offer) : { model: str(r.model), id: r.id, name: str(r.name), saved: [], where: "", source: r.id ? "saved" : "",
      provider: provOf(m), context: "", last_checked: m ? day(m.updated_at) : "", checkedTitle: LAST_SAVED, status: "", usable: "", offer: null, gone: false };
    return Object.assign(base, { saved: r.saved || base.saved, where: str(r.where) || base.where, free: !!r.free, freeTitle: FREE_WHAT + ".",
                                 anon: { text: ANON, title: r.title, anon: true }, id: r.id || null, name: str(r.name) || base.name });
  }

  function labelsCell(h, r) {
    const out = [];
    if (r.free) out.push(badge(h, FREE, r.freeTitle || FREE_WHAT + "."));       // 0.35.0: Free before Anonymous
    if (r.anon && r.anon.anon) out.push(out.length ? " " : null, badge(h, ANON, r.anon.title));
    else if (r.anon) out.push(out.length ? " " : null, h("span", { class: "muted", text: r.anon.text, title: r.anon.title, "aria-label": r.anon.title }));
    return h("td", {}, out);
  }
  // a saved model's link: its name, or "public listing (host)" from its catalogue row (title = the full URL)
  function savedLink(h, id, name, hint, rowOf, max) {
    const m = typeof rowOf === "function" ? rowOf(id) : null;
    const d = M.displayName(Object.assign({}, m || {}, { name, model_hint: hint || (m && m.model_hint) }), id);
    return h("a", Object.assign({ href: "#/model/" + id }, M.nameProps(d, "", max)));
  }
  function modelCell(h, r, rowOf) {
    const head = r.id ? savedLink(h, r.id, r.name, r.model, rowOf, 200)
      : h("div", { class: "cell", text: M.show(r.model || "-", 300) });
    const saved = r.saved && r.saved.length ? h("div", { class: "small" }, "saved: ", r.saved.flatMap((x, k) =>
      [k ? ", " : null, savedLink(h, x.id, str(x.name), "", rowOf, 120)])) : null;
    return h("td", { class: "long" }, head, saved);
  }

  // 0.43.0 (core B): what a row's model takes as input, per kind: measured on a saved profile,
  // else what the reference data lists for the offer (core 0.62.0 `inputs`) or the saved profile, else a chat that answered.
  // A row for every model of an endpoint ("all") counts its saved models instead: "Input: image (6 of 33 saved models)".
  const INPUTS_UNKNOWN = "Not known: the reference data does not list this model and no probe has measured it";
  function rowInputs(r, rowOf) {
    const ids = r.id ? [r.id] : (r.saved || []).map((x) => x.id);
    const rows = ids.map((id) => (typeof rowOf === "function" ? rowOf(id) : null)).map((m) => M.inputItems(m && m.inputs));
    if (r.model === "all") {
      return M.INPUT_KINDS.map((kind) => ({ kind, n: rows.filter((xs) => xs.some((i) => i.kind === kind && i.state === "yes")).length }))
        .filter((x) => x.n).map((x) => ({ kind: x.kind, state: "yes", source: x.n + " of " + ids.length + " saved " + (ids.length === 1 ? "model" : "models") }));
    }
    const all = rows.flat(), listed = M.inputItems(r.offer && r.offer.inputs).filter((i) => i.state === "yes");
    const pick = (kind) => all.find((i) => i.kind === kind && i.source === "measured") || listed.find((i) => i.kind === kind)
      || all.find((i) => i.kind === kind && i.source !== "chat") || all.find((i) => i.kind === kind);
    return M.INPUT_KINDS.map(pick).filter(Boolean);
  }
  function inputsCell(h, r, rowOf, sv) {
    const items = sv ? rowInputs(r, rowOf) : [];
    return h("td", { class: "in-cell" }, items.length ? M.inputIcons(h, sv, items)
      : h("span", { class: "muted", text: "-", title: INPUTS_UNKNOWN, "aria-label": INPUTS_UNKNOWN }));
  }
  function actionsCell(h, r, i, keySet) {
    const o = r.offer, kids = [];
    if (o && probeValues(o)) kids.push(h("button", { type: "button", "data-tab": "probe", "data-id": String(i), text: "Probe this" }));
    const c = o ? checkControl(o, keySet) : null;
    if (c) kids.push(kids.length ? " " : null, c.none ? h("span", { class: "muted small needs-key", text: c.text, title: c.title })
      : h("button", { type: "button", "data-tab": "check", "data-id": String(i), text: c.text, title: c.title }));
    if (r.id) kids.push(kids.length ? " " : null, M.onMapLink(h, r.id));
    return h("td", {}, kids);
  }
  // rows: unified rows; rowOf(id) = the catalogue row (input icons); sv = the SVG builder; opts.keySet
  function renderRows(h, rows, rowOf, sv, opts) {
    const keySet = opts && opts.keySet;
    const dash = (v) => (v ? v : "-");          // a missing value reads "-"
    return M.evTable(h, h("tr", {}, COLUMNS.map((t) => h("th", { text: t, title: t === "Inputs" ? M.INPUT_LEGEND : undefined }))),
      rows.map((r, i) => h("tr", { class: r.gone ? "gone" : "" },
        modelCell(h, r, rowOf), M.longCell(h, dash(M.show(r.where || "", 300))),
        h("td", { text: dash(M.show(r.source, 40)) }), M.longCell(h, dash(M.show(r.provider || "", 200))),
        h("td", { text: dash(r.context) }), h("td", { text: dash(M.show(r.last_checked, 20)), title: r.last_checked ? r.checkedTitle : undefined }),
        h("td", { text: dash(r.status) }), h("td", { text: dash(r.usable) }),
        labelsCell(h, r), inputsCell(h, r, rowOf, sv), actionsCell(h, r, i, keySet))));
  }
  function badge(h, text, title) { return h("span", { class: "badge", text, title }); }
  // the Free tab: saved free models first, then the offers (filtered); the Anonymous tab: anonRows (offer rows filtered)
  // the Provider and Source filters name offers' values: a saved row stays when its provider is the one picked (0.43.0)
  function shownSaved(r, filter) {
    const f = filter || {};
    return (!f.provider || r.provider === f.provider) && !f.source;
  }
  function freeTabRows(doc, offers, filter, rowOf) {
    return savedFree(doc).map((r) => fromSaved(r, rowOf)).filter((r) => shownSaved(r, filter)).concat(freeRows(offers, filter).map(fromOffer));
  }
  function anonTabRows(doc, models, filter, rowOf) {
    const f = filter || {};
    return anonRows(doc, models).filter((r) => !r.offer || ((!f.provider || str(r.offer.provider) === f.provider)
      && (!f.source || str(r.offer.source) === f.source))).map((r) => fromAnon(r, rowOf)).filter((r) => r.offer || shownSaved(r, f));
  }
  // the 0.35.0 names kept as thin wrappers (one table shape now)
  function renderSaved(h, rows, rowOf, sv, opts) { return renderRows(h, rows.map((r) => fromSaved(r, rowOf)), rowOf, sv, opts); }
  function renderAnon(h, rows, rowOf, sv, opts) { return renderRows(h, rows.map((r) => fromAnon(r, rowOf)), rowOf, sv, opts); }
  function renderFree(h, rows, opts) { return renderRows(h, rows.map(fromOffer), null, null, opts); }
  function subtabHash(sub) { return sub === "anonymous" ? "#/discover/free/anonymous" : "#/discover/free"; }
  function nextSubtab(cur, key) { return M.nextTab(SUBTABS.map((t) => t.id), cur, key); }

  // ---------------------------------------------------------------- the view (browser only)
  const st = { offers: null, doc: null, as_of: null, filter: { provider: "", source: "", showGone: false,
                                                               sort: "model" }, ctx: null, box: null,
              sub: "free", keySet: undefined };        // 0.37.0: the sub-tab and whether a key is set (/api/start)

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
    const msg = M.$("free-msg");
    if (msg && msg.querySelectorAll) msg.querySelectorAll(".lens-load.inline").forEach((x) => x.remove());
    const out = M.$("free-out");
    if (!out || !out.querySelector(".lens-load")) return;
    if (st.offers) paint(); else out.querySelectorAll(".lens-load").forEach((x) => x.remove());
  }
  // the window's lens over the view while `free list` runs, drawn once (0.28.1 review m1); added over rows already shown
  // (app.css: the screen lens is a plate in the page colour), which paint() replaces and unwait() removes
  function showRunning() {
    const out = M.$("free-out");
    if (out && !out.querySelector(".lens-load")) out.append(M.loading(null, "free models", { screen: true, label: "free list: running…" }));
  }
  async function load(peek) {
    try { return await loadOnce(peek); } finally { unwait(); }
  }
  async function loadOnce(peek) {
    const msg = M.$("free-msg");
    if (!peek) {
      // 0.41.0: a lens beside the status line for the whole read (also over rows shown from the last
      // read); every exit below replaces the line's content, and unwait() removes it on a throw
      if (msg) M.loading(msg, "free models", { inline: true, label: "free list: reading the stored offers…" });
      // the lens stays while the slot is busy (the line's text alone looked like nothing was happening)
      const s = await M.slotStart(M, "free-list", true, (b) => {
        if (msg) M.loading(msg, "free models", { inline: true, label: "waiting: " + M.show(b, 200) + " is running…" });
      });
      if (s.status === 429) { msg.textContent = "waiting: " + M.show(s.data.busy, 200) + " is running (Refresh again)"; return; }
      if (s.status !== 200) { msg.textContent = M.show(s.data.error); return; }
      // "no waiting animation while reading": the window's lens from the start of the run. It was drawn only
      // when a long-poll came back still running, i.e. after 25 s: a `free list` that ends sooner never showed it
      if (s.data && s.data.state === "running") showRunning();
    }
    let d;
    for (;;) {
      // 0.19.2 (G1): always the long-poll, also when the view opens on a running list (a zero wait looped)
      const g = await M.api("GET", "/api/analysis/free-list?wait=25");
      if (g.status !== 200) { msg.textContent = M.show(g.data.error); return; }
      d = g.data;
      if (d.state !== "running") break;
      showRunning();
    }
    if (d.state === "none") { msg.textContent = "No stored free offers read yet: Refresh reads them (no request is sent)."; return "none"; }
    if (d.state === "error") { msg.textContent = "free list failed: " + M.show(d.error); return; }
    const sum = d.summary || {};
    st.offers = Array.isArray(sum.offers) ? sum.offers : (sum.offers && sum.offers.list ? await fetchAll() : []);
    showStale(Object.prototype.hasOwnProperty.call(sum, "last_update") ? sum.last_update : undefined);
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
    const rowOf = st.ctx && st.ctx.row ? st.ctx.row : null;
    const models = st.ctx && st.ctx.ids && rowOf ? Array.from(st.ctx.ids()).map(rowOf).filter(Boolean) : [];
    const f = freeFilters(st.offers);
    // 0.43.0: the providers of the saved rows too, so every Provider value shown can be picked
    const savedProv = freeTabRows(st.doc, [], {}, rowOf).concat(anonTabRows(st.doc, models, {}, rowOf)).filter((r) => !r.offer).map((r) => r.provider);
    f.providers = Array.from(new Set(f.providers.concat(savedProv.filter(Boolean)))).sort();
    fillSelect(M.$("free-provider"), f.providers, st.filter.provider);
    fillSelect(M.$("free-source"), f.sources, st.filter.source);
    st.filter.provider = M.$("free-provider").value;
    st.filter.source = M.$("free-source").value;
    const out = M.clear(M.$("free-out"));
    // 0.37.0: two sub-tabs, Free (no cost) and Anonymous (no key or other
    // authorization), each one table of the same columns (G2); the saved models first; showing a row sends nothing
    const freeRowsNow = freeTabRows(st.doc, st.offers, st.filter, rowOf);
    const anonNow = anonTabRows(st.doc, models, st.filter, rowOf);
    paintTabs(freeRowsNow.length, anonNow.length);
    const anon = st.sub === "anonymous";
    const rows = anon ? anonNow : freeRowsNow;
    if (anon) out.append(M.el("p", { class: "muted small", text: anonNow.length ? ANON_WHAT + ". Often rate limited; not the same as Free." :
                                                             "No anonymous model is known yet." }));
    else if (!st.offers.length && !rows.length) out.append(M.el("p", { class: "muted", text: NO_OFFERS }));
    else {
      const saved = rows.filter((r) => !r.offer).length, shown = rows.length - saved;
      out.append(M.el("p", { class: "muted", text: (saved ? saved + " saved " + (saved === 1 ? "model" : "models") + " · " : "") +
                                                  shown + " of " + st.offers.length + " offers" }));
    }
    if (st.keySet === false && !anon) out.append(M.el("p", { class: "muted small", text: "No API key is set: Check runs the anonymous check (no credentials sent); an offer that needs a key says so." }));
    if (rows.length) {
      const t = renderRows(M.el, rows, rowOf, M.svgEl, { keySet: st.keySet });
      t.addEventListener("click", (ev) => {
        const b = ev.target.closest("button");
        if (!b) return;
        const r = rows[Number(b.getAttribute("data-id"))];
        const o = r && r.offer;
        if (!o) return;
        const probe = b.getAttribute("data-tab") === "probe";
        const v = probe ? probeValues(o) : checkValues(o);
        if (v) rowAction(probe ? ["probe"] : ["free", "check"], v, (probe ? "Probe " : "Check ") + M.show(o.model, 80) +
                         (o.provider ? " (" + M.show(o.provider, 40) + ")" : "") + ":");
      });
      out.append(t);
    }
    out.append(M.el("div", { class: "free-act" }));
    for (const a of (!anon && st.offers.length && st.doc && st.doc.attribution) || []) out.append(M.el("p", { class: "muted small", text: M.show(a, 400) }));
    if (!anon && st.offers.length && st.doc && st.doc.note) out.append(M.el("p", { class: "warn small", text: M.show(st.doc.note, 400) }));
  }

  // the sub-tab strip (M.subTabs, shared with Endpoints since 0.42.0); the hash follows without a remount
  function paintTabs(nFree, nAnon) {
    if (!st.strip) return;
    const panel = M.$("free-out");
    if (panel) panel.setAttribute("aria-labelledby", "free-tab-" + st.sub);
    const text = (label, n) => label + (typeof n === "number" ? " (" + n + ")" : "");
    st.strip.update({ current: st.sub, labels: { free: text(FREE, nFree), anonymous: text(ANON, nAnon) } });
  }
  function chooseSub(id) {
    if (!SUBTABS.some((t) => t.id === id)) return;
    st.sub = id;
    if (typeof history !== "undefined" && history.replaceState) history.replaceState(null, "", subtabHash(id));
    if (st.offers) paint(); else paintTabs();
    M.scrollUnder(M.$("free-nav"), M.$("free-out"));
  }

  // 0.26.1: a row's Probe this / Check puts the one Plan/Run button under the table, labelled with the offer;
  // nothing is sent until Run (or Run now with Plan first off)
  function rowAction(path, values, prefix) {
    const strip = st.box && st.box.querySelector(".free-act");
    if (!strip) return;
    M.clear(strip);
    // 0.39.0: a probe's strip has the intensity control (first the Options default)
    const ctl = path[0] === "probe" && M.intensity ? M.intensity.node(M.el, { id: "free-int", value: M.intensity.current() }) : null;
    if (ctl) strip.append(M.el("div", { class: "field" }, M.el("label", { for: "free-int", text: "--intensity N" }), ctl));
    const vals = ctl ? () => M.intensity.withLevel(values, M.intensity.read(ctl.querySelector("select"))) : () => values;
    const c = M.stepButton.plan(strip, { path, values: vals, ownIntensity: Boolean(ctl), watch: ctl ? [ctl] : [], prefix, name: prefix.replace(/:$/, "") });
    c.btn.focus();
  }

  // data over a day old (or never updated) → an inline notice asking whether to update; never automatic
  function showStale(last) {
    const box = M.$("free-stale");
    if (!box || last === undefined) return;          // an older core: no `last_update`, no notice
    M.clear(box);
    const n = M.staleNotice(M, "free", last, () => { if (st.box && st.box.isConnected) load(false); });
    if (n) box.append(n);
  }

  // 0.42.0: short lines, not one paragraph
  const FREE_INTRO = [["What is listed", "models the provider listings mark as free, as stored by `mll free update`."],
                      ["Take care", "free tiers change and may log or train on prompts: see each offer's data policy in `mll free show`."],
                      ["Opening this tab and Refresh", "read the stored rows; no request."],
                      ["Update, Probe this and Check", "plan first, then run when you press Run."]];
  M.FREE_INTRO = FREE_INTRO;

  function mount(container, ctx, sub) {
    st.ctx = ctx;
    st.box = container;
    st.sub = sub === "anonymous" ? "anonymous" : "free";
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
    st.strip = M.subTabs(el, { id: "free", label: "Free models and anonymous models", current: st.sub, onPick: chooseSub,
                               tabs: SUBTABS.map((t) => ({ id: t.id, label: t.label, controls: "free-out" })) });
    container.append(M.titleTip(el, "h3", "Free", FREE_INTRO),   // 0.24.0: inside Discover's panel; 0.37.0: two sub-tabs; 0.43.0: the "?"
      // 0.42.0: the same sticky bar as Endpoints: the sub-tabs, then the filters
      el("div", { id: "free-nav", class: "sub-nav" }, st.strip.node,
        el("div", { class: "actions" },
          el("button", { type: "button", class: "primary", text: "Refresh", onclick: () => load(false) }),
          el("label", {}, "Provider ", el("select", { id: "free-provider" })),
          el("label", {}, "Source ", el("select", { id: "free-source" })),
          el("label", {}, gone, " show gone"), el("label", {}, "Sort ", sort))),
      upd, el("p", { id: "free-msg", class: "muted" }), el("div", { id: "free-stale" }),
      el("div", { id: "free-out", role: "tabpanel", "aria-labelledby": "free-tab-" + st.sub }));     // review n3
    // C2: whether a key is set decides the Check wording (the shared /api/start reply; unknown = the keyed wording)
    const start = M.header && M.header.startShared ? M.header.startShared(M) : M.api("GET", "/api/start");
    Promise.resolve(start).then((r) => {
      const k = r && r.status === 200 && r.data && typeof r.data.key_set === "boolean" ? r.data.key_set : undefined;
      if (k !== st.keySet) { st.keySet = k; if (st.box && st.box.isConnected) paint(); }
    }).catch(() => {});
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
    // the stored rows on every visit: the last read at once, then a fresh local read (`free list`, nothing
    // sent); `free update` (requests to the listings) still only runs from Update
    return load(true).then(() => (st.box && st.box.isConnected ? load(false) : undefined));
  }

  // an Update job that ends re-reads the rows (the only automatic read: S4 allows no automatic update)
  M.onConfirmDone = function (path) {
    if (st.box && st.box.isConnected && Array.isArray(path) && path.join(" ") === "free update") load(false);
  };

  const out = { freeRows, freeFilters, probeValues, checkValues, renderFree, SORTS, COLUMNS, SUBTABS, checkControl, needsKey,
                fromOffer, fromSaved, fromAnon, rowInputs, INPUTS_UNKNOWN, renderRows, freeTabRows, anonTabRows, subtabHash, nextSubtab,
                NO_KEY_CHECK, NEEDS_KEY, NEEDS_KEY_TITLE, CHECK_NOKEY_TITLE, CHECK_ANON_TITLE,
                ANON_WHAT, NO_OFFERS, sentence, whereOf, nokeyBadge, anonKind, savedFree, anonRows, renderSaved, renderAnon };
  Object.assign(M, out);
  M.free = { mount, load };
  if (typeof module !== "undefined") module.exports = out;
})(typeof window !== "undefined" ? window : globalThis);
