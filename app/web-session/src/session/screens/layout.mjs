// The session view's layout checks in Chrome, over the DevTools protocol, with no dependency but Node 22 and a Chrome
// binary (as shoot.mjs). webkit.swift runs the same checks (layout-checks.js) in WebKit.
//
//   pnpm exec vite --config src/session/screens/vite.config.ts &      # the screens page, port 5199
//   node src/session/screens/layout.mjs [check ...]       # the named checks (every one when none is named)
//   node src/session/screens/layout.mjs --grid [state ...] # the room grid (room.ts): every state, size, keyboard and draft
//
// Each check prints PASS or FAIL with what it measured; the run exits 1 if any failed. `--shots=<dir>` saves a picture of
// every failing cell (and of every named check). `CHROME` names the binary (default: Google Chrome on macOS).
import { spawn } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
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
/** A named cell of the room grid: a state at one size, keyboard (kb), home indicator (safe) and draft. */
const room = (name, tray, request, width, height, kb, safe, draft, font = 16) => ({ name, scene: null, tray, request, width, height, run: `room(${JSON.stringify(tray)}, ${JSON.stringify(request)}, ${kb}, ${safe}, ${JSON.stringify(draft)}, ${font})` });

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
  // The keyboard up (review of PR 2044, 2026-12-13): each of these clipped answers, the bar or a choice before room.ts.
  room("room-tool-q8-open-375x603-kb260", "q8-open", "tool", 375, 603, 260, 0, "empty"),
  room("room-plan-q1-open-390x600-kb336", "q1-open", "plan", 390, 600, 336, 34, "empty"),
  room("room-plan-q8-open-375x603-kb336", "q8-open", "plan", 375, 603, 336, 34, "empty"),
  room("room-tool-q1-390x664-kb336", "q1", "tool", 390, 664, 336, 34, "empty"),
  room("room-tool-q1-375x667-kb336", "q1", "tool", 375, 667, 336, 34, "empty"),
  room("room-error-plan-375x603-kb260", "q1-open", "error-plan", 375, 603, 260, 0, "one"),
  room("room-error-plan-390x664-kb336", "q1-open", "error-plan", 390, 664, 336, 34, "one"),
  room("room-orphan-375x603-kb260", "q1", "orphan", 375, 603, 260, 0, "empty"),
  room("room-orphan-375x667-kb336", "q1", "orphan", 375, 667, 336, 34, "empty"),
  room("room-long-draft-390x844-kb336", "none", "none", 390, 844, 336, 34, "long"),
  room("room-long-draft-390x753-kb336", "none", "none", 390, 753, 336, 34, "long"),
  room("room-long-draft-375x603-kb260", "none", "none", 375, 603, 260, 0, "long"),
  room("room-plan-q1-open-long-draft-390x753-kb336", "q1-open", "plan", 390, 753, 336, 34, "long"),
  room("room-tool-q8-open-long-draft-390x844-kb336", "q8-open", "tool", 390, 844, 336, 34, "long"),
  room("room-choice6-q8-open-390x753-kb336", "q8-open", "choice6", 390, 753, 336, 34, "empty"),
  room("room-edit-plan-375x603-kb260", "q1-open", "plan+edit", 375, 603, 260, 0, "one"),
  // Second review (2026-12-13): an editor in the tray with the keyboard up, a strip counted twice, a 20 px root font.
  room("room-edit-plan-q3-390x844-kb336", "q3-open", "plan+edit", 390, 844, 336, 34, "empty"),
  room("room-edit-plan-q3-375x667-kb260", "q3-open", "plan+edit", 375, 667, 260, 0, "empty"),
  room("room-edit-tool-q8-390x844-kb336", "q8-open", "tool+edit", 390, 844, 336, 34, "empty"),
  room("room-orphan-strip-once-375x603-kb260", "q1", "orphan", 375, 603, 260, 0, "empty"),
  room("room-plan-q1-font20-375x667-kb260", "q1", "plan", 375, 667, 260, 0, "one", 20),
  room("room-send-menu-390x600", "q1-open", "send-menu", 390, 600, 0, 34, null),
  room("room-send-menu-390x664", "q1-open", "send-menu", 390, 664, 0, 34, null),
  // Third review: a two-choice question shows its text and both choices when it fits, and one whole choice when it does not.
  room("room-choice2-375x667", "none", "choice2", 375, 667, 0, 34, "empty"),
  room("room-choice2-390x844", "none", "choice2", 390, 844, 0, 34, "empty"),
  room("room-choice2-375x667-kb336", "none", "choice2", 375, 667, 336, 0, "empty"),
  room("room-choice2-390x844-font20", "none", "choice2", 390, 844, 0, 34, "one", 20),
  room("room-edit-choice6-q8-390x844-kb260", "q8-open", "choice6+edit", 390, 844, 260, 0, "empty"),
  room("room-choice6-font20-320x568-kb260", "none", "choice6", 320, 568, 260, 0, "one", 20),
  // Two queued messages open in their editors: the one just opened is the one kept whole and focused.
  { name: "room-two-editors-q8-390x844-kb260", scene: "composer-empty", width: 390, height: 844, run: "twoEditors(260, 0)" },
  { name: "room-two-editors-q8-375x667-kb336", scene: "composer-empty", width: 375, height: 667, run: "twoEditors(336, 0)" },
];

const BASE = process.env.SCREENS_URL ?? "http://localhost:5199/";
const CHROME = process.env.CHROME ?? "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const PORT = Number(process.env.CDP_PORT ?? 9334);
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

const args = process.argv.slice(2);
const grid = args.includes("--grid");
const shots = args.find((a) => a.startsWith("--shots="))?.slice("--shots=".length) ?? null;
if (shots !== null) mkdirSync(shots, { recursive: true });
const wanted = args.filter((a) => !a.startsWith("--"));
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

let failed = 0;
let passed = 0;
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
  const shoot = async (name) => {
    if (shots === null) return;
    const shot = await call("Page.captureScreenshot", { format: "png" });
    writeFileSync(join(shots, `chrome-${name}.png`), Buffer.from(shot.data, "base64"));
  };
  const load = async (scene, width, height) => {
    await size(width, height);
    await call("Emulation.setTouchEmulationEnabled", { enabled: width < 768 });
    await call("Page.navigate", { url: `${BASE}?scene=${scene}&theme=light` });
    for (let i = 0; i < 100; i++) {
      const state = await evaluate("window.__failed ? 'failed: ' + window.__failed : window.__ready === true ? 'ready' : ''");
      if (state === "ready") {
        await sleep(400);
        await evaluate(SCRIPT);
        return;
      }
      if (typeof state === "string" && state.startsWith("failed")) throw new Error(`scene ${scene} ${state}`);
      await sleep(100);
    }
    throw new Error(`scene ${scene} was not ready after 10 seconds`);
  };
  await call("Page.enable");
  await call("Runtime.enable");

  // A name that matches nothing (misspelled, or a check the other runner has) fails the run: it never passes by running nothing.
  const unmatched = (names) => {
    for (const w of wanted.filter((w) => !names.includes(w))) {
      failed++;
      console.log(`FAIL ${w} (Chrome) no such ${grid ? "grid state" : "check"}`);
    }
  };
  if (!grid) {
    unmatched(CHECKS.map((c) => c.name));
    for (const check of CHECKS.filter((c) => wanted.length === 0 || wanted.includes(c.name))) {
      await load(check.scene ?? (await sceneOf(check.request)), check.width, check.height);
      for (const width of check.drag ?? []) {
        await size(width, Math.round(check.height - (check.width - width) / 15));
        await sleep(16);
      }
      if (check.drag) await sleep(600);
      // Run once; `await` takes a check that returns a value and one that returns a promise alike.
      const result = await evaluate(`(async () => JSON.stringify(await window.__layout.${check.run}))()`);
      const ok = typeof result === "string" && result.includes('"ok":true');
      if (ok) passed++;
      else failed++;
      console.log(`${ok ? "PASS" : "FAIL"} ${check.name} (Chrome) ${result}`);
      await shoot(check.name);
    }
  } else {
    // The grid: one load per state, then every size, keyboard, home indicator and draft on it.
    await load("composer-empty", 390, 844);
    const plan = await evaluate("JSON.stringify(window.__layout.GRID)");
    const g = JSON.parse(plan);
    const states = [...g.trays.flatMap((tray) => g.requests.map((request) => [tray, request, g.drafts])), ...g.extra];
    unmatched(states.map(([tray, request]) => `${request}-${tray}`));
    const d = new Set();
    // Cells where a part is taller than the whole area above the bar (it can only be reached by scrolling).
    const short = new Set();
    for (const [tray, request, drafts] of states) {
      const state = `${request}-${tray}`;
      if (wanted.length > 0 && !wanted.includes(state)) continue;
      const scene = await evaluate(`window.__layout.sceneFor(${JSON.stringify(request)})`);
      await load(scene, 390, 844);
      // A setup that throws (the state never came) is a failure, never a state with nothing in it to measure.
      const made = await call("Runtime.evaluate", { expression: `window.__layout.setup(${JSON.stringify(tray)}, ${JSON.stringify(request)}).then(() => "made")`, returnByValue: true, awaitPromise: true });
      if (made.result.value !== "made") {
        failed++;
        console.log(`FAIL ${state} (Chrome) the setup threw: ${made.exceptionDetails?.exception?.description ?? "no result"}`);
        continue;
      }
      for (const [width, height] of g.sizes) {
        await size(width, height);
        await sleep(150);
        const raw = await call("Runtime.evaluate", { expression: `(async () => JSON.stringify(await window.__layout.cells(${JSON.stringify(g.insets)}, ${JSON.stringify(drafts)}, ${JSON.stringify(g.fonts)})))()`, returnByValue: true, awaitPromise: true });
        if (typeof raw.result.value !== "string" || raw.result.value === "[]") {
          failed++;
          console.log(`FAIL ${state} ${width}x${height} (Chrome) the check threw: ${raw.exceptionDetails?.exception?.description ?? raw.exceptionDetails?.text ?? "no result"}`);
          continue;
        }
        const cells = JSON.parse(raw.result.value);
        for (const cell of cells) {
          const name = `${state} ${width}x${height} kb${cell.kb} safe${cell.safe} draft-${cell.draft ?? "kept"} font${cell.font}`;
          if (cell.scrolls) d.add(name);
          if (cell.short?.length > 0) short.add(`${name}: ${cell.short.join(", ")}`);
          if (cell.ok) passed++;
          else {
            failed++;
            console.log(`FAIL ${name} (Chrome) ${cell.fails.join("; ")}`);
          }
        }
        // A picture of the cell that was checked last at this size, when one of them failed.
        if (cells.some((cell) => !cell.ok)) await shoot(`${state}-${width}x${height}`);
      }
    }
    console.log(`rule D (the area above the bar scrolls) in ${d.size} cells${d.size > 0 ? `:\n  ${[...d].join("\n  ")}` : ""}`);
    console.log(`too short to hold a part whole (reached by scrolling) in ${short.size} cells${short.size > 0 ? `:\n  ${[...short].join("\n  ")}` : ""}`);
  }
  console.log(`Chrome: ${passed} passed, ${failed} failed`);
  socket.close();

  async function sceneOf(request) {
    // The named room checks load their scene by the same rule as the grid.
    return ["plan", "error-plan", "orphan", "send-menu"].includes(request.split("+")[0]) ? "plan-approval" : "composer-empty";
  }
} finally {
  chrome.kill();
}
process.exit(failed > 0 ? 1 : 0);
