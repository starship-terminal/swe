// The plan scenes for the screens page (src/session/screens), G20: a plan card mid-way, a plan approval waiting in
// the dock, and one approved. Dev only; the build never imports it.
import type { Frame, Snapshot } from "../../core";

export interface FeatureSceneContext {
  key: string;
  transport: { frames(...frames: Frame[]): void };
  fixture(name: string): { snapshots: { body: Snapshot }[] };
  sleep(ms: number): Promise<void>;
}

/** Seconds, near now: an elapsed time on screen reads as a person would see it. */
export const nowS = (): number => Math.floor(Date.now() / 1000);

/** A frame of the scene's session. */
export function sceneFrame(key: string, type: string, seq: number, data: unknown, turn: string | null = "t1", ts = nowS() - 60 + seq): Frame {
  return { v: 2, type, session: key, seq, ts, ...(turn === null ? {} : { turn_id: turn }), data } as unknown as Frame;
}

/** A loaded session with nothing in it yet, running turn `t1`, that the scene then fills. */
export function openSession(c: FeatureSceneContext, head = 100): Frame[] {
  const body = c.fixture("default").snapshots[0]?.body as Snapshot;
  return [
    { v: 2, type: "session.snapshot", session: c.key, ts: 1, data: { ...body, head, messages: [], state: "running", open_turn: "t1", plan: null, tasks: [], checkpoints: [], changes: null, usage: null } } as Frame,
    { v: 2, type: "session.state", session: c.key, seq: 0, ts: 1, data: { state: "running", live: [], pending: [], head, epoch: body.epoch } } as Frame,
  ];
}

const PLAN_TEXT = `# Plan: retry failed uploads

## Context
Uploads fail for good on the first network error. The client in \`src/upload/client.ts\` sends once and gives up.

## Changes
1. Wrap \`send()\` in a retry with backoff: 3 tries, 0.5 s then 2 s.
2. Retry only on network errors and 5xx answers, never on 4xx.
3. Add tests in \`tests/upload.test.ts\` for both cases.

## Check
Run \`pnpm test upload\`.`;

export async function planScene(scene: string, c: FeatureSceneContext): Promise<boolean> {
  const f = (type: string, seq: number, data: unknown, turn: string | null = "t1") => sceneFrame(c.key, type, seq, data, turn);
  const user = f("message.completed", 102, { id: "u1", kind: "user", text: "Uploads give up on the first network error. Make them retry." });
  const opening = [...openSession(c), f("turn.started", 101, { by: "web" }), user];
  const reading = [
    f("tool.started", 103, { call_id: "c1", name: "Read", summary: "Read src/upload/client.ts", input: { path: "src/upload/client.ts" } }),
    f("tool.completed", 104, { call_id: "c1", status: "ok", output: "export async function send(...)" }),
    f("tool.started", 105, { call_id: "c2", name: "Grep", summary: "Grep send\\( in src", input: { pattern: "send\\(" } }),
    f("tool.completed", 106, { call_id: "c2", status: "ok", output: "src/upload/client.ts:12" }),
  ];
  switch (scene) {
    case "plan-card": {
      c.transport.frames(
        ...opening,
        ...reading,
        f("plan.updated", 107, {
          text: "Retry uploads with backoff, only where a retry can help.",
          items: [
            { text: "Read the upload client", status: "completed" },
            { text: "Find every caller of `send()`", status: "completed" },
            { text: "Wrap `send()` in a retry with backoff: 3 tries, 0.5 s then 2 s", status: "in_progress" },
            { text: "Retry only on network errors and 5xx answers", status: "pending" },
            { text: "Add tests for both cases and run `pnpm test upload`", status: "pending" },
          ],
        }),
        f("tool.started", 108, { call_id: "c3", name: "Edit", summary: "Edit src/upload/client.ts", input: { path: "src/upload/client.ts" } }),
      );
      return true;
    }
    case "plan-approval":
    case "plan-approval-three":
    case "plan-approval-queued":
    case "plan-approval-queued-open":
    case "plan-approved": {
      const ask = f("approval.requested", 108, {
        request_id: "plan-1",
        kind: "plan",
        prompt: PLAN_TEXT,
        options:
          scene === "plan-approval-three"
            ? [
                { id: "allow", label: "Allow", kind: "allow" },
                { id: "always", label: "Approve and accept edits from now on", kind: "allow", standing: true },
                { id: "deny", label: "Deny", kind: "deny" },
              ]
            : [
                { id: "allow", label: "Allow", kind: "allow" },
                { id: "deny", label: "Deny", kind: "deny" },
              ],
      });
      c.transport.frames(...opening, ...reading, f("tool.started", 107, { call_id: "c4", name: "ExitPlanMode", summary: "ExitPlanMode" }), ask, f("session.state", 109, { state: "waiting" }, null));
      if (scene.startsWith("plan-approval-queued")) {
        // A message queued while the plan waits (the iPhone state of 2026-12-13): the tray and the dock share the room above the bar.
        c.transport.frames(f("queue.updated", 110, { items: [{ command_id: "q1", text: "Also log each retry at debug level, with the attempt number and the wait.", by: "device-1", mode: "queue" }] }, null));
        if (scene === "plan-approval-queued-open") {
          await c.sleep(60);
          document.querySelector<HTMLButtonElement>("[data-tray] button[aria-controls]")?.click();
          await c.sleep(300);
        }
      }
      // Past the dock's settle wait: the answers can be pressed.
      if (scene !== "plan-approved") await c.sleep(700);
      if (scene === "plan-approved") {
        c.transport.frames(
          f("approval.resolved", 110, { request_id: "plan-1", source: "user", decision: "allow", by: "web" }),
          f("session.state", 111, { state: "running" }, null),
          f("tool.completed", 112, { call_id: "c4", status: "ok", output: "The plan was approved." }),
          f("tool.started", 113, { call_id: "c5", name: "Edit", summary: "Edit src/upload/client.ts", input: { path: "src/upload/client.ts" } }),
        );
      }
      return true;
    }
    default:
      return false;
  }
}
