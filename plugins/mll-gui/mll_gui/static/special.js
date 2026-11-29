// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.10.0 (plan v0.37.0 G1, G2): the "Special" view (#/special): a heading, a tab strip of two tabs (Free models,
// Watchlist) and one panel. The Free tab mounts free.js's view unchanged; the Watchlist tab mounts watchlist.js. The
// strip is a WAI-ARIA tablist: ←/→ wrap, Home/End jump (focus only), a click, Enter or Space sets the hash (the router
// re-mounts). #/free is answered by workspace.route with location.replace to #/special/free; this view never redirects.
// Every element through `el` and textContent.
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};
  const TABS = [{ id: "catalogue", label: "In catalogue" }, { id: "free", label: "Free models" }, { id: "watchlist", label: "Watchlist" }];

  function specialHash(tab) { return "#/special/" + (TABS.some((t) => t.id === tab) ? tab : "catalogue"); }

  // the tab a key moves focus to within the strip, or null (DOM-free)
  function specialNextTab(ids, current, key) {
    const i = ids.indexOf(current);
    if (i < 0 || !ids.length) return null;
    if (key === "ArrowRight") return ids[(i + 1) % ids.length];
    if (key === "ArrowLeft") return ids[(i - 1 + ids.length) % ids.length];
    if (key === "Home") return ids[0];
    if (key === "End") return ids[ids.length - 1];
    return null;
  }

  // ---------------------------------------------------------------- the view (browser only)
  function mount(container, ctx, tab) {
    const el = M.el;
    const cur = TABS.some((t) => t.id === tab) ? tab : "catalogue";
    const ids = TABS.map((t) => t.id);
    const strip = el("div", { class: "console-tabs special-tabs", role: "tablist", "aria-label": "Special views" });
    for (const t of TABS) {
      strip.append(el("button", { type: "button", role: "tab", id: "special-tab-" + t.id, "data-id": t.id,
                                  "aria-selected": t.id === cur ? "true" : "false", "aria-controls": "special-panel",
                                  tabindex: t.id === cur ? "0" : "-1", text: t.label,
                                  onclick: () => { location.hash = specialHash(t.id); } }));
    }
    strip.addEventListener("keydown", (ev) => {
      const from = ev.target && ev.target.getAttribute ? ev.target.getAttribute("data-id") : null;
      const next = specialNextTab(ids, from, ev.key);
      if (!next) return;
      ev.preventDefault();
      const b = M.$("special-tab-" + next);
      if (b) b.focus();
    });
    const panel = el("div", { id: "special-panel", role: "tabpanel", "aria-labelledby": "special-tab-" + cur });
    container.append(el("h2", { text: "Special" }), strip, panel);
    return cur === "watchlist" ? M.watchlist.mount(panel, ctx) : cur === "free" ? M.free.mount(panel, ctx) : M.specialcat.mount(panel, ctx);
  }

  const out = { specialHash, specialNextTab };
  Object.assign(M, out);
  M.special = { mount, TABS };
  if (typeof module !== "undefined") module.exports = { ...out, TABS };
})(typeof window !== "undefined" ? window : globalThis);
