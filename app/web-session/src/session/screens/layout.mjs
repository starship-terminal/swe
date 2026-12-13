// The session view's layout checks in Chrome, over the DevTools protocol, with no dependency but Node 22 and a Chrome
// binary (as shoot.mjs). webkit.swift runs the same checks (layout-checks.js) in WebKit.
//
//   pnpm exec vite --config src/session/screens/vite.config.ts &      # the screens page, port 5199
//   node src/session/screens/layout.mjs [check ...]
//
// Each check loads a scene at a size and runs one check in the page; it prints PASS or FAIL with what it measured, and
// the run exits 1 if any failed. `CHROME` names the binary (default: Google Chrome on macOS).
import { spawn } from "node:child_process";
import { mkdtempSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const SCRIPT = readFileSync(join(here, "layout-checks.js"), "utf8");
/** Widths from `from` down to `to` by `step`, ending on `to` itself. */
const range = (from, to, step) => {
  const widths = Array.from({ length: Math.floor((from - to) / step) + 1 }, (_, i) => from - i * step);
  return widths.at(-1) === to ? widths : [...widths, to];
};

export const CHECKS = [
  // A waiting request's answers stay whole above the bar, with the queued tray open, down to a 390x600 view (G13, 2026-12-13).
  { name: "answers-plan-queued-390x600", scene: "plan-approval-queued-open", width: 390, height: 600, run: "answers()" },
  { name: "answers-plan-queued-390x750", scene: "plan-approval-queued-open", width: 390, height: 750, run: "answers()" },
  { name: "answers-plan-queued-390x844", scene: "plan-approval-queued-open", width: 390, height: 844, run: "answers()" },
  { name: "answers-plan-queued-1280x800", scene: "plan-approval-queued-open", width: 1280, height: 800, run: "answers()" },
  { name: "answers-tool-queued-390x600", scene: "composer-approval-queued", width: 390, height: 600, run: "answers()" },
  { name: "answers-tool-queued-390x750", scene: "composer-approval-queued", width: 390, height: 750, run: "answers()" },
  { name: "answers-tool-390x600", scene: "composer-approval", width: 390, height: 600, run: "answers()" },
  // The page itself never scrolls, with a long timeline of task rows and tool rows all open.
  { name: "page-fits-long-timeline-390x750", scene: "tasks-long", width: 390, height: 750, run: "pageFits()" },
  { name: "page-fits-long-timeline-1280x800", scene: "tasks-long", width: 1280, height: 800, run: "pageFits()" },
  // A timeline at its end stays there while the view is dragged from 1280 to 390 wide.
  { name: "end-after-narrowing-1280-to-390", scene: "tasks-long", width: 1280, height: 800, run: "atEnd()", drag: range(1250, 390, 30) },
];

const BASE = process.env.SCREENS_URL ?? "http://localhost:5199/";
const CHROME = process.env.CHROME ?? "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const PORT = Number(process.env.CDP_PORT ?? 9334);
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

const wanted = process.argv.slice(2);
const chrome = spawn(CHROME, ["--headless=new", `--remote-debugging-port=${PORT}`, `--user-data-dir=${mkdtempSync(join(tmpdir(), "swe-layout-"))}`, "--no-first-run", "--disable-gpu", "about:blank"], { stdio: "ignore" });

async function target() {
  for (let i = 0; i < 100; i++) {
    try {
      const page = (await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json()).find((entry) => entry.type === "page");
      if (page) return page.webSocketDebuggerUrl;
    } catch {
      // Chrome is still starting.
    }
    await sleep(100);
  }
  throw new Error("Chrome did not start");
}

let failed = false;
try {
  const socket = new WebSocket(await target());
  await new Promise((resolve, reject) => {
    socket.onopen = resolve;
    socket.onerror = reject;
  });
  let id = 0;
  const waiting = new Map();
  socket.onmessage = (event) => {
    const message = JSON.parse(event.data);
    if (message.id !== undefined) {
      waiting.get(message.id)?.(message);
      waiting.delete(message.id);
    }
  };
  const call = (method, params = {}) =>
    new Promise((resolve, reject) => {
      const mine = ++id;
      waiting.set(mine, (message) => (message.error ? reject(new Error(`${method}: ${message.error.message}`)) : resolve(message.result)));
      socket.send(JSON.stringify({ id: mine, method, params }));
    });
  const evaluate = async (expression) => (await call("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true })).result.value;
  const size = (width, height) => call("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: width < 768 });

  await call("Page.enable");
  await call("Runtime.enable");
  for (const check of CHECKS.filter((c) => wanted.length === 0 || wanted.includes(c.name))) {
    await size(check.width, check.height);
    await call("Emulation.setTouchEmulationEnabled", { enabled: check.width < 768 });
    await call("Page.navigate", { url: `${BASE}?scene=${check.scene}&theme=light` });
    let ready = false;
    for (let i = 0; i < 100 && !ready; i++) {
      const state = await evaluate("window.__failed ? 'failed: ' + window.__failed : window.__ready === true ? 'ready' : ''");
      if (state === "ready") ready = true;
      else if (typeof state === "string" && state.startsWith("failed")) throw new Error(`scene ${check.scene} ${state}`);
      else await sleep(100);
    }
    if (!ready) throw new Error(`scene ${check.scene} was not ready after 10 seconds`);
    await sleep(500);
    await evaluate(SCRIPT);
    for (const width of check.drag ?? []) {
      await size(width, Math.round(check.height - (check.width - width) / 15));
      await sleep(16);
    }
    if (check.drag) await sleep(600);
    // Run once; `await` takes a check that returns a value and one that returns a promise alike.
    const result = await evaluate(`(async () => JSON.stringify(await window.__layout.${check.run}))()`);
    const ok = typeof result === "string" && result.includes('"ok":true');
    if (!ok) failed = true;
    console.log(`${ok ? "PASS" : "FAIL"} ${check.name} (Chrome) ${result}`);
  }
  socket.close();
} finally {
  chrome.kill();
}
process.exit(failed ? 1 : 0);
