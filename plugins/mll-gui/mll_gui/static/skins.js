// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.52.0 (plan): how New analysis looks. A skin draws some
// of its sub-tabs in its own way over the same plan → run flow (newanalysis.js); every other sub-tab keeps the Classic
// form. The choice is kept in this browser (`mll-gui.new.skin`); anything unknown is Classic. 0.53.0: chosen in Settings → Look, and
// a skin may have options of its own there.
//
// Two scopes, one registry: "new" (how New analysis looks; the default) and "app" (the whole app, `mll-gui.app.skin`).
// Each has its own choice, and Classic is the first of each. Settings shows the app's row once a second app
// skin is registered. An app skin is drawn by whoever listens to onChoose; it needs no modes and no mount.
//
// A new skin is one script that calls
//   MLL.skins.register({id, label, title, modes: ["endpoint", "all"], options, supported() → true|false, mount(host, page) → view})
//   MLL.skins.register({scope: "app", id, label, title, author, source: "contributed", options, broken: "why it cannot be used"})
// An id is used once over both scopes. A skin may be registered late: a stored choice takes effect then (onRegister).
// `page` and `view` are described at `skinPage` in newanalysis.js. Settings lists whatever is registered.
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};
  const SKIN_KEY = "mll-gui.new.skin", CLASSIC = "classic";
  const KEYS = { new: SKIN_KEY, app: "mll-gui.app.skin" };
  const skins = [{ id: CLASSIC, label: "Classic", title: "the plain form", modes: [] },
                 { id: CLASSIC, scope: "app", label: "Classic", title: "the original view" }];
  const broken = new Set();                     // a skin that stopped working in this tab (a lost WebGL context)

  function register(s) {
    if (!s || typeof s.id !== "string" || !/^[a-z][a-z0-9-]{0,30}$/.test(s.id) || skins.some((x) => x.id === s.id)) return false;
    if (!Object.prototype.hasOwnProperty.call(KEYS, scopeOf(s)) || !text(s.label, 40, true)) return false;
    if (!text(s.title, 200) || !text(s.author, 60) || !text(s.broken, 200)) return false;
    if (scopeOf(s) === "new" && (typeof s.mount !== "function" || !Array.isArray(s.modes))) return false;
    if (s.options !== undefined && !goodOptions(s.options)) return false;
    skins.push(s);
    tell(registered, s);
    return true;
  }
  // a skin may be written by anyone: short one-line texts only, without control or direction characters
  function text(v, max, needed) {
    if (v === undefined || v === null) return !needed;
    return typeof v === "string" && v.length <= max && (!needed || Boolean(v.trim())) && !/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/u.test(v);
  }
  function goodOptions(list) {
    return Array.isArray(list) && list.length <= 20 && new Set(list.map((o) => o && o.id)).size === list.length &&
      list.every((o) => o && typeof o.id === "string" && /^[a-z][a-z0-9-]{0,30}$/.test(o.id) && text(o.label, 40, true) && text(o.help, 200) && Array.isArray(o.choices) && o.choices.length <= 12 &&
        o.choices.every((c) => Array.isArray(c) && text(c[0], 40, true) && text(c[1], 40, true)) && o.choices.some((c) => c[0] === o.def));
  }
  function scopeOf(s) { return s.scope || "new"; }
  function all(scope) { return skins.filter((s) => scopeOf(s) === (scope || "new")); }
  function byId(id, scope) { const list = all(scope); return list.find((s) => s.id === id) || list[0]; }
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

  // ---------------------------------------------------------------- 0.53.0: the choice (Settings → Look)
  // One choice for the whole page. A guard returns a reason to refuse a change now (a run in progress), listeners redraw.
  // Both get (id, scope). A guard may also return a promise of its reason: choose() then returns one too.
  const guards = [], listeners = [], optionListeners = [], registered = [];
  const turn = {};                              // scope → number of the newest choice: a guard's late answer to an older one is void
  const chosen = {};                            // scope → id chosen in this page; absent = what is stored
  function stored(scope) { try { return storage().getItem(KEYS[scope]); } catch (e) { return null; } }
  function current(scope) {
    const k = scope || "new", s = byId(k in chosen ? chosen[k] : stored(k), k);
    return s.broken ? CLASSIC : s.id;
  }
  function onBeforeChoose(f) { guards.push(f); }
  function onChoose(f) { listeners.push(f); }
  function onRegister(f) { registered.push(f); }
  function tell(list, ...args) { for (const f of list) { try { f(...args); } catch (e) { if (root.console) root.console.error(e); } } }
  function failed(s, e) { if (root.console) root.console.error(e); return s.label + " was not chosen: its check failed."; }
  // "" when the skin is in effect (or a newer choice took over), else why it was not changed
  function choose(id, scope) {
    const k = scope || "new", s = byId(id, k), to = s.id;
    if (typeof s.broken === "string" && s.broken) return s.label + " cannot be used: " + s.broken;
    if (k === "app" && !works(s)) return s.label + " does not work in this browser.";
    const same = to === current(k), mine = turn[k] = (turn[k] || 0) + 1;
    const take = () => {
      if (mine !== turn[k]) return "";
      chosen[k] = to;
      try { storage().setItem(KEYS[k], to); } catch (e) { /* kept for this page only */ }
      if (!same) tell(listeners, to, k);
      return "";
    };
    const ask = (i) => {
      for (; i < guards.length; i++) {
        const next = i + 1;
        let why;
        try { why = guards[i](to, k); } catch (e) { return failed(s, e); }
        if (why && typeof why.then === "function") return why.then((w) => (mine !== turn[k] ? "" : w || ask(next)), (e) => failed(s, e));
        if (why) return why;
      }
      return take();
    };
    return same ? take() : ask(0);
  }

  // ---------------------------------------------------------------- 0.53.0: a skin's own options
  // `options` of a skin: [{id, label, help, choices: [[value, label], …], def}]; kept in this browser, one entry per skin
  // (`mll-gui.skin.<id>`); a value that is not among the choices is the default.
  const OPT_KEY = "mll-gui.skin.";
  const kept = new Map();                       // skin id → its stored object, for a browser that keeps nothing
  function optionsOf(id) { const s = skins.find((x) => x.id === id); return s && Array.isArray(s.options) ? s.options : []; }
  function readKept(id) {
    if (kept.has(id)) return kept.get(id);
    let v = null;
    try { v = JSON.parse(storage().getItem(OPT_KEY + id)); } catch (e) { v = null; }
    v = v && typeof v === "object" && !Array.isArray(v) ? v : {};
    kept.set(id, v);
    return v;
  }
  function option(id, name) {
    const o = optionsOf(id).find((x) => x.id === name);
    if (!o) return undefined;
    const row = readKept(id), v = Object.prototype.hasOwnProperty.call(row, name) ? row[name] : undefined;
    return o.choices.some((c) => c[0] === v) ? v : o.def;
  }
  function setOption(id, name, value) {
    const o = optionsOf(id).find((x) => x.id === name);
    if (!o || !o.choices.some((c) => c[0] === value)) return false;
    let now = null;                             // another tab may have saved an option since
    try { now = JSON.parse(storage().getItem(OPT_KEY + id)); } catch (e) { now = null; }
    const row = Object.assign({}, now && typeof now === "object" && !Array.isArray(now) ? now : readKept(id));
    if (value === o.def) delete row[name]; else row[name] = value;
    kept.set(id, row);
    try { storage().setItem(OPT_KEY + id, JSON.stringify(row)); } catch (e) { /* kept for this page only */ }
    tell(optionListeners, id, name, value);
    return true;
  }
  function onOption(f) { optionListeners.push(f); }

  M.skins = { SKIN_KEY, CLASSIC, KEYS, register, all, byId, storage, readSkin, saveSkin, forMode, note, markBroken,
              current, choose, onBeforeChoose, onChoose, onRegister, optionsOf, option, setOption, onOption, OPT_KEY };
  if (typeof module !== "undefined") module.exports = M.skins;
})(typeof window !== "undefined" ? window : globalThis);
