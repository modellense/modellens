// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.17.0: Cards | Table (localStorage mll-gui.endpoints.view, default Cards; filter and
// sort shared), a detail pane beside the list with the stored RDAP/DNS document in sections, Look up there and a
// refresh after it, and "Look up a URL or host": `endpoints lookup <URL>` in the console, then /api/endpoint-host?url=.
// mll-gui 0.15.0 (plan): host details in the workbench. What `mll endpoints
// lookup` kept (addresses, holder, network, registry country, registry, domain, dates) as the Overview block, the Map
// panel's one line and the Endpoints view (#/endpoints). Reads only: /api/model/<id>/host, /api/endpoint-host?name=,
// /api/reads/endpoints. "Look up" runs `endpoints lookup` at once in the console (keyless DNS + RDAP,
// no plan; `runLookup`). The measured region is always shown with its note: the registry
// country of the address holder, not where the servers are. Every element through `h`/`el` and textContent.
// mll-gui 0.21.0: Look up new (`endpoints lookup --all --new`), a Statistics panel from
// /api/endpoint-stats (countries, cities, holders, ASNs, registries, registrars, listed vs measured, shared
// infrastructure, role mailboxes; a value click puts it in the search box), one box that searches every stored fact
// and looks up a URL, name, bare host or IP, country codes with their regional-indicator flag (text, no asset).
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};
  const MAX_ROWS = 500;
  const NOTE = "registry country of the address holder, not where the servers are";
  const DIFFERS = "differs from the listed region (evidence, not a verdict)";
  const LOOKUP = ["endpoints", "lookup"];
  const COLS = [{ key: "name", label: "Name" }, { key: "location", label: "Location" }, { key: "style", label: "Style" },
                { key: "region", label: "Listed region" }, { key: "measured", label: "Measured region" },
                { key: "provider", label: "Provider" }, { key: "asn", label: "ASN" },
                { key: "looked", label: "Looked up" }];
  const CITY_NOTE = "registry city of the address holder, not where the servers are";
  const STATS_KEY = "mll-gui.endpoints.stats";
  const HTTPS = ["https", "//"].join(":");      // a bare host or IP is looked up as HTTPS + host (no URL literal here)

  function str(v) { return typeof v === "string" ? v : ""; }
  function day(v) { return str(v).slice(0, 10); }
  function noteOf(doc) { return str(doc && doc.note) || NOTE; }

  // 0.21.0 (G4): an ISO alpha-2 code's flag as two regional-indicator letters (text only); "" for anything else
  function flag(cc) {
    const s = str(cc);
    if (!/^[A-Z]{2}$/.test(s)) return "";
    return String.fromCodePoint(0x1F1E6 + s.charCodeAt(0) - 65, 0x1F1E6 + s.charCodeAt(1) - 65);
  }
  let NAMES = null;
  function countryName(cc) {
    const s = str(cc);
    if (!/^[A-Z]{2}$/.test(s)) return s;
    try {
      if (NAMES === null) NAMES = typeof Intl !== "undefined" && Intl.DisplayNames ? new Intl.DisplayNames(["en"], { type: "region" }) : false;
      return (NAMES && NAMES.of(s)) || s;
    } catch (e) { return s; }
  }
  function ccText(cc) { const f = flag(cc); return (f ? f + " " : "") + str(cc); }
  function ccList(list) { return (Array.isArray(list) ? list.map(str).filter(Boolean) : []).map(ccText).join(", "); }
  function arr(v) { return Array.isArray(v) ? v : []; }
  function factsOf(stats, name) {
    const e = stats && stats.endpoints && typeof stats.endpoints === "object" ? stats.endpoints[name] : null;
    return e && typeof e === "object" ? e : null;
  }

  // 0.21.0 (G3): everything a row can be found by, lower-cased: name, location, listed region (text, codes, names),
  // and the stored facts (addresses, networks, countries with names, cities, holders, ASNs as `as123` and `123`,
  // registries, domain, registrar, nameservers, role mailboxes)
  function haystack(r, fx) {
    const parts = [str(r.name), str(r.location), str(r.region), str(r.style)];
    for (const c of arr(r.listed_countries)) parts.push(str(c), countryName(c));
    const m = r.measured && typeof r.measured === "object" ? r.measured : null;
    for (const c of arr(m && m.countries)) parts.push(str(c), countryName(c));
    if (fx) {
      for (const k of ["addresses", "networks", "cities", "holders", "registries", "nameservers"]) for (const v of arr(fx[k])) parts.push(str(v));
      for (const c of arr(fx.countries)) parts.push(str(c), countryName(c));
      for (const n of arr(fx.asns)) parts.push("as" + n, String(n));
      parts.push(str(fx.domain), str(fx.registrar), str(fx.host));
      for (const c of arr(fx.contacts)) if (c && typeof c === "object") parts.push(str(c.email), str(c.role));
    }
    return parts.join("\n").toLowerCase();
  }

  // the form values of `endpoints lookup` for one endpoint name, a URL, or every known endpoint
  function lookupValues(t) {
    const o = t || {};
    if (o.all) return o.only_new ? { all_: true, only_new: true } : { all_: true };
    const v = str(o.name) || str(o.url);
    return v ? { targets: [v] } : null;
  }

  function compareText(c, region) {
    if (c === "same") return "same as the listed region";
    if (c === "differs") return DIFFERS;
    return region ? "not compared with the listed region" : "";
  }

  // [label, text] rows of one `endpoints show --json` document (DOM-free)
  function hostFacts(doc) {
    const out = [];
    if (!doc || typeof doc !== "object") return out;
    const d = doc.details && typeof doc.details === "object" ? doc.details : {};
    const note = noteOf(doc);
    out.push(["host", str(doc.host)]);
    if (d.looked_at) out.push(["looked up", day(d.looked_at) + " (addresses the resolver gave on that date)" + (d.note ? ": " + str(d.note) : "")]);
    for (const a of Array.isArray(d.addresses) ? d.addresses : []) {
      if (!a || typeof a !== "object") continue;
      const head = str(a.address) + " (" + str(a.class) + ")";
      const r = a.rdap;
      if (a.class !== "public") { out.push(["address", head + ": no RDAP query"]); continue; }
      if (!r || typeof r !== "object") { out.push(["address", head + ": no RDAP record kept"]); continue; }
      out.push(["address", head]);
      out.push(["holder", str(r.holder) || "holder not given"]);
      if (r.name || r.cidr) out.push(["network", [str(r.name), str(r.cidr)].filter(Boolean).join(" ")]);
      if (r.country) out.push(["registry country", str(r.country) + " (" + note + (r.country_source === "holder" ? "; from the holder's registration address" : "") + ")"]);
      if (r.city || r.city_region) out.push(["city", [str(r.city), str(r.city_region)].filter(Boolean).join(", ") + " (" + CITY_NOTE + ")"]);
      if (arr(r.asns).length) out.push(["asn", arr(r.asns).map((n) => "AS" + n).join(", ")]);
      if (r.registry) out.push(["registry", str(r.registry)]);
      const dates = [["registered", "registered"], ["last_changed", "changed"], ["looked_at", "looked up"]]
        .filter(([k]) => r[k]).map(([k, w]) => w + " " + day(r[k]));
      if (dates.length) out.push(["dates", dates.join(", ")]);
    }
    const dom = d.domain;
    if (dom && typeof dom === "object") {
      out.push(["domain", str(dom.domain)]);
      out.push(["registrar", str(dom.registrar) || "registrar not given"]);
      const dd = [["created", "created"], ["expires", "expires"], ["looked_at", "looked up"]].filter(([k]) => dom[k]).map(([k, w]) => w + " " + day(dom[k]));
      if (dd.length) out.push(["domain dates", dd.join(", ")]);
      if (Array.isArray(dom.nameservers) && dom.nameservers.length) out.push(["nameservers", dom.nameservers.map(str).join(", ")]);
      if (Array.isArray(dom.status) && dom.status.length) out.push(["domain status", dom.status.map(str).join(", ")]);
    }
    const seen = new Set();                    // 0.21.0 (G5): role mailboxes of the addresses and the domain
    for (const src of [...arr(d.addresses).map((a) => a && a.rdap), dom]) {
      for (const c of arr(src && src.contacts)) {
        if (!c || typeof c !== "object" || seen.has(str(c.role) + " " + str(c.email))) continue;
        seen.add(str(c.role) + " " + str(c.email));
        out.push(["contact", str(c.email) + " (" + str(c.role) + ")"]);
      }
    }
    const cc = Array.isArray(d.countries) ? d.countries.map(str).filter(Boolean) : [];
    out.push(["measured region", (ccList(cc) || "-") + " (" + note + ")"]);
    const region = doc.endpoint && typeof doc.endpoint === "object" ? str(doc.endpoint.region) : "";
    const m = doc.measured && typeof doc.measured === "object" ? doc.measured : {};
    const listed = doc.endpoint && typeof doc.endpoint === "object" ? arr(doc.endpoint.listed_countries) : [];
    if (region) out.push(["listed region", region + (listed.length ? " [" + ccList(listed) + "]" : "") + ": " + compareText(m.compared, region)]);
    return out;
  }

  // the Overview block for a /api/model/<id>/host (or /api/endpoint-host) reply; null for a file profile.
  // 0.20.4 (backlog 172): the server says the host-details store could not be read now (never "not looked up")
  function unreadable(r) { return r.unreadable === true; }   // 0.21.1 (backlog 189): the server's flag, not its wording

  // opts.onLookup: the Look up button's handler (shown when the host was not looked up)
  function hostBlock(h, reply, opts) {
    const r = reply || {};
    if (r.reason === "file profile") return null;
    const head = h("h3", { text: "Host details" });
    if (r.available && r.doc) {
      const rows = hostFacts(r.doc).map(([k, v]) => h("tr", {}, h("td", {}, h("code", { text: M.show(k, 60) })), M.longCell(h, M.show(v, 2000))));
      return h("div", { class: "panel host-details" }, head,
        M.evTable(h, h("tr", {}, h("th", { text: "Fact" }), h("th", { text: "Value" })), rows),
        h("p", { class: "muted small", text: "Measured region: the " + noteOf(r.doc) + ". Evidence, not a verdict." }));
    }
    if (r.reason === "local server") return h("div", { class: "panel host-details" }, head, h("p", { class: "muted", text: "local server: no host details" }));
    if (unreadable(r)) return h("div", { class: "panel host-details" }, head, h("p", { class: "muted", text: M.show(r.reason, 200) }));
    return h("div", { class: "panel host-details" }, head,
      h("p", { class: "muted" }, "host not looked up ",
        opts && opts.onLookup ? h("button", { type: "button", class: "small-btn host-lookup", text: "Look up",
                                              title: "mll endpoints lookup (DNS and RDAP, no key): runs at once in the console", onclick: opts.onLookup }) : null),
      r.error ? h("p", { class: "bad small", text: M.show(r.error, 400) }) : null);
  }

  // the Map panel's one line: `<CC…> · <holder> · <date>`, or why there is none (DOM-free)
  function hostLine(reply) {
    const r = reply || {};
    if (r.available && r.doc) {
      const d = r.doc.details || {};
      const cc = Array.isArray(d.countries) ? d.countries.map(str).filter(Boolean).join(",") : "";
      const first = (Array.isArray(d.addresses) ? d.addresses : []).map((a) => a && a.rdap).find(Boolean);
      const who = first ? (str(first.holder) || str(first.name) || "holder not given") : "no RDAP record";
      return [cc || "no country", who, day(d.looked_at) || "?"].join(" · ");
    }
    if (r.reason === "local server") return "local server";
    if (r.reason === "file profile") return "";
    if (unreadable(r)) return "host details cannot be read right now";
    return "host not looked up";
  }

  // the line's nodes: the text, the region note when a measured region is shown, or a Look up button
  function hostLineNodes(h, reply, onLookup) {
    const r = reply || {};
    const text = hostLine(r);
    if (r.available && r.doc) return [h("span", { text: M.show(text, 300) }), h("div", { class: "muted small", text: "(" + noteOf(r.doc) + ")" })];
    return [h("span", { class: "muted", text: text }),
            r.reason !== "local server" && !unreadable(r) && onLookup ? h("button", { type: "button", class: "tiny-btn host-lookup", text: "Look up", onclick: onLookup }) : null];
  }

  // ---------------------------------------------------------------- the Endpoints view's table (DOM-free)
  function measuredText(m) {
    if (!m || typeof m !== "object") return "-";
    return (Array.isArray(m.countries) ? m.countries.map(str).filter(Boolean).join(",") : "") || "none";
  }
  function sortValue(r, key, stats) {
    if (key === "measured") return r.measured ? measuredText(r.measured) : "";
    if (key === "looked") return r.measured ? str(r.measured.looked_at) : "";
    const fx = factsOf(stats, r.name);
    if (key === "provider") return arr(fx && fx.holders).map(str).join(", ");
    if (key === "asn") return arr(fx && fx.asns).map((n) => String(n).padStart(10, "0")).join(",");
    return str(r[key]);
  }

  // filter (every word of the query in the row's haystack, case-insensitive, 1-2 characters as whole tokens; 0.21.0: the stored facts too when the
  // statistics document is given), sort by a column (desc = reversed; rows without a value last), cut to MAX_ROWS
  function endpointRows(rows, f, stats) {
    const o = f || {};
    const words = str(o.q).trim().toLowerCase().split(/\s+/).filter(Boolean);
    const all = (Array.isArray(rows) ? rows : []).filter((r) => {
      if (!r || typeof r !== "object") return false;
      if (!words.length) return true;
      const hay = haystack(r, factsOf(stats, r.name));
      const tokens = words.some((w) => w.length <= 2) ? new Set(hay.split(/[^\p{L}\p{N}]+/u)) : null;
      // a word of one or two characters (a country code: `us`, `cn`) matches a whole token; longer words any part
      return words.every((w) => (w.length <= 2 ? tokens.has(w) : hay.includes(w)));
    });
    const key = COLS.some((c) => c.key === o.sort) ? o.sort : "name";
    const dir = o.desc ? -1 : 1;
    all.sort((a, b) => {
      const va = sortValue(a, key, stats), vb = sortValue(b, key, stats);
      if (!va !== !vb) return va ? -1 : 1;
      return dir * va.localeCompare(vb) || str(a.name).localeCompare(str(b.name));
    });
    return { rows: all.slice(0, MAX_ROWS), rest: Math.max(0, all.length - MAX_ROWS), total: all.length };
  }

  function lookedText(r) {
    if (r.local) return "local server";
    return r.measured ? (day(r.measured.looked_at) || "?") : "not looked up";
  }

  function listedCell(h, r) {
    const codes = arr(r.listed_countries);
    const text = codes.length ? ccList(codes) : str(r.region);
    return h("td", { text: M.show(text || "", 60), title: r.region ? M.show(r.region, 120) : undefined });
  }
  function providerText(fx) { return arr(fx && fx.holders).map(str).join(", "); }
  function asnText(fx) { return arr(fx && fx.asns).map((n) => "AS" + n).join(", "); }

  function renderEndpoints(h, view, f, stats) {
    const o = f || {};
    const head = h("tr", {}, COLS.map((c) => h("th", {}, h("button", { type: "button", class: "linkish", "data-sort": c.key,
      "aria-sort": o.sort === c.key ? (o.desc ? "descending" : "ascending") : undefined,
      text: c.label + (o.sort === c.key ? (o.desc ? " ▼" : " ▲") : "") }))), h("th", { text: "" }));
    const body = view.rows.map((r, i) => h("tr", { class: r.local ? "local" : null },
      h("td", {}, h("code", { text: M.show(r.name, 60) })), M.longCell(h, M.show(r.location, 400)),
      h("td", { text: M.show(r.style, 20) }), listedCell(h, r),
      h("td", { title: r.measured ? arr(r.measured.countries).map(countryName).join(", ") : undefined },
        M.show(r.measured ? (ccList(r.measured.countries) || "none") : "-", 80),
        r.measured && r.measured.compared === "differs" ? h("span", { class: "badge warn", title: DIFFERS, text: "differs" }) : null),
      h("td", { text: M.show(providerText(factsOf(stats, r.name)), 120) }),
      h("td", { text: M.show(asnText(factsOf(stats, r.name)), 60) }),
      h("td", { text: lookedText(r) }),
      h("td", {}, r.measured ? h("button", { type: "button", class: "tiny-btn", "data-act": "show", "data-i": String(i), text: "Show" }) : null,
        r.local ? null : h("button", { type: "button", class: "tiny-btn", "data-act": "lookup", "data-i": String(i), text: "Look up" }))));
    return M.evTable(h, head, body);
  }

  // ---------------------------------------------------------------- 0.17.0: cards, the pane's sections (DOM-free)
  const VIEW_KEY = "mll-gui.endpoints.view";
  const VIEWS = ["cards", "table"];
  function loadView(storage) {
    try { const v = storage ? storage.getItem(VIEW_KEY) : null; return VIEWS.includes(v) ? v : "cards"; } catch (e) { return "cards"; }
  }
  function saveView(storage, v) {
    if (!storage || !VIEWS.includes(v)) return;
    try { storage.setItem(VIEW_KEY, v); } catch (e) { /* default next time */ }
  }

  // a URL shortened in the middle for a card (the full one is the title)
  function shortUrl(u, max) {
    const s = str(u), n = max || 48;
    if (s.length <= n) return s;
    const keep = Math.floor((n - 1) / 2);
    return s.slice(0, keep) + "…" + s.slice(s.length - (n - 1 - keep));
  }

  function renderCards(h, view, stats) {
    return h("ul", { class: "ep-cards", role: "list" }, view.rows.map((r, i) => {
      const m = r.measured;
      const fx = factsOf(stats, r.name);
      const extra = [providerText(fx), arr(fx && fx.cities).map(str).join("; "), asnText(fx)].filter(Boolean).join(" · ");
      return h("li", { class: "ep-card" + (r.local ? " local" : "") },
        h("button", { type: "button", class: "ep-card-btn", "data-act": "show", "data-i": String(i), title: "show the host details" },
          h("span", { class: "ep-name", text: M.show(r.name, 60) }),
          r.local ? h("span", { class: "badge", text: "local" }) : null,
          h("span", { class: "ep-url", title: M.show(r.location, 400), text: M.show(shortUrl(r.location, 48), 60) }),
          h("span", { class: "muted small", text: [r.style, r.auth ? "auth " + r.auth : ""].filter(Boolean).map((x) => M.show(x, 30)).join(" · ") }),
          h("span", { class: "small", title: r.region ? M.show(r.region, 120) : undefined,
                      text: "listed: " + M.show(arr(r.listed_countries).length ? ccList(r.listed_countries) : (r.region || "-"), 60)
                            + " · measured: " + M.show(m ? (ccList(m.countries) || "none") : "-", 60) },
            m && m.compared === "differs" ? h("span", { class: "badge warn", title: DIFFERS, text: "differs" }) : null),
          m ? h("span", { class: "muted small", text: "(" + noteOf(m) + ")" }) : null,
          extra ? h("span", { class: "small ep-facts", text: M.show(extra, 200) }) : null,
          h("span", { class: "muted small", text: r.local ? "local server" : m ? "looked up " + (day(m.looked_at) || "?") : "not looked up" })),
        r.local ? null : h("button", { type: "button", class: "tiny-btn", "data-act": "lookup", "data-i": String(i), text: "Look up" }));
    }));
  }

  const SECTIONS = [["Host", ["host", "looked up"]], ["Addresses", ["address", "holder", "network", "registry country", "city", "asn", "registry", "dates"]],
                    ["Domain", ["domain", "registrar", "domain dates", "nameservers", "domain status"]],
                    ["Contacts", ["contact"]],
                    ["Region", ["measured region", "listed region"]]];
  // hostFacts' rows grouped for the detail pane, in order; empty sections dropped
  function hostSections(doc) {
    const facts = hostFacts(doc);
    return SECTIONS.map(([title, keys]) => [title, facts.filter(([k]) => keys.includes(k))]).filter(([, rows]) => rows.length);
  }

  function hostPane(h, title, reply, opts) {
    const r = reply || {};
    const o = opts || {};
    const head = h("div", { class: "ep-pane-head" }, h("h3", { text: M.show(title, 300) }),
      o.onLookup ? h("button", { type: "button", class: "small-btn host-lookup", text: r.available ? "Look up again" : "Look up",
                                 title: "mll endpoints lookup (DNS and RDAP, no key): runs at once in the console", onclick: o.onLookup }) : null,
      o.onClose ? h("button", { type: "button", class: "tiny-btn", text: "Close", onclick: o.onClose }) : null);
    if (r.available && r.doc) {
      return h("div", { class: "panel host-details ep-pane" }, head,
        hostSections(r.doc).map(([t, rows]) => h("section", {}, h("h4", { text: t }),
          M.evTable(h, h("tr", {}, h("th", { text: "Fact" }), h("th", { text: "Value" })),
            rows.map(([k, v]) => h("tr", {}, h("td", {}, h("code", { text: M.show(k, 60) })), M.longCell(h, M.show(v, 2000))))))),
        h("p", { class: "muted small", text: "Measured region: the " + noteOf(r.doc) + ". Evidence, not a verdict." }));
    }
    return h("div", { class: "panel host-details ep-pane" }, head,
      h("p", { class: "muted", text: r.reason === "local server" ? "local server: no host details" : unreadable(r) ? M.show(r.reason, 200) : "host not looked up" }),
      r.error ? h("p", { class: "bad small", text: M.show(r.error, 400) }) : null);
  }

  // ---------------------------------------------------------------- the view (browser only)
  const st = { rows: null, error: null, filter: { q: "", sort: "name", desc: false }, ctx: null, box: null, view: null, pane: null,
              stats: null, statsMsg: "", statsOpen: null };
  function storage() { try { return root.localStorage; } catch (e) { return null; } }

  async function load() {
    const msg = M.$("ep-msg");
    if (msg) msg.textContent = "reading the known endpoints…";
    const r = await M.api("GET", "/api/reads/endpoints");
    if (r.status === 429) { if (msg) msg.textContent = "the list is being read for another view: press Refresh"; return; }
    if (r.status !== 200) { if (msg) msg.textContent = M.show(r.data && r.data.error, 400); return; }
    st.rows = Array.isArray(r.data.endpoints) ? r.data.endpoints : [];
    st.error = r.data.error || null;
    if (msg) msg.textContent = st.error ? "endpoints: " + M.show(st.error, 400) : "";
    const s = await M.api("GET", "/api/endpoint-stats");          // 0.21.0 (G2)
    st.stats = s.status === 200 && s.data && s.data.available ? s.data.doc : null;
    st.statsMsg = s.status === 200 && s.data && !s.data.available ? str(s.data.reason) : s.status !== 200 ? "statistics: " + str(s.data && s.data.error) : "";
    paint();
  }

  // the pane: one endpoint (by name) or one typed URL; `pane` remembers which, for the refresh after a Look up
  async function showPane(target) {
    const box = M.$("ep-detail");
    if (!box) return;
    st.pane = target;
    box.hidden = false;
    const title = target.name ? str(target.name) + " · " + str(target.location) : str(target.url);
    M.clear(box).append(M.el("p", { class: "muted", text: "reading " + M.show(title, 200) + "…" }));
    const q = target.name ? "name=" + encodeURIComponent(str(target.name)) : "url=" + encodeURIComponent(str(target.url));
    const g = await M.api("GET", "/api/endpoint-host?" + q);
    if (!box.isConnected || st.pane !== target) return;
    // a 200 carries the reason (0.19.2, G2: a known name answers 200 "not looked up" or "local server"); a 404 (a URL
    // not looked up, an unknown name) reads as "not looked up" (said once); other refusals keep their text
    const reply = g.status === 200 ? g.data : { available: false, reason: "not looked up", error: g.status === 404 ? null : g.data && g.data.error };
    const local = target.local || reply.reason === "local server";
    M.clear(box).append(hostPane(M.el, title, reply, { onLookup: local ? null : () => lookup(target.name ? { name: target.name } : { url: target.url }),
                                                     onClose: () => { st.pane = null; M.clear(box); box.hidden = true; } }));
  }

  // owner (2026-11-29): Look up runs at once in the console (keyless DNS + RDAP, no plan), then the table is read again
  async function runLookup(t, ctx) {
    const v = lookupValues(t);
    if (!v) return null;
    if (!M.consoleRun) { if (ctx) ctx.advanced(LOOKUP, v); return null; }
    return M.consoleRun(LOOKUP, v, "run");
  }

  // 0.17.0: after a Look up the list is read again and the pane (when it shows that target) refreshed
  async function lookup(t) {
    const res = await runLookup(t, st.ctx);
    if (res && res.done === "run" && st.box && st.box.isConnected) {
      await load();
      if (st.pane && ((t.name && st.pane.name === t.name) || (t.url && st.pane.url === t.url))) showPane(st.pane);
    }
    return res;
  }

  // what the box names: a URL as typed, a known endpoint's name, or (0.21.0, G3) a bare host or IP address looked up
  // over HTTPS; anything else is only a search
  function typedTarget(v) {
    const s = str(v).trim();
    if (/^[a-z][a-z0-9+.-]*:\/\//i.test(s)) return { url: s };
    if (/^[a-z][a-z0-9-]{1,63}$/.test(s)) return { name: s, location: "" };
    if (s.length <= 253 && /^(?=.*[a-z])[a-z0-9-]+(\.[a-z0-9-]+)+$/i.test(s)) return { url: HTTPS + s.toLowerCase() };
    if (/^\d{1,3}(\.\d{1,3}){3}$/.test(s) && s.split(".").every((x) => Number(x) <= 255)) return { url: HTTPS + s };
    if (/^[0-9a-f:]+$/i.test(s) && s.includes(":") && s.length <= 45) return { url: HTTPS + "[" + s.toLowerCase() + "]" };
    return null;
  }

  // ---------------------------------------------------------------- 0.21.0 (G2): the statistics (DOM-free)
  const STAT_SECTIONS = [["by_country", "Countries"], ["by_city", "Cities"], ["by_holder", "Providers"], ["by_asn", "ASNs"],
                         ["by_registry", "Registries"], ["by_registrar", "Registrars"]];
  // [{title, items: [{label, title, count, search}]}] for the panel; empty sections dropped
  function statsSections(doc) {
    const d = doc && typeof doc === "object" ? doc : {};
    const out = [];
    for (const [key, title] of STAT_SECTIONS) {
      const items = arr(d[key]).filter((x) => x && typeof x === "object").map((x) => {
        const v = x.value, n = arr(x.endpoints).length;
        if (key === "by_country") return { label: ccText(v), title: countryName(v) + " (" + NOTE + ")", count: n, search: str(v) };
        if (key === "by_asn") return { label: "AS" + v, title: "", count: n, search: "AS" + v };
        if (key === "by_city") return { label: str(v), title: CITY_NOTE, count: n, search: str(v) };
        return { label: str(v), title: "", count: n, search: str(v) };
      });
      if (items.length) out.push({ title, items, more: !!(d.truncated && d.truncated[key]) });
    }
    const r = d.regions && typeof d.regions === "object" ? d.regions : null;
    if (r) out.push({ title: "Listed vs measured", items: [["same", "same"], ["differs", "differs"], ["not_compared", "not compared"],
      ["not_looked_up", "not looked up"], ["local", "local"]].map(([k, w]) => ({ label: w, title: k === "differs" ? DIFFERS : "", count: Number(r[k]) || 0, search: "" }))
      .filter((x) => x.count) });
    const shared = arr(d.shared).filter((g) => g && typeof g === "object").map((g) => ({
      label: str(g.kind) + " " + (g.kind === "address" || g.kind === "network" ? str(g.value) : str(g.value)),
      title: arr(g.endpoints).map(str).join(", "), count: arr(g.endpoints).length, search: str(g.value).split(", ")[0] }));
    if (shared.length) out.push({ title: "Shared infrastructure", items: shared, note: "evidence, not a verdict" });
    const cts = arr(d.contacts).filter((c) => c && typeof c === "object").map((c) => ({
      label: str(c.email), title: str(c.role) + ": " + arr(c.endpoints).map(str).join(", "), count: arr(c.endpoints).length, search: str(c.email) }));
    if (cts.length) out.push({ title: "Role mailboxes", items: cts });
    return out;
  }

  function renderStats(h, doc, onPick) {
    return h("div", { class: "ep-stats" }, statsSections(doc).map((s) => h("section", { class: "ep-stat" },
      h("h4", { text: s.title + (s.note ? " (" + s.note + ")" : "") }),
      h("ul", { class: "ep-stat-list", role: "list" }, s.items.slice(0, 12).map((x) => h("li", {},
        x.search ? h("button", { type: "button", class: "linkish", title: M.show(x.title || ("search for " + x.search), 300),
                                 "data-search": M.show(x.search, 200), text: M.show(x.label, 80), onclick: onPick ? () => onPick(x.search) : undefined })
          : h("span", { title: x.title ? M.show(x.title, 300) : undefined, text: M.show(x.label, 80) }),
        h("span", { class: "muted small", text: " " + x.count }))),
        s.items.length > 12 || s.more ? h("li", { class: "muted small", text: "+" + (s.items.length > 12 ? s.items.length - 12 : "") + " more (mll endpoints stats --json)" }) : null))));
  }

  // "Look up a URL or host": nothing runs on typing; the button runs the lookup, then shows what it kept
  async function lookupTyped() {
    const v = str(M.$("ep-url") && M.$("ep-url").value).trim();
    const msg = M.$("ep-msg");
    if (!v) { if (msg) msg.textContent = "type a URL, a host, an IP address or a known endpoint name"; return; }
    const target = typedTarget(v);
    if (!target) { if (msg) msg.textContent = "that is a search, not a host: type a URL, a host name, an IP address or a known endpoint name to look one up"; return; }
    st.pane = target;
    await lookup(target);
    if (st.box && st.box.isConnected) showPane(target);
  }

  function loadStatsOpen(storage) {
    try { return !storage || storage.getItem(STATS_KEY) !== "closed"; } catch (e) { return true; }
  }
  function saveStatsOpen(storage, open) {
    if (!storage) return;
    try { if (open) storage.removeItem(STATS_KEY); else storage.setItem(STATS_KEY, "closed"); } catch (e) { /* open next time */ }
  }

  function setSearch(v) {
    const q = M.$("ep-url");
    if (q) q.value = v;
    st.filter.q = v;
    paint();
  }

  function paintStats() {
    const box = M.$("ep-stats");
    if (!box) return;
    M.clear(box);
    if (st.statsOpen === null) st.statsOpen = loadStatsOpen(storage());
    const toggle = M.el("button", { type: "button", class: "small-btn", "aria-expanded": st.statsOpen ? "true" : "false",
      text: (st.statsOpen ? "▾ " : "▸ ") + "Statistics", onclick: () => { st.statsOpen = !st.statsOpen; saveStatsOpen(storage(), st.statsOpen); paintStats(); } });
    box.append(toggle);
    if (!st.statsOpen) return;
    if (!st.stats) { box.append(M.el("p", { class: "muted small", text: M.show(st.statsMsg || "no statistics yet: look the endpoints up", 300) })); return; }
    box.append(renderStats(M.el, st.stats, setSearch),
      M.el("p", { class: "muted small", text: "Countries and cities: the " + NOTE + ". Shared infrastructure and differences are evidence, not a verdict." }));
  }

  function paint() {
    if (!st.box || !st.rows) return;
    paintStats();
    const view = endpointRows(st.rows, st.filter, st.stats);
    const out = M.clear(M.$("ep-out"));
    out.append(M.el("p", { class: "muted", text: view.rows.length + " of " + st.rows.length + " endpoints" +
      (view.rest ? " (" + view.rest + " more: narrow the filter)" : "") }));
    const t = st.view === "table" ? renderEndpoints(M.el, view, st.filter, st.stats) : renderCards(M.el, view, st.stats);
    t.addEventListener("click", (ev) => {
      const b = ev.target.closest && ev.target.closest("button");
      if (!b) return;
      const s = b.getAttribute("data-sort");
      if (s) { st.filter.desc = st.filter.sort === s ? !st.filter.desc : false; st.filter.sort = s; paint(); return; }
      const r = view.rows[Number(b.getAttribute("data-i"))];
      if (!r) return;
      if (b.getAttribute("data-act") === "show") showPane({ name: r.name, location: r.location, local: r.local });
      else if (b.getAttribute("data-act") === "lookup" && !r.local) lookup({ name: r.name });
    });
    out.append(t);
  }

  function mount(container, ctx) {
    st.ctx = ctx;
    st.box = container;
    const el = M.el;
    if (!st.view) st.view = loadView(storage());
    const sortSel = el("select", { id: "ep-sort", "aria-label": "sort endpoints" },
      COLS.map((c) => el("option", { value: c.key, text: "sort: " + c.label, selected: st.filter.sort === c.key })));
    sortSel.addEventListener("change", () => { st.filter.sort = sortSel.value; st.filter.desc = false; paint(); });
    const viewSw = el("div", { class: "modes", role: "radiogroup", "aria-label": "endpoints view" },
      VIEWS.map((v) => el("button", { type: "button", role: "radio", class: "small-btn" + (st.view === v ? " active" : ""), "data-view": v,
                                      "aria-checked": st.view === v ? "true" : "false", text: v === "cards" ? "Cards" : "Table",
                                      onclick: () => { st.view = v; saveView(storage(), v);
                                                       for (const b of viewSw.querySelectorAll("button")) { const on = b.getAttribute("data-view") === v;
                                                         b.classList.toggle("active", on); b.setAttribute("aria-checked", on ? "true" : "false"); }
                                                       paint(); } })));
    // 0.21.0 (G3): one box: typing searches every stored fact; Enter or Look up looks a URL, name, host or IP up
    const url = el("input", { type: "search", id: "ep-url", placeholder: "search: name, IP, country, city, provider, ASN, contact… or a URL/host to look up",
                              autocomplete: "off", spellcheck: "false", "aria-label": "search the endpoints, or a URL or host to look up",
                              maxlength: "2048", value: st.filter.q });
    url.addEventListener("input", () => { st.filter.q = url.value; paint(); });
    url.addEventListener("keydown", (ev) => { if (ev.key === "Enter") { ev.preventDefault(); lookupTyped(); } });
    container.append(el("h2", { text: "Endpoints" }),
      el("p", { class: "muted", text: "The known endpoints (shipped and $MODELLENS_HOME/endpoints.yaml) with what `mll endpoints " +
        "lookup` kept for their hosts. Measured region = the " + NOTE + "; a difference from the listed region is evidence, not a " +
        "verdict. Look up (DNS and RDAP, no key) runs at once in the console." }),
      el("div", { class: "actions ep-urlbox" }, el("label", { for: "ep-url", text: "Search or look up" }), url,
        el("button", { type: "button", class: "primary", text: "Look up", title: "look up the URL, host, IP or endpoint name in the box", onclick: () => lookupTyped() })),
      el("div", { class: "actions" }, sortSel, viewSw,
        el("button", { type: "button", text: "Look up new", title: "mll endpoints lookup --all --new: only endpoints not looked up yet or left unfinished",
                       onclick: () => lookup({ all: true, only_new: true }) }),
        el("button", { type: "button", text: "Look up all", onclick: () => lookup({ all: true }) }),
        el("button", { type: "button", text: "Refresh", onclick: () => load() })),
      el("p", { id: "ep-msg", class: "muted" }),
      el("div", { id: "ep-stats", class: "panel ep-stats-box" }),
      el("div", { class: "ep-split" }, el("div", { id: "ep-out" }), el("aside", { id: "ep-detail", class: "ep-detail", hidden: true, "aria-label": "host details" })));
    return load();
  }

  const out = { lookupValues, runLookup, hostFacts, hostBlock, hostLine, hostLineNodes, endpointRows, renderEndpoints, measuredText,
                renderCards, hostSections, hostPane, shortUrl, typedTarget, loadEndpointsView: loadView, saveEndpointsView: saveView,
                flag, countryName, ccText, endpointHaystack: haystack, statsSections, renderStats, ENDPOINT_STATS_KEY: STATS_KEY,
                ENDPOINTS_VIEW_KEY: VIEW_KEY,
                ENDPOINT_COLS: COLS, ENDPOINT_MAX_ROWS: MAX_ROWS, HOST_NOTE: NOTE };
  Object.assign(M, out);
  M.endpointsView = { mount, load, lookupTyped, showPane };
  if (typeof module !== "undefined") module.exports = out;
})(typeof window !== "undefined" ? window : globalThis);
