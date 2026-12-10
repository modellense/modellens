// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.19.0: the guided probe ("Guided" in New → Endpoint). Steps Target →
// Credentials → Depth → Custom prompts → Review → Plan; each step explains itself and says why it matters. The wizard
// only fills the existing probe form's values (newanalysis.endpointValues): its Plan is the form's Plan (the keyless
// check → /api/plan → Confirm, newanalysis.js), nothing else is sent. "Probe with prompts…" (contextmenu.js) opens it
// at the prompt step with a profile's target, model and stored settings filled in. Elements only through el().
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};

  const STEPS = [
    { id: "target", title: "Target",
      text: "The endpoint to probe: a base URL (scheme, host and /v1 path) or a known endpoint name, and the model to ask for.",
      why: "Every request goes to this URL's origin; a known name fills in the URL, API style and auth scheme." },
    { id: "credentials", title: "Credentials",
      text: "With a key, the key in MODELLENS_API_KEY goes in the auth header to the endpoint's origin, and only there. " +
            "Without a key (--no-key) nothing secret is sent: only free keyless requests, and the profile stays partial.",
      why: "The key is the one secret a probe sends: decide where it may go before anything is planned." },
    { id: "depth", title: "Depth",
      text: "How much the probe measures: intensity 0-9, the guardrail level and the tokenizer requests.",
      why: "More depth means more requests (and cost); the plan shows the exact counts before anything is sent." },
    { id: "prompts", title: "Custom prompts",
      text: "Optionally one of your prompt sets: each probe in it is sent once as a chat request and its answer stored " +
            "as custom.<set>.<id> evidence.",
      why: "Your own questions show what this deployment answers today; a set is edited in Prompt sets, never here." },
    { id: "review", title: "Review", text: "Every choice in words. Nothing has been sent.",
      why: "Read where the key goes and what is measured before you plan." },
    { id: "plan", title: "Plan",
      text: "Plan runs the keyless check (when a key is set and used, OpenAI and Anthropic style only), then shows the plan in the console; Run sends it.",
      why: "Nothing is sent until you press Run." },
  ];
  const INTENSITY = [
    "the standard probe: identity, the sampling check, the tokenizer (unless off), guardrails at the chosen level and the common service signatures",
    "adds one keyless GET /models before the keyed requests, the keyless listing paths and rarer service signatures",
    "adds the keyed listing paths on the base origin and host details (DNS and RDAP, no credential) for a remote host",
    "adds an empty chat POST and, after an OpenRouter-shaped listing, its data-policy listings",
  ];
  const GUARDRAIL = { "": "level 1 (the default): 9 guardrail probes", "0": "level 0: no guardrail probes",
                      "1": "level 1: 9 guardrail probes", "2": "level 2: the 9 probes and 9 rephrased ones (18)" };
  const AUTH = { "": "the API style's default header", "x-api-key": "x-api-key: <key>", "bearer": "Authorization: Bearer <key>" };

  // ---------------------------------------------------------------- the step model (DOM-free)
  function initial(pre) {
    const s = { step: 0, base_url: "", model: "", style: "", no_key: false, auth_header: "", intensity: "", guardrail_level: "",
                no_tokenizer: false, prompts: "", from: null };
    // 0.39.0: the Options default until a prefill names an intensity
    if (M.intensity) s.intensity = M.intensity.formValue(M.intensity.stored(M.intensity.storage()));
    const p = Object.assign({}, pre || {});
    if (p.intensity === undefined || p.intensity === null) delete p.intensity;
    return Object.assign(s, p);
  }

  function stepIndex(id) { return STEPS.findIndex((s) => s.id === id); }

  function intensityText(n) {
    if (M.intensity) return M.intensity.levelText(n);      // 0.39.0: the one text per level (intensity.js)
    const v = Number(n);
    if (!(v >= 0 && v <= 9)) return INTENSITY[0];
    if (v >= 3) return INTENSITY[3] + (v > 3 ? "; levels 4-9 add ever rarer service signatures" : "");
    return INTENSITY[v];
  }

  // why the wizard cannot leave this step (null = it can)
  function stepProblem(s, id) {
    if (id === "target") {
      if (!String(s.base_url || "").trim()) return "an endpoint URL or a known name is needed";
      if (/^[a-z][a-z0-9+.-]*:\/\/[^/?#]*@/i.test(String(s.base_url))) return "a URL with user info (user:password@) is not taken; the key comes from MODELLENS_API_KEY";
    }
    if (id === "depth") {
      if (s.intensity !== "" && !/^[0-9]$/.test(String(s.intensity))) return "intensity is a whole number 0-9";
      if (!(s.guardrail_level in GUARDRAIL)) return "the guardrail level is 0, 1 or 2";
    }
    if (id === "prompts" && s.prompts && s.no_key) return "a prompt set sends chat requests and needs the key: choose none, or go back and use the key";
    return null;
  }

  function firstProblem(s, upto) {
    for (let i = 0; i < Math.min(upto, STEPS.length); i++) {
      const p = stepProblem(s, STEPS[i].id);
      if (p) return { step: i, problem: p };
    }
    return null;
  }

  function next(s) {
    const p = stepProblem(s, STEPS[s.step].id);
    if (p) return { state: s, problem: p };
    return { state: Object.assign({}, s, { step: Math.min(s.step + 1, STEPS.length - 1) }), problem: null };
  }

  function back(s) { return Object.assign({}, s, { step: Math.max(0, s.step - 1) }); }

  function go(s, i) {
    const p = firstProblem(s, i);
    return p ? { state: Object.assign({}, s, { step: p.step }), problem: p.problem } : { state: Object.assign({}, s, { step: i }), problem: null };
  }

  // the probe form's fields (what newanalysis.form() returns), from the wizard's choices
  function formFields(s, promptsField) {
    return { base_url: String(s.base_url || "").trim(), model: String(s.model || "").trim(), style: s.style || "",
             no_key: Boolean(s.no_key), auth_header: s.no_key ? "" : (s.auth_header || ""), intensity: M.intensity ? M.intensity.formValue(s.intensity) : (s.intensity === "" ? "" : String(s.intensity)),
             guardrail_level: s.guardrail_level || "", no_tokenizer: Boolean(s.no_tokenizer),
             prompts: s.no_key ? "" : (s.prompts || ""), prompts_field: promptsField || "prompts" };
  }

  // the probe values the wizard plans with (= the form's values for the same choices)
  function values(s, promptsField) { return M.newAnalysis.endpointValues(formFields(s, promptsField)); }

  function reviewLines(s, keySet) {
    const f = formFields(s);
    const key = f.no_key ? "no key: nothing secret is sent (--no-key); keyless requests only, a partial profile"
      : (keySet === false ? "no key is set (MODELLENS_API_KEY): the probe runs without one"
        : "the key from MODELLENS_API_KEY goes to this endpoint's origin in " + AUTH[f.auth_header || ""]);
    return [["Endpoint", f.base_url || "(none)"], ["Model", f.model || "(the endpoint's own pick)"],
            ["Credentials", key],
            ["Intensity", (f.intensity === "" ? "0 (default)" : f.intensity) + ": " + intensityText(f.intensity === "" ? 0 : f.intensity)],
            ["Guardrails", GUARDRAIL[f.guardrail_level]],
            ["Tokenizer", f.no_tokenizer ? "off (--no-tokenizer): 11 fewer requests, no tokenizer family" : "measured (11 requests)"],
            ["Custom prompts", f.prompts ? "prompt set " + f.prompts + " (each probe one chat request)" : "none"]];
  }

  // "Probe with prompts…": a profile (GET /api/model/<id>) → the wizard at the prompt step with its stored settings
  function prefillFromProfile(m) {
    const fields = {};
    for (const f of (m && m.fields) || []) fields[f.field] = f.value;
    const ah = fields["deployment.auth_header_used"];
    const gl = fields["guardrails.level"];
    let set = "";
    for (const [k, v] of Object.entries(fields)) {
      if (k.startsWith("custom.") && v && typeof v === "object" && typeof v.set === "string") { set = v.set; break; }
    }
    return initial({ step: stepIndex("prompts"), base_url: (m && m.location) || "", model: (m && m.model_hint) || "",
                     style: (m && m.api_style) || "", auth_header: ah === "x-api-key" || ah === "bearer" ? ah : "",
                     guardrail_level: gl === 0 || gl === 1 || gl === 2 ? String(gl) : "", prompts: set, from: (m && m.model_id) || null });
  }

  // the probe field taking --prompts in the command tree (null on a core without it)
  function promptsField(tree) {
    for (const g of tree || []) for (const c of g.commands || []) {
      if (c.label !== "probe") continue;
      for (const f of c.fields || []) if (f.opt === "--prompts") return f.name;
    }
    return null;
  }

  // ---------------------------------------------------------------- the page (rendered inside New → Endpoint)
  const wz = { s: initial(), problem: null, sets: null, hooks: null, box: null };

  function load(pre) { wz.s = initial(pre); wz.problem = null; }
  function state() { return wz.s; }
  function field() { return M.advanced && M.advanced.tree ? promptsField(M.advanced.tree()) : null; }
  function currentFields() { return formFields(wz.s, field()); }

  // any change drops a plan made from the old values (newanalysis's `changed`)
  function set(k, v) { wz.s = Object.assign({}, wz.s, { [k]: v }); if (wz.hooks && wz.hooks.onChange) wz.hooks.onChange(); }

  function row(el, id, label, input, hint) {
    return el("div", { class: "field" }, el("label", { for: id, text: label }), input, hint ? el("div", { class: "hint", text: hint }) : null);
  }

  function select(el, id, opts, cur, onchange) {
    const s = el("select", { id, onchange });
    for (const [v, t] of opts) s.append(el("option", { value: v, text: t, selected: v === cur }));
    return s;
  }

  function stepBody(el, id) {
    const s = wz.s;
    if (id === "target") {
      return [row(el, "wz-base", "Endpoint (URL or known name) *", el("input", { type: "text", id: "wz-base", list: "dl-endpoints", autocomplete: "off",
                                                                                 value: s.base_url, placeholder: "URL|NAME", oninput: (e) => set("base_url", e.target.value) })),
              row(el, "wz-model", "--model MODEL", el("input", { type: "text", id: "wz-model", autocomplete: "off", value: s.model,
                                                                 oninput: (e) => set("model", e.target.value) }))];
    }
    if (id === "credentials") {
      const keyNote = wz.hooks && wz.hooks.keySet === false ? "No key is set (MODELLENS_API_KEY): the probe runs without one either way." : null;
      return [el("div", { class: "modes", role: "radiogroup", "aria-label": "credentials" },
                 [[false, "Use the key"], [true, "No key (--no-key)"]].map(([v, t]) => el("button", { type: "button", role: "radio", class: "small-btn" + (s.no_key === v ? " active" : ""),
                   "aria-checked": s.no_key === v ? "true" : "false", text: t, onclick: () => { set("no_key", v); paint(); } }))),
              keyNote ? el("p", { class: "muted small", text: keyNote }) : null,
              s.no_key ? el("p", { class: "hint", text: M.newAnalysis.NOKEY_HINT }) :
                row(el, "wz-auth", "--auth-header (what is sent)", select(el, "wz-auth", Object.entries(AUTH), s.auth_header, (e) => set("auth_header", e.target.value)),
                    "Sent only to the endpoint's own origin; redirects to another host are never followed.")];
    }
    if (id === "depth") {
      // 0.39.0: the shared control (intensity.js), the same look as every other probe form
      return [el("div", { class: "field" }, el("label", { for: "wz-int", text: "--intensity N" }),
                 M.intensity.node(el, { id: "wz-int", value: s.intensity === "" ? 0 : s.intensity, onchange: (n) => set("intensity", M.intensity.formValue(n)) })),
              row(el, "wz-guard", "--guardrail-level", select(el, "wz-guard", Object.entries(GUARDRAIL), s.guardrail_level, (e) => set("guardrail_level", e.target.value))),
              el("div", { class: "field" }, el("label", {}, el("input", { type: "checkbox", id: "wz-notok", checked: s.no_tokenizer,
                                                                          onchange: (e) => set("no_tokenizer", e.target.checked) }),
                                               " --no-tokenizer (skip the 11 tokenizer requests)"))];
    }
    if (id === "prompts") {
      const pf = field();
      if (wz.sets === null) loadSets();
      const opts = [["", "(none)"]].concat((wz.sets || []).map((n) => [n, n]));
      if (s.prompts && !(wz.sets || []).includes(s.prompts)) opts.push([s.prompts, s.prompts + " (not stored now)"]);
      return [pf === null ? el("p", { class: "warn small", text: "This core has no `probe --prompts` (needs modellens 0.44.0): choose none." }) : null,
              row(el, "wz-prompts", "--prompts SET", select(el, "wz-prompts", opts, s.prompts, (e) => set("prompts", e.target.value))),
              el("p", { class: "small" }, el("a", { href: "#/prompts", text: "Edit prompt sets (Prompt sets view)" }))];
    }
    if (id === "review") {
      return [M.evTable(el, el("tr", {}, el("th", { text: "Choice" }), el("th", { text: "In words" })),
                reviewLines(s, wz.hooks && wz.hooks.keySet).map(([k, v]) => el("tr", {}, el("td", { text: k }), M.longCell(el, M.show(v, 600)))))];
    }
    return [el("div", { class: "actions" },          // 0.26.0: the one Plan/Run button (newanalysis.js paints it)
              el("button", { type: "button", class: "primary", id: "new-confirm", text: "Plan", onclick: (ev) => wz.hooks && wz.hooks.onPress(ev) })),
            el("p", { id: "new-plan-hint", class: "hint" })];
  }

  async function loadSets() {
    wz.sets = [];
    const r = await M.api("GET", "/api/reads/lists");
    wz.sets = r.status === 200 && r.data && Array.isArray(r.data.prompt_sets) ? r.data.prompt_sets.filter((x) => typeof x === "string") : [];
    if (wz.box && wz.box.isConnected && STEPS[wz.s.step].id === "prompts") paint();
  }

  function paint() {
    if (!wz.box) return;
    const el = M.el, st = STEPS[wz.s.step];
    M.clear(wz.box).append(...[        // DOM append() writes a null as the text "null": leave the empty slots out
      el("ol", { class: "wz-steps", "aria-label": "steps" }, STEPS.map((x, i) => el("li", {},
        el("button", { type: "button", class: "small-btn" + (i === wz.s.step ? " active" : ""), "aria-current": i === wz.s.step ? "step" : undefined,
                       text: (i + 1) + ". " + x.title, onclick: () => { const r = go(wz.s, i); wz.s = r.state; wz.problem = r.problem; paint(); } })))),
      el("h3", { text: st.title }), el("p", { text: st.text }), el("p", { class: "muted small", text: "Why it matters: " + st.why }),
      el("div", { class: "wz-body" }, stepBody(el, st.id)),
      wz.problem ? el("p", { class: "bad small", text: wz.problem }) : null,
      el("div", { class: "actions" },
         el("button", { type: "button", text: "Back", disabled: wz.s.step === 0, onclick: () => { wz.s = back(wz.s); wz.problem = null; paint(); } }),
         wz.s.step < STEPS.length - 1 ? el("button", { type: "button", class: "primary", text: "Next",
                                                       onclick: () => { const r = next(wz.s); wz.s = r.state; wz.problem = r.problem; paint(); } }) : null)
    ].filter((x) => x !== null && x !== undefined));
    if (wz.hooks && wz.hooks.onPaint) wz.hooks.onPaint();
  }

  // hooks: {onPress, onPaint, onChange, keySet} (0.26.0: onPress = the one Plan/Run button)
  function render(el, hooks) {
    wz.hooks = hooks || null;
    wz.sets = null;
    wz.box = el("div", { id: "wz", class: "wizard" });
    paint();
    return wz.box;
  }

  M.wizard = { STEPS, INTENSITY, GUARDRAIL, AUTH, initial, stepIndex, intensityText, stepProblem, firstProblem, next, back, go, formFields,
               values, reviewLines, prefillFromProfile, promptsField, load, state, render, currentFields };
  if (typeof module !== "undefined") module.exports = M.wizard;
})(typeof window !== "undefined" ? window : globalThis);
