// G21: the store's continueInSwe (`control {op: "attach"}`), over a scripted transport.
import { describe, expect, it } from "vitest";

import { gateConnected } from "./gate";
import { MemoryStorage } from "./outbox-storage";
import { emptySession } from "./state";
import { createSessionStore } from "./store";
import { drain, FakeEnvironment, FakeTimers, FakeTransport, snapshotFrame } from "./test-support";
import type { Frame, Snapshot } from "./types";

const T = "claude:s1";
const snap = (row: Record<string, unknown>): Snapshot =>
  ({ session: T, epoch: 0, head: 1, boot_id: "b1", row: { key: T, ...row }, state: "idle", caps: null, open_turn: null, pending: [], queue: [], live: [], plan: null, tasks: [], checkpoints: [], changes: null, usage: null, messages: [], has_more: false, next_before: null }) as Snapshot;
const caughtUp = { v: 2, type: "session.state", session: T, seq: 0, ts: 1, data: { state: "idle", live: [], pending: [], head: 1, epoch: 0 } } as unknown as Frame;

async function setup(row: Record<string, unknown> = { ownership: "observed", attachable: true }) {
  const transport = new FakeTransport();
  const timers = new FakeTimers();
  let ids = 0;
  const store = createSessionStore({ sessionKey: T, transport, timers, random: () => 0, environment: new FakeEnvironment(), openStorage: async () => new MemoryStorage(""), newId: () => `id${++ids}` });
  store.getState().start();
  transport.last.send(snapshotFrame(snap(row)), caughtUp);
  await drain();
  return { store, transport };
}

describe("continueInSwe", () => {
  it("posts one attach with a fresh command id, on a read-only session, and says the hub took it", async () => {
    const { store, transport } = await setup();
    transport.on("/control", () => ({ status: 200, body: { ok: true, note: "continued in SWE" } }), "POST");
    const answer = await store.getState().continueInSwe();
    expect(answer).toEqual({ ok: true, commandId: "id1", queued: false, note: "continued in SWE" });
    expect(transport.posts("/control")).toEqual([{ op: "attach", mode: "auto", keeper_only: true, command_id: "id1" }]);
    expect(transport.calls.find((c) => c.path.endsWith("/control"))?.path).toBe("/v1/sessions/claude%3As1/control");
  });

  it("says a 202 was passed on to another machine", async () => {
    const { store, transport } = await setup();
    transport.on("/control", () => ({ status: 202, body: { ok: true, queued: true } }), "POST");
    expect(await store.getState().continueInSwe()).toMatchObject({ ok: true, queued: true, note: "" });
  });

  it("gives the hub's refusal with its code and message as sent", async () => {
    const { store, transport } = await setup();
    transport.on("/control", () => ({ status: 409, body: { error: { code: "not_idle", message: "session is mid-turn; try again when it is idle" } } }), "POST");
    expect(await store.getState().continueInSwe()).toEqual({ ok: false, reason: "refused", status: 409, code: "not_idle", message: "session is mid-turn; try again when it is idle" });
  });

  it("says what the status was when the hub gave no words, on a refusal", async () => {
    const { store, transport } = await setup();
    transport.on("/control", () => ({ status: 418, body: undefined }), "POST");
    expect(await store.getState().continueInSwe()).toEqual({ ok: false, reason: "refused", status: 418, code: "", message: "The hub answered 418" });
  });

  it("does not call a server error a refusal: the session may have been continued, and the hub's words are kept", async () => {
    for (const [status, body, message] of [
      [502, undefined, "The hub answered 502"],
      [503, { error: { code: "keeper_failed", message: "the keeper did not answer" } }, "the keeper did not answer"],
      [408, undefined, "The hub answered 408"],
      [500, {}, "The hub answered 500"],
    ] as const) {
      const { store, transport } = await setup();
      transport.on("/control", () => ({ status, body }), "POST");
      expect(await store.getState().continueInSwe()).toEqual({ ok: false, reason: "network", message });
    }
  });

  it("says this device is not signed in on 401 and 403", async () => {
    for (const status of [401, 403]) {
      const { store, transport } = await setup();
      transport.on("/control", () => ({ status, body: {} }), "POST");
      expect(await store.getState().continueInSwe()).toMatchObject({ ok: false, reason: "unauthorized" });
    }
  });

  it("says the network failed when no answer came", async () => {
    const { store, transport } = await setup();
    transport.down = true;
    expect(await store.getState().continueInSwe()).toMatchObject({ ok: false, reason: "network", message: "network down" });
  });

  it("posts nothing while the connection is not live, or has not caught up, and says why", async () => {
    const { store, transport } = await setup();
    transport.last.end({ kind: "closed" });
    await drain();
    expect(store.getState().connection.state).toBe("reconnecting");
    expect(await store.getState().continueInSwe()).toMatchObject({ ok: false, reason: "not_live" });
    expect(transport.posts("/control")).toHaveLength(0);
  });

  it("gateConnected ignores the row's read-only state, and refuses what the gate refuses without a row", () => {
    const live = { state: "live", attempt: 0, since: 0, retryAt: null, detail: "" } as const;
    const session = { ...emptySession(), caughtUp: true, row: { key: T, control: "read_only" } };
    expect(gateConnected(live, session)).toBeNull();
    expect(gateConnected(live, { ...session, caughtUp: false })).toMatchObject({ reason: "catching_up" });
    expect(gateConnected({ ...live, state: "offline" }, session)).toMatchObject({ reason: "not_live" });
  });
});
