// The device list, loaded from the hub and shared by every caption of a view.
import { createContext, createElement, useContext, useEffect, useMemo, useSyncExternalStore, type ReactNode } from "react";

import { fetchTransport } from "../core";
import { authHeaders } from "../session/credential";
import { parseDevices, whoIs, type DeviceList, type Who } from "./names";

/** A name the list lacks is looked up again at most this often: a device paired a moment ago has one. */
export const REFRESH_MS = 60_000;
/** How many times a missing device is looked for again, a minute apart, before the view stops asking for it. */
export const RETRIES = 3;
/** The most devices looked for at once. */
const WANTED_MAX = 50;

export interface DeviceDirectoryOptions {
  /** Reads the hub's `GET /v1/devices` answer; rejects when no answer came. */
  read(): Promise<{ status: number; body: unknown }>;
  now?: () => number;
  /** Timers for the look-ups put off by the rate limit; the page's own by default. */
  timers?: { set(callback: () => void, ms: number): unknown; clear(handle: unknown): void };
}

/**
 * The list, and the one request that fills it. A device an event names that the list lacks is looked for again:
 * at once when the last read is old enough, else when it will be (a minute after it), and a few times more if
 * it is still missing (a read that failed, or a device paired a moment ago).
 */
export class DeviceDirectory {
  private list: DeviceList | null = null;
  private listeners = new Set<() => void>();
  private busy = false;
  private at = Number.NEGATIVE_INFINITY;
  private wanted = new Set<string>();
  private gaveUp = new Set<string>();
  private retries = 0;
  private later: unknown = null;
  private closed = false;

  constructor(private readonly options: DeviceDirectoryOptions) {}

  private now(): number {
    return this.options.now?.() ?? Date.now();
  }

  private after(ms: number): void {
    if (this.closed) return;
    const set = this.options.timers?.set ?? ((callback: () => void, delay: number) => globalThis.setTimeout(callback, delay));
    this.later = set(() => {
      this.later = null;
      void this.load();
    }, ms);
  }

  /** The current list: the same object until a load changes it. */
  readonly snapshot = (): DeviceList | null => this.list;

  readonly subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  /** Ask the hub, unless an answer is already on its way or came less than `REFRESH_MS` ago. */
  async load(): Promise<void> {
    if (this.closed || this.busy || this.now() - this.at < REFRESH_MS) return;
    this.busy = true;
    this.at = this.now();
    try {
      const answer = await this.options.read();
      const parsed = answer.status >= 200 && answer.status < 300 ? parseDevices(answer.body) : null;
      // A list that could not be read leaves the last good one: names do not vanish with a failed refresh.
      if (parsed !== null) {
        this.list = parsed;
        for (const listener of this.listeners) listener();
      }
    } catch {
      // No answer: captions stay as they were.
    } finally {
      this.busy = false;
      this.settleWanted();
    }
  }

  /** The view that used this directory is gone (or back, under a strict-mode remount): no look-up is put off or made while closed. */
  close(): void {
    this.closed = true;
    if (this.later !== null) {
      const clear = this.options.timers?.clear ?? ((handle: unknown) => globalThis.clearTimeout(handle as number));
      clear(this.later);
      this.later = null;
    }
  }

  open(): void {
    this.closed = false;
    // A look-up close() put off is still wanted: a strict-mode remount closes and opens at once.
    if (this.wanted.size > 0 && this.later === null && !this.busy) this.pursue();
  }

  /** After a read: forget the devices it found, and look again in a minute for the rest, a few times. */
  private settleWanted(): void {
    for (const id of this.wanted) if (this.list?.has(id) === true) this.wanted.delete(id);
    if (this.wanted.size === 0 || this.later !== null) return;
    if (this.retries >= RETRIES) {
      for (const id of this.wanted) this.gaveUp.add(id);
      this.wanted.clear();
      return;
    }
    this.retries++;
    this.after(REFRESH_MS);
  }

  /** An event named `by`: read the list if it has not been read, or lacks that id (it may be a device paired since). */
  want(by: string): void {
    if (this.list?.has(by) === true || this.wanted.has(by) || this.gaveUp.has(by)) return;
    if (this.wanted.size < WANTED_MAX) this.wanted.add(by);
    this.retries = 0;
    this.pursue();
  }

  /** Read the list now if the minute since the last read is up, else when it will be. */
  private pursue(): void {
    if (this.closed || this.busy || this.later !== null) return;
    const wait = this.at + REFRESH_MS - this.now();
    if (wait <= 0) void this.load();
    else this.after(wait);
  }
}

const Context = createContext<DeviceDirectory | null>(null);

/** The directory over the hub, for the page. */
export function hubDirectory(): DeviceDirectory {
  const transport = fetchTransport({ baseUrl: "", headers: authHeaders });
  return new DeviceDirectory({ read: () => transport.json("/v1/devices") });
}

/** Gives every caption under it one directory. Nothing is asked of the hub until an event names a device. */
export function DeviceDirectoryProvider({ directory, children }: { directory?: DeviceDirectory | undefined; children: ReactNode }) {
  const own = useMemo(() => directory ?? hubDirectory(), [directory]);
  // Closing it when the view goes stops the look-ups it had put off, and a read still out schedules none.
  useEffect(() => {
    own.open();
    return () => own.close();
  }, [own]);
  return createElement(Context.Provider, { value: own }, children);
}

const NONE = () => null;
const NOBODY = () => () => {};

/** Who `by` names, as the directory says; `unknown` outside a provider. */
export function useWho(by: string | undefined): Who {
  const directory = useContext(Context);
  const list = useSyncExternalStore(directory?.subscribe ?? NOBODY, directory?.snapshot ?? NONE, NONE);
  const who = whoIs(directory === null ? null : list, by);
  const asks = who.kind === "other" || who.kind === "unknown";
  useEffect(() => {
    if (asks && by !== undefined && by !== "") directory?.want(by);
  }, [asks, by, directory, list]);
  return who;
}

/** How a caption names who did it. */
export interface DeviceWords {
  /** After a verb: "Allowed" + " on iPhone". */
  on: string;
  /** After "Sent": "Sent" + " from iPhone". */
  from: string;
}

/**
 * The words naming the other device `by` names (or the notification it came from), or null when there is nothing to
 * say: this device, no device, or the list has not said yet.
 */
export function useDeviceWords(by: string | undefined): DeviceWords | null {
  const who = useWho(by);
  if (who.kind === "notification") return { on: "from a notification", from: "from a notification" };
  return who.kind === "other" ? { on: `on ${who.name}`, from: `from ${who.name}` } : null;
}
