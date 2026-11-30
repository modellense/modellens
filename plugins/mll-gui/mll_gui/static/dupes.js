// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.17.0 (plan): catalogue duplicates. The server computes the sets from
// stored values (/api/catalogue `duplicates`: same kind and target; kept = the most detail (distinct fields, 0.18.2),
// then the newest by creation; members with a child
// are held). Here: the chip's text, the Duplicates filter's grouped rows (kept order in each set) and the IDs that
// Deduplicate hands to the existing removal dry run (all but the kept and the held of each set; never --force).
// DOM-free; workspace.js paints it.
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};
  const ID_RE = /^[0-9a-f]{12}$/;

  // the sets as sent, checked: members are model IDs, kept is one of them
  function dupSets(data) {
    const raw = data && Array.isArray(data.duplicates) ? data.duplicates : [];
    return raw.filter((d) => d && typeof d === "object" && Array.isArray(d.members) && d.members.length >= 2
                       && d.members.every((x) => ID_RE.test(String(x))) && d.members.includes(d.kept))
      .map((d) => ({ label: String(d.label || ""), kind: String(d.kind || ""), kept: d.kept, members: d.members.slice(),
                     fields: d.fields && typeof d.fields === "object" ? d.fields : {},
                     held: Array.isArray(d.held) ? d.held.filter((x) => d.members.includes(x)) : [],
                     remove: d.members.filter((x) => x !== d.kept && !(Array.isArray(d.held) && d.held.includes(x))) }));
  }

  function dupChip(sets) {
    const n = (sets || []).length;
    return n ? "duplicates: " + n + (n === 1 ? " set" : " sets") : "";
  }

  // which: a set index, or null for every set
  function dedupeIds(sets, which) {
    const list = which === null || which === undefined ? (sets || []) : [(sets || [])[which]].filter(Boolean);
    const out = [];
    for (const d of list) for (const id of d.remove) if (!out.includes(id)) out.push(id);
    return out;
  }

  function fieldsOf(d, id) {
    const v = d && d.fields ? d.fields[id] : undefined;
    return Number.isInteger(v) && v >= 0 ? v : null;
  }

  function memberMark(d, id) {
    const n = fieldsOf(d, id);
    const f = n === null ? "" : ", " + n + (n === 1 ? " field" : " fields");
    if (id === d.kept) return "kept (most detail" + f + ")";
    if (d.held.includes(id)) return "kept (has children" + f + ")";
    return "duplicate: Deduplicate removes it" + (f ? " (" + f.slice(2) + ")" : "");
  }

  // the Duplicates filter's rows: one group per set (its label and the kept ID), members in kept order; only models in
  // `models` (the other filters still apply); closed: the tree's closed keys
  function dupRows(models, sets, opts) {
    const o = opts || {};
    const closed = o.closed || new Set();
    const byId = new Map((models || []).map((m) => [m.model_id, m]));
    const rows = [];
    (sets || []).forEach((d, i) => {
      const present = d.members.filter((id) => byId.has(id));
      if (!present.length) return;
      const key = "dup:" + d.label;
      const open = !closed.has(key);
      rows.push({ type: "group", n: rows.length, key, set: i, label: d.label + " · keep " + d.kept, full: d.label, depth: 0,
                  count: present.length, open, provider: null, providerText: d.remove.length ? d.remove.length + " to remove" : "nothing to remove" });
      if (!open) return;
      for (const id of present) rows.push({ model: byId.get(id), depth: 1, lin: 0, mark: memberMark(d, id), note: null });
    });
    return M.withPositions ? M.withPositions(rows) : rows;
  }

  const out = { dupSets, dupChip, dedupeIds, dupRows, memberMark };
  M.dupes = out;
  if (typeof module !== "undefined") module.exports = out;
})(typeof window !== "undefined" ? window : globalThis);
