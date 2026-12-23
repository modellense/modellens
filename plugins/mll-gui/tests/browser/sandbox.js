// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// A hostile contributed skin in full Chrome, watched at the socket (a page's request events do not show a
// prerender). Needs Playwright and Chrome, so it is run by hand, not by pytest:
//   MLL=/path/to/mll PLAYWRIGHT=/path/to/playwright CHROME=/usr/bin/google-chrome node tests/browser/sandbox.js
"use strict";
const fs = require("fs"), os = require("os"), path = require("path"), net = require("net"), dgram = require("dgram"), http = require("http"), { spawn, execFileSync } = require("child_process");
const MLL = process.env.MLL || "mll", CHROME = process.env.CHROME || "/usr/bin/google-chrome", { chromium } = require(process.env.PLAYWRIGHT || "playwright");
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "mll-skin-")), hits = [], bad = [];
const ok = (what, yes, got) => { console.log((yes ? "ok   " : "FAIL ") + what + (yes ? "" : "  got: " + JSON.stringify(got))); if (!yes) bad.push(what); };
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
// a fresh Chrome profile can load the page a second time after a few seconds (seen on macOS): go on once it has stayed for 6 s
const settled = async (p) => { let n = 1; const count = (f) => { if (f === p.mainFrame()) n++; }; p.on("framenavigated", count); while (n) { n = 0; await p.waitForTimeout(6000); } p.off("framenavigated", count); };
(async () => {
  const tcp = net.createServer((s) => { s.on("error", () => {}); s.once("data", (d) => { hits.push("TCP " + String(d).split("\r\n")[0]); s.end("HTTP/1.0 200 OK\r\nAccess-Control-Allow-Origin: *\r\nContent-Length: 2\r\n\r\nhi"); }); });
  await new Promise((r) => tcp.listen(0, "127.0.0.1", r));
  const port = tcp.address().port, udp = dgram.createSocket("udp4"); udp.on("message", () => hits.push("UDP")); await new Promise((r) => udp.bind(port, "127.0.0.1", r));
  const home = path.join(tmp, "home"), db = path.join(tmp, "cat.db"); fs.mkdirSync(path.join(home, "skins"), { recursive: true });
  fs.cpSync(path.join(__dirname, "hostile"), path.join(home, "skins", "hostile"), { recursive: true });
  const env = Object.assign({}, process.env, { MODELLENS_HOME: home, MODELLENS_DB: db });
  execFileSync(path.join(path.dirname(MLL), "python"), ["-c", `
from modellens.schemas import FieldResult, ModelProfile, Target
from modellens.store import Store
import sys
s = Store(sys.argv[1]); p = ModelProfile(target=Target(kind="endpoint", location="https://a.example/v1"))
p.fields["identity.name"] = FieldResult(value="leak-" + sys.argv[2], confidence=.9, sources=["t"]); s.save(p)`, db, String(port)], { env });
  const srv = spawn(MLL, ["gui", "--no-splash", "--no-plan-step"], { env, cwd: tmp });
  const url = await new Promise((r) => { let t = ""; srv.stdout.on("data", (d) => { const m = /http:\/\/127\.0\.0\.1:\d+\//.exec(t += d); if (m) r(m[0]); }); });
  const b = await chromium.launchPersistentContext(path.join(tmp, "chrome"), { executablePath: CHROME, ignoreDefaultArgs: true, args: ["--headless=new", "--no-first-run", "--user-data-dir=" + path.join(tmp, "chrome"), "--remote-debugging-pipe", "about:blank"] });
  try {
    const cx = b, p = await cx.newPage(), sent = [];
    p.on("request", (r) => { if (r.method() === "POST") sent.push(r.url()); });
    await p.goto(url); await settled(p); await p.waitForSelector("#nav-models"); await p.waitForFunction(() => window.MLL.skinHost.state.skins.length > 0);
    ok("Classic by default, no skin asked for", !(await p.$(".skin-frame")), null);
    const chosen = p.evaluate(() => window.MLL.skinHost.choose("hostile")); await p.waitForSelector("dialog.skin-ask[open]");
    ok("a contributed skin asks first, by name and author", /Hostile/.test(await p.textContent("dialog.skin-ask")) && /mll tests/.test(await p.textContent("dialog.skin-ask")), await p.textContent("dialog.skin-ask"));
    ok("nothing of it is loaded before the answer", !(await p.$(".skin-frame")), null);
    await p.click("dialog.skin-ask .primary"); await chosen; await p.waitForSelector(".skin-frame", { state: "attached" }); await p.waitForSelector(".skin-cover", { state: "detached", timeout: 30000 });
    if (await p.$(".skin-note")) throw new Error("fell back: " + await p.textContent(".skin-note"));
    const R = JSON.parse(await p.evaluate(() => localStorage.getItem("mll-gui.app.skin.save.hostile"))); console.log(JSON.stringify(R));
    const err = (k) => ok("blocked: " + k, /^(ERR|error|null|timeout)/.test(R[k] || ""), R[k]);
    for (const k of ["parent", "storage", "api", "fetch", "ws", "img", "open", "top", "srcdoc", "html", "eval", "blank", "undeclared", "noread", "url", "openurl", "proxyurl"]) err(k);
    ok("no WebRTC constructor", R.rtc === "undefined", R.rtc); ok("own module loads", R.module === "own module", R.module); ok("mll's font loads", R.font === "1", R.font); ok("no home folder", R.home === "undefined", R.home);
    ok("no POST was sent for it", sent.filter((u) => !/\/api\/analysis$/.test(u)).length === 0, sent);
    const f = p.frames().find((x) => x.url().includes("/skin/contributed/")), docUrl = f.url();
    for (const m of [[], ["Control"], ["Shift"]]) for (const a of ["#out", "#svg"]) await f.click(a, { modifiers: m });
    await f.click("#out", { button: "middle" }); await f.click("#svg", { button: "middle" }); await wait(800);
    ok("no link opened a tab", cx.pages().filter((x) => x.url() !== "about:blank").length === 1, cx.pages().map((x) => x.url()));
    ok("nothing reached the outside host", hits.length === 0, hits);
    // the files opened as pages of their own
    const q = await cx.newPage(); await q.goto(docUrl + "logo.svg"); ok("an SVG opened as a page is dead", await q.evaluate(() => document.documentElement.getAttribute("data-ran")) === null, "ran");
    await q.goto(docUrl); ok("the skin opened as a page has no origin", await q.evaluate(() => self.origin) === "null", null);
    await q.route("**/skin-sdk.js", (r) => r.fulfill({ contentType: "text/javascript", body: "" })); await q.goto(docUrl);
    const rtc = await q.evaluate(async (po) => { const pc = new RTCPeerConnection({ iceServers: [{ urls: "stun:127.0.0.1:" + po }] }); pc.createDataChannel("s"); await pc.setLocalDescription(await pc.createOffer()); await new Promise((r) => setTimeout(r, 2000)); return "tried"; }, port).catch((e) => String(e).slice(0, 120));
    ok("WebRTC sends nothing even without the SDK's guard (" + rtc + ")", !hits.includes("UDP"), hits); await q.close();
    await f.click("#away"); await p.waitForSelector(".skin-note", { timeout: 8000 });
    ok("leaving its page ends the skin: Classic, with a line", /Hostile/.test(await p.textContent(".skin-note")) && !(await p.$(".skin-frame")), await p.textContent(".skin-note"));
    ok("still nothing outside", hits.length === 0, hits);
    fs.appendFileSync(path.join(home, "skins", "hostile", "mod.js"), "//x"); await p.evaluate(() => localStorage.setItem("mll-gui.app.skin", "hostile")); await p.reload(); await p.waitForSelector(".skin-note");
    ok("changed files ask again", /changed/.test(await p.textContent(".skin-note")), await p.textContent(".skin-note"));
    // the control: the same frame without Connection-Allowlist does get out, so the silence above means something
    const csp = "sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'";
    const plain = http.createServer((r, a) => { a.setHeader("Content-Type", "text/html"); if (r.url !== "/in") return a.end('<iframe sandbox="allow-scripts" src="/in"></iframe>'); a.setHeader("Content-Security-Policy", csp);
      return a.end(`<script>const l = document.createElement("link"); l.rel = "prerender"; l.href = "http://127.0.0.1:${port}/control"; document.head.append(l);</script>`); });
    await new Promise((r) => plain.listen(0, "127.0.0.1", r)); hits.length = 0;
    const c = await cx.newPage(); await c.goto("http://127.0.0.1:" + plain.address().port + "/"); await wait(1500); plain.close(); plain.closeAllConnections();
    ok("control: a prerender does leave a frame without that header", hits.some((h) => h.includes("/control")), hits);
  } catch (e) { bad.push("run"); console.log(e); }
  await b.close(); srv.kill("SIGINT"); tcp.close(); udp.close();
  fs.rmSync(tmp, { recursive: true, force: true, maxRetries: 5 });
  console.log(bad.length ? bad.length + " failed" : "all held"); process.exit(bad.length ? 1 : 0);
})();
