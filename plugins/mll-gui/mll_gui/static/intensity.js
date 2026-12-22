// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.39.0 (plan): the probe intensity, one control for
// every place that starts a probe (New analysis → Endpoint, Guided, List, Probe all; Commands → probe; the Free and
// Watchlist "Probe this" strips). Actions without a form (menus, the Map's keys and buttons, the endpoint ↻) take the
// default set in Options → Default probe intensity (localStorage `mll-gui.probe.intensity`, "0"-"9", else 0 = the CLI
// default). Level 0 is never sent, so a probe at the default has the argv it always had. The plan names the level
// (flows' `intensity`, planLine); its request totals are the core's own counts. Elements only through `h`/textContent.
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};
  const KEY = "mll-gui.probe.intensity";
  const COUNTS = " The plan shows the exact counts before anything is sent.";
  // THE ONE SOURCE of the level texts (0.39.1, core 0.60.0's check ladder): LEVELS (the "?") and SHORT (beside the
  // slider), banded by `band`. Every other script asks levelText/shortText; tests/test_v0390_intensity.py pins the
  // probe ids and the API-route stage these texts name. Level 0, the default, runs every check; 1-9 behave as 0 until
  // later releases give them more (the ladder). Service and keyless-signature probes are OpenAI and Anthropic style
  // only; the other API families get none.
  const FAMILIES = " Service probes are sent only for OpenAI and Anthropic styles (none for responses, gemini, ollama, tgi, llamacpp).";
  const RESERVED = "path and URL encoding, timing, parallelism, HTTP/2, streaming and deeper checks";
  const LEVELS = [
    "0 (the default): every check. Identity, the sampling check, guardrails at the chosen " +
      "level; all service probes: one keyless GET /models (no credential), the model-detail and not-found GETs, an empty chat " +
      "POST ({}) and a chat POST for a model that does not exist (one output token at most: it can cost a " +
      "little); after an OpenRouter-shaped listing its data-policy listings; the listing paths; with a key, OpenAI style, the " +
      "API-route checks (one request per API route such as /responses, /embeddings, /audio/speech, plus a control) and a " +
      "WebSocket opening handshake to /realtime and /live plus a control (no message is sent over it); the key goes to the " +
      "base origin only. For a remote host also host details (DNS and RDAP, no credential). With --no-key only the keyless " +
      "requests and host details." + FAMILIES + COUNTS,
    "1-9: same as 0 for now. Reserved for later checks: " + RESERVED + "." + COUNTS,
  ];
  const SHORT = ["every check", "same as 0 for now (reserved)"];
  const band = (v) => (v >= 1 ? 1 : 0);

  function level(n) {
    const s = String(n === undefined || n === null ? "" : n);
    return /^[0-9]$/.test(s) ? Number(s) : null;
  }
  function levelText(n) { const v = level(n); return v === null ? LEVELS[0] : LEVELS[band(v)]; }
  function shortText(n) { return SHORT[band(level(n) || 0)]; }
  function menuLabel(n) { return "Default probe intensity: " + (level(n) || 0) + "…"; }

  // ---------------------------------------------------------------- the Options default
  function storage() { try { return root.localStorage || null; } catch (e) { return null; } }
  function stored(s) {
    try { const v = s ? s.getItem(KEY) : null; return level(v) === null ? 0 : level(v); } catch (e) { return 0; }
  }
  function save(s, n) {
    const v = level(n);
    try { if (s && v !== null) s.setItem(KEY, String(v)); } catch (e) { /* private mode: not kept */ }
  }
  function current() { return stored(out.storage()); }

  // a form's value: "" (omitted: the CLI default) for 0 or anything that is not a level, else "N"
  function formValue(n) { const v = level(n); return v ? String(v) : ""; }

  // an action without a form: a probe that names no intensity gets the Options default (when not 0); a copy, never
  // the caller's object; any other command, or a value already set (0 too), comes back as it was
  function withDefault(path, values, s) {
    if (!values || !Array.isArray(path) || path[0] !== "probe" || path.length !== 1) return values;
    if (Object.prototype.hasOwnProperty.call(values, "intensity")) return values;
    const n = stored(s === undefined ? out.storage() : s);
    return n ? Object.assign({}, values, { intensity: String(n) }) : values;
  }

  // 0.39.1 (core 0.60.0's ladder): the level no longer changes what is sent (0 runs every check, 1-9 behave as 0), so the
  // Options default never decides whether Run now stops. Run now keeps the server's own stops (a warning, a big or
  // unbounded plan, more than one credential origin, a busy slot, an open chat). Kept as a function so the callers and
  // their tests stay; it answers false.
  function stopsRunNow(before, after) { return false; }

  // ---------------------------------------------------------------- the control
  // The slider --parallel and --host-interval use (widgets.js), then a "?" with the level's text and the level in words. Unlike theirs its value is always a level: the range holds it, a 0-9 typed in the box moves the range, anything
  // else typed there is put back, so what the page shows is what a plan sends.
  // o: {id, value, def, onchange, label}; def = where ↺ goes (the Options default unless given)
  function node(h, o) {
    const v = level(o.value) || 0, def = o.def === undefined ? current() : (level(o.def) || 0);
    const spec = { min: 0, max: 9, step: 1, boxMin: 0, boxMax: 9, boxStep: "1", def, start: v,
                   resetTitle: "back to the default (" + def + ")" };
    // 0.41.0: the level's text behind a "?" (hover or focus), no longer a paragraph in the page
    // the tip as M.helpTip builds it (one look); its text node is kept to follow the chosen level
    const tip = M.helpTip(h, levelText(v), { popClass: "int-hint", label: "What this level sends" });
    const hint = tip.kids ? tip.kids[tip.kids.length - 1] : tip.lastChild;     // the pop (a test's builder or the DOM)
    const words = h("span", { class: "int-words muted small", text: shortText(v) });
    let last = v;
    // the slider's own handlers ran first (they sit on its inputs); the page's listeners further out run after this
    const sync = (ev) => {
      const s = ev.currentTarget.querySelector(".slider"), range = s.querySelector("input[type=range]"), box = s.querySelector("input[type=number]");
      if (ev.target === box) {
        const typed = level(box.value);
        if (typed !== null) { range.value = String(typed); s.setAttribute("data-touched", "1"); }
        else if (box.value !== "") box.value = range.value;
      } else if (ev.target === range) box.value = "";
      M.widgets.paintSlider(s, spec);
      const n = read(s);
      if (n === last) return;
      last = n;
      if (hint) hint.textContent = levelText(n);
      words.textContent = shortText(n);
      if (o.onchange) o.onchange(n, ev);
    };
    return h("div", { class: "int-ctl", oninput: sync, onchange: sync },
      M.widgets.sliderNode(h, o.id, spec, o.label || "probe intensity"), tip, words);
  }
  // the level of a control: its wrapper or the slider in it
  function read(n) {
    const r = n && n.querySelector ? n.querySelector("input[type=range]") : null;
    return r ? (level(r.value) || 0) : 0;
  }
  // a prefilled level (Commands): not a user change, so nothing bubbles to the page
  function set(n, value) {
    const r = n && n.querySelector ? n.querySelector("input[type=range]") : null;
    if (!r || level(value) === null) return;
    r.value = String(value);
    n.setAttribute("data-touched", "1");
    n.parentNode.dispatchEvent(new Event("change", { bubbles: false }));
  }
  // a probe's values with the control's level (0 = the key left out); the caller's object is never changed
  function withLevel(values, n) {
    if (!values) return values;
    const v = Object.assign({}, values);
    delete v.intensity;
    const f = formValue(n);
    if (f) v.intensity = f;
    return v;
  }

  // the plan entry's line (flows puts `intensity` on a probe plan's reply)
  function planLine(d) {
    if (!d || level(d.intensity) === null) return null;
    return "Intensity " + d.intensity + ": " + levelText(d.intensity).replace(/^[0-9-]+(?: \(the default\))?: /, "") +
      " Actions without a form use the default in Options → Default probe intensity.";
  }

  // ---------------------------------------------------------------- Options → Default probe intensity (browser only)
  function dialogOpen(doc) {
    const d = doc || (typeof document !== "undefined" ? document : null);
    const dl = d && d.getElementById ? d.getElementById("intensity-dialog") : null;
    return Boolean(dl && dl.open);
  }
  function paintMenu(doc) {
    const it = doc && doc.getElementById ? doc.getElementById("umenu-intensity") : null;
    if (it) { it.textContent = menuLabel(current()); it.title = levelText(current()); }
  }
  function openDialog(doc) {
    const d = doc || document, dl = d.getElementById("intensity-dialog"), box = d.getElementById("intensity-dialog-body");
    if (!dl || !box || dl.open) return;
    M.clear(box).append(node(M.el, { id: "intensity-default", value: current(), def: 0, label: "default probe intensity",
      onchange: (n) => { save(out.storage(), n); paintMenu(d); } }));
    dl.showModal();
    const s = d.getElementById("intensity-default-range");
    if (s) s.focus();
  }
  function init(doc) {
    const d = doc || (typeof document !== "undefined" ? document : null);
    if (!d || !d.getElementById) return;
    const it = d.getElementById("umenu-intensity"), dl = d.getElementById("intensity-dialog"), close = d.getElementById("intensity-close");
    paintMenu(d);
    if (it) it.addEventListener("click", () => openDialog(d));
    if (close && dl) close.addEventListener("click", () => dl.close());
    if (dl) dl.addEventListener("close", () => { paintMenu(d); const b = d.getElementById("umenu-btn"); if (b) b.focus(); });
  }

  const out = { KEY, LEVELS, level, levelText, shortText, menuLabel, storage, stored, save, current, formValue, withDefault, stopsRunNow,
                node, read, set, withLevel, planLine, dialogOpen, openDialog, paintMenu, init };
  M.intensity = out;
  if (typeof document !== "undefined" && document.addEventListener) {
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => init(document));
    else init(document);
  }
  if (typeof module !== "undefined") module.exports = out;
})(typeof window !== "undefined" ? window : globalThis);
