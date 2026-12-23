// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// Loom (mll-gui 0.55.0): the whole catalogue as threads across four measurements. Equal steps are one ribbon, as wide as
// it has models; a model that contradicts itself is always its own thread. Uses only the skin API (docs/skins.md).
const { el, svg, clear, text, state } = mll;
const $ = (id) => document.getElementById(id);
const FIELDS = ["target.model", "identity.name", "identity.vendor", "identity.family", "deployment.auth", "deployment.keyless_chat", "deployment.service",
  "deployment.gateway", "deployment.context_length", "deployment.listed_tokenizer", "deployment.reference_model",
  "deployment.price_ratio", "deployment.rogue_indicators", "deployment.listing_findings", "deployment.drift", "deployment.drift_checked_at",
  "training.knowledge_cutoff", "deployment.upstream_providers"];
const NONE = "not measured", OTHER = "others", MAX_NODES = 11, ROWS = 60;
const S = { models: [], cols: ["host", "maker", "access", "api"], hold: [], odd: false, find: "", sel: null, rows: ROWS };

const num = (n) => Number(n).toLocaleString("en");
function host(m) { try { return m.kind === "endpoint" ? new URL(m.location).host : "this computer"; } catch (e) { return NONE; } }
function maker(f) {
  const ref = f["deployment.reference_model"], hint = f["target.model"] || "";
  if (ref && ref.ref_id && ref.ref_id.includes("/")) return ref.ref_id.split("/")[0].toLowerCase();
  if (hint.includes("/")) return hint.replace(/^.*?:\/\//, "").split("/")[0].toLowerCase();
  return f["identity.vendor"] ? String(f["identity.vendor"]).toLowerCase() : null;
}
function price(f) {
  const r = f["deployment.price_ratio"], v = r && typeof r.input === "number" ? r.input : null;
  return v === null ? null : v < .5 ? "below half" : v < .95 ? "cheaper" : v <= 1.05 ? "the same" : "dearer";
}
function context(f) {
  const v = f["deployment.context_length"];
  return typeof v !== "number" ? null : v < 33000 ? "up to 32k" : v < 140000 ? "up to 128k" : v < 300000 ? "up to 256k" : "larger";
}
// what can be a column: label, and the group a model falls in (null: nobody measured it)
const COLS = {
  host: ["Host", (m) => m.host], maker: ["Maker of the listed model", (m) => maker(m.f)],
  access: ["Chat without a key", (m) => (m.f["deployment.keyless_chat"] || {}).outcome || null],
  auth: ["Listing", (m) => m.f["deployment.auth"]], api: ["Service behind it", (m) => m.f["deployment.service"]],
  gateway: ["Gateway", (m) => m.f["deployment.gateway"]], price: ["Price against the maker's", (m) => price(m.f)],
  tokl: ["Tokenizer it claims", (m) => m.f["deployment.listed_tokenizer"]],
  family: ["Family measured", (m) => m.f["identity.family"]], context: ["Context length", (m) => context(m.f)],
  cutoff: ["Knowledge cutoff", (m) => m.f["training.knowledge_cutoff"]],
  drift: ["Drift", (m) => (m.f["deployment.drift"] ? "changed" : m.f["deployment.drift_checked_at"] ? "no change" : null)],
  odd: ["Contradiction", (m) => (m.why.length ? m.why[0][0] : "none found")],
};
// a listing finding that contradicts something; mll keeps its notes on what it skipped or cut in the same field
const SAYS = /^(listed cutoff |listing (aliases the id|says expired) )/;
// a contradiction is a stored measurement against a claim, never this page's opinion
function why(f) {
  const out = (f["deployment.rogue_indicators"] || []).filter((x) => x.kind !== "listing_contradiction" || SAYS.test(x.text)).map((x) => [String(x.kind || "indicator").replace(/_/g, " "), x.text || ""]);
  for (const x of f["deployment.listing_findings"] || []) if (SAYS.test(x) && !out.some((o) => o[1] === x)) out.push(["listing", x]);
  if (f["deployment.drift"]) out.push(["drift", f["deployment.drift"].length + " measurements changed since the baseline"]);
  if (price(f) === "below half" && !out.some((x) => x[0] === "price below reference")) out.push(["price", "listed below half the maker's own price"]);
  return out;
}
const group = (m, col) => { const v = COLS[col][1](m); return v === null || v === undefined || v === "" ? NONE : text(v, 60); };

function shown() {
  const q = S.find.trim().toLowerCase();
  return S.models.filter((m) => (!S.odd || m.why.length) && (!q || m.hay.includes(q)) && S.hold.every(([c, g]) => group(m, c) === g));
}

// ---------------------------------------------------------------- the weave
const seen = () => (innerWidth < 600 ? S.cols.slice(0, 2) : S.cols);      // a phone has room for two
function layout(list, W, H) {
  const right = innerWidth < 600 ? 150 : 190, n = seen().length, x = seen().map((_, i) => 6 + i * (W - right - 12) / (n - 1)), gap = 7;
  const nodes = seen().map((c) => {
    const by = new Map();
    for (const m of list) { const g = group(m, c); by.set(g, (by.get(g) || 0) + 1); }
    const all = Array.from(by).filter(([g]) => g !== NONE).sort((a, b) => b[1] - a[1] || (a[0] < b[0] ? -1 : 1));
    const keep = all.length > MAX_NODES ? all.slice(0, MAX_NODES - 1) : all, rest = all.slice(keep.length);
    const rows = keep.map(([g, k]) => ({ g, k }));
    if (rest.length) rows.push({ g: OTHER, k: rest.reduce((a, r) => a + r[1], 0), label: rest.length + " " + OTHER });
    if (by.has(NONE)) rows.push({ g: NONE, k: by.get(NONE) });
    return { rows, map: new Map(rows.flatMap((r) => (r.g === OTHER ? rest.map(([g]) => [g, r]) : [[r.g, r]]))) };
  });
  for (const col of nodes) {
    const room = H - gap * (col.rows.length - 1), min = 13, big = col.rows.filter((r) => r.k / list.length * room > min), fixed = (col.rows.length - big.length) * min;
    const unit = (room - fixed) / Math.max(1, big.reduce((a, r) => a + r.k, 0));
    let y = 0;
    for (const r of col.rows) { r.h = big.includes(r) ? Math.max(min, r.k * unit) : min; r.y = y; y += r.h + gap; r.out = 0; r.in = 0; }
  }
  return { x, nodes, right };
}
function draw() {
  const box = $("web"), W = box.clientWidth, H = Math.max(380, box.clientHeight || 0), list = S.list = shown();
  if (!W) return;
  clear(box);
  if (!list.length) { box.append(el("p", { class: "none", text: "No model matches." }), el("button", { class: "b", text: "Show all models", onclick: reset })); return paintSide(); }
  const { x, nodes } = layout(list, W, H - 6), root = svg("svg", { width: W, height: H, viewBox: `0 -3 ${W} ${H}`, role: "group", "aria-label": "Models as threads across four measurements" });
  const gAll = svg("g", { class: "ribbons" }), gOdd = svg("g", { class: "odds" + (list.length > 120 ? " many" : "") }), gNode = svg("g", {});
  const node = (i, m) => nodes[i].map.get(group(m, seen()[i]));
  for (let i = 0; i < seen().length - 1; i++) {
    const pairs = new Map();
    for (const m of list) { const a = node(i, m), b = node(i + 1, m); let row = pairs.get(a); if (!row) pairs.set(a, row = new Map()); let p = row.get(b); if (!p) row.set(b, p = []); p.push(m); }
    for (const a of nodes[i].rows) for (const b of nodes[i + 1].rows) {
      const p = pairs.get(a) && pairs.get(a).get(b);
      if (!p) continue;
      const ha = p.length / a.k * a.h, hb = p.length / b.k * b.h, y1 = a.y + a.out, y2 = b.y + b.in, x1 = x[i] + 5, x2 = x[i + 1] - 1, mid = (x1 + x2) / 2;
      a.out += ha; b.in += hb;
      const none = a.g === NONE || b.g === NONE;
      gAll.append(svg("path", { class: "r" + (none ? " dim" : ""), "data-a": i + "|" + a.g, "data-b": (i + 1) + "|" + b.g,
        d: `M${x1} ${y1}C${mid} ${y1} ${mid} ${y2} ${x2} ${y2}V${y2 + hb}C${mid} ${y2 + hb} ${mid} ${y1 + ha} ${x1} ${y1 + ha}Z` }));
      p.forEach((m, k) => { if (m.why.length) { const p1 = y1 + (k + .5) / p.length * ha, p2 = y2 + (k + .5) / p.length * hb; (m.path = m.path && i ? m.path : [])[i] = [p1, p2]; } });
    }
  }
  // a contradicting model is one unbroken thread over the ribbons
  for (const m of list) {
    if (!m.why.length || !m.path) continue;
    let d = "";
    m.path.forEach(([a, b], i) => { const x1 = x[i] + 5, x2 = x[i + 1] - 1, mid = (x1 + x2) / 2; d += `${d ? "L" : "M"}${x1} ${a}C${mid} ${a} ${mid} ${b} ${x2} ${b}`; });
    gOdd.append(svg("path", { class: "o" + (S.sel === m.model_id ? " on" : ""), d, "data-id": m.model_id, onclick: () => pick(m.model_id) }, svg("title", { text: m.label + ": " + m.why[0].filter(Boolean).join(", ") })));
  }
  nodes.forEach((col, i) => col.rows.forEach((r) => {
    const held = S.hold.some(([c, g]) => c === seen()[i] && g === r.g), last = i === seen().length - 1, can = r.g !== OTHER, name = r.label || r.g;
    const room = Math.floor(((last ? W - x[i] : x[i + 1] - x[i]) - 62) / 7.6), short = name.length > room ? name.slice(0, Math.max(3, room - 1)) + "…" : name;
    gNode.append(svg("g", { class: "n" + (held ? " held" : "") + (r.g === NONE ? " no" : "") + (can ? "" : " still"), role: can ? "button" : null, tabindex: can ? "0" : null, "aria-pressed": can ? String(held) : null,
      "aria-label": `${COLS[seen()[i]][0]}: ${name}, ${num(r.k)} models`, onclick: can ? () => hold(seen()[i], r.g) : null, onkeydown: can ? (ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); hold(seen()[i], r.g); } } : null,
      onpointerenter: () => light(i + "|" + r.g), onpointerleave: () => light(null) },
      svg("rect", { x: x[i] - 1, y: r.y, width: 6, height: Math.max(2, r.h), rx: 1 }), svg("rect", { class: "hit", x: x[i] - 1, y: r.y - 3, width: Math.min(150, (last ? W - x[i] : x[i + 1] - x[i]) - 14), height: Math.max(r.h, 13) + 6 }),
      svg("rect", { class: "plate", x: x[i] + 8, y: r.y + r.h / 2 - 10, width: (short.length + String(num(r.k)).length) * 7.9 + 16, height: 20, rx: 3 }), svg("text", { x: x[i] + 13, y: r.y + r.h / 2 + 5 }, svg("tspan", { text: short }), svg("tspan", { class: "k", dx: 7, text: num(r.k) })), svg("title", { text: name + " · " + num(r.k) })));
  }));
  root.append(gAll, gOdd, gNode);
  box.append(root);
  paintSide();
}
function light(key) { for (const p of document.querySelectorAll(".r")) p.classList.toggle("lit", Boolean(key) && (p.getAttribute("data-a") === key || p.getAttribute("data-b") === key)); }
function hold(col, g) {
  const at = S.hold.findIndex((h) => h[0] === col && h[1] === g);
  if (at >= 0) S.hold.splice(at, 1); else S.hold = S.hold.filter((h) => h[0] !== col).concat([[col, g]]);
  S.rows = ROWS; keep(); paint();
}
function reset() { S.hold = []; S.odd = false; S.find = ""; $("find").value = ""; keep(); paint(); }
function pick(id) { S.sel = S.sel === id ? null : id; paint(); const n = document.querySelector(".row.on"); if (n) n.scrollIntoView({ block: "nearest" }); }
function keep() { mll.save({ cols: S.cols, hold: S.hold, odd: S.odd }).catch(() => {}); }

// ---------------------------------------------------------------- the side: what is on the loom, and two models side by side
function carry(id) { const c = state.carried; mll.carry(c.includes(id) ? c.filter((x) => x !== id) : c.concat(id).slice(-6)); }
function paintSide() {
  const box = clear($("list")), list = S.list.slice().sort((a, b) => (b.model_id === S.sel) - (a.model_id === S.sel) || b.why.length - a.why.length);
  for (const m of list.slice(0, S.rows)) {
    const held = state.carried.includes(m.model_id), on = S.sel === m.model_id;
    box.append(el("li", { class: "row" + (on ? " on" : "") }, el("button", { class: "t", "aria-expanded": String(on), onclick: () => pick(m.model_id) }, el("b", { text: m.label }), el("span", { text: m.host }),
      m.why.length ? el("span", { class: "why", text: m.why[0][0] + (m.why.length > 1 ? " and " + (m.why.length - 1) + " more" : "") }) : null),
      el("button", { class: "b small", "aria-pressed": String(held), text: held ? "Carried" : "Carry", "aria-label": (held ? "Stop carrying " : "Carry ") + m.label, onclick: () => carry(m.model_id) }),
      on ? el("div", { class: "more" }, m.why.map(([k, t]) => el("p", {}, el("b", { text: k }), " " + t)), m.why.length ? null : el("p", { text: "Nothing measured contradicts its claims." }),
        el("div", { class: "acts" }, m.kind === "endpoint" ? el("button", { class: "b", text: "Check for drift", onclick: () => act({ kind: "drift", id: m.model_id }) }) : null,
          el("button", { class: "b", text: "Models like it", onclick: () => { S.sel = null; S.odd = false; S.hold = S.cols.slice(0, 2).map((c) => [c, group(m, c)]); keep(); paint(); } }),
          el("button", { class: "b", text: "Full profile", onclick: () => mll.open({ id: m.model_id }) }))) : null));
  }
  if (S.list.length > S.rows) box.append(el("li", {}, el("button", { class: "b", text: `Show ${Math.min(ROWS, S.list.length - S.rows)} more of ${num(S.list.length)}`, onclick: () => { S.rows += ROWS; paintSide(); } })));
  const pair = state.carried.slice(-2).map((id) => S.models.find((m) => m.model_id === id)).filter(Boolean), cmp = clear($("cmp"));
  $("cmpbox").hidden = pair.length < 2;
  if (pair.length < 2) return;
  cmp.append(el("tr", {}, el("th", {}, el("span", { class: "sr", text: "Measurement" })), pair.map((m) => el("th", { scope: "col", text: m.label }))));
  let same = 0;
  for (const c of Object.keys(COLS)) {
    const [a, b] = pair.map((m) => group(m, c));
    if (a === b) { if (a !== NONE) same++; continue; }
    cmp.append(el("tr", {}, el("th", { scope: "row", text: COLS[c][0] }), [a, b].map((v) => el("td", { class: v === NONE ? "no" : "", text: v }))));
  }
  cmp.append(el("tr", {}, el("td", { colspan: "3", class: "no", text: `${same} other measurements are the same` })));
}
async function act(a) { try { await mll.propose(a); $("say").textContent = "It's in the dock below: press Plan to see what it would send."; } catch (e) { $("say").textContent = e.message; } }

function paint() {
  const odd = S.models.filter((m) => m.why.length).length, list = shown();
  const free = !S.hold.length && !S.odd && !S.find;
  $("title").textContent = free ? `${num(odd)} of ${num(S.models.length)} models don't add up` : `${num(list.length)} of ${num(S.models.length)} models`;
  $("odd").setAttribute("aria-pressed", String(S.odd));
  clear($("held")).append(...S.hold.map(([c, g]) => el("button", { class: "b small", title: "Let go", onclick: () => hold(c, g) }, COLS[c][0] + ": " + g + "  ×")), ...(free ? [] : [el("button", { class: "b small", text: "Show all", onclick: reset })]));
  const heads = clear($("cols"));
  S.cols.forEach((c, i) => {
    const got = S.models.filter((m) => group(m, c) !== NONE).length;
    heads.append(el("div", {}, el("select", { "aria-label": "Measurement " + (i + 1), onchange: (ev) => { const at = S.cols.indexOf(ev.target.value); if (at >= 0) S.cols[at] = c; S.cols[i] = ev.target.value; keep(); paint(); document.querySelectorAll("#cols select")[i].focus(); } },
      Object.entries(COLS).map(([k, [label]]) => el("option", { value: k, selected: k === c, text: label }))), el("p", { text: got === S.models.length ? "known for all" : `known for ${num(got)}` })));
  });
  draw();
}

async function load() {
  const [cat, tab] = await Promise.all([mll.read("models"), mll.read("table", { fields: FIELDS })]);
  S.version = cat.version;
  S.models = cat.models.map((m) => {
    const row = tab.rows[m.model_id] || [], f = Object.fromEntries(tab.fields.map((n, i) => [n, row[i] === undefined ? null : row[i]])), h = host(m);
    const label = m.name || f["identity.name"] || f["target.model"] || (m.kind === "file" ? String(m.location).split("/").pop() : "listing at " + h);
    return Object.assign({}, m, { f, host: h, label: text(label, 60), why: why(f), hay: [label, h, m.model_id, f["target.model"]].join(" ").toLowerCase() });
  });
}

async function start() {
  document.body.append(el("main", { class: "loom" },
    el("section", { class: "left" }, el("div", { class: "top" }, el("h1", { id: "title" }), el("button", { class: "b", id: "odd", "aria-pressed": "false", text: "Only these", onclick: () => { S.odd = !S.odd; S.rows = ROWS; keep(); paint(); } }),
      el("input", { id: "find", type: "search", placeholder: "Name, host or ID", "aria-label": "Find a model", oninput: (ev) => { S.find = ev.target.value; S.rows = ROWS; paint(); } })),
      el("div", { id: "held" }), el("div", { id: "cols" }), el("div", { id: "web" })),
    el("aside", { class: "side" }, el("p", { id: "say", role: "status" }), el("div", { id: "cmpbox", hidden: true }, el("h2", { text: "Where the two you carry differ" }), el("table", { id: "cmp" })), el("ul", { id: "list", "aria-label": "Models on the loom" }))));
  const k = state.saved || {};
  if (Array.isArray(k.cols) && k.cols.length === 4 && k.cols.every((c) => COLS[c])) { S.cols = k.cols; S.odd = k.odd === true; S.hold = (Array.isArray(k.hold) ? k.hold : []).filter((h) => Array.isArray(h) && COLS[h[0]]); }
  await load();
  if (!S.models.length) { clear(document.body).append(el("main", { class: "empty" }, el("h1", { text: "No models yet" }), el("p", { text: "The loom needs a few models to compare. Probe an endpoint or scan a local model first." }), el("button", { class: "b", text: "New analysis", onclick: () => mll.open({ page: "new" }) }))); return mll.ready(); }
  paint();
  mll.ready();
  let w = 0, h = 0;
  new ResizeObserver(() => { const b = $("web"); if (Math.abs(b.clientWidth - w) > 1 || Math.abs(b.clientHeight - h) > 1) { w = b.clientWidth; h = b.clientHeight; draw(); } }).observe($("web"));
  let was = state.carried.join();
  mll.on("change", async () => {
    if (state.version && state.version !== S.version) { await load(); paint(); } else if (was !== state.carried.join()) paintSide();
    was = state.carried.join();
  });
}
start().catch((e) => { throw e; });
