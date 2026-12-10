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
  // work: one text per band, as the core sends today (pinned against service_probes.yaml's rarities and
  // api_routes.MIN_INTENSITY by tests/test_v0390_intensity.py). Service and keyless-signature probes are OpenAI and
  // Anthropic style only; the other API families get none at any level.
  const LEVELS = [
    "0 (the default, as mll probe): the standard probe: identity, the sampling check, guardrails " +
      "at the chosen level, and the service signatures read from the replies it already gets; no extra service probes." + COUNTS,
    "1: adds one keyless GET /models (no credential) before the keyed requests, and the keyless listing paths." + COUNTS,
    "2: adds the model-detail and not-found GETs; with a key: the keyed listing paths (a base with no path only) and, OpenAI " +
      "style only, the API-route checks (one request per API route such as /responses, /embeddings, /audio/speech, plus a " +
      "control) and a WebSocket opening handshake to /realtime and /live plus a control (no message is sent over it); the key " +
      "goes to the base origin only. For a remote host also host details (DNS and RDAP, no credential). With --no-key only the " +
      "keyless GETs and host details." + COUNTS,
    "3: adds an empty chat POST ({}) and, after an OpenRouter-shaped listing, its data-policy listings." + COUNTS,
    "4-7: add nothing more today." + COUNTS,
    "8-9: adds a chat POST for a model that does not exist (one output token at most, a few input tokens: it can cost a little)." + COUNTS,
  ].map((t, i) => (i ? t + " The service probes are sent only for OpenAI and Anthropic styles (none for responses, gemini, ollama, tgi, llamacpp)." : t));
  const SHORT = ["standard (default)", "+ keyless listing", "+ API routes, WebSocket, host details", "+ empty chat, data policy",
                 "(same as 3)", "+ unknown-model chat"];
  const band = (v) => (v >= 8 ? 5 : v >= 4 ? 4 : v);

  function level(n) {
    const s = String(n === undefined || n === null ? "" : n);
    return /^[0-9]$/.test(s) ? Number(s) : null;
  }
  function levelText(n) { const v = level(n); return v === null ? LEVELS[0] : LEVELS[band(v)]; }
  function optionLabel(n) { const v = level(n) || 0; return v + " · " + SHORT[band(v)]; }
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

  // Run now never sends a default of 2 or more from one click: an action whose probe got such a
  // default from Options stops at its plan (the plan names the level), as a warning would
  function stopsRunNow(before, after) {
    return Boolean(after) && after !== before && (level(after.intensity) || 0) >= 2;
  }

  // ---------------------------------------------------------------- the control
  // o: {id, value, onchange, label}; the wrapper holds the select and the hint line (the chosen level in words)
  function node(h, o) {
    const v = level(o.value) || 0;
    const hint = h("p", { class: "muted small int-hint", text: levelText(v) });
    const sel = h("select", { id: o.id, class: "int-select", title: levelText(v), "aria-label": o.label || "probe intensity",
                              onchange: (ev) => {
                                const t = ev.currentTarget, n = level(t.value) || 0;
                                t.title = levelText(n);
                                hint.textContent = levelText(n);
                                if (o.onchange) o.onchange(n, ev);
                              } },
      [0, 1, 2, 3, 4, 5, 6, 7, 8, 9].map((n) => h("option", { value: String(n), title: levelText(n), text: optionLabel(n), selected: n === v })));
    return h("div", { class: "int-ctl" }, sel, hint);
  }
  function read(sel) { return sel ? (level(sel.value) || 0) : 0; }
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
    return "Intensity " + d.intensity + ": " + levelText(d.intensity).replace(/^[0-9-]+(?: \(the default, as mll probe\))?: /, "") +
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
    M.clear(box).append(node(M.el, { id: "intensity-default", value: current(), label: "default probe intensity",
      onchange: (n) => { save(out.storage(), n); paintMenu(d); } }));
    dl.showModal();
    const s = d.getElementById("intensity-default");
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

  const out = { KEY, LEVELS, level, levelText, optionLabel, menuLabel, storage, stored, save, current, formValue, withDefault, stopsRunNow,
                node, read, withLevel, planLine, dialogOpen, openDialog, paintMenu, init };
  M.intensity = out;
  if (typeof document !== "undefined" && document.addEventListener) {
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => init(document));
    else init(document);
  }
  if (typeof module !== "undefined") module.exports = out;
})(typeof window !== "undefined" ? window : globalThis);
