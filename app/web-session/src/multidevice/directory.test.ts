import { describe, expect, it } from "vitest";

import { DeviceDirectory, REFRESH_MS } from "./directory";

function make(answers: (() => { status: number; body: unknown } | Promise<never>)[]) {
  let at = 1_000_000;
  let calls = 0;
  const directory = new DeviceDirectory({
    now: () => at,
    read: async () => {
      const next = answers[Math.min(calls, answers.length - 1)] as () => { status: number; body: unknown } | Promise<never>;
      calls++;
      return next();
    },
  });
  return { directory, calls: () => calls, advance: (ms: number) => void (at += ms) };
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
    let at = 1_000_000;
    const directory = new DeviceDirectory({
      now: () => at,
      read: () => {
        calls++;
        return new Promise((resolve) => (finish = resolve));
      },
    });
    const first = directory.load();
    at += REFRESH_MS * 3;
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
});
