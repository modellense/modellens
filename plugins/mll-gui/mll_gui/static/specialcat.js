// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.24.0 (was the Special view's "In catalogue" tab, 0.12.0): the
// catalogue's special categories (the catalogue's `special`, reads.SPECIAL: a free offer, chat or media without a key, a
// watchlist category) as the catalogue pane's Special filter. Evidence for a closer look, never a
// verdict; nothing is sent. The same categories are the map's "Special" cluster. DOM-free.
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};

  function list(v) { return Array.isArray(v) ? v : []; }

  // [{id, label, n}] for the categories present, in the catalogue's order
  function specialCounts(doc) {
    const cats = list(doc && doc.special).filter((c) => c && typeof c.id === "string");
    const n = new Map();
    for (const m of list(doc && doc.models)) for (const k of list(m && m.special)) n.set(k, (n.get(k) || 0) + 1);
    return cats.filter((c) => n.has(c.id)).map((c) => ({ id: c.id, label: String(c.label || c.id), n: n.get(c.id) }));
  }

  // the Special select's options: all, any special (N models), then each category present with its count
  function specialOptions(doc) {
    const any = list(doc && doc.models).filter((m) => m && list(m.special).length).length;
    return [{ value: "", label: "all" }, { value: "*", label: "any special (" + any + ")" },
            ...specialCounts(doc).map((c) => ({ value: c.id, label: c.label + " (" + c.n + ")" }))];
  }

  // the value to keep selected: a category no longer in the catalogue falls back to any special
  function specialValue(options, want) {
    return list(options).some((o) => o.value === want) ? want : (want ? "*" : "");
  }

  const out = { specialCounts, specialOptions, specialValue };
  Object.assign(M, out);
  if (typeof module !== "undefined") module.exports = out;
})(typeof window !== "undefined" ? window : globalThis);
