// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.53.0 (plan): the Settings panel behind the hex bolt at the top
// right of every view. Its rail lists Look (theme, skin), Running (Plan first, the default probe intensity), one entry per
// skin with options (skins.js) and, under Plugins, one entry per plugin that declares settings (core 0.67.0:
// `settings() -> list[plugin_api.Setting]`; GET /api/settings, POST /api/settings/set). A plugin gives data only: every label
// and help text goes through textContent. The panel is not modal, so a change shows in the page behind it. While focus is in
// it, page-wide keys do nothing except t and `,` (keys.js, the Map's help and the 3D skin ask `hasFocus`).
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};
  const NARROW_CHOICES = 4;                     // up to this many choices are buttons, more are a list

  // ---------------------------------------------------------------- DOM-free parts
  // [{id, label, group, kind: "page"|"skin"|"plugin", ref}] in rail order
  function sections(skins, doc) {
    const out = [{ id: "look", label: "Look", kind: "page" }, { id: "running", label: "Running", kind: "page" }];
    for (const s of skins || []) if (Array.isArray(s.options) && s.options.length) out.push({ id: "skin-" + s.id, label: s.label, kind: "skin", ref: s });
    for (const p of (doc && doc.plugins) || []) out.push({ id: "plugin-" + p.name, label: p.label || p.name, group: "Plugins", kind: "plugin", ref: p });
    return out;
  }

  // the tab a key moves to in a vertical tablist, or -1
  function railKey(key, index, count) {
    if (!count) return -1;
    if (key === "ArrowDown" || key === "ArrowRight") return (index + 1) % count;
    if (key === "ArrowUp" || key === "ArrowLeft") return (index - 1 + count) % count;
    return key === "Home" ? 0 : key === "End" ? count - 1 : -1;
  }

  // what a number or text box sends: {value} or {error}
  function boxValue(item, raw) {
    if (item.kind !== "number") return { value: raw };
    const t = String(raw).trim(), n = Number(t);
    if (!t || !Number.isFinite(n)) return { error: item.label + ": type a number." };
    return { value: n };
  }

  function rangeText(item) {
    const lo = item.min, hi = item.max, has = (v) => v !== null && v !== undefined;
    return has(lo) && has(hi) ? lo + " to " + hi : has(lo) ? "at least " + lo : has(hi) ? "at most " + hi : "";
  }

  // one plugin setting as a row. o: {id, disabled, onSet(value), onReset(), onError(text)}
  function rowNode(h, item, o) {
    const label = String(item.label), hid = o.id + "-help", range = item.kind === "number" ? rangeText(item) : "";
    const help = [item.help, range ? "(" + range + ")" : ""].filter(Boolean).join(" ");
    let ctl;
    if (item.kind === "switch") ctl = M.widgets.switchNode(h, { id: o.id, checked: item.value === true, label, onchange: (on) => o.onSet(on) });
    else if (item.kind === "choice" && item.choices.length <= NARROW_CHOICES)
      ctl = M.widgets.radioNode(h, { label, items: item.choices, current: item.value, disabled: o.disabled, onPick: (v) => { if (v !== item.value) o.onSet(v); } });
    else if (item.kind === "choice")
      ctl = h("select", { id: o.id, "aria-label": label, onchange: (ev) => o.onSet(ev.currentTarget.value) },
        item.choices.map((c) => h("option", { value: c.value, text: c.label, selected: c.value === item.value })));
    else ctl = h("input", { id: o.id, type: item.kind === "number" ? "number" : "text", "aria-label": label, value: String(item.value), "data-was": String(item.value),
      min: item.kind === "number" && item.min !== null ? String(item.min) : undefined, max: item.kind === "number" && item.max !== null ? String(item.max) : undefined,
      step: item.kind === "number" ? (item.whole ? "1" : "any") : undefined, maxlength: item.kind === "text" ? "200" : undefined, autocomplete: "off", spellcheck: "false",
      onchange: (ev) => {
        const got = boxValue(item, ev.currentTarget.value);
        if (got.error) { ev.currentTarget.value = String(item.value); o.onError(got.error); } else if (got.value !== item.value) o.onSet(got.value);
      } });
    if (o.disabled && ctl) { if (ctl.props) ctl.props.disabled = true; else if ("disabled" in ctl) ctl.disabled = true; }
    if (help && ctl) { if (ctl.props) ctl.props["aria-describedby"] = hid; else ctl.setAttribute("aria-describedby", hid); }
    const wide = item.kind !== "switch";
    return h("div", { class: "set-row" + (wide ? " stack" : ""), "data-key": item.key },
      h("div", {}, h("strong", { text: label }), item.changed && !o.disabled ? h("button", { type: "button", class: "tiny-btn", text: "↺", title: "back to the default",
        "aria-label": "reset " + label + " to the default", onclick: () => o.onReset() }) : null,
        help ? h("p", { id: hid, class: "muted small", text: help }) : null),
      h("div", {}, ctl));
  }

  // one skin option as a row
  function skinRow(h, skin, opt, o) {
    return h("div", { class: "set-row stack", "data-key": opt.id },
      h("div", {}, h("strong", { text: opt.label }), opt.help ? h("p", { class: "muted small", text: opt.help }) : null),
      h("div", {}, M.widgets.radioNode(h, { label: opt.label, items: opt.choices.map((c) => ({ value: c[0], label: c[1] })), current: M.skins.option(skin.id, opt.id),
        onPick: (v) => o.onPick(v) })));
  }

  function problemText(p) {
    return "Plugin settings show their defaults and cannot be saved: " + p.path + " cannot be used (" + p.reason + "). Repair or remove that file, then open Settings again.";
  }

  // ---------------------------------------------------------------- the panel (browser only)
  const st = { doc: null, view: null, section: "look", busy: false, ask: 0 };
  const $ = (id) => (st.doc ? st.doc.getElementById(id) : null);
  function isOpen() { const p = $("settings"); return Boolean(p) && !p.hidden; }
  function hasFocus() { return isOpen() && $("settings").contains(st.doc.activeElement); }
  function say(text, bad) { const s = $("settings-status"); if (s) { s.textContent = text || ""; s.classList.toggle("bad", Boolean(bad)); } }

  // focus stays on the same control when its row is drawn again
  function keepFocus(box, draw, only) {
    const a = st.doc.activeElement, row = box.contains(a) ? a.closest("[data-key]") : null, key = row && row.getAttribute("data-key");
    draw();
    if (!key || (only && key !== only)) return;
    const now = Array.from(box.querySelectorAll("[data-key]")).find((r) => r.getAttribute("data-key") === key);
    const t = now && (now.querySelector("[role=radio][aria-checked=true]") || now.querySelector("input, select, [role=switch]"));
    if (t) t.focus(); else $("settings").focus();
  }

  // a skin's line under the choice: what it is, who made it, or why it cannot be used
  function skinText(s) {
    return s.label + ": " + [s.title, s.author ? "by " + s.author : "", s.broken ? "cannot be used, " + s.broken : ""].filter(Boolean).join("; ") + ".";
  }
  function paintSkins() { paintSkin("app"); paintSkin("new"); }
  function paintSkin(scope) {
    const box = $(scope === "app" ? "set-appskin" : "set-skin");
    if (!box || !M.skins) return;
    const list = M.skins.all(scope), now = M.skins.byId(M.skins.current(scope), scope), row = box.closest(".set-row");
    row.hidden = list.length < 2;
    $(box.id + "-help").textContent = skinText(now) + list.filter((s) => s.broken && s !== now).map((s) => " " + skinText(s)).join("");
    const pick = async (id) => {
      const why = await M.skins.choose(id, scope);
      say(why, Boolean(why));
      const back = !hasFocus() || box.contains(st.doc.activeElement);
      paintSkin(scope);
      const b = box.querySelector("[aria-checked=true]") || box.querySelector("select");
      if (b && back && isOpen()) b.focus();
    };
    const items = list.map((s) => ({ value: s.id, label: s.label, title: skinText(s) }));
    M.clear(box).append(items.length <= NARROW_CHOICES ? M.widgets.radioNode(M.el, { label: row.querySelector("strong").textContent, current: now.id, items, onPick: pick }) :
      M.el("select", { id: box.id + "-pick", "aria-label": row.querySelector("strong").textContent, onchange: (ev) => pick(ev.currentTarget.value) },
        list.map((s) => M.el("option", { value: s.id, text: s.label, selected: s === now, disabled: s.broken ? true : undefined }))));
  }

  function skinPane(box, s) {
    const draw = () => M.clear(box).append(...s.options.map((o) => skinRow(M.el, s, o, { onPick: (v) => { M.skins.setOption(s.id, o.id, v); say(""); keepFocus(box, draw); } })));
    draw();
  }

  function pluginPane(box, p) {
    const problem = st.view && st.view.problem;
    const row = (item) => rowNode(M.el, item, { id: "set-" + p.name + "-" + item.key, disabled: Boolean(problem), onError: (t) => say(t, true),
      onSet: (value) => send(item, { plugin: p.name, key: item.key, value }), onReset: () => send(item, { plugin: p.name, key: item.key, reset: true }) });
    // only the saved row is drawn again: the press that left a box may be on another row's control right now
    const redraw = (item) => {
      const old = Array.from(box.children).find((r) => r.getAttribute("data-key") === item.key);
      if (old) keepFocus(box, () => old.replaceWith(row(item)), item.key);
    };
    const draw = () => {
      M.clear(box).append(M.el("p", { class: "muted small", text: (p.label || p.name) + (p.version ? " " + p.version : "") + ". Used from its next command on." }));
      if (problem) box.append(M.el("p", { class: "warn small set-warn", text: problemText(problem) }));
      box.append(...p.settings.map(row));
    };
    // changes are sent one after the other, so an earlier reply never overwrites a later choice
    const send = (item, body) => {
      const go = async () => {
        const r = await M.api("POST", "/api/settings/set", body);
        if (r.status === 200) { item.value = r.data.value; item.changed = item.value !== item.default; say(item.label + ": saved"); }
        else say(M.show((r.data && r.data.error) || "not saved", 400), true);
        if (box.isConnected) redraw(item);
      };
      st.queue = (st.queue || Promise.resolve()).then(go, go);
      return st.queue;
    };
    draw();
  }

  function show(id) {
    const list = sections(M.skins ? M.skins.all("app").concat(M.skins.all()) : [], st.view), cur = list.some((s) => s.id === id) ? id : "look";
    st.section = cur;
    const rail = $("settings-tabs"), more = $("settings-more");
    const nodes = [];
    let group = null;
    list.forEach((s) => {
      if (s.group && s.group !== group) nodes.push(M.el("div", { class: "set-group", role: "presentation", text: s.group }));
      group = s.group || group;
      const on = s.id === cur;
      nodes.push(M.el("button", { type: "button", role: "tab", id: "set-tab-" + s.id, "aria-selected": on ? "true" : "false", "aria-controls": s.kind === "page" ? "set-" + s.id : "settings-pane",
        tabindex: on ? "0" : "-1", text: s.label, title: s.label, onclick: () => pick(s.id) }));
    });
    M.clear(rail).append(...nodes);
    $("set-look").hidden = cur !== "look";
    $("set-running").hidden = cur !== "running";
    M.clear(more);
    const s = list.find((x) => x.id === cur);
    if (s.kind !== "page") {
      const box = M.el("div", { id: "settings-pane", role: "tabpanel", "aria-labelledby": "set-tab-" + cur });
      more.append(box);
      if (s.kind === "skin") skinPane(box, s.ref); else pluginPane(box, s.ref);
    }
    if (cur === "look") paintSkins();
    if (cur === "running" && M.intensity) M.intensity.mountDefault($("set-intensity"));
    // the document is there and no plugin has settings; an older core or a failed read says why instead
    const none = $("settings-noplugins"), v = st.view;
    none.hidden = !v || v.plugins.length > 0;
    if (v) none.textContent = v.reason ? "Plugins: " + v.reason : "No installed plugin has settings.";
  }
  function pick(id) { say(""); show(id); const t = $("set-tab-" + st.section); if (t) t.focus(); }

  async function load() {
    const mine = ++st.ask, r = await M.api("GET", "/api/settings");
    if (mine !== st.ask || !isOpen()) return;
    const had = hasFocus() ? st.doc.activeElement.id : null;
    st.view = r.status === 200 && Array.isArray(r.data.plugins) ? r.data : { plugins: [], reason: M.show((r.data && r.data.error) || "not read", 200) };
    show(st.section);
    // the rail is drawn again: focus goes back to where it was
    if (had && !hasFocus()) ($(had) || $("set-tab-" + st.section) || $("settings")).focus();
  }

  function place() {
    const p = $("settings"), top = Math.max(0, Math.round($("top").getBoundingClientRect().bottom));
    p.style.top = top + "px";
    p.style.maxHeight = "calc(100vh - " + top + "px)";
  }

  function open(section) {
    if (!$("settings")) return;
    const p = $("settings");
    p.hidden = false;
    place();
    $("settings-btn").setAttribute("aria-expanded", "true");
    say("");
    show(section || st.section);
    ($("set-tab-" + st.section) || p).focus();
    load();
  }
  function close(focusButton) {
    if (!isOpen()) return;
    // a box edited but not left yet is saved (its change event) while the panel is still there
    const a = st.doc.activeElement;
    if (hasFocus() && typeof a.blur === "function") a.blur();
    $("settings").hidden = true;
    $("settings-btn").setAttribute("aria-expanded", "false");
    if (focusButton) $("settings-btn").focus();
  }
  function toggle() { if (isOpen()) close(true); else open(); }

  function init(doc, win) {
    st.doc = doc || document;
    const w = win || window, p = $("settings"), btn = $("settings-btn");
    if (!p || !btn) return;
    btn.addEventListener("click", toggle);
    $("settings-close").addEventListener("click", () => close(true));
    if (M.skins) {
      M.skins.onChoose((id, scope) => { if (isOpen() && st.section === "look") paintSkin(scope); });
      // a skin that arrives while the panel is open is listed at once, and focus stays where it was
      M.skins.onRegister(() => {
        if (!isOpen()) return;
        if (st.section.startsWith("plugin-")) return;          // a box may be half typed: the rail follows at the next pick
        const had = hasFocus() ? st.doc.activeElement.id : null;
        show(st.section);
        if (had !== null && !hasFocus()) ($(had) || $("set-tab-" + st.section) || p).focus();
      });
    }
    p.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape" && !ev.ctrlKey && !ev.metaKey && !ev.altKey) {
        ev.preventDefault(); ev.stopPropagation();
        const t = ev.target;                                       // Esc drops what was typed and not kept yet
        if (t && t.getAttribute && t.getAttribute("data-was") !== null) t.value = t.getAttribute("data-was");
        close(true);
        return;
      }
      if (!ev.target.closest || !ev.target.closest("#settings-tabs") || ev.ctrlKey || ev.metaKey || ev.altKey) return;
      const tabs = Array.from($("settings-tabs").querySelectorAll("[role=tab]")), i = railKey(ev.key, tabs.indexOf(ev.target), tabs.length);
      if (i < 0) return;
      ev.preventDefault(); ev.stopPropagation();
      pick(tabs[i].id.slice("set-tab-".length));
    });
    // Esc closes an open panel from the header's switches too, not the console; focus stays on the switch
    for (const id of ["top-theme", "top-planfirst"]) if ($(id)) $(id).addEventListener("keydown", (ev) => {
      if (ev.key !== "Escape" || ev.ctrlKey || ev.metaKey || ev.altKey || !isOpen()) return;
      ev.preventDefault(); ev.stopPropagation();
      close(false);
    });
    p.addEventListener("click", (ev) => { if (ev.target.closest && ev.target.closest("a[href]")) close(false); });
    st.doc.addEventListener("pointerdown", (ev) => {
      // the header's two switches show in the panel too, so a press on one leaves it open
      if (isOpen() && ![p, btn, $("top-theme"), $("top-planfirst")].some((n) => n && n.contains(ev.target))) close(false);
    }, true);
    w.addEventListener("hashchange", () => close(false));
    w.addEventListener("resize", () => { if (isOpen()) place(); });
  }

  const out = { sections, railKey, boxValue, rangeText, rowNode, skinRow, skinText, problemText, isOpen, hasFocus, open, close, toggle, init };
  M.settings = out;
  if (typeof module !== "undefined") module.exports = out;
})(typeof window !== "undefined" ? window : globalThis);
