// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.26.0 (plan; review M1, m4-m6): one Plan/Run button for every plan
// flow. `state(s)` is pure (node-tested); `paint` writes it onto a <button>; the "Plan first" switch in the header
// (localStorage `mll-gui.plan-first`, "on"/"off" exactly; else the server's default; on until a 200 /api/start says off).
// Run is armed only after the CSS animation `run-arm` on the button's own span ends (no timers: the 0.9.0 rule).
(function (root) {
  "use strict";
  const M = root.MLL = root.MLL || {};
  const HAS_DOM = typeof document !== "undefined";
  const PF_KEY = "mll-gui.plan-first";

  function readPlanFirst(storage, serverDefault) {
    try {
      const v = storage ? storage.getItem(PF_KEY) : null;
      if (v === "on") return true;
      if (v === "off") return false;
    } catch (e) { /* the default below */ }
    return serverDefault !== false;             // review m6: unknown (no reply, 429, failure) = on
  }
  function writePlanFirst(storage, on) {
    try { storage.setItem(PF_KEY, on ? "on" : "off"); return true; } catch (e) { return false; }
  }

  // "12 requests", "12–20 requests", "12+ requests" over a plan's targets (as shell.planRequests)
  function requestsText(doc) {
    const ts = (doc && doc.targets) || [];
    if (!ts.length) return "no requests";
    let lo = 0, hi = 0, open = false;
    for (const t of ts) {
      lo += Number(t.requests_min) || 0;
      if (t.requests_max === null || t.requests_max === undefined) open = true; else hi += Number(t.requests_max) || 0;
    }
    const n = open ? lo + "+" : lo === hi ? String(lo) : lo + "–" + hi;
    return n + (n === "1" ? " request" : " requests");
  }
  function usd(v) {
    const x = Number(v);
    if (!Number.isFinite(x) || x < 0) return null;
    return "$" + (x === 0 ? "0" : x < 0.01 ? x.toPrecision(2) : x.toFixed(2));
  }
  // "about $0.02" / "about $0.01–$0.03" only when mll-cost priced the plan; "" otherwise (media, unpriced, no plugin)
  function costText(doc) {
    const c = doc && doc.plugins && doc.plugins.cost;
    if (!c || typeof c !== "object" || c.priced !== true || !Array.isArray(c.usd) || c.usd.length !== 2) return "";
    const lo = usd(c.usd[0]), hi = usd(c.usd[1]);
    if (lo === null || hi === null) return "";
    return "about " + (lo === hi ? lo : lo + "–" + hi);
  }

  function runLabel(s) {
    if (s.kind === "step") return stepLabels(s).run;
    if (s.kind === "remove") return "Remove " + (s.count === 1 ? "1 profile" : (Number(s.count) || 0) + " profiles");
    if (s.kind === "chat") return "Start chat";
    const cost = costText(s.doc);
    return "Run: " + requestsText(s.doc) + (cost ? ", " + cost : "");
  }

  // 0.26.1: a page's own two-step flow (modify, edit search, directions, proxy): its words, never Run now
  function stepLabels(s) {
    const l = (s && s.labels) || {};
    const w = (k, d) => (typeof l[k] === "string" && l[k] ? l[k] : d);
    return { first: w("first", "Dry run"), busy: w("busy", "Dry run…"), run: w("run", "Apply"), running: w("running", "Applying…"),
             again: w("again", "Dry run again"), cls: l.cls === "danger" ? "danger" : "primary" };
  }

  // s: {kind: "plan"|"remove"|"chat"|"step", labels (step only), running, pending: null|"plan"|"run"|"keyless"|"keyless-wait", warnings: [], ticked: n, refused, token,
  //     stale, shown, armed, planFirst, canSkip, doc, digest (0.32.0: the plan_digest of the plan whose warnings are ticked), count, typedNeeded, typedOk}
  // → {label, action: "plan"|"skip"|"run"|"show"|"stop"|"none", disabled, cls, confirm, arming, title, expect (0.32.0: send expect_plan)}
  function state(s) {
    s = s || {};
    const kind = s.kind === "remove" || s.kind === "chat" || s.kind === "step" ? s.kind : "plan";
    const L = kind === "step" ? stepLabels(s) : null;
    const out = (label, action, extra) => Object.assign({ label, action, disabled: false, cls: "primary", confirm: false,
                                                          arming: false, title: "" }, extra || {});
    if (s.running) return out("Stop", "stop", { cls: "", title: "stop the run this button started" });
    // Stop only once the keyless job's id is known ("keyless" with an id; "keyless-wait" before it)
    if (s.pending === "keyless") return out("Stop keyless check", "stop", { cls: "", title: "the keyless check sends no credentials" });
    if (s.pending) {
      const busy = s.pending === "keyless-wait" ? "Keyless check…" : L ? (s.pending === "run" ? L.running : L.busy)
        : s.pending === "run" ? (kind === "remove" ? "Removing…" : "Starting…") : kind === "remove" ? "Dry run…" : "Planning…";
      return out(busy, "none", { disabled: true });
    }
    const warnings = Array.isArray(s.warnings) ? s.warnings : [];
    const left = Math.max(0, warnings.length - (Number(s.ticked) || 0));
    if (warnings.length && !s.token) {
      const one = warnings.length === 1;      // 0.32.0 (owner): one warning reads singular
      if (left) return out(one ? "Tick the warning to run" : "Tick " + left + (left === 1 ? " warning" : " warnings") + " to run", "none",
                           { disabled: true, cls: "", title: one ? "the warning is in the form, under the plan" : "each warning is in the form, under the plan" });
      // 0.32.0 (core): every warning ticked → the same button runs, never "plan again"
      if (kind === "plan" && s.canSkip && s.planFirst === false) {
        return out("Run now", "skip", { cls: "warn", confirm: true,
                                        title: "plans again with your ticks and runs; a new or changed warning stops it" });
      }
      // a typed shell line never skips its plan (canSkip false) but may run the plan it showed (canRunSeen)
      if (kind === "plan" && (s.canSkip || s.canRunSeen) && s.doc && typeof s.digest === "string" && s.digest) {
        if (!s.shown) return out("Show plan", "show", { cls: "", title: "open the console on the plan you ticked" });
        const label = runLabel(Object.assign({}, s, { kind }));
        if (!s.armed) return out(label, "none", { disabled: true, cls: "primary", arming: true });
        return out(label, "skip", { cls: "primary", confirm: true, expect: true,
                                    title: "runs the plan you saw with your ticks; a changed plan or warning stops it" });
      }
      return out("Plan", "plan", { title: "plan again with the ticks" });
    }
    if (s.refused && !s.token) return out(L ? L.again : kind === "remove" ? "Dry run again" : "Plan again", "plan");
    if (s.token && !s.stale) {
      if (!s.shown && !L) return out(kind === "remove" ? "Show dry run" : "Show plan", "show",
                               { cls: "", title: "open the console on what this approves" });
      const label = runLabel(Object.assign({}, s, { kind }));
      const cls = L ? L.cls : kind === "remove" ? "danger" : "primary";
      if (!s.armed) return out(label, "none", { disabled: true, cls, arming: true });
      if ((kind === "remove" || L) && s.typedNeeded && !s.typedOk) return out(label, "none", { disabled: true, cls, title: L ? "type the number first" : "type the number of profiles first" });
      return out(label, "run", { cls, confirm: true });
    }
    if (L) return out(L.first, "plan", { title: "shows what would happen; nothing changes until you press " + L.run });
    if (kind === "remove") return out("Dry run", "plan", { title: "lists what would be removed; nothing is removed" });
    if (s.planFirst === false && s.canSkip) {
      return out(kind === "chat" ? "Start chat now" : "Run now", "skip", {
        cls: "warn", confirm: true,
        title: "Plan first is off: plans and runs in one click (the plan is logged in the console); any warning still stops it at the plan" });
    }
    return out("Plan", "plan", { title: "nothing is sent until you press Run" });
  }

  // a press that counts: never a double click's second click or a held key's repeat (review M1)
  function pressOk(ev) { return !(ev && (ev.detail > 1 || ev.repeat)); }

  // writes st onto btn; `onArm` runs once the arming animation ends
  function paint(btn, st, onArm) {
    if (!btn) return;
    if (!btn.mllRunKeys) {
      btn.mllRunKeys = true;
      btn.addEventListener("keydown", (ev) => { if (ev.repeat && (ev.key === "Enter" || ev.key === " ")) { ev.preventDefault(); ev.stopPropagation(); } });
    }
    while (btn.firstChild) btn.removeChild(btn.firstChild);
    btn.append(document.createTextNode(st.label));
    btn.disabled = Boolean(st.disabled);
    btn.className = st.cls || "";
    btn.classList.add("run-btn");
    btn.title = st.title || "";
    if (st.confirm) btn.setAttribute("data-confirm", "1"); else btn.removeAttribute("data-confirm");   // review m5
    btn.setAttribute("data-action", st.action);
    if (st.arming) {
      const arm = document.createElement("span");
      arm.className = "run-arm";
      arm.setAttribute("aria-hidden", "true");
      arm.addEventListener("animationend", (ev) => { if (ev.animationName === "run-arm" && onArm) onArm(); });
      btn.append(arm);
    }
  }

  // the Plan first switches (D5), in the header and in Settings → Running: one choice, same markup and keys as the Dark
  // switches; the warning colour when off
  const switches = () => (HAS_DOM ? ["top-planfirst", "planfirst-switch"].map((id) => document.getElementById(id)).filter(Boolean) : []);
  let planFirst = true, serverDefault;
  const listeners = [];
  function storage() { try { return root.localStorage; } catch (e) { return null; } }
  function current() { return planFirst; }
  // 0.34.2 (.3, review m4): the title of a menu, panel, key or multi-select action that
  // plans a request command, read from the switch when it is drawn (with Plan first off the action runs in one press)
  const RUN_AT_ONCE = "Runs at once (Plan first is off); stops at the plan on a warning or a large plan";
  function actionTitle(what) {
    return planFirst ? "Puts the " + what + " plan in the console; nothing is sent until you press Run there" : RUN_AT_ONCE;
  }
  function onPlanFirstChange(f) { if (typeof f === "function" && !listeners.includes(f)) listeners.push(f); }
  function paintSwitch() {
    for (const sw of switches()) {
      sw.setAttribute("aria-checked", planFirst ? "true" : "false");
      sw.setAttribute("data-off", planFirst ? "false" : "true");
      sw.title = planFirst ? "Plan first: on. Plan shows what would be sent; Run sends it."
        : "Plan first: off. Run now plans and runs in one click; it still stops at the plan on any warning.";
    }
  }
  function setPlanFirst(on, save) {
    planFirst = Boolean(on);
    if (save) writePlanFirst(storage(), planFirst);
    paintSwitch();
    for (const f of listeners) { try { f(planFirst); } catch (e) { /* a listener never stops the switch */ } }
  }
  function learnDefault(d) {                     // from a 200 /api/start reply
    serverDefault = d && d.plan_first === false ? false : true;
    setPlanFirst(readPlanFirst(storage(), serverDefault), false);
  }
  function init() {
    if (!HAS_DOM) return;
    planFirst = readPlanFirst(storage(), serverDefault);
    paintSwitch();
    for (const sw of switches()) sw.addEventListener("click", () => setPlanFirst(!planFirst, true));
  }

  // 0.37.0: the page's one storage handle for the run switches (Plan first; Probe all's Use my key,
  // kept by newanalysis.js through it: that script never names the storage itself)
  M.runButton = { storage, PF_KEY, readPlanFirst, writePlanFirst, requestsText, costText, runLabel, stepLabels, state, pressOk, paint, current,
                  onPlanFirstChange, actionTitle, RUN_AT_ONCE, setPlanFirst, learnDefault, init };
  if (typeof module !== "undefined") module.exports = M.runButton;
})(typeof window !== "undefined" ? window : globalThis);
