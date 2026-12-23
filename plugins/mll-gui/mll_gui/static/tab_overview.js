// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.2.0: Overview: fields with confidence (bar and number) and conflicts, deployment flags, lineage.
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};

  function link(h, id, ids, text) {
    // only lineage parent/children that resolve to a stored profile become links
    if (M.isModelId(id) && ids && ids.has(id)) return h("a", { href: M.modelHash(id, "overview"), text: M.show(text || id, 80) });
    return h("code", { text: M.show(id, 80) });
  }

  // owner (2026-11-29): a field's runner-up value is a conflict only when it is strong: scored at least STRONG and at
  // least half the field's confidence. A proxy/CDN host next to the provider is a second layer on the path, not a rival
  // host; anything else is a weaker "also reported" value (often a model's self-report). Evidence wording, no verdict.
  const STRONG = 0.5;
  const LAYER_FIELDS = new Set(["deployment.host"]);
  function isLayer(v) { return /\((proxy|cdn)\)\s*$/i.test(String(v || "")); }
  function conflictKind(f) {
    const c = (f && f.conflicts || [])[0];
    if (!c) return null;
    if (LAYER_FIELDS.has(f.field) && (isLayer(c.value) || isLayer(f.value))) return "layer";
    const s = typeof c.score === "number" ? c.score : 0, conf = typeof f.confidence === "number" ? f.confidence : 1;
    return s >= STRONG && s >= 0.5 * conf ? "conflict" : "weak";
  }
  function altText(c) {
    return M.show(c.value, 200) + " (" + M.show((c.sources || []).join(", "), 200) + ", " +
      (typeof c.score === "number" ? c.score.toFixed(2) : "?") + ")";
  }

  // owner (2026-11-29): inline editing. A field's value can be corrected in place (✎), the user's correction reverted
  // (↺), and a conflict's or a weaker value taken with "Use this value": each runs `mll refine MODEL_ID --set/--unset`,
  // local, no request. `opts.edit` adds the controls (data-* attributes; load() wires them, so this stays DOM-free).
  function useBtn(h, f, opts, i) {
    return opts && opts.edit && f.editable !== false ? h("button", { type: "button", class: "tiny-btn fx-use", "data-i": String(i),
      title: "Store this value as your correction of " + M.show(f.field, 80) + " (mll refine --set; no request)", text: "Use this value" }) : null;
  }

  const fieldSort = { by: null };          // the field table's header sort, kept over the redraw after a correction
  function renderOverview(h, m, ids, opts) {
    const fields = m.fields || [];
    const top = [], weak = [];
    fields.forEach((f, i) => {
      const kind = conflictKind(f), c = kind && f.conflicts[0];
      if (kind === "conflict") {
        top.push(h("div", { class: "flag bad" }, h("strong", { text: "Conflict ⚠ " }),
          M.show(f.field, 120) + ": " + M.show(f.value, 200) + " vs " + altText(c), " ", useBtn(h, f, opts, i)));
      } else if (kind === "layer") {
        const outer = isLayer(c.value) ? c : { value: f.value, sources: f.sources, score: f.confidence };
        const inner = isLayer(c.value) ? f.value : c.value;
        top.push(h("div", { class: "flag note" }, h("strong", { text: "Two layers " }),
          M.show(f.field, 120) + ": " + M.show(inner, 200) + " behind " + altText(outer) + ": both on the path, not a conflict"));
      } else if (kind === "weak") {
        weak.push(h("li", {}, h("code", { text: M.show(f.field, 120) }), ": " + M.show(f.value, 200) + "; also reported " + altText(c), " ",
                    useBtn(h, f, opts, i)));
      }
    });
    if (weak.length) top.push(h("details", { class: "also-reported muted small" },
      h("summary", { text: "Also reported, weaker (" + weak.length + "): other values from low-confidence sources such as the model's own answer" }),
      h("ul", {}, weak)));
    const edit = Boolean(opts && opts.edit);
    const fx = (f, i) => edit ? h("span", { class: "fx" },
      f.editable === false ? h("span", { class: "muted small", title: M.show(f.locked || "not editable", 200), text: "🔒" })
        : h("button", { type: "button", class: "icon tiny fx-edit", "data-i": String(i), title: "Edit (your correction; no request)", "aria-label": "Edit " + M.show(f.field, 80), text: "✎" }),
      f.user ? h("button", { type: "button", class: "icon tiny fx-revert", "data-i": String(i), title: "Revert: remove your correction (mll refine --unset)", "aria-label": "Revert " + M.show(f.field, 80), text: "↺" }) : null) : null;
    // 0.28.0: the Field cell is a disclosure; opening it shows that field's evidence items (filled by load)
    // browser pass: the evidence opens in its own full-width row under the field, so the columns stay put
    const rows = (m.fields || []).flatMap((f, i) => [h("tr", { "data-i": String(i), class: f.user ? "user-corrected" : null },
      h("td", {}, h("details", { class: "fx-ev", "data-i": String(i) },
                    h("summary", { title: "Show this field's evidence" }, h("code", { text: M.show(f.field, 200) }))), fx(f, i),
        f.user ? h("span", { class: "chip mine", title: "Your correction: it outranks the measured and claimed evidence, which stays stored", text: "your correction" }) : null),
      M.longCell(h, M.show(f.value) + (conflictKind(f) === "conflict" ? " ⚠" : "")),
      h("td", {}, M.confidence(h, f.confidence)),
      M.longCell(h, M.show((f.sources || []).join(", "), 300), "muted")),
      h("tr", { class: "fx-ev-row", hidden: true }, h("td", { colspan: "4" }, h("div", { class: "fx-ev-body" })))]);
    const table = M.evTable(h, h("tr", {}, h("th", { text: "Field" }), h("th", { text: "Value" }),
                                   h("th", { text: "Confidence" }), h("th", { text: "Sources" })), rows);
    const lin = m.lineage || {};
    const parts = [h("strong", { text: "Lineage " })];
    if (lin.parent_model_id) {
      parts.push("parent: ", link(h, lin.parent_model_id, ids), lin.parent_missing ? " (removed)" : "");
    } else parts.push("no parent");
    if (lin.status) parts.push(" · status: " + M.show(lin.status, 80));
    const kids = lin.children || [];
    parts.push(" · children: ");
    if (!kids.length) parts.push("none");
    kids.forEach((k, i) => { if (i) parts.push(", "); parts.push(link(h, k.model_id, ids)); });
    const flags = Object.entries(m.flags || {}).map(([k, v]) => h("li", {}, h("code", { text: M.show(k, 120) }), " " + M.show(v, 400)));
    return h("div", { class: "overview" }, top, table,
             flags.length ? h("div", { class: "panel" }, h("h3", { text: "Deployment" }), h("ul", {}, flags)) : null,
             h("div", { class: "panel" }, parts));
  }

  // ---------------------------------------------------------------- indicators in words
  // deployment.rogue_indicators as a readable list near the top of Overview, and the one jump to it: every "indicators"
  // label (the Map panel's badge and Info line, the workspace header) opens Overview, scrolls to the list and marks it
  const INDICATORS = "deployment.rogue_indicators";
  function indicatorsOf(m) {
    const f = ((m && m.fields) || []).find((x) => x && x.field === INDICATORS);
    return f && Array.isArray(f.value) ? f.value.filter((x) => x && typeof x === "object" && !Array.isArray(x)) : [];
  }
  function indicatorCount(n) { return n + (n === 1 ? " indicator" : " indicators"); }
  function renderIndicators(h, m) {
    const items = indicatorsOf(m);
    if (!items.length) return null;
    return h("section", { class: "panel indicators b-indicators", tabindex: "-1", "aria-label": indicatorCount(items.length) },
      h("h3", { text: indicatorCount(items.length) }),
      h("p", { class: "muted small", text: "Evidence for a closer look, not a verdict." }),
      h("ul", {}, items.map((x) => h("li", {},
        h("strong", { text: M.show(x.kind, 80).replace(/_/g, " ") }), ": " + M.show(x.text, 2000),
        h("div", { class: "muted small", text: ["confidence " + (typeof x.confidence === "number" ? x.confidence.toFixed(2) : "?"),
          x.source ? "source " + M.show(x.source, 200) : "", x.date ? "since " + M.show(x.date, 40).slice(0, 10) : ""].filter(Boolean).join(" · ") })))));
  }
  // scrolls only the pane that holds the list (scrollIntoView also moved a short Map panel's own frame)
  function scrollToIndicators(s) {
    const pane = s.closest(".insp-body, #work");
    if (!pane) return null;
    pane.scrollTop += s.getBoundingClientRect().top - pane.getBoundingClientRect().top - 12;
    return pane;
  }
  // scrolls to the list inside `box` and marks it: focus keeps an outline until the user moves on; false when not drawn (yet)
  function showIndicators(box) {
    const s = box && box.querySelector(".indicators");
    if (!s) return false;
    s.classList.remove("hit");
    void s.offsetWidth;                          // a second click plays the flash again
    s.classList.add("hit");
    s.focus({ preventScroll: true });
    scrollToIndicators(s);
    return true;
  }

  // ---------------------------------------------------------------- 0.28.0 (review m2): evidence per field
  // fetched once per model on the first opening, from the existing /api/model/<id>/evidence read: at most EV_PAGES pages of
  // EV_PAGE rows (or until the total); a cut list says so with a plain link to the Evidence tab
  const EV_PAGE = 500, EV_PAGES = 4;
  function fieldEvidence(rows, field) { return (Array.isArray(rows) ? rows : []).filter((r) => r && r.field === field); }
  // the next page's offset, or null when every row is in or the page cap is reached
  function evidenceNext(pages, fetched, total) {
    if (pages >= EV_PAGES) return null;
    return fetched < (Number.isFinite(total) ? total : 0) ? fetched : null;
  }
  function evidenceCut(fetched, total) { return fetched < total; }
  function renderFieldEvidence(h, items, f, cut, id) {
    const rows = items.map((r) => h("tr", {}, M.longCell(h, M.show(r.value)), h("td", { text: M.show(r.source, 200) }),
      h("td", { text: M.show(r.method, 80) }), h("td", {}, M.confidence(h, r.confidence)), M.longCell(h, M.show(r.note), "muted")));
    const alts = ((f && f.conflicts) || []).map((c) => h("li", {}, M.show(c.value, 200) + " (" + M.show((c.sources || []).join(", "), 200) + ", " +
      (typeof c.score === "number" ? c.score.toFixed(2) : "?") + ")"));
    return h("div", { class: "fx-ev-view" },
      rows.length ? M.evTable(h, h("tr", {}, ["Value", "Source", "Method", "Confidence", "Note"].map((t) => h("th", { text: t }))), rows)
                  : h("p", { class: "muted small", text: cut ? "no item of this field in the first rows read" : "no evidence item for this field" }),
      alts.length ? h("div", { class: "muted small" }, h("strong", { text: "Other values: " }), h("ul", {}, alts)) : null,
      cut ? h("p", { class: "small" }, h("a", { href: M.modelHash(id, "evidence"), text: "more in Evidence ↗" })) : null);
  }
  function wireEvidence(node, m) {
    let pending = null;
    const all = () => pending || (pending = (async () => {
      const rows = [];
      let pages = 0, total = Number.isFinite(m.evidence_count) ? m.evidence_count : EV_PAGE, off = 0;
      while (off !== null) {
        const r = await M.api("GET", "/api/model/" + m.model_id + "/evidence?offset=" + off + "&limit=" + EV_PAGE);
        if (r.status !== 200) return { error: (r.data && r.data.error) || ("HTTP " + r.status), rows, total };
        rows.push(...(r.data.rows || []));
        total = Number.isFinite(r.data.total) ? r.data.total : rows.length;
        pages++;
        if (!(r.data.rows || []).length) break;
        off = evidenceNext(pages, rows.length, total);
      }
      return { rows, total };
    })());
    node.addEventListener("toggle", async (ev) => {
      const d = ev.target;
      if (!d || !d.classList || !d.classList.contains("fx-ev")) return;
      const tr = d.closest("tr"), evRow = tr && tr.nextElementSibling;
      if (!evRow || !evRow.classList.contains("fx-ev-row")) return;
      evRow.hidden = !d.open;
      if (!d.open || d.getAttribute("data-loaded")) return;
      d.setAttribute("data-loaded", "1");
      const body = evRow.querySelector(".fx-ev-body");
      M.loading(body, "evidence");
      const got = await all();
      const f = (m.fields || [])[Number(d.getAttribute("data-i"))];
      M.clear(body);
      if (got.error) { body.append(M.el("p", { class: "bad small", text: M.show(got.error, 300) })); d.removeAttribute("data-loaded"); pending = null; return; }
      body.append(renderFieldEvidence(M.el, fieldEvidence(got.rows, f && f.field), f, evidenceCut(got.rows.length, got.total), m.model_id));
    }, true);                                   // toggle does not bubble: caught on the way down
  }

  // ---------------------------------------------------------------- corrections (the page)
  // one `mll refine` run through /api/run (local: the server runs it in the job slot); the job's end by the existing
  // long-poll, never a timer; the last error line on failure
  async function runRefine(id, sets, unsets) {
    const values = { pid: id };
    if (sets && sets.length) values.sets = sets;
    if (unsets && unsets.length) values.unsets = unsets;
    const r = await M.api("POST", "/api/run", { path: ["refine"], values });
    if (r.status !== 200) return { ok: false, error: refineError(r.status, r.data) };
    let since = 0, err = "";
    for (;;) {
      const g = await M.api("GET", "/api/jobs/" + encodeURIComponent(r.data.job) + "?since=" + since + "&wait=25");
      if (g.status !== 200) return { ok: false, error: (g.data && g.data.error) || "lost" };
      for (const ln of g.data.lines || []) if (ln.s === "err" && String(ln.t).trim()) err = ln.t;
      since = g.data.next;
      if (g.data.done) return g.data.exit === 0 ? { ok: true } : { ok: false, error: err || ("exit " + g.data.exit) };
    }
  }
  // why a save did not start, in plain words (the job slot holds one command at a time)
  function refineError(status, data) {
    if (status === 409) return "another command is running (see the console); save again when it has finished";
    return (data && data.error) || ("HTTP " + status);
  }
  // a typed value as `--set FIELD=VALUE`: the CLI reads JSON, so a text field is sent as a JSON string (stays text)
  function setArg(f, text) {
    if (typeof f.value === "string" || f.value === null || f.value === undefined) return f.field + "=" + JSON.stringify(text);
    return f.field + "=" + text;
  }
  // a value is one line (the command line refuses CR/LF): trailing line breaks are dropped, inner ones
  // are refused here with a plain message instead of the server's generic one
  function editValue(raw) {
    const text = String(raw).replace(/[\r\n]+$/, "");
    if (/[\r\n]/.test(text)) return { error: "one line only: remove the line breaks (JSON fits on one line)" };
    return { text };
  }
  function editText(v) { return typeof v === "string" ? v : JSON.stringify(v); }

  function wire(node, m, ctx) {
    const fields = m.fields || [];
    const status = M.el("p", { class: "muted small fx-status", "aria-live": "polite" });
    node.prepend(status);
    const after = async (res, what) => {
      if (!res.ok) { status.className = "bad small fx-status"; status.textContent = what + " failed: " + M.show(res.error, 400); return false; }
      status.className = "ok small fx-status"; status.textContent = what + ": saved";
      if (M.reloadCatalogue) M.reloadCatalogue();
      if (ctx && ctx.reloadModel) ctx.reloadModel();
      return true;
    };
    node.addEventListener("click", async (ev) => {
      const b = ev.target.closest && ev.target.closest("button.fx-edit, button.fx-revert, button.fx-use");
      if (!b || b.disabled) return;
      const f = fields[Number(b.getAttribute("data-i"))];
      if (!f) return;
      if (b.classList.contains("fx-revert")) {
        b.disabled = true; status.textContent = "reverting " + f.field + "…";
        await after(await runRefine(m.model_id, [], [f.field]), "Revert " + f.field);
        b.disabled = false; return;
      }
      if (b.classList.contains("fx-use")) {
        const alt = (f.conflicts || [])[0]; if (!alt) return;
        b.disabled = true; status.textContent = "saving " + f.field + "…";
        await after(await runRefine(m.model_id, [f.field + "=" + JSON.stringify(alt.value)], []), f.field + " = " + M.show(alt.value, 80));
        b.disabled = false; return;
      }
      openEditor(b.closest("tr"), f);
    });
    function openEditor(tr, f) {
      if (!tr || tr.classList.contains("editing")) return;
      tr.classList.add("editing");
      const cell = tr.children[1];
      const keep = Array.from(cell.childNodes);
      const multi = typeof f.value !== "string" || String(f.value).length > 60;
      const input = M.el(multi ? "textarea" : "input", { class: "fx-input", "aria-label": "new value of " + M.show(f.field, 80),
                                                         rows: multi ? "3" : undefined, value: editText(f.value) });
      const hint = M.el("div", { class: "muted small", text: (typeof f.value === "string" ? "text" : "JSON (number, list, object) or text") + ", one line only" });
      const save = M.el("button", { type: "button", class: "primary small-btn", text: "Save" });
      const cancel = M.el("button", { type: "button", class: "small-btn", text: "Cancel" });
      const close = () => { tr.classList.remove("editing"); M.clear(cell).append(...keep); };
      const doSave = async () => {
        const ev = editValue(input.value);
        if (ev.error) { hint.className = "bad small"; hint.textContent = ev.error; return; }
        const text = ev.text;
        if (!text.trim()) { hint.className = "bad small"; hint.textContent = "empty: type a value, or Cancel (↺ removes your correction)"; return; }
        if (text === editText(f.value)) { close(); return; }
        save.disabled = cancel.disabled = input.disabled = true;
        status.textContent = "saving " + f.field + "…";
        const ok = await after(await runRefine(m.model_id, [setArg(f, text)], []), f.field);
        if (!ok) { save.disabled = cancel.disabled = input.disabled = false; return; }
        close();
      };
      save.addEventListener("click", doSave);
      cancel.addEventListener("click", close);
      input.addEventListener("keydown", (ev) => {
        ev.stopPropagation();                                   // the page's keys never see typing here
        if (ev.key === "Escape") { ev.preventDefault(); close(); }
        else if (ev.key === "Enter" && (!multi || ev.metaKey || ev.ctrlKey)) { ev.preventDefault(); doSave(); }
      });
      M.clear(cell).append(M.el("div", { class: "fx-editor" }, input, M.el("div", { class: "fx-row" }, save, cancel, hint)));
      input.focus(); if (input.select) input.select();
    }
  }

  async function load(box, m, ctx) {
    const node = renderOverview(M.el, m, ctx.ids(), { edit: true });
    M.sortable(node.querySelector(".tscroll"), m.fields || [], [(f) => f.field, (f) => (typeof f.value === "number" ? f.value : M.show(f.value)),
      { desc: true, get: (f) => f.confidence }, (f) => (f.sources || []).join(", ")], { state: fieldSort, extra: "fx-ev-row" });
    wire(node, m, ctx);
    wireEvidence(node, m);
    // 0.28.0: the endpoint line (or the file's path line) above everything else
    const line = M.el("div", { class: "loc-box" });
    const row = ctx.row ? ctx.row(m.model_id) : null;
    const home = ctx.home ? ctx.home() : "";
    const paintLine = (reply, hb) => {
      if (!M.locationLine) return;
      M.clear(line).append(M.locationLine(M.el, { model: m, row, host: reply, home, ctx, onRefresh: () => fillHost(),
        onHost: hb ? () => hb.scrollIntoView({ block: "start", behavior: "smooth" }) : null }));
      const vl = M.verdictLines ? M.verdictLines(M.el, m.verdicts, reply) : null;   // 0.31.0: answering, exposure; 0.36.0 (H3): + the Host line
      if (vl) line.append(vl);
      // 0.35.0: the input icons (model reply `inputs`), with their one-line legend as the title
      const ic = M.inputIcons(M.el, M.svgEl, m.inputs);
      if (ic) line.append(M.el("div", { class: "in-row small", title: M.INPUT_LEGEND }, M.el("span", { class: "muted", text: "Inputs " }), ic));
    };
    const ind = renderIndicators(M.el, m);
    box.append(line, ind || "", node);
    // a jump lands as soon as the list is drawn; once the reads below have filled the lines above it, the
    // list is put back in place unless the pane was scrolled meanwhile
    let pane = null, at = 0;
    const land = () => {
      if (!box.isConnected || !ctx.takeJump || !ctx.takeJump(m.model_id) || !showIndicators(box)) return;
      pane = ind.closest(".insp-body, #work");
      at = pane ? pane.scrollTop : 0;
    };
    let fillHost = async () => {};
    if (m.kind === "endpoint" && M.hostBlock) {     // 0.15.0: host details below the fields
      const hb = M.el("div", { class: "host-box" });
      M.loading(hb, "host details");
      box.append(hb);
      paintLine(null, null);
      land();
      fillHost = async () => {                       // read again after a Look up run from this block ends
        const r = await M.api("GET", "/api/model/" + m.model_id + "/host");
        if (!hb.isConnected) return;
        const reply = r.status === 200 ? r.data : { available: false, reason: "not looked up", error: r.data && r.data.error };
        const lookup = reply.location ? async () => {
          const res = await M.runLookup({ url: reply.location }, ctx);
          if (res && res.done === "run") await fillHost();
        } : null;
        const node2 = M.hostBlock(M.el, reply, { onLookup: lookup });
        M.clear(hb);
        if (node2) hb.append(node2);
        paintLine(reply, hb);
      };
      await fillHost();
    } else { paintLine(null, null); land(); }
    if (pane && ind.isConnected && pane.scrollTop === at) scrollToIndicators(ind);
    if (m.lineage && m.lineage.parent_model_id && ctx.modify.ok) {
      const g = await M.api("GET", "/api/model/" + m.model_id + "/gates");
      if (g.status === 200 && g.data.available && g.data.gates.length) box.append(M.renderGate(M.el, g.data.gates[0]));
    }
    const ms = modifyStats(m);                         // 0.56.0 (mll-modify 0.2.0): the profile's modify.stats
    if (ms && M.renderStatsSummary) {
      const n = M.renderStatsSummary(M.el, ms);
      if (n) box.append(n);
    }
  }

  function modifyStats(m) {
    const f = (m && Array.isArray(m.fields) ? m.fields : []).find((x) => x && x.field === "modify.stats");
    return f && f.value !== null && typeof f.value === "object" && !Array.isArray(f.value) ? f.value : null;
  }

  // ---------------------------------------------------------------- 0.56.0 (mll-modify 0.2.0): Original | Abliterated
  // A profile made by the abliterate modifier, or the parent of one, gets a two-way switch in its header: links only,
  // to the other profile (no new route, nothing run). The newest abliterate child by creation time (`created_at`, ISO
  // text; ties by model ID) wins when there are several; list order (by updated_at) is never used.
  function ablPair(m) {
    const lin = (m && m.lineage) || {};
    if (lin.modifier === "abliterate" && M.isModelId(lin.parent_model_id) && !lin.parent_missing) {
      return { original: lin.parent_model_id, abliterated: m.model_id, current: "abliterated" };
    }
    const kids = (Array.isArray(lin.children) ? lin.children : [])
      .filter((k) => k && k.modifier === "abliterate" && k.field === "lineage.parent" && M.isModelId(k.model_id));
    if (!kids.length) return null;
    const key = (k) => (typeof k.created_at === "string" ? k.created_at : "") + "\u0000" + k.model_id;
    const newest = kids.reduce((a, b) => (key(b) > key(a) ? b : a));
    return { original: m.model_id, abliterated: newest.model_id, current: "original" };
  }
  function renderAblSwitch(h, pair) {
    if (!pair) return null;
    const item = (key, label, title) => pair.current === key
      ? h("span", { class: "abl-on", "aria-current": "page", title, text: label })
      : h("a", { href: M.modelHash(pair[key], "overview"), title, text: label });
    return h("span", { class: "abl-switch", role: "group", "aria-label": "Original or abliterated model" },
      item("original", "Original", "The parent model, with its refusal behaviour"),
      item("abliterated", "Abliterated", "The child made by mll modify … abliterate: refusal behaviour removed on purpose"));
  }

  const out = { indicatorsOf, indicatorCount, renderIndicators, showIndicators, renderOverview, conflictKind, setArg, refineError, runRefine, editValue,
                EV_PAGE, EV_PAGES, fieldEvidence, evidenceNext, evidenceCut, renderFieldEvidence, ablPair, renderAblSwitch,
                modifyStats };
  Object.assign(M, out);
  M.tabLoaders = Object.assign(M.tabLoaders || {}, { overview: load });
  if (typeof module !== "undefined") module.exports = out;
})(typeof window !== "undefined" ? window : globalThis);
