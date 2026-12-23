// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// A starting point: a list of models, a filter and two actions. The guide is plugins/mll-gui/docs/skins.md.
const { el, clear, text, state } = mll;
let models = [], names = {};

function draw() {
  const find = document.querySelector("#find").value.toLowerCase();
  const shown = models.filter((m) => (names[m.model_id] + m.location).toLowerCase().includes(find));
  document.querySelector("#count").textContent = `${shown.length} of ${models.length} models`;
  clear(document.querySelector("#list")).append(...shown.slice(0, 100).map((m) => el("li", {},
    el("button", { class: "name", text: names[m.model_id], onclick: () => mll.open({ id: m.model_id }) }),
    el("span", { text: text(m.location, 80) }),
    m.kind === "endpoint" ? el("button", { class: "act", text: "Check for drift", onclick: () => mll.propose({ kind: "drift", id: m.model_id }) }) : null)));
}

async function load() {
  const [all, table] = await Promise.all([mll.read("models"), mll.read("table", { fields: ["target.model", "identity.name"] })]);
  models = all.models;
  names = Object.fromEntries(models.map((m) => { const [listed, name] = table.rows[m.model_id] || []; return [m.model_id, text(name || listed || m.model_id, 60)]; }));
}

document.querySelector("#skin").append(
  el("h1", { id: "count" }),
  el("input", { id: "find", type: "search", placeholder: "Filter", "aria-label": "Filter the models", oninput: draw }),
  el("ul", { id: "list" }));
await load();
draw();
mll.ready();                                               // mll shows the skin from here on
let version = state.version;
mll.on("change", async () => { if (state.version && state.version !== version) { version = state.version; await load(); draw(); } });
