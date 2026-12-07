// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.24.0 (was the Special view's "In catalogue" tab, 0.12.0): the
// catalogue's special categories (the catalogue's `special`, reads.SPECIAL; 0.35.0: Free, Anonymous, a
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

  // the Special select's options: all, any special (N models), then each category present with its count.
  // 0.35.0: each category's `title` names the reasons its models have (the core's, up to MAX_REASONS
  // distinct ones), e.g. "Anonymous: answered without a key 2026-12-08"
  const MAX_REASONS = 3;
  // the labels reads.SPECIAL gives the core's main ids (Free and Anonymous are never mixed)
  const LABELS = { nokey_media: "Anonymous", nokey_chat: "Anonymous", free: "Free" };
  // 13:51, 13:53: only "Free" and "Anonymous" are shown. nokey_listing (the listing answered without a key)
  // stays in the data but is never a filter option or a title line; nokey_media (Anonymous with a media input)
  // is a part of Anonymous, so the filter offers Anonymous once
  const ANON_HELP = "Anonymous: works with no credentials at all: no API key, and no OAuth, Bearer token or other authorization header";
  const EXPLAIN = { nokey_chat: ANON_HELP, nokey_media: ANON_HELP, free: "Free: no cost" };
  const HIDDEN = new Set(["nokey_listing", "nokey_media"]);
  function specialOptions(doc) {
    const any = list(doc && doc.models).filter((m) => m && list(m.special).length).length;
    return [{ value: "", label: "all" }, { value: "*", label: "any special (" + any + ")" },
            ...specialCounts(doc).filter((c) => !HIDDEN.has(c.id)).map((c) => {
              const why = reasonsOf(doc, c.id);
              const title = EXPLAIN[c.id] ? EXPLAIN[c.id] + "." + (why.length ? " " + why.join("; ") : "")
                : why.length ? c.label + ": " + why.join("; ") : "";
              return Object.assign({ value: c.id, label: c.label + " (" + c.n + ")" }, title ? { title } : {});
            })];
  }
  function reasonsOf(doc, id) {
    const seen = [];
    for (const m of list(doc && doc.models)) {
      const r = m && m.special_why && typeof m.special_why === "object" ? m.special_why[id] : null;
      if (typeof r === "string" && r && !seen.includes(r)) seen.push(r);
    }
    const more = seen.length > MAX_REASONS ? ["+" + (seen.length - MAX_REASONS) + " more"] : [];
    return seen.slice(0, MAX_REASONS).map((x) => M.show(x, 200)).concat(more);
  }
  // 0.35.0: a model row's title tail: one line per special category with its reason (catalogue rows carry `special_why`)
  function specialTitle(m, doc) {
    const why = m && m.special_why && typeof m.special_why === "object" ? m.special_why : null;
    if (!why) return "";
    const labels = new Map(Object.entries(LABELS).concat(list(doc && doc.special).filter((c) => c && c.label).map((c) => [c.id, c.label])));
    return list(m.special).filter((k) => typeof why[k] === "string" && k !== "nokey_listing")
      .map((k) => "\n" + M.show(labels.get(k) || k, 80) + ": " + M.show(why[k], 200)).join("");
  }

  // the value to keep selected: a category no longer in the catalogue falls back to any special
  function specialValue(options, want) {
    return list(options).some((o) => o.value === want) ? want : (want ? "*" : "");
  }

  const out = { specialCounts, specialOptions, specialValue, specialTitle, MAX_REASONS, SPECIAL_HIDDEN: HIDDEN, ANON_HELP };
  Object.assign(M, out);
  if (typeof module !== "undefined") module.exports = out;
})(typeof window !== "undefined" ? window : globalThis);
