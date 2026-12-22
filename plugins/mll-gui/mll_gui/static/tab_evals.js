// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.2.0: Evaluations: stored runs; samples of one run in server pages.
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};

  const sort = { by: null };
  function metricsText(e) {
    return Object.entries(e.metrics || {}).map(([k, v]) => M.show(k, 60) + " " + (typeof v === "number" ? M.pct(v) : M.show(v, 60))).join(" · ").slice(0, 1000);
  }

  function renderEvals(h, evals) {
    return h("table", {}, h("tr", {}, ["Evaluation", "Suite", "Metrics", "When"].map((t) => h("th", { text: t }))),
      (evals || []).map((e) => h("tr", { class: "clickable", "data-id": M.isModelId(e.eval_id) ? e.eval_id : "" },
        h("td", {}, h("code", { text: M.show(e.eval_id, 40) })), h("td", { text: M.show(e.suite, 200) }),
        h("td", { text: metricsText(e) }),
        h("td", { text: M.show(e.created_at, 40) }))));
  }

  async function load(box, m) {
    const r = await M.api("GET", "/api/model/" + m.model_id + "/evals");
    if (r.status !== 200) { box.append(M.el("p", { class: "bad", text: r.data.error })); return; }
    if (!r.data.evals.length) { box.append(M.el("p", { class: "muted", text: "no evaluations stored (Evaluate in the map's side panel or right-click menu)" })); return; }
    const t = M.sortable(renderEvals(M.el, r.data.evals), r.data.evals,
      [(e) => e.eval_id, (e) => e.suite, (e) => metricsText(e), { desc: true, get: (e) => e.created_at }], { state: sort });
    const holder = M.el("div");
    t.addEventListener("click", async (ev) => {
      const tr = ev.target.closest("tr");
      const id = tr && tr.getAttribute("data-id");
      if (!M.isModelId(id)) return;
      const s = await M.api("GET", "/api/evals/" + id + "?offset=0&limit=200");
      M.clear(holder);
      if (s.status !== 200) { holder.append(M.el("p", { class: "bad", text: s.data.error })); return; }
      holder.append(M.el("h3", { text: "Samples of " + id + " (" + s.data.samples.length + " of " + s.data.samples_total + ")" }),
        M.el("pre", { text: M.show(s.data.samples.map((x) => JSON.stringify(x)).join("\n"), 20000) }));
    });
    box.append(t, holder);
  }

  const out = { renderEvals };
  Object.assign(M, out);
  M.tabLoaders = Object.assign(M.tabLoaders || {}, { evals: load });
  if (typeof module !== "undefined") module.exports = out;
})(typeof window !== "undefined" ? window : globalThis);
