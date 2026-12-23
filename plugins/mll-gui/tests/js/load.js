// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// Loads the page's DOM-free functions into globalThis.MLL, in the order index.html loads them (node only).
"use strict";
const path = require("path");
const STATIC = path.join(__dirname, "..", "..", "mll_gui", "static");
const ORDER = ["theme.js", "splash.js", "core.js", "serverwatch.js", "sorttable.js", "router.js", "keys.js", "header.js", "runbutton.js", "catalogue.js", "widgets.js", "intensity.js", "dupes.js", "tab_overview.js", "tab_evidence.js",
               "tab_history.js", "tab_weights.js", "tab_evals.js", "tab_modify.js", "tab_chat.js", "compare.js",
               "drawer.js", "advanced.js", "stepbutton.js", "free.js", "discover.js", "specialcat.js", "hostgroups.js", "watchlist.js", "opaque.js", "monogram.js", "history.js", "shell.js",
               "skins.js", "probe3d.js", "newanalysis.js", "settings.js", "wizard.js", "prompts.js", "proxy.js", "monitor.js", "skinhost.js"];   // 0.55.0: skinhost.js   // 0.52.0: skins.js, probe3d.js   // 0.29.0: monitor.js   // 0.24.0: discover.js (was special.js), specialcat.js   // 0.23.0: header.js   // 0.20.0: proxy.js   // 0.19.0: wizard.js, prompts.js   // 0.7.0; 0.8.0: tab_chat.js; 0.9.0: splash.js; 0.10.0: special.js, watchlist.js; 0.17.0: widgets.js, dupes.js
for (const f of ORDER) require(path.join(STATIC, f));
// A fake `h`: element descriptions instead of DOM nodes.
function h(tag, props, ...kids) {
  return { tag, props: props || {}, kids: kids.flat().filter((k) => k !== null && k !== undefined && k !== false) };
}
module.exports = { M: globalThis.MLL, h, STATIC, ORDER };
