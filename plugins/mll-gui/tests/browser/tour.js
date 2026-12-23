// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.55.0, run by hand: node tour.js <base url of a running `mll gui` with a full catalogue> [folder for pictures]
// Every built-in skin opens at 1366 and 390 pixels without a page error or sideways scrolling, and does its main task; then the
// ways in and out: Settings, the header's picker, the way back from a Classic page, ?skin=classic, a skin that never got ready.
const { chromium } = require(process.env.PLAYWRIGHT || "playwright");
const [base, shots] = process.argv.slice(2);
let failed = 0;
const ok = (what, yes, more) => { if (!yes) failed++; console.log((yes ? "ok   " : "FAIL ") + what + (more !== undefined ? "  " + JSON.stringify(more) : "")); };
const TASK = {
  bench: async (p, f) => { await f.locator(".ask button").first().click(); await f.getByText(/^Probe again/).click(); await p.locator("#skin-act button", { hasText: "Plan" }).waitFor(); },
  loom: async (p, f) => { await f.locator("#odd").click(); ok("  Loom: narrowed", /of/.test(await f.locator("#title").innerText())); },
  rounds: async (p, f) => { const a = await f.locator(".count b").innerText(); await f.locator("body").press("j"); await p.waitForTimeout(300); ok("  Rounds: one fewer to look at", Number(await f.locator(".count b").innerText()) === Number(a) - 1); },
  wire: async (p, f) => { if (!await f.locator("#scope").isVisible()) return ok("  Wire: says how to start", await f.locator("#start h1").isVisible()); await f.locator("#scope").press("ArrowLeft"); ok("  Wire: a request's detail", /First byte/.test(await f.locator("#detail").innerText())); },
};
(async () => {
  const b = await chromium.launch({ channel: "chrome", executablePath: process.env.CHROME });
  const open = async (skin, width) => {
    const c = await b.newContext({ viewport: { width, height: 850 } }), p = await c.newPage(), errors = [];
    p.setDefaultTimeout(9000);
    p.on("pageerror", (e) => errors.push(e.message)); p.on("console", (m) => { if (m.type() === "error" && !(/429/.test(m.text()) && /\/api\/start$/.test(m.location().url))) errors.push(m.text() + " " + (m.location().url || "")); });
    if (skin) await p.addInitScript((s) => { if (origin !== "null" && !sessionStorage.once) { sessionStorage.once = 1; localStorage.setItem("mll-gui.app.skin", s); sessionStorage.setItem("mll-gui.splash", "off"); } }, skin);
    await p.goto(base);
    return { c, p, errors, frame: async () => { await p.waitForSelector(".skin-frame"); await p.waitForSelector(".skin-cover", { state: "detached" }); return p.frames().find((f) => f.url().includes("/skin/")); } };
  };
  const all = (await (await fetch(new URL("/api/skins", base))).json()).skins.filter((s) => s.source === "built-in").map((s) => s.id);
  const only = await Promise.all(Object.keys(TASK).filter((s) => all.includes(s)).flatMap((s) => [1366, 390].map((w) => [s, w])).map(([s, w]) => async () => {
    const t = Date.now(), o = await open(s, w);
    try {
      const f = await o.frame(), ready = Date.now() - t;
      if (w === 1366) await TASK[s](o.p, f);
      const wide = await f.evaluate(() => document.documentElement.scrollWidth - innerWidth), out = await o.p.evaluate(() => document.documentElement.scrollWidth - innerWidth);
      if (shots) await o.p.screenshot({ path: `${shots}/${s}-${w}.png` });
      ok(`${s} at ${w}`, wide <= 0 && out <= 0 && !o.errors.length, { ready_ms: ready, wide, out, errors: o.errors });
    } catch (e) { ok(`${s} at ${w}`, false, e.message.split("\n")[0]); }
    await o.c.close();
  }));
  for (const f of only) await f();
  try {
    const o = await open(null, 1366), p = o.p;
    await p.waitForFunction(() => window.MLL && MLL.skinHost && MLL.skinHost.state.skins.length);
    ok("Classic is the default", !(await p.$(".skin-frame")));
    await p.locator("#settings-btn").click(); await p.locator("#set-appskin-pick").selectOption("rounds"); await o.frame();
    ok("Settings turns a skin on", /#\/skin$/.test(p.url()));
    await p.keyboard.press("Escape"); await p.locator("#nav-models").click(); await p.locator("#nav-skin").click(); await o.frame();
    ok("Models and back to the skin", /#\/skin$/.test(p.url()));
    await p.locator("#skin-pick").selectOption("classic"); await p.waitForFunction(() => !document.querySelector(".skin-frame"));
    ok("the header's picker turns it off", !/skin/.test(p.url()));
    await p.addInitScript(() => { if (origin !== "null" && !sessionStorage.marked) { sessionStorage.marked = 1; localStorage.setItem("mll-gui.app.skin", "loom"); sessionStorage.setItem("mll-gui.app.skin.starting", "loom"); } }); await p.reload();
    await p.waitForSelector(".skin-note");
    ok("a skin that never got ready: Classic, and why", !(await p.$(".skin-frame")), await p.locator(".skin-note").innerText());
    await p.evaluate(() => localStorage.setItem("mll-gui.app.skin", "loom")); await p.goto(base + "?skin=classic"); await p.waitForTimeout(1500);
    ok("?skin=classic", !(await p.$(".skin-frame")));
    ok("no page error on the way", !o.errors.length, o.errors);
  } catch (e) { ok("ways in and out", false, e.message.split("\n")[0]); }
  await b.close();
  console.log(failed ? failed + " failed" : "all ok");
  process.exit(failed ? 1 : 0);
})();
