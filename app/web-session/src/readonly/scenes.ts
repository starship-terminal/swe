// G21's scenes for the screens page (src/session/screens): the read-only bar for each cause, each state of a
// press of Continue in SWE, a session that went live, and the device captions. Dev only; the build never
// imports it (the screens page reaches it).
import type { Frame, SessionStore, Snapshot } from "../core";

interface Recording {
  connections: { frames: Frame[] }[];
  snapshots: { body: Snapshot }[];
}

export interface ReadOnlySceneContext {
  key: string;
  store: SessionStore;
  transport: { frames(...frames: Frame[]): void; end(end: { kind: "closed" }): void };
  env: { set(online: boolean): void };
  fixture(name: string): Recording;
  /** What the hub answers to a JSON request, from now on. */
  answer(handler: (path: string, body: unknown) => Promise<{ status: number; body: unknown }>): void;
  /** The device list the hub answers `GET /v1/devices` with. */
  devices(body: unknown): void;
  sleep(ms: number): Promise<void>;
}

const row = (c: ReadOnlySceneContext, over: Record<string, unknown>): Record<string, unknown> => {
  const base = { ...(c.fixture("default").snapshots[0]?.body.row as Record<string, unknown>) };
  delete base["mode"];
  delete base["control"];
  return { ...base, key: c.key, ownership: "observed", attachable: true, continue_via: "keeper", ...over };
};

/** The default recording with this row, as a session the view has just loaded. */
function showing(c: ReadOnlySceneContext, rowNow: Record<string, unknown>): Frame[] {
  return (c.fixture("default").connections[0]?.frames ?? []).map((f) => (f.type === "session.snapshot" ? ({ ...f, data: { ...(f.data as object), row: rowNow } } as Frame) : f));
}

/** Press Continue in SWE once the bar has settled (its button stays off for a moment after it shows). */
async function pressContinue(c: ReadOnlySceneContext): Promise<void> {
  for (let i = 0; i < 100; i++) {
    const button = document.querySelector<HTMLButtonElement>("[data-continue]");
    if (button !== null && button.getAttribute("aria-disabled") !== "true") {
      button.click();
      await c.sleep(80);
      return;
    }
    await c.sleep(50);
  }
  throw new Error("Continue in SWE never became pressable");
}

const frame = (key: string, type: string, seq: number, data: unknown, turn = "t1"): Frame => ({ v: 2, type, session: key, seq, ts: 1760000100 + seq, turn_id: turn, data }) as unknown as Frame;
const rowFrame = (key: string, data: unknown): Frame => ({ v: 2, type: "session.row", session: key, ts: 1760000300, data: { row: data } }) as unknown as Frame;

const IN_USE = "claude still has this session open in a terminal (pid 4242); quit it there, then continue here";
const PARKED = "resumed in a terminal while it was parked; it is read-only here until that run ends";

const DEVICES = {
  devices: [
    { id: "device-1", name: "Kai's iPhone", this_device: false },
    { id: "device-2", name: "Mac", this_device: true },
  ],
  requests: [],
  signins: [],
};

/** Returns true when `scene` is one of G21's (and has been scripted). */
export async function readonlyScene(scene: string, c: ReadOnlySceneContext): Promise<boolean> {
  const done = await script(scene, c);
  // A bar's button stays off for a moment after it shows: a picture of a bar is taken once it can be pressed.
  if (done && scene.startsWith("readonly-") && !["readonly-pending", "readonly-refused", "readonly-asked", "readonly-continued"].includes(scene)) await c.sleep(650);
  return done;
}

async function script(scene: string, c: ReadOnlySceneContext): Promise<boolean> {
  switch (scene) {
    case "readonly-terminal":
      c.transport.frames(...showing(c, row(c, {})));
      return true;
    case "readonly-tmux":
      c.transport.frames(...showing(c, row(c, { kept: true, tmux: "swe-ab12cd" })));
      return true;
    case "readonly-machine":
      c.transport.frames(...showing(c, row(c, { remote: true, machine_id: "studio" })));
      return true;
    case "readonly-hub-reason":
      c.transport.frames(...showing(c, row(c, { control: "read_only", control_reason: PARKED })));
      return true;
    case "readonly-no-keeper":
      c.transport.frames(...showing(c, row(c, { continue_via: "attach", continue_reason: "gemini has no structured session protocol SWE can drive; its sessions are read-only" })));
      return true;
    case "readonly-no-resume":
      c.transport.frames(...showing(c, row(c, { attachable: false })));
      return true;
    case "readonly-offline":
      c.transport.frames(...showing(c, row(c, {})));
      await c.sleep(100);
      c.env.set(false);
      return true;
    case "readonly-pending":
      c.answer(() => new Promise<never>(() => {}));
      c.transport.frames(...showing(c, row(c, {})));
      await pressContinue(c);
      return true;
    case "readonly-refused":
      c.answer(async () => ({ status: 409, body: { error: { code: "session_in_use", message: IN_USE } } }));
      c.transport.frames(...showing(c, row(c, {})));
      await pressContinue(c);
      // "Try again" settles before it can be pressed: the picture is taken once it can.
      await c.sleep(650);
      return true;
    case "readonly-asked":
      c.answer(async () => ({ status: 202, body: { ok: true, queued: true } }));
      c.transport.frames(...showing(c, row(c, { remote: true, machine_id: "studio" })));
      await pressContinue(c);
      return true;
    case "readonly-continued": {
      c.answer(async () => ({ status: 200, body: { ok: true, note: "continued in SWE" } }));
      c.transport.frames(...showing(c, row(c, {})));
      await pressContinue(c);
      const head = c.fixture("default").snapshots[0]?.body.head ?? 0;
      const attached = row(c, { ownership: "attached", mode: "keeper", control: "full" });
      c.transport.frames(
        rowFrame(c.key, attached),
        frame(c.key, "turn.started", head + 1, {}, "t-continued"),
        frame(c.key, "message.completed", head + 2, { id: "um-continued", kind: "user", text: "Carry on from where the terminal stopped" }, "t-continued"),
        frame(c.key, "message.completed", head + 3, { id: "am-continued", kind: "assistant", text: "Continuing in SWE. The earlier turns are above." }, "t-continued"),
        frame(c.key, "turn.ended", head + 4, { status: "completed", duration_s: 3 }, "t-continued"),
      );
      await c.sleep(200);
      return true;
    }
    case "caption-approval": {
      c.devices(DEVICES);
      const frames = (c.fixture("approval").connections[0]?.frames ?? []).slice(0, 5);
      c.transport.frames(...frames);
      await c.sleep(150);
      return true;
    }
    case "caption-message": {
      c.devices(DEVICES);
      const head = c.fixture("default").snapshots[0]?.body.head ?? 0;
      const base = (c.fixture("default").connections[0]?.frames ?? []).map((f) => {
        const data = f.data as Record<string, unknown> | undefined;
        if (data === undefined || !("by" in data)) return f;
        const { by: _by, ...rest } = data;
        return { ...f, data: rest } as Frame;
      });
      c.transport.frames(
        ...base,
        frame(c.key, "turn.started", head + 1, {}, "t-phone"),
        frame(c.key, "message.completed", head + 2, { id: "um-phone", kind: "user", text: "Also run the linter when you are done", by: "device-1" }, "t-phone"),
      );
      await c.sleep(150);
      return true;
    }
    default:
      return false;
  }
}
