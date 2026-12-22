// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui: one click-to-sort header for every list drawn as a table. A view draws its table as before
// and then calls M.sortable(table, items, cols, opts): the named columns' headers become buttons, and a press moves the
// rows that are already there (typed text, open details and running buttons stay; `data-i` keeps meaning the drawn row).
// Press once = the column's first direction (numbers and dates: highest or newest first), again = the other way, a third
// time = the view's own order. Rows without a value go last both ways. Local: nothing is sent.
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};
  const ISO = /^\d{4}-\d{2}-\d{2}/;
  const words = new Intl.Collator(undefined, { numeric: true, sensitivity: "base" });

  function noValue(v) { return v === null || v === undefined || v === "" || (typeof v === "number" && Number.isNaN(v)); }
  function plain(a, b) { return a < b ? -1 : a > b ? 1 : 0; }
  // numbers by size and before text; two ISO dates as text; other text without case, "v2" before "v10"
  function compareValues(a, b) {
    const na = typeof a === "number", nb = typeof b === "number";
    if (na && nb) return plain(a, b);
    if (na !== nb) return na ? -1 : 1;
    const x = String(a), y = String(b);
    return ISO.test(x) && ISO.test(y) ? plain(x, y) : words.compare(x, y);
  }
  // the items' indexes in sorted order; equal values keep the drawn order, whichever way it goes
  function sortOrder(items, get, desc) {
    const sign = desc ? -1 : 1;
    return items.map((x, i) => ({ i, v: get(x, i) })).sort((a, b) => {
      const ea = noValue(a.v), eb = noValue(b.v);
      if (ea || eb) return ea && eb ? a.i - b.i : ea ? 1 : -1;
      return sign * compareValues(a.v, b.v) || a.i - b.i;
    }).map((k) => k.i);
  }
  // the sort after a press on column `key`: {key, desc}, or null for the view's own order
  function nextSort(cur, key, descFirst) {
    const first = Boolean(descFirst);
    if (!cur || cur.key !== key) return { key, desc: first };
    return cur.desc === first ? { key, desc: !first } : null;
  }

  const ARROWS = { ascending: "▲", descending: "▼" };
  function sortDir(cur, key) { return cur && cur.key === key ? (cur.desc ? "descending" : "ascending") : null; }
  // a header button; its th carries aria-sort (DOM-free: h is el or a fake)
  function sortButton(h, label, dir, props) {
    return h("button", Object.assign({ type: "button", class: "th-sort", title: "Sort by " + label }, props || {}),
      h("span", { text: label }), h("span", { class: "th-arrow", "aria-hidden": "true", text: ARROWS[dir] || "↕" }));
  }

  // node: the table or a box around it; items[i] belongs to the i-th drawn body row; cols: one entry per header cell: null
  // (not sortable), a getter, or {get, desc: true (highest/newest first), title}.
  // opts: state {by} (kept by the view, so a redraw keeps the sort), extra: a class of rows that belong to the row above,
  // before(next): resolves false when the view sorts (or draws) by itself; paged: the rows come sorted from the server;
  // group: one array shared by tables that sort together.
  function sortable(node, items, cols, opts) {
    const o = opts || {}, st = o.state || { by: null };
    const table = node.tagName === "TABLE" ? node : node.querySelector("table");
    const all = Array.from((table && table.rows) || []);
    const head = all[0], body = all.slice(1).filter((tr) => !(o.extra && tr.classList.contains(o.extra)));
    if (!head || body.length !== items.length) return node;
    const ths = Array.from(head.cells), heads = new Map(), mine = new Set(body);
    const getOf = (c) => (typeof c === "function" ? c : c.get);
    // a row takes along the rows under it that are not in the list (its evidence, an open Check)
    const block = (tr) => { const out = [tr]; for (let n = tr.nextElementSibling; n && !mine.has(n); n = n.nextElementSibling) out.push(n); return out; };
    function mark() {
      for (const [i, x] of heads) {
        const dir = sortDir(st.by, i);
        if (dir) x.th.setAttribute("aria-sort", dir); else x.th.removeAttribute("aria-sort");
        x.arrow.textContent = ARROWS[dir] || "↕";
      }
    }
    function apply() {
      mark();
      if (o.paged || body.length < 2) return;
      const c = st.by && cols[st.by.key];
      const order = c ? sortOrder(items, getOf(c), st.by.desc) : items.map((_, i) => i);
      const blocks = body.map(block);
      body[0].parentNode.append(...order.flatMap((i) => blocks[i]));
    }
    cols.forEach((c, i) => {
      const th = ths[i];
      if (!c || !th) return;
      const label = th.textContent;
      const btn = sortButton(M.el, label, null, { title: c.title || th.title || "Sort by " + label, "data-sort": String(i), onclick: async () => {
        const next = nextSort(st.by, i, c.desc);
        if (o.before && (await o.before(next)) === false) return;
        st.by = next;
        for (const f of o.group || [apply]) f();
      } });
      M.clear(th).append(btn);
      heads.set(i, { th, arrow: btn.lastChild });
    });
    if (o.group) o.group.push(apply);
    if (st.by) apply();
    return node;
  }
  // after a view drew its table again because of a header press: the focus back on that header, unless the person is on
  // another control by now
  function focusSort(box, key) {
    const at = typeof document !== "undefined" ? document.activeElement : null;
    if (at && at !== document.body && box && !box.contains(at)) return;
    const b = box && box.querySelector('button[data-sort="' + key + '"]');
    if (b) b.focus({ preventScroll: true });
  }

  const out = { compareValues, sortOrder, nextSort, sortDir, sortButton, sortable, focusSort };
  Object.assign(M, out);
  if (typeof module !== "undefined") module.exports = out;
})(typeof window !== "undefined" ? window : globalThis);
