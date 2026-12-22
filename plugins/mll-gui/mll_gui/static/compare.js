// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.2.0: Compare: two models' fields side by side, differences marked with a symbol and colour; file vs file
// adds `diff --json` (analysis slot); a child and its parent add the latest gate (in-process accessor); the gate
// itself (`compare`) is a request command and runs with the one Plan/Run button in place (0.26.1).
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};

  function compareFields(a, b) {
    const fa = new Map((a.fields || []).map((f) => [f.field, f.value]));
    const fb = new Map((b.fields || []).map((f) => [f.field, f.value]));
    const names = Array.from(new Set([...fa.keys(), ...fb.keys()])).sort();
    return names.map((n) => {
      const va = fa.has(n) ? fa.get(n) : null, vb = fb.has(n) ? fb.get(n) : null;
      return { field: n, a: va, b: vb, differs: JSON.stringify(va) !== JSON.stringify(vb) };
    });
  }

  function renderCompare(h, rows) {
    return M.evTable(h, h("tr", {}, h("th", { text: "" }), h("th", { text: "Field" }), h("th", { text: "A" }), h("th", { text: "B" })),
      rows.map((r) => h("tr", { class: r.differs ? "differs" : "" },
        h("td", { class: "diff-mark", text: r.differs ? "≠" : "=", title: r.differs ? "differs" : "same" }),
        h("td", {}, h("code", { text: M.show(r.field, 200) })), M.longCell(h, M.show(r.a)), M.longCell(h, M.show(r.b)))));
  }

  async function show(box, a, b, ctx) {
    const wait = M.loading(null, "the comparison", { screen: true });      // 0.28.0; 0.28.1: screen
    box.append(wait);
    let ra, rb;
    try { [ra, rb] = await Promise.all([M.api("GET", "/api/model/" + a), M.api("GET", "/api/model/" + b)]); } finally { wait.remove(); }
    for (const r of [ra, rb]) if (r.status !== 200) { box.append(M.el("p", { class: "bad", text: M.show(r.data.error) })); return; }
    const A = ra.data, B = rb.data;
    const head = (m, tag) => M.el("div", {}, M.el("strong", { text: tag + ": " }), M.monoBadge(M.el, m), " ", M.el("a", { href: M.modelHash(m.model_id, "overview"), text: m.model_id }),
                                  " ", M.el("span", M.nameProps(M.displayName(m, ""), "", 120)), " (" + M.show(m.kind, 20) + ")");
    const rows = compareFields(A, B);
    box.append(M.el("h2", { text: "Compare" }), head(A, "A"), head(B, "B"),
      M.el("p", { class: "muted", text: rows.filter((r) => r.differs).length + " of " + rows.length + " fields differ (≠)" }),
      M.sortable(renderCompare(M.el, rows), rows, [{ desc: true, title: "Sort by difference", get: (r) => (r.differs ? 1 : 0) }, (r) => r.field, (r) => M.show(r.a), (r) => M.show(r.b)]));
    const childOf = (x, y) => x.lineage && x.lineage.parent_model_id === y.model_id;
    const pair = childOf(A, B) ? [A, B] : childOf(B, A) ? [B, A] : null;
    if (pair && ctx.modify.ok) {
      const g = await M.api("GET", "/api/model/" + pair[0].model_id + "/gates");
      const gates = g.status === 200 && g.data.available ? g.data.gates.filter((x) => x.parent_model_id === pair[1].model_id) : [];
      box.append(gates.length ? M.renderGate(M.el, gates[0]) : M.el("p", { class: "muted", text: "no gate recorded for this child and parent" }));
      const gate = M.el("div", { class: "actions" });
      box.append(gate);
      M.stepButton.plan(gate, { path: ["compare"], values: () => ({ child: pair[0].model_id, parent: pair[1].model_id }),
                                prefix: "Run the gate (compare):", name: "Run the gate" });
    }
    if (A.kind === "file" && B.kind === "file") {
      box.append(M.el("div", { class: "actions" }, M.el("button", { type: "button", text: "diff --json (weights)",
        onclick: () => ctx.analysis(box, "diff", A.model_id, { other: B.model_id }) })));
    }
  }

  const out = { compareFields, renderCompare, showCompare: show };
  Object.assign(M, out);
  if (typeof module !== "undefined") module.exports = out;
})(typeof window !== "undefined" ? window : globalThis);
