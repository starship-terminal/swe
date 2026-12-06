// The device list, loaded from the hub and shared by every caption of a view.
import { createContext, createElement, useContext, useEffect, useMemo, useSyncExternalStore, type ReactNode } from "react";

import { fetchTransport } from "../core";
import { authHeaders } from "../session/credential";
import { parseDevices, whoIs, type DeviceList, type Who } from "./names";

/** A name the list lacks is looked up again at most this often: a device paired a moment ago has one. */
export const REFRESH_MS = 60_000;

export interface DeviceDirectoryOptions {
  /** Reads the hub's `GET /v1/devices` answer; rejects when no answer came. */
  read(): Promise<{ status: number; body: unknown }>;
  now?: () => number;
}

/** The list, and the one request that fills it. Safe to call `load` and `missed` as often as a view likes. */
export class DeviceDirectory {
  private list: DeviceList | null = null;
  private listeners = new Set<() => void>();
  private busy = false;
  private at = Number.NEGATIVE_INFINITY;

  constructor(private readonly options: DeviceDirectoryOptions) {}

  private now(): number {
    return this.options.now?.() ?? Date.now();
  }

  /** The current list: the same object until a load changes it. */
  readonly snapshot = (): DeviceList | null => this.list;

  readonly subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  /** Ask the hub, unless an answer is already on its way or came less than `REFRESH_MS` ago. */
  async load(): Promise<void> {
    if (this.busy || this.now() - this.at < REFRESH_MS) return;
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
    }
  }

  /** An event named `by`: read the list if it has not been read, or lacks that id (it may be a device paired since). Rate limited. */
  want(by: string): void {
    if (this.list === null || !this.list.has(by)) void this.load();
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
  return createElement(Context.Provider, { value: own }, children);
}

const NONE = () => null;
const NOBODY = () => () => {};

/** Who `by` names, as the directory says; `unknown` outside a provider. */
export function useWho(by: string | undefined): Who {
  const directory = useContext(Context);
  const list = useSyncExternalStore(directory?.subscribe ?? NOBODY, directory?.snapshot ?? NONE, NONE);
  const who = whoIs(directory === null ? null : list, by);
  useEffect(() => {
    if (by !== undefined && by !== "") directory?.want(by);
  }, [by, directory, list]);
  return who;
}

/** The name of the other device `by` names, or null when there is nothing to say (this device, none, or not known yet). */
export function useOtherDevice(by: string | undefined): string | null {
  const who = useWho(by);
  return who.kind === "other" ? who.name : null;
}
