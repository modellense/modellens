// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// Context menus (right click, Shift-F10 or the menu key): one menu at a time, built with el()/textContent only.
// Items: {label, run, hint?, disabled?, danger?, checked?} | {sep: true} | {heading: text}. Keyboard: ↑/↓ Home/End move,
// Enter/Space choose, a letter jumps, Esc/Tab close. Nothing in a menu sends a request by itself while Plan first is on
//: Show runs in the console; request commands put their plan in the console (Run in the shell bar) and
// removal its dry run (Remove there), through the shell line's routes and the server's checks.
// Owner decision 2026-12-07 ("All of them, keys included"): with Plan first off, Probe, Drift and Evaluate
// from a menu, the Map side panel, a Map key, the multi-select and the endpoint line run in one press (shell.consoleRun
// asks for Run now through advanced.withSkip; a probe runs its keyless check first); the server still stops at the plan on a warning, an unbounded or
// large plan, more than one credential origin or a busy slot. Removal always keeps its dry run.
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};
  let open = null;            // {box, back, onDoc, onWin}

  // 0.12.0: the per-model command list the menus and the map's side panel use (was tab_actions.js, whose tab is gone)
  // [label, command path, values builder, kinds]
  const ACTIONS = [
    ["Probe", ["probe"], (m) => ({ base_url: m.location, model: m.model_hint, style: m.api_style }), ["endpoint"]],
    ["Evaluate", ["evaluate"], (m) => ({ target: m.model_id }), ["endpoint", "file"]],
    ["Run drift", ["drift"], (m) => ({ pid: m.model_id }), ["endpoint"]],
    ["Inspect (form)", ["inspect"], (m) => ({ target: m.model_id }), ["file"]],
    ["Show", ["show"], (m) => ({ pid: m.model_id }), ["endpoint", "file"]],
    ["Remove from the catalogue (dry run first)", ["remove"], (m) => ({ model_ids: [m.model_id] }), ["endpoint", "file"]],
  ];

  // 0.19.0: "Probe with prompts…" opens New → Endpoint → Guided at the custom-prompts step, filled
  // from the stored profile (target, model, style, auth header, guardrail level, the last prompt set); nothing is sent
  // from the menu: the wizard's Plan is the form's plan → confirm
  const GUIDED = ["Probe with prompts…", ["probe"], ["endpoint"]];
  async function openGuided(m) {
    const r = await M.api("GET", "/api/model/" + m.model_id);
    if (r.status !== 200 || !M.wizard || !M.newAnalysis) return null;
    const pre = M.wizard.prefillFromProfile(r.data);
    M.newAnalysis.openGuided(pre);
    return pre;
  }

  // drop empty sections: no leading/trailing/double separators, no heading directly before a separator or the end
  function tidy(items) {
    const out = [];
    for (const it of (items || []).flat(Infinity)) {
      if (!it) continue;
      if (it.sep && (!out.length || out[out.length - 1].sep)) continue;
      out.push(it);
    }
    while (out.length && out[out.length - 1].sep) out.pop();
    return out.filter((it, i) => !(it.heading !== undefined && (i === out.length - 1 || out[i + 1].sep)));
  }

  // clamp a w×h box at (x, y) into a vw×vh viewport (opens up/left when there is no room below/right)
  function placeAt(x, y, w, h, vw, vh) {
    const px = x + w > vw - 4 ? Math.max(4, x - w) : x;
    const py = y + h > vh - 4 ? Math.max(4, Math.min(y - h, vh - h - 4)) : y;
    return [Math.round(px), Math.round(py)];
  }

  function close(refocus) {
    if (!open) return;
    const o = open; open = null;
    document.removeEventListener("pointerdown", o.onDoc, true);
    document.removeEventListener("wheel", o.onDoc, true);
    root.removeEventListener("blur", o.onWin);
    root.removeEventListener("resize", o.onWin);
    root.removeEventListener("hashchange", o.onWin);
    o.box.remove();
    if (refocus !== false && o.back && o.back.isConnected && typeof o.back.focus === "function") o.back.focus({ preventScroll: true });
  }

  function isOpen() { return Boolean(open && open.box.isConnected); }

  // open(x, y, items, {label}) at client coordinates
  function show(x, y, items, opts) {
    close(false);
    const { el } = M;
    const list = tidy(items);
    if (!list.length) return null;
    const back = document.activeElement;
    const box = el("div", { class: "ctx-menu", role: "menu", "aria-label": (opts && opts.label) || "context menu", tabindex: "-1" });
    const buttons = [];
    for (const it of list) {
      if (it.sep) { box.append(el("div", { class: "ctx-sep", role: "separator" })); continue; }
      if (it.heading !== undefined) { box.append(el("div", { class: "ctx-head", text: M.show(it.heading, 80) })); continue; }
      const role = it.checked === undefined ? "menuitem" : "menuitemcheckbox";
      const b = el("button", { type: "button", role, tabindex: "-1", class: "ctx-item" + (it.danger ? " danger" : ""),
                               disabled: it.disabled, "aria-checked": it.checked === undefined ? undefined : (it.checked ? "true" : "false"),
                               title: it.title },
        el("span", { class: "ctx-check", "aria-hidden": "true", text: it.checked ? "✓" : "" }),
        el("span", { class: "ctx-label", text: it.label }),
        it.hint ? el("kbd", { class: "ctx-hint", text: it.hint }) : null);
      b.addEventListener("click", () => { if (it.disabled) return; close(); try { it.run(); } catch (e) { /* an action that fails leaves the page as it was */ } });
      b.addEventListener("pointermove", () => { if (!it.disabled) b.focus({ preventScroll: true }); });
      if (!it.disabled) buttons.push(b);
      box.append(b);
    }
    box.addEventListener("keydown", (ev) => onKey(ev, buttons));
    box.addEventListener("contextmenu", (ev) => ev.preventDefault());
    document.body.append(box);
    const r = box.getBoundingClientRect();
    const [px, py] = placeAt(x, y, r.width, r.height, root.innerWidth, root.innerHeight);
    box.style.left = px + "px"; box.style.top = py + "px";
    const onDoc = (ev) => { if (!box.contains(ev.target)) close(false); };
    const onWin = () => close(false);
    document.addEventListener("pointerdown", onDoc, true);
    document.addEventListener("wheel", onDoc, true);
    root.addEventListener("blur", onWin);
    root.addEventListener("resize", onWin);
    root.addEventListener("hashchange", onWin);
    open = { box, back, onDoc, onWin };
    (buttons[0] || box).focus({ preventScroll: true });
    return box;
  }

  function onKey(ev, buttons) {
    ev.stopPropagation();                      // the page's keys (Esc = console, j/k, map keys) never see menu keys
    const i = buttons.indexOf(document.activeElement);
    const go = (j) => { if (buttons.length) buttons[(j + buttons.length) % buttons.length].focus({ preventScroll: true }); };
    const k = ev.key;
    if (k === "Escape") { ev.preventDefault(); close(); }
    else if (k === "Tab") { ev.preventDefault(); close(); }
    else if (k === "ArrowDown") { ev.preventDefault(); go(i + 1); }
    else if (k === "ArrowUp") { ev.preventDefault(); go(i < 0 ? -1 : i - 1); }
    else if (k === "Home") { ev.preventDefault(); go(0); }
    else if (k === "End") { ev.preventDefault(); go(-1); }
    else if (k === "Enter" || k === " ") { ev.preventDefault(); if (i >= 0) buttons[i].click(); }
    else if (k.length === 1 && /\S/.test(k)) {
      const lc = k.toLowerCase();
      for (let s = 1; s <= buttons.length; s++) {
        const b = buttons[(Math.max(i, 0) + s) % buttons.length];
        if ((b.querySelector(".ctx-label").textContent || "").toLowerCase().startsWith(lc)) { b.focus({ preventScroll: true }); break; }
      }
    }
  }

  // where a menu opened from the keyboard goes: below the middle of an element
  function anchorOf(node) {
    const r = node.getBoundingClientRect();
    return [r.left + Math.min(r.width / 2, 40), r.top + Math.min(r.height, 40)];
  }
  // a contextmenu event from the keyboard (Shift-F10, the menu key) carries no pointer position
  function fromKeyboard(ev) { return ev.button === -1 || (ev.clientX === 0 && ev.clientY === 0); }

  function copy(text) { if (navigator.clipboard) navigator.clipboard.writeText(String(text)); }
  // 0.28.0: the menu heading's text through core's M.displayName (the label "public listing" before the family)
  function displayName(m) { return M.displayName(m, (m && (m.family || m.model_id)) || "").text; }

  // the values the Advanced forms get for one model (probe needs the stored URL, model and style)
  async function valuesFor(m, path, build) {
    let full = m;
    if (path[0] === "probe") {
      const r = await M.api("GET", "/api/model/" + m.model_id);
      if (r.status !== 200) return null;
      full = r.data;
    }
    const vals = build(full);
    for (const k of Object.keys(vals)) if (vals[k] === null || vals[k] === undefined || vals[k] === "") delete vals[k];
    return vals;
  }
  // the Advanced form for one model, prefilled
  async function openForm(ctx, m, path, build) {
    const vals = await valuesFor(m, path, build);
    if (vals) ctx.advanced(path, vals);
  }
  // the same command in the console: route = run | plan | remove
  const ROUTE_OF = { show: "run", probe: "plan", drift: "plan", evaluate: "plan", remove: "remove",
                     endpoints: "run" };      // 0.15.0: Look up from the map panel; 0.34.2 (review n1): keyless, it runs at once
  async function runInConsole(m, path, build) {
    const vals = await valuesFor(m, path, build);
    if (vals && M.consoleRun) return M.consoleRun(path, vals, ROUTE_OF[path[0]] || "plan");
    return null;
  }

  // the menu sections every view shares for one model; o: {ctx, sel (the selected model's ID), modify, onMap}
  const TAB_ITEMS = ["evidence", "history", "weights", "chat"];
  const FORM_ITEMS = ["show", "probe", "drift", "evaluate"];      // refine: inline editing in Overview (2026-11-29)
  function modelItems(m, o) {
    const id = m.model_id, ctx = o.ctx;
    const tabs = M.tabsFor ? M.tabsFor(m.kind, Boolean(o.modify), m.opaque === true) : [];
    const go = (tab) => () => { location.hash = M.modelHash(id, tab); };
    const sel = o.sel && o.sel !== id ? o.sel : null;
    const actions = ACTIONS.filter((a) => a[3].includes(m.kind));
    // 0.34.2 (.3, m4): read from the Plan first switch when the menu or row is drawn
    const RB = M.runButton, pf = !RB || RB.current() !== false;
    const t = (what) => (RB ? RB.actionTitle(what) : "Puts the " + what + " plan in the console; nothing is sent until you press Run there");
    const LABELS = { show: ["Show", "Runs mll show for this model in the console"],
                     probe: [pf ? "Plan a probe" : "Probe", t("probe")],
                     drift: [pf ? "Plan a drift check" : "Run drift", t("drift")],
                     evaluate: [pf ? "Plan an evaluation" : "Evaluate", t("evaluate")] };
    const SHORT = { show: "Show", probe: "Probe", drift: "Drift", evaluate: "Evaluate" };
    const form = (a) => ({ label: (LABELS[a[1][0]] || [a[0]])[0], cmd: a[1][0], short: SHORT[a[1][0]], hint: a[1][0] === "show" || !pf ? undefined : "plan",
                           run: () => runInConsole(m, a[1], a[2]), title: (LABELS[a[1][0]] || [, ""])[1] });
    return {
      open: [{ label: "Open", hint: o.onMap ? "↵" : undefined, run: go("overview") },
             tabs.filter((t) => TAB_ITEMS.includes(t.id)).map((t) => ({ label: "Open " + t.label, hint: String(t.n), run: go(t.id) }))],
      compare: sel ? [{ label: "Compare with " + (o.selLabel ? M.nameText(o.selLabel, 30) : M.show(o.selName || sel, 30)), run: () => { location.hash = M.compareHash(sel, id); } }] : [],
      forms: FORM_ITEMS.map((p) => actions.find((a) => a[1][0] === p)).filter(Boolean).map(form),
      copy: [{ label: "Copy ID", run: () => copy(id) }, m.location ? { label: m.kind === "endpoint" ? "Copy URL" : "Copy path", run: () => copy(m.location) } : null],
      guided: GUIDED[2].includes(m.kind) ? [{ label: GUIDED[0], cmd: "guided",
        title: "Opens the guided probe at its custom-prompts step with this profile's settings; nothing is sent until you plan and press Run",
        run: () => openGuided(m) }] : [],
      // 0.34.1: Chat right after Evaluate in the map panel's action row only (actionRow);
      // not a forms item, so the menus keep "Open Chat"; it only opens the Chat tab (no request, no plan)
      chat: tabs.some((t) => t.id === "chat") ? [{ label: "Chat", cmd: "chat", run: go("chat"),
        title: "Opens the Chat tab; nothing is sent until you send a message there" }] : [],
      more: [{ label: "Commands…", title: "Opens Commands: every command's full form", run: () => { location.hash = "#/commands"; } }],
      remove: actions.filter((a) => a[1][0] === "remove").map((a) => ({ label: "Remove from the catalogue…", danger: true, hint: "dry run",
        title: "Puts the removal dry run in the console; nothing is removed until you press Remove there", run: () => runInConsole(m, a[1], a[2]) })),
    };
  }

  const out = { ACTIONS, GUIDED, openGuided, show, close, isOpen, tidy, placeAt, anchorOf, fromKeyboard, modelItems, copy, displayName, openForm, runInConsole, valuesFor, ROUTE_OF };
  M.ctxMenu = out;
  if (typeof module !== "undefined") module.exports = { tidy, placeAt };
})(typeof window !== "undefined" ? window : globalThis);
