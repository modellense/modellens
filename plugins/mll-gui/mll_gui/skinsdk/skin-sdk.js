// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.55.0: what an app skin gets, as the global `mll`. This runs inside the
// skin's own sandboxed frame, before the skin; it is not a guard of mll's page (skinhost.js checks everything again).
//
//   mll.ready()                          the skin has drawn something: call it once
//   mll.read(name, args) → Promise       data; the name must be in skin.json's `reads`
//   mll.propose({kind, …}) → Promise     puts an action in mll's dock; a person presses Plan and Run there
//   mll.carry(ids) · mll.open({…}) · mll.save(value)
//   mll.state   {id, theme, wide, carried, saved, busy, planFirst}     mll.on("change", fn)
//   mll.on("done", fn)                   a proposed action ended: {kind, id, ok, child}
//   mll.el(tag, props, ...children) · mll.svg(…) · mll.clear(node) · mll.text(value, max)
"use strict";
(function (root) {
  // no way out over WebRTC, whatever the browser knows of the frame's headers
  for (const k of ["RTCPeerConnection", "webkitRTCPeerConnection", "RTCDataChannel", "RTCSessionDescription", "RTCIceCandidate"]) {
    try { delete root[k]; Object.defineProperty(root, k, { value: undefined, writable: false, configurable: false }); } catch (e) { /* not there */ }
  }
  const SVG = "http://www.w3.org/2000/svg";
  const HIDDEN = /[\u202a-\u202e\u2066-\u2069\u200b-\u200f\u2028\u2029\ufeff\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/g;
  const waiting = new Map(), listeners = { change: [], done: [] };
  const state = { id: "", theme: "light", carried: [], saved: null, busy: false, planFirst: true };
  let port = null, seq = 0;
  const queue = [];

  function text(v, max) {
    if (v === null || v === undefined) return "";
    let s = typeof v === "string" ? v : typeof v === "object" ? JSON.stringify(v) : String(v);
    const n = max || 400;
    if (s.length > n) s = s.slice(0, n) + "…";
    return s.replace(HIDDEN, (c) => "\\u" + c.charCodeAt(0).toString(16).padStart(4, "0"));
  }
  // props: class, text, value, on<event>, style ({name: value}), dataset-free attributes; false/null are left out
  function fill(node, props, kids) {
    for (const [k, v] of Object.entries(props || {})) {
      if (v === undefined || v === null || v === false) continue;
      if (k === "text") node.textContent = text(v, 4000);
      else if (k === "class") node.setAttribute("class", v);
      else if (k === "value") node.value = String(v);
      else if (k === "style") { for (const [p, x] of Object.entries(v)) node.style.setProperty(p, String(x)); }
      else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2), v);
      else if (["checked", "disabled", "hidden", "selected"].includes(k)) node[k] = Boolean(v);
      else if (!/^on/i.test(k)) node.setAttribute(k, v === true ? "" : String(v));
    }
    for (const c of kids.flat(3)) if (c !== null && c !== undefined && c !== false) node.append(typeof c === "object" ? c : document.createTextNode(text(c, 4000)));
    return node;
  }
  const el = (tag, props, ...kids) => fill(document.createElement(tag), props, kids);
  const svg = (tag, props, ...kids) => fill(document.createElementNS(SVG, tag), props, kids);
  function clear(node) { while (node.firstChild) node.removeChild(node.firstChild); return node; }

  function send(m) { if (port) port.postMessage(m); else queue.push(m); }
  function ask(m) {
    const n = ++seq;
    return new Promise((ok, no) => { waiting.set(n, { ok, no }); send(Object.assign({ n }, m)); });
  }
  function tell(kind, x) { for (const f of listeners[kind].slice()) { try { f(x); } catch (e) { console.error(e); } } }
  function got(ev) {
    const m = ev.data || {};
    if (m.t === "reply") {
      const w = waiting.get(m.n);
      waiting.delete(m.n);
      if (!w) return;
      if (m.error) w.no(Object.assign(new Error(m.error), { status: m.status || 0 })); else w.ok(m.value);
    } else if (m.t === "state") {
      Object.assign(state, m.state);
      document.documentElement.setAttribute("data-theme", state.theme === "dark" ? "dark" : "light");
      tell("change", state);
    } else if (m.t === "done") tell("done", m.done);
  }
  function start(ev) {                      // mll's page hands over one port, once
    if (port || ev.source !== root.parent || !ev.data || ev.data.t !== "mll-skin" || !ev.ports[0]) return;
    root.removeEventListener("message", start);
    port = ev.ports[0];
    port.onmessage = got;
    if (ev.data.state) got({ data: { t: "state", state: ev.data.state } });
    for (const m of queue.splice(0)) port.postMessage(m);
  }
  root.addEventListener("message", start);
  // an error before ready() is a broken skin: mll goes back to Classic and says why
  let ready = false;
  root.addEventListener("error", (ev) => { if (!ready && (ev.message || (ev.target && ev.target.localName === "script"))) send({ t: "failed", why: text(ev.message || "a file of this skin did not load", 200) }); }, true);
  root.addEventListener("unhandledrejection", (ev) => { if (!ready) send({ t: "failed", why: text((ev.reason && ev.reason.message) || ev.reason, 200) }); });
  // a skin has no pages to link to: use mll.open (a modified click would open a tab)
  for (const k of ["click", "auxclick", "contextmenu"]) {
    document.addEventListener(k, (ev) => { const p = ev.composedPath ? ev.composedPath() : [];
      if (p.some((x) => x && x.nodeType === 1 && /^(a|area)$/i.test(x.localName) && (x.hasAttribute("href") || x.hasAttribute("xlink:href")))) ev.preventDefault(); }, true);
  }
  // Escape and the page's own keys work while the frame has the focus; nothing typed into a field is passed on
  document.addEventListener("keydown", (ev) => {
    if (ev.defaultPrevented || ev.ctrlKey || ev.metaKey || ev.altKey || !["t", "p"].includes(ev.key)) return;
    if (ev.target && ev.target.closest && ev.target.closest("input, textarea, select, [contenteditable]")) return;
    send({ t: "key", key: ev.key });
  });

  const mll = {
    api: 1, state, el, svg, clear, text,
    ready() { if (!ready) { ready = true; send({ t: "ready" }); } },
    read: (name, args) => ask({ t: "read", name, args: args || {} }),
    propose: (action) => ask({ t: "act", name: "propose", args: action || {} }),
    carry: (ids) => ask({ t: "act", name: "carry", args: { ids: Array.from(ids || []) } }),
    open: (where) => ask({ t: "act", name: "open", args: where || {} }),
    save: (value) => ask({ t: "act", name: "save", args: { value } }),
    on(kind, f) { if (listeners[kind] && typeof f === "function") listeners[kind].push(f); return mll; },
  };
  Object.freeze(mll);
  Object.defineProperty(root, "mll", { value: mll, writable: false, configurable: false });
})(window);
