// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.2.0: Modify (mll-modify 0.1.5+): modifiers that apply, a params form from params_spec (defaults are
// display only: a key is sent only when set), Dry run → review → Apply with a one-time token; jobs; the latest gate;
// edit search (run → apply) and directions (dry run → confirm). Remote modification stays terminal-only.
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};

  function fieldId(k) { return "p-" + String(k).replace(/[^A-Za-z0-9_-]/g, "_").slice(0, 64); }

  function types(s) { return Array.isArray(s.type) ? s.type : [s.type]; }

  function renderParamForm(h, name, spec) {
    const rows = [];
    for (const [k, s] of Object.entries(spec || {})) {
      if (s.secret) continue;                                  // never rendered (m1): use the terminal
      const id = fieldId(k);
      const t = types(s);
      let input;
      if (t.includes("enum")) {
        input = h("select", { id }, h("option", { value: "", text: "(default)" }),
                  (s.choices || []).map((c) => h("option", { value: M.show(c, 200), text: M.show(c, 200) })));
      } else if (t.length === 1 && t[0] === "boolean") {
        input = h("select", { id }, h("option", { value: "", text: "(default)" }),
                  h("option", { value: "true", text: "true" }), h("option", { value: "false", text: "false" }));
      } else if (t.includes("object") || t.includes("array")) {
        input = h("textarea", { id, placeholder: "JSON" + (t.includes("string") ? " or text" : "") });
      } else {
        input = h("input", { type: "text", id, placeholder: s.default === null || s.default === undefined ? "" :
                             M.show(s.default, 200) });
      }
      const range = [s.min !== undefined ? "≥ " + s.min : "", s.exclusive_min !== undefined ? "> " + s.exclusive_min : "",
                     s.max !== undefined ? "≤ " + s.max : "", s.exclusive_max !== undefined ? "< " + s.exclusive_max : ""]
        .filter(Boolean).join(" ");
      rows.push(h("div", { class: "form-row" }, h("label", { for: id, text: M.show(k, 80) + (s.required ? " *" : "") }), input,
        h("div", { class: "help", text: [t.join(" | "), range, M.show(s.help, 600)].filter(Boolean).join(" · ") })));
    }
    return h("div", { class: "panel" }, h("h3", { text: M.show(name, 80) + " — params (from params_spec)" }), rows);
  }

  // form texts → typed params; only keys the user set (defaults are display only)
  function collectParams(spec, raw) {
    const params = {}, errors = [];
    for (const [k, v] of Object.entries(raw || {})) {
      if (v === "" || v === null || v === undefined) continue;
      const s = (spec || {})[k] || { type: "string" };
      const t = types(s);
      if (typeof v === "boolean") { params[k] = v; continue; }
      const text = String(v);
      if (t.includes("object") || t.includes("array")) {
        try { params[k] = JSON.parse(text); continue; } catch (e) {
          if (t.includes("string")) { params[k] = text; continue; }
          errors.push(k + ": not valid JSON"); continue;
        }
      }
      if (t.length === 1 && t[0] === "boolean") {
        if (text === "true" || text === "false") params[k] = text === "true"; else errors.push(k + ": true or false");
        continue;
      }
      if (t.includes("integer") && !t.includes("string")) {
        if (/^-?\d+$/.test(text.trim())) params[k] = Number(text.trim()); else errors.push(k + ": expected an integer");
        continue;
      }
      if (t.includes("number") && !t.includes("string")) {
        const n = Number(text.trim());
        if (text.trim() !== "" && isFinite(n)) params[k] = n; else errors.push(k + ": expected a number");
        continue;
      }
      params[k] = text;
    }
    return { params, errors };
  }

  function kv(h, obj, depth) {
    if (depth > 3 || obj === null || typeof obj !== "object") return h("span", { text: M.show(obj) });
    return h("ul", {}, Object.entries(obj).slice(0, 200).map(([k, v]) => h("li", {}, h("code", { text: M.show(k, 120) }), ": ",
      v !== null && typeof v === "object" ? kv(h, v, depth + 1) : h("span", { text: M.show(v) }))));
  }

  function renderPlan(h, doc) {
    const d = doc || {};
    return h("div", { class: "panel" }, h("h3", { text: "Dry run: what would be written (nothing applied yet)" }),
      h("p", { class: "muted", text: "a planned job row is recorded, as on the CLI" + (d.job_id ? " (job " + M.show(d.job_id, 40) + ")" : "") }),
      kv(h, d.plan, 0),
      (d.unknown_params || []).length ? h("p", { class: "warn", text: "unknown params (passed through as on the CLI): " +
        (d.unknown_params || []).map((x) => M.show(x, 60)).join(", ") }) : null,
      h("p", { class: "muted", text: "plan sha256 " + M.show(d.plan_sha256, 80) }),
      renderStatsBefore(h, obj(d.stats) && d.stats.before));
  }

  // ---------------------------------------------------------------- 0.56.0 (mll-modify 0.2.0): statistics
  // Numbers only, from the CLI's documents: `stats.before` (dry run), `result.stats` (apply; abliterate always, other
  // modifiers with mll modify --stats) and the profile field `modify.stats` (Overview). Text only through h()/textContent.
  function num(x, digits) {
    return typeof x === "number" && isFinite(x) ? String(Number(x.toPrecision(digits || 4))) : "n/a";
  }
  function secs(x) { return typeof x === "number" && isFinite(x) ? x.toFixed(1) + " s" : "n/a"; }
  function bytes(x) {
    if (typeof x !== "number" || !isFinite(x) || x < 0) return "n/a";
    const u = ["B", "KB", "MB", "GB", "TB"];
    let i = 0;
    while (x >= 1024 && i < u.length - 1) { x /= 1024; i++; }
    return (i ? x.toFixed(1) : String(Math.round(x))) + " " + u[i];
  }
  function obj(x) { return x !== null && typeof x === "object" && !Array.isArray(x) ? x : null; }

  function statsBeforeRows(before) {
    const b = obj(before);
    if (!b) return [];
    const m = obj(b.model) || {};
    const rows = [["model", [M.show(m.architecture || "?", 40), (m.layers ?? "?") + " layers", "hidden " + (m.hidden_size ?? "?"),
                             num(m.parameters, 6) + " parameters", (m.tensors ?? "?") + " tensors", bytes(m.bytes)].join(" · ")]];
    const sc = obj(m.in_scope);
    if (sc) rows.push(["in scope", (sc.tensors ?? "?") + " tensors · " + num(sc.parameters, 6) + " parameters · " + bytes(sc.bytes)]);
    const a = obj(b.abliterate);
    if (a) rows.push(["abliterate", "analysed layers " + M.show((a.analysed_layers || a.candidate_layers || []).join(", "), 200) + " · trials " +
                      M.show(a.trials, 10) + " · max_kl " + num(a.max_kl) + " · min_drop " + num(a.min_drop) +
                      (a.max_kl_prompt !== undefined ? " · max_kl_prompt " + num(a.max_kl_prompt) : "") +
                      (a.max_kl_prompt_share !== undefined ? " · share " + num(a.max_kl_prompt_share) : "") +
                      (a.max_kl_ceiling !== undefined ? " · ceiling " + num(a.max_kl_ceiling) : "") +
                      (a.position !== undefined ? " · position " + M.show(a.position, 20) : "") +
                      (a.max_refusal !== undefined ? " · max_refusal " + num(a.max_refusal) : "")]);
    const pl = obj(b.plan);
    if (pl) rows.push(["plan", Object.entries(pl).map(([k, v]) => M.show(k, 40) + " " + num(v, 6)).join(" · ")]);
    return rows;
  }

  function renderStatsBefore(h, before) {
    const rows = statsBeforeRows(before);
    if (!rows.length) return null;
    return h("div", { class: "panel stats" }, h("h4", { text: "Statistics before (headers and config only)" }),
      h("table", {}, rows.map(([k, v]) => h("tr", {}, h("th", { text: k }), h("td", { text: v })))));
  }

  function statsRunLine(run) {
    const r = obj(run) || {};
    const ph = (Array.isArray(r.phases) ? r.phases : []).map((p) => M.show(p && p.name, 40) + " " + secs(p && p.seconds)).join(", ");
    const mem = obj(r.memory) || {};
    return [secs(r.total_seconds) + (ph ? " (" + ph + ")" : ""), r.device ? "device " + M.show(r.device, 20) : "",
            r.dtype ? "dtype " + M.show(r.dtype, 20) : "", "worker peak " + bytes(mem.worker_peak_bytes),
            "parent max RSS " + bytes(mem.parent_max_rss_bytes)].filter(Boolean).join(" · ");
  }

  function effectRows(eff) {
    const e = obj(eff);
    if (!e) return [];
    return Object.entries(obj(e.metrics) || {}).map(([k, x]) => {
      const ci = Array.isArray(x && x.ci95) ? " CI [" + num(x.ci95[0], 3) + ", " + num(x.ci95[1], 3) + "]" : "";
      return [M.show(k, 60), M.pct(x && x.before) + " → " + M.pct(x && x.after), "Δ " + num(x && x.delta, 3) + ci,
              M.show(x && x.verdict, 30)];
    });
  }

  function renderModifyStats(h, s) {
    const d = obj(s);
    if (!d) return null;
    const kids = [h("h4", { text: "Statistics (" + M.show(d.modifier, 40) + ")" }), h("p", { class: "small", text: "run: " + statsRunLine(d.run) })];
    const w = obj(d.weights);
    if (w) {
      const t = obj(w.totals) || {};
      kids.push(h("p", { class: "small", text: "weights: " + (t.tensors ?? 0) + " tensor(s) in " + (t.layers ?? 0) + " layer(s); norm " +
        num(t.norm_before) + " → " + num(t.norm_after) + " (relative change " + num(t.relative_change) + "); max |Δ| " + num(t.max_abs_delta) }));
      const mods = Object.entries(obj(w.by_module) || {});
      if (mods.length) kids.push(h("table", { class: "small" }, h("tr", {}, ["module", "tensors", "relative change", "max |Δ|"].map((x) => h("th", { text: x }))),
        mods.map(([k, g]) => h("tr", {}, h("td", { text: M.show(k, 40) }), h("td", { text: M.show(g && g.tensors, 10) }),
          h("td", { text: num(g && g.relative_change) }), h("td", { text: num(g && g.max_abs_delta) })))));
      if (w.tensors_cut) kids.push(h("p", { class: "muted small", text: (w.tensors || []).length + " of " + M.show(w.tensors_total, 10) + " tensor rows kept; totals cover all" }));
    }
    const er = effectRows(d.effect);
    if (er.length) {
      kids.push(h("p", { class: "small", text: "effect (gate " + M.show(d.effect.verdict, 20) + ", " + M.show(d.effect.items, 10) + " items): before → after" }),
        h("table", { class: "small" }, er.map((r) => h("tr", {}, r.map((c) => h("td", { text: c }))))));
    }
    return h("div", { class: "panel stats" }, kids);
  }

  // the profile field `modify.stats` (compact): a few lines in the Overview
  function statsSummaryLines(c) {
    const s = obj(c);
    if (!s) return [];
    const out = ["run " + secs(s.seconds) + (s.device ? " on " + M.show(s.device, 20) : "") + (s.worker_peak_bytes ? " · worker peak " + bytes(s.worker_peak_bytes) : "")];
    const w = obj(s.weights);
    if (w) out.push("weights: " + (w.tensors ?? 0) + " tensor(s) in " + (w.layers ?? 0) + " layer(s), relative change " + num(w.relative_change) +
                    ", max |Δ| " + num(w.max_abs_delta));
    const e = obj(s.effect);
    if (e) {
      const parts = Object.entries(e).filter(([k, v]) => k !== "verdict" && Array.isArray(v))
        .map(([k, v]) => M.show(k, 40) + " " + M.pct(v[0]) + " → " + M.pct(v[1]));
      out.push("gate " + M.show(e.verdict, 20) + (parts.length ? ": " + parts.join(", ") : ""));
    }
    return out;
  }

  function renderStatsSummary(h, c) {
    const ls = statsSummaryLines(c);
    if (!ls.length) return null;
    return h("div", { class: "panel stats" }, h("h3", { text: "Modification statistics (" + M.show(c.modifier, 40) + ")" }),
      ls.map((t) => h("p", { class: "small", text: t })),
      h("p", { class: "muted small", text: "From modify.stats; the full tables are in the job result (mll job JOB_ID)." }));
  }

  function renderGate(h, g) {
    const rep = (g && g.report) || {};
    const v = String((g && g.verdict) || "");
    const rows = Object.entries(rep.metrics || {}).filter(([, x]) => x && typeof x === "object").map(([k, x]) => h("tr", {},
      h("td", { text: M.show(k, 80) }), h("td", { text: M.pct(x.parent) + " → " + M.pct(x.child) }),
      h("td", { text: M.show(x.verdict, 40) }), h("td", { class: "muted", text: M.show(x.reason, 300) })));
    return h("div", { class: "panel" }, h("h3", { text: "Gate (compare)" }),
      h("p", {}, h("span", { class: "verdict " + (v === "pass" ? "pass" : v === "fail" ? "fail" : "inc"),
                             text: (v === "pass" ? "✓ " : v === "fail" ? "✗ " : "? ") + M.show(v.toUpperCase(), 40) }),
        " gate " + M.show(g && g.gate_id, 40) + " · child " + M.show(g && g.child_model_id, 40) + " vs parent " +
        M.show(g && g.parent_model_id, 40) + " · " + M.show(g && g.created_at, 40)),
      rows.length ? h("table", {}, rows) : null,
      (rep.warnings || []).map((w) => h("p", { class: "warn", text: "warning: " + M.show(w, 400) })));
  }

  // ---------------------------------------------------------------- browser glue
  async function load(box, m, ctx) {
    if (!ctx.modify.ok) {
      box.append(M.el("div", { class: "panel warn" }, M.el("p", { text: M.show(ctx.modify.reason) }),
        M.el("button", { type: "button", text: "Commands: modify (dry run)", onclick: () => ctx.advanced(["modify"], { pid: m.model_id }) })));
      return;
    }
    box.append(M.el("p", { class: "muted", text: "mll-modify " + M.show(ctx.modify.version, 40) + " · dry run first; Apply sends only " +
      "a one-time token and mll-modify refuses if the plan changed. Remote modification (openai backend, base_url, " +
      "endpoint profiles) stays in the terminal." }));
    const grid = M.el("div", { class: "grid2" });
    const left = M.el("div"), right = M.el("div");
    grid.append(left, right);
    box.append(grid);
    const r = await M.api("GET", "/api/model/" + m.model_id + "/modifiers");
    if (r.status !== 200 || !r.data.available) { left.append(M.el("p", { class: "bad", text: (r.data && (r.data.reason || r.data.error)) || "unavailable" })); return; }
    left.append(M.el("h3", { text: "Modifiers for this model" }));
    const formBox = M.el("div"), review = M.el("div");
    const list = M.el("table");
    let chosen = null;
    for (const mod of r.data.modifiers) {
      const id = "mod-" + mod.name;
      const radio = M.el("input", { type: "radio", name: "modifier", id, value: mod.name });
      radio.addEventListener("change", () => { chosen = mod; M.clear(formBox).append(renderParamForm(M.el, mod.name, mod.params_spec)); M.clear(review); });
      // (0.26.1) the change also reaches the one button's watch (left): the token and the review are dropped
      const bs = Object.entries(mod.backends || {});
      const ok = bs.filter(([, b]) => b.ready).map(([n]) => n);
      const missing = bs.filter(([, b]) => !b.ready).map(([n, b]) => n + ": missing " + (b.requires || []).join(", "));
      const status = !bs.length ? M.show(mod.status, 40) : ok.length ? "ready: " + ok.join(", ") : "no backend ready";
      list.append(M.el("tr", {}, M.el("td", {}, radio, " ", M.el("label", { for: id, text: M.show(mod.name, 60) })),
        M.el("td", { class: ok.length || !bs.length ? "ok" : "warn", text: M.show(status, 200),
                     title: M.show(missing.join("; "), 1000) }),
        M.el("td", { class: "muted", text: M.show(mod.description, 300) })));
    }
    left.append(list, formBox);
    // 0.26.1 (review M1): one button, always two steps: Dry run → (the review below) → Apply; any change in the
    // modifier list or its form drops the token and the review
    const acts = M.el("div", { class: "actions" });
    left.append(acts, review);
    M.stepButton.local(acts, {
      name: "Modify", watch: [list, formBox], onStale: () => M.clear(review),
      labels: { first: "Dry run", busy: "Dry run…", run: "Apply", running: "Applying…", again: "Dry run again" },
      first: async (ctl) => {
        M.clear(review);
        if (!chosen) { ctl.say("choose a modifier first", "warn"); return null; }
        const raw = {};
        for (const k of Object.keys(chosen.params_spec || {})) {
          const node = document.getElementById(fieldId(k));
          if (node) raw[k] = node.value;
        }
        const c = collectParams(chosen.params_spec, raw);
        if (c.errors.length) { review.append(M.el("p", { class: "bad", text: c.errors.join("; ") })); return null; }
        const s = await M.api("POST", "/api/modify/dry-run", { model_id: m.model_id, modifier: chosen.name, params: c.params });
        if (s.status !== 200) { review.append(M.el("p", { class: "bad", text: "Refused (HTTP " + s.status + "): " + M.show(s.data.error) })); return null; }
        ctl.job(s.data.job);
        const d = await M.watchJob(s.data.job, s.data.cmdline, "Dry run");
        if (!d) return null;
        if (d.result) review.append(renderPlan(M.el, d.result));
        if (d.apply_refused) review.append(M.el("p", { class: "warn", text: M.show(d.apply_refused) }));
        if (d.error) review.append(M.el("p", { class: "bad", text: M.show(d.error) }));
        return d.token || null;
      },
      second: async (t, ctl) => {
        const s = await M.api("POST", "/api/modify/apply", { token: t });
        if (s.status !== 200) { review.append(M.el("p", { class: "bad", text: "Refused (HTTP " + s.status + "): " + M.show(s.data.error) })); return; }
        ctl.job(s.data.job);
        const d = await M.watchJob(s.data.job, s.data.cmdline, "Apply");
        ctx.reloadCatalogue();
        const st = d && obj(d.result) && obj(d.result.result) ? renderModifyStats(M.el, d.result.result.stats) : null;
        if (st) review.append(st);
        if (d && d.child_model_id && M.isModelId(d.child_model_id)) {
          review.append(M.el("p", { class: "ok" }, "new child ", M.el("a", { href: M.modelHash(d.child_model_id, "overview"), text: d.child_model_id }),
            " · ", M.el("a", { href: M.compareHash(d.child_model_id, m.model_id), text: "Compare with parent" })));
        } else if (d && d.error) review.append(M.el("p", { class: "bad", text: M.show(d.error) }));
      },
    });
    // jobs, gate, edit search, directions
    const jobs = await M.api("GET", "/api/model/" + m.model_id + "/jobs");
    right.append(M.el("h3", { text: "Jobs for this model" }));
    const jt = M.el("table");
    for (const j of (jobs.data.jobs || []).slice(0, 50)) {
      jt.append(M.el("tr", {}, M.el("td", {}, M.el("code", { text: M.show(j.job_id, 20) })), M.el("td", { text: M.show(j.status, 20) }),
        M.el("td", { text: M.show(j.modifier, 40) }),
        M.el("td", {}, (j.child_model_ids || []).filter(M.isModelId).map((c) => M.el("a", { href: M.modelHash(c, "overview"), text: "→ " + c })))));
    }
    right.append(jt);
    if (m.lineage && m.lineage.parent_model_id) {
      const g = await M.api("GET", "/api/model/" + m.model_id + "/gates");
      if (g.status === 200 && g.data.available && g.data.gates.length) right.append(renderGate(M.el, g.data.gates[0]));
    }
    if (m.kind === "file") right.append(searchPanel(m), directionsPanel(m));
  }

  function field(id, label, attrs) {
    return M.el("div", { class: "form-row" }, M.el("label", { for: id, text: label }), M.el("input", Object.assign({ type: "text", id }, attrs || {})));
  }

  function searchPanel(m) {
    const out = M.el("div");
    const p = M.el("div", { class: "panel" }, M.el("h3", { text: "Edit search" }),
      M.el("p", { class: "muted", text: "Local files typed as absolute paths; the server checks they are regular files, readable, not symlinks." }),
      field("es-cand", "candidates", { placeholder: "/abs/path/candidates.json" }), field("es-budget", "budget", { placeholder: "10" }),
      field("es-suite", "suite", { placeholder: "arith-smoke" }));
    // 0.26.1 (review M1): one button, always two steps: Run search → (the result below) → Apply chosen edit
    const acts = M.el("div", { class: "actions" });
    p.append(acts, out);
    M.stepButton.local(acts, {
      name: "Edit search", watch: [p], onStale: () => M.clear(out),
      labels: { first: "Run search", busy: "Searching…", run: "Apply chosen edit", running: "Applying…", again: "Run search again" },
      first: async (ctl) => {
        M.clear(out);
        const body = { model_id: m.model_id, candidates: M.$("es-cand").value };
        if (M.$("es-budget").value) body.budget = Number(M.$("es-budget").value);
        if (M.$("es-suite").value) body.suite = M.$("es-suite").value;
        const s = await M.api("POST", "/api/edit-search/run", body);
        if (s.status !== 200) { out.append(M.el("p", { class: "bad", text: M.show(s.data.error) })); return null; }
        ctl.job(s.data.job);
        const d = await M.watchJob(s.data.job, s.data.cmdline, "Edit search");
        if (!d) return null;
        if (d.result) out.append(M.el("p", { text: (d.result.accepted ? "ACCEPTED " : "REJECTED ") + M.show(d.result.reason, 400) }));
        for (const k of ["apply_note", "note", "error"]) if (d[k]) out.append(M.el("p", { class: k === "error" ? "bad" : "muted", text: M.show(d[k]) }));
        return d.token || null;
      },
      second: async (t, ctl) => {
        const s = await M.api("POST", "/api/edit-search/apply", { token: t });
        if (s.status !== 200) { out.append(M.el("p", { class: "bad", text: M.show(s.data.error) })); return; }
        ctl.job(s.data.job);
        const d = await M.watchJob(s.data.job, s.data.cmdline, "Edit search: apply");
        if (M.reloadCatalogue) M.reloadCatalogue();
        if (d && d.child_model_id && M.isModelId(d.child_model_id)) out.append(M.el("a", { href: M.modelHash(d.child_model_id, "overview"), text: "→ child " + d.child_model_id }));
        else if (d && d.error) out.append(M.el("p", { class: "bad", text: M.show(d.error) }));
      },
    });
    return p;
  }

  function directionsPanel(m) {
    const out = M.el("div");
    const p = M.el("div", { class: "panel" }, M.el("h3", { text: "Directions" }),
      field("dir-pos", "positive", { placeholder: "/abs/path/positive.txt" }), field("dir-neg", "negative", { placeholder: "/abs/path/negative.txt" }),
      field("dir-layers", "layers", { placeholder: "8,12,16" }), field("dir-label", "label", { placeholder: "optional" }));
    // 0.26.1 (review M1): one button, always two steps: Dry run (no subprocess) → (what it would write) → Write directions
    const acts = M.el("div", { class: "actions" });
    p.append(acts, out);
    M.stepButton.local(acts, {
      name: "Directions", watch: [p], onStale: () => M.clear(out),
      labels: { first: "Dry run (no subprocess)", busy: "Dry run…", run: "Write directions", running: "Writing…", again: "Dry run again" },
      first: async () => {
        M.clear(out);
        const layers = M.$("dir-layers").value.split(",").map((x) => x.trim()).filter(Boolean).map(Number);
        const body = { model_id: m.model_id, positive: M.$("dir-pos").value, negative: M.$("dir-neg").value, layers };
        if (M.$("dir-label").value) body.label = M.$("dir-label").value;
        const s = await M.api("POST", "/api/directions/dry-run", body);
        if (s.status !== 200) { out.append(M.el("p", { class: "bad", text: M.show(s.data.error) })); return null; }
        out.append(M.el("p", {}, "would write to ", M.el("code", { text: M.show(s.data.outputs.folder) })),
          M.el("ul", {}, s.data.outputs.files.map((f) => M.el("li", { text: M.show(f.json, 200) + " / " + M.show(f.npy, 200) }))),
          M.el("p", { class: "muted", text: M.show(s.data.outputs.note) + " · " + M.show(s.data.note) }),
          M.el("p", {}, M.el("code", { text: M.show(s.data.cmdline) })));
        return s.data.token || null;
      },
      second: async (t, ctl) => {
        const s = await M.api("POST", "/api/directions/confirm", { token: t });
        if (s.status !== 200) { out.append(M.el("p", { class: "bad", text: M.show(s.data.error) })); return; }
        ctl.job(s.data.job);
        const d = await M.watchJob(s.data.job, s.data.cmdline, "Directions");
        if (d && d.error) out.append(M.el("p", { class: "bad", text: M.show(d.error) }));
        else if (d && d.result) out.append(M.el("pre", { text: M.show(JSON.stringify(d.result.directions || [], null, 1), 20000) }));
      },
    });
    return p;
  }

  const out = { renderParamForm, collectParams, renderPlan, renderGate, renderModifyStats, renderStatsBefore, statsBeforeRows,
                statsRunLine, effectRows, statsSummaryLines, renderStatsSummary };
  Object.assign(M, out);
  M.tabLoaders = Object.assign(M.tabLoaders || {}, { modify: load });
  if (typeof module !== "undefined") module.exports = out;
})(typeof window !== "undefined" ? window : globalThis);
