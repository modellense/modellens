// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.7.0 (plan N1): New analysis (#/new, the "New" nav item, the empty Workbench). Three modes over existing
// commands and routes:
//  - Endpoint: Advanced's probe flow exactly (review M2): optional keyless check first (/api/keyless) → /api/plan with
//    check/keyless_check/acks (the body from advanced.planBody) → the warnings to tick → Confirm.
//  - Local model: `scan PATH` through /api/run (the server checks the path).
//  - List: a pasted or imported (FileReader, read in the page) targets list as /api/plan's `targets_text` (≤ 60 KiB of
//    UTF-8); no keyless check (review M1); the server writes the file and owns it.
// Elements only through el()/textContent.
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};
  const HAS_DOM = typeof document !== "undefined";
  const TARGETS_MAX = 60 * 1024;
  const MODES = [{ id: "endpoint", label: "Endpoint" }, { id: "local", label: "Local model" }, { id: "list", label: "List" }];
  const PROBE = { path: ["probe"], label: "probe" };

  // ---------------------------------------------------------------- bodies (DOM-free)
  function endpointValues(f) {
    const v = {};
    if (f.base_url) v.base_url = f.base_url;
    if (f.model) v.model = f.model;
    if (f.no_key) v.no_key = true;
    return v;
  }

  function endpointPlanBody(f, acks, check) {
    return M.advanced.planBody(PROBE, endpointValues(f), acks || [], f.keyless_first, check);
  }

  function keylessBody(f) { return { values: endpointValues(f) }; }

  function localBody(f) { return { path: ["scan"], values: f.path ? { path: f.path } : {} }; }

  function targetsBytes(text) { return new TextEncoder().encode(String(text || "")).length; }

  function listPlanBody(f, acks) {
    const v = {};
    if (f.no_key) v.no_key = true;
    if (f.parallel) v.parallel = String(f.parallel);
    if (f.host_interval) v.host_interval = String(f.host_interval);
    return { path: ["probe"], values: v, targets_text: String(f.targets_text || ""), acks: acks || [] };
  }

  // a list over the cap is refused here too (the server answers 413)
  function listProblem(text) {
    const n = targetsBytes(text);
    if (!String(text || "").trim()) return "paste or import a list: one `URL|NAME MODEL` per line";
    if (n > TARGETS_MAX) return "the list is " + n + " bytes; at most " + TARGETS_MAX + " (60 KiB)";
    return null;
  }

  // ---------------------------------------------------------------- the page
  const ns = { mode: "endpoint", check: null, token: null, entry: null, warnings: [] };

  function $v(id) { const n = M.$(id); return n ? n.value : ""; }
  function $c(id) { const n = M.$(id); return Boolean(n && n.checked); }

  function form() {
    return { base_url: $v("new-base"), model: $v("new-model"), no_key: $c("new-nokey"), keyless_first: $c("new-keyless-first"),
             path: $v("new-path"), targets_text: $v("new-targets"), parallel: $v("new-parallel"),
             host_interval: $v("new-interval") };
  }

  function setStatus(t) { const s = M.$("new-status"); if (s) s.textContent = t; }

  function updateConfirm() {
    const b = M.$("new-confirm");
    if (!b) return;
    const s = M.advanced.confirmState(ns.token, M.consoleState(), ns.entry);
    b.disabled = !s.enabled;
    if (ns.token) setStatus(s.hint);
  }

  function changed() {
    if (ns.entry !== null && M.staleEntry) M.staleEntry(ns.entry);
    ns.token = null; ns.entry = null;
    const box = M.$("new-acks");
    if (box) M.clear(box);
    ns.warnings = [];
    setStatus("");
    updateConfirm();
  }

  function acksTicked() {
    return Array.from(document.querySelectorAll("#new-acks input.new-ack")).filter((x) => x.checked).map((x) => x.getAttribute("data-id"));
  }

  function paintAcks(again) {
    const box = M.clear(M.$("new-acks"));
    if (!ns.warnings.length) return;
    box.append(M.el("div", { class: "panel warn" }, M.el("h3", { text: "Before planning: tick each warning" }),
      ns.warnings.map((w) => M.el("p", {}, M.el("label", {}, M.el("input", { type: "checkbox", class: "new-ack", "data-id": w.id,
                                                                            checked: Boolean(ns.token) }), " " + M.show(w.id + ": " + w.text)))),
      ns.token ? null : M.el("button", { type: "button", class: "primary", text: "Plan again with these ticks", onclick: again })));
  }

  function refused(r, title) {
    M.consoleEntry({ kind: "refusal", title, badge: "refused", node: M.advanced.errorNodes(M.el, r), cmdline: (r.data && r.data.cmdline) || "" });
    setStatus("refused: see the console (Esc)");
  }

  async function plan(body, title, again) {
    ns.token = null; ns.entry = null;
    updateConfirm();
    const r = await M.api("POST", "/api/plan", body);
    const d = r.data || {};
    ns.warnings = Array.isArray(d.warnings) ? d.warnings : [];
    if (r.status !== 200) {
      paintAcks(again);
      if (ns.warnings.length && d.plan) {
        M.consoleEntry({ kind: "plan", title: title + " (warnings to tick)", badge: "plan", node: M.advanced.planEntryNodes(M.el, d),
                         cmdline: d.cmdline || "" });
        setStatus("tick each warning, then plan again (the plan is in the console)");
        return;
      }
      refused(r, "Plan refused: " + title);
      return;
    }
    const e = M.consoleEntry({ kind: "plan", title, badge: "plan", node: M.advanced.planEntryNodes(M.el, d), cmdline: d.cmdline || "" });
    ns.token = d.token; ns.entry = e.id;
    paintAcks(again);
    updateConfirm();
  }

  async function doKeyless() {
    const f = form();
    const r = await M.api("POST", "/api/keyless", keylessBody(f));
    if (r.status !== 200) return refused(r, "Keyless check refused");
    ns.check = r.data.check;
    setStatus("keyless check of " + M.show(r.data.location, 200) + " (no credentials): see the console");
    await M.advanced.watchJob(r.data.job, r.data.cmdline, "Keyless check of " + M.show(r.data.location, 200));
    const s = await M.api("GET", "/api/keyless/" + encodeURIComponent(r.data.check));
    if (s.status !== 200) return refused(s, "Keyless check result");
    const res = s.data.result || {};
    M.consoleEntry({ kind: "keyless", title: "Keyless check result: " + M.show(r.data.location, 200), badge: res.ok ? "ok" : "failed",
                     node: M.advanced.keylessNodes(M.el, res), cmdline: r.data.cmdline || "" });
    setStatus("keyless check result: see the console");
  }

  function planEndpoint() {
    const f = form();
    return plan(endpointPlanBody(f, acksTicked(), ns.check), "Plan: mll probe", planEndpoint);
  }

  function planList() {
    const f = form();
    const why = listProblem(f.targets_text);
    if (why) { setStatus(why); return null; }
    return plan(listPlanBody(f, acksTicked()), "Plan: mll probe --targets (list)", planList);
  }

  async function doConfirm() {
    if (!M.advanced.confirmState(ns.token, M.consoleState(), ns.entry).enabled) return;
    const tok = ns.token;
    ns.token = null; ns.entry = null;
    updateConfirm();
    const r = await M.api("POST", "/api/confirm", { token: tok });
    if (r.status !== 200) return refused(r, "Confirm refused");
    setStatus("running: see the console");
    await M.advanced.watchJob(r.data.job, r.data.cmdline, "mll probe");
    if (M.advanced.loadLists) M.advanced.loadLists();
    setStatus("finished: the log is in the console");
  }

  async function doScan() {
    const r = await M.api("POST", "/api/run", localBody(form()));
    if (r.status !== 200) return refused(r, "Refused: mll scan");
    setStatus("running: see the console");
    await M.advanced.watchJob(r.data.job, r.data.cmdline, "mll scan");
    if (M.reloadCatalogue) M.reloadCatalogue();
    setStatus("finished: the log is in the console");
  }

  function importFile(ev) {
    const file = ev.target.files && ev.target.files[0];
    if (!file) return;
    if (file.size > TARGETS_MAX) { setStatus("the file is " + file.size + " bytes; at most " + TARGETS_MAX + " (60 KiB)"); return; }
    const rd = new FileReader();
    rd.addEventListener("load", () => { M.$("new-targets").value = String(rd.result || ""); changed(); });
    rd.addEventListener("error", () => setStatus("the file could not be read"));
    rd.readAsText(file);
  }

  function field(id, label, input, hint) {
    return M.el("div", { class: "field" }, M.el("label", { for: id, text: label }), input, hint ? M.el("div", { class: "hint", text: hint }) : null);
  }

  function modeBody(mode) {
    const el = M.el;
    if (mode === "local") {
      return el("div", {},
        field("new-path", "Model file or folder (absolute path) *", el("input", { type: "text", id: "new-path", autocomplete: "off", placeholder: "/path/to/model" }),
              "runs `mll scan PATH`: reads the files, sends nothing; mll's own home folder is refused"),
        el("div", { class: "actions" }, el("button", { type: "button", class: "primary", text: "Scan", onclick: doScan })));
    }
    if (mode === "list") {
      return el("div", {},
        field("new-targets", "Targets (one `URL|NAME MODEL` per line) *",
              el("textarea", { id: "new-targets", rows: "8", placeholder: "URL|NAME MODEL, one per line" }),
              "at most 60 KiB; a URL with user:password@ is refused. One key goes to one host only (--same-key-all-hosts is not offered)."),
        field("new-file", "Import a file (read in this page)", el("input", { type: "file", id: "new-file", accept: ".txt,text/plain", onchange: importFile })),
        el("div", { class: "field" }, el("label", {}, el("input", { type: "checkbox", id: "new-nokey" }), " --no-key (send no credential)")),
        field("new-parallel", "--parallel N", el("input", { type: "number", id: "new-parallel", min: "1", max: "32", step: "1" })),
        field("new-interval", "--host-interval S", el("input", { type: "number", id: "new-interval", min: "0", step: "any" })),
        el("p", { class: "muted small", text: "No keyless check for a list: each distinct host a key would reach needs its own tick." }),
        el("div", { class: "actions" }, el("button", { type: "button", class: "primary", text: "Plan", onclick: planList }),
           el("button", { type: "button", id: "new-confirm", text: "Confirm and run", disabled: true, "data-confirm": "1", onclick: doConfirm })));
    }
    return el("div", {},
      field("new-base", "Endpoint (URL or known name) *", el("input", { type: "text", id: "new-base", list: "dl-endpoints", autocomplete: "off", placeholder: "URL|NAME" })),
      field("new-model", "--model MODEL", el("input", { type: "text", id: "new-model", autocomplete: "off" })),
      el("div", { class: "field" }, el("label", {}, el("input", { type: "checkbox", id: "new-nokey" }), " --no-key (send no credential)")),
      el("div", { class: "actions" },
         el("label", {}, el("input", { type: "checkbox", id: "new-keyless-first", checked: true }), " keyless check first"),
         el("button", { type: "button", text: "Keyless check", onclick: doKeyless }),
         el("button", { type: "button", class: "primary", text: "Plan", onclick: planEndpoint }),
         el("button", { type: "button", id: "new-confirm", text: "Confirm and run", disabled: true, "data-confirm": "1", onclick: doConfirm })));
  }

  function render(container) {
    const el = M.el;
    M.clear(container);
    const tabs = el("div", { class: "modes", role: "radiogroup", "aria-label": "what to analyse" },
      MODES.map((m) => el("button", { type: "button", role: "radio", class: "small-btn" + (ns.mode === m.id ? " active" : ""),
                                      "aria-checked": ns.mode === m.id ? "true" : "false", text: m.label,
                                      onclick: () => { if (ns.mode !== m.id) { changed(); ns.mode = m.id; ns.check = null; render(container); } } })));
    const body = el("div", { id: "new-form" }, modeBody(ns.mode));
    body.addEventListener("input", changed);
    body.addEventListener("change", changed);
    container.append(el("h2", { text: "New analysis" }),
      el("p", { class: "muted", text: "Probe an endpoint, scan a local model, or probe a list of endpoints. Anything that sends requests is planned first; nothing is sent until you confirm." }),
      tabs, body, el("div", { id: "new-acks" }), el("p", { id: "new-status", class: "status", "aria-live": "polite" }));
    updateConfirm();
  }

  async function mount(container) {
    ns.token = null; ns.entry = null; ns.warnings = [];
    render(container);
  }

  if (M.onConsoleChange) M.onConsoleChange(() => { if (HAS_DOM) updateConfirm(); });

  M.newAnalysis = { TARGETS_MAX, MODES, endpointValues, endpointPlanBody, keylessBody, localBody, listPlanBody, listProblem,
                    targetsBytes, mount };
  if (typeof module !== "undefined") module.exports = M.newAnalysis;
})(typeof window !== "undefined" ? window : globalThis);
