// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.48.0 (core plan): the kind of host behind a saved endpoint (Labs, Cloud platforms,
// Inference hosts, Routers) as a filter of the Models list and the Map, and as a Map grouping. The core's table
// decides (catalogue rows carry `host_groups`); nothing is guessed here: a host without a row is "Not classified", a host in
// two groups matches both and has a Map cluster of its own. Files and local servers are "Local". A sorting aid, not a
// measurement. DOM-free.
"use strict";
(function (root) {
  const M = root.MLL = root.MLL || {};
  // the core's ids and labels in its order (tests/test_v0480_host_groups.py keeps them equal); `short` for a list row
  const HOST_GROUPS = [
    { id: "lab", label: "Labs", short: "lab" },
    { id: "cloud", label: "Cloud platforms", short: "cloud" },
    { id: "inference", label: "Inference hosts", short: "inference" },
    { id: "router", label: "Routers", short: "router" },
  ];
  const LOCAL = "Local", UNCLASSIFIED = "Not classified";
  const HELP = {
    multi: "Hosts that fit more than one group. They are also shown under each of their groups.",
    none: "Hosts that are not in ModelLens's table. They are never guessed: add a row to host_groups.yaml in the mll home folder to place one.",
    local: "Model files, and servers on this computer or a private network.",
  };
  const NOTE = "A sorting aid, not a measurement.";

  function list(v) { return Array.isArray(v) ? v : []; }
  function isLocal(m) { return Boolean(m) && (m.kind === "file" || list(m.host_groups).includes("local")); }
  // the group ids of one row in the core's order; [] = not classified, or local
  function groupIds(m) { const have = list(m && m.host_groups); return HOST_GROUPS.filter((g) => have.includes(g.id)).map((g) => g.id); }
  function named(m, prop) { return HOST_GROUPS.filter((g) => groupIds(m).includes(g.id)).map((g) => g[prop]).join(" + "); }
  // one label per row: the Map's cluster ("Inference hosts + Routers" is a cluster of its own)
  function hostGroupKey(m) { return isLocal(m) ? LOCAL : named(m, "label") || UNCLASSIFIED; }

  // is the core new enough to say?
  function hasHostGroups(doc) { return list(doc && doc.host_groups).length > 0; }

  function inHostGroup(m, want) {
    if (!want) return true;
    if (want === "local") return isLocal(m);
    if (isLocal(m)) return false;
    const ids = groupIds(m);
    return want === "none" ? !ids.length : want === "multi" ? ids.length > 1 : ids.includes(want);
  }

  // the select's options with counts; [] on an older core. Every model is under at least one of them.
  function hostGroupOptions(doc) {
    if (!hasHostGroups(doc)) return [];
    const models = list(doc.models), help = new Map(list(doc.host_groups).map((g) => [g && g.id, String((g && g.help) || "")]));
    const opt = (value, label, title) => {
      const hit = models.filter((m) => inHostGroup(m, value));
      return { value, label: label + " (" + hit.length + ")", title: title + (title && !/[.!?]$/.test(title) ? "." : "") + " " + NOTE };
    };
    return [{ value: "", label: "all" }, ...HOST_GROUPS.map((g) => opt(g.id, g.label, help.get(g.id) || "")),
            opt("multi", "More than one group", HELP.multi), opt("none", UNCLASSIFIED, HELP.none), opt("local", LOCAL, HELP.local)];
  }
  function hostGroupValue(options, want) { return list(options).some((o) => o.value === want) ? want : ""; }

  // fills a <select> (h = M.el) and returns the value it now has; the select's label is hidden on an older core
  function paintHostGroups(h, sel, doc, want, prefix) {
    const opts = hostGroupOptions(doc), value = hostGroupValue(opts, want);
    M.clear(sel).append(...opts.map((o) => h("option", { value: o.value, text: o.value || !prefix ? o.label : prefix + ": " + o.label,
                                                         title: o.title, selected: o.value === value })));
    sel.value = value;
    return value;
  }

  // "" when nothing is known (an older core), so old rows read as before
  function known(m) { return Boolean(m) && m.kind === "endpoint" && Array.isArray(m.host_groups); }
  // a list group's tag: every model there has the same host
  function hostGroupTag(models) {
    const tags = new Set(list(models).filter(known).map((m) => (isLocal(m) ? "local" : named(m, "short") || "not classified")));
    return tags.size === 1 ? Array.from(tags)[0] : "";
  }
  // "Routers. OpenRouter: one interface to many hosts (from its own page)"
  function hostGroupText(m) {
    if (!known(m)) return "";
    if (isLocal(m)) return LOCAL;
    const key = hostGroupKey(m);
    if (key === UNCLASSIFIED) return key + ". Add a row to host_groups.yaml in the mll home folder to place it.";
    return key + (m.host_why ? ". " + M.show(m.host_why, 240) : "");
  }
  function hostGroupTitle(m) { const t = hostGroupText(m); return t ? "\nHost group: " + t : ""; }

  const out = { HOST_GROUPS, hostGroupKey, hasHostGroups, inHostGroup, hostGroupOptions, hostGroupValue, paintHostGroups, hostGroupTag,
                hostGroupText, hostGroupTitle };
  Object.assign(M, out);
  if (typeof module !== "undefined") module.exports = out;
})(typeof window !== "undefined" ? window : globalThis);
