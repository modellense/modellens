// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.17.0: the keyless check runs by itself: one Plan click = /api/keyless, its job
// awaited with the long-poll, then /api/plan with that check (server rules unchanged; review M1). Skipped with
// --no-key, with no key set (/api/start) and in list mode. Booleans are switches, --parallel/--host-interval sliders,
// the local path has a folder browser (widgets.js).
// mll-gui 0.7.0: New analysis (#/new, the "New" nav item, the empty Workbench). Three modes over existing
// commands and routes:
//  - Endpoint: Advanced's probe flow exactly (review M2): the keyless check (/api/keyless; 0.17.0: run by Plan) → /api/plan with
//    check/keyless_check/acks (the body from advanced.planBody) → the warnings to tick → Confirm.
//  - Local model: `scan PATH` through /api/run (the server checks the path).
//  - Import scan (0.36.0): `mll import aimap` as dry run → token → Import N profiles (stepbutton.js, always two steps).
//  - List: a pasted or imported (FileReader, read in the page) targets list as /api/plan's `targets_text` (≤ 60 KiB of
//    UTF-8); no keyless check (review M1); the server writes the file and owns it.
// Elements only through el()/textContent.
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};
  const HAS_DOM = typeof document !== "undefined";
  const TARGETS_MAX = 60 * 1024;
  const MODES = [{ id: "endpoint", label: "Endpoint" }, { id: "local", label: "Local model" }, { id: "list", label: "List" },
                 { id: "all", label: "Probe all" },            // 0.37.0
                 { id: "import", label: "Import scan" }];      // 0.36.0
  const KEYED_KEY = "mll-gui.probe-all.keyed";
  const IMPORT_MAX = 8;
  const PROBE = { path: ["probe"], label: "probe" };

  // ---------------------------------------------------------------- bodies (DOM-free)
  // 0.19.0: the guided probe (wizard.js) fills the same values plus the probe options it asks about; the plain form
  // never sets those, so its bodies are unchanged
  function endpointValues(f) {
    const v = {};
    if (f.base_url) v.base_url = f.base_url;
    if (f.model) v.model = f.model;
    if (f.style) v.style = f.style;
    if (f.no_key) v.no_key = true;
    if (f.auth_header && !f.no_key) v.auth_header = f.auth_header;
    if (f.intensity !== undefined && f.intensity !== null && f.intensity !== "") v.intensity = String(f.intensity);
    if (f.guardrail_level !== undefined && f.guardrail_level !== null && f.guardrail_level !== "") v.guardrail_level = String(f.guardrail_level);
    if (f.no_tokenizer) v.no_tokenizer = true;
    if (f.prompts && !f.no_key) v[f.prompts_field || "prompts"] = f.prompts;
    return v;
  }

  function endpointPlanBody(f, acks, check) {
    return M.advanced.planBody(PROBE, endpointValues(f), acks || [], f.keyless_first, check);
  }

  function keylessBody(f) { return { values: endpointValues(f) }; }

  function localBody(f) { return { path: ["scan"], values: f.path ? { path: f.path } : {} }; }

  function targetsBytes(text) { return new TextEncoder().encode(String(text || "")).length; }

  function listPlanBody(f, acks, skip, expect) {
    const v = {};
    if (f.no_key) v.no_key = true;
    if (f.no_key && f.chat_check) v.chat_check = true;     // 0.37.0: only with --no-key
    if (f.parallel) v.parallel = String(f.parallel);
    if (f.host_interval) v.host_interval = String(f.host_interval);
    if (f.intensity !== undefined && f.intensity !== null && f.intensity !== "" && f.intensity !== "0") v.intensity = String(f.intensity);   // 0.39.0
    const body = { path: ["probe"], values: v, targets_text: String(f.targets_text || ""), acks: acks || [] };
    return M.advanced.withSkip(body, skip === true, expect);   // 0.26.0; 0.32.0: expect_plan with it
  }

  // 0.33.0: the list plan's title says which hosts get the key and how many lines send none
  function listTitle(d) {
    const base = "Plan: mll probe --targets (list)";
    const hosts = d && Array.isArray(d.key_hosts) ? d.key_hosts.map((h) => M.show(h, 120)) : null;
    const none = d && Number.isInteger(d.keyless_parts) ? d.keyless_parts : 0;
    if (!hosts) return base;
    const parts = [];
    if (hosts.length) parts.push("the key goes to " + hosts.slice(0, 3).join(", ") + (hosts.length > 3 ? " and " + (hosts.length - 3) + " more" : ""));
    if (none) parts.push(none + (none === 1 ? " line sends" : " lines send") + " no key (keyless check)");
    return parts.length ? base + ": " + parts.join("; ") : base;
  }

  // a list over the cap is refused here too (the server answers 413)
  function listProblem(text) {
    const n = targetsBytes(text);
    if (!String(text || "").trim()) return "paste or import a list: one `URL|NAME` or `URL|NAME MODEL` per line";
    if (n > TARGETS_MAX) return "the list is " + n + " bytes; at most " + TARGETS_MAX + " (60 KiB)";
    return null;
  }

  // ---------------------------------------------------------------- 0.36.0: Import scan (DOM-free parts)
  // `mll import aimap` writes profiles, so it is always two steps (stepbutton.js kind "step": Plan first off never skips
  // it): Dry run (POST /api/import/dry-run {paths}, the job's end carries a token and the counts) → Import N profiles
  // (POST /api/import/confirm {token}). The server checks every path and the files' identity again at confirm.
  function importPaths(list) {
    return (Array.isArray(list) ? list : []).filter((p) => typeof p === "string").map((p) => p.trim()).filter(Boolean).slice(0, IMPORT_MAX);
  }
  function importCount(s) {
    const c = (s && s.counts) || {};
    return (Number(c.new) || 0) + (Number(c.updated) || 0);
  }
  function importLabels(n) {
    return { first: "Dry run", busy: "Dry run…", run: "Import " + n + (n === 1 ? " profile" : " profiles"), running: "Importing…",
             again: "Dry run again" };
  }
  // the dry run's (or the import's) counts, skipped reasons, files and profiles; text only
  function importSummaryNode(h, s) {
    if (!s || typeof s !== "object") return null;
    const c = s.counts || {};
    const row = (k, v) => h("tr", {}, h("td", { text: M.show(k, 120) }), h("td", { text: String(Number(v) || 0) }));
    const counts = h("table", { class: "ev-table import-counts" }, h("tr", {}, h("th", { text: "Profiles" }), h("th", { text: "Count" })),
      ["new", "updated", "unchanged"].map((k) => row(k, c[k])),
      Object.keys(s.skipped || {}).map((k) => row("skipped: " + k, s.skipped[k])));
    const files = Array.isArray(s.files) && s.files.length ? h("table", { class: "ev-table import-files" },
      h("tr", {}, h("th", { text: "File" }), h("th", { text: "Records" }), h("th", { text: "LLM records" })),
      s.files.map((f) => h("tr", {}, h("td", { text: M.show(f.name, 200) }), h("td", { text: String(Number(f.records) || 0) }),
                                     h("td", { text: String(Number(f.llm_records) || 0) })))) : null;
    const ps = Array.isArray(s.profiles) ? s.profiles : [];
    const profiles = ps.length ? h("table", { class: "ev-table import-profiles" },
      h("tr", {}, h("th", { text: "Status" }), h("th", { text: "ID" }), h("th", { text: "Where" }), h("th", { text: "Model" })),
      ps.map((p) => h("tr", {}, h("td", { text: M.show(p.status, 20) }), h("td", { text: M.show(p.id || "-", 12) }),
                                h("td", { text: M.show(p.location, 300) }), h("td", { text: M.show(p.model || "", 300) })))) : null;
    const more = Number(s.profiles_total) > ps.length ? h("p", { class: "muted small", text: "first " + ps.length + " of " + Number(s.profiles_total) + " profiles shown" }) : null;
    // 0.36.0 browser check: say whether this is the dry run (nothing written) or the import that wrote it
    const n = (k) => Number(c[k]) || 0;
    const what = (s.dry_run === true ? "Dry run: nothing written yet; Import would add " : "Imported: added ") + n("new") +
      ", updated " + n("updated") + ", unchanged " + n("unchanged") + ".";
    return h("div", { class: "import-summary" }, h("p", { class: "import-caption", text: what }), counts, files, profiles, more);
  }
  // the step button's options; v: {paths(), show(summary), done(job), refused(text), api, watchJob}
  function importStepOptions(v) {
    let count = 0;
    const no = (t) => { if (v.refused) v.refused(t); return null; };
    return {
      name: "Import scan", labels: () => importLabels(count),
      first: async (ctl) => {
        count = 0;
        const ps = importPaths(v.paths());
        if (!ps.length) return no("add at least one file (an absolute path)");
        const r = await v.api("POST", "/api/import/dry-run", { paths: ps });
        if (r.status !== 200) return no(M.show((r.data && r.data.error) || ("HTTP " + r.status), 400));
        ctl.job(r.data.job);
        const d = await v.watchJob(r.data.job, r.data.cmdline, "Dry run: mll import aimap");
        if (!d) return null;
        if (d.summary) { count = importCount(d.summary); v.show(d.summary); }
        if (d.error) return no(M.show(d.error, 400));
        return typeof d.token === "string" && d.token ? d.token : null;
      },
      second: async (tok, ctl) => {
        const r = await v.api("POST", "/api/import/confirm", { token: tok });
        if (r.status !== 200) { no(M.show((r.data && r.data.error) || ("HTTP " + r.status), 400)); return; }
        ctl.job(r.data.job);
        const d = await v.watchJob(r.data.job, r.data.cmdline, "mll import aimap");
        if (d && d.error) no(M.show(d.error, 400));
        if (v.done) v.done(d);
      },
    };
  }

  // ---------------------------------------------------------------- 0.17.0: the automatic keyless check (DOM-free)
  // the check runs before a keyed endpoint plan: not with --no-key, not when no key is set (keySet false; unknown =
  // run it, the server decides), never for a list; 0.21.3: only for the styles with a keyless check (advanced.keylessStyle)
  function needsCheck(f, keySet) { return !f.no_key && keySet !== false && M.advanced.keylessStyle(f.style); }

  function targetHost(base) {
    const s = String(base || "").trim();
    const m = /^[a-z][a-z0-9+.-]*:\/\/(?:[^/?#@]*@)?([^/?#]*)/i.exec(s);
    return m ? m[1].toLowerCase() : s;
  }

  // 0.40.0 (core 0.60.0): the wizard's anonymous-only choice (the endpoint form's --no-key switch is gone)
  const NOKEY_HINT = "Anonymous only: the probe sends no credential at all (--auth anonymous): the anonymous checks and, once a day, " +
    "one chat check without a key.";

  function planHint(f, keySet) {
    if (f.no_key) return "Plan sends nothing: it shows what the probe would send (no credential, so no keyless check).";
    if (keySet === false) return "Plan sends nothing: no key is set, so there is no keyless check (nothing keyed to warn about).";
    if (!M.advanced.keylessStyle(f.style)) return "Plan sends nothing: " + M.show(f.style, 40) + " style has no keyless check " +
      "(it learns nothing without a key), so Plan only shows what the probe would send.";        // 0.21.3
    const host = targetHost(f.base_url);
    return "Plan first sends one GET /models without a key to " + (host ? M.show(host, 200) : "<host>") +
      " (the keyless check) and stores its answer; then it plans.";
  }

  // one Plan click: the keyless check (when needed) → its result → /api/plan with its token. deps: {api, watchJob,
  // keylessResult(started, result)}; `reuse` = a check token kept from this click's earlier plan (Plan again with ticks)
  function endpointFlow(f, keySet, acks, deps, reuse, skip, expect) {
    const need = needsCheck(f, keySet);
    return M.advanced.keylessThenPlan(endpointValues(f), need,
      (check) => M.advanced.withSkip(endpointPlanBody(Object.assign({}, f, { keyless_first: need }), acks, check), skip, expect), deps, reuse);
  }

  // ---------------------------------------------------------------- 0.37.0 (review M1): Probe all (DOM-free)
  // the switch's stored state: "on" = use the key (keyed parts for the ticked hosts), anything else = anonymous
  function keyedStored(storage) {
    try { return Boolean(storage) && storage.getItem(KEYED_KEY) === "on"; } catch (e) { return false; }
  }
  function saveKeyed(storage, on) {
    try { if (storage) storage.setItem(KEYED_KEY, on ? "on" : "off"); } catch (e) { /* private mode: not kept */ }
  }
  function probeAllQuery(keyed, hosts) {
    return "/api/probe-all?keyed=" + (keyed ? "1" : "0") + (hosts || []).map((h) => "&host=" + encodeURIComponent(h)).join("");
  }
  // the plan body of one part: the client names the part and the digest it saw, never the lines
  function probeAllBody(st, n, acks) {
    const b = { keyed: Boolean(st.keyed), part: n, digest: String(st.doc && st.doc.digest || ""), acks: acks || [] };
    const lv = M.intensity ? M.intensity.level(st.intensity) : null;     // 0.39.0: 0 = the CLI default, never sent
    if (lv) b.intensity = lv;
    return b;
  }
  // Tick all = exactly the offered key hosts (each still its own keyed part, planned first); off = none
  function tickAll(keyHosts, on) {
    return new Set(on ? (keyHosts || []).map((h) => h.origin) : []);
  }
  function allTicked(ticked, keyHosts) {
    const kh = keyHosts || [];
    return kh.length > 0 && kh.every((h) => ticked.has(h.origin));
  }
  const SKIP_TEXT = { imported: "imported only (never measured by mll)", unclean: "a location that cannot be sent to",
                      duplicate: "duplicates", nothing_keyless: "nothing to send without a key" };
  function probeAllSummary(d) {
    if (!d || !Array.isArray(d.parts)) return "";
    const parts = d.parts, anon = parts.filter((p) => p.kind === "anonymous"), keyed = parts.filter((p) => p.kind === "keyed");
    const lines = (xs) => xs.reduce((a, p) => a + (Number(p.count) || 0), 0);
    let t = (d.profiles || 0) + " endpoint profiles: " + lines(anon) + " probed without a key in " + anon.length +
      (anon.length === 1 ? " part" : " parts");
    if (keyed.length) t += ", " + lines(keyed) + " with your key in " + keyed.length + (keyed.length === 1 ? " part" : " parts") +
      " (one host each)";
    const sk = Object.entries(d.skipped || {}).filter(([, n]) => n > 0).map(([k, n]) => n + " " + (SKIP_TEXT[k] || k));
    if (sk.length) t += ". Skipped: " + sk.join(", ");
    if (d.key_elsewhere) t += ". Your key looks like a " + M.show(d.key_vendor, 40) + " key, so " + d.key_elsewhere +
      " profile(s) on other hosts run without it";
    return t + ".";
  }

  // 0.41.0: what a part holds. Hosts come from the core (`parts[].hosts`: [{host, lines}], most lines
  // first); a keyed part has one origin. `partHosts` = the cell's short text; `findHosts` = the parts holding a host whose
  // name contains every word typed (case folded), with that host's lines.
  function partHostList(p) {
    return (Array.isArray(p && p.hosts) ? p.hosts : []).filter((x) => x && typeof x.host === "string" && Number.isInteger(x.lines));
  }
  function partHosts(p, shown) {
    const hs = partHostList(p);
    if (!hs.length) return p && p.origin ? String(p.origin) : "-";
    const k = Number.isInteger(shown) ? shown : 3;
    const head = hs.slice(0, k).map((x) => x.host + " (" + x.lines + ")").join(", ");
    return (hs.length === 1 ? head : hs.length + " hosts: " + head + (hs.length > k ? ", +" + (hs.length - k) + " more" : ""));
  }
  function findHosts(parts, q) {
    const words = String(q || "").toLowerCase().split(/\s+/).filter(Boolean);
    if (!words.length) return null;
    const out = [];
    for (const p of parts || []) {
      const hit = partHostList(p).filter((x) => words.every((w) => x.host.toLowerCase().includes(w)));
      if (hit.length) out.push({ n: p.n, hosts: hit });
    }
    return out;
  }
  const HOSTS_HELP = "The hosts a part sends to, with each host's lines. A host's lines stay in one part where they fit (a host with " +
    "more than 256 lines fills several). Open a row's hosts to see them all.";
  const LINES_HELP = "One `--targets` line per endpoint profile (a URL, and the MODEL when the profile has one). At most 256 lines a part.";
  const MODEL_HELP = "Lines that name a MODEL: they get the chat checks (and the key, in a keyed part). The other lines name only a URL: " +
    "the keyless check of that host (listings and service probes, no credential, no chat).";
  const DUP_HELP = "The same endpoint and model stored twice under two spellings of its URL (a full chat URL such as …/v1/chat/completions " +
    "and its base …/v1, or an explicit :443). Probe all sends each target once and skips the repeat. Show them opens the Models list on " +
    "its Duplicates filter, where Deduplicate all removes the repeats after a dry run. Deduplicate keeps the profile with the most detail, " +
    "which may be the one listed here as skipped.";

  // ---------------------------------------------------------------- the page
  const ns = { mode: "endpoint", check: null, token: null, entry: null, warnings: [], keySet: null, specs: null,
               guided: false, pending: null,       // 0.19.0: the guided probe, and a prefill waiting for the next mount
               // 0.26.0: the one button's state
               busy: null, job: null, keylessJob: null, refused: false, planDoc: null, planDigest: null, armed: false,
               intensity: null,
               gen: 0, frame: null };       // 0.43.0 (E, review M3): the form's generation; the mounted page's parts     // 0.39.0: one value for Endpoint, List and Probe all; first the Options default
  // the page's intensity: the Options default until the user picks one here
  function pageIntensity() {
    if (ns.intensity === null) ns.intensity = M.intensity ? M.intensity.current() : 0;
    return ns.intensity;
  }
  function intensityField(id, onchange) {
    return M.el("div", { class: "field" }, M.el("label", { for: id + "-range", text: "--intensity N" }),
      M.intensity.node(M.el, { id, value: pageIntensity(), onchange: (n) => { ns.intensity = n; if (onchange) onchange(n); } }));
  }
  const W = () => M.widgets;

  function $v(id) { const n = M.$(id); return n ? n.value : ""; }

  function form() {
    if (ns.mode === "endpoint" && ns.guided && M.wizard) return M.wizard.currentFields();
    // 0.40.0 (core 0.60.0): no --no-key or Chat check switch: the core runs the anonymous checks itself and the key only
    // where one is bound (the plan's `checks:` line says which)
    return { base_url: $v("new-base"), model: $v("new-model"), no_key: false, chat_check: false,
             path: $v("new-path"), targets_text: $v("new-targets"), parallel: W().readSlider(M.$("new-parallel")),
             host_interval: W().readSlider(M.$("new-interval")),
             intensity: M.intensity ? M.intensity.formValue(pageIntensity()) : "" };
  }

  function setStatus(t) { const s = M.$("new-status"); if (s) s.textContent = t; }

  // 0.26.0: one button for Endpoint, Guided and List (id new-confirm); runbutton.js says what it is
  function runInput() {
    const cs = M.consoleState();
    const e = cs && cs.entries ? cs.entries.find((x) => x.id === ns.entry) : null;
    const ticked = HAS_DOM ? M.tickedCount(ns.warnings, acksTicked()) : 0;
    return { kind: "plan", running: Boolean(ns.job), pending: ns.busy === "keyless" && typeof ns.keylessJob !== "string" ? "keyless-wait" : ns.busy, warnings: ns.token ? [] : ns.warnings, ticked,
             refused: ns.refused, token: ns.token, stale: Boolean(e && e.stale),
             shown: M.advanced.confirmState(ns.token || (ns.planDigest ? "ticks" : null), cs, ns.entry).enabled, armed: ns.armed,   // 0.32.0
             planFirst: M.runButton ? M.runButton.current() : true, canSkip: true, doc: ns.planDoc, digest: ns.planDigest };
  }
  function updateConfirm() {
    const b = M.$("new-confirm");
    if (!b || !M.runButton) return;
    const st = M.runButton.state(runInput());
    M.runButton.paint(b, st, () => { ns.armed = true; updateConfirm(); });
    if (ns.token && st.action === "show") setStatus(M.advanced.confirmState(ns.token, M.consoleState(), ns.entry).hint);
  }
  if (M.runButton) M.runButton.onPlanFirstChange(() => { if (HAS_DOM) updateConfirm(); });

  function press(ev) {
    if (M.runButton && !M.runButton.pressOk(ev)) return;
    const st = M.runButton.state(runInput());
    if (st.disabled) return;
    if (st.action === "stop") { const id = ns.job || ns.keylessJob; if (typeof id === "string") M.stopJob(id); return; }
    if (st.action === "show") { if (M.openDrawer) M.openDrawer(); if (M.showEntry) M.showEntry(ns.entry); return; }
    if (st.action === "run") return doConfirm();
    const skip = st.action === "skip";
    const expect = st.expect ? ns.planDigest : null;      // 0.32.0: the plan the ticks are for
    if (st.action === "plan" || skip) return ns.mode === "list" ? planList(skip, expect) : planEndpoint(ns.warnings.length > 0, skip, expect);
  }

  function updateHint() {
    const hn = M.$("new-plan-hint");
    if (hn && ns.mode === "endpoint") hn.textContent = planHint(form(), ns.keySet);
  }

  function changed() {
    if (ns.entry !== null && M.staleEntry) M.staleEntry(ns.entry);
    ns.gen++;                                        // a plan still on its way belongs to the old form
    ns.token = null; ns.entry = null; ns.check = null;
    ns.refused = false; ns.planDoc = null; ns.planDigest = null; ns.armed = false;
    ns.offerGen = (ns.offerGen || 0) + 1;            // 0.41.0: a pending save offer is stale
    const box = M.$("new-acks");
    if (box) M.clear(box);
    const offer = M.$("new-offer");
    if (offer) M.clear(offer);
    ns.warnings = [];
    setStatus("");
    updateHint();
    updateConfirm();
  }

  function acksTicked() {
    return Array.from(document.querySelectorAll("#new-acks input.new-ack")).filter((x) => x.checked).map((x) => x.getAttribute("data-id"));
  }

  function paintAcks(again) {
    const box = M.clear(M.$("new-acks"));
    if (!ns.warnings.length) return;
    box.append(M.el("div", { class: "panel warn" }, M.el("h3", { text: M.tickHeading(ns.warnings.length) }),
      ns.warnings.map((w) => M.el("p", {}, M.el("label", {}, M.el("input", { type: "checkbox", class: "new-ack", "data-id": M.ackId(w),
                                                                            checked: Boolean(ns.token) }), " " + M.warningText(w)))),
      null));
    box.onchange = (ev) => { ev.stopPropagation(); ns.armed = false; updateConfirm(); };   // 0.32.0 (review m4): a tick change re-arms   // 0.26.0: the one button follows the ticks
  }

  function refused(r, title) {
    ns.refused = true;
    M.consoleEntry({ kind: "refusal", title, badge: "refused", node: M.advanced.errorNodes(M.el, r), cmdline: (r.data && r.data.cmdline) || "" });
    setStatus("refused: see the console (Esc)");
  }

  // 0.43.0 (review M3): a plan that comes back after the form changed (another sub-tab, another value) is shown as stale and
  // never armed; its token runs out unused. One that already ran (Plan first off) is followed as always.
  function lateReply(r, title, gen) {
    const d = r.data || {};
    if (gen === ns.gen || (r.status === 200 && d.ran === true)) return false;
    const e = M.consoleEntry({ kind: "plan", title: title + " (the form changed since: plan again)", badge: r.status === 200 ? "plan" : "refused",
                               node: d.plan ? M.advanced.planEntryNodes(M.el, d) : M.advanced.errorNodes(M.el, r), cmdline: d.cmdline || "" });
    if (e && M.staleEntry) M.staleEntry(e.id);
    updateConfirm();
    return true;
  }

  function planReply(r, title, again) {
    const d = r.data || {};
    ns.warnings = Array.isArray(d.warnings) ? d.warnings : [];
    if (r.status !== 200) {
      paintAcks(again);
      if (ns.warnings.length && d.plan) {
        const e = M.consoleEntry({ kind: "plan", title: title + (ns.warnings.length === 1 ? " (a warning to tick)" : " (warnings to tick)"), badge: "plan",
                                   node: M.advanced.planEntryNodes(M.el, d), cmdline: d.cmdline || "" });
        // 0.32.0: the plan the ticks are for; the button runs it once every warning is ticked
        ns.entry = e ? e.id : null; ns.planDoc = d.plan; ns.planDigest = typeof d.plan_digest === "string" ? d.plan_digest : null;
        setStatus(M.tickHint(ns.warnings.length, M.runButton ? M.runButton.current() : true));
        updateConfirm();
        return;
      }
      refused(r, "Plan refused: " + title);
      return;
    }
    const ran = d.ran === true;
    const e = M.consoleEntry({ kind: "plan", title: title + (ran ? " (run at once: Plan first is off)" : ""), badge: "plan",
                               node: M.advanced.planEntryNodes(M.el, d), cmdline: d.plan_cmdline || d.cmdline || "" });
    if (ran) { ns.warnings = []; paintAcks(again); return follow(d); }
    if (d.token) { ns.token = d.token; ns.entry = e.id; ns.planDoc = d.plan || null; } else ns.refused = true;
    paintAcks(again);
    if (d.stopped) setStatus("stopped at the plan: " + M.show(d.stopped, 300));
    updateConfirm();
  }

  async function follow(d) {
    ns.job = d.job;
    // 0.41.0: the offer matches the URL as it was run, and is drawn only while nothing changed since
    const typed = ns.mode === "endpoint" ? form().base_url : "", gen = ns.offerGen = (ns.offerGen || 0) + 1;
    const same = ns.runGen === ns.gen;               // 0.43.0 (review W4): the form is still the one that ran
    updateConfirm();
    setStatus("running: see the console");
    try { await M.advanced.watchJob(d.job, d.cmdline, "mll probe"); } finally { ns.job = null; updateConfirm(); }
    if (M.advanced.loadLists) M.advanced.loadLists();
    setStatus("finished: the log is in the console");
    // 0.41.0: offer to keep what was probed in endpoints.yaml (nothing written without Save)
    if (same && M.saveOffer && (ns.mode === "endpoint" || ns.mode === "list") && gen === ns.offerGen)
      M.saveOffer(M.$("new-offer"), typed, { current: () => gen === ns.offerGen });
  }

  function keylessResult(started, res) {
    M.consoleEntry({ kind: "keyless", title: "Keyless check result: " + M.show(started.location, 200), badge: res.ok ? "ok" : "failed",
                     node: M.advanced.keylessNodes(M.el, res), cmdline: started.cmdline || "" });
  }

  async function planEndpoint(reuse, skip, expect) {
    const acks = acksTicked();
    ns.token = null; ns.entry = null; ns.planDoc = null; ns.planDigest = null; ns.armed = false; ns.refused = false; ns.warnings = [];
    ns.busy = "plan";
    setStatus("");
    updateConfirm();
    const f = form(), gen = ns.runGen = ns.gen;
    let res;
    try {
      if (needsCheck(f, ns.keySet) && !(reuse && ns.check)) {
        setStatus("keyless check of " + M.show(targetHost(f.base_url), 200) + " (no credentials): see the console");
        ns.busy = "keyless"; updateConfirm();
      }
      const watch = (id, cmdline, title) => { ns.keylessJob = id; updateConfirm(); return M.advanced.watchJob(id, cmdline, title); };
      res = await endpointFlow(f, ns.keySet, acks, { api: M.api, watchJob: watch, keylessResult }, reuse ? ns.check : null, skip, expect);
    } finally { ns.busy = null; ns.keylessJob = null; updateConfirm(); }
    if (lateReply(res.refused || res.plan, res.refused ? res.title : "Plan: mll probe", gen)) return;
    if (res.refused) return refused(res.refused, res.title);
    ns.check = res.check;
    planReply(res.plan, "Plan: mll probe", () => planEndpoint(true));
  }

  async function planList(skip, expect) {
    const f = form();
    const why = listProblem(f.targets_text);
    if (why) { setStatus(why); return; }
    const acks = acksTicked(), gen = ns.runGen = ns.gen;
    ns.token = null; ns.entry = null; ns.planDoc = null; ns.planDigest = null; ns.armed = false; ns.refused = false; ns.warnings = [];
    ns.busy = "plan";
    setStatus("");
    updateConfirm();
    let r;
    try { r = await M.api("POST", "/api/plan", listPlanBody(f, acks, skip === true, expect)); } finally { ns.busy = null; updateConfirm(); }
    if (lateReply(r, listTitle(r.data), gen)) return;
    planReply(r, listTitle(r.data), planList);
  }

  async function doConfirm() {
    if (!M.advanced.confirmState(ns.token, M.consoleState(), ns.entry).enabled) return;
    const tok = ns.token, gen = ns.runGen = ns.gen;
    ns.token = null; ns.entry = null; ns.armed = false;
    ns.busy = "plan";
    updateConfirm();
    let r;
    try { r = await M.api("POST", "/api/confirm", { token: tok }); } finally { ns.busy = null; updateConfirm(); }
    if (r.status !== 200) return lateReply(r, "Run refused", gen) ? undefined : refused(r, "Run refused");
    return follow(r.data);
  }

  async function doScan() {
    const gen = ns.gen, r = await M.api("POST", "/api/run", localBody(form()));
    if (r.status !== 200) return lateReply(r, "Refused: mll scan", gen) ? undefined : refused(r, "Refused: mll scan");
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
    // 0.41.0: the help is a "?" beside the label (hover or focus), not text in the page
    return M.el("div", { class: "field" }, M.fieldHead(M.el, M.el("label", { for: id, text: label }), hint), input);
  }

  // 0.36.0: up to 8 path fields (+ Browse…), Dry run → the counts → Import N profiles
  function importBody() {
    const el = M.el;
    const list = el("div", { class: "import-paths" });
    const review = el("div", { class: "import-review" });
    const say = el("p", { class: "bad small", "aria-live": "polite" });
    let n = 0;
    const add = () => {
      if (n >= IMPORT_MAX) return;
      const id = "new-import-" + n;
      n++;
      list.append(field(id, "AIMap export file " + n + (n === 1 ? " (absolute path) *" : " (absolute path)"),
                        W().pathField(el, id, { placeholder: "/path/to/endpoints.jsonl", class: "import-path" })));
      addBtn.disabled = n >= IMPORT_MAX;
    };
    const addBtn = el("button", { type: "button", class: "small-btn", text: "Add file", onclick: add });
    const acts = el("div", { class: "actions" });
    const box = el("div", { class: "import-form" },
      el("p", { class: "muted small", text: "Reads AIMap endpoint exports you hold (REST pages, one document, mongoexport JSON Lines or --jsonArray) and makes one endpoint profile per endpoint and model. Sends nothing. The dry run shows what would be written; nothing is written until you press Import. Files inside mll's own home folder are refused." }),
      list, el("div", { class: "actions" }, addBtn), acts, say, review);
    add();
    const paths = () => Array.from(list.querySelectorAll("input.import-path")).map((x) => x.value);
    const v = { paths, api: (a, b, c) => M.api(a, b, c), watchJob: (id, cmd, title) => M.watchJob(id, cmd, title),
                show: (s) => { M.clear(review); const nd = importSummaryNode(el, s); if (nd) review.append(nd); },
                refused: (t) => { say.textContent = t; M.clear(review); },   // browser check: no stale table beside a refusal
                done: (d) => { if (M.reloadCatalogue) M.reloadCatalogue(); if (d && d.summary) { M.clear(review); const nd = importSummaryNode(el, d.summary); if (nd) review.append(nd); } } };
    const o = importStepOptions(v);
    const first = o.first;
    o.first = (ctl) => { say.textContent = ""; M.clear(review); return first(ctl); };
    M.stepButton.local(acts, Object.assign(o, { watch: [list], onStale: () => { M.clear(review); say.textContent = ""; } }));
    return box;
  }

  // 0.37.0: the Probe all form: the hosts to tick, then one row per part with its own Plan/Run button
  // (a keyed part is always planned first). 0.40.0 (core 0.60.0, check ladder): no Use my key or Chat check switch: every
  // part runs the anonymous checks; a tick binds MODELLENS_API_KEY to that host for good (`mll keys bind`, the stored
  // consent), an untick unbinds it; vendor variables need no tick (their own hosts only)
  const pa = { keyed: true, chat: false, hosts: new Set(), doc: null, done: new Set(), seq: 0, find: "",
               sortP: { by: null }, sortH: { by: null }, sortD: { by: null } };      // the three tables' header sorts
  function probeAllForm() {
    const el = M.el;
    const out = el("div", { class: "probe-all-out" });
    const hostsBox = el("div", { class: "probe-all-hosts" });
    const say = el("p", { class: "status small", "aria-live": "polite" });
    const paOffer = el("div", { class: "pa-offer" });       // 0.41.0: probed endpoints endpoints.yaml does not name
    async function bindHost(origin, on) {
      const r = await M.api("POST", on ? "/api/keys/bind" : "/api/keys/unbind", { host: origin });
      if (r.status !== 200) say.textContent = M.show(r.data && r.data.error, 300);
    }
    async function load() {
      const seq = ++pa.seq;
      M.clear(out); M.clear(hostsBox);
      M.loading(out, "the parts", { screen: true, label: "reading the catalogue…" });   // the size of every other view
      let r;
      try { r = await M.api("GET", probeAllQuery(true, [])); } finally { if (seq === pa.seq) M.clear(out); }
      if (seq !== pa.seq) return;
      if (r.status !== 200) { say.textContent = M.show(r.data && r.data.error, 300); return; }
      pa.doc = r.data;
      pa.hosts = new Set((pa.doc.key_hosts || []).filter((h) => h.bound || h.ticked).map((h) => h.origin));
      say.textContent = "";
      paintHosts(); paintParts();
    }
    function paintHosts() {
      M.clear(hostsBox);
      const kh = pa.doc && Array.isArray(pa.doc.key_hosts) ? pa.doc.key_hosts : [];
      if (!kh.length) return;          // nothing to tick: vendor keys need none, and without MODELLENS_API_KEY there is no choice
      hostsBox.append(el("p", { class: "small", text: "Send MODELLENS_API_KEY to the hosts you tick (each runs as its own part, planned first). A tick is kept (`mll keys bind`); untick to take it back:" }));
      const tickAllSw = W().switchNode(el, { id: "pa-tick-all", text: "Tick all", label: "Tick all hosts", checked: allTicked(pa.hosts, kh),
        onchange: async (on) => { for (const o of tickAll(kh, true)) if (on !== pa.hosts.has(o)) await bindHost(o, on); load(); } });
      const rows = kh.map((h) => {
        const box = el("input", { type: "checkbox", class: "pa-host", checked: pa.hosts.has(h.origin),
                                  "aria-label": "Send your key to " + M.show(h.origin, 200) });
        box.addEventListener("change", async (ev) => { ev.stopPropagation(); await bindHost(h.origin, box.checked); load(); });
        return el("tr", { class: "pa-host-row" }, el("td", { class: "pa-tick" }, box), el("td", { text: M.show(h.origin, 200) }),
                  el("td", { class: "num", text: String(h.profiles) }));
      });
      const head = el("tr", {}, el("th", { text: "Key" }), el("th", { text: "Host" }), el("th", { class: "num", text: "Profiles" }));
      hostsBox.append(el("div", { class: "pa-host-box" },
        el("div", { class: "pa-host-head" }, tickAllSw, el("span", { class: "muted small", text: pa.hosts.size + " of " + kh.length + " ticked" })),
        M.sortable(el("table", { class: "pa-host-table" }, el("thead", {}, head), el("tbody", {}, rows)), kh,
          [{ desc: true, get: (h) => (pa.hosts.has(h.origin) ? 1 : 0) }, (h) => h.origin, { desc: true, get: (h) => h.profiles }], { state: pa.sortH })));
    }
    function paintParts() {
      M.clear(out);
      out.append(paOffer);
      const d = pa.doc;
      // a part that ran changes the catalogue, so the next plan may answer 409: Read again fetches the parts afresh
      out.append(el("p", { class: "muted" }, probeAllSummary(d) + " ",
        el("button", { type: "button", class: "small-btn pa-reread", text: "Read again", title: "read the catalogue's parts again (no request is sent)",
                       onclick: () => load() })));
      const dl = Array.isArray(d.duplicates) ? d.duplicates : [];
      if (dl.length) {          // 0.41.0: which profiles the skipped duplicates repeat
        const n = (d.skipped && d.skipped.duplicate) || dl.length;
        out.append(el("details", { class: "pa-dups" },
          el("summary", { text: n + (n === 1 ? " duplicate skipped" : " duplicates skipped") }),
          el("p", { class: "muted small" }, "Why they are skipped and how to remove them", M.helpTip(el, DUP_HELP)),
          M.sortable(M.evTable(el, el("tr", {}, ["Skipped", "Location", "Model", "Same target as", "Location"].map((t) => el("th", { text: t }))),
            dl.map((x) => el("tr", {}, el("td", {}, el("code", { text: M.show(x.id, 12) })), M.longCell(el, M.show(x.location, 300)),
                                     el("td", { text: x.model ? M.show(x.model, 120) : "-" }),
                                     el("td", {}, el("code", { text: M.show(x.kept, 12) })), M.longCell(el, M.show(x.kept_location, 300))))),
            dl, [(x) => x.id, (x) => x.location, (x) => x.model, (x) => x.kept, (x) => x.kept_location], { state: pa.sortD }),
          M.showDuplicates ? el("p", {}, el("button", { type: "button", class: "small-btn", text: "Show them in the Models list",
                                                        title: "the Duplicates filter: Deduplicate all runs the removal dry run first", onclick: () => M.showDuplicates() })) : null));
      }
      if (!d.parts.length) { out.append(el("p", { class: "muted", text: "Nothing to probe." })); return; }
      // 0.41.0: which part holds a host: a filter over the parts' hosts (nothing is sent)
      const find = el("input", { type: "search", class: "pa-find", placeholder: "Find a host, e.g. openrouter", autocomplete: "off",
                                 spellcheck: "false", maxlength: "200", value: pa.find || "", "aria-label": "Find which part holds a host" });
      const found = el("p", { class: "muted small pa-found", "aria-live": "polite" });
      // the column help sits above the table (a tip inside the table's scroller would be clipped)
      const legend = el("p", { class: "muted small pa-legend" }, "Columns:",
        [["Hosts", HOSTS_HELP], ["Lines", LINES_HELP], ["With a model", MODEL_HELP]].map(([t, tip]) => el("span", { class: "pa-term" }, " " + t, M.helpTip(el, tip))));
      const head = el("tr", {}, ["Part", "Sends", "Style", "Hosts", "Lines", "With a model", ""].map((t) => el("th", { text: t })));
      const rows = d.parts.map((p) => {
        const cell = el("td", { class: "pa-run" });
        const hs = partHostList(p);
        const hostCell = hs.length > 1
          ? el("td", { class: "pa-hosts" }, el("details", {}, el("summary", { text: partHosts(p) }),
              el("ul", { class: "pa-host-list" }, hs.map((x) => el("li", { "data-host": x.host }, el("span", { text: M.show(x.host, 200) }),
                                                                     el("span", { class: "muted", text: " · " + x.lines + (x.lines === 1 ? " line" : " lines") }))))))
          : el("td", { class: "pa-hosts", text: M.show(partHosts(p), 300) });
        const tr = el("tr", { class: pa.done.has(d.digest + ":" + p.n) ? "done" : "", "data-part": String(p.n) },
          el("td", { text: String(p.n) + (pa.done.has(d.digest + ":" + p.n) ? " ✓" : "") }),
          el("td", { text: p.kind === "keyed" ? "key " + M.show(p.key_var || "", 40) : "anonymous checks" }),
          el("td", { text: M.show(p.style, 20) }), hostCell,
          el("td", { class: "num", text: String(p.count) }), el("td", { class: "num", text: String(p.with_model) }), cell);
        M.stepButton.plan(cell, { path: ["probe"], name: "Part " + p.n, values: () => ({}), route: "/api/probe-all/plan",
          body: (v, acks) => probeAllBody(Object.assign({}, pa, { intensity: pageIntensity() }), p.n, acks), canSkip: p.kind !== "keyed",
          onDone: () => { pa.done.add(d.digest + ":" + p.n); if (M.reloadCatalogue) M.reloadCatalogue();
                          if (M.saveOffer) M.saveOffer(paOffer, ""); } });     // 0.41.0 (review M4)
        return tr;
      });
      const table = M.sortable(M.evTable(el, head, rows), d.parts, [(p) => p.n, (p) => (p.kind === "keyed" ? "key " + (p.key_var || "") : "anonymous checks"),
        (p) => p.style, (p) => partHosts(p), { desc: true, get: (p) => p.count }, { desc: true, get: (p) => p.with_model }, null], { state: pa.sortP });
      const applyFind = () => {
        pa.find = find.value;
        const hits = findHosts(d.parts, find.value);
        const by = new Map((hits || []).map((x) => [x.n, x]));
        for (const tr of table.querySelectorAll("tr[data-part]")) {
          const hit = by.get(Number(tr.getAttribute("data-part")));
          tr.classList.toggle("pa-hit", Boolean(hits && hit));
          tr.classList.toggle("pa-miss", Boolean(hits && !hit));
          const det = tr.querySelector("details");
          if (det) det.open = Boolean(hit);
          for (const li of tr.querySelectorAll("li[data-host]")) {
            li.classList.toggle("pa-hit", Boolean(hit && hit.hosts.some((x) => x.host === li.getAttribute("data-host"))));
          }
        }
        if (!hits) { found.textContent = ""; return; }
        found.textContent = hits.length
          ? hits.map((x) => "part " + x.n + ": " + x.hosts.slice(0, 4).map((h) => h.host + " (" + h.lines + ")").join(", ") +
                                 (x.hosts.length > 4 ? ", +" + (x.hosts.length - 4) + " more" : "")).join(" · ")
          : "No part sends to a host matching " + M.show(String(find.value).trim(), 120) + ".";
      };
      find.addEventListener("input", applyFind);
      out.append(el("div", { class: "actions pa-find-row" }, el("label", { text: "Which part holds a host?" }), find), found, legend, table);
      applyFind();
    }
    const box = el("div", { class: "probe-all" },
      el("p", { class: "muted small" }, "Probes every endpoint profile in the catalogue, in parts of at most 256 lines.",
        M.helpTip(el, "Every part runs the anonymous checks (no credential; one chat check per line with a MODEL, at most once a day). A key goes only to its own hosts: a vendor variable to its vendor, MODELLENS_API_KEY to the hosts ticked below, one host per part, each part planned first. Imported scans are skipped.")),
      hostsBox,
      intensityField("pa-int", () => { if (pa.doc) paintParts(); }),     // 0.39.0: a new level drops every part's plan
      say, out);
    box.addEventListener("change", (ev) => ev.stopPropagation());
    box.addEventListener("input", (ev) => ev.stopPropagation());
    load();
    return box;
  }

  // probe's list-mode bounds from command_tree() (/api/tree's `list_mode`); the CLI's own if the tree lacks them
  const LIST_FALLBACK = { parallel: { name: "parallel", kind: "int", min: 1, max: 32, default: null },
                          host_interval: { name: "host_interval", kind: "float", min: 0, max: 3600, default: null } };
  function listSpecs(tree) {
    const out = Object.assign({}, LIST_FALLBACK);
    for (const g of tree || []) for (const c of g.commands || []) {
      if (c.label !== "probe") continue;
      for (const f of c.list_mode || []) if (out[f.name]) out[f.name] = f;
    }
    return { parallel: W().sliderSpec(out.parallel), host_interval: W().sliderSpec(out.host_interval) };
  }

  function switchField(id, text, hint) {
    return M.el("div", { class: "field" }, M.fieldHead(M.el, M.el("label", { class: "sw-row" }, W().switchNode(M.el, { id, text, label: text })), hint));
  }

  function modeBody(mode) {
    const el = M.el;
    if (mode === "local") {
      return el("div", {},
        field("new-path", "Model file or folder (absolute path) *", W().pathField(el, "new-path", { placeholder: "/path/to/model" }),
              "runs `mll scan PATH`: reads the files, sends nothing; mll's own home folder is refused. Browse… lists this machine's folders."),
        el("div", { class: "actions" }, el("button", { type: "button", class: "primary", text: "Scan", onclick: doScan })));
    }
    if (mode === "import") return importBody();
    if (mode === "all") return probeAllForm();
    if (mode === "list") {
      const sp = ns.specs || listSpecs([]);
      return el("div", {},
        field("new-targets", "Targets (one `URL|NAME [MODEL]` per line) *",
              el("textarea", { id: "new-targets", rows: "8", placeholder: "URL|NAME MODEL, one per line\nURL|NAME alone = the keyless check of that host\n# comments and blank lines are skipped" }),
              "at most 60 KiB; blank lines and # comments are skipped; a URL with user:password@ is refused. A line without MODEL is the keyless check of its host: no credential is sent to it. Every line runs the anonymous checks; a key goes only to a host it is bound to (`mll keys`)."),
        field("new-file", "Import a file (read in this page)", el("input", { type: "file", id: "new-file", accept: ".txt,text/plain", onchange: importFile })),
        intensityField("new-list-int"),
        field("new-parallel-range", "--parallel N", W().sliderNode(el, "new-parallel", sp.parallel, "--parallel")),
        field("new-interval-range", "--host-interval S", W().sliderNode(el, "new-interval", sp.host_interval, "--host-interval"),
              "0–10 s on the slider; the box takes an exact value. Untouched = the command's default (nothing sent)."),
        el("p", { class: "muted small", text: "A line with a MODEL gets the key bound to its host (a vendor variable, or MODELLENS_API_KEY on a host ticked in Probe all); every other line runs the anonymous checks. The plan's checks: line says which." }),
        el("div", { class: "actions" }, el("button", { type: "button", class: "primary", id: "new-confirm", text: "Plan", onclick: press })));
    }
    const guide = el("div", { class: "field" }, el("label", { class: "sw-row" },
      el("input", { type: "checkbox", id: "new-guided", checked: ns.guided, onchange: (ev) => { ev.stopPropagation(); setGuided(ev.target.checked); } }),
      " Guided (step by step: target, credentials, depth, custom prompts, review, plan)"));
    if (ns.guided && M.wizard) {
      return el("div", {}, guide, M.wizard.render(el, { onPress: press, onChange: changed,
                                                        onPaint: () => { updateHint(); updateConfirm(); }, keySet: ns.keySet }));
    }
    return el("div", {}, guide,
      field("new-base", "Endpoint (URL or known name) *", el("input", { type: "text", id: "new-base", list: "dl-endpoints", autocomplete: "off", placeholder: "URL|NAME" })),
      field("new-model", "--model MODEL", el("input", { type: "text", id: "new-model", autocomplete: "off" })),
      intensityField("new-int"),
      el("div", { class: "actions" }, el("button", { type: "button", class: "primary", id: "new-confirm", text: "Plan", onclick: press })),
      el("p", { id: "new-plan-hint", class: "hint" }));
  }

  function setGuided(on) {
    if (ns.guided === Boolean(on)) return;
    changed();
    if (on && M.wizard) {           // the form's target carries over into the wizard's first step
      const f = form();
      M.wizard.load({ base_url: f.base_url, model: f.model, no_key: f.no_key, intensity: f.intensity });
    }
    ns.guided = Boolean(on);
    if (ns.container) render(ns.container);
  }

  // "Probe with prompts…" (contextmenu.js): the wizard at the prompt step, filled from the profile; New is mounted
  // (or re-routed) next
  function openGuided(pre) {
    ns.pending = pre;
    if (typeof location === "undefined") return;
    if (location.hash === "#/new") root.dispatchEvent(new Event("hashchange"));
    else location.hash = "#/new";
  }

  // 0.42.0: short lines, not one paragraph
  const INTRO = [["Here you can", "probe one endpoint, a list of endpoints or every endpoint in the catalogue; scan a local model; import a scan."],
                 ["Plan first", "every request is planned first. Plan may send one keyless check (GET /models, no key); the probe itself is sent only when you press Run."],
                 ["With Plan first off", "Run now plans and runs in one click. It still stops at the plan on a warning or a large plan."]];

  // 0.43.0 (E): the modes are sub-tabs, as in Discover: each with its own link. The page is
  // drawn once (heading, strip, panel); a switch fills the panel only, so the strip keeps the focus.
  function newHash(mode) { return "#/new/" + mode; }
  function onNewRoute() { return typeof location !== "undefined" && M.parseHash(location.hash).view === "new"; }
  function chooseMode(id) {
    if (ns.mode === id || !MODES.some((m) => m.id === id)) return;
    changed();
    ns.mode = id;
    // review m2: the form also stands in the empty catalogue, whose link stays
    if (onNewRoute() && typeof history !== "undefined" && history.replaceState) history.replaceState(null, "", newHash(id));
    render(ns.container);
    M.scrollUnder(ns.frame.nav, ns.frame.panel);
  }
  // `#/new` again (n, + New analysis) while the page is open keeps what was typed (review m3): the workspace asks here.
  // True = nothing to mount
  function keepOpen(mode) {
    const fr = ns.frame;
    if (mode || ns.pending || !fr || !fr.routed || !fr.panel.isConnected) return false;
    if (typeof history !== "undefined" && history.replaceState) history.replaceState(null, "", newHash(ns.mode));
    return true;
  }

  function render(container) {
    const el = M.el;
    if (!ns.frame || ns.frame.container !== container || ns.frame.panel.parentNode !== container) {
      ns.container = container;
      const strip = M.subTabs(el, { id: "new", label: "What to analyse", current: ns.mode, onPick: chooseMode,
                                    tabs: MODES.map((m) => ({ id: m.id, label: m.label, controls: "new-panel" })) });
      const nav = el("div", { id: "new-nav", class: "sub-nav" }, strip.node);
      const panel = el("div", { id: "new-panel", role: "tabpanel" });
      ns.frame = { container, strip, nav, panel, routed: onNewRoute() };
      M.clear(container).append(M.titleTip(el, "h2", "New analysis", INTRO), nav, panel);
    }
    const fr = ns.frame;
    fr.strip.update({ current: ns.mode });
    fr.panel.setAttribute("aria-labelledby", "new-tab-" + ns.mode);
    const body = el("div", { id: "new-form" }, modeBody(ns.mode));
    body.addEventListener("input", changed);
    body.addEventListener("change", changed);
    M.clear(fr.panel).append(body, el("div", { id: "new-acks" }), el("p", { id: "new-status", class: "status", "aria-live": "polite" }),
      el("div", { id: "new-offer" }));
    updateHint();
    updateConfirm();
  }

  // whether MODELLENS_API_KEY is set (Advanced's read of /api/start); unknown on any failure (the check runs, the server decides)
  async function loadKeySet() { ns.keySet = await M.advanced.keySet(); }

  async function mount(container, mode) {
    if (MODES.some((m) => m.id === mode)) ns.mode = mode;        // 0.37.0, 0.43.0: #/new/<mode>; a bare #/new = the last one
    ns.gen++;
    ns.token = null; ns.entry = null; ns.warnings = []; ns.check = null; ns.refused = false; ns.planDoc = null; ns.planDigest = null; ns.armed = false;
    if (ns.pending && M.wizard) { M.wizard.load(ns.pending); ns.mode = "endpoint"; ns.guided = true; }
    ns.pending = null;
    render(container);
    try {
      if (M.advanced.loadTree) { await M.advanced.loadTree(); ns.specs = listSpecs(M.advanced.tree()); }
      await loadKeySet();
    } catch (e) { /* defaults stay */ }
    if (!container.isConnected) return;
    if (ns.mode === "list" || ns.mode === "all" || (ns.mode === "endpoint" && ns.guided)) render(container); else updateHint();     // the list's sliders take the tree's bounds; 0.19.0: the wizard reads keySet and the tree
  }

  if (M.onConsoleChange) M.onConsoleChange(() => { if (HAS_DOM) updateConfirm(); });

  M.newAnalysis = { INTRO, keepOpen, newHash, chooseMode, partHosts, partHostList, findHosts, tickAll, allTicked, KEYED_KEY, keyedStored, saveKeyed, probeAllQuery, probeAllBody, probeAllSummary, TARGETS_MAX, MODES, IMPORT_MAX, importPaths, importCount, importLabels, importSummaryNode, importStepOptions, endpointValues, endpointPlanBody, keylessBody, localBody, listPlanBody, listProblem, listTitle,
                    targetsBytes, mount, needsCheck, planHint, targetHost, endpointFlow, listSpecs, NOKEY_HINT, openGuided,
                    guidedState: () => ({ guided: ns.guided, pending: ns.pending, mode: ns.mode }) };
  if (typeof module !== "undefined") module.exports = M.newAnalysis;
})(typeof window !== "undefined" ? window : globalThis);
