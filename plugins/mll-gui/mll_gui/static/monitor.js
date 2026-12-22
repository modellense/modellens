// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.29.0 (plan): the "Monitor" view (#/monitor[/<tab>]): a heading,
// a tab strip of two tabs (Proxy, Drift & triage) and one panel. Proxy mounts proxy.js's view nested (its heading an h3); when
// mll-proxy is not loaded that view says why, as before. Drift & triage: a sweep box (`drift --all` or `--provider NAME`
// through the one Plan/Run button, plan → Run, never a bare send) and the triage table (`mll triage --json` in the analysis
// slot, local, stamped with the catalogue version; read on open and by Refresh, long-polled with wait=25, never a timer).
// The strip copies discover.js's tablist: ←/→ wrap, Home/End move focus, a click, Enter or Space sets the hash (the router
// re-mounts). Triage rows are evidence, not a verdict. Every element through `el`/`h` and textContent.
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};
  const TABS = [{ id: "proxy", label: "Proxy" }, { id: "drift", label: "Drift & triage" }];
  const SWEEP_NOTE = "A keyed sweep over more than one host is refused before any plan: pick a provider, or use Commands → drift.";
  const SWEEP_INTRO = [["What it does", "re-measures the stored endpoint profiles (`mll drift --all`, or one provider's)."],
                       ["Plan and Run", "Plan shows what would be sent; Run sends it."],
                       ["Parallel, repeat and prune", "Commands → drift."]];
  const TRIAGE_INTRO = [["What is listed", "endpoint profiles ranked by where to look first: tier 1 exposures, tier 2 measured contradictions, tier 3 claims."],
                        ["Within a tier", "by confidence, then date."],
                        ["Source", "the stored profiles (`mll triage`, no request). Evidence, not a verdict."]];
  M.SWEEP_INTRO = SWEEP_INTRO; M.TRIAGE_INTRO = TRIAGE_INTRO;
  const DROPPED_NOTE = "a listed provider name looked like a secret: use the terminal for that one";

  function str(v) { return typeof v === "string" ? v : ""; }
  function list(v) { return Array.isArray(v) ? v : []; }

  // the tab a key moves focus to within the strip, or null (DOM-free)
  function monitorNextTab(ids, current, key) {
    const i = ids.indexOf(current);
    if (i < 0 || !ids.length) return null;
    if (key === "ArrowRight") return ids[(i + 1) % ids.length];
    if (key === "ArrowLeft") return ids[(i - 1 + ids.length) % ids.length];
    if (key === "Home") return ids[0];
    if (key === "End") return ids[ids.length - 1];
    return null;
  }

  // the tab a bare #/monitor shows: Proxy when mll-proxy's commands are in the tree, else (also on a failed tree read) Drift
  function monitorDefault(loaded) { return loaded === true ? "proxy" : "drift"; }

  // the sweep's values: blank = every endpoint profile (`--all`), else one provider; never both
  function sweepValues(provider) {
    const p = typeof provider === "string" ? provider.trim() : "";
    return p ? { provider: p } : { all_profiles: true };
  }

  // the name a row shows: the catalogue row's display name (name, hint, label), else the triage name, else the id
  function shownName(r, rowOf) {
    const cm = typeof rowOf === "function" ? rowOf(r.id) : null;
    return M.displayName(Object.assign({}, cm || {}, str(r.name).trim() ? { name: r.name } : {}), r.id);
  }

  // the rows shown: well-formed rows (object with a string id), `why` as a list, ordered by rank, filtered by a substring
  // of the shown name, the id or a why line (case-insensitive)
  // a row: an object whose id is a model ID (summary, rows and table use this one test)
  function isRow(r) { return Boolean(r) && typeof r === "object" && M.isModelId(r.id); }
  function triageRows(doc, filter, rowOf) {
    const q = typeof filter === "string" ? filter.trim().toLowerCase() : "";
    const rank = (r) => (typeof r.rank === "number" && isFinite(r.rank) ? r.rank : Infinity);
    return list(doc && doc.rows).filter(isRow)
      .map((r) => Object.assign({}, r, { why: list(r.why).filter((w) => typeof w === "string") }))
      .sort((a, b) => rank(a) - rank(b))
      .filter((r) => !q || [shownName(r, rowOf).text, r.id, ...r.why].some((s) => String(s).toLowerCase().includes(q)));
  }

  // a 429 because this very triage is running needs no note (its result follows); another kind does
  function triageBusyNote(busy) {
    return busy === "triage" ? "" : "waiting: " + M.show(busy, 200) + " is running; showing the stored list (Refresh again later)";
  }

  function count(v) { return typeof v === "number" && isFinite(v) ? v : 0; }
  function triageSummary(doc) {
    const d = doc && typeof doc === "object" ? doc : {};
    return count(d.profiles) + " endpoint profiles; " + list(d.rows).filter(isRow).length +
      " ranked; " + count(d.unlisted) + " with nothing to rank (evidence, not a verdict)";
  }

  // the empty state, or "" when there are rows
  function triageEmpty(doc) {
    const d = doc && typeof doc === "object" ? doc : {};
    if (triageRows(d, "").length) return "";
    if (!count(d.profiles)) return "no endpoint profiles yet: probe one with + New analysis";
    return "no profile matches a triage rule (evidence, not a verdict)";
  }

  // review M3: every page of a list served as {list, total} (pages of ≤ 1000 until total); a failed page ends the read
  async function triageFetchAll(api, name) {
    const items = [];
    for (;;) {
      const offset = items.length;
      const r = await api("GET", "/api/analysis/triage?list=" + name + "&limit=1000&offset=" + offset);
      if (!r || r.status !== 200 || !r.data || !r.data.page) return items;
      const got = list(r.data.page.items);
      items.push(...got);
      if (!got.length || items.length >= r.data.page.total) return items;
    }
  }

  // the document with every row: inline rows as they are, a paged list read whole
  async function triageDocument(api, summary) {
    const sum = summary && typeof summary === "object" ? summary : {};
    const rows = Array.isArray(sum.rows) ? sum.rows : (sum.rows && sum.rows.list ? await triageFetchAll(api, "rows") : []);
    return Object.assign({}, sum, { rows });
  }

  // review m2: the long poll on the slot, ended when the view is gone (alive() false: a remount or a disconnected panel);
  // onRunning() is called once while it runs. Returns the last reply, or null when the view went away.
  async function pollTriage(api, alive, onRunning) {
    let drawn = false;
    for (;;) {
      if (!alive()) return null;
      const g = await api("GET", "/api/analysis/triage?wait=25");
      if (!g || g.status !== 200 || !g.data || g.data.state !== "running") return g;
      if (!drawn) { drawn = true; onRunning(); }
    }
  }

  function renderTriage(h, rows, rowOf) {
    const head = ["Rank", "Tier", "Model", "Why", "Confidence", "Date"];
    return M.evTable(h, h("tr", {}, head.map((t) => h("th", { text: t }))),
      list(rows).filter(isRow).map((r) => {
        const dn = shownName(r, rowOf);
        return h("tr", {},
          h("td", { text: M.show(r.rank, 10) }),
          h("td", { text: M.show(r.tier, 10) }),
          h("td", {}, h("a", Object.assign({ href: M.modelHash(r.id, "history") }, M.nameProps(dn, "", 300)))),
          h("td", { class: "long" }, h("div", { class: "cell" }, list(r.why).map((w) => h("div", { text: M.show(w, 600) })))),
          h("td", {}, M.confidence(h, r.confidence)),
          h("td", { text: M.show(str(r.date).slice(0, 10) || "-", 20) }));
      }));
  }

  // what each header sorts by (sorttable.js), in the table's order
  function triageSort(rowOf) {
    return [(r) => r.rank, (r) => r.tier, (r) => M.nameText(shownName(r, rowOf), 300), (r) => r.why[0],
            { desc: true, get: (r) => r.confidence }, { desc: true, get: (r) => str(r.date).slice(0, 10) }];
  }

  function renderTriageRules(h, rules) {
    const rs = list(rules).filter((r) => r && typeof r === "object");
    return h("div", { class: "wl-rules" },
      h("p", { class: "muted small", text: "The first tier whose rule matches ranks a profile; within a tier: confidence, then " +
                                           "date, then ID (evidence, not a verdict)." }),
      M.evTable(h, h("tr", {}, ["Tier", "Kind", "Rule"].map((t) => h("th", { text: t }))),
        rs.map((r) => h("tr", {}, h("td", { text: M.show(r.tier, 10) }), h("td", { text: M.show(r.kind, 60) }),
                                  h("td", { text: M.show(r.rule, 600) })))));
  }

  // ---------------------------------------------------------------- the Drift & triage tab (browser only)
  const st = { doc: null, note: "", filter: "", sort: { by: null }, gen: 0, ctx: null };

  function paint(out) {
    if (!out || !st.doc) return;
    const rowOf = st.ctx && st.ctx.row;
    const rows = triageRows(st.doc, st.filter, rowOf);
    M.clear(out).append(M.el("p", { class: "muted", text: triageSummary(st.doc) +
      (st.filter.trim() ? " · " + rows.length + " shown by the filter" : "") }));
    const empty = triageEmpty(st.doc);
    if (empty) out.append(M.el("p", { class: "muted", text: empty }));
    else out.append(M.sortable(renderTriage(M.el, rows, rowOf), rows, triageSort(rowOf), { state: st.sort }));
    out.append(M.el("details", { class: "wl-details" }, M.el("summary", { text: "Rules" }), renderTriageRules(M.el, st.doc.rules)));
  }

  function unwait(out) {
    if (!out || !out.querySelector(".lens-load")) return;
    if (st.doc) paint(out); else out.querySelectorAll(".lens-load").forEach((x) => x.remove());
  }

  // refresh false: the cached document while no profile changed (the catalogue stamp), else a run; true: a run
  async function load(refresh, gen, msg, out) {
    try { return await loadOnce(refresh, gen, msg, out); } finally { unwait(out); }
  }
  async function loadOnce(refresh, gen, msg, out) {
    const alive = () => gen === st.gen && out.isConnected;
    const s = await M.api("POST", "/api/analysis", { kind: "triage", refresh: Boolean(refresh) });
    if (!alive()) return;
    if (s.status === 429) st.note = triageBusyNote(s.data && s.data.busy);
    else if (s.status !== 200) { msg.textContent = M.show(s.data.error); return; }
    else st.note = "";
    const g = await pollTriage(M.api, alive, () => {
      if (!out.querySelector(".lens-load")) M.loading(out, "the triage", { screen: true, label: "triage: running…" });
    });
    if (!g || !alive()) return;
    if (g.status !== 200) { msg.textContent = M.show(g.data.error); return; }
    const d = g.data;
    if (d.state === "none") { msg.textContent = st.note || "Press Refresh to rank the stored endpoint profiles (no request is sent)."; return; }
    if (d.state === "error") { msg.textContent = "triage failed: " + M.show(d.error); return; }
    const doc = await triageDocument(M.api, d.summary);
    if (!alive()) return;
    st.doc = doc;
    msg.textContent = (st.note ? st.note + " · " : "") + "as of " + M.show(d.as_of, 40) + " · " + M.show(d.cmdline, 200) +
      (d.state === "stale" ? " · a profile changed since: Refresh" : "");
    paint(out);
  }

  async function fillProviders(sel, hint) {
    const l = await M.api("GET", "/api/reads/lists");
    const data = l.status === 200 && l.data && typeof l.data === "object" ? l.data : {};
    const keep = sel.value;
    M.clear(sel).append(M.el("option", { value: "", text: "all endpoint profiles" }));
    for (const v of list(data.providers).filter((x) => typeof x === "string")) sel.append(M.el("option", { value: v, text: M.show(v, 80) }));
    sel.value = list(data.providers).includes(keep) ? keep : "";
    hint.textContent = list(data.dropped).includes("providers") ? DROPPED_NOTE : "";
  }

  function mountDrift(panel, ctx) {
    const el = M.el;
    st.ctx = ctx;
    const gen = ++st.gen;
    const sel = el("select", { id: "mon-provider", "aria-label": "provider" });
    sel.append(el("option", { value: "", text: "all endpoint profiles" }));
    const hint = el("span", { class: "muted small" });
    const msg = el("p", { id: "mon-msg", class: "muted" });
    const out = el("div", { id: "mon-out" });
    const sweep = el("div", { class: "actions" }, el("label", {}, "Provider ", sel), hint);
    const filter = el("input", { type: "search", id: "mon-filter", "aria-label": "filter triage rows", placeholder: "filter: name, id or why" });
    filter.value = st.filter;
    filter.addEventListener("input", () => { st.filter = filter.value; paint(out); });
    panel.append(
      M.titleTip(el, "h3", "Drift sweep", SWEEP_INTRO),
      sweep, el("p", { class: "muted small", text: SWEEP_NOTE }),
      M.titleTip(el, "h3", "Triage", TRIAGE_INTRO),
      el("div", { class: "actions" },
        el("button", { type: "button", class: "primary", text: "Refresh", onclick: () => load(true, gen, msg, out) }),
        el("label", {}, "Filter ", filter)),
      msg, out);
    // review m4, m5: the select drops a waiting token; a finished sweep re-reads the triage (the stamp decides)
    M.stepButton.plan(sweep, { path: ["drift"], values: () => sweepValues(sel.value), prefix: "Drift sweep:", name: "Drift sweep",
                               watch: [sel], onDone: () => { if (gen === st.gen && out.isConnected) load(false, gen, msg, out); } });
    fillProviders(sel, hint);
    if (st.doc) paint(out);
    else M.loading(out, "the triage", { screen: true });
    return load(false, gen, msg, out);
  }

  // ---------------------------------------------------------------- the view (browser only)
  function mount(container, ctx, tab) {
    const el = M.el;
    const loaded = Boolean(M.proxyView && M.advanced && M.proxyView.proxyLoaded(M.advanced.tree()));
    const cur = TABS.some((t) => t.id === tab) ? tab : monitorDefault(loaded);
    const ids = TABS.map((t) => t.id);
    const strip = el("div", { class: "console-tabs discover-tabs", role: "tablist", "aria-label": "Monitor views" });
    for (const t of TABS) {
      strip.append(el("button", { type: "button", role: "tab", id: "monitor-tab-" + t.id, "data-id": t.id,
                                  "aria-selected": t.id === cur ? "true" : "false", "aria-controls": "monitor-panel",
                                  tabindex: t.id === cur ? "0" : "-1", text: t.label,
                                  onclick: () => { location.hash = M.monitorHash(t.id); } }));
    }
    strip.addEventListener("keydown", (ev) => {
      const from = ev.target && ev.target.getAttribute ? ev.target.getAttribute("data-id") : null;
      const next = monitorNextTab(ids, from, ev.key);
      if (!next) return;
      ev.preventDefault();
      const b = M.$("monitor-tab-" + next);
      if (b) b.focus();
    });
    const panel = el("div", { id: "monitor-panel", role: "tabpanel", "aria-labelledby": "monitor-tab-" + cur });
    container.append(el("h2", { text: "Monitor" }), strip, panel);
    if (cur === "proxy") { st.gen++; return M.proxyView.mount(panel, { nested: true }); }
    return mountDrift(panel, ctx);
  }

  const out = { monitorNextTab, monitorDefault, sweepValues, triageRows, triageSummary, triageBusyNote, triageEmpty, triageFetchAll, triageDocument,
                pollTriage, renderTriage, triageSort, renderTriageRules, SWEEP_NOTE };
  Object.assign(M, out);
  M.monitor = { mount, TABS };
  if (typeof module !== "undefined") module.exports = { ...out, TABS };
})(typeof window !== "undefined" ? window : globalThis);
