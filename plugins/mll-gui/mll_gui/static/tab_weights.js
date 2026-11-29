// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.2.0: Weights (file models): `inspect --json` through the analysis slot; tensors in server pages with a
// fixed set of sort keys; diff with the parent. Results say "as of <time>" with Re-run (files may change on disk).
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};
  const COLS = ["name", "dtype", "numel", "layer", "fro_norm", "abs_max", "spectral_norm", "stable_rank"];

  function cell(v) { return typeof v === "number" ? (Number.isInteger(v) ? String(v) : v.toPrecision(4)) : M.show(v, 200); }

  function renderTensorRows(h, items) {
    return h("table", {}, h("tr", {}, COLS.map((c) => h("th", { text: c, "data-id": c }))),
      (items || []).map((t) => h("tr", {}, COLS.map((c) => h("td", { text: cell(t[c]) })))));
  }

  async function load(box, m, ctx) {
    const lin = m.lineage || {};
    box.append(M.el("div", { class: "actions" },
      M.el("button", { type: "button", class: "primary", text: "Inspect", onclick: () => ctx.analysis(box, "inspect", m.model_id) }),
      M.el("label", {}, M.el("input", { type: "checkbox", id: "no-spectral" }), " --no-spectral"),
      lin.parent_model_id && !lin.parent_missing ? M.el("button", { type: "button", text: "Diff with parent",
        onclick: () => ctx.analysis(box, "diff-parent", m.model_id) }) : null));
    ctx.analysis(box, "inspect", m.model_id, { peek: true });
  }

  const out = { renderTensorRows, TENSOR_COLS: COLS };
  Object.assign(M, out);
  M.tabLoaders = Object.assign(M.tabLoaders || {}, { weights: load });
  if (typeof module !== "undefined") module.exports = out;
})(typeof window !== "undefined" ? window : globalThis);
