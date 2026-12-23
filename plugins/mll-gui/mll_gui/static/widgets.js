// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.17.0 (plan): the form widgets New and Advanced share.
//  - Switches for boolean options: <button type="button" role="switch" aria-checked>, the theme switch's look, Space and
//    Enter by the button itself (review m7). Off = the option omitted, as an unticked box was. Consent ticks (warnings)
//    stay checkboxes.
//  - Sliders for ranged numbers: a range input, the value beside it, a number box (it wins when not empty) and ↺, which
//    returns the field to "(default)". A slider the user never moved sends nothing (review m6: data-touched).
//    --host-interval: 0-10 s in 0.5 s steps, the box takes any value the command allows.
//  - The folder browser: GET /api/fs lists one folder at a time; a folder entered, a file or "Use this folder" fills
//    the path field. The server decides what can be chosen (greyed entries carry no path).
// Every element through `h` (el in the page) and textContent.
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};
  const HOST_INTERVAL = { min: 0, max: 10, step: 0.5 };
  const DEFAULT_TEXT = "(default)";

  // ---------------------------------------------------------------- switches
  function switchNode(h, o) {
    const on = Boolean(o.checked);
    return h("button", { type: "button", role: "switch", id: o.id, class: "switch form-switch", "aria-checked": on ? "true" : "false",
                         "aria-label": o.label || undefined, title: o.title || undefined,
                         onclick: (ev) => toggleSwitch(ev.currentTarget, o.onchange), onkeydown: switchKey },
      h("span", { class: "track", "aria-hidden": "true" }, h("span", { class: "knob" })),
      o.text ? h("span", { class: "sw-text", text: o.text }) : null);
  }

  // review m7: while a form switch has focus the page's one-letter keys (j/k/t/digits/…) do nothing; Space and Enter
  // reach the button (its click), Tab/Esc/arrows the page as before
  function switchKey(ev) { if (switchKeeps(ev)) ev.stopPropagation(); }
  function switchKeeps(ev) {
    return Boolean(ev) && !ev.ctrlKey && !ev.metaKey && !ev.altKey && typeof ev.key === "string" && ev.key.length === 1 && ev.key !== " ";
  }

  function isOn(node) { return Boolean(node) && node.getAttribute("aria-checked") === "true"; }

  function setOn(node, on) { if (node) node.setAttribute("aria-checked", on ? "true" : "false"); }

  // a click (or Space/Enter, which the button turns into a click) flips it and tells the form, as a checkbox would
  function toggleSwitch(node, onchange) {
    setOn(node, !isOn(node));
    if (typeof node.dispatchEvent === "function" && typeof Event === "function") node.dispatchEvent(new Event("change", { bubbles: true }));
    if (typeof onchange === "function") onchange(isOn(node));
  }

  // ---------------------------------------------------------------- 0.53.0: one of a few, as a row of buttons
  // o: {label, items: [{value, label, title}], current, onPick(value), disabled}; arrows move and choose, as the Map/List switch
  function radioNode(h, o) {
    const n = o.items.length, at = Math.max(0, o.items.findIndex((x) => x.value === o.current));
    return h("div", { class: "modes seg", role: "radiogroup", "aria-label": o.label },
      o.items.map((x, i) => h("button", { type: "button", role: "radio", class: "small-btn" + (i === at ? " active" : ""), "data-value": x.value,
        "aria-checked": i === at ? "true" : "false", tabindex: i === at ? "0" : "-1", disabled: o.disabled ? true : undefined, text: x.label, title: x.title || x.label,
        onclick: () => o.onPick(x.value),
        onkeydown: (ev) => {
          const d = ev.key === "ArrowRight" || ev.key === "ArrowDown" ? 1 : ev.key === "ArrowLeft" || ev.key === "ArrowUp" ? -1 : 0;
          if (!d || ev.ctrlKey || ev.metaKey || ev.altKey) return;
          ev.preventDefault(); ev.stopPropagation();
          o.onPick(o.items[(i + d + n) % n].value);
        } })));
  }

  // ---------------------------------------------------------------- sliders (DOM-free parts)
  // the slider of a form field, or null: --host-interval always; other int/float fields with both bounds
  function sliderSpec(f) {
    if (!f || (f.kind !== "int" && f.kind !== "float")) return null;
    const lo = typeof f.min === "number" ? f.min : null, hi = typeof f.max === "number" ? f.max : null;
    const def = f.default === null || f.default === undefined ? null : f.default;
    if (f.name === "host_interval") {
      return { min: HOST_INTERVAL.min, max: HOST_INTERVAL.max, step: HOST_INTERVAL.step, boxMin: lo === null ? 0 : lo,
               boxMax: hi, boxStep: "any", def };
    }
    if (lo === null || hi === null || hi <= lo) return null;
    const step = f.kind === "int" ? 1 : (hi - lo) / 100;
    return { min: lo, max: hi, step, boxMin: lo, boxMax: hi, boxStep: f.kind === "int" ? "1" : "any", def };
  }

  // what the field sends: the box when it has text, else the slider once moved, else nothing (the option omitted)
  function sliderValue(s) {
    const box = String((s && s.box) || "").trim();
    if (box) return box;
    if (s && s.touched) return String(s.range);
    return null;
  }

  function sliderText(spec, s) {
    const v = sliderValue(s);
    if (v !== null) return v;
    return spec && spec.def !== null && spec.def !== undefined ? DEFAULT_TEXT + " " + spec.def : DEFAULT_TEXT;
  }

  // ---------------------------------------------------------------- sliders (DOM)
  function sliderParts(node) {
    return { range: node.querySelector("input[type=range]"), box: node.querySelector("input[type=number]"),
             out: node.querySelector(".sl-out") };
  }

  function sliderState(node) {
    const p = sliderParts(node);
    return { touched: node.getAttribute("data-touched") === "1", range: p.range ? p.range.value : "", box: p.box ? p.box.value : "" };
  }

  function readSlider(node) { return node ? sliderValue(sliderState(node)) : null; }

  function paintSlider(node, spec) {
    const p = sliderParts(node);
    if (p.out) p.out.textContent = sliderText(spec, sliderState(node));
  }

  function setSlider(node, spec, v) {
    const p = sliderParts(node);
    const n = Number(v);
    if (p.range && isFinite(n) && n >= spec.min && n <= spec.max) { p.range.value = String(v); node.setAttribute("data-touched", "1"); if (p.box) p.box.value = ""; }
    else if (p.box) p.box.value = String(v);
    paintSlider(node, spec);
  }

  function resetSlider(node, spec) {
    const p = sliderParts(node);
    node.setAttribute("data-touched", "0");
    if (p.box) p.box.value = "";
    if (p.range) p.range.value = String(spec.def !== null && spec.def >= spec.min && spec.def <= spec.max ? spec.def : spec.min);
    paintSlider(node, spec);
    if (typeof node.dispatchEvent === "function" && typeof Event === "function") node.dispatchEvent(new Event("change", { bubbles: true }));
  }

  // id = the wrapper's id (Advanced reads "f-<name>" from it); label names the option for the range/box;
  // spec.start = a value already chosen (shown and touched), ↺ still returns to spec.def
  function sliderNode(h, id, spec, label) {
    const chosen = typeof spec.start === "number" && spec.start !== spec.def;
    const start = chosen ? spec.start : spec.def !== null && spec.def >= spec.min && spec.def <= spec.max ? spec.def : spec.min;
    const wrap = h("div", { class: "slider", id, "data-slider": "1", "data-touched": chosen ? "1" : "0", role: "group", "aria-label": label },
      h("input", { type: "range", id: id + "-range", min: String(spec.min), max: String(spec.max), step: String(spec.step), value: String(start),
                   "aria-label": label + " (slider)",
                   oninput: (ev) => { const w = ev.currentTarget.parentNode; w.setAttribute("data-touched", "1"); paintSlider(w, spec); } }),
      h("output", { class: "sl-out", for: id + "-range", text: sliderText(spec, { touched: chosen, range: start }) }),
      h("input", { type: "number", id: id + "-box", class: "sl-box", min: String(spec.boxMin), max: spec.boxMax === null ? undefined : String(spec.boxMax),
                   step: spec.boxStep, placeholder: "exact", "aria-label": label + " (exact value; wins over the slider)",
                   oninput: (ev) => paintSlider(ev.currentTarget.parentNode, spec) }),
      h("button", { type: "button", class: "tiny-btn sl-reset", text: "↺", title: spec.resetTitle || "back to the default (the option is not sent)",
                    "aria-label": "reset " + label + " to the default", onclick: (ev) => resetSlider(ev.currentTarget.parentNode, spec) }));
    return wrap;
  }

  // ---------------------------------------------------------------- the folder browser
  function fsUrl(path, hidden) {
    const q = [];
    if (path) q.push("path=" + encodeURIComponent(path));
    if (hidden) q.push("hidden=1");
    return "/api/fs" + (q.length ? "?" + q.join("&") : "");
  }

  function sizeText(n) {
    if (typeof n !== "number" || !isFinite(n)) return "";
    const u = ["B", "KiB", "MiB", "GiB", "TiB"];
    let v = n, i = 0;
    while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
    return (i ? v.toFixed(1) : String(v)) + " " + u[i];
  }

  // the rows a reply lists (DOM-free): folders first as the server sent them; greyed rows carry no action
  function fsRows(reply) {
    const d = reply || {};
    return (Array.isArray(d.entries) ? d.entries : []).filter((e) => e && typeof e === "object").map((e) => ({
      name: String(e.name || ""), kind: String(e.kind || "other"), size: sizeText(e.size),
      enter: Boolean(e.enter && typeof e.path === "string"), choose: Boolean(e.choose && typeof e.path === "string"),
      path: typeof e.path === "string" ? e.path : null, note: e.note ? String(e.note) : "" }));
  }

  function fsFooter(reply) {
    const d = reply || {};
    const parts = [];
    if (d.more) parts.push(d.more + " more not shown: type the path");
    if (d.cut) parts.push("listing cut after " + d.scanned + " entries: type the path");
    return parts.join(" · ");
  }

  const FS_HINT = "Lists one folder at a time on this machine (nothing is read from the files). macOS may ask once whether " +
    "this terminal may read Desktop, Documents or Downloads. mll's home folder and the open catalogue are never offered.";

  // opts: {fill(path), close, start, readOnly}; mounts in `box` (browser only). 0.28.0 (review m5): readOnly =
  // folders open, nothing is chosen (no Use this folder, files shown as text) and a refused start folder shows the refusal
  function browsePane(box, opts) {
    const ro = Boolean(opts && opts.readOnly);
    const h = M.el;
    const st = { path: null, hidden: false, reply: null };
    async function go(path, first) {
      const r = await M.api("GET", fsUrl(path, st.hidden));
      if (!box.isConnected) return;
      if (r.status !== 200 && first && path && !ro) return go(null, false);       // a typed file or a refused start: the home folder
      if (r.status !== 200) { paint(r.data && r.data.error ? String(r.data.error) : "HTTP " + r.status); return; }
      st.reply = r.data; st.path = r.data.path;
      paint("");
    }
    function paint(err) {
      M.clear(box);
      const d = st.reply || {};
      const rows = fsRows(d);
      box.append(h("div", { class: "fs-body" }, h("div", { class: "fs-head" },
        h("code", { class: "fs-path", text: M.show(d.path || "", 600) }),
        h("button", { type: "button", class: "tiny-btn", text: "↑ Up", disabled: !d.parent, onclick: () => go(d.parent) }),
        switchNode(h, { checked: st.hidden, text: "show hidden", onchange: (on) => { st.hidden = on; go(st.path); } }),
        ro ? null : h("button", { type: "button", class: "small-btn", text: "Use this folder", disabled: !d.path || d.choosable === false,
                      title: d.choosable === false ? "contains mll's own home folder: choose the model's own folder" : undefined,
                      onclick: () => { opts.fill(d.path); opts.close(); } }),
        h("button", { type: "button", class: "tiny-btn", text: "Close", onclick: () => opts.close() })),
        err ? h("p", { class: "bad small", text: M.show(err, 300) }) : null,
        d.choosable === false && !ro ? h("p", { class: "muted small", text: "This folder contains mll's own home folder, so it cannot be scanned as a whole: open the model's own folder." }) : null,
        h("ul", { class: "fs-list", role: "list" }, rows.map((e) => h("li", { class: "fs-" + e.kind + (e.enter || e.choose ? "" : " greyed") },
          e.enter || (e.choose && !ro)
            ? h("button", { type: "button", class: "linkish", text: (e.kind === "folder" || (e.kind === "link" && e.enter) ? "▸ " : "") + M.show(e.name, 300),
                            title: e.enter ? "open this folder" : "use this file",
                            onclick: () => { if (e.enter) go(e.path); else { opts.fill(e.path); opts.close(); } } })
            : h("span", { text: M.show(e.name, 300) }),
          h("span", { class: "muted small", text: [e.kind === "file" ? e.size : e.kind, e.note].filter(Boolean).join(" · ") })))),
        rows.length ? null : h("p", { class: "muted small", text: d.path ? "(empty)" : "" }),
        fsFooter(d) ? h("p", { class: "muted small", text: fsFooter(d) }) : null,
        h("p", { class: "muted small", text: FS_HINT })));        // one node: DOM append would print a null
    }
    return go(opts.start || null, true);
  }

  // a path input with Browse… beside it; the pane opens under it (one at a time per field)
  function pathField(h, id, attrs) {
    const input = h("input", Object.assign({ type: "text", id, autocomplete: "off" }, attrs || {}));
    const pane = h("div", { class: "fs-pane", id: id + "-fs", hidden: true });
    const fill = (p) => { input.value = p; input.dispatchEvent(new Event("input", { bubbles: true })); };
    const close = () => { pane.hidden = true; M.clear(pane); };
    const btn = h("button", { type: "button", class: "small-btn", text: "Browse…", "aria-controls": id + "-fs",
                              onclick: () => { if (!pane.hidden) { close(); return; } pane.hidden = false;
                                               const v = input.value.trim(); browsePane(pane, { fill, close, start: v.startsWith("/") ? v : null }); } });
    return h("div", { class: "path-field" }, h("div", { class: "row" }, input, btn), pane);
  }

  const out = { HOST_INTERVAL, switchNode, radioNode, switchKeeps, isOn, setOn, toggleSwitch, sliderSpec, sliderValue, sliderText, sliderNode, readSlider,
                setSlider, resetSlider, paintSlider, fsUrl, fsRows, fsFooter, sizeText, browsePane, pathField, FS_HINT };
  M.widgets = out;
  if (typeof module !== "undefined") module.exports = out;
})(typeof window !== "undefined" ? window : globalThis);
