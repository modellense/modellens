// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.2.3: the theme. Loaded in <head> without defer, before the stylesheet: it sets data-theme on <html> from
// the stored choice before the body is parsed (no flash). 0.2.4: one light/dark switch
// (role="switch"): with no stored choice ("auto" below = no key) the page follows the system scheme through CSS
// light-dark() and the switch shows the theme in effect, live; a toggle stores light or dark and applies it at once.
// Stored in localStorage only, one key; "light"/"dark" exactly; anything else (0.2.3's Auto included) = no choice.
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};
  const THEME_KEY = "mll-gui.theme";

  function parseTheme(v) {
    if (typeof v !== "string" || v.length > 5) return "auto";
    return v === "light" || v === "dark" ? v : "auto";
  }

  // never rewrites what it read; blocked or throwing storage = Auto
  function readTheme(storage) {
    try { return storage ? parseTheme(storage.getItem(THEME_KEY)) : "auto"; } catch (e) { return "auto"; }
  }

  // true when stored; false (no throw) when storage is missing or refuses: the choice then lasts for this page only
  function writeTheme(storage, v) {
    const t = parseTheme(v);
    if (!storage) return false;
    try {
      if (t === "auto") storage.removeItem(THEME_KEY); else storage.setItem(THEME_KEY, t);
      return true;
    } catch (e) { return false; }
  }

  // the theme in effect: the stored choice, else the system's
  function effectiveTheme(stored, systemDark) {
    const t = parseTheme(stored);
    return t === "auto" ? (systemDark ? "dark" : "light") : t;
  }

  // what a toggle stores: the opposite of the theme in effect; 0.4.2 (G4): when that is the system's own theme, no
  // choice ("auto": the key is removed and the page follows the system again)
  function toggledTheme(stored, systemDark) {
    const want = effectiveTheme(stored, systemDark) === "dark" ? "light" : "dark";
    return want === (systemDark ? "dark" : "light") ? "auto" : want;
  }

  function applyTheme(rootEl, v) {
    const t = parseTheme(v);
    if (rootEl) { if (t === "auto") rootEl.removeAttribute("data-theme"); else rootEl.setAttribute("data-theme", t); }
    return t;
  }

  const out = { THEME_KEY, parseTheme, readTheme, writeTheme, effectiveTheme, toggledTheme, applyTheme };

  // ---- the page (browser only)
  if (typeof window !== "undefined" && typeof document !== "undefined") {
    const win = window, doc = document;
    const storage = () => { try { return win.localStorage; } catch (e) { return null; } };
    let mq = null;
    try { mq = typeof win.matchMedia === "function" ? win.matchMedia("(prefers-color-scheme: dark)") : null; } catch (e) { mq = null; }
    let current = applyTheme(doc.documentElement, readTheme(storage()));

    const systemDark = () => Boolean(mq && mq.matches);
    // the header's switch and the one in Settings → Look show and change the same choice
    const switches = () => ["top-theme", "theme-switch"].map((id) => doc.getElementById(id)).filter(Boolean);
    const sync = () => {
      for (const sw of switches()) sw.setAttribute("aria-checked", effectiveTheme(current, systemDark()) === "dark" ? "true" : "false");
    };
    // persist = a toggle by this page's user: stored and announced (the polite live region #theme-status); page load,
    // system changes and other tabs' changes stay silent
    const set = (v, persist) => {
      current = applyTheme(doc.documentElement, v);
      if (persist) {
        writeTheme(storage(), current);
        const status = doc.getElementById("theme-status");
        const shown = effectiveTheme(current, systemDark()) === "dark" ? "Dark" : "Light";
        if (status) status.textContent = "Theme: " + shown + (current === "auto" ? " (follows the system)" : " (stored)");
      }
      sync();
      return current;
    };
    out.setTheme = (v) => set(v, true);
    out.toggleTheme = () => set(toggledTheme(current, systemDark()), true);
    out.cycleTheme = out.toggleTheme;          // 0.2.3's name, kept for callers
    out.currentTheme = () => current;

    doc.addEventListener("DOMContentLoaded", () => {
      for (const sw of switches()) sw.addEventListener("click", () => out.toggleTheme());     // native buttons: Space and Enter click
      sync();
    });
    if (mq) {
      if (typeof mq.addEventListener === "function") mq.addEventListener("change", sync);
      else if (typeof mq.addListener === "function") mq.addListener(sync);
    }
    // D2: another tab of this origin changed it: follow (null = removed or cleared = Auto); write nothing back
    win.addEventListener("storage", (e) => {
      if (!e || (e.key !== THEME_KEY && e.key !== null)) return;
      set(e.key === null ? null : e.newValue, false);
    });
  }

  Object.assign(M, out);
  if (typeof module !== "undefined") module.exports = out;
})(typeof window !== "undefined" ? window : globalThis);
