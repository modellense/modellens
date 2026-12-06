// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.30.1 (core): the Commands page reads the Reads/Writes/Network/
// Example block of a command's epilog as a definition list, and shows each group's intro (`about`) in the tree and on a
// command page ("Part of <group>: <about>", then the group's help for a subcommand). Neutral fixtures only.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const path = require("path");
const { M, h, STATIC } = require("./load.js");
const A = M.advanced;

// as command_tree() sends it: escape_control turned each line break into "\\n" and click's \b marker into "\\x08"
const ESCAPED = "\\x08\\nReads: $MODELLENS_HOME/cost/prices.yaml\\nWrites: nothing (creates the empty cost folder when " +
  "it is missing)\\nNetwork: none\\nExample: mll cost prices\\n\\nPrices are yours: mll-cost never ships any.";

test("AT4: effectBlock reads the four labels in order and keeps the rest as text", () => {
  const eb = A.effectBlock(ESCAPED);
  assert.deepStrictEqual(eb.rows.map((r) => r.label), ["Reads", "Writes", "Network", "Example"]);
  assert.strictEqual(eb.rows[2].value, "none");
  assert.strictEqual(eb.rows[3].value, "mll cost prices");
  assert.strictEqual(eb.rest, "Prices are yours: mll-cost never ships any.");
  assert.ok(!JSON.stringify(eb).includes("x08") && !JSON.stringify(eb).includes("\\b"));
});

test("AT4: a raw \\b marker and real line breaks work too; more Example lines are kept in order", () => {
  const eb = A.effectBlock("\b\nReads: a\nWrites: b\nNetwork: none\nExample: mll x\nExample: mll y");
  assert.deepStrictEqual(eb.rows.map((r) => r.value), ["a", "b", "none", "mll x", "mll y"]);
  assert.strictEqual(eb.rest, "");
});

test("AT4: an epilog without the labels gives null (shown as before); a label inside a sentence is text", () => {
  assert.strictEqual(A.effectBlock(""), null);
  assert.strictEqual(A.effectBlock(null), null);
  assert.strictEqual(A.effectBlock("MODEL_ID is the 12-character profile ID.\\nIt reads: the catalogue"), null);
  assert.strictEqual(A.effectBlock("Reads:"), null);                // a label with no value is not a row
});

test("AT4: effectNodes is a definition list; the Example is code with a Copy button that copies that line", () => {
  const copied = [];
  const dl = A.effectNodes(h, A.effectBlock(ESCAPED), (t) => copied.push(t));
  assert.strictEqual(dl.tag, "dl");
  assert.deepStrictEqual(dl.kids.filter((k) => k.tag === "dt").map((k) => k.props.text), ["Reads", "Writes", "Network", "Example"]);
  const ex = dl.kids[dl.kids.length - 1];
  assert.strictEqual(ex.props.class, "example");
  assert.strictEqual(ex.kids[0].tag, "code");
  assert.strictEqual(ex.kids[0].props.text, "mll cost prices");
  const btn = ex.kids.find((k) => k.tag === "button");
  btn.props.onclick();
  assert.deepStrictEqual(copied, ["mll cost prices"]);
});

const GROUPS = [
  { group: "Core", about: "The core's own commands.", commands: [
    { label: "endpoints", path: ["endpoints"], help: "List the known endpoints.", fields: [], route: "run" },
    { label: "endpoints lookup", path: ["endpoints", "lookup"], help: "Look up hosts.", fields: [], route: "plan",
      group_help: "List the known endpoints: the names `mll probe NAME` takes.\\n\\nThe shipped entries." }] },
  { group: "mll-cost 0.1.10", about: "ModelLens plugin: cost estimates before API requests.", commands: [
    { label: "cost prices", path: ["cost", "prices"], help: "Show your price table.", fields: [], route: "run",
      group_help: "Show this month's API usage." }] },
  { group: "old-plugin 1.0", commands: [{ label: "old", path: ["old"], help: "", fields: [], route: "run" }] },
];

test("AT4: the tree's section rows carry the group's about; the intro row is not a tree item", () => {
  const rows = A.navTree(GROUPS, new Set(), null);
  const sec = rows.filter((r) => r.type === "section");
  assert.deepStrictEqual(sec.map((r) => r.about), ["The core's own commands.", "ModelLens plugin: cost estimates before API requests.", ""]);
  const li = A.navIntro(h, sec[1]);
  assert.strictEqual(li.tag, "li");
  assert.strictEqual(li.props.role, "none");
  assert.strictEqual(li.props.class, "nintro");
  assert.strictEqual(li.props.text, "ModelLens plugin: cost estimates before API requests.");
});

test("AT4: a command page names its group and about; a subcommand also gets the group's help (never its epilog)", () => {
  const look = A.formContext(GROUPS, GROUPS[0].commands[1]);
  assert.strictEqual(look.group, "Core");
  assert.strictEqual(look.about, "The core's own commands.");
  assert.ok(look.groupHelp.startsWith("List the known endpoints") && !look.groupHelp.includes("Reads:"));
  const cp = A.formContext(GROUPS, GROUPS[1].commands[0]);
  assert.strictEqual(cp.group, "mll-cost");
  assert.strictEqual(cp.groupHelp, "Show this month's API usage.");
  const old = A.formContext(GROUPS, GROUPS[2].commands[0]);         // an older core: no about, no group_help
  assert.deepStrictEqual(old, { group: "old-plugin", about: "", groupHelp: "" });
});

test("AT4: showForm renders the block through effectNodes and the intro through formContext (el/textContent only)", () => {
  const src = fs.readFileSync(path.join(STATIC, "advanced.js"), "utf8");
  const body = src.slice(src.indexOf("function showForm(c)"), src.indexOf("function showForm(c)") + 2500);
  assert.ok(body.includes("formContext(state.tree, c)") && body.includes("effectNodes(el, eb, copyLine)"));
  assert.ok(body.includes('"Part of " + ctx.group + ": "'));
  assert.ok(!/innerHTML|insertAdjacentHTML|outerHTML/.test(src));
});

// fix round: label lines count only in the leading \b block; a later paragraph stays text
test("m2: a later paragraph starting with a label stays text, never a row", () => {
  const eb = A.effectBlock("\\x08\\nReads: a\\nWrites: b\\nNetwork: none\\nExample: mll x\\n\\n" +
                           "Example: mll y is an old epilog line\\nNetwork: as before");
  assert.deepStrictEqual(eb.rows.map((r) => r.value), ["a", "b", "none", "mll x"]);
  assert.strictEqual(eb.rest, "Example: mll y is an old epilog line\nNetwork: as before");
  // no leading \b block: nothing is a row, whatever a paragraph starts with
  assert.strictEqual(A.effectBlock("MODEL_ID is the profile ID.\\n\\nExample: mll show 3f2a"), null);
});

// fix round (finding): a plugin group's help carries the loader's "[<plugin>] " prefix; the page names the plugin once
test("FLD: formContext drops a leading [<plugin>] prefix from the group help", () => {
  const groups = [{ group: "mll-cost 0.1.10", about: "Cost estimates.",
                    commands: [{ label: "cost prices", group_help: "[mll-cost] Cost estimates: list them." }] }];
  const ctx = A.formContext(groups, groups[0].commands[0]);
  assert.strictEqual(ctx.groupHelp, "Cost estimates: list them.");
  const mid = A.formContext(groups, { label: "cost prices", group_help: "Costs [mll-cost] stay" });
  assert.strictEqual(mid.groupHelp, "Costs [mll-cost] stay");                  // only a leading prefix goes
});
