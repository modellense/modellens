// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.38.0 (core): Discover → Unreadable models (#/discover/opaque). One table of the model files
// whose format mll cannot read (opaque profiles from `mll scan`): name, format label, entropy class, size, SHA-256,
// folder and the shared On the map link. Opening the tab runs nothing: rows come from GET /api/reads/opaque (in process,
// stored values only). Every element through `el` and textContent; the pure helpers are DOM-free and tested in node.
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};
  const EMPTY = "No unreadable model files stored. Scan a folder: New analysis → Local.";
  const NEEDS_CORE = "This view needs modellens 0.58.0 or later.";
  const INTRO = [["What is listed", "model files whose format mll cannot read: the file itself (size, SHA-256, a format label from its first "
    + "bytes, and whether those bytes look encrypted or compressed)."], ["", "Nothing is decrypted or run."]];
  M.OPAQUE_INTRO = INTRO;
  const ENTROPY_TEXT = { high: "high: encrypted or compressed", "not high": "normal", unknown: "unknown (file too small)" };

  function str(v) { return typeof v === "string" ? v : (v === null || v === undefined ? "" : String(v)); }
  function sizeText(n) {
    if (typeof n !== "number" || !isFinite(n) || n < 0) return "-";
    for (const [u, d] of [["GiB", 1024 ** 3], ["MiB", 1024 ** 2], ["KiB", 1024]]) if (n >= d) return (n / d).toFixed(1) + " " + u;
    return n + " B";
  }
  function shortHash(h) { return /^[0-9a-f]{64}$/.test(str(h)) ? h.slice(0, 4) + "…" + h.slice(-4) : "-"; }
  function entropyText(e) { return ENTROPY_TEXT[str(e)] || "-"; }
  // 0.46.0 (core): a v3 container's section rows, DOM-free; [] when there is no readable container
  const CLASS_TEXT = { "high-entropy": "high entropy (encrypted or compressed)", "low-entropy": "low entropy",
                       text: "text", unknown: "entropy unknown (section too small)" };
  function classText(c) { return CLASS_TEXT[str(c)] || "-"; }
  function containerSections(container) {
    const secs = container && Array.isArray(container.sections) ? container.sections : [];
    return secs.slice(0, 256).map((s) => ({ name: str(s && s.name) || "(unnamed)",
      size: typeof (s && s.size) === "number" ? s.size : null, cls: str(s && s.class) }));
  }

  // the rows of a reply, cleaned (DOM-free): only rows with a model ID and a location
  function opaqueRows(doc) {
    const rows = doc && Array.isArray(doc.rows) ? doc.rows : [];
    return rows.filter((r) => r && M.isModelId(r.id) && str(r.location))
      .map((r) => ({ id: r.id, name: str(r.name) || str(r.location).split("/").pop(), fromManifest: r.name_from_manifest === true,
                     format: str(r.format), entropy: str(r.entropy), size: typeof r.size_bytes === "number" ? r.size_bytes : null,
                     sha256: /^[0-9a-f]{64}$/.test(str(r.sha256)) ? r.sha256 : null, location: str(r.location), folder: str(r.folder),
                     container: r.container && typeof r.container === "object" ? r.container : null }));
  }
  // a filter over name, format, folder and hash (case-insensitive substring); blank = every row
  function opaqueFilter(rows, q) {
    const t = str(q).trim().toLowerCase();
    if (!t) return rows.slice();
    return rows.filter((r) => [r.name, r.format, r.folder, r.sha256 || ""].some((v) => v.toLowerCase().includes(t)));
  }
  // groups by folder, folders sorted, rows by name inside (DOM-free)
  function opaqueGroups(rows) {
    const by = new Map();
    for (const r of rows) { if (!by.has(r.folder)) by.set(r.folder, []); by.get(r.folder).push(r); }
    return Array.from(by.keys()).sort().map((f) => ({ folder: f, rows: by.get(f).slice().sort((a, b) => a.name.localeCompare(b.name) || a.id.localeCompare(b.id)) }));
  }
  function opaqueCounts(rows) {
    const folders = new Set(rows.map((r) => r.folder)).size, high = rows.filter((r) => r.entropy === "high").length;
    return rows.length + (rows.length === 1 ? " unreadable file" : " unreadable files") + " in " + folders
      + (folders === 1 ? " folder" : " folders") + " · " + high + " high entropy";
  }

  // the facts line of one opaque profile from its /api/model fields (Overview, Map Info); null when not opaque
  function opaqueFacts(fields) {
    const f = {};
    for (const x of Array.isArray(fields) ? fields : []) if (x && typeof x.field === "string") f[x.field] = x.value;
    if (!f["file.opaque"]) return null;
    const parts = [typeof f["file.size_bytes"] === "number" ? sizeText(f["file.size_bytes"]) : "size unknown",
                   /^[0-9a-f]{64}$/.test(str(f["file.sha256"])) ? "sha256 " + shortHash(f["file.sha256"]) : "not hashed (too large)"];
    if (str(f["architecture.format"])) parts.push(M.show(str(f["architecture.format"]), 80));
    if (str(f["file.entropy"])) parts.push("entropy " + entropyText(f["file.entropy"]));
    const container = f["file.container"] && typeof f["file.container"] === "object" ? f["file.container"] : null;
    const sections = containerSections(container);          // 0.46.0: the v3 container section list
    if (sections.length) parts.push(str(container.shape || "container") + " container, "
      + sections.length + (sections.length === 1 ? " section" : " sections"));
    return { text: parts.join(" · "), sha256: /^[0-9a-f]{64}$/.test(str(f["file.sha256"])) ? f["file.sha256"] : null, sections };
  }

  // ---------------------------------------------------------------- the view (browser only)
  const st = { doc: null, q: "", sort: { by: null } };       // one sort for every folder's table
  const ENTROPY_RANK = { high: 2, "not high": 1, unknown: 0 };
  const SORT_COLS = [(r) => r.name, (r) => r.format, { desc: true, get: (r) => ENTROPY_RANK[r.entropy] }, { desc: true, get: (r) => r.size },
                     (r) => r.sha256, null];
  function copy(t) { if (root.navigator && root.navigator.clipboard) root.navigator.clipboard.writeText(String(t)); }

  function renderOpaque(out, doc, q, home) {
    const el = M.el;
    M.clear(out);
    if (doc && doc.available === false) { out.append(el("p", { class: "muted", text: NEEDS_CORE })); return; }
    const all = opaqueRows(doc);
    if (!all.length) { out.append(el("p", { class: "muted", text: EMPTY })); return; }
    const rows = opaqueFilter(all, q);
    out.append(el("p", { id: "op-count", class: "muted", text: opaqueCounts(rows) + (rows.length < all.length ? " (of " + all.length + ")" : "") }));
    const tables = [];
    for (const g of opaqueGroups(rows)) {
      const body = el("tbody");
      for (const r of g.rows) {
        body.append(el("tr", {},
          el("td", { title: r.fromManifest ? "from model_meta.json" : "the file name" }, r.name),
          el("td", {}, r.format || "-"),
          el("td", { class: r.entropy === "high" ? "op-high" : "" }, entropyText(r.entropy)),
          el("td", { class: "num" }, sizeText(r.size)),
          el("td", {}, el("code", { title: r.sha256 || "not hashed (too large)", text: shortHash(r.sha256) }),
             r.sha256 ? el("button", { type: "button", class: "icon-btn tiny-btn", title: "Copy the full SHA-256", "aria-label": "Copy SHA-256",
                                       onclick: () => copy(r.sha256), text: "⧉" }) : null),
          el("td", {}, M.onMapLink(el, r.id))));
      }
      const table = el("table", { class: "op-table" },
          el("thead", {}, el("tr", {}, ["Name", "Format", "Entropy (first 64 KiB)", "Size", "SHA-256", "Actions"].map((t) => el("th", { text: t })))),
          body);
      tables.push([table, g.rows]);
      out.append(el("section", { class: "op-group" },
        el("h4", { title: g.folder, text: M.show(M.homePath(g.folder, home), 300) + " (" + g.rows.length + ")" }), table));
    }
    const group = [];                          // a press sorts inside every folder
    for (const [t, rs] of tables) M.sortable(t, rs, SORT_COLS, { state: st.sort, group });
  }

  async function load(box) {
    const r = await M.api("GET", "/api/reads/opaque");
    if (!box.isConnected) return;
    if (r.status !== 200) { M.clear(box).append(M.el("p", { class: "error", text: M.show(str(r.data && r.data.error) || "could not read the inventory", 300) })); return; }
    st.doc = r.data;
    renderOpaque(box, st.doc, st.q, r.data && r.data.home);
  }

  function mount(container) {
    const el = M.el;
    const q = el("input", { id: "op-filter", type: "search", placeholder: "Filter by name, format, folder or hash", "aria-label": "Filter unreadable models" });
    q.value = st.q;
    const out = el("div", { id: "op-out" });
    container.append(M.titleTip(el, "h3", "Unreadable models", INTRO),
      el("div", { class: "actions" }, el("button", { type: "button", text: "Read again", onclick: () => load(out) }), q), out);
    q.addEventListener("input", () => { st.q = q.value; if (st.doc) renderOpaque(out, st.doc, st.q, st.doc.home); });
    if (st.doc) renderOpaque(out, st.doc, st.q, st.doc.home);
    else M.loading(out, "unreadable models", { screen: true });
    return load(out);
  }

  const out = { opaqueRows, opaqueFilter, opaqueGroups, opaqueCounts, opaqueFacts, renderOpaque, containerSections, classText };
  Object.assign(M, out);
  M.opaqueView = { mount, load, EMPTY, NEEDS_CORE, sizeText, shortHash, entropyText };
  if (typeof module !== "undefined") module.exports = { ...out, EMPTY, NEEDS_CORE, sizeText, shortHash, entropyText };
})(typeof window !== "undefined" ? window : globalThis);
