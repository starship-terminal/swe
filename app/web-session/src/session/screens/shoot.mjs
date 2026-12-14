// Takes the session view's screens with Chrome, over the DevTools protocol, with no dependency but
// Node 22 (its built-in WebSocket) and a Chrome binary:
//
//   pnpm exec vite --config src/session/screens/vite.config.ts &      # the screens page, port 5199
//   node src/session/screens/shoot.mjs <out-dir> [scene ...]
//
// Each scene is drawn at 1280x800 and at a 390x844 phone (touch, mobile viewport), in light and in
// dark, and saved as <out-dir>/<scene>-<desktop|phone>-<light|dark>.png (a few scenes also at a 390x600 "short" phone). `CHROME` names the binary
// (default: Google Chrome on macOS). A scene is a name from SCENES below: a query for the page.
import { spawn } from "node:child_process";
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const SCENES = {
  default: "scene=default",
  "plan-card": "scene=plan-card",
  "plan-approval": "scene=plan-approval",
  "plan-approval-three": "scene=plan-approval-three",
  "plan-approval-queued": "scene=plan-approval-queued",
  "plan-approval-queued-open": "scene=plan-approval-queued-open",
  "plan-approved": "scene=plan-approved&click=Plan",
  "tasks-running": "scene=tasks-running",
  "tasks-finished": "scene=tasks-finished&click=Look%20for%20timing",
  "tasks-long": "scene=tasks-long",
  "task-stop-confirm": "scene=task-stop-confirm&click=Stop",
  "work-group-expanded": "scene=default&click=Worked%20for",
  "tool-expanded": "scene=default&click=Worked%20for|Edit%20src%2Fapp.py",
  streaming: "scene=streaming",
  "stopped-tool": "scene=stopped-tool&click=Worked%20%C2%B7",
  empty: "scene=empty",
  loading: "scene=loading",
  offline: "scene=offline",
  reconnecting: "scene=reconnecting",
  "session-gone": "scene=gone",
  "hub-not-answering": "scene=hub-down",
  "outbox-states": "scene=sends",
  "outbox-storage-down": "scene=sends-storage-down",
  "outbox-loading": "scene=sends-loading",
  "composer-empty": "scene=composer-empty",
  "composer-typing": "scene=composer-typing",
  "composer-multiline": "scene=composer-multiline",
  "composer-sending": "scene=composer-sending",
  "composer-busy": "scene=composer-busy",
  "composer-queued": "scene=composer-queued",
  "composer-queued-edit": "scene=composer-queued-edit",
  "composer-queued-many": "scene=composer-queued-many",
  "composer-approval-confirm": "scene=composer-approval-confirm",
  "composer-approval-queued": "scene=composer-approval-queued",
  "composer-menu-send": "scene=composer-menu-send",
  "composer-menu-attach": "scene=composer-menu-attach",
  "composer-menu-steer-stops": "scene=composer-menu-steer-stops",
  "composer-menu-steer-after-tool": "scene=composer-menu-steer-after-tool",
  "composer-menu-steer-next-turn": "scene=composer-menu-steer-next-turn",
  "composer-queued-menu": "scene=composer-queued-menu",
  "composer-error-note": "scene=composer-error-note",
  "composer-approval-error": "scene=composer-approval-error",
  "composer-approval-reloaded": "scene=composer-approval-reloaded",
  "composer-over-code": "scene=composer-over-code",
  "composer-over-diff": "scene=composer-over-diff",
  "composer-keyboard": "scene=composer-keyboard",
  "composer-keyboard-approval": "scene=composer-keyboard-approval",
  "composer-approval": "scene=composer-approval",
  "composer-approval-offline": "scene=composer-approval-offline",
  "composer-input-text": "scene=composer-input-text",
  "composer-input-choice": "scene=composer-input-choice",
  "composer-offline": "scene=composer-offline",
  "composer-storage-down": "scene=composer-storage-down",
  "composer-loading": "scene=composer-loading",
  "composer-no-steer": "scene=composer-no-steer",
  "composer-read-only": "scene=composer-read-only",
  "readonly-terminal": "scene=readonly-terminal",
  "readonly-tmux": "scene=readonly-tmux",
  "readonly-machine": "scene=readonly-machine",
  "readonly-hub-reason": "scene=readonly-hub-reason",
  "readonly-no-resume": "scene=readonly-no-resume",
  "readonly-no-keeper": "scene=readonly-no-keeper",
  "readonly-offline": "scene=readonly-offline",
  "readonly-pending": "scene=readonly-pending",
  "readonly-refused": "scene=readonly-refused",
  "readonly-asked": "scene=readonly-asked",
  "readonly-continued": "scene=readonly-continued",
  "caption-approval": "scene=caption-approval",
  "caption-message": "scene=caption-message",
  "composer-attachments": "scene=composer-attachments",
  "composer-hostile": "scene=composer-hostile",
  "composer-menu-steer-approval": "scene=composer-menu-steer-approval",
  "composer-menu-send-multiline": "scene=composer-menu-send-multiline",
  "composer-queued-conflict": "scene=composer-queued-conflict",
  "composer-queued-remove": "scene=composer-queued-remove",
  "composer-hostile-labels": "scene=composer-hostile-labels",
  "composer-acp-approval": "scene=composer-acp-approval",
  "composer-acp-many": "scene=composer-acp-many",
  // G19: the changes panel and Restore.
  changes: "scene=changes&click=3%20files",
  "changes-diff": "scene=changes-diff&click=3%20files|app.py",
  "restore-confirm": "scene=restore-confirm&click=Restore%20to%20before&gap=700",
  "restore-kept": "scene=restore-kept&click=Restore%20to%20before&gap=700",
  "restore-done": "scene=restore-done&click=Restore%20to%20before|Restore%203%20files&gap=700",
  "restore-refused": "scene=restore-refused&click=Restore%20to%20before|Restore%203%20files&gap=700",
  "restore-nothing": "scene=restore-nothing&click=1%20file%20%2B1%20%E2%88%920&gap=700",
  "checkpoint-skipped": "scene=checkpoint-skipped",
  "settings-chip": "scene=settings-chip",
  "settings-chip-long": "scene=settings-chip-long",
  "settings-chip-busy": "scene=settings-chip-busy",
  "settings-chip-typing": "scene=settings-chip-typing",
  "settings-chip-multiline": "scene=settings-chip-multiline",
  "settings-chip-busy-typing": "scene=settings-chip-busy-typing",
  "settings-chip-busy-multiline": "scene=settings-chip-busy-multiline",
  "settings-chip-plan": "scene=settings-chip-plan",
  "settings-chip-pending": "scene=settings-chip-pending",
  "settings-sheet": "scene=settings-sheet",
  "settings-pending": "scene=settings-pending",
  "settings-pending-next": "scene=settings-pending-next",
  "settings-many": "scene=settings-many",
  "settings-safe-area": "scene=settings-safe-area",
  "settings-keyboard": "scene=settings-keyboard",
  "settings-many-search": "scene=settings-many-search",
  "settings-no-list": "scene=settings-no-list",
  "settings-effort-plan": "scene=settings-effort-plan",
  "settings-effort-choices": "scene=settings-effort-choices",
  "settings-disabled": "scene=settings-disabled",
  "settings-offline": "scene=settings-offline",
  "settings-error": "scene=settings-error",
  "settings-mid-turn": "scene=settings-mid-turn",
  "settings-mid-turn-changed": "scene=settings-mid-turn-changed",
  "settings-hostile": "scene=settings-hostile",
  "settings-hostile-search": "scene=settings-hostile-search",
};
const SIZES = { desktop: { width: 1280, height: 800, mobile: false }, phone: { width: 390, height: 844, mobile: true } };
// A short phone (390x600: an iPhone with the keyboard up, or a landscape one) for the scenes whose layout must hold there too.
const SHORT = { width: 390, height: 600, mobile: true };
const SHORT_SCENES = new Set(["plan-approval-queued", "plan-approval-queued-open", "composer-approval-queued"]);
// `SHOOT_SIZES=name:WxH,...` replaces the sizes (a width under 768 is drawn as a phone), for a check at another size.
const custom = process.env.SHOOT_SIZES
  ? Object.fromEntries(
      process.env.SHOOT_SIZES.split(",").map((entry) => {
        const [name, size] = entry.split(":");
        const [width, height] = size.split("x").map(Number);
        return [name, { width, height, mobile: width < 768 }];
      }),
    )
  : null;
const sizesFor = (scene) => custom ?? (SHORT_SCENES.has(scene) ? { ...SIZES, short: SHORT } : SIZES);
const BASE = process.env.SCREENS_URL ?? "http://localhost:5199/";
const CHROME = process.env.CHROME ?? "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const PORT = Number(process.env.CDP_PORT ?? 9333);

const out = process.argv[2];
if (!out) throw new Error("usage: node shoot.mjs <out-dir> [scene ...]");
mkdirSync(out, { recursive: true });
const wanted = process.argv.slice(3);
const names = wanted.length > 0 ? wanted : Object.keys(SCENES);

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const profile = mkdtempSync(join(tmpdir(), "swe-screens-"));
const chrome = spawn(CHROME, [
  "--headless=new",
  `--remote-debugging-port=${PORT}`,
  `--user-data-dir=${profile}`,
  "--no-first-run",
  "--disable-gpu",
  "--hide-scrollbars",
  "about:blank",
], { stdio: "ignore" });

async function target() {
  for (let i = 0; i < 100; i++) {
    try {
      const list = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json();
      const page = list.find((entry) => entry.type === "page");
      if (page) return page.webSocketDebuggerUrl;
    } catch {
      // Chrome is still starting.
    }
    await sleep(100);
  }
  throw new Error("Chrome did not start");
}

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

  await call("Page.enable");
  await call("Runtime.enable");
  for (const name of names) {
    const query = SCENES[name];
    if (query === undefined) throw new Error(`no scene ${name}`);
    for (const [sizeName, size] of Object.entries(sizesFor(name))) {
      for (const theme of ["light", "dark"]) {
        await call("Emulation.setDeviceMetricsOverride", { width: size.width, height: size.height, deviceScaleFactor: 1, mobile: size.mobile });
        await call("Emulation.setTouchEmulationEnabled", { enabled: size.mobile });
        await call("Page.navigate", { url: `${BASE}?${query}&theme=${theme}` });
        // The scene is ready when the page says so. A scene that threw, or never got ready, stops the run: it would be a picture of a wrong state.
        let ready = false;
        for (let i = 0; i < 100 && !ready; i++) {
          const { result } = await call("Runtime.evaluate", { expression: "window.__failed ? 'failed: ' + window.__failed : window.__ready === true ? 'ready' : ''", returnByValue: true });
          if (result.value === "ready") ready = true;
          else if (typeof result.value === "string" && result.value.startsWith("failed")) throw new Error(`scene ${name} (${sizeName}, ${theme}) ${result.value}`);
          else await sleep(100);
        }
        if (!ready) throw new Error(`scene ${name} (${sizeName}, ${theme}) was not ready after 10 seconds`);
        await sleep(400); // the last animation settles
        const shot = await call("Page.captureScreenshot", { format: "png" });
        const file = join(out, `${name}-${sizeName}-${theme}.png`);
        writeFileSync(file, Buffer.from(shot.data, "base64"));
        console.log(file);
      }
    }
  }
  socket.close();
} finally {
  chrome.kill();
}
