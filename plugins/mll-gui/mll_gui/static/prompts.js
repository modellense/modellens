// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.19.0 (contract v0.44.0): the Prompt sets view (#/prompts). The list comes from
// `mll prompts list --json` (GET /api/prompts), a set's probes from `mll prompts show NAME --json` (GET
// /api/prompts/set?name=). Save posts the set as JSON to /api/prompts/save (the server checks it again, writes a 0600
// file and runs `mll prompts import NAME FILE [--replace]` in the run slot); Remove posts to /api/prompts/remove (`mll
// prompts remove NAME --yes`). A replacing save and Remove need the set's name typed again. The running size is the
// canonical JSON's UTF-8 length against MAX_SET_BYTES. Elements only through el()/textContent; no timers.
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};
  // the core's limits (contract v0.44.0), mirrored; the server and the CLI check them again
  const LIMITS = { MAX_SET_BYTES: 32768, MAX_PROBES: 32, MAX_PROMPT: 4000, MAX_NOTE: 200, MIN_TOKENS: 1, MAX_TOKENS: 1024,
                   DEFAULT_TOKENS: 256 };
  const NAME_RE = /^[a-z0-9][a-z0-9_-]{0,39}$/;
  const HEX_ONLY = /^[0-9a-f]{4,12}$/;
  const ID_RE = /^[a-z0-9_-]{1,40}$/;

  // ---------------------------------------------------------------- the editor's model (DOM-free)
  function chars(s) { return Array.from(String(s === null || s === undefined ? "" : s)).length; }   // code points, as the core counts

  function blankEditor() { return { name: "", existing: false, description: "", rows: [newRow([])], masked: 0 }; }

  function newRow(rows) {
    const used = new Set((rows || []).map((r) => r.id));
    let i = (rows || []).length + 1;
    while (used.has("p" + i)) i++;
    return { id: "p" + i, prompt: "", max_tokens: "", note: "", masked: false };
  }

  function addRow(ed) { return Object.assign({}, ed, { rows: ed.rows.concat([newRow(ed.rows)]) }); }
  function removeRow(ed, i) { return Object.assign({}, ed, { rows: ed.rows.filter((_, j) => j !== i) }); }

  // the editor from `prompts show --json` (via the server; a masked prompt comes back as null)
  function editorFrom(doc) {
    const rows = ((doc && doc.probes) || []).map((p) => ({ id: String(p.id || ""), prompt: p.masked ? "" : String(p.prompt || ""),
      max_tokens: p.max_tokens === null || p.max_tokens === undefined ? "" : String(p.max_tokens), note: p.note ? String(p.note) : "",
      masked: Boolean(p.masked) }));
    return { name: String((doc && doc.name) || ""), existing: true, description: (doc && doc.description) ? String(doc.description) : "",
             rows: rows.length ? rows : [newRow([])], masked: Number((doc && doc.masked) || 0) };
  }

  function tokensOf(v) {
    const s = String(v === null || v === undefined ? "" : v).trim();
    if (s === "") return LIMITS.DEFAULT_TOKENS;
    return /^[0-9]{1,5}$/.test(s) ? Number(s) : NaN;
  }

  // the posted set: {description, probes: [{id, prompt, max_tokens, note}]}
  function docOf(ed) {
    return { description: ed.description ? ed.description : null,
             probes: ed.rows.map((r) => ({ id: r.id, prompt: r.prompt, max_tokens: tokensOf(r.max_tokens), note: r.note ? r.note : null })) };
  }

  // the canonical JSON the core stores and measures (key order and separators as json.dumps(..., separators=(",", ":")))
  function canonicalDoc(ed) {
    const d = docOf(ed);
    return { version: 1, description: d.description,
             probes: d.probes.map((p) => ({ id: p.id, prompt: p.prompt, max_tokens: isFinite(p.max_tokens) ? p.max_tokens : 0, note: p.note })) };
  }

  function setBytes(ed) { return new TextEncoder().encode(JSON.stringify(canonicalDoc(ed))).length; }

  function sizeText(n, max) {
    const cap = max || LIMITS.MAX_SET_BYTES;
    return { text: n + " / " + cap + " bytes" + (n > cap ? " (over the limit: shorten or remove probes)" : ""), over: n > cap };
  }

  function nameProblem(name) {
    if (!NAME_RE.test(String(name || ""))) return "a set name is 1-40 of a-z, 0-9, _ and -, starting with a letter or digit";
    if (HEX_ONLY.test(name)) return "a set name of 4-12 hex characters only would read as a model ID";
    return null;
  }

  // the same per-field problems the server returns, before anything is posted (paths as the CLI writes them)
  function localProblems(ed) {
    const out = [];
    const why = nameProblem(ed.name);
    if (why) out.push({ path: "name", problem: why });
    if (chars(ed.description) > LIMITS.MAX_NOTE) out.push({ path: "description", problem: "longer than " + LIMITS.MAX_NOTE + " characters" });
    if (!ed.rows.length) out.push({ path: "probes", problem: "at least one probe" });
    if (ed.rows.length > LIMITS.MAX_PROBES) out.push({ path: "probes", problem: "more than " + LIMITS.MAX_PROBES + " probes" });
    const seen = new Set();
    ed.rows.forEach((r, i) => {
      const at = "probes[" + i + "]";
      if (!ID_RE.test(r.id)) out.push({ path: at + ".id", problem: "1-40 of a-z, 0-9, _ and -" });
      else if (seen.has(r.id)) out.push({ path: at + ".id", problem: "used twice in this set" });
      seen.add(r.id);
      if (r.masked && !String(r.prompt).trim()) out.push({ path: at + ".prompt", problem: "hidden (it looks like a secret): type a new prompt or remove the row" });
      else if (!String(r.prompt).trim()) out.push({ path: at + ".prompt", problem: "empty" });
      else if (chars(r.prompt) > LIMITS.MAX_PROMPT) out.push({ path: at + ".prompt", problem: "longer than " + LIMITS.MAX_PROMPT + " characters" });
      const t = tokensOf(r.max_tokens);
      if (!(t >= LIMITS.MIN_TOKENS && t <= LIMITS.MAX_TOKENS)) out.push({ path: at + ".max_tokens", problem: "a whole number " + LIMITS.MIN_TOKENS + "-" + LIMITS.MAX_TOKENS });
      if (chars(r.note) > LIMITS.MAX_NOTE) out.push({ path: at + ".note", problem: "longer than " + LIMITS.MAX_NOTE + " characters" });
    });
    const n = setBytes(ed);
    if (n > LIMITS.MAX_SET_BYTES) out.push({ path: "probes", problem: "the set is larger than " + LIMITS.MAX_SET_BYTES + " bytes" });
    return out;
  }

  // "probes[3].prompt" → {row: 3, field: "prompt"}; "name" → {row: null, field: "name"}
  function fieldKey(path) {
    const m = /^probes\[(\d+)\]\.([a-z_]+)$/.exec(String(path || ""));
    if (m) return { row: Number(m[1]), field: m[2] };
    const top = /^([a-z_]+)/.exec(String(path || ""));
    return { row: null, field: top ? top[1] : "" };
  }

  function saveBody(ed, typed) {
    const body = { name: ed.name, doc: docOf(ed), replace: Boolean(ed.existing) };
    if (ed.existing) body.typed = String(typed || "");
    return body;
  }

  function removeBody(name, typed) { return { name: String(name || ""), typed: String(typed || "") }; }

  // ---------------------------------------------------------------- the page
  const LIST_SORT = [(r) => r.name, { desc: true, get: (r) => r.probes }, (r) => r.description, (r) => r.sha256, null];
  const ps = { list: null, sort: { by: null }, ed: null, problems: [], busy: false, container: null, editing: null };

  function setStatus(t, cls) { const s = M.$("pr-status"); if (s) { s.textContent = t; s.className = "status" + (cls ? " " + cls : ""); } }

  function paintSize() {
    const s = M.$("pr-size");
    if (!s || !ps.ed) return;
    const z = sizeText(setBytes(ps.ed));
    s.textContent = z.text;
    s.className = "small " + (z.over ? "bad" : "muted");
  }

  function problemsFor(row, field) {
    return ps.problems.filter((p) => { const k = fieldKey(p.path); return k.row === row && k.field === field; });
  }

  function errNode(row, field) {
    const ps_ = problemsFor(row, field);
    return ps_.length ? M.el("div", { class: "bad small", text: ps_.map((p) => M.show(p.problem, 300)).join("; ") }) : null;
  }

  function listTable(el, rows) {
    return M.evTable(el, el("tr", {}, ["Name", "Probes", "Description", "sha256", ""].map((t) => el("th", { text: t }))),
      rows.map((r) => el("tr", {}, el("td", {}, el("code", { text: M.show(r.name, 40) })), el("td", { text: r.probes === null ? "" : String(r.probes) }),
        M.longCell(el, M.show(r.description || "", 200)), el("td", {}, el("code", { text: M.show(String(r.sha256 || "").slice(0, 12), 12) })),
        el("td", {}, el("button", { type: "button", class: "small-btn", text: "Edit", onclick: () => openSet(r.name) }),
           " ", el("button", { type: "button", class: "small-btn danger", text: "Remove…", onclick: () => askRemove(r.name) })))));
  }

  function rowNode(el, r, i) {
    const upd = (k) => (ev) => { ps.ed.rows[i][k] = ev.target.value; if (k === "prompt") ps.ed.rows[i].masked = ps.ed.rows[i].masked && !ev.target.value; paintSize(); };
    return el("fieldset", { class: "pr-row" }, el("legend", { text: "Probe " + (i + 1) }),
      el("div", { class: "field" }, el("label", { for: "pr-id-" + i, text: "id" }),
         el("input", { type: "text", id: "pr-id-" + i, value: r.id, maxlength: "40", autocomplete: "off", oninput: upd("id") }), errNode(i, "id")),
      el("div", { class: "field" }, el("label", { for: "pr-prompt-" + i, text: "prompt (at most " + LIMITS.MAX_PROMPT + " characters)" }),
         el("textarea", { id: "pr-prompt-" + i, rows: "4", value: r.prompt, oninput: upd("prompt"),
                          placeholder: r.masked ? "hidden: it looks like a secret; type a new prompt or remove this row" : "" }),
         errNode(i, "prompt")),
      el("div", { class: "field" }, el("label", { for: "pr-mt-" + i, text: "max_tokens (" + LIMITS.MIN_TOKENS + "-" + LIMITS.MAX_TOKENS + ", empty = " + LIMITS.DEFAULT_TOKENS + ")" }),
         el("input", { type: "number", id: "pr-mt-" + i, min: String(LIMITS.MIN_TOKENS), max: String(LIMITS.MAX_TOKENS), value: r.max_tokens, oninput: upd("max_tokens") }),
         errNode(i, "max_tokens")),
      el("div", { class: "field" }, el("label", { for: "pr-note-" + i, text: "note (optional)" }),
         el("input", { type: "text", id: "pr-note-" + i, value: r.note, maxlength: String(LIMITS.MAX_NOTE), oninput: upd("note") }), errNode(i, "note")),
      el("button", { type: "button", class: "small-btn", text: "Remove this probe", disabled: ps.ed.rows.length <= 1,
                     onclick: () => { ps.ed = removeRow(ps.ed, i); ps.problems = []; paintEditor(); } }));
  }

  function paintEditor() {
    const box = M.$("pr-editor");
    if (!box) return;
    M.clear(box);
    if (!ps.ed) return;
    const el = M.el, ed = ps.ed;
    box.append(el("div", { class: "panel" },
      el("h3", { text: ed.existing ? "Edit set " + M.show(ed.name, 40) : "New set" }),
      ed.masked ? el("p", { class: "warn small", text: ed.masked + " prompt(s) look like a secret and are not shown; type new text or remove those rows before saving." }) : null,
      el("div", { class: "field" }, el("label", { for: "pr-name", text: "Name *" }),
         el("input", { type: "text", id: "pr-name", value: ed.name, maxlength: "40", autocomplete: "off", disabled: ed.existing,
                       oninput: (ev) => { ps.ed.name = ev.target.value; } }), errNode(null, "name")),
      el("div", { class: "field" }, el("label", { for: "pr-desc", text: "Description (optional, at most " + LIMITS.MAX_NOTE + " characters)" }),
         el("input", { type: "text", id: "pr-desc", value: ed.description, maxlength: String(LIMITS.MAX_NOTE),
                       oninput: (ev) => { ps.ed.description = ev.target.value; paintSize(); } }), errNode(null, "description")),
      ed.rows.map((r, i) => rowNode(el, r, i)), errNode(null, "probes"),
      el("div", { class: "actions" },
         el("button", { type: "button", class: "small-btn", text: "Add a probe", disabled: ed.rows.length >= LIMITS.MAX_PROBES,
                        onclick: () => { ps.ed = addRow(ps.ed); paintEditor(); } }),
         el("span", { id: "pr-size", class: "small muted" })),
      ed.existing ? el("div", { class: "field" }, el("label", { for: "pr-typed", text: "Saving replaces the stored set: type its name (" + ed.name + ") to confirm" }),
                       el("input", { type: "text", id: "pr-typed", autocomplete: "off" })) : null,
      el("div", { class: "actions" },
         el("button", { type: "button", class: "primary", text: ed.existing ? "Save (replace)" : "Save", onclick: doSave }),
         el("button", { type: "button", text: "Close", onclick: () => { ps.ed = null; ps.problems = []; paintEditor(); } }))));
    paintSize();
  }

  async function loadList() {
    const box = M.$("pr-list");
    if (!box) return;
    const r = await M.api("GET", "/api/prompts");
    if (!box.isConnected) return;
    M.clear(box);
    if (r.status !== 200) { box.append(M.el("p", { class: "bad", text: M.show((r.data && r.data.error) || "the prompt sets could not be read") })); return; }
    ps.list = r.data.prompt_sets || [];
    for (const w of r.data.warnings || []) box.append(M.el("p", { class: "warn small", text: M.show(w, 400) }));
    box.append(ps.list.length ? M.sortable(listTable(M.el, ps.list), ps.list, LIST_SORT, { state: ps.sort }) : M.el("p", { class: "muted", text: "No prompt sets yet: press New set." }));
  }

  async function openSet(name) {
    setStatus("reading " + name + "…");
    const r = await M.api("GET", "/api/prompts/set?name=" + encodeURIComponent(name));
    if (r.status !== 200) { setStatus(M.show((r.data && r.data.error) || "the set could not be read"), "bad"); return; }
    ps.ed = editorFrom(r.data); ps.problems = [];
    setStatus("");
    paintEditor();
  }

  async function doSave() {
    if (!ps.ed || ps.busy) return;
    ps.problems = localProblems(ps.ed);
    if (ps.problems.length) { paintEditor(); setStatus(ps.problems.length + " problem(s): see the fields; nothing was saved", "bad"); return; }
    const typed = ps.ed.existing ? ($v("pr-typed")) : "";
    ps.busy = true;
    try {
      const r = await M.api("POST", "/api/prompts/save", saveBody(ps.ed, typed));
      if (r.status !== 200) {
        ps.problems = (r.data && Array.isArray(r.data.fields)) ? r.data.fields : [];
        paintEditor();
        setStatus("not saved: " + M.show((r.data && r.data.error) || "refused", 400), "bad");
        return;
      }
      setStatus("saving: see the console");
      const d = await M.watchJob(r.data.job, r.data.cmdline, "mll prompts import " + ps.ed.name);
      if (d && d.exit === 0) {
        ps.ed.existing = true; ps.problems = [];
        setStatus("saved " + ps.ed.name, "ok");
        paintEditor();
      } else {
        ps.problems = (d && Array.isArray(d.fields)) ? d.fields : [];
        paintEditor();
        setStatus("not saved (see the fields and the console)", "bad");
      }
      await loadList();
    } finally { ps.busy = false; }
  }

  function $v(id) { const n = M.$(id); return n ? n.value : ""; }

  function askRemove(name) {
    const box = M.$("pr-remove");
    if (!box) return;
    M.clear(box).append(M.el("div", { class: "panel warn" },
      M.el("p", { text: "Remove the prompt set " + M.show(name, 40) + "? Stored probe answers from it stay in the profiles." }),
      M.el("label", { for: "pr-rm-typed", text: "Type its name to confirm " }), M.el("input", { type: "text", id: "pr-rm-typed", autocomplete: "off" }),
      M.el("div", { class: "actions" },
        M.el("button", { type: "button", class: "danger", text: "Remove", onclick: () => doRemove(name) }),
        M.el("button", { type: "button", text: "Cancel", onclick: () => M.clear(box) }))));
  }

  async function doRemove(name) {
    const r = await M.api("POST", "/api/prompts/remove", removeBody(name, $v("pr-rm-typed")));
    if (r.status !== 200) { setStatus("not removed: " + M.show((r.data && r.data.error) || "refused", 400), "bad"); return; }
    M.clear(M.$("pr-remove"));
    const d = await M.watchJob(r.data.job, r.data.cmdline, "mll prompts remove " + name);
    setStatus(d && d.exit === 0 ? "removed " + name : "not removed (see the console)", d && d.exit === 0 ? "ok" : "bad");
    if (ps.ed && ps.ed.name === name && d && d.exit === 0) { ps.ed = null; paintEditor(); }
    await loadList();
  }

  async function mount(container) {
    const el = M.el;
    ps.container = container;
    M.clear(container).append(el("h2", { text: "Prompt sets" }),
      el("p", { class: "muted", text: "Your own probe prompts, sent by `mll probe --prompts NAME` (or the guided probe in New). Editing here sends nothing: " +
                                       "Save runs `mll prompts import`, which writes the set into mll's home folder." }),
      el("div", { class: "actions" }, el("button", { type: "button", class: "primary", text: "New set",
                                                      onclick: () => { ps.ed = blankEditor(); ps.problems = []; paintEditor(); } })),
      el("div", { id: "pr-list" }, M.loading(null, "prompt sets", { screen: true })), el("div", { id: "pr-remove" }),   // 0.28.0 (D10); 0.28.1: screen
      el("div", { id: "pr-editor" }), el("p", { id: "pr-status", class: "status", "aria-live": "polite" }));
    paintEditor();
    await loadList();
  }

  M.promptsView = { LIMITS, mount, blankEditor, newRow, addRow, removeRow, editorFrom, docOf, canonicalDoc, setBytes, sizeText,
                    nameProblem, localProblems, fieldKey, saveBody, removeBody, chars };
  if (typeof module !== "undefined") module.exports = M.promptsView;
})(typeof window !== "undefined" ? window : globalThis);
