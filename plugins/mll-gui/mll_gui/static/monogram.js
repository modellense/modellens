// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.7.0 (plan N4, owner O1): monogram badges, no logos (no third-party mark, no image, no network). Two
// characters from the profile's family, else the reference vendor, else "?": the first ASCII letter or digit and the
// next consonant or digit of the NFKD-folded name (0.7.1: else its second character; first upper, second lower). The
// colour is a stable FNV-1a hash of the lower-case name over its UTF-8 bytes, mod 8, one of the --mono-0..7 pairs in app.css. The badge is aria-hidden; the
// name itself stays in the row's text.
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};
  const MONO_COUNT = 8;
  const CONSONANT_OR_DIGIT = /[0-9b-df-hj-np-tv-z]/i;

  function fold(name) {
    return String(name === null || name === undefined ? "" : name).normalize("NFKD").replace(/[^A-Za-z0-9]/g, "");
  }

  function monogram(name) {
    const s = fold(name);
    if (!s) return "?";
    let second = "";
    for (let i = 1; i < s.length; i++) if (CONSONANT_OR_DIGIT.test(s[i])) { second = s[i]; break; }
    if (!second && s.length > 1) second = s[1];          // 0.7.1 (B1): a vowel-only name takes its next letter
    return s[0].toUpperCase() + second.toLowerCase();
  }

  function utf8(s) { return new TextEncoder().encode(s); }

  function monoIndex(name) {
    let h = 0x811c9dc5;
    for (const b of utf8(String(name === null || name === undefined ? "" : name).toLowerCase())) {
      h ^= b;
      h = Math.imul(h, 0x01000193) >>> 0;
    }
    return h % MONO_COUNT;
  }

  // the vendor of a stored reference model (deployment.reference_model's ref_id "vendor/model")
  function refVendor(m) {
    if (!m) return "";
    if (typeof m.vendor === "string") return m.vendor;
    for (const f of Array.isArray(m.fields) ? m.fields : []) {
      if (f && f.field === "deployment.reference_model" && f.value && typeof f.value.ref_id === "string") {
        const i = f.value.ref_id.indexOf("/");
        return i > 0 ? f.value.ref_id.slice(0, i) : "";
      }
    }
    return "";
  }

  function monoSource(m) {
    if (!m) return "";
    if (typeof m.family === "string" && m.family.trim()) return m.family;
    return refVendor(m);
  }

  // `h` is el in the page, a fake in the node tests
  function monoBadge(h, m) {
    const name = monoSource(m);
    return h("span", { class: "mono m" + monoIndex(name), "aria-hidden": "true", text: monogram(name) });
  }

  const out = { MONO_COUNT, monogram, monoIndex, monoSource, monoBadge, refVendor };
  Object.assign(M, out);
  if (typeof module !== "undefined") module.exports = out;
})(typeof window !== "undefined" ? window : globalThis);
