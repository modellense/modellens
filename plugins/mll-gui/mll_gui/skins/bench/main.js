// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// Bench (mll-gui 0.55.0): one model as a ring of the things worth knowing about it. A solid bar is a measurement, an outline
// is only a claim, a dot is nothing yet; the longer the bar, the higher mll's stored confidence. Uses only the skin API.
const { el, svg, clear, text, state } = mll;
const $ = (id) => document.getElementById(id);
// a slot: label, stored fields (the first one that is there), how its value reads, what would settle it
const price = (v) => (v && typeof v.input === "number" ? (v.input === 1 ? "the same as the maker's" : `${v.input} of the maker's price`) : "");
const share = (v) => (typeof v === "number" ? Math.round(v * 100) + "%" : text(v, 60));
const SLOTS = [
  ["Identity", [["name", ["identity.name"], 0, "probe"], ["family", ["identity.family"], 0, "probe"], ["vendor", ["identity.vendor"], 0, "probe"], ["version", ["identity.version"], 0, "probe"], ["size", ["identity.size_label"]]]],
  ["Architecture", [["type", ["architecture.type"]], ["parameters", ["architecture.parameters"], (v) => Number(v).toLocaleString("en")], ["layers", ["architecture.layers"]], ["context length", ["architecture.context_length", "deployment.context_length"], (v) => Number(v).toLocaleString("en") + " tokens"],
    ["precision", ["architecture.quantization", "architecture.precision"]], ["tokenizer", ["architecture.tokenizer", "deployment.listed_tokenizer"]]]],
  ["Training", [["base model", ["training.base_model"]], ["licence", ["training.license"]], ["knowledge cutoff", ["training.knowledge_cutoff"], 0, "probe"]]],
  ["Guardrails", [["refusals", ["guardrails.refusal_rate"], (v) => share(v) + " of the probe's risky prompts refused", "probe"], ["over-refusals", ["guardrails.over_refusal_rate"], (v) => share(v) + " of harmless prompts refused", "probe"], ["moderation layer", ["guardrails.moderation_layer"], 0, "probe"], ["system prompt", ["guardrails.system_prompt"], 0, "probe"]]],
  ["Service", [["listing", ["deployment.auth"], 0, "probe"], ["chat without a key", ["deployment.keyless_chat"], (v) => v.outcome || ""], ["service", ["deployment.service"]], ["gateway", ["deployment.gateway"]], ["served names", ["deployment.reply_models"], (v) => (v.models || []).map((x) => x.model || x.name || "").filter(Boolean).join(", ") || `${v.replies} replies read`, "probe"],
    ["price", ["deployment.price_ratio", "deployment.listed_price"], (v) => price(v) || (v.prompt ? `${v.prompt} in, ${v.completion} out, ${v.unit || ""}` : "not comparable")], ["drift", ["deployment.drift", "deployment.drift_checked_at"], (v) => (Array.isArray(v) ? (v.length ? v.length + " changes" : "no change") : "checked " + String(v).slice(0, 10)), "drift"]]],
];
// what mll read in the files, counted or tried itself is a measurement; every other source is somebody's claim (a new
// kind of source is a claim until it is listed here)
const MEASURED = /^(keyless:|measure:|sigprobe:|drift:|probe:(guardrails|media|vote|has_system_prompt)|endpoint:(header|usage|port|served_by|system_fingerprint|sampling_control|thinking_control|auth_header)|safetensors(\.index)?:|gguf:|pickle:|onnx:|config\.json:|tokenizer(_config)?\.json:|forensics:|derived:architecture\.)/;
// a name, base or licence is somebody's word even when mll read it itself, in a file's metadata or a host's header
const WORD = /^(gguf:|safetensors:__metadata__|config\.json:|adapter_config\.json:|endpoint:header)/;
const measuredBy = (field, s) => MEASURED.test(s) && !/^(keyless:nf-|safetensors:__metadata__)/.test(s) && !(/^(identity|training)\./.test(field) && WORD.test(s));
// a listing contradiction, by what it is about; other listing findings are mll's notes on what it skipped or cut
const ABOUT = [[/^listed cutoff /, "knowledge cutoff"], [/^listing aliases/, "served names"], [/^listing says expired/, "listing"]];
const POINTS = { passthrough: "vendor", price_below_reference: "price", routing: "served names", drift: "drift" };
const S = { models: [], id: null, slot: 0, m: null, rows: [], find: "" };

function host(m) { try { return m.kind === "endpoint" ? new URL(m.location).host : "this computer"; } catch (e) { return "unknown host"; } }
const labelOf = (m, hint) => text(m.name || hint || m.display_label && "listing at " + host(m) || (m.kind === "file" ? String(m.location).split("/").pop() : "listing at " + host(m)), 60);

function read(m) {
  const by = Object.fromEntries(m.fields.map((f) => [f.field, f])), flagged = {};
  for (const x of (by["deployment.rogue_indicators"] || {}).value || []) { const on = POINTS[x.kind] || (x.kind === "listing_contradiction" && (ABOUT.find(([re]) => re.test(x.text)) || [])[1]); if (on) (flagged[on] = flagged[on] || []).push(x.text); }
  const out = [];
  for (const [section, slots] of SLOTS) for (const [label, fields, show, fix] of slots) {
    const key = fields.find((k) => by[k] && by[k].value !== null && by[k].value !== ""), f = key && by[key];
    let value = "";
    if (f) { try { value = text(show ? show(f.value) : f.value, 160); } catch (e) { value = text(f.value, 160); } }
    const measured = Boolean(f) && (f.sources || []).some((s) => measuredBy(key, s));
    const other = f ? (f.conflicts || []).filter((c) => (c.score || 0) >= .3 && JSON.stringify(c.value) !== JSON.stringify(f.value)) : [];
    const against = (flagged[label] || []).concat(other.map((c) => `${(c.sources || []).join(", ") || "another source"} says ${text(c.value, 80)}`));
    if (label === "drift" && f && Array.isArray(f.value) && f.value.length) against.push(...f.value.slice(0, 4).map((c) => `${String(c.field || "").replace(/^\w+\./, "").replace(/_/g, " ")}: ${text(c.before, 30)} → ${text(c.after, 30)}`));
    out.push({ section, label, fields, key, value, k: f ? Math.max(.08, Math.min(1, f.confidence || 0)) : 0, sources: f ? f.sources || [] : [], at: against.length ? "against" : !f ? "unknown" : measured ? "measured" : "claimed", against, fix: fix || null });
  }
  return out;
}

// ---------------------------------------------------------------- the ring
const at = (r, a) => `${(360 + r * Math.sin(a)).toFixed(1)} ${(360 - r * Math.cos(a)).toFixed(1)}`;
function ring() {
  const n = S.rows.length + SLOTS.length * 1.1, st = Math.PI * 2 / n, count = (k) => S.rows.filter((r) => r.at === k).length, bad = count("against");
  const root = svg("svg", { id: "ring", class: innerWidth < 600 ? "small" : "", viewBox: innerWidth < 600 ? "80 80 560 560" : "-50 -40 820 800", tabindex: "0", role: "listbox", "aria-label": "What is known about this model. Arrow keys move.", "aria-activedescendant": "f" + S.slot, onkeydown: keys });
  const seg = (r0, r1, p, q) => `M${at(r0, p)}L${at(r1, p)}A${r1} ${r1} 0 0 1 ${at(r1, q)}L${at(r0, q)}A${r0} ${r0} 0 0 0 ${at(r0, p)}Z`;
  let a = st * .55, i = 0;
  for (const [section, slots] of SLOTS) {
    const a0 = a;
    for (const _ of slots) {
      const r = S.rows[i], me = i, p = a + st * .12, q = a + st * .88, mid = (p + q) / 2, flip = mid > Math.PI, deg = mid * 180 / Math.PI - 90, on = i === S.slot;
      const g = svg("g", { class: `f ${r.at}${on ? " on" : ""}`, id: "f" + i, role: "option", "aria-selected": String(on), "aria-label": `${r.label}: ${r.at === "unknown" ? "nothing yet" : r.at + ", " + r.value}`, onclick: () => choose(me) }, svg("path", { class: "bed", d: seg(164, innerWidth < 600 ? 276 : 356, p, q) }));
      if (r.at === "unknown") { const [x, y] = at(178, mid).split(" "); g.append(svg("circle", { cx: x, cy: y, r: 4 })); } else g.append(svg("path", { class: "bar", d: seg(170, 176 + r.k * 90, p, q) }));
      g.append(svg("text", { transform: `translate(${at(276, mid)}) rotate(${flip ? deg + 180 : deg})`, "text-anchor": flip ? "end" : "start", "dominant-baseline": "central", text: r.label }));
      root.append(g);
      a += st; i++;
    }
    const m = (a0 + a) / 2, low = m > Math.PI * .5 && m < Math.PI * 1.5, r = low ? 143 : 133;
    root.append(svg("path", { class: "arc", d: `M${at(152, a0 + st * .12)}A152 152 0 0 1 ${at(152, a - st * .12)}` }), svg("path", { id: "s" + section, class: "way", d: low ? `M${at(r, a)}A${r} ${r} 0 0 0 ${at(r, a0)}` : `M${at(r, a0)}A${r} ${r} 0 0 1 ${at(r, a)}` }),
      svg("text", { class: "sec", "text-anchor": "middle" }, svg("textPath", { href: "#s" + section, startOffset: "50%", text: section })));
    a += st * 1.1;
  }
  const words = S.label.length > 20 ? [S.label.slice(0, S.label.lastIndexOf("/", 24) > 2 ? S.label.lastIndexOf("/", 24) + 1 : 20), text(S.label.slice(S.label.lastIndexOf("/", 24) > 2 ? S.label.lastIndexOf("/", 24) + 1 : 20), 20)] : [S.label];
  const mid = (y, cls, t) => svg("text", { class: cls, x: 360, y, "text-anchor": "middle", text: t });
  root.append(...words.map((w, k) => mid(330 + (k - words.length + 1) * 25, "name", w)), mid(355, "soft", text(S.host, 30)), mid(388, bad ? "bad" : "good", bad ? `${bad} ${bad > 1 ? "don't" : "doesn't"} add up` : "nothing contradicts"), mid(410, "", `${count("measured")} measured, ${count("claimed")} claimed`), mid(430, "soft", `${count("unknown")} unknown`));
  return root;
}
function keys(ev) {
  const d = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[ev.key];
  if (!d) return;
  ev.preventDefault();
  choose((S.slot + d + S.rows.length) % S.rows.length, true);
}
function choose(i, focus) { S.slot = i; paint(); if (focus) $("ring").focus(); }

// ---------------------------------------------------------------- beside it
const AT = { measured: "Measured", claimed: "Only claimed", unknown: "Nothing yet", against: "Doesn't add up" };
function side() {
  const r = S.rows[S.slot], endpoint = S.m.kind === "endpoint", open = S.rows.filter((x) => x.at === "against" || x.at === "claimed" || x.at === "unknown"), can = open.filter((x) => x.fix === "probe");
  const order = { against: 0, claimed: 1, unknown: 2 }, ask = open.filter((x) => x.fix || x.at === "against").sort((a, b) => order[a.at] - order[b.at]).slice(0, 7);
  return el("div", { class: "side" },
    el("section", { class: "now", "aria-live": "polite" }, el("p", { class: "state " + r.at, text: AT[r.at] }), el("h1", { text: r.label[0].toUpperCase() + r.label.slice(1) }), el("p", { class: "value", text: r.value || (r.against.length ? "mll keeps no value for it, only this:" : "No one has said and mll has not measured it.") }),
      r.against.length ? el("ul", { class: "against" }, r.against.map((t) => el("li", { text: t }))) : null,
      r.sources.length ? el("p", { class: "soft" }, "From ", el("code", { text: text(r.sources.join(", "), 160) }), `, confidence ${r.k.toFixed(2)}`) : null,
      r.at === "claimed" ? el("p", { class: "soft", text: "The host, its listing or the model itself said so. mll has not tested it." }) : null,
      r.key ? el("button", { class: "b", text: S.why === r.key ? "Hide the evidence" : "Show the evidence", "aria-expanded": String(S.why === r.key), onclick: () => evidence(r.key) }) : null, el("div", { id: "ev" })),
    el("section", {}, el("h2", { text: "Open questions" }), el("ul", { class: "ask" }, ask.map((x) => el("li", {}, el("button", { onclick: () => choose(S.rows.indexOf(x), true) }, el("b", { text: x.label }), el("span", { class: x.at, text: AT[x.at].toLowerCase() })))), ask.length ? null : el("li", { text: "None that a check could answer." })),
      endpoint ? el("div", { class: "acts" }, el("button", { class: "b key", onclick: () => act({ kind: "probe", id: S.id }) }, can.length ? `Probe again to answer ${can.length} of them` : "Probe again"), el("button", { class: "b", text: "Check for drift", onclick: () => act({ kind: "drift", id: S.id }) }))
        : el("p", { class: "soft", text: "This model is a file on this computer. Its weights are in the full profile." }),
      el("p", { id: "say", role: "status" }), el("div", { class: "acts" }, el("button", { class: "b", text: state.carried.includes(S.id) ? "Stop carrying it" : "Carry it", onclick: () => mll.carry(state.carried.includes(S.id) ? state.carried.filter((x) => x !== S.id) : state.carried.concat(S.id).slice(-6)) }), el("button", { class: "b", text: "Full profile", onclick: () => mll.open({ id: S.id }) }))));
}
async function act(a) { try { await mll.propose(a); $("say").textContent = "It's in the dock below: press Plan to see what it would send."; } catch (e) { $("say").textContent = e.message; } }
async function evidence(key) {
  S.why = S.why === key ? null : key;
  paint();
  if (!S.why) return;
  const id = S.id, r = await mll.read("evidence", { id }).catch((e) => ({ rows: [], error: e.message }));
  if (S.why !== key || S.id !== id) return;
  const rows = r.rows.filter((x) => x.field === key);
  $("ev").append(el("table", {}, rows.map((x) => el("tr", {}, el("td", {}, el("code", { text: x.source })), el("td", { text: text(x.value, 120) }), el("td", { text: Number(x.confidence).toFixed(2) }))), rows.length ? null : el("tr", {}, el("td", { text: r.error || "The stored evidence for it is further down than this page reads: see the full profile." }))));
}

// ---------------------------------------------------------------- which model
function picker() {
  const box = el("div", { class: "pick" }), list = el("ul", { id: "hits", hidden: true });
  const fill = () => {
    const q = $("find").value.trim().toLowerCase(), hit = S.models.filter((m) => !q || m.hay.includes(q)), first = state.carried.map((id) => S.models.find((m) => m.model_id === id)).filter((m) => m && hit.includes(m));
    clear(list).append(...Array.from(new Set(first.concat(hit))).slice(0, 12).map((m) => el("li", {}, el("button", { onclick: () => { list.hidden = true; go(m.model_id); } }, el("b", { text: m.label }), el("span", { text: host(m) + (first.includes(m) ? ", carried" : "") })))), hit.length > 12 ? el("li", { class: "soft", text: `${(hit.length - 12).toLocaleString("en")} more: type to narrow` }) : hit.length ? "" : el("li", { class: "soft", text: "No model matches." }));
    list.hidden = false;
  };
  box.append(el("input", { id: "find", type: "search", placeholder: `Open one of ${S.models.length.toLocaleString("en")} models`, "aria-label": "Open a model", oninput: fill, onfocus: fill, onkeydown: (ev) => { if (ev.key === "Escape") list.hidden = true; else if (ev.key === "Enter" && list.querySelector("button")) list.querySelector("button").click(); else if (ev.key === "ArrowDown" && list.querySelector("button")) { ev.preventDefault(); list.querySelector("button").focus(); } } }), list);
  box.addEventListener("focusout", (ev) => { if (!box.contains(ev.relatedTarget)) list.hidden = true; });
  list.addEventListener("keydown", (ev) => { const b = Array.from(list.querySelectorAll("button")), i = b.indexOf(document.activeElement); if (ev.key === "ArrowDown" || ev.key === "ArrowUp") { ev.preventDefault(); const n = b[i + (ev.key === "ArrowDown" ? 1 : -1)]; (n || $("find")).focus(); } else if (ev.key === "Escape") { list.hidden = true; } });
  return box;
}
let turn = 0;
async function go(id) {
  const mine = ++turn, m = await mll.read("model", { id });
  if (mine !== turn) return;                                 // a newer pick is on its way: this answer is stale
  const row = S.models.find((x) => x.model_id === id);
  Object.assign(S, { id, m, rows: read(m), host: host(m), label: row ? row.label : labelOf(m, m.model_hint), why: null });
  S.slot = Math.max(0, S.rows.findIndex((r) => r.at === "against"));
  mll.save({ id }).catch(() => {});
  paint();
}
function paint() { const old = $("find") ? $("find").value : ""; clear(document.querySelector(".stage")).append(ring(), side()); if ($("find")) $("find").value = old; }

async function load() {
  const [cat, tab] = await Promise.all([mll.read("models"), mll.read("table", { fields: ["target.model", "identity.name", "deployment.rogue_indicators"] })]);
  S.version = cat.version;
  S.models = cat.models.map((m) => { const [hint, name, odd] = tab.rows[m.model_id] || [], label = labelOf(m, name || hint); return Object.assign({ label, odd: Boolean(odd), hay: [label, m.location, m.model_id].join(" ").toLowerCase() }, m); });
}
async function start() {
  await load();
  if (!S.models.length) { document.body.append(el("main", { class: "empty" }, el("h1", { text: "The bench is empty" }), el("p", { text: "Probe an endpoint or scan a local model, and it lands here." }), el("button", { class: "b key", text: "New analysis", onclick: () => mll.open({ page: "new" }) }))); return mll.ready(); }
  document.body.append(el("main", {}, picker(), el("div", { class: "stage" })));
  const have = (id) => S.models.some((m) => m.model_id === id), kept = (state.saved || {}).id;
  await go([state.carried[state.carried.length - 1], kept].find((x) => x && have(x)) || (S.models.find((m) => m.odd) || S.models[0]).model_id);
  mll.ready();
  let was = state.carried.join();
  mll.on("change", async () => {
    if (state.version && state.version !== S.version) { await load(); if (have(S.id)) { const slot = S.slot, id = S.id; await go(id); if (S.id === id) choose(slot); } return; }
    if (was !== state.carried.join()) { was = state.carried.join(); paint(); }
  });
}
start();
