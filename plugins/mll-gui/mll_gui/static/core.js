// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.2.0: shared helpers. Every element is built with createElement/textContent; data never becomes HTML.
// Each file is a plain script wrapped in a function; its names go on window.MLL (and module.exports for node tests).
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};
  const MAX_TEXT = 2000;
  // bidi controls, zero-width characters, separators and C0/DEL controls: shown as visible \u escapes
  const INVISIBLE = /[\u202a-\u202e\u2066-\u2069\u200b-\u200f\u2028\u2029\ufeff\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/g;
  const ID_RE = /^[0-9a-f]{12}$/;

  function show(v, max) {
    if (v === null || v === undefined) return "";
    let s = typeof v === "string" ? v : (typeof v === "object" ? JSON.stringify(v) : String(v));
    const lim = max || MAX_TEXT;
    let tail = "";
    if (s.length > lim) { tail = "… (" + (s.length - lim) + " more characters)"; s = s.slice(0, lim); }
    s = s.replace(INVISIBLE, (c) => "\\u" + c.charCodeAt(0).toString(16).padStart(4, "0"));
    return s + tail;
  }

  function isModelId(s) { return typeof s === "string" && ID_RE.test(s); }

  function modelHash(id, tab) {
    if (!isModelId(id)) throw new Error("not a model ID");
    return "#/model/" + id + "/" + (M.TABS && M.TABS.some((t) => t.id === tab) ? tab : "overview");
  }

  function compareHash(a, b) {
    if (!isModelId(a) || !isModelId(b)) throw new Error("not a model ID");
    return "#/compare/" + a + "/" + b;
  }

  // 0.23.0: #/commands[/…] and #/status; #/advanced[/…] stays valid (it redirects)
  function okHref(v) {
    return typeof v === "string" && /^#\/(model\/[0-9a-f]{12}(\/[a-z]+)?|compare\/[0-9a-f]{12}\/[0-9a-f]{12}|(advanced|commands)(\/[a-z0-9-]+)*|status|free|special(\/free|\/watchlist|\/catalogue)?|endpoints|discover(\/endpoints|\/free|\/watchlist)?|new|prompts|proxy|map(\/[0-9a-f]{12})?|work(\/special(\/[a-z_]+(:[a-z_]+)?)?)?|models(\/map(\/[0-9a-f]{12})?|\/list(\/special(\/[a-z_]+(:[a-z_]+)?)?)?)?)?$/.test(v);
  }

  // 0.14.0 (review M3): the only other link/source value: an audio reply served by the GUI's token
  // route; `download` takes only the core's saved-name pattern
  function okMedia(v) { return typeof v === "string" && /^\/api\/chat\/audio\/[A-Za-z0-9_-]{32}$/.test(v); }
  function okDownload(v) { return typeof v === "string" && /^\d{8}T\d{6}Z_[0-9a-f]{16}\.wav$/.test(v); }

  function pct(x) { return typeof x === "number" && isFinite(x) ? (x * 100).toFixed(1) + "%" : "n/a"; }

  // a confidence as a bar and a number (accessibility: never colour alone)
  function confidence(h, c) {
    const v = typeof c === "number" && isFinite(c) ? Math.max(0, Math.min(1, c)) : 0;
    return h("span", { class: "conf" }, h("span", { class: "b", "aria-label": "confidence " + v.toFixed(2) },
      h("i", { class: "w" + Math.round(v * 20) })), h("span", { class: "n", text: v.toFixed(2) }));
  }

  // 0.2.4: a free-text cell: capped and scrollable (CSS td.long > .cell); only text long enough
  // to scroll gets a tab stop, so it can be scrolled with the keyboard
  const LONG_STOP = 200;
  function longCell(h, text, cls) {
    const t = String(text === null || text === undefined ? "" : text);
    return h("td", { class: "long" + (cls ? " " + cls : "") },
             h("div", { class: "cell", tabindex: t.length > LONG_STOP ? "0" : undefined, text: t }));
  }

  // an evidence-style table (class ev) inside a sideways-scrolling box
  function evTable(h, ...kids) { return h("div", { class: "tscroll" }, h("table", { class: "ev" }, ...kids)); }

  // ---- the browser's `h`: real elements
  function el(tag, props, ...kids) {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(props || {})) {
      if (v === undefined || v === null || v === false) continue;
      if (k === "class") e.className = v;
      else if (k === "text") e.textContent = String(v);
      else if (k.startsWith("on") && typeof v === "function") e.addEventListener(k.slice(2), v);
      else if (k === "checked" || k === "disabled" || k === "hidden" || k === "selected") e[k] = Boolean(v);
      else if (k === "value") e.value = String(v);
      else if (k === "href") { if (okHref(v) || okMedia(v)) e.setAttribute(k, v); }     // internal hash links, audio
      else if (k === "src") { if (okMedia(v)) e.setAttribute(k, v); }                  // 0.14.0: audio replies only
      else if (k === "download") { if (okDownload(v)) e.setAttribute(k, v); }
      else if (k === "style-width") e.style.width = String(v);
      else if (k === "style-height") setStyleHeight(e, v);
      else e.setAttribute(k, String(v));
    }
    for (const kid of kids.flat()) {
      if (kid === null || kid === undefined || kid === false) continue;
      e.append(typeof kid === "string" ? document.createTextNode(kid) : kid);
    }
    return e;
  }

  // the `style-height` prop (CSSOM, allowed by the CSP; never a style attribute string); 0.5.0: the console's
  // drag handle resizes through the same helper
  function setStyleHeight(node, v) { if (node) node.style.height = String(v); }

  function $(id) { return document.getElementById(id); }
  function clear(node) { while (node.firstChild) node.removeChild(node.firstChild); return node; }

  async function api(method, path, body) {
    const opts = { method, headers: {} };
    if (body !== undefined) { opts.headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(body); }
    const t0 = Date.now();
    let res;
    try { res = await fetch(path, opts); } catch (e) {
      const lost = { status: 0, data: { error: "the GUI server is not answering (was it stopped?)" } };
      apiSeen(method, path, body, lost, t0);
      return lost;
    }
    let data;
    try { data = await res.json(); } catch (e) { data = { error: "HTTP " + res.status }; }
    const out = { status: res.status, data };
    apiSeen(method, path, body, out, t0);
    return out;
  }

  // 0.7.0: the History tab sees every call the page makes (history.js sets M.apiHook); it never changes
  // the reply and a failing hook never breaks a call
  function apiSeen(method, path, body, r, t0) {
    if (typeof M.apiHook !== "function") return;
    try { M.apiHook(method, path, body, r, Date.now() - t0); } catch (e) { /* history is best effort */ }
  }

  // 0.13.0: the header's brand button replays the start-up splash. Under --no-splash
  // splash.js is served empty (no M.splash): the button stays, a click does nothing and its title says so.
  const REPLAY_TITLE = "Play the start-up animation", REPLAY_OFF = "start-up animation off (--no-splash)";
  function splashOn() { return Boolean(M.splash && typeof M.splash.replay === "function"); }
  function brandTitle(version) { return (splashOn() ? REPLAY_TITLE : REPLAY_OFF) + (version ? " · " + version : ""); }
  function replaySplash(btn, doc, win) {
    if (!splashOn()) return false;
    try { return M.splash.replay(doc, win, { focus: btn }); } catch (e) { return false; }
  }

  const out = { MAX_TEXT, show, isModelId, modelHash, compareHash, okHref, okMedia, okDownload, pct, confidence, longCell, evTable, el, $, clear, api, setStyleHeight,
                REPLAY_TITLE, REPLAY_OFF, splashOn, brandTitle, replaySplash };
  Object.assign(M, out);
  if (typeof module !== "undefined") module.exports = out;
})(typeof window !== "undefined" ? window : globalThis);
