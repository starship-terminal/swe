import { describe, expect, it } from "vitest";

import { ANOTHER_DEVICE, cleanName, NAME_MAX, NOTIFICATION_ID, parseDevices, whoIs } from "./names";

describe("cleanName", () => {
  it("keeps an ordinary name as it is", () => {
    expect(cleanName("Kai's iPhone")).toBe("Kai's iPhone");
  });

  it("drops control, bidirectional and zero-width characters, and makes white space one space", () => {
    expect(cleanName("‮Phone​\u0007\n\tof   Kai﻿")).toBe("Phone of Kai");
    expect(cleanName("a b")).toBe("a b");
  });

  it("cuts a long name at the limit with an ellipsis, by characters not code units", () => {
    const cut = cleanName("m".repeat(200));
    expect(Array.from(cut)).toHaveLength(NAME_MAX);
    expect(cut.endsWith("…")).toBe(true);
    const emoji = cleanName("😀".repeat(100));
    expect(Array.from(emoji)).toHaveLength(NAME_MAX);
    expect(emoji).not.toMatch(/[\ud800-\udbff](?![\udc00-\udfff])/);
  });

  it("leaves a name of exactly the limit whole", () => {
    expect(cleanName("n".repeat(NAME_MAX))).toBe("n".repeat(NAME_MAX));
  });

  it("is empty for anything that is not text, or only unseen characters", () => {
    expect(cleanName(undefined)).toBe("");
    expect(cleanName(7)).toBe("");
    expect(cleanName({ toString: () => "x" })).toBe("");
    expect(cleanName("​‮\n")).toBe("");
  });

  it("does not touch markup: it is drawn as text", () => {
    expect(cleanName('<img src=x onerror="alert(1)">')).toBe('<img src=x onerror="alert(1)">');
  });
});

describe("parseDevices", () => {
  it("reads paired devices by `name` and sign-ins by `node_name`, with whether each is this device", () => {
    const list = parseDevices({
      devices: [{ id: "d1", name: "iPhone", this_device: false, credential: "x" }, { id: "d2", name: "Laptop", this_device: true }],
      signins: [{ id: "tailnet:n1", node_name: "studio", this_device: false }],
      requests: [{ id: "ignored" }],
    });
    expect(list?.get("d1")).toEqual({ name: "iPhone", thisDevice: false, revoked: false });
    expect(list?.get("d2")).toEqual({ name: "Laptop", thisDevice: true, revoked: false });
    expect(list?.get("tailnet:n1")).toEqual({ name: "studio", thisDevice: false, revoked: false });
    expect(list?.has("ignored")).toBe(false);
  });

  it("is null when the answer is not a device list, and skips rows with no id", () => {
    expect(parseDevices(null)).toBeNull();
    expect(parseDevices("devices")).toBeNull();
    expect(parseDevices({})).toBeNull();
    expect(parseDevices({ devices: [{ name: "no id" }, null, 5, { id: "", name: "x" }, { id: "ok", name: "ok" }] })?.size).toBe(1);
  });

  it("reads at most a bounded number of rows", () => {
    const devices = Array.from({ length: 5000 }, (_, i) => ({ id: `d${i}`, name: "x" }));
    expect(parseDevices({ devices })?.size).toBe(500);
  });

  it("prefers the name a device was given to the one it was paired with, and falls back when that is empty", () => {
    const list = parseDevices({ devices: [{ id: "a", name: "iPhone", display_name: "Kai's iPhone" }, { id: "b", name: "iPad", display_name: "​" }, { id: "c", name: "Mac", display_name: 7 }] });
    expect(list?.get("a")?.name).toBe("Kai's iPhone");
    expect(list?.get("b")?.name).toBe("iPad");
    expect(list?.get("c")?.name).toBe("Mac");
  });

  it("cleans each name", () => {
    expect(parseDevices({ devices: [{ id: "d", name: "‮evil" }] })?.get("d")?.name).toBe("evil");
  });

  it("counts only a literal true as this device", () => {
    expect(parseDevices({ devices: [{ id: "d", name: "x", this_device: "true" }] })?.get("d")?.thisDevice).toBe(false);
  });
});

describe("whoIs", () => {
  const list = parseDevices({ devices: [{ id: "me", name: "Mac", this_device: true }, { id: "p", name: "iPhone" }, { id: "blank", name: "​" }] });

  it("says none for an event that names no device", () => {
    expect(whoIs(list, undefined)).toEqual({ kind: "none" });
    expect(whoIs(list, "")).toEqual({ kind: "none" });
    expect(whoIs(null, undefined)).toEqual({ kind: "none" });
  });

  it("does not guess before the list is known", () => {
    expect(whoIs(null, "p")).toEqual({ kind: "unknown" });
  });

  it("knows this device and another one", () => {
    expect(whoIs(list, "me")).toEqual({ kind: "this" });
    expect(whoIs(list, "p")).toEqual({ kind: "other", name: "iPhone" });
  });

  it("says another device for one that was signed out, and a notification for the id the hub gives a notification's button", () => {
    const withRevoked = parseDevices({ devices: [{ id: "old", name: "Old phone", revoked: true }, { id: "gone", name: "Gone", revoked_at: 1760000000 }] });
    expect(whoIs(withRevoked, "old")).toEqual({ kind: "other", name: ANOTHER_DEVICE });
    expect(whoIs(withRevoked, "gone")).toEqual({ kind: "other", name: ANOTHER_DEVICE });
    expect(whoIs(null, NOTIFICATION_ID)).toEqual({ kind: "notification" });
    expect(whoIs(list, NOTIFICATION_ID)).toEqual({ kind: "notification" });
  });

  it("says another device for an id the list lacks, or a name that came to nothing, never the id", () => {
    expect(whoIs(list, "gone")).toEqual({ kind: "other", name: ANOTHER_DEVICE });
    expect(whoIs(list, "blank")).toEqual({ kind: "other", name: ANOTHER_DEVICE });
  });
});
