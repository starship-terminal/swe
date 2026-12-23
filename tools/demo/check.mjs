#!/usr/bin/env node
/* Opens a built bundle the way a host would, with Node's own modules:
 *
 *   node tools/demo/check.mjs [build/demo/swe-demo.tar.gz] [--shots=DIR] [--crawl]
 *
 * It unpacks the archive, serves it from /demos/swe/ behind a plain static
 * server that has nothing else, frames it in a page of its own and drives
 * headless Chrome (CHROME names one) through every page at 1280 and 375 wide.
 * It fails when a request leaves the folder or isn't a 200, a page throws, a
 * page asks for something that wasn't recorded, or draws none of its data.
 * --shots saves a picture of each page. --crawl also presses every button and
 * opens every link it finds, and lists what those asked for that isn't there.
 */
import { execFileSync, spawn, spawnSync } from "node:child_process";
import fs from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";

const args = process.argv.slice(2);
const option = (name) => args.find((a) => a.startsWith(`--${name}=`))?.slice(name.length + 3);
const bundle = path.resolve(args.find((a) => !a.startsWith("--")) ?? "build/demo/swe-demo.tar.gz");
const shots = option("shots") && path.resolve(option("shots"));
const BASE = "/demos/swe/";
// Each page, and words that only its data puts there.
const PAGES = [
  ["overview", ["Top models", "claude-opus-5-5"]], ["sessions", ["Rate limit the public endpoints", "tidepool-api"]],
  ["calendar", ["Week"]], ["pricing", ["claude-opus-5-5"]], ["repositories", ["quillworks-demo", "paper-lantern"]],
  ["tasks", ["Forecasts show the wrong day"]], ["inbox", ["Species list for 2026"]], ["accounts", ["61%"]],
  ["harnesses", ["2.1.300"]], ["compute", ["PID 4110"]], ["plugins", ["quillworks"]], ["skills", ["review-checklist"]],
  ["agents", ["Shared by every coding agent"]], ["mcp", ["docs-search"]], ["hooks", ["no-push-to-main"]],
  ["worktrees", ["tidepool-api-batch-import"]], ["models", ["gpt-6.1-sol"]], ["status", ["Claude", "Operational"]],
  ["settings", ["Settings"]], ["doctor", ["copy-desk"]],
  // A page reached with an address of its own.
  ["skills?skill=%2Fhome%2Frobin%2F.swe%2Fskills%2Freview-checklist", ["Look for a test that fails"]],
];
const problems = [];

/* ------------------------------------------------------- unpack and serve */

if (!fs.existsSync(bundle)) {
  console.error(`no bundle at ${bundle}; run python3 tools/demo/build.py first`);
  process.exit(1);
}
const dir = fs.mkdtempSync(path.join(os.tmpdir(), "swe-demo-check-"));
execFileSync("tar", ["-xzf", bundle, "-C", dir]);
const TYPES = { ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
  ".json": "application/json", ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon" };
const HOST = `<!doctype html><meta name="viewport" content="width=device-width, initial-scale=1"><title>host</title><style>body{margin:0}iframe{border:0;width:100vw;height:100vh;display:block}</style>
<script>localStorage.setItem("swe.remote", "the host's own")</script><iframe src="${BASE}"></iframe>`;
const server = http.createServer((req, res) => {
  const { pathname } = new URL(req.url, "http://x");
  const file = path.join(dir, pathname.slice(BASE.length) || "index.html");
  let status = 404, type = "text/plain", body = "not found";
  if (pathname === "/host") [status, type, body] = [200, TYPES[".html"], HOST];
  else if (pathname.startsWith(BASE) && !path.relative(dir, file).startsWith("..") && fs.existsSync(file) && fs.statSync(file).isFile()) {
    [status, type, body] = [200, TYPES[path.extname(file)] ?? "application/octet-stream", fs.readFileSync(file)];
  }
  if (status !== 200 && pathname !== "/favicon.ico") problems.push(`${pathname} answered ${status}`);
  res.writeHead(status, { "Content-Type": type }).end(body);
});
await new Promise((done) => server.listen(0, "127.0.0.1", done));
const origin = `http://127.0.0.1:${server.address().port}`;

/* ---------------------------------------------------------------- Chrome */

const chrome = process.env.CHROME || ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "google-chrome", "chromium", "chromium-browser"]
  .find((c) => (c.startsWith("/") ? fs.existsSync(c) : spawnSync("which", [c]).status === 0));
if (!chrome) {
  console.error("no Chrome found: set CHROME to one");
  process.exit(1);
}
const profile = fs.mkdtempSync(path.join(os.tmpdir(), "swe-demo-chrome-"));
const flags = ["--headless=new", "--remote-debugging-port=0", `--user-data-dir=${profile}`, "--no-first-run", "--hide-scrollbars",
  "--disable-extensions", "--disable-background-networking", "--disable-component-update", "--disable-sync", "about:blank"];
if (process.env.CI) flags.unshift("--no-sandbox");
const browser = spawn(chrome, flags, { stdio: ["ignore", "ignore", "pipe"] });
// However this ends, an error included, Chrome and its folders go with it.
process.on("exit", () => {
  browser.kill("SIGKILL");
  for (const folder of [dir, profile]) {
    try { fs.rmSync(folder, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 }); }
    catch (err) { console.warn(`left ${folder}: ${err.code}`); }
  }
});
const endpoint = await new Promise((done, fail) => {
  let text = "";
  const timer = setTimeout(() => fail(new Error("Chrome did not start")), 30000);
  browser.stderr.on("data", (d) => {
    text += d;
    const found = text.match(/ws:\/\/\S+/);
    if (found) { clearTimeout(timer); done(found[0]); }
  });
});
const ws = new WebSocket(endpoint);
await new Promise((done) => ws.addEventListener("open", done, { once: true }));
let serial = 0;
const waiting = new Map(), listeners = [];
ws.addEventListener("message", ({ data }) => {
  const msg = JSON.parse(data);
  if (msg.id) {
    const { done, fail } = waiting.get(msg.id);
    waiting.delete(msg.id);
    if (msg.error) fail(new Error(msg.error.message)); else done(msg.result);
  } else listeners.forEach((f) => f(msg));
});
const send = (method, params = {}, sessionId) => new Promise((done, fail) => {
  const id = ++serial;
  const timer = setTimeout(() => { waiting.delete(id); fail(new Error(`Chrome did not answer ${method}`)); }, 30000);
  waiting.set(id, { done: (v) => { clearTimeout(timer); done(v); }, fail: (e) => { clearTimeout(timer); fail(e); } });
  ws.send(JSON.stringify({ id, method, params, sessionId }));
});
ws.addEventListener("close", () => {
  for (const { fail } of waiting.values()) fail(new Error("Chrome closed"));
  waiting.clear();
});
const pause = (ms) => new Promise((done) => setTimeout(done, ms));

async function openTab(width, height) {
  const { targetId } = await send("Target.createTarget", { url: "about:blank" });
  const { sessionId } = await send("Target.attachToTarget", { targetId, flatten: true });
  const on = (method, params) => send(method, params, sessionId);
  await Promise.all(["Page.enable", "Runtime.enable", "Network.enable"].map((m) => on(m)));
  await on("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: width < 700 });
  const said = [];
  listeners.push((msg) => {
    if (msg.sessionId !== sessionId) return;
    if (msg.method === "Runtime.consoleAPICalled") said.push(msg.params.args.map((a) => a.value ?? a.description).join(" "));
    if (msg.method === "Runtime.exceptionThrown") problems.push(`${width}: ${msg.params.exceptionDetails.exception?.description ?? msg.params.exceptionDetails.text}`);
    if (msg.method === "Network.requestWillBeSent") {
      const url = msg.params.request.url;
      if (!/^(data|blob|about):/.test(url) && !url.startsWith(origin + BASE) && !/\/(host|favicon\.ico)$/.test(url.split(origin)[1] ?? "")) problems.push(`${width}: a request left the folder: ${url}`);
    }
  });
  // Runs in the framed app, as a person sees it.
  const run = async (code) => {
    const { result, exceptionDetails } = await on("Runtime.evaluate", {
      expression: `(async () => { const win = frames[0], doc = win.document; ${code} })()`, awaitPromise: true, returnByValue: true });
    if (exceptionDetails) throw new Error(exceptionDetails.exception?.description ?? exceptionDetails.text);
    return result.value;
  };
  const until = async (code, ms = 8000) => {
    for (const end = Date.now() + ms; Date.now() < end; await pause(50)) if (await run(`return !!(${code})`).catch(() => false)) return true;
    return false;
  };
  const shoot = async (name) => {
    if (!shots) return;
    fs.mkdirSync(shots, { recursive: true });
    const { data } = await on("Page.captureScreenshot", { format: "png" });
    fs.writeFileSync(path.join(shots, `${name}-${width}.png`), Buffer.from(data, "base64"));
  };
  await on("Page.navigate", { url: `${origin}/host` });
  if (!await until(`doc.querySelector("#panel .page")`)) problems.push(`${width}: the app never drew`);
  return { run, until, shoot, said, on };
}

/* ----------------------------------------------------------------- checks */

const TEXT = `doc.getElementById("panel").innerText`;
async function goTo(tab, hash) {
  await tab.run(`doc.querySelectorAll("dialog[open]").forEach((d) => d.close()); win.location.hash = ${JSON.stringify(hash)}`);
}

for (const [width, height] of [[1280, 860], [375, 780]]) {
  const tab = await openTab(width, height);
  for (const [page, words] of PAGES) {
    await goTo(tab, `#/${page}`);
    for (const word of words) if (!await tab.until(`${TEXT}.includes(${JSON.stringify(word)})`)) problems.push(`${width}: ${page} doesn't show "${word}"`);
    await pause(350);
    const over = await tab.run(`return doc.documentElement.scrollWidth - win.innerWidth`);
    if (over > 1) problems.push(`${width}: ${page} is ${over}px wider than the window`);
    await tab.shoot(page.includes("?") ? `${page.split("?")[0]}-detail` : page);
  }
  // A chat, from its row in the list.
  await goTo(tab, "#/sessions");
  await tab.until(`doc.querySelector("[data-key]")`);
  const key = await tab.run(`const s = await win.fetch("/v1/app/sessions").then((r) => r.json()); return s.sessions.find((x) => x.status === "done").key`);
  await goTo(tab, `#/sessions?chat=${encodeURIComponent(key)}`);
  if (!await tab.until(`doc.querySelectorAll("#panel .bubble, #panel .msg, #chat-log > *").length > 3`)) problems.push(`${width}: the chat of ${key} is empty`);
  await pause(400);
  await tab.shoot("chat");
  // A write says it isn't saved; the host's own storage is left alone.
  const answer = await tab.run(`const r = await win.fetch("/v1/app/hooks/link", { method: "POST" }); return [r.status, doc.getElementById("demo-message")?.textContent]`);
  if (answer[0] !== 403 || !/demo/.test(answer[1] ?? "")) problems.push(`${width}: a write answered ${JSON.stringify(answer)}`);
  await tab.shoot("message");
  const kept = await tab.run(`return [localStorage.getItem("swe.remote"), Object.keys(localStorage).filter((k) => k !== "swe.remote" && !k.startsWith("demo:swe:"))]`);
  if (kept[0] !== "the host's own" || kept[1].length) problems.push(`${width}: the host's storage changed: ${JSON.stringify(kept)}`);
  for (const line of new Set(tab.said)) if (/not recorded|failed to load|couldn't read/.test(line)) problems.push(`${width}: ${line}`);
}

/* ------------------------------------------------------------------ crawl */

if (args.includes("--crawl")) {
  const tab = await openTab(1280, 860);
  const missing = new Map();
  const CONTROLS = `[...(doc.querySelector("dialog[open]") || doc.getElementById("panel")).querySelectorAll("button, a[href^='#'], [role=tab], [data-key], summary")].filter((e) => e.offsetParent && !e.disabled)`;
  let pressed = 0;
  // Each press starts from a fresh app: pages remember the last tab and view.
  const press = async (page, trail) => {
    await tab.run(`win.localStorage.clear(); win.stale = true; win.location.hash = "#/${page}"; win.location.reload()`);
    await tab.until(`!win.stale && doc.querySelector("#panel .page")`);
    await pause(250);
    pressed += trail.length ? 1 : 0;
    let name = "";
    for (const i of trail) {
      name = await tab.run(`const e = ${CONTROLS}[${i}]; if (!e) return ""; const n = (e.innerText || e.title || e.getAttribute("aria-label") || e.className).trim().slice(0, 40); e.click(); return n;`);
      await pause(160);
    }
    return name;
  };
  for (const [page] of PAGES.filter(([p]) => !p.includes("?"))) {
    await press(page, []);
    const count = Math.min(await tab.run(`return ${CONTROLS}.length`), 40);
    for (let i = 0; i < count; i++) {
      tab.said.length = 0;
      const name = await press(page, [i]);
      for (const line of tab.said) if (/not recorded/.test(line) && !missing.has(line)) missing.set(line, `${page} > ${name}`);
      const inner = await tab.run(`return doc.querySelector("dialog[open]") ? Math.min(${CONTROLS}.length, 15) : 0`);
      for (let j = 0; j < inner; j++) {
        tab.said.length = 0;
        const deeper = await press(page, [i, j]);
        for (const line of tab.said) if (/not recorded/.test(line) && !missing.has(line)) missing.set(line, `${page} > ${name} > ${deeper}`);
      }
    }
  }
  console.log(`crawl: ${pressed} presses, ${missing.size} request(s) with no recording`);
  for (const [line, where] of missing) console.log(`  ${where}\n    ${line}`);
}

/* ------------------------------------------------------------------- done */

const gone = new Promise((done) => browser.once("exit", done));
await send("Browser.close").catch(() => browser.kill());
await gone;
ws.close();
server.close();
if (problems.length) {
  console.error(`demo check: ${problems.length} problem(s)\n  ${[...new Set(problems)].join("\n  ")}`);
  process.exit(1);
}
console.log(`demo check passed: ${PAGES.length} pages and a chat at 1280 and 375 wide`);
process.exit(0);
