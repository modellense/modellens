// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.2.0: History & drift (endpoints): the stored runs as a timeline, the fields changed between two runs,
// `drift --history` through the analysis slot, and Run drift with the one Plan/Run button in place (0.26.1).
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};

  function renderHistory(h, points, changes) {
    const tl = h("div", { class: "timeline" }, (points || []).map((p, i) => h("div", { class: "pt" },
      h("span", { class: "dot", text: String(i + 1) }), h("span", { text: M.show(p.ts, 40) }),
      h("span", { class: "muted", text: (p.fields || 0) + " fields · round " + (p.rounds || 0) }))));
    const tb = changes ? M.evTable(h, h("tr", {}, h("th", { text: "Field" }), h("th", { text: "Earlier" }), h("th", { text: "Later" })),
      changes.map((c) => h("tr", {}, h("td", {}, h("span", { class: "diff-mark", text: "≠ " }), h("code", { text: M.show(c.field, 200) })),
        M.longCell(h, M.show(c.a)), M.longCell(h, M.show(c.b))))) : null;
    return h("div", {}, tl, changes && !changes.length ? h("p", { class: "muted", text: "no field changed" }) : null, tb);
  }

  async function load(box, m, ctx) {
    const r = await M.api("GET", "/api/model/" + m.model_id + "/history");
    if (r.status !== 200) { box.append(M.el("p", { class: "bad", text: r.data.error })); return; }
    const pts = r.data.points;
    const holder = M.el("div");
    box.append(renderHistory(M.el, pts, null));
    if (pts.length >= 2) {
      const sel = (id, def) => {
        const s = M.el("select", { id, "aria-label": id === "ha" ? "earlier run" : "later run" });
        pts.forEach((p, i) => s.append(M.el("option", { value: p.ts, text: (i + 1) + ": " + M.show(p.ts, 40), selected: i === def })));
        return s;
      };
      const a = sel("ha", pts.length - 2), b = sel("hb", pts.length - 1);
      const go = async () => {
        const c = await M.api("GET", "/api/model/" + m.model_id + "/history?a=" + encodeURIComponent(a.value) + "&b=" + encodeURIComponent(b.value));
        M.clear(holder).append(c.status === 200 ? renderHistory(M.el, [], c.data.changes) : M.el("p", { class: "bad", text: c.data.error }));
      };
      box.append(M.el("div", { class: "actions" }, M.el("label", { for: "ha", text: "Compare run" }), a,
                      M.el("label", { for: "hb", text: "with" }), b, M.el("button", { type: "button", text: "Show changes", onclick: go })), holder);
      go();
    }
    const acts = M.el("div", { class: "actions" },
      M.el("button", { type: "button", text: "drift --history (no requests)", onclick: () => ctx.analysis(box, "drift-history", m.model_id) }));
    box.append(acts);
    // 0.26.1: Run drift in place: Plan → Show plan → Run (the plan and the job in the console); the timeline is
    // read again when the run ends
    M.stepButton.plan(acts, { path: ["drift"], values: () => ({ pid: m.model_id }), prefix: "Run drift:", name: "Run drift",
                              onDone: () => { if (box.isConnected && ctx.reloadModel) ctx.reloadModel(); } });
  }

  const out = { renderHistory };
  Object.assign(M, out);
  M.tabLoaders = Object.assign(M.tabLoaders || {}, { history: load });
  if (typeof module !== "undefined") module.exports = out;
})(typeof window !== "undefined" ? window : globalThis);
