// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// Wire (mll-gui 0.55.0): the proxy as a strip chart, one lane a session. The pale part of a bar waits for the first byte,
// the bright part is the reply. mll keeps times, sizes and tool names, never the text. Uses only the skin API.
const { el, clear, text, state } = mll;
const $ = (id) => document.getElementById(id);
const INK = "#eef1f3", SOFT = "#a2abb2", GRID = "#22272b", BLUE = "#7cc7ff", AMBER = "#ffbf5e", RED = "#ff7a66";
const SPANS = [["1 minute", 60], ["5 minutes", 300], ["30 minutes", 1800], ["3 hours", 10800]], MAX_LANES = 6, KEEP = 20000, PAGE = 200;
const S = { run: null, why: "", sessions: [], shown: null, lanes: [], span: 60, frozen: null, pick: null, ends: [], up: "", say: "", busy: false };

const ms = (v) => (typeof v !== "number" ? "?" : v < 1000 ? Math.round(v) + " ms" : (v / 1000).toFixed(1) + " s");
const count = (n) => (n >= 1e6 ? (n / 1e6).toFixed(1) + "M" : n >= 1e4 ? Math.round(n / 1e3) + "k" : n >= 1e3 ? (n / 1e3).toFixed(1) + "k" : String(Math.round(n || 0)));
const when = (d) => { const t = new Date(d); return d && !isNaN(t) ? t.toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : ""; };
const live = () => Boolean(S.run && S.run.state === "running");
const bad = (r) => r.outcome !== "ok" && r.outcome !== "client_closed";
const repeats = (r) => r.tools.length > 0 && r.tools.every((t) => t.repeat);
const sorted = (a) => a.slice().sort((x, y) => x - y);
const edge = () => (S.frozen !== null ? S.frozen : live() && !S.shown ? Date.now() : Math.max(0, ...S.lanes.map((l) => (l.rows.length ? Math.max(...l.rows.slice(-20).map((r) => r.t + r.d)) : 0))) + S.span * 12);

// ---------------------------------------------------------------- what is on the wire
function wanted() {                                       // the running proxy's sessions, or a past one with those beside it
  if (live() && !S.shown) return Array.from(new Set([S.run.session].concat(S.run.served))).filter(Boolean).slice(0, MAX_LANES);
  const one = S.sessions.find((s) => s.id === S.shown) || S.sessions.slice().sort((a, b) => (a.started_at < b.started_at ? 1 : -1))[0];
  if (!one) return [];
  const a = Date.parse(one.started_at), beside = S.sessions.filter((s) => s !== one && s.upstream === one.upstream && Math.abs(Date.parse(s.started_at) - a) < 600000);
  return [one].concat(beside).slice(0, MAX_LANES).map((s) => s.id);
}
async function pull() {
  if (S.busy) return;
  S.busy = true;
  try {
    const was = live(), st = await mll.read("proxy.status");
    S.run = st.run; S.why = st.available ? "" : text(st.reason, 300);
    if (st.available) {
      if (!S.sessions.length || was !== live() || (live() && S.run.served.some((x) => !S.sessions.some((s) => s.id === x)))) S.sessions = (await mll.read("proxy.sessions")).sessions.filter((s) => s.requests || s.running_here);
      const ids = wanted();
      if (ids.join() !== S.lanes.map((l) => l.id).join()) S.lanes = ids.map((id) => S.lanes.find((l) => l.id === id) || { id, last: 0, rows: [] });
      await Promise.all(S.lanes.map(async (l) => {
        const r = await mll.read("proxy.requests", { session: l.id, after: l.last });
        l.more = r.rows.length >= PAGE;
        for (const x of r.rows) l.rows.push(Object.assign(x, { t: Date.parse(x.ts), d: x.ms || 0, w: Math.min(x.first_byte_ms === null ? x.ms || 0 : x.first_byte_ms, x.ms || 0), lane: l }));
        if (r.rows.length) { l.last = r.last; l.rows.sort((a, b) => a.t - b.t); l.rows.splice(0, Math.max(0, l.rows.length - KEEP)); loops(l); }
      }));
    }
    S.more = S.lanes.some((l) => l.more);
    S.say = S.more ? "Still reading this recording. The numbers grow until it's done." : "";
  } catch (e) { S.say = e.message; S.more = false; }
  S.busy = false;
  frame();
  if (S.more) pull();
}
function loops(l) {                                       // three or more replies in a row whose every tool call was made before. mll's report also keeps conversations
                                                          // apart, by a hash it never gives out, so its count can differ
  l.loops = [];
  let run = [];
  const end = () => { if (run.length > 2) l.loops.push(run); run = []; };
  for (const r of l.rows) { if (repeats(r)) run.push(r); else end(); }
  end();
}

// ---------------------------------------------------------------- the chart
function draw() {
  const cv = $("scope");
  if (!cv || !cv.clientWidth) return;
  const k = devicePixelRatio || 1, W = cv.clientWidth, H = cv.clientHeight, c = cv.getContext("2d");
  if (cv.width !== Math.round(W * k) || cv.height !== Math.round(H * k)) { cv.width = W * k; cv.height = H * k; }
  c.setTransform(k, 0, 0, k, 0, 0);
  c.clearRect(0, 0, W, H);
  const small = W < 560, L = small ? 76 : 150, at = edge(), px = (W - L - 8) / (S.span * 1000), X = (t) => W - 8 - (at - t) * px, n = Math.max(1, S.lanes.length), lh = (H - 30) / n;
  c.font = '13px "JetBrains Mono", monospace'; c.textBaseline = "alphabetic";
  const step = [10, 60, 300, 1800][SPANS.findIndex((x) => x[1] === S.span)] * (small ? 2 : 1);
  for (let s = 0; s <= S.span; s += step) {
    const x = X(at - s * 1000);
    c.fillStyle = GRID; c.fillRect(Math.round(x), 0, 1, H - 26);
    if (x > L + 14 && s) { c.fillStyle = SOFT; c.textAlign = "center"; c.fillText(s < 60 ? s + " s" : s < 3600 ? s / 60 + " min" : s / 3600 + " h", x, H - 8); }
  }
  c.fillStyle = SOFT; c.textAlign = "right"; c.fillText(live() && !S.shown && S.frozen === null ? "now" : "end", W - 8, H - 8);
  S.hits = [];
  S.lanes.forEach((l, i) => {
    const y = i * lh, bh = Math.min(38, lh * .38), by = y + lh / 2 - bh / 2 + 8;
    if (i) { c.fillStyle = "#2c3236"; c.fillRect(0, Math.round(y), W, 1); }
    c.textAlign = "left"; c.fillStyle = INK; c.font = '600 15px "Space Grotesk", sans-serif'; c.fillText(cut(c, l.id, L - 14), 4, by + bh / 2 + (small ? 5 : 0));
    const lastRow = l.rows[l.rows.length - 1];
    if (!small && lastRow) { c.fillStyle = SOFT; c.font = '13px "Space Grotesk", sans-serif'; c.fillText(cut(c, lastRow.model || "", L - 14), 4, by + bh / 2 + 18); }
    c.save(); c.beginPath(); c.rect(L, 0, W - L, H); c.clip();
    const inLoop = new Set((l.loops || []).flat());
    for (const r of l.rows) {
      const a = X(r.t), b = X(r.t + r.w), e = Math.max(a + 2, X(r.t + r.d));
      if (e < L || a > W) continue;
      c.fillStyle = bad(r) ? RED : inLoop.has(r) ? AMBER : BLUE;
      c.globalAlpha = .34; c.fillRect(a, by, Math.max(1, b - a), bh); c.globalAlpha = 1; c.fillRect(Math.min(b, e - 1.5), by, Math.max(1.5, e - b - 1), bh);
      if (r === S.pick) { c.strokeStyle = "#fff"; c.lineWidth = 2; c.strokeRect(a - 3, by - 4, e - a + 6, bh + 8); }
      S.hits.push([a - 3, e + 3, y, y + lh, r]);
    }
    for (const lp of l.loops || []) {
      const a = X(lp[0].t), z = lp[lp.length - 1], e = X(z.t + z.d);
      if (e < L || a > W) continue;
      c.strokeStyle = AMBER; c.lineWidth = 1.5; c.beginPath(); c.moveTo(a, by - 7); c.lineTo(a, by - 12); c.lineTo(e, by - 12); c.lineTo(e, by - 7); c.stroke();
      const t = (small ? "" : "Repeated ") + lp.length + " times", flip = a > W - 130;
      c.fillStyle = AMBER; c.font = '13px "Space Grotesk", sans-serif'; c.textAlign = flip ? "right" : "left"; c.fillText(t, flip ? W - 10 : Math.max(a, L + 4), by - 18);
    }
    c.restore();
  });
}
function cut(c, s, w) { let t = text(s, 60); if (c.measureText(t).width <= w) return t; while (t.length > 1 && c.measureText(t + "…").width > w) t = t.slice(0, -1); return t + "…"; }

// ---------------------------------------------------------------- the numbers and the request
const inView = () => { const e = edge(), a = e - S.span * 1000; return S.lanes.flatMap((l) => l.rows.filter((r) => r.t + r.d >= a && r.t <= e)); };
function meters() {
  const rows = inView(), sum = (k) => rows.reduce((t, r) => t + (r[k] || 0), 0), fb = sorted(rows.map((r) => r.first_byte_ms).filter((v) => v !== null)), inn = sum("input_tokens"), err = rows.filter(bad).length, a = edge() - S.span * 1000;
  const lp = S.lanes.reduce((n, l) => n + (l.loops || []).filter((x) => x[x.length - 1].t >= a).length, 0);
  const m = [[rows.length, "requests"], [count(inn), "tokens in"], [count(sum("output_tokens")), "tokens out"], [inn ? Math.round(sum("cache_read_tokens") / inn * 100) + "%" : "0%", "read from cache"], [fb.length ? ms(fb[Math.floor((fb.length - 1) * .9)]) : "none", "first byte, slowest tenth"], [err, "failed", err ? "bad" : ""], [lp, lp === 1 ? "run of repeats" : "runs of repeats", lp ? "warn" : ""]];
  clear($("meters")).append(...m.map(([v, k, c]) => el("div", { class: c || "" }, el("b", { text: String(v) }), el("span", { text: k }))));
}
function detail() {
  const r = S.pick, box = clear($("detail"));
  if (!r) return box.append(el("h2", { text: "Pick a request" }), el("p", { class: "soft", text: "Click a bar, or use the arrow keys on the chart. The pale part is waiting for the first byte, the bright part is the reply arriving." }));
  const head = bad(r) ? (r.status ? "Failed with " + r.status : "Failed") : repeats(r) ? "A repeated tool call" : "Answered";
  const row = (k, v, c) => (v === "" || v === null || v === undefined ? null : el("div", {}, el("dt", { text: k }), el("dd", { class: c || "", text: text(v, 200) })));
  box.append(el("h2", { class: bad(r) ? "bad" : repeats(r) ? "warn" : "", text: head }), el("dl", {}, row("Session", r.lane.id), row("Asked for", r.model), r.reply_model && r.reply_model !== r.model ? row("Answered by", r.reply_model, "warn") : null, row("When", new Date(r.t).toLocaleTimeString("en-GB")),
    row("First byte", ms(r.first_byte_ms)), row("Whole reply", ms(r.d)), row("Tokens", r.usage_reported ? `${count(r.input_tokens)} in, ${count(r.output_tokens)} out${r.cache_read_tokens ? ", " + count(r.cache_read_tokens) + " from cache" : ""}` : "the host didn't say"),
    row("Tools", r.tools.map((t) => t.name + (t.repeat ? " (again)" : "")).join(", ")), row("Reason", r.reason), row("Path", `${r.method || ""} ${r.path || ""}`.trim())));
}
function frame() {                                        // everything around the chart; the chart itself moves on its own
  const on = live(), none = !S.lanes.length;
  $("wire").hidden = none; $("start").hidden = !none && !S.asking;
  const title = on && !S.shown ? (S.lanes.length === 1 ? "One session on the wire" : S.lanes.length + " sessions on the wire") : none ? "" : "Recorded " + when((S.sessions.find((s) => s.id === S.lanes[0].id) || {}).started_at);
  $("title").textContent = title;
  $("base").textContent = on && S.run.base_url ? S.run.base_url : "";
  $("baserow").hidden = !on;
  $("freeze").hidden = !on || Boolean(S.shown);
  $("freeze").textContent = S.frozen === null ? "Freeze" : "Back to now";
  $("onoff").textContent = on ? "Stop the proxy" : "Start the proxy";
  const pick = $("which"), opts = (on ? [["", "Live"]] : []).concat(S.sessions.slice().sort((a, b) => (a.started_at < b.started_at ? 1 : -1)).slice(0, 60).map((s) => [s.id, `${s.id}, ${when(s.started_at)}`]));
  const sig = JSON.stringify(opts);
  if (pick.dataset.sig !== sig) { pick.dataset.sig = sig; clear(pick).append(...opts.map(([v, t]) => el("option", { value: v, text: t }))); }
  pick.value = S.shown || (on ? "" : S.lanes.length ? S.lanes[0].id : "");
  $("say").textContent = S.say;
  if (none) begin();
  if (!none) { meters(); draw(); }
}
function begin() {
  const box = $("start");
  if (box.childNodes.length && !S.redo) return;
  S.redo = false;
  if (S.why) return clear(box).append(el("h1", { text: "The proxy isn't available" }), el("p", { text: S.why }));
  clear(box).append(el("h1", { text: S.lanes.length ? "Start the proxy" : live() ? "Waiting for the first request" : "Nothing on the wire" }), el("p", { text: "mll's proxy sits between your agent and its host. The agent keeps its own key and mll keeps times, sizes and tool names, never the text." }),
    live() ? el("p", {}, "Give your agent this address: ", el("code", { text: S.run.base_url || "" })) : el("div", { class: "go" }, el("label", {}, "Host", el("select", { id: "up" }, S.ends.map((n) => el("option", { value: n, text: n, selected: n === "openai" })))), el("button", { class: "b key", text: "Start the proxy", onclick: start })),
    el("p", { class: "soft" }, "For a host that isn't in this list, ", el("button", { class: "link", text: "start it from the Proxy page", onclick: () => mll.open({ page: "proxy" }) }), "."), el("p", { id: "ssay", role: "status" }));
}
async function start() { const n = $("up").value; try { await mll.propose({ kind: "proxy.start", endpoint: n }); $("ssay").textContent = "It's in the dock below: press Preview to see the command, then start it."; } catch (e) { $("ssay").textContent = e.message; } }
async function onoff() {
  if (!live()) { S.asking = S.redo = true; begin(); $("start").hidden = false; $("start").scrollIntoView(); return; }
  try { await mll.propose({ kind: "proxy.stop" }); S.say = "Stop is in the dock below."; } catch (e) { S.say = e.message; }
  $("say").textContent = S.say;
}
function select(r) { S.pick = r; detail(); draw(); }
function keys(ev) {
  const all = inView().sort((a, b) => a.t - b.t);
  if (!all.length) return;
  const i = all.indexOf(S.pick), l = S.pick ? S.lanes.indexOf(S.pick.lane) : 0;
  let to = null;
  if (ev.key === "ArrowLeft" || ev.key === "ArrowRight") { const mine = S.pick ? all.filter((r) => r.lane === S.pick.lane) : all, j = mine.indexOf(S.pick); to = j < 0 ? mine[mine.length - 1] : mine[Math.max(0, Math.min(mine.length - 1, j + (ev.key === "ArrowRight" ? 1 : -1)))]; }
  else if (ev.key === "ArrowUp" || ev.key === "ArrowDown") { const lane = S.lanes[Math.max(0, Math.min(S.lanes.length - 1, l + (ev.key === "ArrowDown" ? 1 : -1)))], mine = all.filter((r) => r.lane === lane), t = S.pick ? S.pick.t : edge(); to = mine.sort((a, b) => Math.abs(a.t - t) - Math.abs(b.t - t))[0]; }
  else return;
  ev.preventDefault();
  if (i < 0 && live() && S.frozen === null && !S.shown) hold(true);
  if (to) select(to);
}
function hold(on) { S.frozen = on ? Date.now() : null; frame(); }

function page() {
  document.body.append(el("main", {}, el("div", { id: "start", hidden: true }), el("div", { id: "wire", hidden: true },
    el("div", { class: "bar" }, el("h1", { id: "title" }), el("select", { id: "which", "aria-label": "Session", onchange: (ev) => { S.shown = ev.target.value || null; S.frozen = null; S.pick = null; detail(); pull(); } }),
      el("select", { "aria-label": "Time shown", onchange: (ev) => { S.span = Number(ev.target.value); mll.save({ span: S.span }).catch(() => {}); frame(); } }, SPANS.map(([n, v]) => el("option", { value: v, text: "Last " + n, selected: v === S.span }))),
      el("button", { id: "freeze", class: "b", onclick: () => hold(S.frozen === null) }), el("button", { id: "onoff", class: "b", onclick: onoff })),
    el("p", { id: "baserow", class: "soft" }, "Agents use ", el("code", { id: "base" })), el("div", { id: "meters" }),
    el("canvas", { id: "scope", tabindex: "0", role: "application", "aria-label": "Requests over time, one lane a session. Arrow keys pick a request; its details follow.", onkeydown: keys,
      onclick: (ev) => { const b = ev.target.getBoundingClientRect(), x = ev.clientX - b.left, y = ev.clientY - b.top, h = (S.hits || []).filter((q) => x >= q[0] && x <= q[1] && y >= q[2] && y < q[3]).pop(); if (h) select(h[4]); } }),
    el("section", { id: "detail", "aria-live": "polite" })), el("p", { id: "say", role: "status" })));
  detail();
}
async function boot() {
  const kept = Number((state.saved || {}).span);
  if (SPANS.some((x) => x[1] === kept)) S.span = kept;
  const st = await mll.read("stats").catch(() => null);
  S.ends = Object.keys((st && st.doc && st.doc.endpoints) || {}).sort();
  page();
  await pull();
  mll.ready();
  document.fonts.ready.then(draw);
  new ResizeObserver(draw).observe($("scope"));
  const calm = matchMedia("(prefers-reduced-motion: reduce)").matches ? 1000 : 100;
  setInterval(() => { if (!document.hidden && live() && !S.shown && S.frozen === null && S.lanes.length) draw(); }, calm);
  setInterval(() => { if (!document.hidden && live()) pull(); }, 1500);
  setInterval(() => { if (!document.hidden && !live()) pull(); }, 6000);
  mll.on("done", (d) => { if (d.kind.startsWith("proxy.")) { S.asking = false; S.redo = true; S.shown = null; S.frozen = null; pull(); } });
}
boot();
