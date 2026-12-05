// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.23.0 (plan): the header's Options menu (at the far
// right: Commands, Prompt sets (0.24.0, owner) and Status, the home of later mll/GUI options; the theme switch stays in the header) and the "local only" badge (#key-set: a dot for whether MODELLENS_API_KEY is
// set, words for screen readers, a link to #/status). The badge is filled from the one /api/start reply the page asks
// for (`startShared`: the splash's shared promise when splash.js is loaded, else one in-flight call of its own; never two
// concurrent calls, review M1). No timers, no HTML parsing; the DOM part runs only from `init()` at boot.
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};

  // ---------------------------------------------------------------- menu keys (DOM-free)
  // key, the focused item's index (-1 = the button), the number of items, whether the menu is open →
  // {action: "open"|"move", index} | {action: "close", focusButton} | null (not handled: native or page-wide)
  function menuKey(key, index, count, open) {
    const n = Math.max(0, Number(count) || 0);
    if (!open) {
      if (key === "Enter" || key === " " || key === "ArrowDown") return n ? { action: "open", index: 0 } : null;
      if (key === "ArrowUp") return n ? { action: "open", index: n - 1 } : null;
      return null;
    }
    if (!n) return { action: "close", focusButton: true };
    const i = index >= 0 && index < n ? index : -1;
    if (key === "ArrowDown") return { action: "move", index: i < 0 ? 0 : (i + 1) % n };
    if (key === "ArrowUp") return { action: "move", index: i < 0 ? n - 1 : (i - 1 + n) % n };
    if (key === "Home") return { action: "move", index: 0 };
    if (key === "End") return { action: "move", index: n - 1 };
    if (key === "Escape") return { action: "close", focusButton: true };
    if (key === "Tab") return { action: "close", focusButton: false };
    if (key === "Enter" || key === " " || key === "t") return null;   // activation is the item's own; t stays page-wide
    if (key === "Shift" || key === "Control" || key === "Alt" || key === "Meta") return null;
    return { action: "close", focusButton: true };                    // any other key closes the menu
  }

  // review M3: while focus is in the open menu, the page-wide shortcuts (Esc → console, j/k, 1-6, c, p, [, n …) never
  // see a key; only t (the theme) does
  function menuOwnsKey(key, open) { return Boolean(open) && key !== "t"; }

  // ---------------------------------------------------------------- badge (DOM-free)
  function badgeState(r) {
    const ok = r && typeof r === "object" && r.status === 200 && r.data && typeof r.data.key_set === "boolean";
    if (!ok) return { dot: "hollow", sr: "key status unknown", known: false };
    return r.data.key_set ? { dot: "filled", sr: "API key set", known: true } : { dot: "hollow", sr: "API key not set", known: true };
  }

  // ---------------------------------------------------------------- one /api/start call
  // env = M (tests pass their own): splash.js's startInflight joins or starts the one shared call (and keeps the reply
  // for a replay's boot lines); without splash.js (--no-splash) an in-flight promise of our own, cleared when settled.
  // Resolves to api()'s {status, data}; never rejects.
  let own = null;
  function startShared(env) {
    const e = env || M;
    if (typeof e.startInflight === "function") return e.startInflight();
    if (own) return own;
    const p = Promise.resolve()
      .then(() => (typeof e.api === "function" ? e.api("GET", "/api/start") : null))
      .then((r) => (r && typeof r === "object" && typeof r.status === "number" ? r : { status: 0, data: { error: "no reply" } }),
            () => ({ status: 0, data: { error: "the GUI server is not answering" } }))
      .then((r) => { if (own === p) own = null; return r; });
    own = p;
    return p;
  }
  function resetShared() { own = null; }

  const BADGE_TITLE = "single-user machine only (O3): see Status";

  // ---------------------------------------------------------------- page (browser only)
  function paintBadge(r, doc) {
    const d = doc || (typeof document !== "undefined" ? document : null);
    if (!d) return;
    const s = badgeState(r);
    const dot = d.getElementById("key-dot"), sr = d.getElementById("key-sr"), a = d.getElementById("key-set");
    if (dot) { dot.classList.toggle("filled", s.dot === "filled"); dot.classList.toggle("hollow", s.dot !== "filled"); }
    if (sr) sr.textContent = " · " + s.sr;
    if (a) a.setAttribute("title", BADGE_TITLE + " · " + s.sr);
  }

  const st = { open: false };
  function items(d) {
    const m = d.getElementById("umenu");
    return m ? Array.from(m.querySelectorAll("[role^='menuitem']")).filter((x) => !x.hidden) : [];
  }
  function setOpen(d, open, index, focusButton) {
    const btn = d.getElementById("umenu-btn"), menu = d.getElementById("umenu");
    if (!btn || !menu) return;
    st.open = open;
    menu.hidden = !open;
    btn.setAttribute("aria-expanded", open ? "true" : "false");
    const list = items(d);
    list.forEach((x, i) => x.setAttribute("tabindex", open && i === index ? "0" : "-1"));
    if (open && list[index]) list[index].focus();
    if (!open && focusButton) btn.focus();
  }
  function isOpen() { return st.open; }

  function init(doc, win) {
    const d = doc || document, w = win || window;
    startShared(M).then((r) => {
      paintBadge(r, d);
      if (r && r.status === 200 && M.runButton) M.runButton.learnDefault(r.data);   // 0.26.0 (review m6)
    }, () => {});
    const btn = d.getElementById("umenu-btn"), menu = d.getElementById("umenu");
    if (!btn || !menu) return;
    btn.addEventListener("click", () => { if (st.open) setOpen(d, false, -1, true); else setOpen(d, true, 0, false); });
    btn.addEventListener("keydown", (ev) => {
      const a = menuKey(ev.key, -1, items(d).length, st.open);
      if (!a) return;
      ev.preventDefault(); ev.stopPropagation();
      if (a.action === "close") setOpen(d, false, -1, a.focusButton);
      else setOpen(d, true, a.index, false);
    });
    // a browser that clicks a button on Space's keyup would close the menu Space just opened
    btn.addEventListener("keyup", (ev) => { if (ev.key === " ") ev.preventDefault(); });
    menu.addEventListener("keydown", (ev) => {
      if (!st.open) return;
      const list = items(d), i = list.indexOf(d.activeElement);
      if (menuOwnsKey(ev.key, true)) ev.stopPropagation();
      // Space on a link item activates it (a button item clicks natively)
      if (ev.key === " " && d.activeElement && d.activeElement.tagName === "A") { ev.preventDefault(); d.activeElement.click(); return; }
      const a = menuKey(ev.key, i, list.length, true);
      if (!a) return;
      if (a.action === "move") { ev.preventDefault(); setOpen(d, true, a.index, false); }
      else if (a.action === "close") { if (a.focusButton) ev.preventDefault(); setOpen(d, false, -1, a.focusButton); }
    });
    menu.addEventListener("click", (ev) => {
      const it = ev.target && ev.target.closest ? ev.target.closest("[role^='menuitem']") : null;
      if (!it) return;
      setOpen(d, false, -1, false);                              // a link: the hash change renders the view
    });
    d.addEventListener("click", (ev) => {
      if (!st.open) return;
      const t = ev.target;
      if (t && (menu.contains(t) || btn.contains(t))) return;
      setOpen(d, false, -1, false);
    });
    // a right-click elsewhere (a context menu opening) closes this menu too
    d.addEventListener("contextmenu", (ev) => {
      if (st.open && !(ev.target && menu.contains(ev.target))) setOpen(d, false, -1, false);
    });
    w.addEventListener("hashchange", () => { if (st.open) setOpen(d, false, -1, false); });
  }

  const out = { menuKey, menuOwnsKey, badgeState, startShared, resetShared, paintBadge, isOpen, init, BADGE_TITLE };
  M.header = out;
  if (typeof module !== "undefined") module.exports = out;
})(typeof window !== "undefined" ? window : globalThis);
