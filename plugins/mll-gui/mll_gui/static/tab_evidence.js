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

  const sort = { by: null };
  const COLS = [(r) => r.field, (r) => (typeof r.value === "number" ? r.value : M.show(r.value)), (r) => r.source, (r) => r.method,
                { desc: true, get: (r) => r.confidence }, (r) => M.show(r.note)];

  async function load(box, m) {
    const rows = [];
    let total = 0, busy = false;
    const more = M.el("button", { type: "button", text: "More", onclick: () => read(() => page(200)).then(draw) });
    const holder = M.el("div"), bad = M.el("p", { class: "bad", hidden: true });
    async function page(limit) {                 // false: this read failed, or the list ended
      const r = await M.api("GET", "/api/model/" + m.model_id + "/evidence?offset=" + rows.length + "&limit=" + limit);
      bad.hidden = r.status === 200;
      if (r.status !== 200) { bad.textContent = M.show(r.data && r.data.error); return false; }
      rows.push(...r.data.rows);
      total = r.data.total;
      return r.data.rows.length > 0;
    }
    async function read(what) {                  // one read at a time: two would fetch the same page twice
      if (busy) return false;
      busy = true;
      try { return await what(); } finally { busy = false; }
    }
    async function rest() { while (rows.length < total) if (!(await page(500))) return false; return true; }
    // a sort is over every item, so a header press reads the pages that are not here yet
    async function before(next) {
      if (rows.length >= total) return true;
      if (busy) return false;
      const key = (next || sort.by).key, all = await read(rest);
      if (!holder.isConnected) return false;     // left meanwhile: another model's Evidence keeps its own sort
      if (all) sort.by = next;
      draw();
      M.focusSort(holder, key);
      return false;
    }
    function draw() {
      M.clear(holder).append(M.sortable(renderEvidenceRows(M.el, rows), rows, COLS, { state: sort, before }));
      more.hidden = rows.length >= total;
      more.textContent = "More (" + (total - rows.length) + " left)";
    }
    const some = await page(200);
    if (some && sort.by) await rest();     // the sort chosen on another model's Evidence holds here too
    if (bad.hidden || rows.length) draw(); else more.hidden = true;
    box.append(holder, bad, more);     // 0.28.1 (browser pass): after the first page, so the tab's lens shows while it reads
  }

  const out = { renderEvidenceRows };
  Object.assign(M, out);
  M.tabLoaders = Object.assign(M.tabLoaders || {}, { evidence: load });
  if (typeof module !== "undefined") module.exports = out;
})(typeof window !== "undefined" ? window : globalThis);
