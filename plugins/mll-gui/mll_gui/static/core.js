// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.2.0: shared helpers. Every element is built with createElement/textContent; data never becomes HTML.
// Each file is a plain script wrapped in a function; its names go on window.MLL (and module.exports for node tests).
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};
  const MAX_TEXT = 2000;
  // bidi controls, zero-width characters, separators and C0/DEL controls: shown as visible \u escapes
  const INVISIBLE = /[\u202a-\u202e\u2066-\u2069\u200b-\u200f\u2028\u2029\ufeff\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/g;
  const ID_RE = /^[0-9a-f]{12}$/;

  function show(v, max) {
    if (v === null || v === undefined) return "";
    let s = typeof v === "string" ? v : (typeof v === "object" ? JSON.stringify(v) : String(v));
    const lim = max || MAX_TEXT;
    let tail = "";
    if (s.length > lim) { tail = "… (" + (s.length - lim) + " more characters)"; s = s.slice(0, lim); }
    s = s.replace(INVISIBLE, (c) => "\\u" + c.charCodeAt(0).toString(16).padStart(4, "0"));
    return s + tail;
  }

  function isModelId(s) { return typeof s === "string" && ID_RE.test(s); }

  function modelHash(id, tab) {
    if (!isModelId(id)) throw new Error("not a model ID");
    return "#/model/" + id + "/" + (M.TABS && M.TABS.some((t) => t.id === tab) ? tab : "overview");
  }

  function compareHash(a, b) {
    if (!isModelId(a) || !isModelId(b)) throw new Error("not a model ID");
    return "#/compare/" + a + "/" + b;
  }

  // 0.23.0: #/commands[/…] and #/status; #/advanced[/…] stays valid (it redirects)
  function okHref(v) {
    return typeof v === "string" && /^#\/(model\/[0-9a-f]{12}(\/[a-z]+)?|compare\/[0-9a-f]{12}\/[0-9a-f]{12}|(advanced|commands)(\/[a-z0-9-]+)*|status|skin|free|special(\/free|\/watchlist|\/catalogue)?|endpoints|discover(\/endpoints(\/list|\/stats|\/saved)?|\/free(\/free|\/anonymous)?|\/watchlist|\/opaque)?|new(\/endpoint|\/local|\/list|\/all|\/import)?|prompts|proxy|monitor(\/proxy|\/drift)?|map(\/[0-9a-f]{12})?|work(\/special(\/[a-z_]+(:[a-z_]+)?)?)?|models(\/map(\/[0-9a-f]{12})?|\/list(\/special(\/[a-z_]+(:[a-z_]+)?)?)?)?)?$/.test(v);
  }

  // 0.14.0 (review M3): the only other link/source value: an audio reply served by the GUI's token
  // route; `download` takes only the core's saved-name pattern
  function okMedia(v) { return typeof v === "string" && /^\/api\/chat\/audio\/[A-Za-z0-9_-]{32}$/.test(v); }
  function okDownload(v) { return typeof v === "string" && /^\d{8}T\d{6}Z_[0-9a-f]{16}\.wav$/.test(v); }

  function pct(x) { return typeof x === "number" && isFinite(x) ? (x * 100).toFixed(1) + "%" : "n/a"; }

  // a confidence as a bar and a number (accessibility: never colour alone)
  function confidence(h, c) {
    const v = typeof c === "number" && isFinite(c) ? Math.max(0, Math.min(1, c)) : 0;
    return h("span", { class: "conf" }, h("span", { class: "b", "aria-label": "confidence " + v.toFixed(2) },
      h("i", { class: "w" + Math.round(v * 20) })), h("span", { class: "n", text: v.toFixed(2) }));
  }

  // 0.2.4: a free-text cell: capped and scrollable (CSS td.long > .cell); only text long enough
  // to scroll gets a tab stop, so it can be scrolled with the keyboard
  const LONG_STOP = 200;
  function longCell(h, text, cls) {
    const t = String(text === null || text === undefined ? "" : text);
    return h("td", { class: "long" + (cls ? " " + cls : "") },
             h("div", { class: "cell", tabindex: t.length > LONG_STOP ? "0" : undefined, text: t }));
  }

  // an evidence-style table (class ev) inside a sideways-scrolling box
  function evTable(h, ...kids) { return h("div", { class: "tscroll" }, h("table", { class: "ev" }, ...kids)); }

  // ---- the browser's `h`: real elements
  function el(tag, props, ...kids) {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(props || {})) {
      if (v === undefined || v === null || v === false) continue;
      if (k === "class") e.className = v;
      else if (k === "text") e.textContent = String(v);
      else if (k.startsWith("on") && typeof v === "function") e.addEventListener(k.slice(2), v);
      else if (k === "checked" || k === "disabled" || k === "hidden" || k === "selected") e[k] = Boolean(v);
      else if (k === "value") e.value = String(v);
      else if (k === "href") { if (okHref(v) || okMedia(v)) e.setAttribute(k, v); }     // internal hash links, audio
      else if (k === "src") { if (okMedia(v)) e.setAttribute(k, v); }                  // 0.14.0: audio replies only
      else if (k === "download") { if (okDownload(v)) e.setAttribute(k, v); }
      else if (k === "style-width") e.style.width = String(v);
      else if (k === "style-height") setStyleHeight(e, v);
      else e.setAttribute(k, String(v));
    }
    for (const kid of kids.flat()) {
      if (kid === null || kid === undefined || kid === false) continue;
      e.append(typeof kid === "string" ? document.createTextNode(kid) : kid);
    }
    return e;
  }

  // the `style-height` prop (CSSOM, allowed by the CSP; never a style attribute string); 0.5.0: the console's
  // drag handle resizes through the same helper
  function setStyleHeight(node, v) { if (node) node.style.height = String(v); }

  function $(id) { return document.getElementById(id); }
  function clear(node) { while (node.firstChild) node.removeChild(node.firstChild); return node; }

  async function api(method, path, body) {
    const opts = { method, headers: {} };
    if (body !== undefined) { opts.headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(body); }
    const t0 = Date.now();
    let res;
    try { res = await fetch(path, opts); } catch (e) {
      const lost = { status: 0, data: { error: "the GUI server is not answering (was it stopped?)" } };
      // 0.34.0: a hint for the "GUI stopped" screen, which confirms it with one ping first
      if (M.server && typeof M.server.lost === "function") { try { M.server.lost(e); } catch (x) { /* never breaks a call */ } }
      apiSeen(method, path, body, lost, t0);
      return lost;
    }
    let data;
    try { data = await res.json(); } catch (e) { data = { error: "HTTP " + res.status }; }
    const out = { status: res.status, data };
    apiSeen(method, path, body, out, t0);
    return out;
  }

  // 0.7.0: the History tab sees every call the page makes (history.js sets M.apiHook); it never changes
  // the reply and a failing hook never breaks a call
  function apiSeen(method, path, body, r, t0) {
    if (typeof M.apiHook !== "function") return;
    try { M.apiHook(method, path, body, r, Date.now() - t0); } catch (e) { /* history is best effort */ }
  }

  // 0.13.0: the header's brand button replays the start-up splash. Under --no-splash
  // splash.js is served empty (no M.splash): the button stays, a click does nothing and its title says so.
  const REPLAY_TITLE = "Play the start-up animation", REPLAY_OFF = "start-up animation off (--no-splash)";
  function splashOn() { return Boolean(M.splash && typeof M.splash.replay === "function"); }
  function brandTitle(version) { return (splashOn() ? REPLAY_TITLE : REPLAY_OFF) + (version ? " · " + version : ""); }
  function replaySplash(btn, doc, win) {
    if (!splashOn()) return false;
    try { return M.splash.replay(doc, win, { focus: btn }); } catch (e) { return false; }
  }

  // ---- 0.28.0: one display name for a model. name > model_hint > the server's display label ("public listing":
  // an endpoint with no name whose listing is public) > the caller's fallback (family, model ID, …). `label` is true only
  // for the display label: drawn muted and italic (class name-label) with NAME_LABEL_TITLE, never taken for a name.
  const NAME_LABEL_TITLE = "no model name: the endpoint's listing is public (display label, not a name)";
  const FILE_LABEL_TITLE = "no model name known: the file's own name is shown";
  // 0.43.0 (core C): a public listing is told apart by its endpoint (`display_id`, host and
  // path): "public listing (api.llm7.io)". A long one keeps its first label and its end; the title has
  // the full URL; where room is short nameText drops the generic words first, never the host.
  const ID_MAX = 40;
  // cut in the middle (review W1, W2): the whole labels that fit in about two thirds (they name the host and its region), then
  // the end (bases of one host differ there)
  function shortId(id, max) {
    const s = typeof id === "string" ? id : "", n = Math.max(8, max || ID_MAX);
    if (s.length <= n) return s;
    const room = Math.floor(n * 0.64);
    let head = s.slice(0, room);
    if (!/[./]/.test(s[room])) head = head.replace(/[./][^./]*$/, "");
    return head + "…" + s.slice(-(n - head.length - 1));
  }
  function displayName(m, fallback) {
    const s = (v) => (typeof v === "string" && v.trim() ? v : "");
    if (m && s(m.name)) return { text: m.name, label: false };
    if (m && s(m.model_hint)) return { text: m.model_hint, label: false };
    if (m && s(m.display_label) && s(m.display_id)) {
      return { text: m.display_label + " (" + shortId(m.display_id) + ")", full: m.display_label + " (" + m.display_id + ")", id: m.display_id, label: true,
               title: (s(m.location) ? m.location + " · " : "") + NAME_LABEL_TITLE };
    }
    if (m && s(m.display_label)) return { text: m.display_label, label: true, title: m.opaque === true ? FILE_LABEL_TITLE : NAME_LABEL_TITLE };
    return { text: s(fallback) || "(no name)", label: false };
  }
  // a display name in at most `max` characters: a public listing that does not fit shows its host alone
  function nameText(d, max) {
    const n = max || 120;
    return d && d.id && d.text.length > n ? show(shortId(d.id, n), n) : show(d ? d.text : "", n);
  }
  // the props of a node that shows a display name (class name-label + the title only for the label); opts.full = a heading,
  // with room for the whole host
  function nameProps(d, cls, max, opts) {
    return { class: [cls, d.label ? "name-label" : ""].filter(Boolean).join(" ") || undefined,
             title: d.label ? show(d.title || NAME_LABEL_TITLE, 400) : undefined,
             text: opts && opts.full && d.full ? show(d.full, max || 120) : nameText(d, max) };
  }

  // ---- 0.28.0: a path with the user's home shown as ~ (whole components only); the home is never sent anywhere
  function homePath(p, home) {
    if (typeof p !== "string") return "";
    const hm = typeof home === "string" ? home.replace(/\/+$/, "") : "";
    if (!hm) return p;
    if (p === hm) return "~";
    return p.startsWith(hm + "/") ? "~" + p.slice(hm.length) : p;
  }

  // ---- 0.28.0: the loading lens. The exact geometry of assets/brand/mll-mark-dark.svg (its
  // colours as attributes; app.css follows the theme with light-dark() over the brand's two variants only); the two dashed
  // arcs carry class `spin` (they turn in app.css, after its 150 ms animation-delay; reduced motion = the static mark).
  const INK = "#F4F3EE", ACC = "#F2A541";
  const LENS = [
    ["circle", { class: "ink", cx: "105", cy: "105", r: "76", fill: "none", stroke: INK, "stroke-width": "13" }],
    ["line", { class: "ink", x1: "161", y1: "161", x2: "214", y2: "214", stroke: INK, "stroke-width": "22", "stroke-linecap": "round" }],
    ["path", { class: "acc", d: "M97.0 118.9 A16 16 0 1 1 113.0 118.9", fill: "none", stroke: ACC, "stroke-width": "7", "stroke-linecap": "round" }],
    ["path", { class: "ink spin", d: "M90.0 131.0 A30 30 0 1 1 120.0 131.0", fill: "none", stroke: INK, "stroke-width": "7", "stroke-linecap": "round", "stroke-dasharray": "0.1 11" }],
    ["path", { class: "ink", d: "M83.0 143.1 A44 44 0 1 1 127.0 143.1", fill: "none", stroke: INK, "stroke-width": "7", "stroke-linecap": "round" }],
    ["path", { class: "ink spin", d: "M76.0 155.2 A58 58 0 1 1 134.0 155.2", fill: "none", stroke: INK, "stroke-width": "7", "stroke-linecap": "round", "stroke-dasharray": "0.1 11" }],
    ["circle", { class: "acc dot", cx: "105", cy: "105", r: "5", fill: ACC }]];
  // h: the element builder, sv: the SVG builder (DOM-free: the tests pass fakes)
  // 0.28.1: opts.screen = the whole-view lens (fixed, centred in the window, larger; app.css `.lens-load.screen`);
  // opts.label = the exact text where a page had its own wording (blank or not a string = the default)
  function loadingTree(h, sv, what, opts) {
    const o = opts && typeof opts === "object" ? opts : {};
    const w = typeof what === "string" && what.trim() ? " " + what.trim() : "";
    const text = typeof o.label === "string" && o.label.trim() ? o.label : "Loading" + w + "…";
    return h(o.inline ? "span" : "div", { class: o.screen ? "lens-load screen" : (o.inline ? "lens-load inline" : "lens-load"), role: "status" },   // 0.41.0: inline
      sv("svg", { class: "lens-mark", viewBox: "0 0 240 240", "aria-hidden": "true", focusable: "false" },
         LENS.map(([tag, a]) => sv(tag, Object.assign({}, a)))),
      h("span", { class: "lens-text", text }));
  }
  // 0.41.0: help as a "?" next to a field, its text shown on hover or keyboard focus instead of
  // standing in the page. `h` is el() (or a test's builder); the text stays in the DOM (screen readers read it through
  // aria-describedby). Returns null for no text.
  let tipSeq = 0;
  // 0.43.0: `text` may be lines, [term, text] each (no term = the text alone), with `a command` drawn as
  // code: a view's introduction lives behind the "?" beside its heading. Spans only: the pop-up is a tooltip inside a span.
  function helpLines(h, items) {
    return (Array.isArray(items) ? items : []).filter((x) => Array.isArray(x) && typeof x[1] === "string" && x[1].trim())
      .map(([term, text]) => h("span", { class: "help-line" },
        typeof term === "string" && term ? h("strong", { text: term + ": " }) : null,
        text.split("`").map((part, i) => (part ? h(i % 2 ? "code" : "span", { text: part }) : null))));
  }
  // keeps the pop-up inside the window (on hover or focus): moved left by what would stick out on the right
  function placeTip(ev) {
    const tip = ev && ev.currentTarget, pop = tip && tip.lastChild;
    if (!pop || !pop.getBoundingClientRect || !pop.style || tip.classList.contains("left")) return;
    pop.style.left = "";
    const over = pop.getBoundingClientRect().right - (root.document.documentElement.clientWidth - 12);
    if (over > 0) pop.style.left = (-8 - Math.ceil(over)) + "px";
  }
  function helpTip(h, text, opts) {
    const lines = Array.isArray(text) ? helpLines(h, text) : null;
    const t = typeof text === "string" ? text.trim() : "";
    if (!t && !(lines && lines.length)) return null;
    const o = opts && typeof opts === "object" ? opts : {};
    const id = "help-tip-" + (++tipSeq);
    const cls = "help-pop" + (lines ? " lines" : "") + (o.popClass ? " " + o.popClass : "");
    const pop = lines ? h("span", { class: cls, role: "tooltip", id }, lines) : h("span", { class: cls, role: "tooltip", id, text: t });
    return h("span", { class: "help-tip", tabindex: "0", "aria-label": o.label || "Help", "aria-describedby": id,   // Esc blurs it (keys.js)
                       onmouseenter: placeTip, onfocus: placeTip },
             h("span", { class: "help-q", "aria-hidden": "true", text: "?" }), pop);
  }
  // a view's heading with its "?" beside it (never inside it: the help is no part of the heading's name)
  function titleTip(h, tag, title, help) {
    return h("div", { class: "title-row" }, h(tag, { text: title }), helpTip(h, help, { label: "About " + title }));
  }

  // a field's label with its "?" (no tip: the label alone, as before)
  function fieldHead(h, label, text) {
    const tip = helpTip(h, text);
    return tip ? h("div", { class: "field-head" }, label, tip) : label;
  }

  // 0.42.0: one sub-tab strip (Discover → Endpoints and Free): a WAI-ARIA tablist updated in place, so a count that
  // changes while typing never takes the focus. `nextTab` = the id a key moves to, or null.
  function nextTab(ids, cur, key) {
    const i = ids.indexOf(cur);
    if (i < 0) return null;
    if (key === "ArrowRight") return ids[(i + 1) % ids.length];
    if (key === "ArrowLeft") return ids[(i + ids.length - 1) % ids.length];
    if (key === "Home") return ids[0];
    if (key === "End") return ids[ids.length - 1];
    return null;
  }
  // o: {id, label, tabs: [{id, label, controls}], current, onPick(id)} → {node, update({current, labels: {id: text}})};
  // a tab's element id is `<id>-tab-<tab id>`
  function subTabs(h, o) {
    let cur = o.current;
    const btns = new Map();
    for (const t of o.tabs) {
      btns.set(t.id, h("button", { type: "button", role: "tab", id: o.id + "-tab-" + t.id, "data-sub": t.id, "aria-controls": t.controls,
                                   "aria-selected": t.id === cur ? "true" : "false", tabindex: t.id === cur ? "0" : "-1",
                                   text: t.label, onclick: () => o.onPick(t.id) }));
    }
    const node = h("div", { id: o.id + "-tabs", class: "console-tabs discover-tabs sub-tabs", role: "tablist", "aria-label": o.label,
      onkeydown: (ev) => {
        const n = nextTab(o.tabs.map((t) => t.id), cur, ev.key);
        if (!n) return;
        ev.preventDefault();
        o.onPick(n);
        btns.get(n).focus();
      } }, Array.from(btns.values()));
    function update(u) {
      if (u && btns.has(u.current)) cur = u.current;
      for (const [id, b] of btns) {
        b.setAttribute("aria-selected", id === cur ? "true" : "false");
        b.setAttribute("tabindex", id === cur ? "0" : "-1");
        const text = u && u.labels && u.labels[id];
        if (typeof text === "string" && b.textContent !== text) b.textContent = text;
      }
    }
    return { node, update };
  }
  // after a switch from the sticky bar: the new section starts just under the bar, never in its middle
  function scrollUnder(bar, panel) {
    if (!bar || !panel || !bar.getBoundingClientRect) return;
    const head = bar.offsetHeight ? bar : bar.querySelector(".sub-tabs");        // narrow: only the strip sticks
    if (!head || panel.getBoundingClientRect().top >= head.getBoundingClientRect().bottom) return;
    panel.style.scrollMarginTop = (head.offsetHeight + 8) + "px";
    panel.scrollIntoView({ block: "start" });
  }

  // the page's SVG builder for the lens (createElementNS; never a style, href or string handler)
  const SVGNS = ["http", "//www.w3.org/2000/svg"].join(":");
  function svgNode(tag, props, ...kids) {
    const e = document.createElementNS(SVGNS, tag);
    for (const [k, v] of Object.entries(props || {})) {
      if (v === undefined || v === null || v === false || k === "style" || k === "href" || k === "xlink:href" || k.startsWith("on")) continue;
      e.setAttribute(k, String(v));
    }
    for (const kid of kids.flat()) if (kid) e.append(kid);
    return e;
  }
  // shows the lens in `node` (its content replaced) and returns the lens; the view replaces it when its data is in
  function loading(node, what, opts) {
    const t = loadingTree(el, svgNode, what, opts);
    if (node) clear(node).append(t);
    return t;
  }

  // ---- 0.35.0 (core 0.54.0): the page's one SVG builder (was endpoints.js's own):
  // createElementNS; text through textContent; handlers only as functions; never a style, href or xlink:href
  function svgEl(tag, props, ...kids) {
    const e = root.document.createElementNS(SVGNS, tag);
    for (const [k, v] of Object.entries(props || {})) {
      if (v === undefined || v === null || v === false) continue;
      if (k === "text") e.textContent = String(v);
      else if (k.startsWith("on")) { if (typeof v === "function") e.addEventListener(k.slice(2), v); }
      else if (k === "class") e.setAttribute("class", String(v));
      else if (k !== "style" && k !== "href" && k !== "xlink:href") e.setAttribute(k, String(v));
    }
    for (const kid of kids.flat()) if (kid) e.append(kid);
    return e;
  }

  // ---- 0.35.0: what a model takes as input (`inputs` = plugin_api.profile_inputs: [{kind, state:
  // yes|no, source: models.dev|measured|chat}]) as small glyphs of our own (no font icons, no third-party artwork). Each
  // is role=img with an aria-label and a title ("Input: image"; 0.37.0: models.dev is not named); a measured "no" is struck through and
  // says so ("Input: no image (measured)"). Evidence only: a "no" is only ever measured.
  const INPUT_KINDS = ["text", "image", "audio", "video", "pdf"];
  const GLYPHS = {
    text: [["path", { d: "M3 3.5h10M8 3.5v9.5M5.5 13h5" }]],
    image: [["rect", { x: "2", y: "3", width: "12", height: "10", rx: "1.5" }], ["path", { d: "M2.5 12l3.5-4 3 3 2-2 2.5 3" }],
            ["circle", { cx: "10.5", cy: "6", r: "1.2" }]],
    audio: [["path", { d: "M2.5 6v4h2.5l3.5 3V3L5 6z" }], ["path", { d: "M10.5 5.5a3.5 3.5 0 0 1 0 5M12.5 3.5a6 6 0 0 1 0 9" }]],
    video: [["rect", { x: "1.5", y: "4", width: "9", height: "8", rx: "1.2" }], ["path", { d: "M10.5 7l4-2.5v7l-4-2.5z" }]],
    pdf: [["path", { d: "M4 1.5h5.5L13 5v9.5H4z" }], ["path", { d: "M9.5 1.5V5H13M6 8.5h5M6 11h5" }]],
  };
  const INPUT_LEGEND = "Input icons: text, image, audio, video, PDF; from models.dev, measured by a probe, or a chat that " +
    "answered. Struck through = measured: not taken. Evidence only.";
  function inputItems(items) {
    return (Array.isArray(items) ? items : []).filter((i) => i && INPUT_KINDS.includes(i.kind) && (i.state === "yes" || i.state === "no"));
  }
  // 0.37.0: the reference data's own name is not repeated in every tooltip
  const QUIET_SOURCES = ["models.dev"];
  function inputLabel(i) {
    const src = typeof i.source === "string" && i.source && !QUIET_SOURCES.includes(i.source) ? " (" + show(i.source, 40) + ")" : "";
    return "Input: " + (i.state === "no" ? "no " : "") + i.kind + src;
  }
  // h: the HTML builder, sv: the SVG builder (M.svgEl in the page; the tests pass fakes); null when nothing is known
  function inputIcons(h, sv, items) {
    const list = inputItems(items);
    if (!list.length) return null;
    return h("span", { class: "inputs" }, list.map((i) => {
      const label = inputLabel(i), no = i.state === "no";
      return h("span", { class: "in-icon in-" + i.kind + (no ? " no" : ""), role: "img", "aria-label": label, title: label },
        sv("svg", { class: "in-glyph", viewBox: "0 0 16 16", width: "14", height: "14", "aria-hidden": "true", focusable: "false" },
           GLYPHS[i.kind].map(([tag, a]) => sv(tag, Object.assign({}, a))),
           no ? sv("line", { class: "strike", x1: "1.5", y1: "14.5", x2: "14.5", y2: "1.5" }) : null));
    }));
  }
  // 0.37.0: the one "On the map" link (Watchlist, Free and anonymous), always in the Actions column
  const ON_MAP_TITLE = "Open this model on the map; probe it from the side panel";
  function onMapLink(h, id) {
    return isModelId(id) ? h("a", { class: "map-link", href: "#/models/map/" + id, text: "On the map", title: ON_MAP_TITLE }) : null;
  }
  function inputText(items) { return inputItems(items).map(inputLabel).join("; "); }

  // 0.32.0 (core): a warning is shown by its text only (its code stays internal);
  // a tick names the text the person saw (`ack`, server-made; the id for an older reply); one warning reads singular
  function warningText(w, max) { return show(w && typeof w.text === "string" ? w.text : "", max); }
  // core 0.60.0: an analysis start that waits for a busy slot instead of asking for Refresh: on a 429
  // it long-polls until the slot is free (`idle=1`, the server holds each GET up to 25 s; never a timer), at most `tries`
  // rounds, then starts again; the last reply is returned (still a 429 when the slot stayed busy)
  async function slotStart(Mx, kind, refresh, onBusy, tries) {
    let s = await Mx.api("POST", "/api/analysis", { kind, refresh: Boolean(refresh) });
    for (let n = 0; s.status === 429 && n < (tries || 8); n++) {
      if (onBusy) onBusy(s.data && s.data.busy);
      const g = await Mx.api("GET", "/api/analysis/" + kind + "?wait=25&idle=1");
      if (g.status !== 200) return s;
      s = await Mx.api("POST", "/api/analysis", { kind, refresh: Boolean(refresh) });
    }
    return s;
  }
  const DAY_MS = 24 * 3600 * 1000;
  // the "over a day old" notice: null while the data is under a day old; else its text (never updated
  // = no time). `last` is an ISO time from the core; `now` ms since the epoch
  function staleText(last, now) {
    const t = typeof last === "string" && last ? Date.parse(last.length === 10 ? last + "T00:00:00Z" : last) : NaN;
    if (Number.isNaN(t)) return "The free listings were never updated here.";
    const age = now - t;
    if (age < DAY_MS) return null;
    const days = Math.floor(age / DAY_MS);
    return "The free listings are " + days + (days === 1 ? " day" : " days") + " old (last update " + last.slice(0, 16).replace("T", " ") + " UTC).";
  }
  const STALE_SENDS = "Update sends keyless GETs to the free-model listings (no key, no prompt) and the anonymous checks.";
  const staleHidden = new Set();          // "Not now" for the rest of this page session, per view
  // the notice: text, what Update sends, a Plan/Run Update button (stepbutton.js, so a request command plans first), Not now
  // opts.noButton: the view has its own "Update listings" button, so the notice only names it
  function staleNotice(Mx, view, last, onDone, opts) {
    const text = staleText(last, Date.now());
    if (!text || staleHidden.has(view)) return null;
    const box = Mx.el("div", { class: "panel stale-notice", role: "status" },
      Mx.el("p", { text: text + (opts && opts.noButton ? " Press Update listings to read them again. " : " Update in the background? ") + STALE_SENDS }));
    const row = Mx.el("div", { class: "actions" });
    box.append(row);
    if (!(opts && opts.noButton)) Mx.stepButton.plan(row, { path: ["free", "update"], values: () => ({}), name: "Update", onDone });
    row.append(Mx.el("button", { type: "button", class: "small-btn", text: "Not now",
                                 onclick: () => { staleHidden.add(view); box.remove(); } }));
    return box;
  }

  function ackId(w) { return w && typeof w.ack === "string" && w.ack ? w.ack : String((w && w.id) || ""); }
  function tickedCount(warnings, ticks) {
    const t = new Set(ticks || []);
    return (warnings || []).filter((w) => t.has(ackId(w))).length;
  }
  function tickHeading(n) { return n === 1 ? "Tick the warning to go on:" : "Tick each warning to go on:"; }
  // the status line after a plan stopped on warnings: names the button's next word, never "plan again" or the console
  function tickHint(n, planFirst) {
    const which = n === 1 ? "the warning" : "each warning";
    return planFirst === false ? "Tick " + which + ", then press Run now."
      : "Tick " + which + ", then press the button again to run this plan.";
  }
  const out = { titleTip, helpLines, shortId, nameText, nextTab, subTabs, scrollUnder, MAX_TEXT, show, isModelId, modelHash, compareHash, okHref, okMedia, okDownload, pct, confidence, longCell, evTable, el, $, clear, api, setStyleHeight,
                REPLAY_TITLE, REPLAY_OFF, splashOn, brandTitle, replaySplash,
                NAME_LABEL_TITLE, displayName, nameProps, homePath, loadingTree, loading, svgNode, helpTip, fieldHead,
                svgEl, INPUT_KINDS, INPUT_LEGEND, inputItems, inputLabel, inputIcons, inputText, ON_MAP_TITLE, onMapLink,
                warningText, ackId, tickedCount, tickHeading, tickHint, slotStart, staleText, staleNotice, STALE_SENDS,
                staleHidden };
  Object.assign(M, out);
  if (typeof module !== "undefined") module.exports = out;
})(typeof window !== "undefined" ? window : globalThis);
