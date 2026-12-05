// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.2.0: Evidence: every observation (field, value, source, method, confidence, note), paged by the server.
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};

  function renderEvidenceRows(h, rows) {
    // values are text only: an ID-shaped value is never a link
    // 0.2.4: Value and Note are free text (long cells); the note is shown whole up to MAX_TEXT, inside its scroll box
    return M.evTable(h, h("tr", {}, ["Field", "Value", "Source", "Method", "Confidence", "Note"].map((t) => h("th", { text: t }))),
      (rows || []).map((r) => h("tr", {}, h("td", {}, h("code", { text: M.show(r.field, 200) })), M.longCell(h, M.show(r.value)),
        h("td", { text: M.show(r.source, 300) }), h("td", { text: M.show(r.method, 80) }),
        h("td", {}, M.confidence(h, r.confidence)), M.longCell(h, M.show(r.note), "muted"))));
  }

  async function load(box, m) {
    let offset = 0;
    const more = M.el("button", { type: "button", text: "More" });
    const holder = M.el("div");
    async function page() {
      const r = await M.api("GET", "/api/model/" + m.model_id + "/evidence?offset=" + offset + "&limit=200");
      if (r.status !== 200) { holder.append(M.el("p", { class: "bad", text: r.data.error })); more.hidden = true; return; }
      holder.append(renderEvidenceRows(M.el, r.data.rows));
      offset += r.data.rows.length;
      more.hidden = offset >= r.data.total;
      more.textContent = "More (" + (r.data.total - offset) + " left)";
    }
    more.addEventListener("click", page);
    await page();
    box.append(holder, more);     // 0.28.1 (browser pass): after the first page, so the tab's lens shows while it reads
  }

  const out = { renderEvidenceRows };
  Object.assign(M, out);
  M.tabLoaders = Object.assign(M.tabLoaders || {}, { evidence: load });
  if (typeof module !== "undefined") module.exports = out;
})(typeof window !== "undefined" ? window : globalThis);
