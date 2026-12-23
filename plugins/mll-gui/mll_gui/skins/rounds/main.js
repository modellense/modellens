// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// Rounds (mll-gui 0.55.0): mll's own triage list as a walk, worst first. One finding fills the page: what was said before or
// claimed, what mll found, and the three things to do about it. Looked-at marks stay in this browser. Only the skin API.
const { el, clear, text, state } = mll;
const $ = (id) => document.getElementById(id);
const S = { rows: [], i: 0, on: null, seen: {}, models: new Map(), table: {}, rules: {}, turn: 0, asked: new Set() };
const TIER = { 1: "Exposed", 2: "Measured", 3: "Claimed" };
const HEAD = {
  exposure: "A plugin reported an exposure",
  passthrough: "It behaves like another vendor's service", routing: "The router went somewhere you didn't ask for",
  drift: "It changed since your baseline", "drift (minor)": "Small changes since your baseline",
  listing_contradiction: "Its listing doesn't add up", price_below_reference: "It is listed below half the maker's price",
};
const FIELD = { system_fingerprint: "Its system fingerprint", server_header: "Its server", host_region: "Where it runs", sampling_control: "Sampling control", thinking_control: "Thinking control" };
const words = (f) => { const k = String(f || "").replace(/^\w+\./, ""); return FIELD[k] || (k[0] || "").toUpperCase() + k.slice(1).replace(/_/g, " "); };
const day = (d) => { const t = new Date(d); return d && !isNaN(t) ? t.toLocaleDateString("en-GB", { day: "numeric", month: "long" }) : ""; };
// a listing finding that contradicts something; mll keeps its notes on what it skipped or cut in the same field
const SAYS = /^(listed cutoff |listing (aliases the id|says expired) )/;
const kind = (r) => r.kinds[0] || "";
const hostOf = (m) => { try { return m.kind === "endpoint" ? new URL(m.location).host : "this computer"; } catch (e) { return "unknown host"; } };
function nameOf(r) {
  const [hint, name] = S.table[r.id] || [], m = S.models.get(r.id);
  return text(r.name || name || hint || (m ? "listing at " + hostOf(m) : r.id), 70);
}
const money = (v) => (v === null || v === undefined || v === "" ? "?" : "$" + String(v));

// the two sides of a finding: [label, value] twice, then the rest as sentences; nothing here is this page's own judgement
function sides(r, m) {
  const f = Object.fromEntries(m.fields.map((x) => [x.field, x.value])), k = kind(r), hint = nameOf(r);
  const ind = (f["deployment.rogue_indicators"] || []).filter((x) => x.kind === k && (k !== "listing_contradiction" || SAYS.test(x.text))), said = ind.map((x) => x.text).filter(Boolean);
  if (k.startsWith("drift") && Array.isArray(f["deployment.drift"]) && f["deployment.drift"].length) {
    const d = f["deployment.drift"].slice().sort((a, b) => (b.severity === "major") - (a.severity === "major")), one = d[0];
    return { a: ["At the baseline", one.before], b: ["Now" + (day(one.measured_at) ? ", " + day(one.measured_at) : ""), one.after], about: words(one.field), more: d.slice(1, 7).map((x) => [words(x.field), x.before, x.after]) };
  }
  if (k === "price_below_reference" && f["deployment.reference_price"]) {
    const a = f["deployment.reference_price"], b = f["deployment.listed_price"] || {};
    return { a: ["The maker charges", `${money(a.input)} in, ${money(a.output)} out`], b: ["This host lists", b.prompt !== undefined ? `${money(b.prompt)} in, ${money(b.completion)} out` : said[0] || "less than half"], about: "Price for a million tokens", more: [], say: said };
  }
  const other = { listing_contradiction: ["The listing is for", "mll found"], passthrough: ["The host serves", "mll recognised"], exposure: ["Where", "What happened"] }[k] || ["The host claims", "mll measured"];
  const notes = (f["deployment.listing_findings"] || []).filter((x) => SAYS.test(x)), found = said[0] || notes[0] || r.why.join("; ");
  return { a: [other[0], hint], b: [other[1], found], about: "", more: [], say: said.slice(1) };
}

const left = () => S.rows.filter((r) => S.seen[r.id] !== stamp(r)).length;
const stamp = (r) => r.date + "|" + r.kinds.join();        // a new finding on the same model is not "looked at"
function mark(on) {
  const r = S.on;
  if (on) S.seen[r.id] = stamp(r); else delete S.seen[r.id];
  mll.save({ seen: Object.fromEntries(Object.entries(S.seen).slice(-1000)) }).catch(() => {});
}
function next() {                                           // done with this one: on to the next that wasn't looked at
  if (!S.on) return;
  mark(true);
  for (let d = 1; d <= S.rows.length; d++) { const i = (S.i + d) % S.rows.length; if (S.seen[S.rows[i].id] !== stamp(S.rows[i])) return go(i); }
  paint(null);
}
const step = (d) => go(Math.min(S.rows.length - 1, Math.max(0, S.i + d)));
async function go(i) {
  S.i = i; S.on = null;                                      // until it is painted there is nothing to act on
  const turn = ++S.turn, r = S.rows[i];
  try { const m = await mll.read("model", { id: r.id }); if (turn === S.turn) paint(m); } catch (e) { if (turn === S.turn) paint(null, e.message); }
}
async function act(what) {
  const r = S.on, m = r && S.models.get(r.id);
  if (!r || m.kind !== "endpoint") return;
  try { await mll.propose({ kind: what, id: r.id }); $("say").textContent = "It's in the dock below: press Plan to see what it would send."; } catch (e) { $("say").textContent = e.message; }
}
function carry() { if (!S.on) return null; const id = S.on.id; return mll.carry(state.carried.includes(id) ? state.carried.filter((x) => x !== id) : state.carried.concat(id).slice(-6)); }

const key = (k) => el("kbd", { text: k });
const long = (v) => (String(text(v)).length > 60 ? " long" : String(text(v)).length > 26 ? " mid" : "");
function paint(m, error) {
  const page = clear($("page")), r = S.rows[S.i], n = left();
  S.on = m || error ? r : null;
  $("queue").replaceWith(queue());
  if (!m && !error) {
    page.append(el("section", { class: "end" }, el("h1", { text: "That's all of them" }), el("p", { text: `${S.rows.length} findings looked at. A model comes back here when its finding changes.` }), el("button", { class: "b", text: "Start over", onclick: () => { S.seen = {}; mll.save({ seen: {} }).catch(() => {}); go(0); } })));
    return;
  }
  const md = S.models.get(r.id), endpoint = md && md.kind === "endpoint";
  page.append(el("section", { class: "why t" + r.tier }, el("p", { class: "tier" }, `${TIER[r.tier] || "Finding"}, ${S.i + 1} of ${S.rows.length}`), el("h1", { id: "head", tabindex: "-1", text: HEAD[kind(r)] || words(kind(r)) }),
    el("p", { class: "who" }, el("b", { text: nameOf(r) }), el("span", { text: md ? hostOf(md) : "" })), r.kinds.length > 1 ? el("p", { text: "Also: " + r.kinds.slice(1).map((k) => (HEAD[k] || words(k)).toLowerCase()).join("; ") }) : null));
  const box = el("section", { class: "ba" });
  if (error) box.append(el("p", { text: "This model could not be read: " + error }));
  else {
    const s = sides(r, m);
    box.append(s.about ? el("h2", { text: s.about }) : "", el("div", { class: "side" }, el("p", { text: s.a[0] }), el("div", { class: "v old" + long(s.a[1]), text: text(s.a[1], 200) || "nothing" })), el("div", { class: "side" }, el("p", { text: s.b[0] }), el("div", { class: "v" + long(s.b[1]), text: text(s.b[1], 300) || "nothing" })),
      s.more.length ? el("table", {}, s.more.map((x) => el("tr", {}, el("th", { scope: "row", text: x[0] }), el("td", { text: text(x[1], 80) }), el("td", { text: text(x[2], 80) })))) : "", (s.say || []).length ? el("ul", {}, s.say.map((x) => el("li", { text: x }))) : "");
  }
  box.append(el("p", { class: "soft", text: `${S.rules[kind(r)] ? "Why it is here: " + S.rules[kind(r)].replace(/\s*\([^)]*\)/g, "") + ". " : ""}Confidence ${Number(r.confidence || 0).toFixed(2)}${day(r.date) ? ", " + day(r.date) : ""}.` }),
    el("div", { class: "acts" }, el("button", { class: "b go", onclick: next }, n > 1 || S.seen[r.id] === stamp(r) ? "Done, next " : "Done ", key("j")), endpoint ? el("button", { class: "b", onclick: () => act("drift") }, "Check for drift ", key("d")) : null, endpoint ? el("button", { class: "b", onclick: () => act("probe") }, "Probe again ", key("s")) : null,
      el("button", { class: "b", onclick: carry }, state.carried.includes(r.id) ? "Carried " : "Carry it ", key("c")), el("button", { class: "b", onclick: () => mll.open({ id: r.id }) }, "Full profile ", key("o"))), el("p", { id: "say", role: "status" }));
  page.append(box);
}
function queue() {
  const n = left(), nav = el("nav", { id: "queue", "aria-label": "Findings, worst first" }, el("p", { class: "count" }, el("b", { text: String(n) }), n === 1 ? " left to look at" : " left to look at"));
  const list = el("ol", {});
  S.rows.forEach((r, i) => list.append(el("li", {}, el("button", { class: S.seen[r.id] === stamp(r) ? "done" : "", "aria-current": i === S.i ? "step" : null, onclick: () => go(i) }, el("i", { class: "t" + r.tier }), el("span", {}, el("b", { text: nameOf(r) }), el("small", { text: (S.seen[r.id] === stamp(r) ? "looked at" : kind(r).replace(/_/g, " ")) }))))));
  nav.append(list);
  const was = document.querySelector("#queue ol"), top = was ? was.scrollTop : 0;
  Promise.resolve().then(() => { list.scrollTop = top; const on = list.querySelector("[aria-current]"); if (on) { const a = on.offsetTop - list.offsetTop; if (a < list.scrollTop || a > list.scrollTop + list.clientHeight - 60) list.scrollTop = a - 60; } });
  return nav;
}

async function load() {
  const [cat, tab, tri] = await Promise.all([mll.read("models"), mll.read("table", { fields: ["target.model", "identity.name", "deployment.listing_findings"] }), mll.read("triage")]);
  S.version = cat.version;
  S.models = new Map(cat.models.map((m) => [m.model_id, m]));
  S.table = tab.rows;
  S.rows = tri.rows.filter((r) => S.models.has(r.id)).map((r) => (((S.table[r.id] || [])[2] || []).some((x) => SAYS.test(x)) ? r : Object.assign({}, r, { kinds: r.kinds.filter((k) => k !== "listing_contradiction") }))).filter((r) => r.kinds.length);
  S.rules = Object.fromEntries((tri.rules || []).map((x) => [x.kind, x.rule]));
}
async function start() {
  S.seen = Object.assign({}, (state.saved || {}).seen);
  await load();
  if (!S.rows.length) {
    document.body.append(el("main", { class: "end" }, el("h1", { text: S.models.size ? "Nothing needs a look" : "No models to walk through yet" }),
      el("p", { text: S.models.size ? `mll found no contradiction, drift or exposure in ${S.models.size.toLocaleString("en")} models. A drift check can bring new ones here.` : "Probe an endpoint first. What doesn't add up shows up here." }), el("button", { class: "b", text: S.models.size ? "Open Monitor" : "New analysis", onclick: () => mll.open({ page: S.models.size ? "monitor" : "new" }) })));
    return mll.ready();
  }
  document.body.append(el("main", { id: "rounds" }, el("div", { id: "page" }), el("nav", { id: "queue" })));
  const first = S.rows.findIndex((r) => S.seen[r.id] !== stamp(r));
  if (first < 0) paint(null); else await go(first);
  mll.ready();
  document.addEventListener("keydown", (ev) => {
    if (ev.ctrlKey || ev.metaKey || ev.altKey || (ev.repeat && ev.key === "j")) return;
    const f = { j: next, ArrowDown: () => step(1), ArrowUp: () => step(-1), k: () => step(-1), s: () => act("probe"), d: () => act("drift"), c: carry, o: () => S.on && mll.open({ id: S.on.id }) }[ev.key];
    if (f) { ev.preventDefault(); f(); }
  });
  let was = state.carried.join();
  mll.on("change", async () => {
    if (state.version && state.version !== S.version) { const id = S.rows[S.i] && S.rows[S.i].id; await load(); if (S.rows.length) go(Math.max(0, S.rows.findIndex((r) => r.id === id))); return; }
    if (was !== state.carried.join()) { was = state.carried.join(); go(S.i); }
  });
}
start();
