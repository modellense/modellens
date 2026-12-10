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
(function (root) {
  "use strict";
  const M = root.MLL = root.MLL || {};
  const HAS_DOM = typeof document !== "undefined";

  function labelsOf(o) { return typeof o.labels === "function" ? o.labels() : (o.labels || null); }

  // deps: {api, consoleEntry, consoleState, watchJob, adv (advanced.js exports), el, planFirst()}; o: the page's options
  function makeFlow(kind, o, deps) {
    const f = { kind, token: null, entry: null, doc: null, digest: null, count: 0, warnings: [], ticks: [], refused: false, armed: false,
                pending: null, job: null, check: null, whole: false, typed: "", msg: "", msgCls: "", gen: 0 };
    const changed = () => { if (o.onChange) o.onChange(); };
    const say = (t, cls) => { f.msg = t || ""; f.msgCls = cls || ""; changed(); };
    const reset = () => { f.token = null; f.entry = null; f.doc = null; f.digest = null; f.count = 0; f.armed = false; f.refused = false; f.whole = false; f.typed = ""; };
    const A = deps.adv;

    function input() {
      const cs = deps.consoleState ? deps.consoleState() : null;
      const e = cs && cs.entries ? cs.entries.find((x) => x.id === f.entry) : null;
      // 0.32.0: a plan that stopped on warnings has no token; its console entry counts as shown the same way
      const shown = kind === "step" ? Boolean(f.token) : Boolean(A.confirmState(f.token || (f.digest ? "ticks" : null), cs, f.entry).enabled);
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
      deps.consoleEntry({ kind: "refusal", title, badge: "refused", node: A.errorNodes(deps.el, r), cmdline: (r.data && r.data.cmdline) || "" });
      f.refused = true;
      say("refused: see the console", "bad");
    }

    async function follow(d, title) {
      f.job = d.job; f.pending = null; say("running: see the console");
      let done;
      try { done = await deps.watchJob(d.job, d.cmdline, title); } finally { f.job = null; changed(); }
      say(done ? "finished: the log is in the console" : "");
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
      // "Probe this" draw the control in their strip and pass its value); a default of 2 or more stops at the plan
      const given = o.values();
      const values = !o.body && !o.ownIntensity && M.intensity ? M.intensity.withDefault(o.path, given) : given;
      if (!values) return { done: "none" };
      if (skip && M.intensity && M.intensity.stopsRunNow(given, values)) { skip = false; expect = undefined; }
      const acks = f.warnings.length ? f.ticks.slice() : [];
      reset(); f.warnings = []; f.ticks = []; f.msg = "";
      const cmd = { path: o.path, label: o.path.join(" ") }, label = "mll " + o.path.join(" ");
      const gen = ++f.gen;
      f.pending = "plan"; changed();
      let r;
      try {
        if (typeof o.body === "function") {
          // 0.37.0 (review minor): a page's own plan body (Probe all) on its own route; no keyless check
          r = await deps.api("POST", o.route || "/api/plan", A.withSkip(o.body(values, acks), skip, expect));
        } else if (o.path[0] === "probe") {
          const keySet = await A.keySet();
          const need = values.no_key !== true && keySet !== false && A.keylessStyle(values.style);
          if (need && !f.check) { f.pending = "keyless"; say("keyless check (no credentials): see the console"); }
          const watch = (id, cmdline, title) => { f.job = id; changed(); return deps.watchJob(id, cmdline, title); };
          const res = await A.keylessThenPlan(values, need, (check) => A.withSkip(A.planBody(cmd, values, acks, need, check), skip, expect),
            { api: deps.api, watchJob: watch, keylessResult: (started, kres) => deps.consoleEntry({ kind: "keyless", badge: kres.ok ? "ok" : "failed",
                title: "Keyless check result: " + M.show(started.location, 200), node: A.keylessNodes(deps.el, kres), cmdline: started.cmdline || "" }) },
            f.check);
          f.job = null; f.pending = "plan";
          if (res.refused) { refused(res.refused, res.title); return { done: "refused" }; }
          f.check = res.check;
          r = res.plan;
        } else {
          r = await deps.api("POST", "/api/plan", A.withSkip(A.planBody(cmd, values, acks), skip, expect));
        }
      } finally { f.pending = null; f.job = null; changed(); }
      if (gen !== f.gen) { changed(); return { done: "stale" }; }      // the form changed meanwhile
      const d = r.data || {};
      const warnings = Array.isArray(d.warnings) ? d.warnings : [];
      if (warnings.length) { f.warnings = warnings; f.ticks = []; }
      if (r.status !== 200) {
        if (warnings.length && d.plan) {
          const e = deps.consoleEntry({ kind: "plan", title: "Plan: " + label + (warnings.length === 1 ? " (a warning to tick)" : " (warnings to tick)"), badge: "plan", node: A.planEntryNodes(deps.el, d), cmdline: d.cmdline || "" });
          // 0.32.0: the plan the ticks are for; the button runs it once every warning is ticked
          f.entry = e.id; f.doc = d.plan; f.digest = typeof d.plan_digest === "string" ? d.plan_digest : null;
          say(M.tickHint(warnings.length, deps.planFirst ? deps.planFirst() !== false : true));
          return { done: "warnings" };
        }
        refused(r, "Plan refused: " + label);
        return { done: "refused" };
      }
      const ran = d.ran === true;
      const e = deps.consoleEntry({ kind: "plan", title: "Plan: " + label + (ran ? " (run at once: Plan first is off)" : ""), badge: "plan",
                                    node: A.planEntryNodes(deps.el, d), cmdline: d.plan_cmdline || d.cmdline || "" });
      if (ran) { await follow(d, label); return { done: "ran" }; }
      if (d.token) { f.token = d.token; f.entry = e.id; f.doc = d.plan || null; say("nothing is sent until you press Run"); }
      else f.refused = true;
      if (d.stopped) say("stopped at the plan: " + M.show(d.stopped, 300), "warn");
      changed();
      return { done: d.token ? "plan" : "refused" };
    }

    async function confirm(url, body, label) {
      if (!A.confirmState(f.token, deps.consoleState(), f.entry).enabled) return { done: "disabled" };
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
  function mount(kind, host, o) {
    const el = M.el;
    const btn = el("button", { type: "button", class: "primary" });
    const msg = el("span", { class: "status small step-msg", "aria-live": "polite" });
    const acks = el("div", { class: "step-acks", hidden: true });
    const typedBox = el("div", { class: "step-typed", hidden: true });
    const wrap = el("div", { class: "step-run" }, o.prefix ? el("span", { class: "step-prefix", text: o.prefix }) : null, btn, msg);
    host.append(wrap, acks, typedBox);
    let flow = null, ackKey = "", typedKey = "";
    const c = { btn, host, paint: () => {} };
    flow = makeFlow(kind, Object.assign({}, o, { onChange: () => c.paint() }), pageDeps());
    c.flow = flow;
    c.paint = function () {
      const f = flow.f, inp = flow.input();
      const st = M.runButton.state(inp);
      // o.firstLabel/firstCls: the page's own word for the first step (the workspace's "Remove…"); later states are the button's
      if (o.firstLabel && st.action === "plan" && !f.refused && !f.warnings.length) Object.assign(st, { label: o.firstLabel, cls: o.firstCls || st.cls });
      M.runButton.paint(btn, st, () => flow.arm());
      if (o.name) btn.setAttribute("aria-label", o.name + ": " + (btn.firstChild ? btn.firstChild.textContent : ""));
      msg.textContent = f.msg; msg.className = "status small step-msg" + (f.msgCls ? " " + f.msgCls : "");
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

  M.stepButton = { makeFlow, plan, remove, local };
  if (typeof module !== "undefined") module.exports = M.stepButton;
})(typeof window !== "undefined" ? window : globalThis);
