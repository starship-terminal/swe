// The session view over a scripted hub with a device directory: for the caption tests. Tests only.
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeAll } from "vitest";

import { createSessionStore, type Frame, type SessionStore } from "../core";
import { MemoryStorage } from "../core/outbox-storage";
import { drain, FakeEnvironment, FakeTimers, FakeTransport, loadFixture } from "../core/test-support";
import { SessionView } from "../session/SessionView";
import { DeviceDirectory, DeviceDirectoryProvider, type DeviceDirectoryOptions } from "./directory";

type DeviceDirectoryOptionsTimers = NonNullable<DeviceDirectoryOptions["timers"]>;

declare global {
  var IS_REACT_ACT_ENVIRONMENT: boolean | undefined;
}
beforeAll(() => {
  globalThis.IS_REACT_ACT_ENVIRONMENT = true;
});

export const KEY = "claude:session-1";
const roots: Root[] = [];
const hosts: HTMLElement[] = [];
const stores: SessionStore[] = [];
afterEach(() => {
  act(() => {
    for (const root of roots.splice(0)) root.unmount();
  });
  for (const store of stores.splice(0)) store.getState().stop();
  for (const host of hosts.splice(0)) host.remove();
});

export type Read = () => Promise<{ status: number; body: unknown }>;

/** A session view under a directory that reads `read`. `provider: false` mounts it with no directory at all. */
export function mountView(read: Read | null, over: { now?: () => number; provider?: boolean; timers?: DeviceDirectoryOptionsTimers } = {}) {
  const timers = new FakeTimers();
  const transport = new FakeTransport();
  const environment = new FakeEnvironment();
  let ids = 0;
  const store = createSessionStore({ sessionKey: KEY, transport, timers, random: () => 0, environment, openStorage: async () => new MemoryStorage(""), newId: () => `id${++ids}` });
  stores.push(store);
  const reads: number[] = [];
  const directory = new DeviceDirectory({
    read: () => {
      reads.push(1);
      return (read ?? (async () => ({ status: 404, body: undefined })))();
    },
    ...(over.now === undefined ? {} : { now: over.now }),
    ...(over.timers === undefined ? {} : { timers: over.timers }),
  });
  const host = document.createElement("div");
  document.body.append(host);
  hosts.push(host);
  const root = createRoot(host);
  roots.push(root);
  const view = <SessionView now={() => timers.now()} sessionKey={KEY} store={store} />;
  act(() => {
    root.render(over.provider === false ? view : <DeviceDirectoryProvider directory={directory}>{view}</DeviceDirectoryProvider>);
    store.getState().start();
  });
  return { store, transport, el: host, directory, reads, unmount: () => act(() => root.unmount()) };
}

export async function settle(work: () => unknown = () => {}): Promise<void> {
  await act(async () => {
    await work();
    await drain();
  });
}

export const frame = (type: string, seq: number | undefined, data: unknown, extra: object = {}): Frame =>
  ({ v: 2, type, session: KEY, ...(seq === undefined ? {} : { seq }), ts: 1760000200, data, ...extra }) as unknown as Frame;

/** The approval recording up to and including the answer to the first request (`by: "device-1"`), with `by` replaced. */
export function approvalAnsweredBy(by: string | undefined): Frame[] {
  const frames = (loadFixture("approval").connections[0]?.frames ?? []).slice(0, 5) as Frame[];
  return frames.map((f) => {
    if (f.type !== "approval.resolved") return f;
    const data = { ...(f.data as Record<string, unknown>) };
    if (by === undefined) delete data["by"];
    else data["by"] = by;
    return { ...f, data } as Frame;
  });
}

/** The default recording, then one more user message sent by `by`. */
export function messageFrom(by: string | undefined): Frame[] {
  // The recording's own messages were sent by a device too: this one names only the new message's.
  const base = ((loadFixture("default").connections[0]?.frames ?? []) as Frame[]).map((f) => {
    const data = f.data as Record<string, unknown> | undefined;
    if (data === undefined || !("by" in data)) return f;
    const { by: _by, ...rest } = data;
    return { ...f, data: rest } as Frame;
  });
  const head = base.reduce((top, f) => Math.max(top, (f as { seq?: number }).seq ?? 0), 0);
  const data: Record<string, unknown> = { id: "um-9", kind: "user", text: "A message from another device" };
  if (by !== undefined) data["by"] = by;
  return [...base, frame("turn.started", head + 1, {}, { turn_id: "t9" }), frame("message.completed", head + 2, data, { turn_id: "t9" })];
}

export const devices = (...rows: Record<string, unknown>[]) => async () => ({ status: 200, body: { devices: rows, requests: [], signins: [] } });
