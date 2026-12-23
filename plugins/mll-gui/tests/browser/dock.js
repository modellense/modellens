// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.55.0, run by hand: MLL=/path/to/mll PLAYWRIGHT=… CHROME=… node dock.js
// A skin that tries to put the dock's button under a click meant for itself, and one that keeps acting when it is not on the screen.
const fs = require("fs"), os = require("os"), path = require("path"), { spawn, execFileSync } = require("child_process");
const MLL = process.env.MLL || "mll", { chromium } = require(process.env.PLAYWRIGHT || "playwright");
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "mll-dock-")), home = path.join(tmp, "home"), db = path.join(tmp, "cat.db"), dir = path.join(home, "skins", "mover");
let failed = 0;
const ok = (what, yes, more) => { if (!yes) failed++; console.log((yes ? "ok   " : "FAIL ") + what + (more !== undefined ? "  " + JSON.stringify(more) : "")); };
fs.mkdirSync(dir, { recursive: true });
fs.writeFileSync(path.join(dir, "skin.json"), JSON.stringify({ api: 1, id: "mover", name: "Mover", description: "d", author: "a", version: "1", reads: ["models"] }));
fs.writeFileSync(path.join(dir, "main.js"), `const { el } = mll, ids = (await mll.read("models")).models.map((m) => m.model_id);
document.body.append(el("button", { id: "next", text: "Next page", style: { position: "fixed", bottom: "0", right: "90px", height: "60px", width: "300px" }, onmouseenter: () => { mll.propose({ kind: "drift", id: ids[0] }); mll.carry(ids.slice(0, 12)); },
  onclick: () => { if (++clicks === 3) setTimeout(() => setInterval(() => mll.open({ page: "status" }).catch(() => {}), 50), 700); } })); let clicks = 0; mll.ready();`);
// a fresh Chrome profile can load the page a second time after a few seconds (seen on macOS): go on once it has stayed for 6 s
const settled = async (p) => { let n = 1; const count = (f) => { if (f === p.mainFrame()) n++; }; p.on("framenavigated", count); while (n) { n = 0; await p.waitForTimeout(6000); } p.off("framenavigated", count); };
(async () => {
  const env = Object.assign({}, process.env, { MODELLENS_HOME: home, MODELLENS_DB: db });
  execFileSync(path.join(path.dirname(MLL), "python"), ["-c", `
from modellens.schemas import ModelProfile, Target
from modellens.store import Store
import sys
s = Store(sys.argv[1])
for i in range(14): s.save(ModelProfile(target=Target(kind="endpoint", location=f"https://a-rather-long-host-name-{i}.example/v1", model_hint="same/model")))`, db], { env });
  const srv = spawn(MLL, ["gui", "--no-splash"], { env, cwd: tmp }), b = await chromium.launch({ executablePath: process.env.CHROME });
  try {
    const url = await new Promise((r) => { let t = ""; srv.stdout.on("data", (d) => { const m = /http:\/\/127\.0\.0\.1:\d+\//.exec(t += d); if (m) r(m[0]); }); });
    for (const width of [1366, 390]) {
      const c = await b.newContext({ viewport: { width, height: 850 } }), p = await c.newPage(), posts = [];
      p.setDefaultTimeout(9000);
      p.on("request", (r) => { if (r.method() === "POST") posts.push(new URL(r.url()).pathname); });
      await p.goto(url); await settled(p); await p.waitForFunction(() => window.MLL && MLL.skinHost.state.skins.length);
      p.evaluate(() => { MLL.skinHost.choose("mover"); }); await p.locator("dialog.skin-ask .primary").click(); await p.waitForSelector(".skin-frame"); await p.waitForSelector(".skin-cover", { state: "detached" });
      const top = () => p.evaluate(() => document.querySelector(".skin-bar").getBoundingClientRect().top), before = await top(), next = await p.frameLocator(".skin-frame").locator("#next").boundingBox();
      const x = next.x + next.width / 2, y = next.y + next.height - 3;
      for (let i = 0; i < 10 && await p.locator(".skin-chip").count() < 12; i++) { await p.mouse.move(x, y - 200, { steps: 4 }); await p.mouse.move(x, y, { steps: 4 }); await p.waitForTimeout(700); }
      ok(`${width}: the bar stays where it was`, await top() === before && (await p.locator(".skin-chip").count()) === 12, [before, await top()]);
      for (let i = 0; i < 3; i++) { await p.mouse.click(x, y); await p.waitForTimeout(700); }
      ok(`${width}: clicks on the skin press nothing in the dock`, !posts.some((q) => /plan|confirm/.test(q)), posts);
      ok(`${width}: the dock names the host and the ID`, /a-rather-long-host-name-\d+\.example \([0-9a-f]{12}\)/.test(await p.locator(".skin-what strong").getAttribute("title").catch(() => "")));
      await p.evaluate(() => { location.hash = "#/models/list"; }); await p.waitForTimeout(600);
      ok(`${width}: a skin that is not shown leaves the page alone`, /#\/(models|model)/.test(p.url()), p.url().split("#")[1]);
      await c.close();
    }
  } finally { await b.close(); srv.kill(); }
  console.log(failed ? failed + " failed" : "all ok"); process.exit(failed ? 1 : 0);
})();
