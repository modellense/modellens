// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.26.1 (plan): the 0.26.0 Plan/Run button placed in a page, where the person
// already is, instead of a "(plan first)" button that opened Commands. Three flows over existing routes:
//   plan    request commands: Plan → Show plan → Run: N requests → Stop (Plan first off: Run now, the 0.26.0 server rule)
//   remove  stored profiles: Dry run → Show dry run → Remove N profiles (always two steps; whole catalogue: typed count)
//   step    flows whose review is drawn on the page (modify, edit search, directions, proxy): first step → Apply
//           (always two steps, never Run now)
// The flow (makeFlow) is DOM-free and node-tested with fake deps; `mount` draws one button, a status line, the warnings'
// ticks and a typed count inside its own host (no ids: two buttons on one page never share inputs, review m1). States are
// runbutton.js's `state`; arming, double click and key repeat are its rules. Plans and jobs go to the console exactly as
// Commands does, through the helpers advanced.js exports (shared, not copied). Review M1: a change in the watched form
// drops the token and the drawn review; the button is back at its first step.
//
// 0.49.0 (Free models, Watchlist): `inline: {detail}` keeps a plan flow where it was pressed: the button's words change
// in one spot, what it sends, warnings and refusals are drawn in `detail`, and the console only logs. The plan's requests
// and credentials are on screen in `detail`, which is what Run approves there (elsewhere: the open console entry).
// `rows` puts such a flow into a table's row: one main button, a "⋯" menu, the detail as a row under it.
(function (root) {
  "use strict";
  const M = root.MLL = root.MLL || {};
  const HAS_DOM = typeof document !== "undefined";

  function labelsOf(o) { return typeof o.labels === "function" ? o.labels() : (o.labels || null); }

  // why a request was refused, in one line: mll's own last "Error: …" line when there is one, else the server's text
  function refusalText(r) {
    const d = (r && r.data) || {};
    const own = String(d.stderr || "").split("\n").filter((l) => /^Error: /.test(l)).pop();
    return M.show(own ? own.slice(7) : d.error || "HTTP " + (r && r.status), 400);
  }
  // deps: {api, consoleEntry, consoleState, watchJob, adv (advanced.js exports), el, planFirst()}; o: the page's options
  function makeFlow(kind, o, deps) {
    const f = { kind, token: null, entry: null, doc: null, digest: null, count: 0, warnings: [], ticks: [], refused: false, armed: false,
                pending: null, job: null, check: null, whole: false, typed: "", msg: "", msgCls: "", gen: 0, view: null, skipping: false };
    const changed = () => { if (o.onChange) o.onChange(); };
    const say = (t, cls) => { f.msg = t || ""; f.msgCls = cls || ""; changed(); };
    const reset = () => { f.token = null; f.entry = null; f.doc = null; f.digest = null; f.count = 0; f.armed = false; f.refused = false; f.whole = false; f.typed = ""; f.view = null; };
    const A = deps.adv;
    const inline = Boolean(o.inline), quiet = inline ? { quiet: true } : undefined;
    const log = (e) => deps.consoleEntry(e, quiet);
    const words = (console_, row) => (inline ? row : console_);

    function input() {
      const cs = deps.consoleState ? deps.consoleState() : null;
      const e = cs && cs.entries ? cs.entries.find((x) => x.id === f.entry) : null;
      // 0.32.0: a plan that stopped on warnings has no token; its console entry counts as shown the same way
      const shown = inline ? Boolean(f.token || f.digest) : kind === "step" ? Boolean(f.token) : Boolean(A.confirmState(f.token || (f.digest ? "ticks" : null), cs, f.entry).enabled);
      const needTyped = (kind === "remove" && f.whole) || Boolean(kind === "step" && o.typedCount && f.token);
      const want = kind === "step" && o.typedCount ? String(o.typedCount()) : String(f.count);
      return { kind, labels: kind === "step" ? labelsOf(o) : null, running: typeof f.job === "string" && f.pending !== "keyless",
               pending: f.pending === "keyless" && typeof f.job !== "string" ? "keyless-wait" : f.pending,
               warnings: f.token ? [] : f.warnings, ticked: M.tickedCount(f.warnings, f.ticks),
               refused: f.refused, token: f.token, stale: Boolean(e && e.stale), shown, armed: f.armed,
               planFirst: deps.planFirst ? deps.planFirst() !== false : true, canSkip: kind === "plan" && o.canSkip !== false, doc: f.doc, digest: f.digest, count: f.count,
               typedNeeded: needTyped, typedOk: needTyped && f.typed.trim() === want };
    }

    function refused(r, title) {
      const e = log({ kind: "refusal", title, badge: "refused", node: A.errorNodes(deps.el, r), cmdline: (r.data && r.data.cmdline) || "" });
      f.refused = true;
      if (inline) f.entry = e.id;
      say(words("refused: see the console", "Refused: " + refusalText(r)), "bad");
    }

    async function follow(d, title) {
      f.job = d.job; f.pending = null; say(words("running: see the console", "Started; the result appears here."));
      let done;
      try { done = await deps.watchJob(d.job, d.cmdline, title, quiet); } catch (e) { if (inline) say("The run was lost: see the console.", "bad"); throw e; } finally { f.job = null; changed(); }
      say(done ? words("finished: the log is in the console", "Finished.") : "");
      if (o.onDone) { try { o.onDone(done); } catch (e) { /* a page's refresh never stops the button */ } }
      return done;
    }

    // review M1: a change in the watched form (or a new plan) forgets the token; the page clears its drawn review
    function stale() {
      // a change while a first step is still running makes its late result stale too
      if (f.pending === "plan" || f.pending === "keyless") {
        f.gen++;
        if (o.onStale) { try { o.onStale(); } catch (e) { /* never stops the button */ } }
        say("the form changed: press again when it is done", "warn");
        return true;
      }
      if (!f.token && !f.warnings.length && !f.refused) return false;
      reset(); f.warnings = []; f.ticks = []; f.gen++;
      if (o.onStale) { try { o.onStale(); } catch (e) { /* never stops the button */ } }
      say("");
      return true;
    }

    // ---------------------------------------------------------------- plan
    async function plan(skip, expect) {
      // 0.39.0 (review m1): a probe without its own body gets the Options default intensity (Free and Watchlist
      // "Probe this" draw the control in their strip and pass its value)
      const given = o.values();
      const values = !o.body && !o.ownIntensity && M.intensity ? M.intensity.withDefault(o.path, given) : given;
      if (!values) return { done: "none" };
      if (skip && M.intensity && M.intensity.stopsRunNow(given, values)) { skip = false; expect = undefined; }
      const acks = f.warnings.length ? f.ticks.slice() : [];
      reset(); f.warnings = []; f.ticks = []; f.msg = words("", "Planning…"); f.msgCls = "";
      const cmd = { path: o.path, label: o.path.join(" ") }, label = "mll " + o.path.join(" ");
      const gen = ++f.gen;
      f.pending = "plan"; f.skipping = skip === true; changed();
      let r;
      try {
        if (typeof o.body === "function") {
          // 0.37.0 (review minor): a page's own plan body (Probe all) on its own route; no keyless check
          r = await deps.api("POST", o.route || "/api/plan", A.withSkip(o.body(values, acks), skip, expect));
        } else if (o.path[0] === "probe") {
          const keySet = await A.keySet();
          const need = values.no_key !== true && keySet !== false && A.keylessStyle(values.style);
          if (need && !f.check) { f.pending = "keyless"; say(words("keyless check (no credentials): see the console", "Checking the endpoint without credentials first…")); }
          const watch = (id, cmdline, title) => { f.job = id; changed(); return deps.watchJob(id, cmdline, title, quiet); };
          const res = await A.keylessThenPlan(values, need, (check) => A.withSkip(A.planBody(cmd, values, acks, need, check), skip, expect),
            { api: deps.api, watchJob: watch, keylessResult: (started, kres) => log({ kind: "keyless", badge: kres.ok ? "ok" : "failed",
                title: "Keyless check result: " + M.show(started.location, 200), node: A.keylessNodes(deps.el, kres), cmdline: started.cmdline || "" }) },
            f.check);
          f.job = null; f.pending = "plan";
          if (res.refused) { refused(res.refused, res.title); return { done: "refused" }; }
          f.check = res.check;
          r = res.plan;
        } else {
          r = await deps.api("POST", "/api/plan", A.withSkip(A.planBody(cmd, values, acks), skip, expect));
        }
      } catch (e) { if (inline) say("The request failed: " + M.show((e && e.message) || "no reply", 200), "bad"); throw e; }
      finally { f.pending = null; f.job = null; f.skipping = false; changed(); }
      const d = r.data || {};
      // the form changed meanwhile; W1: a job the server already started is always logged and followed
      if (gen !== f.gen && d.ran !== true) { changed(); return { done: "stale" }; }
      const warnings = Array.isArray(d.warnings) ? d.warnings : [];
      if (warnings.length) { f.warnings = warnings; f.ticks = []; }
      if (r.status !== 200) {
        if (warnings.length && d.plan) {
          const e = log({ kind: "plan", title: "Plan: " + label + (warnings.length === 1 ? " (a warning to tick)" : " (warnings to tick)"), badge: "plan", node: A.planEntryNodes(deps.el, d), cmdline: d.cmdline || "" });
          // 0.32.0: the plan the ticks are for; the button runs it once every warning is ticked
          f.view = d;
          f.entry = e.id; f.doc = d.plan; f.digest = typeof d.plan_digest === "string" ? d.plan_digest : null;
          say(M.tickHint(warnings.length, deps.planFirst ? deps.planFirst() !== false : true));
          return { done: "warnings" };
        }
        refused(r, "Plan refused: " + label);
        return { done: "refused" };
      }
      const ran = d.ran === true;
      const e = log({ kind: "plan", title: "Plan: " + label + (ran ? " (run at once: Plan first is off)" : ""), badge: "plan",
                                    node: A.planEntryNodes(deps.el, d), cmdline: d.plan_cmdline || d.cmdline || "" });
      if (ran) { await follow(d, label); return { done: "ran" }; }
      if (d.token) { f.token = d.token; f.entry = e.id; f.doc = d.plan || null; f.view = d; say(words("nothing is sent until you press Run", "Nothing is sent until you press Run.")); }
      else {
        f.refused = true;
        if (inline) { const no = d.plan && d.plan.refused; say("Refused" + (no && no.reason ? ": " + M.show(no.reason, 300) : " at the plan; the console has the details."), "bad"); }
      }
      if (d.stopped) say("stopped at the plan: " + M.show(d.stopped, 300), "warn");
      changed();
      return { done: d.token ? "plan" : "refused" };
    }

    async function confirm(url, body, label) {
      if (inline ? !f.token : !A.confirmState(f.token, deps.consoleState(), f.entry).enabled) return { done: "disabled" };
      if (!input().typedOk && input().typedNeeded) return { done: "disabled" };
      reset(); f.pending = "run"; changed();
      let r;
      try { r = await deps.api("POST", url, body); } finally { f.pending = null; changed(); }
      if (r.status !== 200) { refused(r, (url === "/api/confirm" ? "Run refused: " : "Remove refused: ") + label); return { done: "refused" }; }
      await follow(r.data, label);
      return { done: "ran" };
    }
    function run() { return confirm("/api/confirm", { token: f.token }, "mll " + o.path.join(" ")); }

    // ---------------------------------------------------------------- remove
    async function dryRun() {
      const ids = o.modelIds();
      if (!ids || !ids.length) return { done: "none" };
      reset(); f.msg = "";
      const gen = ++f.gen;
      f.pending = "plan"; changed();
      let r;
      try { r = await deps.api("POST", "/api/remove/dry-run", { values: { model_ids: ids } }); } finally { f.pending = null; changed(); }
      if (gen !== f.gen) { changed(); return { done: "stale" }; }
      const d = r.data || {};
      if (r.status !== 200) { refused(r, "Removal refused"); return { done: "refused" }; }
      const e = deps.consoleEntry({ kind: "dryrun", title: "Dry run: remove " + d.count + " profile(s)", badge: "plan",
                                    node: A.dryRunNodes(deps.el, d), cmdline: d.cmdline || "" });
      if (!d.token) { f.refused = true; changed(); return { done: "refused" }; }
      f.token = d.token; f.entry = e.id; f.count = Number(d.count) || 0; f.whole = Boolean(d.whole_catalogue);
      say(f.whole ? "this removes the whole catalogue: type the number of profiles to confirm" : "dry run: nothing removed yet", f.whole ? "warn" : "");
      return { done: "dryrun" };
    }
    function remove() {
      const body = { token: f.token };
      if (f.whole) body.typed_count = f.typed;          // review M2: only what the person typed
      return confirm("/api/remove/confirm", body, "Remove");
    }

    // ---------------------------------------------------------------- step
    const ctl = { job: (id) => { f.job = typeof id === "string" ? id : null; changed(); }, say };
    async function first() {
      reset(); f.msg = "";
      f.pending = "plan"; changed();
      const gen = ++f.gen;
      let tok = null;
      try { tok = await o.first(ctl); } catch (e) { tok = null; } finally { f.pending = null; f.job = null; }
      if (gen !== f.gen) { changed(); return { done: "stale" }; }     // the form changed while the first step ran
      if (typeof tok === "string" && tok) f.token = tok; else f.refused = true;
      changed();
      return { done: f.token ? "first" : "refused" };
    }
    async function second() {
      const tok = f.token;
      if (!tok) return { done: "disabled" };
      if (input().typedNeeded && !input().typedOk) return { done: "disabled" };
      const typed = f.typed;
      reset(); f.pending = "run"; changed();
      try { await o.second(tok, ctl, typed); } finally { f.pending = null; f.job = null; changed(); }
      return { done: "second" };
    }

    const acts = kind === "plan" ? { plan: () => plan(false), skip: (st) => plan(true, st && st.expect ? f.digest : null), run }
      : kind === "remove" ? { plan: dryRun, run: remove } : { plan: first, run: second };

    function state() { return M.runButton.state(input()); }
    function press() {
      const st = state();
      if (st.disabled) return Promise.resolve({ done: "disabled" });
      if (st.action === "stop") { if (typeof f.job === "string" && deps.stopJob) deps.stopJob(f.job); return Promise.resolve({ done: "stop" }); }
      if (st.action === "show") { if (deps.show) deps.show(f.entry); return Promise.resolve({ done: "show" }); }
      const a = acts[st.action];
      return a ? a(st) : Promise.resolve({ done: "none" });
    }
    function tick(ids) { f.ticks = Array.from(new Set(ids || [])); f.armed = false; changed(); }   // 0.32.0 (review m4): re-arm
    function type(text) { f.typed = String(text === undefined || text === null ? "" : text); changed(); }
    function arm() { f.armed = true; changed(); }

    return { f, input, state, press, stale, tick, type, arm, acts };
  }

  // ---------------------------------------------------------------- the page
  const live = new Set();
  function repaintAll() { for (const c of Array.from(live)) { if (c.btn.isConnected) c.paint(); else live.delete(c); } }
  if (M.onConsoleChange) M.onConsoleChange(() => { if (HAS_DOM) repaintAll(); });
  if (M.runButton && M.runButton.onPlanFirstChange) M.runButton.onPlanFirstChange(() => { if (HAS_DOM) repaintAll(); });

  function pageDeps() {
    return { api: M.api, consoleEntry: M.consoleEntry, consoleState: M.consoleState, watchJob: M.watchJob, adv: M.advanced, el: M.el,
             planFirst: () => M.runButton.current(), stopJob: M.stopJob,
             show: (entry) => { if (M.openDrawer) M.openDrawer(); if (M.showHistoryTab) M.showHistoryTab("console"); if (M.showEntry && entry !== null) M.showEntry(entry); } };
  }

  // host: where the button goes; o: the flow's options plus {name (aria), prefix (text before it), watch: [nodes]}
  // what an inline plan will do, in one line: requests, where the key goes, cost
  function planSentence(d) {
    const doc = (d && d.plan) || {}, ts = doc.targets || [];
    const creds = Array.from(new Set(ts.map((t) => M.advanced.credText(t.credentials))));
    return "Sends " + M.runButton.requestsText(doc) + "; credentials: " + (creds.length ? creds.slice(0, 3).join(", ") + (creds.length > 3 ? ", and " + (creds.length - 3) + " more" : "") : "none")
      + (d && d.cost ? "; cost: " + d.cost : "") + ".";
  }
  function mount(kind, host, o) {
    const el = M.el;
    const btn = el("button", { type: "button", class: "primary" });
    const msg = el("span", { class: "status small step-msg", "aria-live": "polite" });
    const acks = el("div", { class: "step-acks", hidden: true });
    const typedBox = el("div", { class: "step-typed", hidden: true });
    const wrap = el("div", { class: "step-run" }, o.prefix ? el("span", { class: "step-prefix", text: o.prefix }) : null, btn, msg);
    const planBox = el("div", { class: "step-plan", hidden: true });
    if (o.inline) { host.append(btn); o.inline.detail.append(planBox, msg, acks, typedBox); }
    else host.append(wrap, acks, typedBox);
    let drawn = null;
    let flow = null, ackKey = "", typedKey = "";
    const c = { btn, host, paint: () => {} };
    flow = makeFlow(kind, Object.assign({}, o, { onChange: () => c.paint() }), pageDeps());
    c.flow = flow;
    c.paint = function () {
      const f = flow.f, inp = flow.input();
      const st = M.runButton.state(inp);
      // o.firstLabel/firstCls: the page's own word for the first step (the workspace's "Remove…"); later states are the button's
      if (o.firstLabel && (st.action === "plan" || (o.inline && st.action === "skip")) && !f.refused && !f.warnings.length) Object.assign(st, { label: o.firstLabel, cls: o.firstCls || st.cls });
      const had = document.activeElement === btn;
      M.runButton.paint(btn, st, () => flow.arm());
      // a disabled button loses the focus: in a row it comes back when the button works again, if nothing else took it
      if (o.inline) {
        if (had && btn.disabled) c.hold = true;
        else if (c.hold && !btn.disabled) { c.hold = false; if (!document.activeElement || document.activeElement === document.body) btn.focus({ preventScroll: true }); }
      }
      if (o.name) btn.setAttribute("aria-label", o.name + ": " + (btn.firstChild ? btn.firstChild.textContent : ""));
      msg.textContent = f.msg; msg.className = "status small step-msg" + (f.msgCls ? " " + f.msgCls : "");
      if (o.inline) {
        if (drawn !== f.view) {
          drawn = f.view;
          M.clear(planBox);
          if (drawn) planBox.append(el("p", { text: M.show(planSentence(drawn), 600) }),
            el("details", {}, el("summary", { text: "Full plan" }), M.advanced.planEntryNodes(el, drawn)),
            o.inline.cancel ? el("button", { type: "button", class: "small-btn", text: "Cancel", title: "Nothing is sent", onclick: () => { flow.stale(); btn.focus({ preventScroll: true }); } }) : null);
        }
        planBox.hidden = !drawn;
        msg.hidden = !f.msg;
        o.inline.detail.hidden = !drawn && !f.msg && !f.warnings.length && !o.inline.keep;
      }
      const ws = f.token ? [] : f.warnings;
      const key = ws.map((w) => M.ackId(w)).join("\n");
      if (key !== ackKey) {                       // redraw the ticks only when the warnings change (keeps focus)
        ackKey = key;
        M.clear(acks);
        acks.hidden = !ws.length;
        if (ws.length) {
          acks.append(el("p", { class: "small", text: M.tickHeading(ws.length) }));
          for (const w of ws) {
            const box = el("input", { type: "checkbox", class: "step-ack", "data-id": M.ackId(w) });
            box.addEventListener("change", () => flow.tick(Array.from(acks.querySelectorAll("input.step-ack")).filter((x) => x.checked).map((x) => x.getAttribute("data-id"))));
            acks.append(el("label", { class: "small pc-ack" }, box, " " + M.warningText(w, 600)));
          }
        }
      }
      const tk = inp.typedNeeded ? String(f.token) : "";
      if (tk !== typedKey) {
        typedKey = tk;
        M.clear(typedBox);
        typedBox.hidden = !tk;
        if (tk) {
          const n = kind === "step" && o.typedCount ? o.typedCount() : f.count;
          const input = el("input", { type: "text", class: "step-typed-in", autocomplete: "off", inputmode: "numeric",
                                      "aria-label": "type " + n + " to confirm" });
          input.addEventListener("input", () => flow.type(input.value));
          typedBox.append(el("label", { class: "small" }, "Type the number (" + n + ") to confirm ", input));
        }
      }
    };
    btn.addEventListener("click", (ev) => { if (M.runButton.pressOk(ev)) flow.press(); });
    for (const n of [].concat(o.watch || []).filter(Boolean)) {
      const drop = (ev) => { if (!btn.isConnected) return;          // a remounted page's old button stays out
        if (ev && ev.target && (acks.contains(ev.target) || typedBox.contains(ev.target))) return; flow.stale(); };
      n.addEventListener("input", drop);
      n.addEventListener("change", drop);
    }
    live.add(c);
    c.paint();
    return c;
  }

  const plan = (host, o) => mount("plan", host, o);
  const remove = (host, o) => mount("remove", host, o);
  const local = (host, o) => mount("step", host, o);

  // ---------------------------------------------------------------- a table's rows
  // spec of a row: {key, name, main: {text, title, path, values, prefix} | {none: true, text, title} | null, link (a node) | null,
  // probe: values | async () => values | null, items: [menu items]}. The cell is DOM-free (h is el or a fake).
  function rowCell(h, spec, i) {
    const m = spec.main;
    const main = m ? (m.none ? h("span", { class: "muted small needs-key", text: m.text, title: m.title })
      : h("button", { type: "button", "data-act": "main", "data-i": String(i), text: m.text, title: m.title, "aria-label": m.text + ": " + spec.name })) : (spec.link || null);
    const more = spec.probe || (spec.items && spec.items.length)
      ? h("button", { type: "button", class: "ra-more", "data-act": "menu", "data-i": String(i), "aria-haspopup": "menu", "aria-label": "More actions: " + spec.name, title: "More actions", text: "⋯" }) : null;
    return h("td", { class: "ra" }, h("div", { class: "ra-box" }, h("span", { class: "ra-main" }, main), h("span", { class: "ra-end" }, more)));
  }
  // `free check`'s own result line of a job ("free check: MODEL [source] provider: answered") → "answered"
  function checkResult(lines) {
    const hit = (lines || []).map((l) => String((l && l.t) || "")).filter((t) => /^free check: .*\] /.test(t)).pop();
    if (!hit) return "";
    const rest = hit.slice(hit.lastIndexOf("] ") + 2), at = rest.indexOf(": ");
    return at < 0 ? "" : rest.slice(at + 2);
  }
  // one per view: open flows and result notes by row key; a repaint of the table keeps them (attach puts them back)
  function rows(o) {
    const acts = new Map(), notes = new Map();
    let specs = [], table = null;
    const cellOf = (i) => (table ? table.querySelector("td.ra [data-i='" + i + "']") : null);
    const trOf = (i) => { const n = cellOf(i); return n ? n.closest("tr") : null; };
    const busy = (a) => Boolean(a.c.flow.f.job || a.c.flow.f.pending === "run" || a.c.flow.f.skipping);
    const idle = () => !document.activeElement || document.activeElement === document.body;
    const find = (key) => specs.findIndex((s) => s && s.key === key);

    function close(key, focus) {
      const a = acts.get(key);
      if (!a) return;
      a.c.flow.stale();
      acts.delete(key);
      const td = a.host.closest("td"), row = a.host.closest("tr"), i = find(key);
      a.tr.remove();
      if (row) row.classList.remove("ra-open");
      if (i < 0 || !td) return;
      td.replaceWith(rowCell(M.el, specs[i], i));       // the row's own buttons back
      const b = focus && cellOf(i);
      if (b) b.focus({ preventScroll: true });
    }
    function put(key) {                         // an open flow (or a note) into the row that is drawn now
      const i = find(key), tr = i < 0 ? null : trOf(i);
      if (!tr) return;
      const a = acts.get(key), n = notes.get(key);
      if (a) {
        const box = tr.querySelector(".ra-box");
        M.clear(box).append(a.host, a.x);
        tr.classList.add("ra-open");
        tr.after(a.tr);
        live.add(a.c); a.c.paint();             // away from the page it missed changes of Plan first
        if (a.last && a.last.isConnected && !a.last.disabled && idle()) a.last.focus({ preventScroll: true });     // W5
      } else if (n) {
        const line = M.el("tr", { class: "ra-detail ra-note" }, M.el("td", { colspan: String(tr.children.length) }, M.el("div", { class: "ra-panel", role: "status" },
          M.el("span", { class: n.cls, text: n.text }),
          n.entry ? M.el("button", { type: "button", class: "linkish", text: "Show log", onclick: () => pageDeps().show(n.entry) }) : null,
          M.el("button", { type: "button", class: "linkish", text: "Dismiss", onclick: () => { notes.delete(key); line.remove(); } }))));
        tr.after(line);
      }
    }
    function drop(key) {                        // a row's note, off the page and forgotten
      const tr = notes.has(key) && trOf(find(key)), n = tr && tr.nextElementSibling;
      if (n && n.classList.contains("ra-note")) n.remove();
      notes.delete(key);
    }
    function finished(key, kind, done) {
      const e = done && M.consoleState().entries.find((x) => x.jobId === done.job);
      const said = kind === "check" && e ? checkResult(e.lines) : "";
      const text = !done ? "The run was lost: see the console." : (kind === "check" ? "Check: " : "Probe: ") + (said || (done.exit === 0 && !done.stopped ? "finished" : M.show(done.meaning || "exit " + done.exit, 200)));
      const ok = Boolean(done && done.exit === 0 && !done.stopped);
      const a = acts.get(key);
      close(key, Boolean(a && a.host.contains(document.activeElement)));      // the row's own buttons back, whatever the view does next
      if (!(ok && kind === "check" && o.showsCheck && /answered$/.test(said))) notes.set(key, { text, cls: ok ? "ok" : "warn", entry: e ? e.id : null });
      put(key);
      if (o.onDone) o.onDone(key, kind, done);
    }
    function open(i, kind, values) {
      const spec = specs[i], tr = trOf(i);
      if (!spec || !tr) return null;
      for (const [k, a] of Array.from(acts)) {
        if (busy(a)) {                          // one run at a time: say so in the row that was pressed
          drop(spec.key);
          notes.set(spec.key, { text: "Not started: another row is still running. Press again when it is done.", cls: "warn", entry: null });
          put(spec.key);
          return null;
        }
        close(k);
      }
      drop(spec.key);
      const el = M.el, probe = kind === "probe";
      const ctl = probe && M.intensity ? M.intensity.node(el, { id: o.id + "-int", value: M.intensity.current() }) : null;
      const detail = el("div", { class: "step-detail" });
      const a = { host: el("span", { class: "ra-main" }), tr: null, c: null, x: null };
      a.x = el("span", { class: "ra-end" }, el("button", { type: "button", class: "ra-more", "aria-label": "Close: " + spec.name, title: "Close; nothing more is sent", text: "✕", onclick: () => { if (!busy(a)) close(spec.key, true); } }));
      a.tr = el("tr", { class: "ra-detail" }, el("td", { colspan: String(tr.children.length) }, el("div", { class: "ra-panel" },
        probe ? el("p", { class: "ra-head", text: "Probe " + spec.name }) : null,
        ctl ? el("div", { class: "field" }, el("label", { for: o.id + "-int", text: "--intensity N" }), ctl) : null, detail)));
      const vals = ctl ? () => M.intensity.withLevel(values, M.intensity.read(ctl.querySelector("select"))) : () => values;
      a.c = plan(a.host, { path: probe ? ["probe"] : spec.main.path, values: vals, ownIntensity: Boolean(ctl), watch: ctl ? [ctl] : [],
                           name: (probe ? "Probe " : spec.main.text + " ") + spec.name, inline: { detail }, onDone: (d) => finished(spec.key, kind, d) });
      const esc = (ev) => { if (ev.key === "Escape" && !busy(a)) { ev.preventDefault(); ev.stopPropagation(); close(spec.key, true); } };
      const seen = (ev) => { a.last = ev.target; };
      a.host.addEventListener("focusin", seen); a.tr.addEventListener("focusin", seen);
      a.host.addEventListener("keydown", esc); a.tr.addEventListener("keydown", esc);
      acts.set(spec.key, a);
      put(spec.key);
      a.c.btn.focus({ preventScroll: true });
      if (!probe) a.c.flow.press();             // planning sends nothing; with Plan first off this is Run now
      return a;
    }
    async function probe(key) {                 // by key: the table may have been drawn again since the menu opened
      const s = specs[find(key)], v = s && (typeof s.probe === "function" ? await s.probe() : s.probe), i = find(key);
      if (v && i >= 0) open(i, "probe", v);
    }
    function menu(i, node) {
      const s = specs[i], at = M.ctxMenu.anchorOf(node);
      M.ctxMenu.show(at[0], at[1], [s.probe ? { label: "Probe…", title: "Measures the model; choose how much, then Plan. The plan opens in this row.", run: () => probe(s.key) } : null].concat(s.items || []), { label: s.name });
    }
    function attach(t, list) {
      table = t; specs = list;
      t.addEventListener("click", (ev) => {
        const b = ev.target.closest("button[data-act]");
        if (!b) return;
        const i = Number(b.getAttribute("data-i"));
        if (b.getAttribute("data-act") === "menu") menu(i, b);
        else if (M.runButton.pressOk(ev)) open(i, "check", specs[i].main.values);
      });
      for (const [k, a] of Array.from(acts)) if (find(k) < 0 && !busy(a)) { a.c.flow.stale(); acts.delete(k); }
      for (const k of new Set([...acts.keys(), ...notes.keys()])) put(k);
    }
    return { attach, focus: (key) => { if (!idle()) return; const b = cellOf(find(key)); if (b) b.focus({ preventScroll: true }); } };
  }

  M.stepButton = { makeFlow, plan, remove, local, planSentence, rowCell, checkResult, rows };
  if (typeof module !== "undefined") module.exports = M.stepButton;
})(typeof window !== "undefined" ? window : globalThis);
