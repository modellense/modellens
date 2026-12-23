// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.2.0: keyboard: / search, j/k catalogue, 1-6 tabs (the shown tabs numbered without gaps), c compare; ignored while typing. 0.5.0: Esc toggles
// the console (in a field: leaves the field; in the search box: its own clear).
// 0.6.0: mod+K (Cmd on macOS, Ctrl elsewhere; also in fields) and p open the command palette; while it is open only Esc
// (close) reaches the page, the palette's own input handles ↑/↓/Enter; [ collapses/expands the current view's pane.
// 0.23.0: n opens New analysis (#/new). 0.25.0: v toggles the Models view (Map ↔ List).
// 0.34.2: on the Map view (outside text fields) p probes the selected model
// (mapProbe) and h or ? opens/closes the map's help (mapHelp), wherever focus is; a held p never repeats. Elsewhere p is
// still the palette; mod+K is the palette everywhere. ACTION_KEYS is the one table of single keys (the map's help sheet
// lists them, a test compares both ways).
// 0.53.0: , opens or closes Settings (settings.js).
// 0.2.3: t changes the theme (0.2.4: toggles the light/dark switch), also ignored while a plan → confirm button is pending.
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};
  const TYPING = new Set(["INPUT", "TEXTAREA", "SELECT"]);
  // single keys outside text fields → action (Escape is handled first: toggleConsole, or blur in a field)
  const ACTION_KEYS = { "/": "search", j: "next", k: "prev", c: "compare", p: "palette", n: "newAnalysis", "[": "pane",
                        v: "modelsView", t: "theme", ",": "settings", Escape: "toggleConsole",
                        1: "tab", 2: "tab", 3: "tab", 4: "tab", 5: "tab", 6: "tab" };
  const MAP_KEYS = { p: "mapProbe", h: "mapHelp", "?": "mapHelp" };      // 0.34.2: on the Map view only

  function keyAction(ev) {
    if (!ev) return null;
    if (ev.serverDown) return null;           // 0.34.0: the "GUI stopped" screen makes every key inert
    // 0.53.0: focus in the Settings panel: it has the keys (Esc is its own); only t, the theme, and , reach the page
    if (ev.dialogOpen && ev.key !== "t" && ev.key !== ",") return null;
    // 0.6.0 (review MJ3): the platform's modifier with k first (fromEvent sets `mod` only for exactly Cmd on macOS or
    // exactly Ctrl elsewhere, never with Alt); it also closes an open palette
    if (ev.mod && !ev.altKey && (ev.key === "k" || ev.key === "K")) return { action: "palette" };
    if (ev.paletteOpen) return ev.key === "Escape" && !ev.ctrlKey && !ev.metaKey && !ev.altKey ? { action: "closePalette" } : null;
    if (ev.ctrlKey || ev.metaKey || ev.altKey) return null;
    const typing = TYPING.has(String(ev.targetTag || "").toUpperCase()) || ev.targetEditable;
    // 0.5.0 (A4): Esc toggles the console, also with a confirm pending; in #search it keeps its native clear, in
    // other fields it only leaves the field (a second Esc then toggles)
    if (ev.key === "Escape") {
      if (ev.targetId === "search") return null;
      return typing || ev.helpTip ? { action: "blur" } : { action: "toggleConsole" };   // 0.41.0: Esc hides a focused "?" tip
    }
    if (typing) return null;
    const k = ev.key;
    if (ev.view === "map" && Object.prototype.hasOwnProperty.call(MAP_KEYS, k)) {     // 0.34.2 (M4)
      return ev.repeat ? null : { action: MAP_KEYS[k] };                             // review m3: never a repeat
    }
    if (!Object.prototype.hasOwnProperty.call(ACTION_KEYS, k) || k === "Escape") return null;
    const action = ACTION_KEYS[k];
    // / search, j/k next/prev, c compare, p palette (0.6.0), n #/new (0.23.0), [ pane (0.6.0), v Map ↔ List (0.25.0)
    if (action === "theme") return ev.confirmOpen ? null : { action };
    if (action === "tab") return { action, n: Number(k) };
    return { action };
  }

  // an enabled, rendered button marked data-confirm (the armed Run/Remove/Apply of runbutton.js, painted on every Plan/Run
  // button: Commands, the console, New analysis, Chat and the page buttons of stepbutton.js)
  function confirmPending(doc) {
    if (!doc || typeof doc.querySelectorAll !== "function") return false;
    for (const b of Array.from(doc.querySelectorAll("button[data-confirm]"))) {
      if (b.disabled || b.hidden) continue;
      if (typeof b.getClientRects === "function" && b.getClientRects().length === 0) continue;
      return true;
    }
    return false;
  }

  // 0.6.0: Cmd on macOS, Ctrl elsewhere (navigator.platform), never both, never with Alt
  function isMac(platform) { return /Mac|iPhone|iPad|iPod/.test(String(platform || "")); }
  function platformMod(e, platform) {
    if (e.altKey) return false;
    return isMac(platform) ? Boolean(e.metaKey) && !e.ctrlKey : Boolean(e.ctrlKey) && !e.metaKey;
  }

  function fromEvent(e, doc, opts) {
    const o = opts || {};
    const platform = o.platform !== undefined ? o.platform : (typeof navigator !== "undefined" ? navigator.platform : "");
    const paletteOpen = o.paletteOpen !== undefined ? Boolean(o.paletteOpen) : Boolean(M.paletteIsOpen && M.paletteIsOpen());
    const serverDown = o.serverDown !== undefined ? Boolean(o.serverDown) : Boolean(M.server && M.server.isShown && M.server.isShown());
    const dialogOpen = o.dialogOpen !== undefined ? Boolean(o.dialogOpen) : Boolean(M.settings && M.settings.hasFocus());
    const t = e.target || {};
    const tag = t.tagName || "", editable = Boolean(t.isContentEditable);
    // only t looks at confirmOpen: no DOM query for other keys or while typing (fix round R3)
    let confirmOpen = false;
    if (e.key === "t" && !editable && !TYPING.has(String(tag).toUpperCase())) {
      confirmOpen = confirmPending(doc !== undefined ? doc : (typeof document !== "undefined" ? document : null));
    }
    // 0.34.2 (M4): the view decides what p/h/? mean (the Map view probes / opens the map's help)
    let view = o.view;
    if (view === undefined) { try { view = M.parseHash && root.location ? M.parseHash(root.location.hash).view : null; } catch (err) { view = null; } }
    return { key: e.key, ctrlKey: e.ctrlKey, metaKey: e.metaKey, altKey: e.altKey, targetTag: tag,
             targetEditable: editable, confirmOpen, targetId: typeof t.id === "string" ? t.id : "",
             helpTip: Boolean(t.classList && typeof t.classList.contains === "function" && t.classList.contains("help-tip")),
             mod: platformMod(e, platform), paletteOpen, serverDown, dialogOpen, view: view || null, repeat: Boolean(e.repeat) };
  }

  const out = { keyAction, fromEvent, confirmPending, isMac, ACTION_KEYS, MAP_KEYS };
  Object.assign(M, out);
  if (typeof module !== "undefined") module.exports = out;
})(typeof window !== "undefined" ? window : globalThis);
