// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.2.0: Advanced, the 0.1.0 form-per-command page moved here unchanged in behaviour (same routes, same
// server checks). Builds every element with createElement/textContent; never parses HTML from data.
"use strict";
(function (root) {
const M = root.MLL = root.MLL || {};
const { el, $, clear, api } = M;

const state = { tree: [], models: [], endpoints: [], packs: [], lists: {}, form: null, check: null, plan: null, job: null,
                planEntry: null, versions: null, navClosed: null, navRows: [], navCursor: -1,   // 0.5.0
                keySet: null };                     // 0.17.0: MODELLENS_API_KEY set? (null = not known yet)
// 0.17.0: booleans are switches, ranged numbers sliders (widgets.js), path fields naming a model
// get Browse…, and probe's keyless check runs by itself when Plan is pressed (the tick and the button are gone)
const W = () => M.widgets;

// 0.2.4: a field's label. A model positional reads `target <metavar>` (brackets dropped), other
// positionals their metavar (the name upper-cased when click gives none), options `--opt METAVAR`; never the internal
// parameter name. Optional positionals say so in words (rendered as "(optional)"), not with [...]
function fieldLabel(f) {
  if (f.param === "argument") {
    const mv = String(f.metavar || String(f.name || "").toUpperCase()).replace(/[[\]]/g, "");
    return { text: (f.model ? "target " : "") + mv, optional: !f.required };
  }
  return { text: (f.opt || f.name) + (f.metavar ? " " + f.metavar : ""), optional: false };
}

// 0.2.4 (item 5): the values of a pick-list source (/api/reads/lists; packs from the packs read)
function listValues(st, source) {
  const v = source === "packs" ? st.packs : (st.lists || {})[source];
  return Array.isArray(v) ? v.filter((x) => typeof x === "string") : [];
}

// 0.19.2 (G5, review M2): a list field's widget. A strict list stays a select (only listed values); one whose list the
// server shortened (`dropped`: a name `scrub` would change, never sent) stays a select even when empty, never free text
// (typing the hidden name would put a secret-shaped value on a command line), and says so.
const DROPPED_HINT = "a listed name looked like a secret: use the terminal";
function listWidget(st, f) {
  const dropped = Array.isArray((st.lists || {}).dropped) && st.lists.dropped.includes(f.source);
  if (f.strict && (dropped || listValues(st, f.source).length)) return { kind: "select", hint: dropped ? DROPPED_HINT : "" };
  return { kind: "text", hint: "" };
}

function fillSelect(sel, values, keep) {
  clear(sel).append(el("option", { value: "", text: "(default)" }));
  for (const v of values) sel.append(el("option", { value: v, text: v }));
  if (keep && values.includes(keep)) sel.value = keep;
}

// command_tree() help text has its line breaks as visible "\\n" escapes (escape_control): shown as line breaks
function helpText(t) { return String(t || "").split("\\n").join("\n"); }

// ---------------------------------------------------------------- start page
async function showStart() {
  state.form = null;
  markActive();
  const main = clear($("main"));
  main.append(el("h2", { text: "Start" }));
  // 0.9.0 (review m1): the splash asks /api/start at DOMContentLoaded through one shared promise; while that
  // call is in flight the start page joins it (never a second concurrent capture → 429), else it asks as before
  const pending = typeof M.startPending === "function" ? M.startPending() : null;
  const r = await (pending || api("GET", "/api/start"));
  if (r.status !== 200) { main.append(el("p", { class: "bad", text: r.data.error })); return; }
  $("key-set").textContent = "MODELLENS_API_KEY set: " + (r.data.key_set ? "yes" : "no");
  state.keySet = Boolean(r.data.key_set);
  main.append(el("div", { class: "panel warn" }, el("strong", { text: "Warning: " }), r.data.warning));
  // 0.17.0 (review m1): the folder browser is an O3 extension too
  main.append(el("p", { class: "muted", text: FS_O3 }));
  main.append(el("p", {}, "MODELLENS_API_KEY set: ", el("strong", { text: r.data.key_set ? "yes" : "no" }),
    " (the key is never shown, sent to this page, or put on a command line)."));
  main.append(el("p", { class: "muted", text: "Pick a command on the left. Commands that send API requests are " +
    "always planned first: you see the stages, request counts, where credentials go and the cost estimate, and " +
    "nothing is sent until you confirm." }));
  // 0.5.0 (A2): the versions, from the in-process /api/tree (never the doctor capture)
  main.append(el("h3", { text: "Versions" }),
              el("table", { class: "kv versions" }, versionRows(state.versions).map(([k, v]) => el("tr", {}, el("th", { text: k }), el("td", {}, el("code", { text: v }))))),
              el("p", { class: "muted small", text: "Plugins without commands (exporters, reference-data sources) are not listed here; mll doctor below names them." }));
  main.append(el("h3", { text: "mll doctor" }), el("pre", { text: r.data.doctor }));
}

// 0.5.0 (A2): "ModelLens <core> · mll-gui <v>" for the logo's title, and the start page's rows (every value through show)
function versionTitle(v) {
  if (!v || typeof v !== "object") return "ModelLens";
  const parts = ["ModelLens" + (v.core !== null && v.core !== undefined ? " " + M.show(String(v.core), 40) : "")];
  if (v["mll-gui"] !== null && v["mll-gui"] !== undefined) parts.push("mll-gui " + M.show(String(v["mll-gui"]), 40));
  return parts.join(" · ");
}

function versionRows(v) {
  if (!v || typeof v !== "object") return [];
  const rows = [["ModelLens (core)", M.show(String(v.core === null || v.core === undefined ? "unknown" : v.core), 40)],
                ["mll-gui", M.show(String(v["mll-gui"]), 40)]];
  for (const [name, ver] of Object.entries(v.plugins || {})) {
    if (name !== "mll-gui") rows.push([M.show(name, 60), M.show(String(ver), 40)]);
  }
  return rows;
}

// ---------------------------------------------------------------- sidebar: 0.5.0 (A1) the folded command list
// Sections (Core, then each plugin heading), and inside each, commands sharing a first word with at least one other
// fold under that word with a count; everything else is a leaf. Keys name the section without its version, so an
// upgrade keeps the stored state.
const NAV_CLOSED_KEY = "mll-gui.advanced.closed";
const NAV_MAX_CLOSED = 500;

function sectionName(group) {
  const g = String(group || "");
  const m = /^(.*\S)\s+[0-9][0-9A-Za-z.+-]*$/.exec(g);
  return m ? m[1] : g;
}

function firstWord(label) { const i = String(label).indexOf(" "); return i > 0 ? String(label).slice(0, i) : null; }

// [{name, key, label, count, items: [{type: "fold", key, label, cmds} | {type: "cmd", cmd}]}]
function navSections(groups) {
  return (groups || []).map((g) => {
    const name = sectionName(g.group);
    const counts = {};
    for (const c of g.commands || []) { const w = firstWord(c.label); if (w) counts[w] = (counts[w] || 0) + 1; }
    const items = [], folds = {};
    for (const c of g.commands || []) {
      const w = firstWord(c.label);
      if (w && counts[w] >= 2) {
        if (!folds[w]) { folds[w] = { type: "fold", key: "f:" + name + "/" + w, label: w, cmds: [] }; items.push(folds[w]); }
        folds[w].cmds.push(c);
      } else items.push({ type: "cmd", cmd: c });
    }
    return { name, key: "s:" + name, label: String(g.group || ""), count: (g.commands || []).length, items };
  });
}

// the visible rows; the current form's section and fold are always open
function navTree(groups, closed, current) {
  const shut = closed || new Set();
  const rows = [];
  const leaf = (c, depth, text, sec) => rows.push({ type: "cmd", key: "c:" + sec + "/" + c.label, cmd: c, depth,
                                                     text, excluded: c.excluded || "", section: sec });
  for (const s of navSections(groups)) {
    const hasCur = current !== null && current !== undefined && s.items.some((it) =>
      it.type === "cmd" ? it.cmd.label === current : it.cmds.some((c) => c.label === current));
    const open = hasCur || !shut.has(s.key);
    rows.push({ type: "section", key: s.key, label: s.label, section: s.name, depth: 0, open, count: s.count });
    if (!open) continue;
    for (const it of s.items) {
      if (it.type === "cmd") { leaf(it.cmd, 1, it.cmd.label, s.name); continue; }
      const fcur = current !== null && current !== undefined && it.cmds.some((c) => c.label === current);
      const fopen = fcur || !shut.has(it.key);
      rows.push({ type: "fold", key: it.key, label: it.label, section: s.name, depth: 1, open: fopen, count: it.cmds.length });
      if (fopen) for (const c of it.cmds) leaf(c, 2, String(c.label).slice(it.label.length + 1), s.name);
    }
  }
  return rows;
}

function navDefaultClosed(groups) {
  const out = new Set();
  for (const s of navSections(groups)) {
    if (s.key !== "s:Core") out.add(s.key);
    for (const it of s.items) if (it.type === "fold") out.add(it.key);
  }
  return out;
}

// a missing, unreadable or malformed state = all closed except Core's top level
function loadNavClosed(storage, groups) {
  try {
    const raw = storage ? storage.getItem(NAV_CLOSED_KEY) : null;
    if (raw === null || raw === undefined) return navDefaultClosed(groups);
    const v = JSON.parse(raw);
    if (!Array.isArray(v)) return navDefaultClosed(groups);
    return new Set(v.filter((x) => typeof x === "string").slice(-NAV_MAX_CLOSED));
  } catch (e) { return navDefaultClosed(groups); }
}

function saveNavClosed(storage, closed) {
  if (!storage) return;
  try { storage.setItem(NAV_CLOSED_KEY, JSON.stringify(Array.from(closed).slice(-NAV_MAX_CLOSED))); } catch (e) { /* default next time */ }
}

// the catalogue's tree keys: ↑/↓ move, ←/→ close/open (or go to the parent / first child), Enter/Space toggle or open
function navKey(rows, i, key) {
  const r = rows[i];
  if (key === "ArrowDown") return { cursor: Math.min(rows.length - 1, i + 1) };
  if (key === "ArrowUp") return { cursor: Math.max(0, i - 1) };
  if (!r) return null;
  const fold = r.type !== "cmd";
  if (key === "ArrowRight") {
    if (fold && !r.open) return { toggle: r.key, open: true };
    return fold && i + 1 < rows.length ? { cursor: i + 1 } : null;
  }
  if (key === "ArrowLeft") {
    if (fold && r.open) return { toggle: r.key, open: false };
    for (let j = i - 1; j >= 0; j--) if (rows[j].type !== "cmd" && rows[j].depth < r.depth) return { cursor: j };
    return null;
  }
  if (key === "Enter" || key === " ") {
    if (fold) return { toggle: r.key, open: !r.open };
    return r.excluded ? null : { open: r.cmd };
  }
  return null;
}

function navStorage() { try { return root.localStorage; } catch (e) { return null; } }

function navRowId(i) { return "nv-" + i; }

function renderNavRow(h, r, i, st) {
  const cur = st && st.cursor ? " cur" : "";
  if (r.type !== "cmd") {
    return h("li", { class: "nrow " + r.type + cur, role: "treeitem", id: navRowId(i), "aria-level": String(r.depth + 1),
                     "aria-expanded": r.open ? "true" : "false", "data-key": r.key },
      h("span", { class: "tw", text: r.open ? "▾" : "▸" }), h("span", { class: "nl", text: M.show(r.label, 80) }),
      h("span", { class: "cnt", text: String(r.count) }));
  }
  const cls = ["nrow", "cmd", "d" + r.depth, r.excluded ? "excluded" : "", st && st.active ? "active" : ""].filter(Boolean).join(" ");
  return h("li", { class: cls + cur, role: "treeitem", id: navRowId(i), "aria-level": String(r.depth + 1),
                   "aria-selected": st && st.active ? "true" : "false", "data-key": r.key,
                   title: M.show(r.excluded || helpText(r.cmd.help).split("\n")[0] || r.cmd.label, 300) },
    h("span", { class: "nl", text: M.show(r.text, 80) }));
}

function renderNav() {
  const ul = $("nav-tree");
  if (!ul) return;
  if (!state.navClosed) state.navClosed = loadNavClosed(navStorage(), state.tree);
  state.navRows = navTree(state.tree, state.navClosed, state.form ? state.form.label : null);
  if (state.navCursor >= state.navRows.length) state.navCursor = state.navRows.length - 1;
  clear(ul);
  state.navRows.forEach((r, i) => ul.append(renderNavRow(el, r, i, {
    cursor: i === state.navCursor, active: Boolean(state.form) && r.type === "cmd" && r.cmd.label === state.form.label })));
  if (state.navCursor >= 0) ul.setAttribute("aria-activedescendant", navRowId(state.navCursor));
  else ul.removeAttribute("aria-activedescendant");
}

function navToggle(key, open) {
  state.navClosed.delete(key);
  if (!open) state.navClosed.add(key);
  saveNavClosed(navStorage(), state.navClosed);
  state.navCursor = state.navRows.findIndex((r) => r.key === key);
  renderNav();
  state.navCursor = state.navRows.findIndex((r) => r.key === key);
}

function navDo(a) {
  if (!a) return;
  if (a.toggle) return navToggle(a.toggle, a.open);
  if (a.open) { state.navCursor = state.navRows.findIndex((r) => r.type === "cmd" && r.cmd === a.open); return showForm(a.open); }
  if (a.cursor !== undefined) {
    state.navCursor = a.cursor;
    renderNav();
    const li = $(navRowId(a.cursor));
    if (li && li.scrollIntoView) li.scrollIntoView({ block: "nearest" });
  }
}

function onNavKey(ev) {
  if (ev.ctrlKey || ev.metaKey || ev.altKey) return;
  if (!["ArrowDown", "ArrowUp", "ArrowLeft", "ArrowRight", "Enter", " "].includes(ev.key)) return;
  ev.preventDefault();
  if (state.navCursor < 0) { navDo({ cursor: 0 }); return; }
  navDo(navKey(state.navRows, state.navCursor, ev.key));
}

function onNavClick(ev) {
  const li = ev.target.closest("li.nrow");
  if (!li) return;
  const i = state.navRows.findIndex((r) => r.key === li.getAttribute("data-key"));
  if (i < 0) return;
  state.navCursor = i;
  const r = state.navRows[i];
  if (r.type !== "cmd") navToggle(r.key, !r.open);
  else if (!r.excluded) showForm(r.cmd);
  else renderNav();
}

// the current form's section and fold stay open next time too
function openFoldsOf(label) {
  if (!state.navClosed) return;
  let changed = false;
  for (const s of navSections(state.tree)) {
    for (const it of s.items) {
      const hit = it.type === "cmd" ? it.cmd.label === label : it.cmds.some((c) => c.label === label);
      if (!hit) continue;
      for (const k of [s.key, it.type === "fold" ? it.key : null]) if (k && state.navClosed.delete(k)) changed = true;
    }
  }
  if (changed) saveNavClosed(navStorage(), state.navClosed);
}

function markActive() {
  if (state.form) openFoldsOf(state.form.label);
  renderNav();
}

async function loadLists() {
  if (M.reloadCatalogue) M.reloadCatalogue();         // 0.2.0 (N2): the catalogue pane follows every run
  const [m, e, p] = await Promise.all([api("GET", "/api/reads/models"), api("GET", "/api/reads/endpoints"),
                                       api("GET", "/api/reads/packs")]);
  state.models = (m.data.models || []);
  state.endpoints = (e.data.endpoints || []);
  state.packs = (p.data.packs || []);
  const dm = clear($("dl-models"));
  for (const x of state.models) dm.append(el("option", { value: x.id, label: [x.kind, x.family, x.name, x.location].filter(Boolean).join("  ") }));
  const de = clear($("dl-endpoints"));
  for (const x of state.endpoints) de.append(el("option", { value: x.name, label: [x.location, x.style, "auth " + x.auth, x.region].filter(Boolean).join("  ") }));
  const dp = clear($("dl-packs"));
  for (const x of state.packs) dp.append(el("option", { value: x }));
  // 0.2.4: every pick-list in one read, refreshed after any run/confirm/remove (provider link, rename, remove …)
  const l = await api("GET", "/api/reads/lists");
  state.lists = l.status === 200 && l.data && typeof l.data === "object" ? l.data : {};
  for (const [src, vals] of Object.entries(state.lists)) {
    let dl = $("dl-src-" + src);
    if (!dl && /^[a-z_]+$/.test(src)) { dl = el("datalist", { id: "dl-src-" + src }); document.body.append(dl); }
    if (!dl) continue;
    clear(dl);
    for (const v of listValues(state, src)) dl.append(el("option", { value: v }));
  }
  // strict lists of the open form follow (a value still listed stays selected)
  if (state.form) for (const f of state.form.fields) {
    if (!f.source || !f.strict) continue;
    const node = $("f-" + f.name);
    if (node && node.tagName === "SELECT") fillSelect(node, listValues(state, f.source), node.value);
    const pick = $("pick-" + f.name);
    if (pick) fillSelect(pick, listValues(state, f.source), "");
  }
}

// 0.17.0 (review m1): shown on the start page with the O3 warning
const FS_O3 = "Folder browser (0.17.0): while this GUI runs, any local process that can reach its port can also list the " +
  "folders your account can read (names, kinds and file sizes; never file contents; never inside mll's home).";

// 0.17.0: whether MODELLENS_API_KEY is set (the start page's /api/start, joined with the splash's call while in flight)
async function keySet() {
  if (state.keySet !== null) return state.keySet;
  const pending = typeof M.startPending === "function" ? M.startPending() : null;
  const r = await (pending || api("GET", "/api/start"));
  if (r && r.status === 200 && r.data && typeof r.data.key_set === "boolean") state.keySet = r.data.key_set;
  return state.keySet;
}

// ---------------------------------------------------------------- forms
// 0.17.0: drift's sweep-only options are shown only with --all or --provider (its own rule)
const SWEEP_ONLY = { drift: { fields: ["host_interval", "parallel"], when: ["all_profiles", "provider"] } };

function sweepShown(c, values) {
  const r = SWEEP_ONLY[c.label];
  if (!r) return true;
  return r.when.some((n) => values[n] === true || (typeof values[n] === "string" && values[n].trim() !== ""));
}

function applySweepRule(c) {
  const r = SWEEP_ONLY[c.label];
  if (!r) return;
  const on = sweepShown(c, collect(c));
  for (const n of r.fields) { const box = $("fld-" + n); if (box) box.hidden = !on; }
}

function inputFor(f) {
  const id = "f-" + f.name;
  if (f.widget === "checkbox") return W().switchNode(el, { id, checked: f.default === true, label: fieldLabel(f).text });
  const spec = W().sliderSpec(f);
  if (spec && f.widget === "number") return W().sliderNode(el, id, spec, fieldLabel(f).text);
  if (f.browse && (f.widget === "text" || f.widget === "model")) {
    return W().pathField(el, id, { list: f.widget === "model" ? "dl-models" : undefined, placeholder: f.metavar || "/path/to/model" });
  }
  if (f.widget === "select") {
    const s = el("select", { id }, el("option", { value: "", text: "(default)" }));
    for (const c of f.choices || []) s.append(el("option", { value: c, text: c }));
    return s;
  }
  if (f.widget === "number") {
    return el("input", { type: "number", id, min: f.min, max: f.max, step: f.kind === "float" ? "any" : "1",
                         placeholder: f.default === null || f.default === undefined ? "" : String(f.default) });
  }
  if (f.widget === "list") {
    const vals = listValues(state, f.source);
    const w = listWidget(state, f);
    if (w.kind === "select") {                              // only listed values are valid
      const s = el("select", { id });
      fillSelect(s, vals, "");
      return w.hint ? el("div", {}, s, el("div", { class: "hint", id: "drop-" + f.name, text: w.hint })) : s;
    }
    // free text is valid too (a new name, a path, KEY=VALUE): a combo box; a strict list that is empty falls back
    // to text so the field stays usable
    return el("input", { type: "text", id, list: "dl-src-" + f.source, autocomplete: "off",
                         placeholder: f.metavar || (f.default === null || f.default === undefined ? "" : String(f.default)) });
  }
  if (f.widget === "repeat") {
    const ta = el("textarea", { id, placeholder: "one value per line" });
    if (f.source) {                                         // 0.2.4: e.g. --route-pref: add listed values line by line
      const pick = el("select", { id: "pick-" + f.name, "aria-label": "add a listed value" });
      fillSelect(pick, listValues(state, f.source), "");
      pick.firstChild.textContent = "add a listed value…";
      pick.addEventListener("change", () => {
        if (pick.value) { ta.value = (ta.value.trim() ? ta.value.trim() + "\n" : "") + pick.value; pick.value = ""; formChanged(); }
      });
      return el("div", {}, ta, pick);
    }
    if (!f.model) return ta;
    const pick = el("select", { "aria-label": "add a model ID" }, el("option", { value: "", text: "add from the catalogue…" }));
    for (const m of state.models) pick.append(el("option", { value: m.id, text: m.id + "  " + [m.kind, m.family, m.name].filter(Boolean).join(" ") }));
    pick.addEventListener("change", () => {
      if (pick.value) { ta.value = (ta.value.trim() ? ta.value.trim() + "\n" : "") + pick.value; pick.value = ""; formChanged(); }
    });
    return el("div", {}, ta, pick);
  }
  const list = { model: "dl-models", endpoint: "dl-endpoints", pack: "dl-packs" }[f.widget];
  return el("input", { type: "text", id, list, autocomplete: "off",
                       placeholder: f.metavar || (f.default === null || f.default === undefined ? "" : String(f.default)) });
}

function collect(form) {
  const values = {};
  for (const f of form.fields) {
    const node = $("f-" + f.name);
    if (!node) continue;
    if (f.widget === "checkbox") { if (W().isOn(node)) values[f.name] = true; continue; }
    if (node.getAttribute && node.getAttribute("data-slider") === "1") {     // 0.17.0: untouched = omitted (review m6)
      const v = W().readSlider(node);
      if (v !== null && !node.closest("[hidden]")) values[f.name] = v;
      continue;
    }
    if (f.widget === "repeat") {
      const lines = node.value.split("\n").map((s) => s.trim()).filter(Boolean);
      if (lines.length) values[f.name] = lines;
      continue;
    }
    if (node.value !== "") values[f.name] = node.value;
  }
  return values;
}

function historyRun(c) {
  // F1: drift --history sends no request: with History ticked it runs at once (/api/run), never planned
  const box = c && c.history_flag ? $("f-" + c.history_flag) : null;
  return W().isOn(box);
}

// 0.5.0 (A5): a form change marks the shown plan entry stale and drops its token (as clearing the plan box did)
function formChanged() {
  if (state.planEntry !== null && M.staleEntry) M.staleEntry(state.planEntry);
  state.plan = null;
  state.planEntry = null;
  state.check = null;                                    // 0.17.0: a new target needs a new keyless check
  if (state.form) { applySweepRule(state.form); paintProbeHint(state.form); }
  const c = $("confirm");
  const pb = $("plan-btn");
  if (pb && state.form) pb.textContent = historyRun(state.form) ? "Run (history: no requests)" : "Plan";
  if (c && state.form && state.form.history_flag) c.hidden = historyRun(state.form);
  resetPlanSide();
  updateConfirm();
}

// ---------------------------------------------------------------- 0.5.0 (A5): the form's plan side
// The form keeps its buttons, its inputs (warning ticks, the typed count: review M2) and one status line; plans, dry
// runs, refusals and keyless results go to the console as entries (read-only copies only).
function resetPlanSide() {
  const box = $("form-inputs");
  if (box) clear(box);
  setStatus("");
}

function setStatus(text) { const s = $("plan-status"); if (s) s.textContent = text; }

// review M1: Confirm/Remove only while the console is open and shows the entry the token came from, and it is fresh
function confirmState(token, cs, entryId) {
  if (!token) return { enabled: false, hint: "" };
  const e = cs && cs.entries ? cs.entries.find((x) => x.id === entryId) : null;
  const ok = Boolean(cs && cs.open && e && cs.shown === entryId && !e.stale);
  // the hint names what is missing (stale plan, hidden console, another entry shown)
  const hint = ok ? "plan ready in the console" : (e && e.stale) ? "the form changed: plan again" :
    !(cs && cs.open) ? "open the plan in the console (Esc)" : "show the plan entry in the console";
  return { enabled: ok, hint };
}

function updateConfirm() {
  const c = $("confirm");
  if (!c) return;
  const s = confirmState(state.plan, M.consoleState(), state.planEntry);
  c.disabled = !s.enabled;
  if (state.plan) setStatus(s.hint);
}
if (M.onConsoleChange) M.onConsoleChange(() => { if (typeof document !== "undefined") updateConfirm(); });

// the console's copy of the warnings (no inputs: the ticks are in the form)
function warningsCopy(h, warnings) {
  return h("div", { class: "panel warn" }, h("h3", { text: "Warnings (tick each one in the form)" }),
           (warnings || []).map((w) => h("p", { text: M.show(w.id + ": " + w.text) })));
}

function planEntryNodes(h, d) {
  return h("div", {}, d.warnings && d.warnings.length ? warningsCopy(h, d.warnings) : null, d.plan ? planPanel(d, h) : null);
}

function errorNodes(h, r) {
  const d = r.data || {};
  return h("div", {},
    h("div", { class: "panel bad" }, h("strong", { text: "Refused (HTTP " + r.status + "): " }), M.show(d.error || ""),
      d.stdout ? h("pre", { text: M.show(d.stdout) }) : null, d.stderr ? h("pre", { text: M.show(d.stderr) }) : null),
    (d.refused || []).map((x) => h("p", { class: "bad", text: M.show("refused: " + x.id + ": " + x.reason) })),
    d.plan ? planPanel(d, h) : null);
}

function keylessNodes(h, res) {
  const p = h("div", { class: "panel" }, h("h3", { text: "Keyless check result" }),
              res.ok ? keylessTable(h, res) : h("p", { class: "bad", text: M.show(res.error) }));
  return p;
}

function dryRunNodes(h, d) {
  return h("div", { class: "panel" },
    h("h3", { text: "Dry run: " + d.count + " profile(s) would be removed (nothing removed yet)" }),
    h("p", {}, h("code", { text: M.show(d.cmdline) })),
    removeTable(h, d.items),
    h("p", { class: "muted small", text: "Removed with each profile: its history rows, evaluations, jobs and your corrections (refine --set) shown above." }),
    d.whole_catalogue ? h("div", { class: "panel warn" }, h("strong", { text: "This removes the whole catalogue. " }),
                          "Type the number of profiles (" + d.count + ") in the form to confirm.") : null,
    d.stderr ? h("pre", { text: M.show(d.stderr) }) : null);
}

// the form's inputs that belong to the next request
function ackInputs(h, warnings, done, onAgain) {
  return h("div", { class: "panel warn", id: "acks" }, h("h3", { text: "Before planning: tick each warning" }),
    (warnings || []).map((w) => h("p", {}, h("label", {}, h("input", { type: "checkbox", class: "ack", "data-id": w.id, checked: done }),
                                             " " + M.show(w.id + ": " + w.text)))),
    done ? null : h("button", { type: "button", class: "primary", text: "Plan again with these ticks", onclick: onAgain }));
}

function typedCountInput(h, n) {
  return h("div", { class: "panel warn" }, h("label", { for: "typed-count", text: "This removes the whole catalogue. Type the number of profiles (" + n + ") to confirm: " }),
           h("input", { type: "text", id: "typed-count", autocomplete: "off" }));
}

// a console entry for a refusal (badge "refused"); the form's status says where it is
function showError(r, title) {
  M.consoleEntry({ kind: "refusal", title: title || "Refused", badge: "refused", node: errorNodes(el, r),
                   cmdline: (r.data && r.data.cmdline) || "" });
  setStatus("refused: see the console (Esc)");
}

function showForm(c) {
  state.form = c; state.plan = null; state.check = null;
  markActive();
  const main = clear($("main"));
  main.append(el("h2", {}, el("code", { text: "mll " + c.label })));
  if (c.help) main.append(el("p", { class: "help", text: helpText(c.help) }));
  const box = el("div", { id: "fields" });
  for (const f of c.fields) {
    const lb = fieldLabel(f);
    const label = el("label", { for: "f-" + f.name, text: lb.text + (f.required ? " *" : "") },
                     lb.optional ? el("span", { class: "opt", text: " (optional)" }) : null);
    box.append(el("div", { class: "field", id: "fld-" + f.name }, label, inputFor(f),
                  f.help ? el("div", { class: "hint", text: helpText(f.help) }) : null));
  }
  box.addEventListener("input", formChanged);
  box.addEventListener("change", formChanged);
  main.append(box);
  if (c.epilog) main.append(el("p", { class: "help", text: helpText(c.epilog) }));
  if (c.route === "run") main.append(el("div", { class: "actions" }, el("button", { class: "primary", type: "button", text: "Run", onclick: () => doRun(c) })));
  if (c.route === "plan") renderPlanActions(main, c);
  if (c.route === "remove") renderRemoveActions(main, c);
  main.append(el("div", { id: "plan-side" }, el("p", { id: "plan-status", class: "status", "aria-live": "polite" }),
                 el("div", { id: "form-inputs" })));
  applySweepRule(c);
  if (c.label === "probe") keySet().then(() => { if (state.form === c) paintProbeHint(c); }, () => {});
}

// 0.17.0: the line under probe's Plan saying what Plan sends (newanalysis.js words it)
function paintProbeHint(c) {
  const n = $("plan-hint");
  if (!n || c.label !== "probe" || !M.newAnalysis) return;
  const v = collect(c);
  n.textContent = M.newAnalysis.planHint({ base_url: v.base_url, no_key: v.no_key === true }, state.keySet);
}

async function doRun(c) {
  const r = await api("POST", "/api/run", { path: c.path, values: collect(c) });
  if (r.status !== 200) return showError(r, "Refused: mll " + c.label);
  setStatus("running: see the console");
  const d = await watchJob(r.data.job, r.data.cmdline, "mll " + c.label);
  if (state.form === c) setStatus(d ? "finished: the log is in the console" : "");
}

// ---------------------------------------------------------------- plan → confirm (+ the keyless check for probe)
function renderPlanActions(main, c) {
  const row = el("div", { class: "actions" });
  row.append(el("button", { type: "button", class: "primary", id: "plan-btn", text: "Plan",
                     onclick: () => (historyRun(c) ? doRun(c) : doPlan(c, [])) }),
             el("button", { type: "button", id: "confirm", text: "Confirm and run", disabled: true, "data-confirm": "1", onclick: doConfirm }));
  main.append(row);
  if (c.label === "probe") main.append(el("p", { id: "plan-hint", class: "hint" }));
}

function credText(cred) {
  if (!cred) return "?";
  if (cred.sent === null || cred.sent === undefined) return "unknown (the plugin built its own plan)";
  if (cred.sent) return cred.header + " → " + cred.scheme + "://" + cred.host + ":" + cred.port + (cred.path_prefix || "");
  return "none (" + cred.reason + ")";
}

function span(lo, hi) { return hi === null || hi === undefined ? lo + "–unbounded" : (lo === hi ? String(lo) : lo + "–" + hi); }

// 0.5.0: every value through show() (the panel now lives in the console's entries); `h` is el in the page
function planPanel(d, h) {
  h = h || el;
  const doc = d.plan || {};
  const kids = [h("h3", { text: "Plan (nothing has been sent)" }),
                d.cmdline ? h("p", {}, "command: ", h("code", { text: M.show(d.cmdline) })) : null];
  for (const t of doc.targets || []) {
    const part = t.part && t.part[1] > 1 ? " (part " + t.part[0] + " of " + t.part[1] + ")" : "";
    const n = span(t.requests_min, t.requests_max);
    kids.push(h("p", {}, h("strong", { text: M.show(doc.command, 80) + part + ": " + n + (n === "1" ? " request" : " requests") }),
                M.show(" · provider " + t.provider + (t.model !== null ? " · model " + t.model : t.provider === "rdap" ? "" : " · model (first listed)") + " · host " + t.host_class)));
    kids.push(h("p", {}, "credentials: ", h("code", { text: M.show(credText(t.credentials)) })));
    kids.push(h("ul", {}, (t.stages || []).map((s) => h("li", { text: M.show(s.name, 120) + ": " + span(s.requests_min, s.requests_max) +
      " request(s), output ≤ " + s.max_output_tokens + " tokens" + (s.credentials === "none" ? " (no credentials)" :
      s.credentials === "unknown" ? " (credentials unknown)" : "") }))));
  }
  if (!(doc.targets || []).length) kids.push(h("p", { text: "no API requests" }));
  if (d.cost) kids.push(h("p", {}, "cost: ", h("strong", { text: M.show(d.cost) })));
  kids.push(h("p", { class: "muted", text: "plugins: " + ((doc.plugins_ran || []).length ? M.show(doc.plugins_ran.join(", ")) + " ran" : "none listening") }));
  for (const n of doc.notes || []) kids.push(h("p", { class: "muted", text: "note: " + M.show(n) }));
  if (d.stored_auth) for (const [pid, a] of Object.entries(d.stored_auth)) kids.push(h("p", { text: M.show("stored deployment.auth of " + pid + ": " + a) }));
  if (doc.refused) kids.push(h("p", { class: "bad", text: M.show("refused by " + doc.refused.plugin + ": " + doc.refused.reason) }));
  if (d.stderr) kids.push(h("pre", { text: M.show(d.stderr) }));
  return h("div", { class: "panel" }, kids);
}

// 0.21.3 (core 0.48.1, backlog 196): the keyless check learns auth only from the OpenAI/Anthropic keyless GET /models;
// the other styles have none (core D8), so their plan goes straight on (no empty profile, no refused check)
const KEYLESS_STYLES = ["openai", "anthropic"];
function keylessStyle(style) {
  return style === null || style === undefined || style === "" || KEYLESS_STYLES.includes(style);
}

// 0.17.0 (review M1): one Plan click = the keyless check when it is needed (/api/keyless, its job awaited with
// the long-poll, its result) and then /api/plan with that check's token. DOM-free: deps {api, watchJob,
// keylessResult(started, result)}; body(check) builds the plan body; `reuse` = this form's earlier check (Plan again)
async function keylessThenPlan(kvalues, need, body, deps, reuse) {
  let check = null;
  if (need) {
    check = reuse || null;
    if (!check) {
      const r = await deps.api("POST", "/api/keyless", { values: kvalues });
      if (r.status !== 200) return { refused: r, title: "Keyless check refused" };
      await deps.watchJob(r.data.job, r.data.cmdline, "Keyless check of " + M.show(r.data.location, 200));
      const s = await deps.api("GET", "/api/keyless/" + encodeURIComponent(r.data.check));
      if (s.status !== 200) return { refused: s, title: "Keyless check result" };
      if (deps.keylessResult) deps.keylessResult(r.data, (s.data && s.data.result) || {});
      check = r.data.check;
    }
  }
  return { plan: await deps.api("POST", "/api/plan", body(check)), check };
}

function keylessResultEntry(started, res) {
  M.consoleEntry({ kind: "keyless", title: "Keyless check result: " + M.show(started.location, 200), badge: res.ok ? "ok" : "failed",
                   node: keylessNodes(el, res), cmdline: started.cmdline || "" });
}

// 0.4.2 (G7): the keyless result and the removal dry run as the other tables: evTable with longCell values (DOM-free:
// `h` is el in the page, a fake in the node tests)
function keylessTable(h, res) {
  const authText = res.auth_learned === false ? (res.auth == null ? "not learned (no answer)" : res.auth + " (kept from an earlier check; this one got no answer)") : res.auth;   // 0.20.4 (backlog 175)
  const rows = [["profile", res.profile_id], ["location", res.location], ["deployment.auth", authText],
                ["listing public", res.listing_public ? "yes" : "no"],
                ["model listed", res.model_listed === null || res.model_listed === undefined ? "(no model given)" : (res.model_listed ? "yes" : "no")],
                ["keyless signatures", (res.signatures || []).join(", ") || "none"],
                ["known endpoint", res.known ? res.known.name + " (" + res.known.location + ", " + res.known.style + ", auth " + res.known.auth + ")" : "none"]];
  for (const [k, v] of Object.entries(res.listing || {})) rows.push([k, typeof v === "string" ? v : JSON.stringify(v)]);
  return M.evTable(h, h("tr", {}, h("th", { text: "Field" }), h("th", { text: "Value" })),
    rows.map(([k, v]) => h("tr", {}, h("td", {}, h("code", { text: M.show(k, 200) })), M.longCell(h, M.show(v === null || v === undefined ? "" : v)))));
}

const REMOVE_COLS = ["ID", "kind", "family", "name", "location", "fields", "history", "evals", "jobs", "corrections"];   // 0.17.0; fields 0.18.3

function removeTable(h, items) {
  const short = (v) => h("td", { text: v === null || v === undefined ? "" : M.show(v, 80) });
  return M.evTable(h, h("tr", {}, REMOVE_COLS.map((t) => h("th", { text: t }))),
    (items || []).map((i) => h("tr", {}, h("td", {}, h("code", { text: M.show(i.id, 40) })), short(i.kind), short(i.family),
                                M.longCell(h, M.show(i.name === null || i.name === undefined ? "" : i.name, 300)),
                                M.longCell(h, M.show(i.location === null || i.location === undefined ? "" : i.location, 1000)),
                                short(i.fields), short(i.history), short(i.evals), short(i.jobs),
                                short(i.corrections === undefined || i.corrections === null ? "" : i.corrections ? i.corrections + " (yours)" : "0"))));
}

// review M2: the ticks are read from the form's own boxes, never from a console entry
function currentAcks() {
  return Array.from(document.querySelectorAll("#acks input.ack")).filter((x) => x.checked).map((x) => x.getAttribute("data-id"));
}

// 0.7.0: the /api/plan body, shared with New analysis (Endpoint) and the GUI shell so all three send the
// same shape; a probe adds the keyless check's box and token
function planBody(c, values, acks, keylessFirst, check) {
  const body = { path: c.path, values, acks: acks || [] };
  if (c.label === "probe") {
    body.keyless_check = Boolean(keylessFirst);
    body.check = check === undefined ? null : check;
  }
  return body;
}

async function doPlan(c, acks, reuse) {
  const ticked = acks.length ? acks : currentAcks();   // F7: read the ticks before the form side is reset
  resetPlanSide();
  state.plan = null;
  state.planEntry = null;
  updateConfirm();
  const values = collect(c);
  let r;
  if (c.label === "probe") {
    await keySet();
    const need = values.no_key !== true && state.keySet !== false && keylessStyle(values.style);   // 0.21.3
    if (need && !(reuse && state.check)) setStatus("keyless check (no credentials): see the console");
    const res = await keylessThenPlan(values, need, (check) => planBody(c, values, ticked, need, check),
                                      { api, watchJob, keylessResult: keylessResultEntry }, reuse ? state.check : null);
    if (res.refused) return showError(res.refused, res.title);
    state.check = res.check;
    if (need && !reuse) loadLists();
    r = res.plan;
  } else {
    r = await api("POST", "/api/plan", planBody(c, values, ticked));
  }
  const warnings = r.data.warnings || [];
  if (warnings.length) $("form-inputs").append(ackInputs(el, warnings, Boolean(r.data.token), () => doPlan(c, currentAcks(), true)));
  if (r.status !== 200) {
    if (warnings.length && r.data.plan) {
      M.consoleEntry({ kind: "plan", title: "Plan: mll " + c.label + " (warnings to tick)", badge: "plan",
                       node: planEntryNodes(el, r.data), cmdline: r.data.cmdline || "" });
      setStatus("tick each warning in the form, then plan again (the plan is in the console)");
      return;
    }
    return showError(r, "Plan refused: mll " + c.label);
  }
  const entry = M.consoleEntry({ kind: "plan", title: "Plan: mll " + c.label, badge: "plan",
                                 node: planEntryNodes(el, r.data), cmdline: r.data.cmdline || "" });
  state.plan = r.data.token;
  state.planEntry = entry.id;
  updateConfirm();
}

async function doConfirm() {
  if (!confirmState(state.plan, M.consoleState(), state.planEntry).enabled) return;
  const tok = state.plan;
  state.plan = null;
  state.planEntry = null;
  updateConfirm();
  const path = state.form ? state.form.path : null;
  const r = await api("POST", "/api/confirm", { token: tok });
  if (r.status !== 200) return showError(r, "Confirm refused");
  setStatus("running: see the console");
  const d = await watchJob(r.data.job, r.data.cmdline, "mll " + (path ? path.join(" ") : ""));
  loadLists();
  if (d && M.onConfirmDone) M.onConfirmDone(path, d);      // 0.4.0: the Free models view re-reads after an Update
}

// ---------------------------------------------------------------- removal
function renderRemoveActions(main, c) {
  main.append(el("div", { class: "field" }, el("label", { for: "rm-force", text: "--force" }),
                 el("label", { class: "sw-row" }, W().switchNode(el, { id: "rm-force", label: "--force", onchange: formChanged }),
                    " remove a lineage parent and keep its children (their lineage is not rewritten)")));
  main.append(el("div", { class: "actions" },
    el("button", { type: "button", class: "primary", text: "Dry run", onclick: () => doDryRun(c) }),
    el("button", { type: "button", id: "confirm", class: "danger", text: "Remove", disabled: true, "data-confirm": "1", onclick: doRemove })));
}

async function doDryRun(c) {
  resetPlanSide();
  state.plan = null;
  state.planEntry = null;
  updateConfirm();
  const values = collect(c);
  if (values.model_ids && (values.family || values.kind)) {
    setStatus("name the profiles or use family/kind, not both");
    return;
  }
  values.force = W().isOn($("rm-force"));
  const r = await api("POST", "/api/remove/dry-run", { values });
  if (r.status !== 200) return showError(r, "Dry run refused");
  if (r.data.whole_catalogue) $("form-inputs").append(typedCountInput(el, r.data.count));
  const entry = M.consoleEntry({ kind: "dryrun", title: "Dry run: remove " + r.data.count + " profile(s)", badge: "plan",
                                 node: dryRunNodes(el, r.data), cmdline: r.data.cmdline || "" });
  state.plan = r.data.token;
  state.planEntry = entry.id;
  updateConfirm();
}

async function doRemove() {
  if (!confirmState(state.plan, M.consoleState(), state.planEntry).enabled) return;
  const body = { token: state.plan };
  const typed = $("typed-count");
  if (typed) body.typed_count = typed.value;
  const r = await api("POST", "/api/remove/confirm", body);
  if (r.status !== 200) return showError(r, "Remove refused");
  state.plan = null;
  state.planEntry = null;
  updateConfirm();
  setStatus("removing: see the console");
  await watchJob(r.data.job, r.data.cmdline, "Remove");
  loadLists();
}

// ---------------------------------------------------------------- jobs: shown in the console (drawer.js)
async function watchJob(id, cmdline, title) {
  const d = await M.watchJob(id, cmdline, title);
  if (d && state.form && state.form.route === "run") loadLists();
  return d;
}

// ---------------------------------------------------------------- the Advanced view (workspace.js mounts it)
function navTo(path) {
  for (const g of state.tree) for (const c of g.commands) {
    if (c.path.join("/") === path.join("/") && !c.excluded) return c;
  }
  return null;
}

function prefill(c, values) {
  for (const [name, v] of Object.entries(values || {})) {
    const node = $("f-" + name);
    if (!node) continue;
    const f = c.fields.find((x) => x.name === name);
    if (f && f.widget === "checkbox") W().setOn(node, v === true);
    else if (node.getAttribute && node.getAttribute("data-slider") === "1") { const sp = W().sliderSpec(f); if (sp) W().setSlider(node, sp, v); }
    else if (f && f.widget === "repeat") { (node.tagName === "TEXTAREA" ? node : node.querySelector("textarea")).value = [].concat(v).join("\n"); }
    else node.value = String(v);
  }
}

// the command tree and (0.5.0, A2) the versions: one in-process read, kept for the page session
async function loadTree() {
  if (!state.tree.length) {
    const t = await api("GET", "/api/tree");
    state.tree = (t.data && t.data.groups) || [];
    state.versions = (t.data && t.data.versions) || null;
  }
  return state.versions;
}

async function mount(container, path, values) {
  clear(container);
  state.form = null;
  state.plan = null;
  state.planEntry = null;
  // 0.6.0 (P2): a collapse button above the tree; collapsed = a narrow rail holding it (palette.js keeps the state)
  const closed = Boolean(M.paneClosed && M.paneClosed("advanced"));
  const pa = M.paneAttrs ? M.paneAttrs("advanced", closed) : null;
  const collapse = pa ? el("button", { type: "button", id: "adv-collapse", class: "small-btn pane-btn", "aria-expanded": pa["aria-expanded"],
                                       "aria-controls": pa["aria-controls"], "aria-label": pa["aria-label"], title: pa.title,
                                       text: pa.text, onclick: () => M.togglePaneNamed("advanced") }) : null;
  container.append(el("div", { class: "adv" + (closed ? " nav-closed" : "") },
                      el("nav", { id: "nav", "aria-label": "commands" }, collapse,
                         el("ul", { id: "nav-tree", role: "tree", "aria-label": "commands", tabindex: "0", onkeydown: onNavKey, onclick: onNavClick })),
                      el("div", { id: "main" }, el("p", { class: "muted", text: "Loading…" }))));
  await loadTree();
  renderNav();
  await loadLists();
  const c = path && path.length ? navTo(path) : null;
  if (c) { showForm(c); prefill(c, values); applySweepRule(c); } else showStart();
}

// 0.6.0: the palette's read of the tree it already has, and its expand/collapse-all actions for the folds
function tree() { return state.tree; }

// 0.7.1 (B10): the test seam for navSetAll → renderNav on a fake DOM (the tree, its closed set, the form, the cursor)
function navState() { return state; }

function navSetAll(open) {
  if (!state.navClosed) state.navClosed = loadNavClosed(navStorage(), state.tree);
  state.navClosed.clear();
  if (!open) {
    for (const s of navSections(state.tree)) {
      state.navClosed.add(s.key);
      for (const it of s.items) if (it.type === "fold") state.navClosed.add(it.key);
    }
  }
  saveNavClosed(navStorage(), state.navClosed);
  renderNav();
}

M.advanced = { tree, navSetAll, navState, mount, showForm, loadLists, loadTree, planPanel, showError, credText, span, fieldLabel, listValues, listWidget,
                keylessTable, removeTable, navTree, navKey, loadNavClosed, saveNavClosed, NAV_CLOSED_KEY, versionTitle,
                versionRows, confirmState, planEntryNodes, errorNodes, keylessNodes, dryRunNodes, ackInputs,
                typedCountInput, planBody, watchJob, collect, keylessThenPlan, keySet, sweepShown, SWEEP_ONLY, REMOVE_COLS, FS_O3,
                keylessStyle };                                                                           // 0.21.3
if (typeof module !== "undefined") module.exports = M.advanced;
})(typeof window !== "undefined" ? window : globalThis);
