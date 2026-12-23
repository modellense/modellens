// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.17.0: Cards | Table (localStorage mll-gui.endpoints.view, default Cards; filter and
// sort shared), a detail pane beside the list with the stored RDAP/DNS document in sections, Look up there and a
// refresh after it, and "Look up a URL or host": `endpoints lookup <URL>` in the console, then /api/endpoint-host?url=.
// mll-gui 0.15.0 (plan): host details in the workbench. What `mll endpoints
// lookup` kept (addresses, holder, network, registry country, registry, domain, dates) as the Overview block, the Map
// panel's one line and the Endpoints view (0.24.0: Discover's Endpoints and hosts tab, #/discover/endpoints). Reads only: /api/model/<id>/host, /api/endpoint-host?name=,
// /api/reads/endpoints. "Look up" runs `endpoints lookup` at once in the console (keyless DNS + RDAP,
// no plan; `runLookup`). The measured region is always shown with its note: the registry
// country of the address holder, not where the servers are. Every element through `h`/`el` and textContent.
// mll-gui 0.21.0: Look up new (`endpoints lookup --all --new`), a Statistics panel from
// /api/endpoint-stats (countries, cities, holders, ASNs, registries, registrars, listed vs measured, shared
// infrastructure, role mailboxes; a value click puts it in the search box), one box that searches every stored fact
// and looks up a URL, name, bare host or IP, country codes with their regional-indicator flag (text, no asset).
// mll-gui 0.22.0: the Statistics panel as charts (tiles, sorted bars with flags, donut, one stacked
// bar, a shared-infrastructure graph; counts always as text; "Table view"), "Filter endpoints" (typing filters only,
// nothing is sent; an empty result for a URL/host/IP offers Fetch host details), Look up → Fetch host details wording,
// and a measured HK/MO shown with CN when the core compared it with a listed China as the same (COUNTRY_GROUPS).
// mll-gui 0.30.0: a world map of the measured countries beside the Countries bars (Natural
// Earth 1:110m outlines from world.js, M.WORLD; fixed count bins in the --map-* amber ramp; countries without a shape
// listed under it as "Not on the map"; Table view leaves it out, its Countries table being its table view).
// mll-gui 0.44.0: Shared infrastructure as a star map (starModel/renderStar): endpoints on a ring in
// address-holder arcs, each other shared value a hub with a curve to each endpoint, a side list largest first; hover/focus lights a
// value's or an endpoint's links, a click filters as before. The two-column graph (renderGraph) is gone; graphModel stays.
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
                { key: "looked", label: "Host details fetched" }];
  // 0.22.0 (G2): every button that runs `endpoints lookup` says what it sends
  const FETCH_TITLE = "Sends DNS and RDAP queries to public registries. No key is sent.";
  const FETCH = "Fetch host details";
  const REFRESH = "Refresh host details";
  // 0.22.0 (G3): pinned equal to core hostinfo.COUNTRY_GROUPS (core 0.48.2); names fixed for the title
  const COUNTRY_GROUPS = { CN: ["CN", "HK", "MO"] };
  const GROUP_NAMES = { CN: "China", HK: "Hong Kong", MO: "Macao" };
  const TABLE_KEY = "mll-gui.endpoints.stats-table";
  const CITY_NOTE = "registry city of the address holder, not where the servers are";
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

  // 0.22.0 (G3): the measured codes as shown. When the core compared them `same` and a measured HK or MO meets a listed CN
  // only through COUNTRY_GROUPS, the root and the member are shown together, neutral,
  // with a title saying why. {text, title, grouped}; otherwise the plain list.
  // [root, member] when the listed code is a group root and the measured code a member (one direction:)
  function groupOf(listedCc, measuredCc) {
    const members = COUNTRY_GROUPS[listedCc];
    return members && listedCc !== measuredCc && members.includes(measuredCc) ? [listedCc, measuredCc] : null;
  }
  function measuredRegion(countries, listed, compared) {
    const ms = arr(countries).map(str).filter(Boolean);
    const ls = arr(listed).map(str).filter(Boolean);
    const plain = { text: ccList(ms), title: "", grouped: false };
    if (compared !== "same" || !ms.length) return plain;
    const shown = [], titles = [];
    for (const m of ms) {
      if (ls.includes(m)) { if (!shown.includes(m)) shown.push(m); continue; }
      const g = ls.map((l) => groupOf(l, m)).find(Boolean);
      if (!g) { if (!shown.includes(m)) shown.push(m); continue; }
      for (const c of g) if (!shown.includes(c)) shown.push(c);
      titles.push(GROUP_NAMES[g[1]] + " (" + g[1] + ") is part of " + GROUP_NAMES[g[0]] + " (" + g[0] + ")");
    }
    if (!titles.length) return plain;
    shown.sort((a, b) => (COUNTRY_GROUPS[b] ? 1 : 0) - (COUNTRY_GROUPS[a] ? 1 : 0));
    return { text: ccList(shown), title: titles.join("; "), grouped: true };
  }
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
    const region = doc.endpoint && typeof doc.endpoint === "object" ? str(doc.endpoint.region) : "";
    const m = doc.measured && typeof doc.measured === "object" ? doc.measured : {};
    const listed = doc.endpoint && typeof doc.endpoint === "object" ? arr(doc.endpoint.listed_countries) : [];
    const mr = measuredRegion(cc, listed, m.compared);
    out.push(["measured region", (mr.text || "-") + " (" + note + (mr.grouped ? "; " + mr.title : "") + ")"]);
    if (region) out.push(["listed region", region + (listed.length ? " [" + ccList(listed) + "]" : "") + ": " + compareText(m.compared, region)]);
    return out;
  }

  // the Overview block for a /api/model/<id>/host (or /api/endpoint-host) reply; null for a file profile.
  // 0.20.4 (backlog 172): the server says the host-details store could not be read now (never "not looked up")
  function unreadable(r) { return r.unreadable === true; }   // 0.21.1 (backlog 189): the server's flag, not its wording

  // opts.onLookup: the Fetch host details button's handler (shown when no host details are stored)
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
      h("p", { class: "muted" }, "host details not fetched ",
        opts && opts.onLookup ? h("button", { type: "button", class: "small-btn host-lookup", text: FETCH,
                                              title: FETCH_TITLE, onclick: opts.onLookup }) : null),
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
    return "host details not fetched";
  }

  // the line's nodes: the text, the region note when a measured region is shown, or a Fetch host details button
  function hostLineNodes(h, reply, onLookup) {
    const r = reply || {};
    const text = hostLine(r);
    if (r.available && r.doc) return [h("span", { text: M.show(text, 300) }), h("div", { class: "muted small", text: "(" + noteOf(r.doc) + ")" })];
    return [h("span", { class: "muted", text: text }),
            r.reason !== "local server" && !unreadable(r) && onLookup ? h("button", { type: "button", class: "tiny-btn host-lookup", text: FETCH, title: FETCH_TITLE, onclick: onLookup }) : null];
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
    return r.measured ? (day(r.measured.looked_at) || "?") : "not fetched";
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
    const cur = o.sort ? { key: o.sort, desc: Boolean(o.desc) } : null;
    const head = h("tr", {}, COLS.map((c) => h("th", { "aria-sort": M.sortDir(cur, c.key) || undefined },
      M.sortButton(h, c.label, M.sortDir(cur, c.key), { "data-sort": c.key }))), h("th", { text: "" }));
    const body = view.rows.map((r, i) => h("tr", { class: r.local ? "local" : null },
      h("td", {}, h("code", { text: M.show(r.name, 60) }), savedButton(h, r, i)), M.longCell(h, M.show(r.location, 400)),
      h("td", { text: M.show(r.style, 20) }), listedCell(h, r),
      measuredCell(h, r),
      h("td", { text: M.show(providerText(factsOf(stats, r.name)), 120) }),
      h("td", { text: M.show(asnText(factsOf(stats, r.name)), 60) }),
      h("td", { text: lookedText(r) }),
      h("td", {}, r.measured ? h("button", { type: "button", class: "tiny-btn", "data-act": "show", "data-i": String(i), text: "Show" }) : null,
        r.local ? null : h("button", { type: "button", class: "tiny-btn", "data-act": "lookup", "data-i": String(i),
                                       text: FETCH, title: FETCH_TITLE }))));
    return M.evTable(h, head, body);
  }
  function measuredOf(r) {
    const m = r.measured;
    return m ? measuredRegion(m.countries, r.listed_countries, m.compared) : { text: "", title: "", grouped: false };
  }
  function measuredCell(h, r) {
    const mr = measuredOf(r);
    const names = r.measured ? arr(r.measured.countries).map(countryName).join(", ") : "";
    return h("td", { class: mr.grouped ? "grouped" : null, title: mr.grouped ? mr.title : (names || undefined) },
      M.show(r.measured ? (mr.text || "none") : "-", 80),
      r.measured && r.measured.compared === "differs" ? h("span", { class: "badge warn", title: DIFFERS, text: "differs" }) : null);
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
                            + " · measured: " + M.show(m ? (measuredOf(r).text || "none") : "-", 60) },
            measuredOf(r).grouped ? h("span", { class: "muted small grouped", title: measuredOf(r).title, text: " (" + measuredOf(r).title + ")" }) : null,
            m && m.compared === "differs" ? h("span", { class: "badge warn", title: DIFFERS, text: "differs" }) : null),
          m ? h("span", { class: "muted small", text: "(" + noteOf(m) + ")" }) : null,
          extra ? h("span", { class: "small ep-facts", text: M.show(extra, 200) }) : null,
          h("span", { class: "muted small", text: r.local ? "local server" : m ? "host details fetched " + (day(m.looked_at) || "?") : "host details not fetched" })),
        savedButton(h, r, i),
        r.local ? null : h("button", { type: "button", class: "tiny-btn", "data-act": "lookup", "data-i": String(i),
                                       text: FETCH, title: FETCH_TITLE }));
    }));
  }

  // 0.35.0 (core 0.54.0): how many saved models sit at this endpoint (the server's `saved`, counted by
  // location_key); a click opens the Models list filtered to them. Nothing when none (or an older core: no count).
  function savedText(n) { return n + " saved"; }
  function savedButton(h, r, i) {
    const n = typeof r.saved === "number" && r.saved > 0 ? r.saved : 0;
    if (!n || typeof r.location_key !== "string" || !r.location_key) return null;
    return h("button", { type: "button", class: "tiny-btn badge saved", "data-act": "saved", "data-i": String(i), text: savedText(n),
                         title: "Show the " + (n === 1 ? "saved model" : n + " saved models") + " at this endpoint in the Models list" });
  }
  // the saved endpoints no endpoints.yaml names (the server's `saved_endpoints`: [{location, location_key, saved}])
  function savedEndpointRows(doc) {
    return (Array.isArray(doc && doc.saved_endpoints) ? doc.saved_endpoints : [])
      .filter((r) => r && typeof r.location_key === "string" && r.location_key && typeof r.saved === "number" && r.saved > 0);
  }
  // core 0.60.0: a row the core can save (`suggest` from `plugin_api.endpoint_suggestions`, no problem)
  function canSave(r) {
    const g = r && r.suggest;
    return !!(g && typeof g === "object" && !g.problem && typeof g.api_style === "string" && typeof g.auth === "string");
  }
  // the `mll endpoints add` values for one row: the name typed (or suggested), the stored style and auth header
  function saveValues(r, name) {
    return { name: str(name).trim(), url: r.location, style: r.suggest.api_style, auth: r.suggest.auth };
  }
  const SAVE_TITLE = "Adds this endpoint to your endpoints.yaml (in the ModelLens home), so `mll probe NAME` keeps working " +
                     "without the database. No key is written. Nothing is sent.";
  function renderSavedEndpoints(h, rows) {
    if (!rows.length) return null;
    const any = rows.some(canSave);
    return h("section", { class: "ep-saved", id: "ep-saved" },
      h("h4", { text: "Saved endpoints" }),
      h("p", { class: "muted small", text: "Endpoints you probed that no endpoints.yaml names. Nothing is sent when they are shown." +
                                            (any ? " Save one to keep it if modellens.db is lost." : "") }),
      any ? h("p", {}, h("button", { type: "button", class: "small-btn", "data-act": "save-all-ep", title: SAVE_TITLE,
                                     text: "Save all to endpoints.yaml" }),
              h("span", { class: "muted small ep-save-msg", role: "status" })) : null,
      M.evTable(h, h("tr", {}, ["Location", "Saved models", "Name in endpoints.yaml"].map((t) => h("th", { text: t }))),
        rows.map((r, i) => h("tr", {}, M.longCell(h, M.show(r.location, 400)),
          h("td", {}, h("button", { type: "button", class: "tiny-btn badge saved", "data-act": "saved-ep", "data-i": String(i),
                                    text: savedText(r.saved), title: "Show them in the Models list" })),
          h("td", {}, canSave(r)
            ? [h("input", { type: "text", class: "ep-save-name", "data-i": String(i), value: str(r.suggest.name),
                            maxlength: "40", "aria-label": "Name for " + M.show(r.location, 200), spellcheck: "false" }),
               h("button", { type: "button", class: "tiny-btn", "data-act": "save-ep", "data-i": String(i), title: SAVE_TITLE,
                             text: "Save" })]
            : h("span", { class: "muted small", text: r.suggest && r.suggest.problem ? M.show(r.suggest.problem, 200) : "-" }))))));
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
      o.onLookup ? h("button", { type: "button", class: "small-btn host-lookup", text: r.available ? REFRESH : FETCH,
                                 title: FETCH_TITLE, onclick: o.onLookup }) : null,
      o.onClose ? h("button", { type: "button", class: "tiny-btn", text: "Close", onclick: o.onClose }) : null);
    if (r.available && r.doc) {
      return h("div", { class: "panel host-details ep-pane" }, head,
        hostSections(r.doc).map(([t, rows]) => h("section", {}, h("h4", { text: t }),
          M.evTable(h, h("tr", {}, h("th", { text: "Fact" }), h("th", { text: "Value" })),
            rows.map(([k, v]) => h("tr", {}, h("td", {}, h("code", { text: M.show(k, 60) })), M.longCell(h, M.show(v, 2000))))))),
        h("p", { class: "muted small", text: "Measured region: the " + noteOf(r.doc) + ". Evidence, not a verdict." }));
    }
    return h("div", { class: "panel host-details ep-pane" }, head,
      h("p", { class: "muted", text: r.reason === "local server" ? "local server: no host details" : unreadable(r) ? M.show(r.reason, 200) : "host details not fetched" }),
      r.error ? h("p", { class: "bad small", text: M.show(r.error, 400) }) : null);
  }

  // ---------------------------------------------------------------- the view (browser only)
  const st = { sortSaved: { by: null }, rows: null, error: null, filter: { q: "", sort: "name", desc: false }, ctx: null, box: null, view: null, pane: null,
              stats: null, statsMsg: "", statsTable: null,
              sub: "list", strip: null, reading: 0, saving: { running: false, msg: "" },
              next: null, now: null, names: {} };
  function storage() { try { return root.localStorage; } catch (e) { return null; } }

  // 0.42.0: one read at a time (the server takes one); calls made meanwhile share the one read that waits for it
  function load() {
    if (!st.next) {
      const before = st.now;
      const p = (async () => {
        await before;
        st.next = null;
        st.now = p.catch(() => {});
        return loadOnce();
      })();
      st.next = p;
    }
    return st.next;
  }
  // the lens sits in its own box above the panels, so it shows on every sub-tab. Both replies first, then the state and the
  // page together: what is drawn and what a click finds are always the same rows
  async function loadOnce() {
    const msg = M.$("ep-msg");
    if (M.$("ep-wait")) M.loading(M.$("ep-wait"), "the known endpoints", { screen: true, label: "reading the known endpoints…" });
    st.reading += 1;
    try {
      const r = await M.api("GET", "/api/reads/endpoints");
      if (r.status === 429) { if (msg) msg.textContent = "the list is being read for another view: press Refresh"; return; }
      if (r.status !== 200) { if (msg) msg.textContent = M.show(r.data && r.data.error, 400); return; }
      const s = await M.api("GET", "/api/endpoint-stats");          // 0.21.0 (G2)
      st.rows = Array.isArray(r.data.endpoints) ? r.data.endpoints : [];
      st.savedEps = savedEndpointRows(r.data);         // 0.35.0
      st.error = r.data.error || null;
      if (msg) msg.textContent = st.error ? "endpoints: " + M.show(st.error, 400) : "";
      st.stats = s.status === 200 && s.data && s.data.available ? s.data.doc : null;
      st.statsMsg = s.status === 200 && s.data && !s.data.available ? str(s.data.reason) : s.status !== 200 ? "statistics: " + str(s.data && s.data.error) : "";
      paintAll();
    } finally {
      st.reading -= 1;
      const w = M.$("ep-wait");
      if (w && st.reading <= 0) M.clear(w);
      if (st.rows === null) for (const id of ["ep-stats", "ep-saved-box"]) {
        const box = M.$(id);
        if (box) M.clear(box).append(M.el("p", { class: "muted", text: "The list could not be read: press Refresh." }));
      }
    }
  }
  // every panel (a read, or the view mounted again over the last read); typing in the filter repaints the list only
  function paintAll() {
    if (st.rows === null) return;
    paint();
    paintStats();
    paintSaved();
  }

  // the pane: one endpoint (by name) or one typed URL; `pane` remembers which, for the refresh after a Look up
  async function showPane(target) {
    const box = M.$("ep-detail");
    if (!box) return;
    st.pane = target;
    box.hidden = false;
    fitPane();
    const title = target.name ? str(target.name) + " · " + str(target.location) : str(target.url);
    M.loading(box, title, { label: "reading " + M.show(title, 200) + "…" });   // 0.28.1: the small lens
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

  // ---------------------------------------------------------------- 0.21.0 (G2), 0.22.0 (G1): the statistics (DOM-free)
  const TOP = 10;
  // [key, title, kind]: bars (sorted, top 10 + Other), donut (few categories)
  const STAT_SECTIONS = [["by_country", "Countries", "bars"], ["by_holder", "Providers", "bars"], ["by_asn", "ASNs", "bars"],
                         ["by_registrar", "Registrars", "bars"], ["by_city", "Cities", "bars"], ["by_registry", "Registries", "donut"]];
  const REGION_PARTS = [["same", "same"], ["differs", "differs"], ["not_compared", "not compared"],
                        ["not_looked_up", "not fetched"], ["local", "local"]];

  function num(v) { const n = Number(v); return Number.isFinite(n) && n > 0 ? Math.floor(n) : 0; }   // review n1
  function pct(n, total) { return total > 0 ? Math.round((100 * n) / total) : 0; }
  function fetchedCount(d) {
    const e = d.endpoints && typeof d.endpoints === "object" ? Object.values(d.endpoints) : [];
    return e.filter((x) => x && typeof x === "object" && !x.local && x.looked_at).length;
  }

  // one section's items: {label, title, count, share, search, names}; bars keep the top 10 and add "Other" (the distinct
  // endpoints of the rest, so an endpoint in two of them counts once)
  function sectionItems(key, rows, total) {
    const items = rows.map((x) => {
      const v = x.value, names = arr(x.endpoints).map(str), n = names.length;
      const base = { count: n, share: pct(n, total), names };
      if (key === "by_country") return { ...base, label: ccText(v), title: countryName(v) + " (" + NOTE + ")", search: str(v) };
      if (key === "by_asn") return { ...base, label: "AS" + v, title: "", search: "AS" + v };
      if (key === "by_city") return { ...base, label: str(v), title: CITY_NOTE, search: str(v) };
      return { ...base, label: str(v), title: "", search: str(v) };
    });
    return items;
  }

  // 0.22.0 (G1): the panel's model: {tiles, sections}; sections are [{kind, title, items, more, note}] (empty ones dropped)
  function statsModel(doc) {
    const d = doc && typeof doc === "object" ? doc : {};
    const total = fetchedCount(d);
    const regions = d.regions && typeof d.regions === "object" ? d.regions : null;
    const nEndpoints = d.endpoints && typeof d.endpoints === "object" ? Object.keys(d.endpoints).length : 0;
    const cut = (k) => !!(d.truncated && d.truncated[k]);
    const countOf = (k) => String(arr(d[k]).filter((x) => x && typeof x === "object").length) + (cut(k) ? "+" : "");
    const differs = regions ? num(regions.differs) : 0;
    const tiles = [{ key: "endpoints", label: "endpoints", value: String(nEndpoints) },
                   { key: "fetched", label: "host details fetched", value: String(total) },
                   { key: "countries", label: "countries", value: countOf("by_country") },
                   { key: "providers", label: "providers", value: countOf("by_holder") },
                   { key: "differs", label: "differ from the listed region", value: String(differs), warn: differs > 0, title: DIFFERS }];
    const sections = [];
    for (const [key, title, kind] of STAT_SECTIONS) {
      const rows = arr(d[key]).filter((x) => x && typeof x === "object" && x.value !== null && x.value !== undefined && x.value !== "");   // review n5
      let items = sectionItems(key, rows, total);
      if (!items.length) continue;
      if (kind === "bars" && items.length > TOP) {
        const rest = items.slice(TOP);
        const names = new Set(rest.flatMap((x) => x.names));
        items = items.slice(0, TOP).concat([{ label: "Other (" + rest.length + (cut(key) ? "+" : "") + ")", title: rest.map((x) => x.label).slice(0, 40).join(", "),
                                               count: names.size, share: pct(names.size, total), search: "", names: [...names], other: true }]);
      } else if (cut(key)) {
        items = items.concat([{ label: "Other (more)", title: "mll endpoints stats --json", count: 0, share: 0, search: "", names: [], other: true }]);
      }
      sections.push({ key, kind, title, items, note: key === "by_country" ? "Measured region: the " + NOTE + "." : key === "by_city" ? CITY_NOTE : "" });
    }
    if (regions) {
      const items = REGION_PARTS.map(([k, w]) => ({ key: k, label: w, title: k === "differs" ? DIFFERS : "", count: num(regions[k]), search: "" }))
        .filter((x) => x.count);
      const sum = items.reduce((a, x) => a + x.count, 0);
      for (const x of items) x.share = pct(x.count, sum);
      if (items.length) sections.push({ key: "regions", kind: "stack", title: "Listed vs measured", items, note: "differs = " + DIFFERS });
    }
    const groups = arr(d.shared).filter((g) => g && typeof g === "object").map((g) => ({
      kind: str(g.kind), value: str(g.value), endpoints: arr(g.endpoints).map(str),
      label: str(g.kind) + " " + str(g.value), title: arr(g.endpoints).map(str).join(", "), count: arr(g.endpoints).length,
      search: str(g.value).split(", ")[0] }));
    if (groups.length) sections.push({ key: "shared", kind: "graph", title: "Shared infrastructure", items: groups, note: "evidence, not a verdict", more: cut("shared") });
    const cts = arr(d.contacts).filter((c) => c && typeof c === "object").map((c) => ({
      label: str(c.email), title: str(c.role) + ": " + arr(c.endpoints).map(str).join(", "), count: arr(c.endpoints).length, search: str(c.email) }));
    if (cts.length) sections.push({ key: "contacts", kind: "list", title: "Role mailboxes", items: cts, more: cut("contacts") });
    return { tiles, sections, total };
  }

  // 0.21.0's flat view of the same document (kept: the titles and items of every section)
  function statsSections(doc) {
    return statsModel(doc).sections.map((s) => ({ title: s.title, items: s.items, note: s.key === "shared" ? s.note : undefined, more: s.more }));
  }

  // a clickable SVG mark: role=button, focusable, Enter/Space as a click; never a string handler
  function pickProps(x, onPick, extra) {
    const props = Object.assign({ "aria-label": M.show(x.label + ": " + x.count, 200) }, extra || {});
    if (x.search && onPick) {
      props.role = "button";
      props.tabindex = props.tabindex || "0";   // 0.44.0: the star map passes "-1" (its side list is the keyboard route)
      props.onclick = () => onPick(x.search);
      props.onkeydown = (ev) => { if (ev.key === "Enter" || ev.key === " ") { if (ev.preventDefault) ev.preventDefault(); onPick(x.search); } };
    }
    return props;
  }
  function countText(x, withShare) { return String(x.count) + (withShare ? " · " + x.share + "%" : ""); }

  // sorted horizontal bars: a button per row (label, track with its fill, count and share); "Other" is not clickable
  function renderBars(h, sec, onPick) {
    const max = Math.max(1, ...sec.items.map((x) => x.count));
    return h("ul", { class: "ep-bars", role: "list" }, sec.items.map((x) => {
      const kids = [h("span", { class: "ep-bar-label", text: M.show(x.label, 80) }),
                    h("span", { class: "ep-bar-track" }, h("span", { class: "ep-bar-fill" + (x.other ? " other" : ""), "style-width": (100 * x.count / max).toFixed(1) + "%" })),
                    h("span", { class: "ep-bar-count", text: countText(x, true) })];
      const title = M.show(x.title || (x.search ? "filter by " + x.search : ""), 300) || undefined;
      return h("li", {}, x.search && onPick
        ? h("button", { type: "button", class: "ep-bar", title, "data-search": M.show(x.search, 200), onclick: () => onPick(x.search) }, kids)
        : h("div", { class: "ep-bar", title }, kids));
    }));
  }

  // a donut of SVG arcs (one full circle for one category) and a legend of buttons with counts
  function arcPath(cx, cy, r0, r1, a0, a1) {
    const p = (r, a) => (cx + r * Math.sin(a)).toFixed(2) + " " + (cy - r * Math.cos(a)).toFixed(2);
    const large = a1 - a0 > Math.PI ? 1 : 0;
    return "M " + p(r1, a0) + " A " + r1 + " " + r1 + " 0 " + large + " 1 " + p(r1, a1) + " L " + p(r0, a1) + " A " + r0 + " " + r0 + " 0 " + large + " 0 " + p(r0, a0) + " Z";
  }
  function renderDonut(h, s, sec, onPick) {
    const sum = sec.items.reduce((a, x) => a + x.count, 0) || 1;
    let a = 0;
    const marks = sec.items.map((x, i) => {
      const cls = "ep-slice c" + (i % 8);
      if (sec.items.length === 1) return s("circle", pickProps(x, onPick, { class: cls + " ring", cx: "60", cy: "60", r: "42" }));
      const a1 = a + (2 * Math.PI * x.count) / sum;
      const path = s("path", pickProps(x, onPick, { class: cls, d: arcPath(60, 60, 30, 54, a, a1) }));
      a = a1;
      return path;
    });
    const svgNode = s("svg", { class: "ep-donut", viewBox: "0 0 120 120", width: "120", height: "120", role: "img", "aria-label": sec.title }, marks);
    return h("div", { class: "ep-donut-wrap" }, svgNode, renderLegend(h, sec, onPick, true));
  }
  function renderLegend(h, sec, onPick, numbered) {
    return h("ul", { class: "ep-legend", role: "list" }, sec.items.map((x, i) => {
      const sw = h("span", { class: "ep-swatch " + (numbered ? "c" + (i % 8) : "seg-" + x.key), "aria-hidden": "true" });
      const text = h("span", { text: M.show(x.label, 80) + " " + countText(x, true) });
      return h("li", {}, x.search && onPick
        ? h("button", { type: "button", class: "linkish", "data-search": M.show(x.search, 200), title: M.show(x.title || "filter by " + x.search, 300), onclick: () => onPick(x.search) }, sw, text)
        : h("span", { title: x.title ? M.show(x.title, 300) : undefined }, sw, text));
    }));
  }

  // one stacked bar (listed vs measured); each part labelled with its count, differs in the warning colour
  function renderStack(h, sec) {
    const sum = sec.items.reduce((a, x) => a + x.count, 0) || 1;
    return h("div", {}, h("div", { class: "ep-stack", role: "img", "aria-label": sec.items.map((x) => x.label + " " + x.count).join(", ") },
      sec.items.map((x) => h("span", { class: "ep-seg seg-" + x.key + (x.key === "differs" ? " warn" : ""), title: M.show(x.label + ": " + x.count + (x.title ? " (" + x.title + ")" : ""), 300),
                                       "style-width": (100 * x.count / sum).toFixed(1) + "%", text: String(x.count) }))),
      renderLegend(h, sec, null, false));
  }

  // a small graph: shared values on the left, endpoints on the right, one line per link (≤ 8 values, ≤ 24 endpoints)
  const GRAPH_GROUPS = 8, GRAPH_NAMES = 24;
  function graphModel(items) {
    const groups = items.slice(0, GRAPH_GROUPS);
    // endpoints taken round-robin across the shown values (the k-th of each value in turn), so every value keeps links
    const names = [];
    const longest = Math.max(0, ...groups.map((g) => g.endpoints.length));
    for (let k = 0; k < longest && names.length < GRAPH_NAMES; k++) {
      for (const g of groups) { const n = g.endpoints[k]; if (n !== undefined && !names.includes(n) && names.length < GRAPH_NAMES) names.push(n); }
    }
    const links = [];
    groups.forEach((g, i) => g.endpoints.forEach((n) => { const j = names.indexOf(n); if (j >= 0) links.push([i, j]); }));
    const all = new Set(groups.flatMap((g) => g.endpoints));
    return { groups, names, links, moreGroups: Math.max(0, items.length - groups.length), moreNames: Math.max(0, all.size - names.length) };
  }


  // ---------------------------------------------------------------- 0.44.0: the star map
  // Shared infrastructure as a ring: the endpoints involved sit on it, grouped into arcs by address holder (an endpoint with
  // several holders in the arc of the holder with most shown endpoints; "(unknown)" last); each other shared value (address,
  // network, nameservers) is a hub inside the ring with a curve to each of its endpoints; shared holders are the arcs
  // themselves, Table view lists them. A side list names every hub, largest first. Pure model.
  // 0.57.0: one value takes at most STAR_PER places before the others had theirs, so a big shared network
  // (a CDN's) never leaves the ring to itself; places left over go to the drawn values, largest first.
  const STAR_NAMES = 60, STAR_PER = 12, STAR_SIZE = 640, STAR_R = 196, STAR_UNKNOWN = "(unknown)";
  const STAR_KINDS = { address: "shared address", network: "shared network", nameservers: "shared nameservers" };
  function starPoint(c, r, a) { return [c + r * Math.sin(a), c - r * Math.cos(a)]; }
  // items = the "shared" section's items (count order); doc = the stats document (providers from its endpoints' facts)
  // -> {groups: [{i, kind, value, label, count, search, names, hub: [x, y]}], nodes: [{i, name, provider, a, x, y,
  //     groups: [group i]}], arcs: [{provider, a0, a1, count}], spokes: [{g, n, d}], rows: [every value, `i` null = no hub],
  //     moreGroups, moreNames, size, r}
  function starModel(items, doc) {
    const all = (Array.isArray(items) ? items : []).filter((g) => g && Array.isArray(g.endpoints) && g.endpoints.length && str(g.kind) !== "holder");
    const sets = all.map((g) => [...new Set(g.endpoints.map(str).filter(Boolean))]);
    const links = new Map();                                                 // endpoint -> how many shared values it is in
    for (const ns of sets) for (const n of ns) links.set(n, (links.get(n) || 0) + 1);
    for (const ns of sets) ns.sort((a, b) => links.get(b) - links.get(a) || (a < b ? -1 : a > b ? 1 : 0));
    const on = new Set(), drawn = [];
    const place = (ns, most) => {
      const fresh = ns.filter((n) => !on.has(n)), have = ns.length - fresh.length;
      const take = fresh.slice(0, Math.max(0, Math.min(most - have, STAR_NAMES - on.size)));
      if (have + take.length < 2) return false;                              // one end is no sharing: no hub
      for (const n of take) on.add(n);
      return true;
    };
    sets.forEach((ns, i) => { if (place(ns, STAR_PER)) drawn.push(i); });
    for (const i of drawn) place(sets[i], STAR_NAMES);
    const groups = drawn.map((i) => all[i]), names = [...on], moreGroups = all.length - drawn.length;
    const everyName = new Set(all.flatMap((g) => g.endpoints.map(str)));
    const holdersOf = (n) => arr(factsOf(doc, n) && factsOf(doc, n).holders).map(str).filter(Boolean);
    const size = new Map();
    for (const n of names) for (const hd of new Set(holdersOf(n))) size.set(hd, (size.get(hd) || 0) + 1);
    const provOf = (n) => holdersOf(n).sort((a, b) => size.get(b) - size.get(a) || (a < b ? -1 : a > b ? 1 : 0))[0] || STAR_UNKNOWN;
    const byProv = new Map();
    for (const n of names) { const p = provOf(n); (byProv.get(p) || byProv.set(p, []).get(p)).push(n); }
    const provs = [...byProv].sort((a, b) => (a[0] === STAR_UNKNOWN) - (b[0] === STAR_UNKNOWN) || b[1].length - a[1].length || (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0));
    const GAP = provs.length > 1 ? 0.8 : 0, slots = names.length + GAP * provs.length || 1, per = 2 * Math.PI / slots;
    const c = STAR_SIZE / 2, nodes = [], arcs = [], at = new Map();
    let a = GAP * per / 2;
    for (const [provider, ns] of provs) {
      const a0 = a;
      for (const n of ns.slice().sort()) {
        const ang = a + per / 2, [x, y] = starPoint(c, STAR_R, ang);
        at.set(n, nodes.length);
        nodes.push({ i: nodes.length, name: n, provider, a: ang, x, y, groups: [] });
        a += per;
      }
      arcs.push({ provider, a0, a1: a, count: ns.length });
      a += GAP * per;
    }
    const spokes = [];
    const out = groups.map((g, gi) => {
      const members = [...new Set(g.endpoints.map(str))].filter((n) => at.has(n)).map((n) => nodes[at.get(n)]);
      // the hub: the members' mean pulled toward the centre (a little more for each later value, so equal sets stay apart)
      const mx = members.reduce((s, x) => s + x.x - c, 0) / members.length, my = members.reduce((s, x) => s + x.y - c, 0) / members.length;
      const k = 0.35 + 0.12 * (gi % 4), hub = [c + mx * k, c + my * k];
      for (const nd of members) {
        nd.groups.push(gi);
        const qx = (nd.x + hub[0]) / 2 + (c - (nd.x + hub[0]) / 2) * 0.35, qy = (nd.y + hub[1]) / 2 + (c - (nd.y + hub[1]) / 2) * 0.35;
        spokes.push({ g: gi, n: nd.i, d: "M " + nd.x.toFixed(1) + " " + nd.y.toFixed(1) + " Q " + qx.toFixed(1) + " " + qy.toFixed(1) + " " + hub[0].toFixed(1) + " " + hub[1].toFixed(1) });
      }
      return { i: gi, kind: str(g.kind), value: str(g.value), label: str(g.label) || str(g.kind) + " " + str(g.value), count: num(g.count) || g.endpoints.length,
               search: str(g.search), names: members.map((x) => x.name), members: sets[drawn[gi]], hub };
    });
    const rows = all.map((g, i) => out[drawn.indexOf(i)] || { i: null, kind: str(g.kind), value: str(g.value), label: str(g.label) || str(g.kind) + " " + str(g.value),
                                                              count: num(g.count) || g.endpoints.length, search: str(g.search), names: sets[i], members: sets[i] });
    return { groups: out, nodes, arcs, spokes, rows, moreGroups, moreNames: Math.max(0, everyName.size - names.length), size: STAR_SIZE, r: STAR_R };
  }
  // what one hovered or focused mark lights: a value → its endpoints; an endpoint → every value it shares and their endpoints
  function starLit(model, mark) {
    const groups = new Set(), names = new Set();
    if (!model || !mark) return { groups, names };
    if (mark.g !== undefined && model.groups[mark.g]) groups.add(mark.g);
    if (mark.n !== undefined && model.nodes[mark.n]) { names.add(mark.n); for (const g of model.nodes[mark.n].groups) groups.add(g); }
    for (const g of groups) for (const n of model.nodes) if (n.groups.includes(g)) names.add(n.i);
    return { groups, names };
  }
  function starMark(node) {
    const n = node && typeof node.closest === "function" ? node.closest("[data-star-g], [data-star-n]") : null;
    if (!n) return null;
    const g = n.getAttribute("data-star-g"), e = n.getAttribute("data-star-n");
    return g !== null ? { g: Number(g) } : e !== null ? { n: Number(e) } : null;
  }
  function starPaint(wrap, model, mark) {
    if (!wrap || typeof wrap.querySelectorAll !== "function") return;
    const lit = starLit(model, mark), on = Boolean(mark);
    if (wrap.classList) wrap.classList.toggle("star-dim", on);
    for (const x of wrap.querySelectorAll("[data-star-g], [data-star-n], [data-spoke-g]")) {
      const g = x.getAttribute("data-star-g") ?? x.getAttribute("data-spoke-g"), n = x.getAttribute("data-star-n");
      const hit = on && (g !== null ? lit.groups.has(Number(g)) : lit.names.has(Number(n)));
      if (x.classList) x.classList.toggle("lit", hit);
    }
  }
  function drawnText(g) { return g.i === null ? " (not drawn)" : g.names.length < g.count ? " (" + g.names.length + " drawn)" : ""; }
  // 0.58.0: a name on the ring is cut with "…" alone; show()'s "(3 more characters)" ran out of the picture (the title has it whole)
  const ringText = (v, n) => { const t = [...M.show(v, 200)]; return t.length > n ? t.slice(0, n - 1).join("") + "…" : t.join(""); };
  function renderStar(h, s, sec, onPick, doc) {
    const m = starModel(sec.items, doc), c = m.size / 2, many = m.nodes.length > 36;
    const kindCls = (k) => "k-" + (STAR_KINDS[k] ? k : "other");
    const sharedIn = (name) => { const k = m.rows.filter((g) => g.members.includes(name)).length; return k + " shared value" + (k === 1 ? "" : "s"); };
    const arcs = m.arcs.map((x, i) => s("path", { class: "star-arc c" + (i % 8), d: arcPath(c, c, m.r + 6, m.r + 14, x.a0, x.a1) },
      s("title", { text: "Address holder " + M.show(x.provider, 120) + ": " + endpointsText(x.count) + " drawn here" })));
    // a provider's name outside its arc when the arc is wide enough; else its colour, the title and the list say it
    const provLabels = m.arcs.filter((x) => x.a1 - x.a0 > 0.5).map((x) => {
      const am = (x.a0 + x.a1) / 2, [px, py] = starPoint(c, m.r - 16, am);
      return s("text", { class: "star-prov", x: px.toFixed(1), y: py.toFixed(1), "text-anchor": "middle", "dominant-baseline": "middle", text: ringText(x.provider, 24) });
    });
    const spokes = m.spokes.map((x) => s("path", { class: "star-spoke " + kindCls(m.groups[x.g].kind), d: x.d, "data-spoke-g": String(x.g) }));
    // the marks are pointer targets (tabindex -1); the side list's buttons are the keyboard route, as the bars are
    const hubs = m.groups.map((g) => s("g", pickProps({ label: g.label, count: g.count, search: g.search }, onPick, { class: "star-hub " + kindCls(g.kind), "data-star-g": String(g.i), tabindex: "-1" }),
      s("circle", { cx: g.hub[0].toFixed(1), cy: g.hub[1].toFixed(1), r: String(Math.min(9, 4 + g.count)) }),
      s("title", { text: M.show(g.label, 200) + " — " + endpointsText(g.count) + drawnText(g) + ": " + M.show(g.names.join(", "), 300) })));
    const ends = m.nodes.map((n) => {
      const left = n.a > Math.PI, deg = (n.a * 180 / Math.PI) - 90 + (left ? 180 : 0), [lx, ly] = starPoint(c, m.r + 20, n.a);
      return s("g", pickProps({ label: n.name + " (" + n.provider + ")", count: n.groups.length, search: n.name }, onPick, { class: "star-end", "data-star-n": String(n.i), tabindex: "-1" }),
        s("circle", { cx: n.x.toFixed(1), cy: n.y.toFixed(1), r: "4.5" }),
        s("text", { x: lx.toFixed(1), y: ly.toFixed(1), "text-anchor": left ? "end" : "start", "dominant-baseline": "middle",
                    transform: "rotate(" + deg.toFixed(1) + " " + lx.toFixed(1) + " " + ly.toFixed(1) + ")", text: ringText(n.name, many ? 16 : 24) }),
        s("title", { text: M.show(n.name, 200) + " — address holder " + M.show(n.provider, 120) + "; in " + sharedIn(n.name) }));
    });
    const svgNode = s("svg", { class: "ep-star", viewBox: "-100 -40 " + (m.size + 200) + " " + (m.size + 80), role: "group",
                               "aria-label": sec.title + ": " + m.nodes.length + " endpoints on a ring by address holder, " + m.groups.length + " shared values as hubs" },
      arcs, provLabels, spokes, hubs, ends);
    const kinds = [...new Set(m.groups.map((g) => g.kind))];
    const legend = h("ul", { class: "ep-star-legend", role: "list" }, kinds.map((k) => h("li", {},
      h("span", { class: "star-key " + kindCls(k), "aria-hidden": "true" }), h("span", { text: STAR_KINDS[k] || k }))));
    const list = h("ol", { class: "ep-star-list", "aria-label": "Shared values, most endpoints first" }, m.rows.map((g) => h("li", { "data-star-g": g.i === null ? undefined : String(g.i) },
      g.search && onPick
        ? h("button", { type: "button", class: "linkish", "data-search": M.show(g.search, 200), title: "Filter by " + M.show(g.search, 200), onclick: () => onPick(g.search) },
            h("span", { class: "star-key " + kindCls(g.kind), "aria-hidden": "true" }), h("span", { text: M.show(g.label, 80) }))
        : h("span", { text: M.show(g.label, 80) }),
      h("span", { class: "ep-bar-count", text: " " + g.count + drawnText(g) }),
      h("div", { class: "muted small", text: M.show(g.names.join(", "), 300) }))));
    const over = (ev) => starPaint(ev.currentTarget, m, starMark(ev.target));
    const out = (ev) => { if (!ev.relatedTarget || !starMark(ev.relatedTarget)) starPaint(ev.currentTarget, m, null); };
    const notes = [m.moreNames ? endpointsText(m.moreNames) + " not drawn: the ring holds " + STAR_NAMES + "." : "",
                   sec.more ? "Only the " + sec.items.length + " largest shared values are listed, holders included." : ""].filter(Boolean);
    const more = notes.length ? h("p", { class: "muted small", text: notes.join(" ") }) : null;
    return h("div", { class: "ep-star-wrap", onmouseover: over, onfocusin: over, onmouseout: out, onfocusout: out },
      h("div", { class: "ep-star-fig" }, svgNode, legend),
      h("div", { class: "ep-star-side" }, h("p", { class: "muted small", text: m.rows.length + " shared value" + (m.rows.length === 1 ? "" : "s") +
          (m.moreGroups ? " (" + m.groups.length + " drawn)" : "") + " across " + endpointsText(m.nodes.length + m.moreNames) + (m.moreNames ? " (" + m.nodes.length + " drawn)" : "") +
          "; the arcs are their address holders. Hover or focus one to light its endpoints, click to filter." }),
        list, more));
  }

  function renderList(h, sec, onPick) {
    return h("ul", { class: "ep-stat-list", role: "list" }, sec.items.slice(0, 12).map((x) => h("li", {},
      x.search && onPick ? h("button", { type: "button", class: "linkish", title: M.show(x.title || ("filter by " + x.search), 300),
                                         "data-search": M.show(x.search, 200), text: M.show(x.label, 80), onclick: () => onPick(x.search) })
        : h("span", { title: x.title ? M.show(x.title, 300) : undefined, text: M.show(x.label, 80) }),
      h("span", { class: "muted small", text: " " + x.count }))),
      sec.items.length > 12 || sec.more ? h("li", { class: "muted small", text: "+" + (sec.items.length > 12 ? sec.items.length - 12 : "") + " more (mll endpoints stats --json)" }) : null);
  }

  // Table view: every section as a plain table (label, endpoints, share), values still clickable
  function renderTable(h, sec, onPick) {
    const head = h("tr", {}, h("th", { text: sec.kind === "graph" ? "Shared value" : "Value" }), h("th", { text: "Endpoints" }),
      h("th", { text: sec.kind === "graph" ? "Which" : "Share" }));
    const rows = sec.items.map((x) => h("tr", {},
      h("td", {}, x.search && onPick ? h("button", { type: "button", class: "linkish", "data-search": M.show(x.search, 200), text: M.show(x.label, 120), onclick: () => onPick(x.search) })
        : h("span", { text: M.show(x.label, 120) })),
      h("td", { text: String(x.count) }),
      h("td", { text: sec.kind === "graph" ? M.show(x.title, 400) : sec.kind === "list" ? "" : x.share + "%" })));
    return h("table", { class: "ep-stat-table" }, h("caption", { class: "sr", text: sec.title }), h("thead", {}, head), h("tbody", {}, rows));
  }

  function renderTiles(h, tiles) {
    return h("ul", { class: "ep-tiles", role: "list" }, tiles.map((t) => h("li", { class: "ep-tile" + (t.warn ? " warn" : ""), title: t.title ? M.show(t.title, 200) : undefined },
      h("span", { class: "ep-tile-value", text: t.value }), h("span", { class: "ep-tile-label", text: t.label }))));
  }

  // ---------------------------------------------------------------- 0.30.0: the world map
  // Fixed bins, so a colour means the same count on every machine; 0 = --map-0 (no endpoints)
  const MAP_BINS = [{ cls: 1, min: 1, max: 1, label: "1 endpoint" }, { cls: 2, min: 2, max: 3, label: "2–3 endpoints" },
                    { cls: 3, min: 4, max: 9, label: "4–9 endpoints" }, { cls: 4, min: 10, max: 29, label: "10–29 endpoints" },
                    { cls: 5, min: 30, max: Infinity, label: "30 or more endpoints" }];
  const MAP_LABEL = "Map of measured countries (" + NOTE + ")";
  function binOf(n) { const b = MAP_BINS.find((x) => n >= x.min && n <= x.max); return b ? b.cls : 0; }
  function endpointsText(n) { return n + (n === 1 ? " endpoint" : " endpoints"); }

  // the raw doc.by_country rows {value, endpoints: [names]} (never the bars' top 10 + Other); a country's
  // count = its distinct endpoint names; one stored code per country (no COUNTRY_GROUPS on the map). null = no map.
  // {shapes: [{cc, name, d, count, cls, label}], missing: [{cc, count}] (count desc, then code), bins (occurring only),
  //  noData, truncated}
  function mapModel(doc, world) {
    const d = doc && typeof doc === "object" ? doc : {};
    const shapes0 = world && typeof world === "object" && Array.isArray(world.countries) ? world.countries : null;
    if (!shapes0) return null;
    const sets = new Map();
    for (const x of arr(d.by_country)) {
      if (!x || typeof x !== "object") continue;
      const cc = str(x.value).trim().toUpperCase();
      if (!cc) continue;
      const set = sets.get(cc) || new Set();
      for (const n of arr(x.endpoints)) if (typeof n === "string" && n) set.add(n);
      sets.set(cc, set);
    }
    const counts = new Map([...sets].filter(([, v]) => v.size > 0).map(([k, v]) => [k, v.size]));
    if (!counts.size) return null;
    const known = new Set();
    const shapes = shapes0.filter((c) => c && typeof c === "object" && typeof c.d === "string").map((c) => {
      const cc = str(c.cc), name = str(c.name) || cc, count = counts.get(cc) || 0;
      known.add(cc);
      return { cc, name, d: c.d, count, cls: binOf(count), label: name + " (" + cc + "): " + endpointsText(count) };
    });
    const missing = [...counts].filter(([cc]) => !known.has(cc)).map(([cc, count]) => ({ cc, count }))
      .sort((a, b) => b.count - a.count || (a.cc < b.cc ? -1 : a.cc > b.cc ? 1 : 0));
    const used = new Set(shapes.map((x) => x.cls));
    const truncated = !!(d.truncated && d.truncated.by_country);
    const listed = arr(d.by_country).length;                                 // 0.58.0: the core's limit is read, never assumed
    return { shapes, missing, bins: MAP_BINS.filter((b) => used.has(b.cls)), truncated, listed,
             noData: truncated ? "no endpoints, or beyond the " + listed + " listed" : "no endpoints" };
  }

  // the map (svg through `s`), its legend and the "Not on the map" line; a counted country is a button that filters by its code
  function renderMap(h, s, model, onPick, world) {
    const pick = (cc) => { if (onPick) onPick(cc); };
    const path = (x) => x.count
      ? s("path", { class: "ep-country q" + x.cls, d: x.d, role: "button", tabindex: "0", "aria-label": M.show(x.label, 200), "data-cc": M.show(x.cc, 8),
                    onclick: () => pick(x.cc),
                    onkeydown: (ev) => { if (ev.key === "Enter" || ev.key === " ") { if (ev.preventDefault) ev.preventDefault(); pick(x.cc); } } },
          s("title", { text: M.show(x.label + " (" + NOTE + ")", 300) }))
      : s("path", { class: "ep-country q0", d: x.d, "aria-hidden": "true" });
    const zero = model.shapes.filter((x) => !x.count), counted = model.shapes.filter((x) => x.count);
    const svgNode = s("svg", { class: "ep-map", viewBox: str(world && world.viewBox) || "0 0 1000 487", role: "group", "aria-label": MAP_LABEL },
      zero.map(path), counted.map(path));
    const legend = h("ul", { class: "ep-map-legend", role: "list" },
      model.bins.concat([{ cls: 0, label: model.noData }]).map((b) => h("li", {},
        h("span", { class: "ep-swatch q" + b.cls, "aria-hidden": "true" }), h("span", { text: b.label }))));
    const missing = model.missing.length ? h("p", { class: "ep-map-missing muted small" }, "Not on the map: ",
      model.missing.flatMap((x, i) => [i ? ", " : null, h("button", { type: "button", class: "linkish", "data-search": M.show(x.cc, 20),
        title: M.show(countryName(x.cc) + " (" + NOTE + ")", 300), text: M.show(x.cc, 20) + " " + x.count, onclick: () => pick(x.cc) })])) : null;
    const cut = model.truncated ? h("p", { class: "muted small", text: "More than " + model.listed + " countries: the map colours the " + model.listed + " listed." }) : null;
    return h("div", { class: "ep-map-box" }, svgNode, legend, missing, cut);
  }

  // 0.37.0: hovering or focusing a country's bar (code, bar, count and share) lights
  // its shape on the map, and a shape lights its bar; class `hl` only (CSS draws it), nothing sent, no timers
  function hlCode(node) {
    const n = node && typeof node.closest === "function" ? node.closest("[data-cc], .ep-bar[data-search]") : null;
    if (!n) return "";
    return str(n.getAttribute("data-cc") || n.getAttribute("data-search")).trim().toUpperCase();
  }
  function mapHighlight(wrap, cc) {
    if (!wrap || typeof wrap.querySelectorAll !== "function") return 0;
    let lit = 0;
    for (const n of wrap.querySelectorAll(".ep-country[data-cc], .ep-bar[data-search]")) {
      const on = !!cc && str(n.getAttribute("data-cc") || n.getAttribute("data-search")).trim().toUpperCase() === cc;
      if (n.classList) n.classList.toggle("hl", on);
      if (on) lit += 1;
    }
    return lit;
  }
  function hlProps() {
    const over = (ev) => mapHighlight(ev.currentTarget, hlCode(ev.target));
    const out = (ev) => { if (!ev.relatedTarget || !hlCode(ev.relatedTarget)) mapHighlight(ev.currentTarget, ""); };
    return { onmouseover: over, onfocusin: over, onmouseout: out, onfocusout: out };
  }

  // opts: {table: bool, svg: (tag, props, ...kids) builder, world: the outlines (default M.WORLD; null = no map)};
  // onPick(value) fills the filter box
  function renderStats(h, doc, onPick, opts) {
    const o = opts || {};
    const s = o.svg || M.svgEl;
    const model = statsModel(doc);
    const world = o.world !== undefined ? o.world : M.WORLD;
    const map = o.table ? null : mapModel(doc, world);
    const body = model.sections.map((sec) => h("section", { class: "ep-stat ep-stat-" + sec.kind + (map && sec.key === "by_country" ? " ep-stat-wide" : "") },
      h("h4", { text: sec.title + (sec.key === "shared" ? " (" + sec.note + ")" : "") }),
      o.table && sec.kind !== "list" ? renderTable(h, sec, onPick)
        : map && sec.key === "by_country" ? h("div", Object.assign({ class: "ep-map-wrap" }, hlProps()), renderBars(h, sec, onPick), renderMap(h, s, map, onPick, world))
        : sec.kind === "bars" ? renderBars(h, sec, onPick)
        : sec.kind === "donut" ? renderDonut(h, s, sec, onPick)
        : sec.kind === "stack" ? renderStack(h, sec)
        : sec.kind === "graph" ? renderStar(h, s, sec, onPick, doc)
        : renderList(h, sec, onPick),
      sec.note && sec.key !== "shared" ? h("p", { class: "muted small", text: sec.note }) : null));
    return h("div", { class: "ep-stats-wrap" }, renderTiles(h, model.tiles), h("div", { class: "ep-stats" + (o.table ? " as-table" : "") }, body));
  }

  // 0.35.0: the SVG builder moved to core.js as M.svgEl (the icons use it too)

  // 0.22.0 (G2): what an empty filter result offers: Fetch host details only for a URL, host or IP (a known endpoint name
  // always matches the filter); null otherwise
  function fetchTarget(q) {
    const t = typedTarget(q);
    return t && t.url ? t : null;
  }
  function emptyRow(h, q, onFetch) {
    const t = fetchTarget(q);
    if (!t) return null;
    return h("p", { class: "ep-empty" }, "No endpoint matches " + M.show(str(q).trim(), 200) + ". ",
      h("button", { type: "button", class: "small-btn host-lookup", text: FETCH, title: FETCH_TITLE, onclick: onFetch }));
  }

  // 0.22.0 (G2): the empty-result row's Fetch host details: runs the lookup for the URL, host or IP in the filter box,
  // then shows what it kept; typing never runs anything
  async function lookupTyped() {
    const v = str(M.$("ep-url") && M.$("ep-url").value).trim();
    const target = fetchTarget(v);
    if (!target) return;
    st.pane = target;
    await lookup(target);
    if (st.box && st.box.isConnected) showPane(target);
  }

  function loadTable(storage) { try { return !!storage && storage.getItem(TABLE_KEY) === "1"; } catch (e) { return false; } }
  function saveTable(storage, on) {
    if (!storage) return;
    try { if (on) storage.setItem(TABLE_KEY, "1"); else storage.removeItem(TABLE_KEY); } catch (e) { /* charts next time */ }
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
    if (st.statsTable === null) st.statsTable = loadTable(storage());
    const asTable = M.el("button", { type: "button", class: "switch", role: "switch", "aria-checked": st.statsTable ? "true" : "false",
      title: "show every chart as a table (screen readers)", onclick: () => { st.statsTable = !st.statsTable; saveTable(storage(), st.statsTable); paintStats(); } },
      M.el("span", { class: "track", "aria-hidden": "true" }, M.el("span", { class: "knob" })), M.el("span", { text: "Table view" }));   // 0.41.0: was "Show as table"
    box.append(M.el("div", { class: "ep-stats-head" }, asTable));
    if (!st.stats) { box.append(M.el("p", { class: "muted small", text: M.show(st.statsMsg || "no statistics yet: fetch host details first", 300) })); return; }
    box.append(renderStats(M.el, st.stats, pickStat, { table: st.statsTable }),
      M.el("p", { class: "muted small", text: "Countries and cities: the " + NOTE + ". Shared infrastructure and differences are evidence, not a verdict." }));
  }

  // 0.42.0: three sub-tabs, as Free's, in one sticky bar (were 0.41.0's "go to" buttons over one long
  // page). The panels stay in the page and only the current one is shown, so a switch never interrupts a read or a save.
  const EP_TABS = [["list", "All endpoints", "ep-panel-list"], ["stats", "Statistics and map", "ep-stats"], ["saved", "Saved endpoints", "ep-saved-box"]];
  function epHash(sub) { return "#/discover/endpoints" + (sub === "stats" || sub === "saved" ? "/" + sub : ""); }
  // counts only once the list was read (null before that)
  function epSubLabels(n) {
    if (!n) return Object.fromEntries(EP_TABS.map(([id, label]) => [id, label]));
    return { list: "All endpoints (" + (n.shown === n.total ? n.total : n.shown + " of " + n.total) + ")",
             stats: "Statistics and map", saved: "Saved endpoints (" + n.saved + ")" };
  }
  // the host pane sticks under the bar, not behind it; measured only with the All endpoints bar shown (W4)
  function fitPane() {
    const box = M.$("ep-detail"), nav = M.$("ep-nav");
    if (!box || !nav || st.sub !== "list") return;
    box.style.top = nav.offsetHeight + "px";
    box.style.maxHeight = "calc(80vh - " + nav.offsetHeight + "px)";
  }
  function showSub() {
    for (const [id, , panel] of EP_TABS) { const p = M.$(panel); if (p) p.hidden = id !== st.sub; }
    for (const id of ["ep-filterbox", "ep-sort", "ep-view-switch"]) { const n = M.$(id); if (n) n.hidden = st.sub !== "list"; }
    if (st.strip) st.strip.update({ current: st.sub });
    fitPane();
  }
  function chooseSub(id) {
    if (!EP_TABS.some((t) => t[0] === id)) return;
    st.sub = id;
    if (typeof history !== "undefined" && history.replaceState) history.replaceState(null, "", epHash(id));
    showSub();
    M.scrollUnder(M.$("ep-nav"), M.$(EP_TABS.find((t) => t[0] === id)[2]));
  }
  // a country, bar, slice or node of Statistics: filter by it and show the filtered list
  function pickStat(v) {
    setSearch(v);
    chooseSub("list");
    const q = M.$("ep-url");
    if (q) q.focus({ preventScroll: true });
  }

  function paint() {
    if (!st.box || !st.rows || !M.$("ep-out")) return;
    const view = endpointRows(st.rows, st.filter, st.stats);
    if (st.strip) st.strip.update({ current: st.sub, labels: epSubLabels({ total: st.rows.length, shown: view.rows.length + (view.rest || 0), saved: (st.savedEps || []).length }) });
    const out = M.clear(M.$("ep-out"));
    out.append(M.el("p", { class: "muted", text: view.rows.length + " of " + st.rows.length + " endpoints" +
      (view.rest ? " (" + view.rest + " more: narrow the filter)" : "") }));
    if (!view.total && str(st.filter.q).trim()) {
      out.append(emptyRow(M.el, st.filter.q, () => lookupTyped()) ||
        M.el("p", { class: "muted ep-empty", text: "No endpoint matches " + M.show(str(st.filter.q).trim(), 200) + "." }));
    }
    const t = st.view === "table" ? renderEndpoints(M.el, view, st.filter, st.stats) : renderCards(M.el, view, st.stats);
    t.addEventListener("click", (ev) => {
      const b = ev.target.closest && ev.target.closest("button");
      if (!b) return;
      const s = b.getAttribute("data-sort");
      if (s) {                                     // as every other list (sorttable.js); here over all rows, before the cut
        const n = M.nextSort({ key: st.filter.sort, desc: Boolean(st.filter.desc) }, s, s === "looked") || { key: "name", desc: false };
        st.filter.sort = n.key;
        st.filter.desc = n.desc;
        const sel = M.$("ep-sort");
        if (sel) sel.value = n.key;
        paint();
        M.focusSort(M.$("ep-out"), s);
        return;
      }
      const r = view.rows[Number(b.getAttribute("data-i"))];
      if (!r) return;
      if (b.getAttribute("data-act") === "saved") { openSaved(r.location_key, r.name); return; }   // 0.35.0
      if (b.getAttribute("data-act") === "show") showPane({ name: r.name, location: r.location, local: r.local });
      else if (b.getAttribute("data-act") === "lookup" && !r.local) lookup({ name: r.name });
    });
    out.append(t);
  }

  // names typed but not saved yet, by endpoint: a redraw keeps them
  function keepNames(box) {
    box.querySelectorAll("input.ep-save-name").forEach((n) => {
      const r = (st.drawn || [])[Number(n.getAttribute("data-i"))];
      if (!r) return;
      if (n.value !== str(r.suggest.name)) st.names[r.location_key] = n.value; else delete st.names[r.location_key];
    });
  }
  // 0.35.0: user-probed hosts no endpoints.yaml names; 0.42.0: its own sub-tab, redrawn by a read only
  function paintSaved() {
    const box = M.$("ep-saved-box");
    if (!box) return;
    keepNames(box);
    M.clear(box);
    const rows = st.savedEps || [];                    // the rows drawn: every click below means these
    st.drawn = rows;
    const se = renderSavedEndpoints(M.el, rows);
    if (se) {
      M.sortable(se, rows, [(r) => r.location, { desc: true, get: (r) => r.saved }, (r) => (!canSave(r) ? "" : Object.hasOwn(st.names, r.location_key) ? st.names[r.location_key] : r.suggest.name)], { state: st.sortSaved });
      se.querySelectorAll("input.ep-save-name").forEach((n) => {
        const r = rows[Number(n.getAttribute("data-i"))];
        if (Object.hasOwn(st.names, r.location_key)) n.value = st.names[r.location_key];
      });
      se.addEventListener("click", (ev) => {
        const b = ev.target.closest && ev.target.closest("button[data-act]");
        if (!b) return;
        const act = b.getAttribute("data-act");
        if (act === "save-ep" || act === "save-all-ep") { saveEndpoints(rows, act === "save-ep" ? Number(b.getAttribute("data-i")) : null); return; }
        const r = act === "saved-ep" ? rows[Number(b.getAttribute("data-i"))] : null;
        if (r) openSaved(r.location_key, r.location);
      });
      box.append(se);
    } else box.append(M.el("p", { class: "muted", text: "Every endpoint you probed has a name in endpoints.yaml. Nothing to save." }));
    if (!box.querySelector(".ep-save-msg")) box.append(M.el("p", { class: "muted small ep-save-msg", role: "status" }));
    paintSaving();
  }
  // the save's message and its buttons, from `st`: a redraw or a new mount during a save shows the same
  function paintSaving() {
    const box = M.$("ep-saved-box");
    if (!box) return;
    const msg = box.querySelector(".ep-save-msg");
    if (msg) msg.textContent = st.saving.msg;
    box.querySelectorAll("button[data-act=save-ep], button[data-act=save-all-ep]").forEach((b) => { b.disabled = st.saving.running; });
  }
  // one `mll endpoints add NAME URL --style S --auth A` per row through /api/run (local, no request), one at a time; the
  // job's end by the long poll; then the list is read again (saved rows drop out of this section)
  async function saveEndpoints(rows, only) {
    const box = M.$("ep-saved-box");
    if (st.saving.running || !box) return;
    const picks = rows.map((r, i) => [r, i]).filter(([r, i]) => canSave(r) && (only === null || i === only))
      .map(([r, i]) => { const n = box.querySelector("input.ep-save-name[data-i='" + i + "']"); return [r, n ? n.value : r.suggest.name]; });
    st.saving = { running: true, msg: "" };
    paintSaving();
    let done = 0, err = "";
    try {
      for (const [r, name] of picks) {
        const res = await runAdd(saveValues(r, name));
        if (!res.ok) { err = M.show(r.location, 200) + ": " + res.error; break; }
        done += 1;
      }
      st.saving.msg = err ? (done ? done + " saved; " : "") + err : done + " saved to endpoints.yaml";
      paintSaving();
      if (done) await load();                          // the buttons stay off until the new rows are drawn (W2)
    } finally {
      st.saving.running = false;
      paintSaving();
    }
  }
  async function runAdd(values) {
    const r = await M.api("POST", "/api/run", { path: ["endpoints", "add"], values });
    if (r.status === 409) return { ok: false, error: "another command is running (see the console); save again when it has finished" };
    if (r.status !== 200) return { ok: false, error: M.show((r.data && r.data.error) || ("HTTP " + r.status), 300) };
    let since = 0, err = "";
    for (;;) {
      const g = await M.api("GET", "/api/jobs/" + encodeURIComponent(r.data.job) + "?since=" + since + "&wait=25");
      if (g.status !== 200) return { ok: false, error: (g.data && g.data.error) || "lost" };
      for (const ln of g.data.lines || []) if (ln.s === "err" && String(ln.t).trim()) err = String(ln.t).replace(/^Error:\s*/, "");
      since = g.data.next;
      if (g.data.done) return g.data.exit === 0 ? { ok: true } : { ok: false, error: M.show(err || ("exit " + g.data.exit), 300) };
    }
  }
  // 0.41.0 (+ review M4): after a probe, an offer to keep the endpoint in endpoints.yaml.
  // `baseKey` is the core's `endpoint.base_key` rule for display matching only (the server decides what is saved):
  // scheme/host case folded, default port and one trailing "/" dropped, a full OpenAI or Anthropic chat path cut.
  function baseKey(url) {
    const m = /^(https?):\/\/(\[[0-9A-Fa-f:.]+\]|[^/:?#[\]@\s]+)(?::(\d{1,5}))?([^?#]*)$/i.exec(str(url).trim());
    if (!m) return null;
    const scheme = m[1].toLowerCase();
    const port = m[3] && !((scheme === "https" && m[3] === "443") || (scheme === "http" && m[3] === "80")) ? ":" + m[3] : "";
    let path = m[4].endsWith("/") ? m[4].slice(0, -1) : m[4];
    if (path.endsWith("/chat/completions")) path = path.slice(0, -"/chat/completions".length);
    else if (path.endsWith("/v1/messages")) path = path.slice(0, -"/messages".length);
    return scheme + "://" + m[2].toLowerCase() + port + path;
  }
  // which offer to make: {kind: "one", row} for a typed URL that is a savable Saved endpoints row, {kind: "some", n} when
  // other probed endpoints are unnamed, else null (a NAME is in endpoints.yaml already)
  function saveOfferFor(rows, typed) {
    const list = Array.isArray(rows) ? rows : [];
    const k = /^https?:\/\//i.test(str(typed).trim()) ? baseKey(typed) : null;
    const row = k ? list.find((r) => r.location_key === k || baseKey(r.location) === k) : null;
    if (row && canSave(row)) return { kind: "one", row };
    return list.length ? { kind: "some", n: list.length } : null;
  }
  // draws the offer into `host` (replacing what was there); nothing is written without the Save click
  async function saveOffer(host, typed, opts) {
    if (!host) return;
    M.clear(host);
    const r = await M.api("GET", "/api/reads/endpoints");
    if (r.status !== 200 || (opts && typeof opts.current === "function" && !opts.current())) return;   // review m6
    const rows = savedEndpointRows(r.data);
    const o = saveOfferFor(rows, typed);
    if (!o) return;
    const h = M.el;
    if (o.kind === "one") {
      const name = h("input", { type: "text", class: "ep-save-name", value: str(o.row.suggest.name), maxlength: "40",
                                spellcheck: "false", "aria-label": "Name in endpoints.yaml" });
      const say = h("span", { class: "muted small", role: "status" });
      const btn = h("button", { type: "button", class: "small-btn", text: "Save to endpoints.yaml", title: SAVE_TITLE,
        onclick: async () => {
          btn.disabled = true;
          const res = await runAdd(saveValues(o.row, name.value));
          say.textContent = res.ok ? "saved as " + M.show(name.value.trim(), 40) + ": `mll probe " + M.show(name.value.trim(), 40) + "` works now" : res.error;
          if (!res.ok) btn.disabled = false;
        } });
      host.append(h("div", { class: "panel ep-offer" }, h("p", {}, "Not in endpoints.yaml: " + M.show(o.row.location, 300) + ". ",
        "Keep it under a name (written to your endpoints.yaml, no key, nothing sent):"), h("div", { class: "actions" }, name, btn, say)));
      return;
    }
    host.append(h("p", { class: "muted small ep-offer" }, o.n + (o.n === 1 ? " probed endpoint is" : " probed endpoints are") + " not in endpoints.yaml. ",
      h("a", { href: epHash("saved"), text: "Save them in Discover → Endpoints → Saved endpoints" })));
  }

  function openSaved(key, label) {
    if (st.ctx && typeof st.ctx.showList === "function") st.ctx.showList({ loc: key, label: str(label) });
  }

  // 0.42.0: short lines, not one paragraph
  const ENDPOINTS_INTRO = [["What is listed", "the known endpoints (shipped ones and yours in `$MODELLENS_HOME/endpoints.yaml`), with the host details `mll endpoints lookup` kept."],
                           ["Measured region", "the " + NOTE + ". A difference from the listed region is evidence, not a verdict."],
                           ["Filter", "only filters the list; typing sends nothing."],
                           ["Fetch host details", "runs at once in the console: DNS and RDAP queries to public registries, no key."]];

  function mount(container, ctx, sub) {
    st.ctx = ctx;
    st.box = container;
    st.sub = EP_TABS.some((t) => t[0] === sub) ? sub : "list";
    if (!st.saving.running) st.saving.msg = "";
    const el = M.el;
    if (!st.view) st.view = loadView(storage());
    const sortSel = el("select", { id: "ep-sort", "aria-label": "sort endpoints" },
      COLS.map((c) => el("option", { value: c.key, text: "sort: " + c.label, selected: st.filter.sort === c.key })));
    sortSel.addEventListener("change", () => { st.filter.sort = sortSel.value; st.filter.desc = false; paint(); });
    // 0.37.0: Cards/Table is one switch, the look of Statistics' "Table view" and
    // the header's Dark switch (role switch, track and knob); on = Table; the stored choice keeps its 0.17.0 key and values
    const viewSw = el("button", { type: "button", id: "ep-view-switch", class: "switch", role: "switch",
                                  "aria-checked": st.view === "table" ? "true" : "false", title: "show the endpoints as a table instead of cards",
                                  onclick: () => { const v = st.view === "table" ? "cards" : "table";
                                                   st.view = v; saveView(storage(), v);
                                                   viewSw.setAttribute("aria-checked", v === "table" ? "true" : "false");
                                                   paint(); } },
      el("span", { class: "track", "aria-hidden": "true" }, el("span", { class: "knob" })), el("span", { text: "Table view" }));
    // 0.22.0 (G2): the box only filters (nothing is sent on typing or on Enter); a URL, host or IP that matches nothing
    // gets a Fetch host details offer under the count
    const url = el("input", { type: "search", id: "ep-url", placeholder: "Filter by name, IP, country, city, provider, ASN, contact",
                              autocomplete: "off", spellcheck: "false", maxlength: "2048", value: st.filter.q });
    url.addEventListener("input", () => { st.filter.q = url.value; paint(); });
    url.addEventListener("keydown", (ev) => { if (ev.key === "Enter") ev.preventDefault(); });
    st.strip = M.subTabs(el, { id: "ep", label: "Endpoints sections", current: st.sub, onPick: chooseSub,
                               tabs: EP_TABS.map(([id, label, controls]) => ({ id, label, controls })) });
    container.append(M.titleTip(el, "h3", "Endpoints", ENDPOINTS_INTRO),   // 0.24.0: inside Discover's panel; 0.43.0: the intro behind the "?"
      // 0.42.0: one sticky bar, the same as Free's: the sub-tabs, then the filter (All endpoints) and fetch
      el("div", { id: "ep-nav", class: "sub-nav" }, st.strip.node,
        el("div", { id: "ep-filterbox", class: "actions ep-urlbox" }, el("label", { for: "ep-url", text: "Filter endpoints" }), url),
        el("div", { class: "actions" }, sortSel, viewSw,
          el("button", { type: "button", text: "Fetch missing", title: FETCH_TITLE + " (endpoints without host details, or left unfinished)",
                         onclick: () => lookup({ all: true, only_new: true }) }),
          el("button", { type: "button", text: "Fetch all", title: FETCH_TITLE, onclick: () => lookup({ all: true }) }),
          el("button", { type: "button", text: "Refresh", onclick: () => load() }))),
      el("p", { id: "ep-msg", class: "muted" }), el("div", { id: "ep-wait" }),
      el("div", { id: "ep-panel-list", class: "ep-split", role: "tabpanel", "aria-labelledby": "ep-tab-list" },
        el("div", { id: "ep-out" }), el("aside", { id: "ep-detail", class: "ep-detail", hidden: true, "aria-label": "host details" })),
      el("div", { id: "ep-stats", class: "panel ep-stats-box", role: "tabpanel", "aria-labelledby": "ep-tab-stats" }),
      el("div", { id: "ep-saved-box", role: "tabpanel", "aria-labelledby": "ep-tab-saved" }));
    showSub();
    paintAll();                                        // the last read at once, then a fresh one
    return load();
  }

  // ---------------------------------------------------------------- 0.28.0 the endpoint line / the path line
  // D1: the cleaned location split for display only: scheme + :// dimmed, host bold, a default port dimmed, other port and
  // path plain. The parts join back to the input exactly (DEVELOPMENT lesson 82: a display helper never adds URL parts);
  // anything that is not http(s) with a host is one plain part.
  const URL_RE = /^(https?)(:\/\/)(\[[0-9A-Fa-f:.]+\]|[^/:?#[\]@\s]+)(:\d{1,5})?([/?#].*)?$/i;
  function urlParts(loc) {
    const s = typeof loc === "string" ? loc : "";
    const m = URL_RE.exec(s);
    if (!m) return [{ text: s, cls: "" }];
    const scheme = m[1].toLowerCase(), port = m[4] || "";
    const dflt = (scheme === "https" && port === ":443") || (scheme === "http" && port === ":80");
    const out = [{ text: m[1] + m[2], cls: "u-dim" }, { text: m[3], cls: "u-host" }];
    if (port) out.push({ text: port, cls: dflt ? "u-dim" : "" });
    if (m[5]) out.push({ text: m[5], cls: "" });
    return out;
  }

  // D2 (review m6): chips after the URL, each only when known: the known endpoint's name (host details' document), else the
  // catalogue's provider link; the API style; the auth header; the measured region (the Endpoints view's CN/HK grouping)
  function endpointChips(model, hostReply) {
    const m = model && typeof model === "object" ? model : {};
    const r = hostReply && typeof hostReply === "object" ? hostReply : {};
    const doc = r.available && r.doc && typeof r.doc === "object" ? r.doc : {};
    const ep = doc.endpoint && typeof doc.endpoint === "object" ? doc.endpoint : {};
    const flags = m.flags && typeof m.flags === "object" ? m.flags : {};
    const out = [];
    if (str(ep.name)) out.push({ text: str(ep.name), title: "known endpoint (mll endpoints)", cls: "ep-name" });
    else if (m.provider && str(m.provider.name)) out.push({ text: str(m.provider.name), title: "provider (catalogue link)", cls: "ep-provider" });
    const style = str(m.api_style) || str(ep.api_style);
    if (style) out.push({ text: style, title: "API style", cls: "ep-style" });
    const auth = str(flags["deployment.auth_header_used"]) || str(ep.auth);
    if (auth) out.push({ text: "auth: " + auth, title: "auth header", cls: "ep-auth" });
    const ms = doc.measured && typeof doc.measured === "object" ? doc.measured : null;
    if (ms && arr(ms.countries).length) {
      const mr = measuredRegion(ms.countries, arr(ep.listed_countries), ms.compared);
      out.push({ text: mr.text, title: "measured region: " + noteOf(ms) + (mr.grouped ? "; " + mr.title : ""), cls: "ep-region" });
    }
    return out;
  }

  // D3: badges on the line: the measured region differs from the listed one; W2 (the server's `service_mismatch`, decided
  // by the plan warning's own rule). Evidence, never a verdict.
  function endpointBadges(hostReply) {
    const r = hostReply && typeof hostReply === "object" ? hostReply : {};
    const doc = r.available && r.doc && typeof r.doc === "object" ? r.doc : {};
    const out = [];
    if (doc.measured && doc.measured.compared === "differs") {
      out.push({ text: "region differs", title: "Measured region: the " + noteOf(doc.measured) + "; " + DIFFERS, cls: "badge-differs" });
    }
    const w = r.service_mismatch;
    if (w && typeof w === "object" && str(w.service) && str(w.endpoint)) {
      out.push({ text: "answered as " + M.show(w.service, 80), cls: "badge-w2",
                 title: "The service that answered is not " + M.show(w.endpoint, 80) + " (evidence, not a verdict)" });
    }
    return out;
  }
  function folderOfPath(p) { const s = str(p); const i = s.lastIndexOf("/"); return i > 0 ? s.slice(0, i) : (i === 0 ? "/" : ""); }
  function copyText(t) { if (root.navigator && root.navigator.clipboard) root.navigator.clipboard.writeText(String(t)); }

  // D1-D6: the line at the top of Overview and of the Map panel's Info tab (browser only: buttons get handlers).
  // o: {model (the /api/model reply), row (the catalogue row), host (the /host reply, or null while reading), home, ctx,
  //     compact (the Map panel), onRefresh (read the host reply again), onHost (scroll to the Host details block)}
  function locationLine(h, o) {
    const m = o.model || {}, row = o.row || {}, compact = Boolean(o.compact);
    const btn = (icon, label, title, run, cls) => h("button", { type: "button", class: (compact ? "icon-btn tiny-btn" : "small-btn") + (cls ? " " + cls : ""),
      title, "aria-label": label, onclick: run }, compact ? h("span", { "aria-hidden": "true", text: icon + " " }) : null, label);
    if (m.kind === "file") {
      const pane = h("div", { class: "fs-pane loc-fs", hidden: true });
      const close = () => { pane.hidden = true; M.clear(pane); };
      const browse = () => {
        if (!pane.hidden) { close(); return; }
        pane.hidden = false;
        if (M.widgets) M.widgets.browsePane(pane, { readOnly: true, start: folderOfPath(m.location) || null, close, fill: () => {} });
      };
      // 0.38.0 (core): an opaque file gets a badge and its facts line (size, hash, format, entropy)
      const facts = M.opaqueFacts ? M.opaqueFacts(m.fields) : null;
      return h("div", { class: "loc-line" + (compact ? " compact" : "") },
        h("div", { class: "loc-main" }, h("span", { class: "loc-label", text: "Path" }),
          h("code", { class: "loc-url", title: M.show(m.location, 2000), text: M.show(M.homePath(m.location, o.home), 2000) })),
        facts ? h("div", { class: "loc-opaque" },
          h("span", { class: "chip chip-opaque", title: "mll cannot read this file's format: no weights, layers or parameters", text: "opaque" }),
          h("span", { class: "loc-facts", title: facts.sha256 || "", text: facts.text })) : null,
        facts && facts.sections && facts.sections.length ? h("div", { class: "loc-sections" },   // 0.46.0 (core)
          h("div", { class: "muted", text: "Container sections (read-only, bodies not decoded):" }),
          h("table", { class: "op-sections" }, h("tbody", {}, facts.sections.map((s) => h("tr", {},
            h("td", {}, M.show(s.name, 60)),
            h("td", { class: "num" }, typeof s.size === "number" && M.opaqueView ? M.opaqueView.sizeText(s.size) : "-"),
            h("td", {}, M.classText ? M.classText(s.cls) : s.cls))))))
          : null,
        h("div", { class: "loc-actions" },
          btn("⧉", "Copy path", "Copy the full path", () => copyText(m.location)),
          btn("▸", "Show in folder browser", "Opens the folder browser at the file's folder (read-only: nothing is chosen)", browse)),
        pane);
    }
    const reply = o.host;
    const chips = endpointChips(Object.assign({}, m, { provider: row.provider || m.provider }), reply);
    const badges = endpointBadges(reply);
    const url = h("code", { class: "loc-url" }, urlParts(m.location).map((p) => h("span", { class: p.cls || undefined, text: p.text })));
    const looked = Boolean(reply && reply.available && reply.doc);
    const canFetch = reply && !looked && reply.reason !== "local server" && reply.unreadable !== true && reply.location;
    const fetchHost = async () => {
      const res = await runLookup({ url: reply.location }, o.ctx);
      if (res && res.done === "run" && o.onRefresh) await o.onRefresh();
    };
    const reprobe = () => {
      const CM = M.ctxMenu;
      if (!CM) return;
      const it = CM.modelItems(Object.assign({}, m, row, { model_id: m.model_id, kind: m.kind }), { ctx: o.ctx, sel: null, modify: false }).forms.find((x) => x.cmd === "probe");
      if (it) it.run();
    };
    return h("div", { class: "loc-line" + (compact ? " compact" : "") },
      h("div", { class: "loc-main" }, h("span", { class: "loc-label", text: "Endpoint" }), url,
        chips.map((c) => h("span", { class: "chip " + c.cls, title: c.title, text: M.show(c.text, 120) })),
        badges.map((b) => h("span", { class: "chip ep-badge " + b.cls, title: b.title, text: b.text }))),
      h("div", { class: "loc-actions" },
        btn("⧉", "Copy URL", "Copy the URL shown", () => copyText(m.location)),
        looked && o.onHost ? btn("ⓘ", "Host details", "Go to the Host details below", o.onHost) : null,
        canFetch ? btn("⟳", FETCH, FETCH_TITLE, fetchHost, "host-lookup") : null,
        // 0.34.2: with Plan first off the probe runs in one press (title read when drawn)
        btn("↻", "Probe", M.runButton ? M.runButton.actionTitle("probe") : "Puts the probe plan in the console; nothing is sent until you press Run there", reprobe),
        reply && reply.reason === "not looked up" ? h("span", { class: "muted small", text: "region and service check after " + FETCH }) : null));
  }

  // 0.31.0: the "answering" and "exposure" lines (core `plugin_api.profile_verdicts`, scrubbed and cut by
  // the core) at the top of Overview and of the Map panel's Info tab, each with a Why disclosure. Evidence, not a verdict;
  // `differs` carries the word in a --badge-warn chip, never colour alone. The texts follow `mll show` (cli.answering_text).
  const VERDICT_SUFFIX = "(evidence, not a verdict)";
  function isObj(v) { return v !== null && typeof v === "object" && !Array.isArray(v); }
  function answeringText(a) {
    const parts = [];
    if (str(a.asked)) parts.push("asked " + M.show(a.asked, 60));
    if (str(a.reply)) parts.push("replies say " + M.show(a.reply, 60) + (typeof a.mixed === "number" ? " (" + a.mixed + " models)" : ""));
    const t = isObj(a.tokenizer) ? a.tokenizer : null;
    if (t && str(t.tokenizer)) parts.push("tokenizer " + M.show(t.tokenizer, 60));
    else if (t && arr(t.families).length) parts.push("tokenizer families " + M.show(arr(t.families).join(", "), 60));
    else if (t && str(t.check)) parts.push("tokenizer " + M.show(t.check, 60));
    if (str(a.self_report)) parts.push("self-report " + M.show(a.self_report, 60) + " (weak)");
    return parts.join(" · ");
  }
  function whyText(w) {
    const c = typeof w.confidence === "number" && isFinite(w.confidence) ? w.confidence.toFixed(2) : "?";
    return M.show(w.field, 80) + " = " + M.show(w.value, 60) + " [" + M.show(w.source, 80) + ", " + c + "]";
  }
  function verdictModel(v) {
    if (!isObj(v)) return [];
    const out = [];
    for (const [kind, head] of [["answering", "Answering"], ["exposure", "Exposure"]]) {
      const d = v[kind];
      if (!isObj(d) || !str(d.label)) continue;
      out.push({ kind, head, text: kind === "answering" ? answeringText(d) : M.show(d.label, 200),
                 label: kind === "answering" ? M.show(d.label, 80) : "", warn: kind === "answering" && d.state === "differs",
                 why: arr(d.why).filter(isObj).slice(0, 3).map(whyText), would: M.show(d.would_change, 400) });
    }
    return out;
  }
  // 0.36.0: "Host: <registry country> · AS<n>[, …] <network name> · <holder org>" from a
  // /api/model/<id>/host reply (the core's allow-listed RDAP values); null without host details. AS values only when each
  // reads /^(AS)?[0-9]{1,10}$/ (AS added), at most 3; network name and holder cut to 80 characters for display.
  const AS_RE = /^(?:AS)?([0-9]{1,10})$/;
  function hostSummary(reply) {
    const r = isObj(reply) ? reply : {};
    if (r.available !== true || !isObj(r.doc) || !isObj(r.doc.details)) return null;
    const d = r.doc.details;
    const rd = arr(d.addresses).map((a) => (isObj(a) && isObj(a.rdap) ? a.rdap : null)).filter(Boolean);
    let cc = arr(d.countries).map(str).filter(Boolean);
    if (!cc.length) cc = Array.from(new Set(rd.map((x) => str(x.country)).filter(Boolean)));
    const asns = [];
    for (const x of rd) for (const a of arr(x.asns)) {
      const m = AS_RE.exec(String(typeof a === "number" || typeof a === "string" ? a : ""));
      const v = m ? "AS" + m[1] : null;
      if (v && !asns.includes(v) && asns.length < 3) asns.push(v);
    }
    const first = rd[0] || {};
    const cut = (v) => { const t = str(v); return t.length > 80 ? M.show(t.slice(0, 79), 80) + "…" : M.show(t, 80); };
    const net = cut(first.name), holder = cut(first.holder);
    const parts = [];
    if (cc.length) parts.push(M.show(cc.join(", "), 80));
    const network = [asns.join(", "), net].filter(Boolean).join(" ");
    if (network) parts.push(network);
    if (holder) parts.push(holder);
    return parts.length ? parts.join(" · ") : null;
  }
  function hostSummaryLine(h, reply) {
    const t = hostSummary(reply);
    if (t === null) return null;
    return h("div", { class: "verdict-line verdict-host" }, h("span", { class: "loc-label", text: "Host" }),
      h("span", { class: "verdict-text", text: t }), h("span", { class: "muted small", text: "(" + NOTE + ")" }));
  }
  function verdictLines(h, v, host) {
    const rows = verdictModel(v);
    const hl = hostSummaryLine(h, host);
    if (!rows.length && !hl) return null;
    return h("div", { class: "verdicts" }, rows.map((r) => h("div", { class: "verdict-line verdict-" + r.kind },
      h("span", { class: "loc-label", text: r.head }),
      h("span", { class: "verdict-text", text: r.text }),
      r.label ? (r.warn ? h("span", { class: "chip badge-warn verdict-state", text: r.label })
                        : h("span", { class: "verdict-state", text: "— " + r.label })) : null,
      h("span", { class: "muted small", text: VERDICT_SUFFIX }),
      h("details", { class: "verdict-why" }, h("summary", { text: "Why" }),
        r.why.length ? h("ul", {}, r.why.map((t) => h("li", { text: t }))) : null,
        h("p", { class: "muted small", text: r.would })))), hl);
  }

  const out = { lookupValues, runLookup, hostFacts, hostBlock, hostLine, hostLineNodes, endpointRows, renderEndpoints, measuredText,
                renderCards, hostSections, hostPane, ENDPOINTS_INTRO, EP_TABS, epHash, epSubLabels, baseKey, saveOfferFor, saveOffer, shortUrl, typedTarget, loadEndpointsView: loadView, saveEndpointsView: saveView,
                flag, countryName, ccText, endpointHaystack: haystack, statsSections, renderStats,
                statsModel, graphModel, starModel, starLit, STAR_NAMES, STAR_PER, mapModel, renderMap, MAP_BINS, measuredRegion, fetchTarget, emptyRow, ENDPOINT_COUNTRY_GROUPS: COUNTRY_GROUPS,
                ENDPOINT_FETCH_TITLE: FETCH_TITLE, ENDPOINT_STATS_TABLE_KEY: TABLE_KEY,
                ENDPOINTS_VIEW_KEY: VIEW_KEY, hlCode, mapHighlight, hlProps,
                ENDPOINT_COLS: COLS, ENDPOINT_MAX_ROWS: MAX_ROWS, HOST_NOTE: NOTE,
                urlParts, endpointChips, endpointBadges, locationLine, verdictModel, verdictLines, VERDICT_SUFFIX, hostSummary, hostSummaryLine,
                savedButton, savedEndpointRows, renderSavedEndpoints, canSaveEndpoint: canSave, saveEndpointValues: saveValues };
  Object.assign(M, out);
  M.endpointsView = { mount, load, lookupTyped, showPane };
  if (typeof module !== "undefined") module.exports = out;
})(typeof window !== "undefined" ? window : globalThis);
