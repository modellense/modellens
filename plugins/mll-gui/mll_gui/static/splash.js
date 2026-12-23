// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.9.0: the start-up splash. Loaded in <head> without defer, right after
// theme.js: it decides synchronously whether this tab shows the overlay (sessionStorage key `mll-gui.splash`: absent →
// shown once and the key written; present → nothing; blocked or throwing storage → shown) and sets `splash` (and
// `splash-reduced` under prefers-reduced-motion) on <html> before the body is parsed. The sequence itself runs
// on CSS animations keyed to html.splash (splash.css); this script only reacts to their events (review M1: no clock of
// its own): the wordmark scramble on each iteration, the auto-dismiss and the 8 s deadline at their end, focus to the
// button when it rises, removal when the exit ends. The boot-log facts come from the page's own /api/start through one
// shared promise (`M.startInflight`, review m1) that the Advanced start page joins, never a second call; a late, failed
// or malformed reply only means fewer lines. Every text goes through textContent.
// 0.13.0: `replay` plays the overlay again from the header's brand
// button: a fresh clone of the pristine overlay (kept before the first mount, or the untouched #splash when this tab
// skipped the splash), the same `mount` and its handlers, the boot lines from the last good /api/start reply (never a
// second capture), sessionStorage never read or written, and focus back to the button at the end.
// 0.51.1: the line under the wordmark changes each time the splash plays (LINES below).
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};
  const KEY = "mll-gui.splash";
  const GLYPHS = "01#$%&*+<>/\\|=?ABCDEFabcdef";
  const LATE_MS = 3000;            // a reply landing later than this after DOMContentLoaded adds no line (S5)
  const MAX_TEXT = 64 * 1024;      // of the doctor text, read from its start
  const MAX_LINE = 72;             // characters per boot line; a longer one is cut and ends in …
  const LABEL_W = 12;
  // C0/C1 controls (tabs become spaces), zero-width and bidi characters, separators
  const CONTROLS = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f\u200b-\u200f\u2028\u2029\u202a-\u202e\u2066-\u2069\ufeff]/g;
  const MODIFIERS = new Set(["Shift", "Control", "Alt", "Meta", "CapsLock", "Dead", "Unidentified", "Process", "AltGraph", "Fn",
                             "FnLock", "NumLock", "ScrollLock", "Symbol", "SymbolLock", "Hyper", "Super", "OS", "Compose"]);
  const FKEY = /^F([1-9]|1[0-2])$/;
  // cli.doctor's lines: `  yes|no  <name> [<version>]` under Dependencies:, `  <status>   <name> <version> …` under Plugins:
  const DEP = /^ {2}(yes|no) +([A-Za-z_][\w.-]*)(?: +(\S+))?\s*$/;
  const PLUG = /^ {2}(\S+) +(\S+) +(\d[\w.+-]*)(?: .*)?$/;

  // ---- 0.51.1: the line under the wordmark, one per showing. [text] is mll's own; [text, author, source] is a quotation
  // with its source. Add none without one,
  // none over 12 words (three seconds to read it), and no other product's name.
  const LINES = [
    ["identify AI models from weights or live chat APIs"],
    ["press play on model forensics"],
    ["every model leaves fingerprints"],
    ["trust the weights, not the label"],
    ["put the model under the lens"],
    ["Know them and know yourself: a hundred battles, no peril.", "Sun Tzu", "The Art of War, ch. 3; mll's translation"],
    ["War is the way of deception.", "Sun Tzu", "The Art of War, ch. 1; mll's translation"],
    ["Security is a process, not a product.", "Bruce Schneier", "The Process of Security, 2000"],
    ["The important thing is not to stop questioning.", "Albert Einstein", "LIFE, 2 May 1955, p. 64"],
    ["… the new sights of Nature made me rejoice like a child.", "Marie Curie", "Pierre Curie, 1923, p. 162"],
    ["I propose to consider the question, ‘Can machines think?’", "Alan Turing",
     "Computing Machinery and Intelligence, 1950"],
    ["The first principle is that you must not fool yourself.", "Richard Feynman", "Cargo Cult Science, 1974"],
    ["You can't trust code that you did not totally create yourself.", "Ken Thompson", "Reflections on Trusting Trust, 1984"],
    ["Essentially, all models are wrong, but some are useful.", "George Box",
     "Box & Draper, Empirical Model-Building and Response Surfaces, 1987, p. 424"],
    ["You see, but you do not observe.", "Sherlock Holmes", "Arthur Conan Doyle, A Scandal in Bohemia, 1891"],
  ];
  // a shuffled round: every line once before any repeats, and a new round never opens with the line just shown
  let round = [], lastLine = null;
  function nextLine(rand) {
    const r = rand || Math.random;
    if (!round.length) {
      round = LINES.slice();
      for (let i = round.length - 1; i > 0; i--) {
        const j = Math.floor(r() * (i + 1));
        [round[i], round[j]] = [round[j], round[i]];
      }
      if (round[round.length - 1] === lastLine) round.unshift(round.pop());
    }
    lastLine = round.pop();
    return lastLine;
  }
  function paintLine(doc, el, l) {
    if (l.length === 1) { el.textContent = l[0]; return; }
    const by = doc.createElement("span");
    by.className = "by";
    by.textContent = l[1];
    el.textContent = "“" + l[0] + "”";
    el.append(by);
  }

  // ---- the show rule (S2): true = show. The key is written only when it was absent; any failure shows.
  function decide(storage) {
    try {
      if (!storage) return true;
      const v = storage.getItem(KEY);
      if (v !== null && v !== undefined) return false;
      storage.setItem(KEY, "1");
      return true;
    } catch (e) { return true; }
  }

  function reducedMotion(win) {
    try {
      return Boolean(win && typeof win.matchMedia === "function" && win.matchMedia("(prefers-reduced-motion: reduce)").matches);
    } catch (e) { return false; }
  }

  // ---- keys (S3): null = nothing (lone modifiers, dead or unidentified keys, repeats, composition); otherwise dismiss,
  // with preventDefault unless Ctrl/Meta is held or the key is F1–F12 (browser shortcuts keep working, review m6)
  function isSkipKey(ev) {
    if (!ev || typeof ev.key !== "string" || ev.repeat || ev.isComposing) return null;
    const k = ev.key;
    if (k === "" || MODIFIERS.has(k)) return null;
    if (ev.ctrlKey || ev.metaKey || FKEY.test(k)) return { prevent: false };
    return { prevent: true };
  }

  // ---- text: controls out, at most MAX_LINE characters
  function stripControls(s) { return String(s).replace(/\t/g, " ").replace(CONTROLS, ""); }
  function cut(s) { return s.length > MAX_LINE ? s.slice(0, MAX_LINE - 1) + "…" : s; }
  function cleanLine(s) { return typeof s === "string" ? cut(stripControls(s)) : ""; }

  // ---- the doctor capture: the Dependencies and Plugins lines; wrapped help, notes and anything else are skipped.
  // Linear regexes over the first MAX_TEXT characters only.
  function parseDoctor(text) {
    const out = { deps: {}, plugins: [], seen: { deps: false, plugins: false } };   // seen: the section header was read
    let section = null;
    for (const raw of String(text || "").slice(0, MAX_TEXT).split(/\r\n|\r|\n/)) {
      const line = stripControls(raw);
      if (line === "Dependencies:") { section = "deps"; out.seen.deps = true; continue; }
      if (line === "Plugins:") { section = "plugins"; out.seen.plugins = true; continue; }
      if (section === "deps") {
        const m = DEP.exec(line);
        if (m) out.deps[m[2]] = { ok: m[1] === "yes", version: m[3] || "" };
      } else if (section === "plugins") {
        const m = PLUG.exec(line);
        if (m) out.plugins.push({ status: m[1], name: m[2], version: m[3] });
      }
    }
    return out;
  }

  function depsText(deps) {
    const parts = [], oks = [];
    for (const name of ["numpy", "torch"]) {
      const d = deps[name];
      if (!d) continue;
      parts.push(name + " " + (d.ok ? (d.version || "installed") : "not installed"));
      oks.push(d.ok);
    }
    return parts.length ? { ok: oks.every(Boolean), text: parts.join(" · ") } : null;
  }

  function pluginsText(plugins) {
    const loaded = plugins.filter((p) => p.status === "loaded");
    if (plugins.length && loaded.length === plugins.length) {
      return { ok: true, text: plugins.length + " loaded: " + loaded.map((p) => p.name + " " + p.version).join(" · ") };
    }
    const counts = new Map();
    for (const p of plugins) if (p.status !== "loaded") counts.set(p.status, (counts.get(p.status) || 0) + 1);
    const parts = [loaded.length + " loaded"];
    for (const [status, n] of counts) parts.push(n + " " + status);
    return { ok: false, text: parts.join(" · ") };
  }

  function line(ok, label, text) { return { ok: Boolean(ok), label, text }; }

  // "[ ok ] <label padded to 12> <text>", cut to MAX_LINE; the first six characters are the tag
  function lineText(l) {
    return cut((l.ok ? "[ ok ] " : "[ -- ] ") + String(l.label).padEnd(LABEL_W) + stripControls(l.text));
  }

  // ---- the boot lines (S5): [] on anything but a timely 200 carrying the three fields
  function bootLines(r, elapsedMs) {
    if (typeof elapsedMs === "number" && !(elapsedMs <= LATE_MS)) return [];
    if (!r || typeof r !== "object" || r.status !== 200 || !r.data || typeof r.data !== "object") return [];
    const d = r.data;
    if (typeof d.version !== "string" || typeof d.doctor !== "string" || typeof d.key_set !== "boolean") return [];
    const doc = parseDoctor(d.doctor);
    const out = [line(true, "mll-gui", stripControls(d.version))];
    const deps = depsText(doc.deps);
    if (deps) out.push(line(deps.ok, "deps", deps.text));
    if (doc.seen.plugins) {                            // an unread section gives no line, never "0 loaded"
      const pl = pluginsText(doc.plugins);
      out.push(line(pl.ok, "plugins", pl.text));
    }
    out.push(line(false, "key", d.key_set ? "set · never sent to this page" : "not set (MODELLENS_API_KEY)"));
    return out;
  }

  // ---- /api/start, once: one promise shared by the splash and the Advanced start page, resolving to api()'s
  // {status, data}, never rejecting, cleared when settled (review m1); the call itself is core.js's M.api
  let pending = null;
  function startInflight() {
    if (pending) return pending;
    const p = Promise.resolve()
      .then(() => (typeof M.api === "function" ? M.api("GET", "/api/start") : null))
      .then((r) => (r && typeof r === "object" && typeof r.status === "number" ? r : { status: 0, data: { error: "no reply" } }),
            () => ({ status: 0, data: { error: "the GUI server is not answering" } }))
      .then((r) => { if (pending === p) pending = null; if (bootLines(r).length) lastStart = r; return r; });
    pending = p;
    return p;
  }
  function startPending() { return pending; }
  function resetInflight() { pending = null; lastStart = null; template = null; playing = false; }

  // 0.13.0 (M1): the last /api/start reply that passed bootLines' checks (a replay's boot lines; null = none yet).
  // (M2) the pristine overlay, cloned before the first mount changes it; `playing` while a replay is on screen.
  let lastStart = null, template = null, playing = false;
  function keepTemplate(doc) {
    if (template) return;
    const r = doc.getElementById("splash");
    if (r && typeof r.cloneNode === "function") template = r.cloneNode(true);
  }

  // ---- random text: the scramble glyphs and the two hex columns
  function randomGlyph(rand) { return GLYPHS.charAt(Math.floor((rand || Math.random)() * GLYPHS.length)); }
  function rainText(rand) {
    const r = rand || Math.random, hex = "0123456789abcdef", rows = [];
    for (let i = 0; i < 80; i++) {
      const pairs = [];
      for (let j = 0; j < 4; j++) pairs.push(hex.charAt(Math.floor(r() * 16)) + hex.charAt(Math.floor(r() * 16)));
      rows.push(pairs.join(" "));
    }
    return rows.join("\n");
  }

  function now(win) {
    try { return win && win.performance && typeof win.performance.now === "function" ? win.performance.now() : 0; }
    catch (e) { return 0; }
  }

  // is the overlay rendered at all (splash.css applied, the deadline not yet passed)? Without
  // getComputedStyle it is assumed to be.
  function rendered(win, el) {
    try {
      if (!win || typeof win.getComputedStyle !== "function") return true;
      const cs = win.getComputedStyle(el);
      return Boolean(cs) && cs.display !== "none" && cs.visibility !== "hidden";
    } catch (e) { return true; }
  }

  // did adding .exit start the exit animation? (CSS animations report their name)
  function exitRunning(scene) {
    try {
      if (typeof scene.getAnimations !== "function") return false;
      return scene.getAnimations().some((a) => a && a.animationName === "splash-exit");
    } catch (e) { return false; }
  }

  // ---- the page (the document and window are given, so tests pass fakes)
  function boot(doc, win) {
    let storage = null;
    try { storage = win.sessionStorage; } catch (e) { storage = null; }
    if (!decide(storage)) return false;
    const html = doc.documentElement;
    html.classList.add("splash");
    if (reducedMotion(win)) html.classList.add("splash-reduced");
    doc.addEventListener("DOMContentLoaded", () => {
      try { keepTemplate(doc); } catch (e) { /* no replay template: the brand button then does nothing */ }
      try { mount(doc, win); } catch (e) { /* a broken start leaves the overlay to its 8 s CSS deadline */ }
    });
    return true;
  }

  // 0.13.0 (S2, M2): play the overlay again. Ignored while the start-up splash or an earlier replay is on screen, and
  // without an overlay to copy. `opts.focus` gets the focus back when it ends. Returns true when a replay started.
  function replay(doc, win, opts) {
    const d = doc || (typeof document !== "undefined" ? document : null);
    const w = win || (typeof window !== "undefined" ? window : null);
    if (!d || playing) return false;
    const html = d.documentElement;
    if (!html || html.classList.contains("splash")) return false;
    keepTemplate(d);                                   // the skipped path: #splash is still untouched here
    if (!template || !d.body) return false;
    const old = d.getElementById("splash");
    if (old && old.parentNode) old.parentNode.removeChild(old);
    const root = template.cloneNode(true);
    d.body.insertBefore(root, d.body.firstChild);
    html.classList.add("splash");
    if (reducedMotion(w)) html.classList.add("splash-reduced"); else html.classList.remove("splash-reduced");
    playing = true;
    const back = opts && opts.focus;
    const onEnd = () => {
      playing = false;
      if (back && typeof back.focus === "function") { try { back.focus(); } catch (e) { /* focus is best effort */ } }
    };
    try { mount(d, w, { replay: true, onEnd }); }
    catch (e) {                                        // never a stuck overlay: take it away again
      if (root.parentNode) root.parentNode.removeChild(root);
      html.classList.remove("splash");
      html.classList.remove("splash-reduced");
      onEnd();
    }
    return true;
  }
  function isPlaying() { return playing; }

  const SHORT_PX = 720, TINY_PX = 600;
  // 0.18.2 (backlog 164): the boot log's size classes for a window height (pure, tested)
  function logSizes(vh) {
    const h = Number(vh) || 0;
    return h <= 0 ? [] : [h < SHORT_PX ? "short" : null, h < TINY_PX ? "tiny" : null].filter(Boolean);
  }
  function mount(doc, win, opts) {
    const o = opts || {};
    const $ = (id) => doc.getElementById(id);
    const root = $("splash");
    if (!root) return null;
    const html = doc.documentElement;
    const reduced = html.classList.contains("splash-reduced");
    const scene = $("splash-scene"), btn = $("splash-open"), log = $("splash-log"), host = $("splash-host");
    // mll-gui 0.18.1 (row C8): a short window gets a smaller boot log, a very short one none (CSS keys on these classes,
    // set on the log itself so every rule stays `html.splash .scene …`)
    const vh = Number(win && win.innerHeight) || 0;
    try {                                   // a fresh overlay each mount, so add only; never stops the splash
      for (const c of logSizes(vh)) log.classList.add(c);
    } catch (e) { /* a DOM without classList: the full log */ }
    const t0 = now(win);
    const state = { exiting: false, gone: false };
    // an overlay the stylesheet does not render is removed now, before any key capture, so the page
    // is usable at once (finish is hoisted; it needs state, root, btn and html, all set above)
    if (!rendered(win, root)) { finish(); return null; }
    if (host) host.textContent = cleanLine(win.location && win.location.host);
    const tagline = $("splash-tagline");
    if (tagline) paintLine(doc, tagline, nextLine());
    for (const id of ["splash-rain-l", "splash-rain-r"]) { const col = $(id); if (col) col.textContent = rainText(); }

    function finish() {
      if (state.gone) return;
      state.gone = true;
      doc.removeEventListener("keydown", onKey, true);
      const a = doc.activeElement;
      if (a && (a === root || a === btn) && typeof a.blur === "function") a.blur();      // focus back to the page
      if (root.parentNode) root.parentNode.removeChild(root);
      html.classList.remove("splash");
      html.classList.remove("splash-reduced");
      if (typeof o.onEnd === "function") o.onEnd();
    }
    function dismiss() {
      if (state.gone || state.exiting) return;
      state.exiting = true;
      if (reduced || !scene) { finish(); return; }
      scene.classList.add("exit");                     // splash-exit (0.45 s); its animationend → finish
      if (!exitRunning(scene)) finish();               // no animation started → remove at once
    }
    function onKey(ev) {
      if (state.gone) return;
      ev.stopPropagation();                            // the workbench's shortcuts are inert while the overlay is shown
      const r = isSkipKey(ev);
      if (!r) return;
      if (r.prevent) ev.preventDefault();
      dismiss();
    }
    function resolveGlyph(t) {
      const ch = typeof t.getAttribute === "function" ? t.getAttribute("data-ch") : null;
      if (ch !== null && ch !== undefined) t.textContent = ch;
      if (t.classList) t.classList.add("done");
    }
    function onAnimation(ev) {
      const name = ev.animationName, t = ev.target;
      if (ev.type === "animationend") {                // the timers only from the overlay, the exit
        if (name === "splash-exit" && t === scene) finish();                 // only from the scene (events bubble)
        else if (name === "splash-deadline" && t === root) finish();
        else if (name === "splash-auto" && t === root) dismiss();
        else if (name === "glyph" && t) resolveGlyph(t);
      } else if (name === "glyph" && t) {
        t.textContent = randomGlyph();                 // animationstart and each animationiteration (60 ms)
      } else if (ev.type === "animationstart" && btn && t === btn && typeof btn.focus === "function") {
        btn.focus();                                   // the button rises at 3.15 s
      }
    }
    function lineNode(l) {
      const full = lineText(l);
      const div = doc.createElement("div");
      div.className = "bl";
      const tag = doc.createElement("span");
      tag.className = "bt " + (l.ok ? "ok" : "dim");
      tag.textContent = full.slice(0, 6);
      const txt = doc.createElement("span");
      txt.className = "txt";
      txt.textContent = full.slice(6);
      div.append(tag, txt);
      return div;
    }
    function promptNode() {
      const p = doc.createElement("div");
      p.className = "prompt";
      p.id = "splash-prompt";
      const t = doc.createElement("span");
      t.textContent = "mll> ";
      const c = doc.createElement("span");
      c.className = "caret";
      p.append(t, c);
      return p;
    }
    function onReply(r) {
      if (state.gone || !log) return;
      const lines = bootLines(r, now(win) - t0);
      if (!lines.length) return;
      const prompt = $("splash-prompt");
      if (prompt && prompt.parentNode === log) log.removeChild(prompt);
      for (const l of lines) log.append(lineNode(l));
      log.append(promptNode());                        // a fresh prompt: its appear delay restarts after the lines
    }

    doc.addEventListener("keydown", onKey, true);
    root.addEventListener("click", dismiss);
    for (const type of ["animationstart", "animationiteration", "animationend"]) root.addEventListener(type, onAnimation);
    // focus: the dialog now (its label is announced), the button when it rises; under reduced motion the button at once
    if (reduced && btn && typeof btn.focus === "function") btn.focus();
    else if (typeof root.focus === "function") root.focus();
    if (o.replay) { if (lastStart) onReply(lastStart); }    // M1: no second /api/start capture on a replay
    else startInflight().then(onReply, () => {});
    return { dismiss, finish, state };
  }

  const out = { KEY, GLYPHS, LATE_MS, MAX_TEXT, MAX_LINE, decide, reducedMotion, isSkipKey, cleanLine, parseDoctor, bootLines,
                lineText, randomGlyph, rainText, boot, mount, startInflight, startPending, resetInflight, replay, isPlaying,
                logSizes, LINES, nextLine, paintLine };
  M.splash = out;
  M.startInflight = startInflight;
  M.startPending = startPending;
  if (typeof window !== "undefined" && typeof document !== "undefined") boot(document, window);
  if (typeof module !== "undefined") module.exports = out;
})(typeof window !== "undefined" ? window : globalThis);
