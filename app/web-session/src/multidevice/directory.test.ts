import { describe, expect, it } from "vitest";

import { DeviceDirectory, REFRESH_MS, RETRIES } from "./directory";

/** Timers that run only when asked, at the time they were set for. */
function clock() {
  let at = 1_000_000;
  const waiting: { id: number; at: number; callback: () => void }[] = [];
  let next = 1;
  return {
    now: () => at,
    timers: {
      set: (callback: () => void, ms: number) => {
        waiting.push({ id: next, at: at + ms, callback });
        return next++;
      },
      clear: (handle: unknown) => void waiting.splice(waiting.findIndex((w) => w.id === handle), 1),
    },
    waiting: () => waiting.length,
    /** Move time on, and run what came due. */
    advance(ms: number) {
      at += ms;
      for (const due of waiting.filter((w) => w.at <= at)) {
        waiting.splice(waiting.indexOf(due), 1);
        due.callback();
      }
    },
  };
}

function make(answers: (() => { status: number; body: unknown } | Promise<never>)[]) {
  const time = clock();
  let calls = 0;
  const directory = new DeviceDirectory({
    now: time.now,
    timers: time.timers,
    read: async () => {
      const next = answers[Math.min(calls, answers.length - 1)] as () => { status: number; body: unknown } | Promise<never>;
      calls++;
      return next();
    },
  });
  return { directory, calls: () => calls, advance: (ms: number) => time.advance(ms), waiting: time.waiting };
}

const list = (...ids: string[]) => ({ status: 200, body: { devices: ids.map((id) => ({ id, name: id.toUpperCase() })) } });

describe("DeviceDirectory", () => {
  it("asks nothing until asked, then reads the list once for any number of asks at once", async () => {
    const { directory, calls } = make([() => list("a")]);
    expect(calls()).toBe(0);
    await Promise.all([directory.load(), directory.load(), directory.load()]);
    expect(calls()).toBe(1);
    expect(directory.snapshot()?.get("a")?.name).toBe("A");
  });

  it("tells its listeners when a list arrives", async () => {
    const { directory } = make([() => list("a")]);
    let heard = 0;
    directory.subscribe(() => heard++);
    await directory.load();
    expect(heard).toBe(1);
  });

  it("reads again for an id it lacks, but not more than once in REFRESH_MS", async () => {
    const { directory, calls, advance } = make([() => list("a"), () => list("a", "b")]);
    await directory.load();
    directory.want("b");
    await directory.load();
    expect(calls()).toBe(1);
    advance(REFRESH_MS + 1);
    directory.want("b");
    await directory.load();
    expect(calls()).toBe(2);
    expect(directory.snapshot()?.get("b")?.name).toBe("B");
    directory.want("b");
    expect(calls()).toBe(2);
  });

  it("does not start a second read while one is still out, even after the refresh time", async () => {
    let finish: (value: { status: number; body: unknown }) => void = () => {};
    let calls = 0;
    const time = clock();
    const directory = new DeviceDirectory({
      now: time.now,
      timers: time.timers,
      read: () => {
        calls++;
        return new Promise((resolve) => (finish = resolve));
      },
    });
    const first = directory.load();
    time.advance(REFRESH_MS * 3);
    await directory.load();
    expect(calls).toBe(1);
    finish(list("a"));
    await first;
    expect(directory.snapshot()?.has("a")).toBe(true);
  });

  it("does not read again for an id it has", async () => {
    const { directory, calls, advance } = make([() => list("a")]);
    await directory.load();
    advance(REFRESH_MS * 10);
    directory.want("a");
    expect(calls()).toBe(1);
  });

  it("keeps the last good list when a refresh fails, and the first read's failure leaves it unknown", async () => {
    const { directory, advance } = make([() => ({ status: 500, body: {} }), () => list("a"), () => ({ status: 200, body: "nope" }), () => Promise.reject(new Error("down"))]);
    await directory.load();
    expect(directory.snapshot()).toBeNull();
    advance(REFRESH_MS + 1);
    await directory.load();
    expect(directory.snapshot()?.has("a")).toBe(true);
    advance(REFRESH_MS + 1);
    await directory.load();
    expect(directory.snapshot()?.has("a")).toBe(true);
    advance(REFRESH_MS + 1);
    await directory.load();
    expect(directory.snapshot()?.has("a")).toBe(true);
  });

  it("does not hammer the hub when the first read failed", async () => {
    const { directory, calls } = make([() => ({ status: 500, body: {} })]);
    await directory.load();
    directory.want("a");
    directory.want("a");
    await directory.load();
    expect(calls()).toBe(1);
  });

  it("looks again for a device it lacks once the minute is up, with nothing else asking", async () => {
    const { directory, calls, advance, waiting } = make([() => list("a"), () => list("a", "b")]);
    await directory.load();
    directory.want("b");
    expect(calls()).toBe(1);
    expect(waiting()).toBe(1);
    advance(REFRESH_MS - 1);
    expect(calls()).toBe(1);
    advance(1);
    await Promise.resolve();
    await Promise.resolve();
    expect(calls()).toBe(2);
    expect(directory.snapshot()?.get("b")?.name).toBe("B");
    expect(waiting()).toBe(0);
  });

  it("looks again after a first read that failed", async () => {
    const { directory, calls, advance } = make([() => ({ status: 500, body: {} }), () => list("a")]);
    directory.want("a");
    await Promise.resolve();
    await Promise.resolve();
    expect(calls()).toBe(1);
    expect(directory.snapshot()).toBeNull();
    advance(REFRESH_MS);
    await Promise.resolve();
    await Promise.resolve();
    expect(calls()).toBe(2);
    expect(directory.snapshot()?.has("a")).toBe(true);
  });

  it("stops looking for a device that never turns up, and does not start again when asked again", async () => {
    const { directory, calls, advance, waiting } = make([() => list("a")]);
    await directory.load();
    directory.want("gone");
    for (let i = 0; i < RETRIES + 2; i++) {
      advance(REFRESH_MS);
      await Promise.resolve();
      await Promise.resolve();
    }
    const after = calls();
    expect(after).toBe(2 + RETRIES);
    expect(waiting()).toBe(0);
    directory.want("gone");
    advance(REFRESH_MS * 5);
    await Promise.resolve();
    expect(calls()).toBe(after);
  });

  it("stops looking when closed: the put-off look-up is cleared, and a read still out schedules none", async () => {
    const { directory, calls, advance, waiting } = make([() => list("a")]);
    await directory.load();
    directory.want("b");
    expect(waiting()).toBe(1);
    directory.close();
    expect(waiting()).toBe(0);
    advance(REFRESH_MS * 5);
    await Promise.resolve();
    expect(calls()).toBe(1);
    directory.want("c");
    expect(waiting()).toBe(0);
  });

  it("does not schedule a retry from a read that finishes after it was closed", async () => {
    let finish: (value: { status: number; body: unknown }) => void = () => {};
    const time = clock();
    const directory = new DeviceDirectory({ now: time.now, timers: time.timers, read: () => new Promise((resolve) => (finish = resolve)) });
    directory.want("x");
    directory.close();
    finish({ status: 500, body: {} });
    await Promise.resolve();
    await Promise.resolve();
    expect(time.waiting()).toBe(0);
  });

  it("looks again once opened again, as a strict-mode remount does", async () => {
    const { directory, calls } = make([() => list("a")]);
    directory.close();
    directory.open();
    await directory.load();
    expect(calls()).toBe(1);
  });
});
