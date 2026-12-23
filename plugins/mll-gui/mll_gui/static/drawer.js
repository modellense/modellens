// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.2.0: the action drawer; 0.5.0: the console. A bottom panel with a drag handle and a list of
// this page session's entries (plans, dry runs, refusals, jobs; newest first, at most MAX_ENTRIES, kept in memory
// only, never stored). Jobs are followed by blocking waits on the server (GET /api/jobs/<id>?since=N&wait=25), never by
// timers; a job keeps streaming into its own entry while another entry is shown, and Stop always targets the running
// job. Every element is built with el()/textContent.
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};
  const HAS_DOM = typeof document !== "undefined";
  const MAX_ENTRIES = 50;
  const MAX_ENTRY_LINES = 2000;           // an entry that is not shown keeps its last 2000 lines (review: DOM size)
  const MIN_HEIGHT = 120, MAX_SHARE = 0.8, DEFAULT_HEIGHT = 300, KEY_STEP = 24;
  const CONSOLE_HEIGHT_KEY = "mll-gui.console.height";
  const BADGES = ["plan", "running", "ok", "stopped", "failed", "refused"];
  const listeners = [];
  let cs = newConsole();

  // ---------------------------------------------------------------- state (DOM-free)
  function newConsole() { return { entries: [], shown: null, open: false, running: null, seq: 0 }; }
  function consoleState() { return cs; }
  function resetConsole() { cs = newConsole(); return cs; }

  function stamp(d) { return [d.getHours(), d.getMinutes(), d.getSeconds()].map((n) => String(n).padStart(2, "0")).join(":"); }

  function addEntry(c, e) {
    const entry = Object.assign({ kind: "panel", title: "", cmdline: "", badge: "plan", status: "", statusCls: "",
                                  lines: [], dropped: 0, lost: false, node: null, stale: false, jobId: null },
                                e || {}, { id: ++c.seq, time: stamp(new Date()) });
    if (!BADGES.includes(entry.badge)) entry.badge = "plan";
    c.entries.unshift(entry);
    while (c.entries.length > MAX_ENTRIES) {            // the oldest goes first; a running job is never dropped
      let k = c.entries.length - 1;
      while (k >= 0 && c.entries[k].badge === "running") k--;
      if (k < 0) break;
      const gone = c.entries.splice(k, 1)[0];
      if (c.shown === gone.id) c.shown = null;
    }
    return entry;
  }

  function find(c, id) { return c.entries.find((e) => e.id === id) || null; }

  function trim(entry) {
    const over = entry.lines.length - MAX_ENTRY_LINES;
    if (over > 0) { entry.lines.splice(0, over); entry.dropped += over; }
  }

  function selectEntry(c, id) {
    const prev = find(c, c.shown);
    if (c.shown !== id) c.copied = null;               // field trial: Copy's feedback lasts until the entry changes
    c.shown = id;
    if (prev && prev.id !== id) trim(prev);
  }

  function appendLines(c, entry, lines) {
    for (const l of lines || []) entry.lines.push(l);
    if (c.shown !== entry.id) trim(entry);
  }

  // field trial: the height kept is the whole panel's (handle + head + body), so the 80 % cap holds for the panel;
  // the body gets what is left after the handle and the head (`chrome`)
  function bodyHeight(total, chrome, vh, header) {
    return Math.max(0, clampHeight(total, vh, header) - Math.max(0, Number(chrome) || 0));
  }

  // field trial: Copy's text after the clipboard promise settles; no timers (it changes back on the next click or
  // when another entry is shown)
  const COPY_LABELS = { null: "Copy command", ok: "Copied", failed: "Copy failed",
                        list: "Copied (save the list as targets.txt)" };      // 0.7.1 (B4)
  function copyLabel(c) {
    const r = c && c.copied && c.copied.id === c.shown ? c.copied.result : null;
    return COPY_LABELS[r] || COPY_LABELS.null;
  }

  // 0.7.1 (B4): a list plan's command names the server's private copy (`--targets=<docdir>/targets-….txt`, one shell
  // word from shlex.join, maybe quoted); the copied text names targets.txt instead, so no server path is copied. Only
  // the server writes `--targets=` (the GUI refuses `targets` as a value), so every such word is that file.
  const SHELL_WORD = /(?:'[^']*'|"[^"]*"|[^\s'"])+/g;
  function wordValue(w) { return w.replace(/'([^']*)'|"([^"]*)"/g, (m, a, b) => (a !== undefined ? a : b)); }
  function copyText(cmdline) {
    return String(cmdline).replace(SHELL_WORD, (w) => (wordValue(w).startsWith("--targets=") ? "--targets=targets.txt" : w));
  }

  async function copyCommand(c, nav) {
    c.copied = null;
    const e = find(c, c.shown);
    if (!e || !e.cmdline || !canCopy(nav)) return null;
    const id = e.id;
    const text = copyText(e.cmdline);
    let result;
    try { await nav.clipboard.writeText(text); result = text === e.cmdline ? "ok" : "list"; } catch (err) { result = "failed"; }
    if (c.shown === id) c.copied = { id, result };
    return result;
  }

  function jobBadge(d) { return d.stopped ? "stopped" : (d.exit === 0 ? "ok" : "failed"); }
  function markStale(c, id) { const e = find(c, id); if (e) e.stale = true; }
  function stopTarget(c) { return c.running; }

  // 0.6.0: with the header's height given, the whole panel also leaves the page MAIN_MIN px under the
  // header: max = min(80 % of vh, vh − header − 200), never below MIN_HEIGHT; without it, 0.5.0's rule unchanged
  const MAIN_MIN = 200;
  function clampHeight(px, vh, header) {
    const n = Number(px);
    let max = Math.max(MIN_HEIGHT, Math.floor(Number(vh) * MAX_SHARE) || MIN_HEIGHT);
    if (header !== undefined && header !== null) {
      const room = Math.floor(Number(vh) - Math.max(0, Number(header) || 0) - MAIN_MIN);
      if (isFinite(room)) max = Math.max(MIN_HEIGHT, Math.min(max, room));
    }
    if (!isFinite(n)) return MIN_HEIGHT;
    return Math.max(MIN_HEIGHT, Math.min(max, Math.round(n)));
  }

  // reads only: a small window shows the stored height clamped, and the stored value comes back when it grows
  function loadHeight(storage, vh, header) {
    try {
      const v = storage ? storage.getItem(CONSOLE_HEIGHT_KEY) : null;
      if (v === null || !/^[0-9]{1,5}$/.test(String(v))) return clampHeight(DEFAULT_HEIGHT, vh, header);
      return clampHeight(Number(v), vh, header);
    } catch (e) { return clampHeight(DEFAULT_HEIGHT, vh, header); }
  }

  function saveHeight(storage, px, vh, header) {
    if (!storage) return;
    try { storage.setItem(CONSOLE_HEIGHT_KEY, String(clampHeight(px, vh, header))); } catch (e) { /* the default next time */ }
  }

  function canCopy(nav) { return Boolean(nav && nav.clipboard && typeof nav.clipboard.writeText === "function"); }

  // ---------------------------------------------------------------- renderers (DOM-free: `h` is el or a fake)
  // a progress bar redraws itself with carriage returns (shown by the server as visible "\r"): keep its last state
  function lastState(t) {
    const parts = String(t).split("\\r").filter((x) => x.trim() !== "");
    return parts.length ? parts[parts.length - 1] : "";
  }

  function renderJobLines(h, lines) {
    return (lines || []).map((ln) => h("div", { class: ln.s === "err" ? "err-line" : "", text: M.show(lastState(ln.t)) }));
  }

  function renderEntryRow(h, e, st) {
    const shown = Boolean(st && st.shown);
    return h("button", { type: "button", class: "entry" + (shown ? " shown" : ""), "data-id": String(e.id),
                         "aria-current": shown ? "true" : null, title: M.show(e.cmdline || e.title, 300) },
      h("span", { class: "badge " + e.badge, text: e.badge }),
      h("span", { class: "time", text: e.time }),
      h("span", { class: "etitle", text: M.show(e.title, 200) }),
      e.stale ? h("span", { class: "stale", text: "stale" }) : null);
  }

  // ---------------------------------------------------------------- the page (no-ops without a document)
  function storage() { try { return root.localStorage; } catch (e) { return null; } }
  function vh() { return HAS_DOM && root.innerHeight ? root.innerHeight : 800; }
  function notify() { for (const f of listeners) { try { f(cs); } catch (e) { /* a listener never stops the console */ } } }
  function onConsoleChange(f) { if (typeof f === "function" && !listeners.includes(f)) listeners.push(f); }

  function paintList() {
    if (!HAS_DOM || !M.$("console-list")) return;
    const list = M.clear(M.$("console-list"));
    for (const e of cs.entries) {
      const b = renderEntryRow(M.el, e, { shown: e.id === cs.shown });
      b.addEventListener("click", () => showEntry(e.id));
      list.append(M.el("li", {}, b));
    }
  }

  function paintHead(e) {
    M.$("console-title").textContent = e ? M.show(e.title, 200) + (e.stale ? " (stale: the form changed)" : "") : "";
    M.$("console-cmd").textContent = e ? M.show(e.cmdline || "", 2000) : "";
    const st = M.$("console-status");
    st.textContent = e ? M.show(e.status || "", 400) : "";
    st.className = e ? (e.statusCls || "") : "";
    M.$("console-copy").hidden = !(e && e.cmdline && canCopy(root.navigator));
    M.$("console-copy").textContent = copyLabel(cs);
    M.$("console-stop").disabled = !cs.running;
  }

  function paintShown() {
    if (!HAS_DOM || !M.$("console-out")) return;
    const e = find(cs, cs.shown);
    paintHead(e);
    const out = M.clear(M.$("console-out"));
    if (!e) { out.append(M.el("p", { class: "muted", text: "Plans, dry runs and job logs appear here. Browsing stays possible while a job runs." })); return; }
    if (e.node) { out.append(e.node); return; }
    if (e.lost) out.append(M.el("div", { class: "muted", text: "[earlier output dropped]" }));
    if (e.dropped) out.append(M.el("div", { class: "muted", text: "[" + e.dropped + " earlier lines not kept while another entry was shown]" }));
    for (const n of renderJobLines(M.el, e.lines)) out.append(n);
    out.scrollTop = out.scrollHeight;
  }

  function paint() { paintList(); paintShown(); }

  function setOpen(v) {
    cs.open = Boolean(v);
    if (HAS_DOM && M.$("console")) {
      M.$("console").classList.toggle("hidden", !cs.open);
      M.$("console-toggle").setAttribute("aria-expanded", cs.open ? "true" : "false");
    }
    if (sizer) { if (cs.open) sizer.open(); else sizer.close(); }     // 0.7.1 (B8/B9): after the class, so chrome() measures
    notify();
  }
  function open() { setOpen(true); }
  function close() { setOpen(false); }
  function toggleConsole() { setOpen(!cs.open); }

  function showEntry(id) {
    selectEntry(cs, id);
    paint();
    notify();
  }

  // a new entry, shown at once (and the console opened); returns the entry. opts.quiet: only logged, for
  // a button that shows its plan and result in the row; the console stays as it is
  function consoleEntry(e, opts) {
    const entry = addEntry(cs, e);
    if (M.historyLink) M.historyLink(entry);            // 0.7.0 (N2): a History row opens its entry
    if (opts && opts.quiet) {
      if (cs.shown === null) selectEntry(cs, entry.id);
      paint(); notify();
      return entry;
    }
    selectEntry(cs, entry.id);
    paint();
    setOpen(true);
    return entry;
  }

  function staleEntry(id) { markStale(cs, id); paint(); notify(); }

  // 0.2.0's name: a panel (plan, review, refusal) as an entry
  function showPanel(title, node, cmdline) { return consoleEntry({ kind: "panel", title, node, cmdline: cmdline || "" }); }

  async function watchJob(id, cmdline, title, opts) {
    const entry = consoleEntry({ kind: "job", title: title || "Job", cmdline: cmdline || "", badge: "running",
                                 status: "running", jobId: id }, opts);
    cs.running = id;
    if (opts && typeof opts.onEntry === "function") opts.onEntry(entry);
    paint();
    let since = 0, lost = false;
    for (;;) {
      const r = await M.api("GET", "/api/jobs/" + encodeURIComponent(id) + "?since=" + since + "&wait=25");
      if (r.status === 0 && opts && opts.again === true && !lost) { lost = true; continue; }     // 0.52.0: one lost read (a machine that slept) is asked again
      lost = false;
      if (r.status !== 200) {
        entry.badge = "failed"; entry.status = (r.data && r.data.error) || "lost"; entry.statusCls = "bad";
        if (cs.running === id) cs.running = null;
        paint(); notify();
        return null;
      }
      const d = r.data;
      if (d.dropped && since === 0) entry.lost = true;
      appendLines(cs, entry, d.lines);
      if (opts && typeof opts.onLines === "function") { try { opts.onLines(d.lines || []); } catch (e) { /* a listener never stops the log */ } }   // 0.52.0
      if (HAS_DOM && cs.shown === entry.id && M.$("console-out")) {
        const out = M.$("console-out");
        for (const n of renderJobLines(M.el, d.lines)) out.append(n);
        out.scrollTop = out.scrollHeight;
      }
      since = d.next;
      if (d.done) {
        entry.badge = jobBadge(d);
        entry.status = (d.stopped ? "stopped" : "exit " + d.exit + ": " + d.meaning) + " (" + d.duration + " s)";   // 0.4.2 (G5)
        entry.statusCls = d.exit === 0 ? "ok" : "bad";
        if (cs.running === id) cs.running = null;
        paint(); notify();
        return d;
      }
    }
  }

  // 0.26.0 (review m4): with an id (the one button's own job) it stops only that job, and only while it runs
  async function stopJob(want) {
    const id = stopTarget(cs);
    if (!id || (typeof want === "string" && want !== id)) return;
    const e = cs.entries.find((x) => x.jobId === id);
    if (e) { e.status = "stopping (SIGINT, then SIGTERM, then SIGKILL)…"; if (HAS_DOM) paintHead(find(cs, cs.shown)); }
    await M.api("POST", "/api/jobs/" + encodeURIComponent(id) + "/stop", {});
  }

  // 0.19.2 (G4): the panel's height minus the body's, so the handle, the head and the panel's borders all count (the sum of
  // head + handle missed the top border: a capped first open was 1 px over); 0 while hidden
  function consoleChrome(panel, body) {
    if (!panel || !body) return 0;
    return Math.max(0, panel.getBoundingClientRect().height - body.getBoundingClientRect().height);
  }
  function chrome() { return consoleChrome(M.$("console"), M.$("console-body")); }
  // 0.6.0 (M4): the sticky header's height, so a short window keeps 200 px of page under it
  function headerHeight() { const t = M.$("top"); return t ? t.getBoundingClientRect().height : 0; }
  // 0.7.1 (B8/B9, DOM-free; env = {root, storage, vh(), header(), chrome(), apply(bodyPx)}): the panel's height. It is
  // applied again on every open, when chrome() can be measured (it reads 0 while the console is hidden), so a first
  // open with a stored height over the cap fits at once; the resize listener exists only while the console is open
  // (an open re-reads the stored height, for a window resized while closed). A resize shows the stored height clamped
  // to the new window and never rewrites it (0.6.0, M4), so a window that grows again gets it back.
  function consoleSizer(env) {
    const z = { last: 0, dragging: false, listening: false };
    const read = () => loadHeight(env.storage, env.vh(), env.header());
    z.apply = () => env.apply(bodyHeight(z.last, env.chrome(), env.vh(), env.header()));
    z.set = (px) => { z.last = clampHeight(px, env.vh(), env.header()); z.apply(); return z.last; };
    z.onResize = () => { if (z.dragging) return; z.last = read(); z.apply(); };
    z.init = () => { z.last = read(); z.apply(); };
    z.open = () => {
      if (!z.listening) { env.root.addEventListener("resize", z.onResize); z.listening = true; }
      if (!z.dragging) z.last = read();
      z.apply();
    };
    z.close = () => {
      if (z.listening) { env.root.removeEventListener("resize", z.onResize); z.listening = false; }
    };
    return z;
  }
  let sizer = null;

  function initHandle() {
    const handle = M.$("console-handle");
    const z = consoleSizer({ root, storage: storage(), vh, header: headerHeight, chrome,
                             apply: (px) => M.setStyleHeight(M.$("console-body"), px + "px") });
    z.init();
    sizer = z;
    if (cs.open) z.open();
    handle.addEventListener("pointerdown", (ev) => {
      z.dragging = true;
      document.body.classList.add("dragging");          // no text selection while dragging (only then)
      if (handle.setPointerCapture) handle.setPointerCapture(ev.pointerId);
      ev.preventDefault();
    });
    handle.addEventListener("pointermove", (ev) => {
      if (!z.dragging) return;
      z.set(vh() - ev.clientY);                          // the whole panel from the pointer to the bottom
    });
    const end = () => {
      if (!z.dragging) return;
      z.dragging = false;
      document.body.classList.remove("dragging");
      saveHeight(storage(), z.last, vh(), headerHeight());
    };
    handle.addEventListener("pointerup", end);
    handle.addEventListener("pointercancel", end);
    handle.addEventListener("keydown", (ev) => {               // the handle is a separator: ↑/↓ resize it too
      if (ev.key !== "ArrowUp" && ev.key !== "ArrowDown") return;
      ev.preventDefault();
      z.set(z.last + (ev.key === "ArrowUp" ? KEY_STEP : -KEY_STEP));
      saveHeight(storage(), z.last, vh(), headerHeight());
    });
  }

  function init() {
    M.$("console-stop").addEventListener("click", stopJob);
    M.$("console-toggle").addEventListener("click", toggleConsole);
    M.$("console-copy").addEventListener("click", async () => {
      const p = copyCommand(cs, root.navigator);
      paintHead(find(cs, cs.shown));                   // back to "Copy command" while it runs
      await p;
      paintHead(find(cs, cs.shown));
    });
    initHandle();
    paint();
  }

  const out = { MAX_ENTRIES, MAX_ENTRY_LINES, DEFAULT_HEIGHT, CONSOLE_HEIGHT_KEY, BADGES, consoleState, resetConsole,
                addEntry, selectEntry, appendLines, jobBadge, markStale, stopTarget, clampHeight, loadHeight, saveHeight, consoleChrome,
                bodyHeight, copyLabel, copyCommand, copyText, consoleSizer,
                canCopy, renderJobLines, renderEntryRow, onConsoleChange, consoleEntry, showEntry, staleEntry,
                toggleConsole, watchJob, stopJob, showPanel, consoleInit: init, drawerInit: init, closeDrawer: close,
                openDrawer: open, paintConsole: paint };
  Object.assign(M, out);
  if (typeof module !== "undefined") module.exports = out;
})(typeof window !== "undefined" ? window : globalThis);
