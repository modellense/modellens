// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.52.0 (plan): how New analysis looks. A skin draws some
// of its sub-tabs in its own way over the same plan → run flow (newanalysis.js); every other sub-tab keeps the Classic
// form. The choice is kept in this browser (`mll-gui.new.skin`); anything unknown is Classic.
//
// A new skin is one script that calls
//   MLL.skins.register({id, label, title, modes: ["endpoint", "all"], supported() → true|false, mount(host, page) → view})
// `page` and `view` are described at `skinPage` in newanalysis.js. The switch lists whatever is registered.
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};
  const SKIN_KEY = "mll-gui.new.skin", CLASSIC = "classic";
  const skins = [{ id: CLASSIC, label: "Classic", title: "the plain form", modes: [] }];
  const broken = new Set();                     // a skin that stopped working in this tab (a lost WebGL context)

  function register(s) {
    if (!s || !/^[a-z][a-z0-9-]{0,30}$/.test(String(s.id)) || skins.some((x) => x.id === s.id)) return false;
    if (typeof s.mount !== "function" || !Array.isArray(s.modes)) return false;
    skins.push(s);
    return true;
  }
  function byId(id) { return skins.find((s) => s.id === id) || skins[0]; }
  function works(s) {
    if (s.id === CLASSIC) return true;
    if (broken.has(s.id)) return false;
    try { return typeof s.supported !== "function" || s.supported() === true; } catch (e) { return false; }
  }
  function storage() { try { return root.localStorage || null; } catch (e) { return null; } }
  function readSkin(storage) {
    try { return byId(storage ? storage.getItem(SKIN_KEY) : null).id; } catch (e) { return CLASSIC; }
  }
  function saveSkin(storage, id) {
    try { storage.setItem(SKIN_KEY, byId(id).id); return true; } catch (e) { return false; }
  }
  // the skin that draws this sub-tab, or null for the Classic form
  function forMode(id, mode) {
    const s = byId(id);
    return s.id !== CLASSIC && s.modes.includes(mode) && works(s) ? s : null;
  }
  // why the chosen skin does not draw this sub-tab ("" when it does, or when Classic is chosen)
  function note(id, mode) {
    const s = byId(id);
    if (s.id === CLASSIC) return "";
    if (broken.has(s.id)) return s.label + " stopped working, so this is the Classic form. Reload the page to try it again.";
    if (!works(s)) return s.label + " needs WebGL, which this browser does not offer, so this is the Classic form.";
    return s.modes.includes(mode) ? "" : "This tab has no " + s.label + " view yet, so this is the Classic form.";
  }
  function markBroken(id) { broken.add(id); }

  // the switch: one radio per skin; arrows move and choose, as the Map/List switch
  function switchNode(h, o) {
    const all = skins.slice();
    const at = Math.max(0, all.findIndex((s) => s.id === o.current));
    const pick = (i) => { const s = all[(i + all.length) % all.length]; o.onPick(s.id); };
    return h("div", { class: "modes skin-switch", role: "radiogroup", "aria-label": "How New analysis looks" },
      h("span", { class: "muted small", "aria-hidden": "true", text: "Skin" }),
      all.map((s, i) => h("button", { type: "button", role: "radio", class: "small-btn" + (i === at ? " active" : ""), "data-skin": s.id,
        "aria-checked": i === at ? "true" : "false", tabindex: i === at ? "0" : "-1", text: s.label, title: s.title || s.label,
        onclick: () => o.onPick(s.id),
        onkeydown: (ev) => {
          const d = ev.key === "ArrowRight" || ev.key === "ArrowDown" ? 1 : ev.key === "ArrowLeft" || ev.key === "ArrowUp" ? -1 : 0;
          if (!d || ev.ctrlKey || ev.metaKey || ev.altKey) return;
          ev.preventDefault(); ev.stopPropagation();
          pick(i + d);
        } })));
  }

  M.skins = { SKIN_KEY, CLASSIC, register, all: () => skins.slice(), byId, storage, readSkin, saveSkin, forMode, note, markBroken, switchNode };
  if (typeof module !== "undefined") module.exports = M.skins;
})(typeof window !== "undefined" ? window : globalThis);
