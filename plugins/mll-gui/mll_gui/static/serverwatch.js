// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.34.0 (plan with): when the
// GUI process stops, the page is covered by a dimmed, blurred screen with the lens and "The ModelLens GUI process has
// stopped. Waiting for it to start again…", and it checks `GET /api/ping` with a growing gap until the server answers.
// A request that fails is only a hint: one ping confirms it first (M3), and nothing counts while the page unloads or
// for an aborted request. Same server back = the screen goes; another server (a restart) = the page reloads on its
// route. No timers: a one-shot CSS animation on an invisible element is the clock (M1). Everything the screen needs is
// built at boot from what is already loaded (app.css, the inline lens).
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};
  const WAIT_STEPS = [2, 2, 4, 6, 10];            // seconds between checks; the last one repeats
  const INSTANCE_RE = /^[A-Za-z0-9_-]{12}$/;
  const PING_LIMIT_MS = 5000;                      // review m1: one check waits at most this long
  const TITLE = "The ModelLens GUI process has stopped.";
  const WAITING = "Waiting for it to start again…";

  // ---------------------------------------------------------------- the state machine (DOM-free)
  function initial() {
    return { shown: false, checking: false, confirming: false, leaving: false, step: 0, instance: null };
  }
  function waitFor(step) { return WAIT_STEPS[Math.min(Math.max(0, step), WAIT_STEPS.length - 1)]; }

  // a /api/ping reply → {ok, instance} (anything but the exact shape is "not back": a foreign server on the port never
  // makes this page reload into it)
  function pingResult(status, data) {
    const good = status === 200 && data && typeof data === "object" && data.ok === true
      && typeof data.version === "string" && typeof data.instance === "string" && INSTANCE_RE.test(data.instance);
    return good ? { ok: true, instance: data.instance } : { ok: false, instance: null };
  }

  // (state, event) → {state, action, wait}; events: boot {ok, instance}, lost {abort}, leaving, tick, ping {ok, instance};
  // actions: "ping" (send one), "show" (with wait: start the clock), "wait" (clock again), "hide", "reload", null
  function next(s0, ev) {
    const s = Object.assign({}, s0);
    const e = ev || {};
    if (e.type === "leaving") { s.leaving = true; return { state: s, action: null }; }
    if (e.type === "restored") { s.leaving = false; return { state: s, action: null }; }   // review m2: bfcache, cancelled unload
    if (e.type === "boot") {
      if (e.ok && !s.instance) s.instance = e.instance;
      return { state: s, action: null };
    }
    if (e.type === "lost") {
      if (s.leaving || e.abort || s.shown || s.confirming) return { state: s, action: null };
      s.confirming = true;
      return { state: s, action: "ping" };
    }
    if (e.type === "tick") {
      if (!s.shown || s.checking) return { state: s, action: null };
      s.checking = true;
      return { state: s, action: "ping" };
    }
    if (e.type === "ping") {
      if (s.confirming && !s.shown) {
        s.confirming = false;
        if (e.ok) {
          if (s.instance && e.instance !== s.instance) return { state: s, action: "reload" };
          if (!s.instance) s.instance = e.instance;
          return { state: s, action: null };
        }
        if (s.leaving) return { state: s, action: null };
        s.shown = true; s.step = 0;
        return { state: s, action: "show", wait: waitFor(0) };
      }
      if (s.shown && s.checking) {
        s.checking = false;
        if (e.ok) {
          if (!s.instance || e.instance !== s.instance) return { state: s, action: "reload" };
          s.shown = false; s.step = 0;
          return { state: s, action: "hide" };
        }
        s.step = Math.min(s.step + 1, WAIT_STEPS.length - 1);
        return { state: s, action: "wait", wait: waitFor(s.step) };
      }
      return { state: s, action: null };
    }
    return { state: s, action: null };
  }

  function isAbort(err) { return Boolean(err && typeof err === "object" && err.name === "AbortError"); }
  // the restart hint in three parts, so the page can show the command as code
  function hintParts(port) {
    const p = /^[0-9]{1,5}$/.test(String(port || "")) ? String(port) : "";
    return p ? ["Start it again on this address: ", "mll gui --port " + p, ". Right after a stop the port can be refused as in "
                + "use for about 30 seconds; this page keeps waiting. A plain mll gui opens on a new address instead."]
             : ["Start it again with ", "mll gui", " on the same address; this page keeps waiting."];
  }
  function hint(port) { return hintParts(port).join(""); }
  function checkText(wait, failed) {
    return (failed ? "Still not answering. " : "") + "Next check in " + wait + " s.";
  }

  // ---------------------------------------------------------------- the page part
  let st = initial();
  let ui = null;              // {box, clock, status, prevFocus, inerted}
  let flip = false;

  function build(doc, win) {
    const el = M.el;
    const lens = M.loadingTree(el, M.svgNode, "", { label: WAITING });
    lens.classList.add("server-lens");
    lens.removeAttribute("role");
    const status = el("p", { id: "server-lost-check", class: "server-check", "aria-live": "polite", text: "" });
    const clock = el("span", { class: "server-clock", "aria-hidden": "true" });
    const hp = hintParts(win && win.location ? win.location.port : "");
    const box = el("div", { id: "server-lost", class: "server-lost", hidden: true, role: "alertdialog", "aria-modal": "true",
                            "aria-labelledby": "server-lost-title", "aria-describedby": "server-lost-desc", tabindex: "-1" },
      el("div", { class: "server-card" },
        lens,
        el("h2", { id: "server-lost-title", text: TITLE }),
        el("p", { class: "server-waiting", text: WAITING }),
        el("p", { id: "server-lost-desc" }, hp[0], el("code", { text: hp[1] }), hp[2]),
        status, clock));
    clock.addEventListener("animationend", () => step({ type: "tick" }));
    doc.body.append(box);
    return { box, clock, status, prevFocus: null, inerted: [] };
  }

  function startClock(seconds) {
    if (!ui) return;
    flip = !flip;                                   // M1: a new one-shot animation, by name, after the duration is set
    ui.clock.style.animationDuration = seconds + "s";
    ui.clock.classList.remove("wait-a", "wait-b");
    ui.clock.classList.add(flip ? "wait-a" : "wait-b");
  }

  function show(seconds) {
    if (!ui) return;
    const doc = ui.box.ownerDocument;
    ui.prevFocus = doc.activeElement;
    ui.inerted = [];
    for (const c of Array.from(doc.body.children)) {
      if (c === ui.box || c.inert) continue;
      c.inert = true;
      ui.inerted.push(c);
    }
    ui.box.hidden = false;
    doc.documentElement.classList.add("server-down");
    ui.status.textContent = checkText(seconds, false);
    try { ui.box.focus(); } catch (e) { /* focus is best effort */ }
    startClock(seconds);
  }

  function hide() {
    if (!ui) return;
    const doc = ui.box.ownerDocument;
    ui.box.hidden = true;
    ui.clock.classList.remove("wait-a", "wait-b");
    doc.documentElement.classList.remove("server-down");
    for (const c of ui.inerted) c.inert = false;
    ui.inerted = [];
    const back = ui.prevFocus;
    ui.prevFocus = null;
    const win = doc.defaultView;          // review m3: the view is read again first; focus goes back only if it survived
    if (win && typeof win.dispatchEvent === "function") win.dispatchEvent(new win.HashChangeEvent("hashchange"));
    if (back && typeof back.focus === "function" && doc.contains(back)) { try { back.focus(); } catch (e) { /* ignore */ } }
  }

  async function ping() {
    try {
      const opts = { method: "GET", cache: "no-store", headers: {} };
      if (typeof AbortSignal !== "undefined" && typeof AbortSignal.timeout === "function") opts.signal = AbortSignal.timeout(PING_LIMIT_MS);
      const r = await fetch("/api/ping", opts);       // review m1: an aborted check is "not back", never a page timer
      let data = null;
      try { data = await r.json(); } catch (e) { data = null; }
      return pingResult(r.status, data);
    } catch (e) {
      return { ok: false, instance: null };
    }
  }

  function step(ev) {
    const out = next(st, ev);
    st = out.state;
    if (out.action === "ping") ping().then((p) => step({ type: "ping", ok: p.ok, instance: p.instance }));
    else if (out.action === "show") show(out.wait);
    else if (out.action === "wait") { if (ui) ui.status.textContent = checkText(out.wait, true); startClock(out.wait); }
    else if (out.action === "hide") hide();
    else if (out.action === "reload") { const w = ui && ui.box.ownerDocument.defaultView; if (w) w.location.reload(); }
  }

  // core.js calls this when a fetch throws; the hint is checked by one ping before anything is shown (M3). Before init
  // (no screen built: node tests, a page without a body) it does nothing.
  function lost(err) { if (ui) step({ type: "lost", abort: isAbort(err) }); }
  function isShown() { return st.shown; }

  function init(doc, win) {
    if (ui || !doc || !doc.body) return;
    ui = build(doc, win);
    const leaving = () => step({ type: "leaving" });
    win.addEventListener("pagehide", leaving);
    win.addEventListener("beforeunload", leaving);
    win.addEventListener("pageshow", (ev) => { if (ev && ev.persisted) step({ type: "restored" }); });
    ping().then((p) => step({ type: "boot", ok: p.ok, instance: p.instance }));
  }

  M.server = { WAIT_STEPS, PING_LIMIT_MS, TITLE, WAITING, initial, next, waitFor, pingResult, isAbort, hint, hintParts, checkText, lost, isShown, init };
  if (typeof document !== "undefined" && typeof window !== "undefined" && document.addEventListener) {
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => init(document, window));
    else init(document, window);
  }
  if (typeof module !== "undefined") module.exports = M.server;
})(typeof window !== "undefined" ? window : globalThis);
