// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.24.0 (plan; was special.js, mll-gui 0.10.0): the "Discover" view
// (#/discover[/<tab>]): a heading, a tab strip of three tabs (Endpoints and hosts, Free models, Watchlist) and one panel.
// Each tab mounts its view unchanged (endpoints.js, free.js, watchlist.js). The strip is a WAI-ARIA tablist: ←/→ wrap,
// Home/End jump (focus only), a click, Enter or Space sets the hash (the router re-mounts). Old #/endpoints, #/free and
// #/special/<tab> links are redirected by the router; this view never redirects. Every element through `el` and textContent.
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};
  // 0.38.0 (core): a fourth tab, Unreadable models; shorter labels (routes and ids unchanged)
  const TABS = [{ id: "endpoints", label: "Endpoints" }, { id: "free", label: "Free" }, { id: "watchlist", label: "Watchlist" },
                { id: "opaque", label: "Unreadable models" }];

  function discoverHash(tab) { return "#/discover/" + (TABS.some((t) => t.id === tab) ? tab : "endpoints"); }

  // the tab a key moves focus to within the strip, or null (DOM-free)
  function discoverNextTab(ids, current, key) {
    const i = ids.indexOf(current);
    if (i < 0 || !ids.length) return null;
    if (key === "ArrowRight") return ids[(i + 1) % ids.length];
    if (key === "ArrowLeft") return ids[(i - 1 + ids.length) % ids.length];
    if (key === "Home") return ids[0];
    if (key === "End") return ids[ids.length - 1];
    return null;
  }

  // ---------------------------------------------------------------- the view (browser only)
  function mount(container, ctx, tab, sub) {
    const el = M.el;
    const cur = TABS.some((t) => t.id === tab) ? tab : "endpoints";
    const ids = TABS.map((t) => t.id);
    const strip = el("div", { class: "console-tabs discover-tabs", role: "tablist", "aria-label": "Discover views" });
    for (const t of TABS) {
      strip.append(el("button", { type: "button", role: "tab", id: "discover-tab-" + t.id, "data-id": t.id,
                                  "aria-selected": t.id === cur ? "true" : "false", "aria-controls": "discover-panel",
                                  tabindex: t.id === cur ? "0" : "-1", text: t.label,
                                  onclick: () => { location.hash = discoverHash(t.id); } }));
    }
    strip.addEventListener("keydown", (ev) => {
      const from = ev.target && ev.target.getAttribute ? ev.target.getAttribute("data-id") : null;
      const next = discoverNextTab(ids, from, ev.key);
      if (!next) return;
      ev.preventDefault();
      const b = M.$("discover-tab-" + next);
      if (b) b.focus();
    });
    const panel = el("div", { id: "discover-panel", role: "tabpanel", "aria-labelledby": "discover-tab-" + cur });
    container.append(el("h2", { text: "Discover" }), strip, panel);
    if (cur === "watchlist") return M.watchlist.mount(panel, ctx);
    if (cur === "free") return M.free.mount(panel, ctx, sub);
    if (cur === "opaque") return M.opaqueView.mount(panel, ctx);
    return M.endpointsView.mount(panel, ctx, sub);
  }

  const out = { discoverHash, discoverNextTab };
  Object.assign(M, out);
  M.discover = { mount, TABS };
  if (typeof module !== "undefined") module.exports = { ...out, TABS };
})(typeof window !== "undefined" ? window : globalThis);
