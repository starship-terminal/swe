// The screens page: the session view over a scripted hub. `?scene=<name>&theme=light|dark` picks
// what it shows; `window.__scene` lets a person (or a screenshot script) push more frames, cut the
// stream or go offline. Only the dev server serves it (see vite.config.ts).
import "../../index.css";

import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import { createSessionStore, describeSends, MAYBE_SENT, type Frame, type OutboxEntry, type Snapshot } from "../../core";
import { MemoryStorage } from "../../core/outbox-storage";
import type { OutboxView } from "../../core/outbox";
import type { Environment, Timers } from "../../core/supervisor";
import type { JsonRequest, JsonResponse, StreamHandlers, Transport } from "../../core/transport";
import { composerScene, seedDraft } from "../../composer/scenes";
import { planScene } from "../../features/plan/scenes";
import { tasksScene } from "../../features/tasks/scenes";
import { settingsScene } from "../../composer/settings/scenes";
import { DeviceDirectory, DeviceDirectoryProvider } from "../../multidevice";
import { readonlyScene } from "../../readonly/scenes";
import { SessionView } from "../SessionView";

const KEY = "claude:session-1";

interface Recording {
  connections: { frames: Frame[] }[];
  snapshots: { body: Snapshot }[];
}

const fixtures = import.meta.glob<Recording>("../../../../../tests/fixtures/session-view/*.json", { eager: true, import: "default" });
const fixture = (name: string): Recording => {
  const found = Object.entries(fixtures).find(([path]) => path.endsWith(`/${name}.json`));
  if (found === undefined) throw new Error(`no fixture ${name}`);
  return found[1];
};

class Script implements Transport {
  handlers: StreamHandlers | null = null;
  open(_path: string, handlers: StreamHandlers) {
    this.handlers = handlers;
    return { close() {} };
  }
  // Answers a scene gave for a route (a path that holds `match`); every other request is a 404. The newest answer wins.
  private routes: { match: string; method: "GET" | "POST"; handler: (path: string, request?: unknown) => Promise<JsonResponse> | JsonResponse }[] = [];
  on(match: string, handler: (path: string, request?: unknown) => Promise<JsonResponse> | JsonResponse, method: "GET" | "POST" = "GET"): void {
    this.routes.unshift({ match, method, handler });
  }
  async json(path?: string, request?: JsonRequest): Promise<JsonResponse> {
    const method = request?.method ?? "GET";
    const route = this.routes.find((entry) => (path ?? "").includes(entry.match) && entry.method === method);
    return route === undefined ? { status: 404, body: undefined } : route.handler(path ?? "", request);
  }
  frames(...frames: Frame[]): void {
    this.handlers?.onOpen();
    for (const frame of frames) this.handlers?.onFrame(frame);
  }
  end(end: Parameters<StreamHandlers["onEnd"]>[0]): void {
    this.handlers?.onEnd(end);
  }
}

class Env implements Environment {
  isOnline = true;
  private listeners = new Set<{ online(): void; offline(): void; visible(): void }>();
  online() {
    return this.isOnline;
  }
  subscribe(listener: { online(): void; offline(): void; visible(): void }) {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }
  set(online: boolean): void {
    this.isOnline = online;
    for (const listener of this.listeners) (online ? listener.online : listener.offline)();
  }
}

// Timers that fire only when asked: nothing reconnects, retries or ages while a screen is photographed.
class Manual implements Timers {
  private next = 1;
  private waiting = new Map<number, () => void>();
  now = () => Date.now();
  setTimeout(callback: () => void): unknown {
    this.waiting.set(this.next, callback);
    return this.next++;
  }
  clearTimeout(handle: unknown): void {
    this.waiting.delete(handle as number);
  }
  /** Run every timer that is waiting now (the ones they arm wait for the next call). */
  fire(): void {
    const run = Array.from(this.waiting.values());
    this.waiting.clear();
    for (const callback of run) callback();
  }
}
const frozen = new Manual();

const params = new URLSearchParams(window.location.search);
const scene = params.get("scene") ?? "default";
const theme = params.get("theme");
if (theme === "light" || theme === "dark") document.documentElement.dataset.theme = theme;

const transport = new Script();
// `/v1/status` lists what the hub can do, as a real hub does; a scene that needs another list answers it again.
transport.on("/v1/status", () => ({
  status: 200,
  body: { ok: true, v: 1, protocols: [1, 2], features: ["sync_v2", "snapshot", "command_id", "command_lookup", "checkpoint_restore"], boot_id: "screens" },
}));
const env = new Env();
const store = createSessionStore({
  sessionKey: KEY,
  transport,
  timers: frozen,
  random: () => 0,
  environment: env,
  openStorage: async () => new MemoryStorage(scene === "sends-storage-down" || scene === "composer-storage-down" ? "IndexedDB failed (connection lost)" : ""),
  newId: () => `w-${Math.random().toString(16).slice(2, 10)}`,
});

// What the screens page's device directory answers (a caption scene sets it).
let deviceList: unknown = { devices: [] };
const directory = new DeviceDirectory({ read: async () => ({ status: 200, body: deviceList }) });

const sleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

// G19: a turn that changed three files (and, in some scenes, made a file the keeper is not sure the agent made).
const CHANGED = [
  { path: "src/app.py", kind: "modify", from: "A0", to: "A1", added: 2, removed: 1, diff: "--- a/src/app.py\n+++ b/src/app.py\n@@ -1,3 +1,4 @@\n def total(items):\n-    return sum(items)\n+    clean = [i for i in items if i is not None]\n+    return sum(clean)\n \n" },
  { path: "tests/test_app.py", kind: "add", to: "T1", added: 3, removed: 0, diff: "--- /dev/null\n+++ b/tests/test_app.py\n@@ -0,0 +1,3 @@\n+from app import total\n+def test_none():\n+    assert total([1, None]) == 1" },
  { path: "notes/old.md", kind: "delete", from: "O0", added: 0, removed: 4, no_diff: "long" },
];
const APPEARED = { path: ".env", kind: "add", to: "E1", added: 1, removed: 0, unsure: true, no_diff: "secret" };

function changedTurn(files: unknown[], checkpoint: Record<string, unknown> = { checkpoint_id: "cp-9", files: 41 }): Frame[] {
  const at = (type: string, seq: number, data: unknown, turn = true): Frame =>
    ({ v: 2, type, session: KEY, seq, ts: 1760000100 + seq, ...(turn ? { turn_id: "t9" } : {}), data }) as unknown as Frame;
  return [
    at("turn.started", 90, {}),
    at("session.state", 91, { state: "running" }, false),
    // The keeper's order: the person's message, then the checkpoint (logged once `send_turn` returned the turn id).
    at("message.completed", 92, { id: "u9", kind: "user", text: "Skip missing values in total()" }),
    at("checkpoint.created", 93, checkpoint),
    at("message.completed", 94, { id: "a9", kind: "assistant", text: "total() now skips None, with a test for it." }),
    at("turn.ended", 95, { status: "completed" }),
    ...(files.length > 0 ? [at("changes.updated", 96, { files, cause: "turn", checkpoint_id: checkpoint["checkpoint_id"] })] : []),
    at("session.state", 97, { state: "idle" }, false),
  ];
}

/** The keeper's answer to a restore, on the stream, as it comes after the hub's 200. */
function restored(commandId: string, note: string): Frame[] {
  const at = (type: string, seq: number, data: unknown): Frame => ({ v: 2, type, session: KEY, seq, ts: 1760000200 + seq, command_id: commandId, data }) as unknown as Frame;
  return [
    at("command.receipt", 100, { status: "accepted", op: "restore" }),
    at("checkpoint.created", 101, { checkpoint_id: "cp-pre", files: 41, note: "Saved before a restore" }),
    at("changes.updated", 102, { files: CHANGED.map((f) => ({ ...f, from: f.to, to: f.from, diff: undefined, no_diff: undefined })), cause: "restore", checkpoint_id: "cp-9" }),
    at("checkpoint.restored", 103, { checkpoint_id: "cp-9", files: 3, undo_id: "cp-pre" }),
    at("command.result", 104, { op: "restore", ok: true, note }),
  ];
}

function entry(over: Partial<OutboxEntry> & Pick<OutboxEntry, "commandId" | "text" | "status">): OutboxEntry {
  return { session: KEY, attachments: [], mode: "queue", createdAt: Date.now(), attempts: 1, ...over };
}

function showSends(entries: OutboxEntry[], over: Partial<OutboxView> = {}): void {
  const outbox: OutboxView = {
    entries,
    persistent: true,
    note: "",
    paused: null,
    inFlight: null,
    owner: "screens",
    loading: false,
    storageDown: false,
    ...over,
  };
  store.setState({
    outbox,
    sends: describeSends({ outbox, connection: store.getState().connection, loaded: true, online: env.isOnline }),
  });
}

async function run(): Promise<void> {
  seedDraft(scene, KEY);
  store.getState().start();
  const base = fixture("default");
  const all = base.connections[0]?.frames ?? [];
  await sleep(30);
  // G21: the read-only bar, Continue in SWE and the device captions.
  const ro = {
    key: KEY,
    store,
    transport,
    env,
    fixture,
    sleep,
    answer: (handler: (path: string, body: unknown) => Promise<{ status: number; body: unknown }>) =>
      transport.on("/control", (path, request) => handler(path, (request as { body?: unknown } | undefined)?.body), "POST"),
    devices: (body: unknown) => void (deviceList = body),
  };
  if (await readonlyScene(scene, ro)) return;
  // G13: the composer's own scenes (src/composer/scenes.ts) script the whole state themselves.
  if (await composerScene(scene, { key: KEY, store, transport, env, fixture, showSends, entry, sleep })) return;
  // G20: the plan and task scenes.
  if (await planScene(scene, { key: KEY, transport, fixture, sleep })) return;
  if (await tasksScene(scene, { key: KEY, transport, fixture, sleep })) return;
  // G35: the settings chip and sheet's scenes.
  if (await settingsScene(scene, { key: KEY, store, transport, env, fixture, showSends, entry, sleep })) return;
  switch (scene) {
    case "loading":
      break;
    case "empty": {
      const body = base.snapshots[base.snapshots.length - 1]?.body as Snapshot;
      transport.frames(
        { v: 2, type: "session.snapshot", session: KEY, ts: 1, data: { ...body, messages: [], state: "idle", open_turn: null, plan: null, tasks: [], checkpoints: [], changes: null, usage: null } } as Frame,
        { v: 2, type: "session.state", session: KEY, seq: 0, ts: 1, data: { state: "idle", live: [], pending: [], head: body.head, epoch: body.epoch } } as Frame,
      );
      break;
    }
    case "streaming": {
      const streaming = fixture("streaming").connections[0]?.frames ?? [];
      const third = streaming.findIndex((frame) => frame.type === "message.delta" && frame.data.offset === 6);
      transport.frames(...streaming.slice(0, third + 1));
      break;
    }
    case "stopped-tool": {
      // A turn that was interrupted with a call still running: the step shows as stopped, not spinning.
      const more = (type: string, seq: number, data: unknown): Frame => ({ v: 2, type, session: KEY, seq, ts: 1760000020 + seq, turn_id: "t3", data }) as unknown as Frame;
      transport.frames(
        ...all,
        more("turn.started", 40, {}),
        more("message.completed", 41, { id: "u3", kind: "user", text: "Run the whole suite" }),
        more("tool.started", 42, { call_id: "c-stuck", name: "Bash", summary: "npm run test:all", input: { command: "npm run test:all" } }),
        more("turn.ended", 43, { status: "interrupted" }),
      );
      break;
    }
    case "gone":
      transport.end({ kind: "http", status: 404 });
      break;
    case "changes":
    case "changes-diff":
    case "restore-confirm":
      transport.frames(...all, ...changedTurn(CHANGED));
      break;
    case "restore-kept":
    case "restore-done":
      transport.frames(...all, ...changedTurn([...CHANGED, APPEARED]));
      transport.on("/restore", (_path, request) => {
        const commandId = ((request as JsonRequest).body as { command_id: string }).command_id;
        setTimeout(() => transport.frames(...restored(commandId, "Restored 3 files. Kept .env: the checkpoint did not look there, so the restore cannot be sure the agent made it.")), 50);
        return { status: 200, body: { ok: true, receipt: "accepted", command_id: commandId } };
      }, "POST");
      break;
    case "restore-refused":
      transport.frames(...all, ...changedTurn(CHANGED));
      transport.on(
        "/restore",
        () => ({
          status: 409,
          body: { ok: false, error: { code: "restore_refused", message: "Nothing was restored: 1 file changed outside the agent's turns: src/app.py." } },
        }),
        "POST",
      );
      break;
    case "restore-nothing":
      transport.frames(...all, ...changedTurn([APPEARED]));
      break;
    case "checkpoint-skipped":
      transport.frames(...all, ...changedTurn(CHANGED, { checkpoint_id: "cp-9", skipped: true, note: "No checkpoint: this folder has more than 50,000 files." }));
      break;
    case "hub-down":
      // A session that loaded, and then three attempts to get any answer failed.
      transport.frames(...all);
      for (let attempt = 0; attempt < 3; attempt++) {
        transport.end({ kind: "error", message: "Failed to fetch" });
        frozen.fire();
      }
      break;
    default:
      if (!scene.startsWith("sends")) transport.frames(...all);
  }
  if (scene.startsWith("sends")) {
    // The sends sit on an empty session, so every one of them is in the picture.
    const body = base.snapshots[base.snapshots.length - 1]?.body as Snapshot;
    transport.frames(
      { v: 2, type: "session.snapshot", session: KEY, ts: 1, data: { ...body, messages: [], state: "idle", open_turn: null, plan: null, tasks: [], checkpoints: [], changes: null, usage: null } } as Frame,
      { v: 2, type: "session.state", session: KEY, seq: 0, ts: 1, data: { state: "idle", live: [], pending: [], head: body.head, epoch: body.epoch } } as Frame,
    );
  }
  if (scene === "offline" || scene === "sends-offline") env.set(false);
  if (scene === "reconnecting") transport.end({ kind: "closed" });
  if (scene.startsWith("sends")) {
    await sleep(30);
    const now = Date.now();
    if (scene === "sends-loading") {
      showSends([entry({ commandId: "w-a", text: "Run the tests again", status: "failed", error: "Not sent." })], { loading: true });
    } else if (scene === "sends-storage-down") {
      showSends([entry({ commandId: "w-a", text: "Fix the failing test in src/app.py", status: "waiting", attempts: 0 })], { storageDown: true, persistent: false, note: "IndexedDB failed (connection lost). Sends saved before are not sent until it answers again, and new ones are kept in memory and will not survive a reload until then" });
    } else {
      showSends(
        [
          entry({ commandId: "w-1", text: "Fix the failing test in src/app.py", status: "waiting", attempts: 0, createdAt: now - 5000 }),
          entry({ commandId: "w-2", text: "Then run the linter", status: "waiting", attempts: 1, createdAt: now - 4000 }),
          entry({ commandId: "w-3", text: "And update the changelog", status: "sent", path: "keeper", receipt: "queued", createdAt: now - 3000 }),
          entry({ commandId: "w-4", text: "Delete the build folder", status: "failed", error: "the session cannot take a message now", createdAt: now - 2000 }),
          entry({ commandId: "w-5", text: "Push the branch", status: "failed", ambiguous: true, error: MAYBE_SENT, createdAt: now - 1500 }),
          entry({ commandId: "w-7", text: "Merge it when the checks pass", status: "waiting", attempts: 1, ambiguous: true, keeperOnlyAt: 1, createdAt: now - 1200 }),
          entry({ commandId: "w-6", text: "Open the pull request", status: "unconfirmed", error: "The hub took this message, but its result was not seen on this device. Check the session before sending it again.", createdAt: now - 1000 }),
        ],
        { inFlight: "w-2" },
      );
    }
  }
}

/**
 * `?click=Worked for|Edit src` presses, in order, the first button whose text starts with each part, `gap` ms apart
 * (120 by default; a confirm that settles for 500 ms needs more).
 */
async function clicks(): Promise<void> {
  const gap = Number(params.get("gap") ?? "120");
  for (const label of (params.get("click") ?? "").split("|").filter(Boolean)) {
    await sleep(gap);
    const found = Array.from(document.querySelectorAll("button")).find((b) => (b.textContent ?? "").trim().startsWith(label));
    found?.click();
  }
  if (params.has("gap")) await sleep(gap);
}

Object.assign(window, { __scene: { store, transport, env, fixture, showSends, entry, timers: frozen } });

createRoot(document.getElementById("root") as HTMLElement).render(
  <StrictMode>
    {scene.startsWith("caption-") ? (
      <DeviceDirectoryProvider directory={directory}>
        <SessionView sessionKey={KEY} store={store} />
      </DeviceDirectoryProvider>
    ) : (
      <SessionView sessionKey={KEY} store={store} />
    )}
  </StrictMode>,
);
// A scene that throws (it never reached the state it is for) says so, and the shoot stops on it: no picture of a wrong state.
void run()
  .then(clicks)
  .then(() => Object.assign(window, { __ready: true }))
  .then(showCheck)
  .catch((error: unknown) => Object.assign(window, { __failed: String(error) }));

/**
 * `&check=<name>` runs one of layout-checks.js's checks once the scene is ready and writes PASS or FAIL over the top of
 * the page: for a browser no script can drive (Safari in the iOS Simulator), whose screenshot is then the result.
 */
async function showCheck(): Promise<void> {
  const name = params.get("check");
  if (name === null) return;
  // A plain script (the Chrome and WebKit runners inject it as it is), run here the same way.
  const { default: source } = await import("./layout-checks.js?raw");
  new Function(source)();
  await sleep(500);
  const checks = (window as unknown as { __layout: Record<string, () => unknown> }).__layout;
  const result = (await checks[name]?.()) as { ok?: boolean } | undefined;
  const note = document.createElement("pre");
  note.dataset["layoutCheck"] = result?.ok === true ? "pass" : "fail";
  note.textContent = `${result?.ok === true ? "PASS" : "FAIL"} ${name} ${window.innerWidth}x${window.innerHeight}\n${JSON.stringify(result)}`;
  note.className = "fixed inset-x-0 top-0 z-50 m-0 bg-card p-1 text-xs whitespace-pre-wrap text-primary";
  document.body.append(note);
}
