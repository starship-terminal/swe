// Device captions on the timeline: which device answered an approval or sent a message, from the hub's own list.
import { describe, expect, it } from "vitest";

import { all, q, text } from "../session/test-harness";
import { approvalAnsweredBy, devices, frame, KEY, messageFrom, mountView, settle } from "./harness";

const PHONE = { id: "device-1", name: "Kai's iPhone", this_device: false };
const MAC = { id: "device-2", name: "Mac", this_device: true };
const requestRow = (m: ReturnType<typeof mountView>) => q(m.el, '[data-request="closed"]');
const sentFrom = (m: ReturnType<typeof mountView>) => all(m.el, '[data-device-caption="sent"]').map(text);

describe("an answer another device gave", () => {
  it("says which device: Allowed on Kai's iPhone", async () => {
    const m = mountView(devices(PHONE, MAC));
    await settle(() => void m.transport.last.send(...approvalAnsweredBy("device-1")));
    await settle();
    expect(text(requestRow(m))).toContain("Allowed on Kai's iPhone");
  });

  it("names a denial, an always-allow, an option and a typed answer the same way", async () => {
    for (const [data, said] of [
      [{ decision: "deny" }, "Denied on Kai's iPhone"],
      [{ decision: "always" }, "Always allowed on Kai's iPhone"],
      [{ decision: undefined, option_id: "allow" }, "Chose: Allow on Kai's iPhone"],
      [{ decision: undefined, text: "yes" }, "Answered: yes on Kai's iPhone"],
    ] as const) {
      const m = mountView(devices(PHONE, MAC));
      const frames = approvalAnsweredBy("device-1").map((f) => (f.type === "approval.resolved" ? { ...f, data: { ...(f.data as object), ...data } } : f));
      await settle(() => void m.transport.last.send(...frames));
      await settle();
      expect(text(requestRow(m))).toContain(said);
    }
  });

  it("says nothing for this device's own answer", async () => {
    const m = mountView(devices(PHONE, MAC));
    await settle(() => void m.transport.last.send(...approvalAnsweredBy("device-2")));
    await settle();
    expect(text(requestRow(m))).toContain("Allowed");
    expect(text(requestRow(m))).not.toContain(" on ");
  });

  it("says nothing when the event names no device", async () => {
    const m = mountView(devices(PHONE, MAC));
    await settle(() => void m.transport.last.send(...approvalAnsweredBy(undefined)));
    await settle();
    expect(text(requestRow(m))).not.toContain(" on ");
    expect(m.reads).toHaveLength(0);
  });

  it("says nothing for an answer that was not a person's", async () => {
    const m = mountView(devices(PHONE, MAC));
    const frames = approvalAnsweredBy("device-1").map((f) => (f.type === "approval.resolved" ? { ...f, data: { ...(f.data as object), source: "autonomy" } } : f));
    await settle(() => void m.transport.last.send(...frames));
    await settle();
    expect(text(requestRow(m))).toContain("Allowed automatically");
    expect(text(requestRow(m))).not.toContain("iPhone");
  });

  it("says another device for an id the list does not have, never the id", async () => {
    const m = mountView(devices(MAC));
    await settle(() => void m.transport.last.send(...approvalAnsweredBy("device-1")));
    await settle();
    expect(text(requestRow(m))).toContain("Allowed on another device");
    expect(text(m.el)).not.toContain("device-1");
  });

  it("draws a hostile name as clean text, cut", async () => {
    const m = mountView(devices({ id: "device-1", name: `<img src=x onerror=alert(1)>‮${"z".repeat(100)}`, this_device: false }, MAC));
    await settle(() => void m.transport.last.send(...approvalAnsweredBy("device-1")));
    await settle();
    expect(q(m.el, "img")).toBeNull();
    const said = text(requestRow(m));
    expect(said).toContain("Allowed on <img src=x onerror=alert(1)>");
    expect(said).not.toContain("‮");
    expect(said).toContain("…");
    expect(said).not.toContain("z".repeat(60));
  });

  it("names a tailnet sign-in by its node", async () => {
    const m = mountView(async () => ({ status: 200, body: { devices: [MAC], signins: [{ id: "tailnet:n1", node_name: "studio", this_device: false }] } }));
    await settle(() => void m.transport.last.send(...approvalAnsweredBy("tailnet:n1")));
    await settle();
    expect(text(requestRow(m))).toContain("Allowed on studio");
  });
});

describe("a message sent from another device", () => {
  it("says which device, under the bubble", async () => {
    const m = mountView(devices(PHONE, MAC));
    await settle(() => void m.transport.last.send(...messageFrom("device-1")));
    await settle();
    expect(sentFrom(m)).toEqual(["Sent from Kai's iPhone"]);
    expect(text(q(m.el, '[data-bubble="user"]:last-of-type'))).not.toContain("iPhone");
  });

  it("says nothing for this device's own message, or one with no device", async () => {
    for (const by of ["device-2", undefined]) {
      const m = mountView(devices(PHONE, MAC));
      await settle(() => void m.transport.last.send(...messageFrom(by)));
      await settle();
      expect(sentFrom(m)).toEqual([]);
    }
  });
});

describe("a message waiting in the queue", () => {
  it("says which device sent it", async () => {
    const m = mountView(devices(PHONE, MAC));
    await settle(() =>
      void m.transport.last.send(
        ...messageFrom(undefined),
        frame("queue.updated", 99, { items: [{ command_id: "q1", text: "Then run the linter", by: "device-1", mode: "queue" }] }),
      ),
    );
    await settle();
    await settle(() => void (q(m.el, "[data-tray] button[aria-controls]") as HTMLElement).click());
    expect(text(q(m.el, '[data-queued="q1"]'))).toContain("Sent from Kai's iPhone");
  });
});

describe("a device paired after the list was read", () => {
  it("is named once the minute is up, on the caption that was already there", async () => {
    let at = 1_000_000;
    const due: (() => void)[] = [];
    let known = [MAC];
    const m = mountView(async () => ({ status: 200, body: { devices: known } }), { now: () => at, timers: { set: (callback) => void due.push(callback) as unknown as number, clear: () => {} } });
    await settle(() => void m.transport.last.send(...approvalAnsweredBy("device-2")));
    await settle();
    await settle(() => void m.transport.last.send(...messageFrom("device-1").slice(-2)));
    await settle();
    expect(sentFrom(m)).toEqual(["Sent from another device"]);
    known = [MAC, PHONE];
    at += 61_000;
    await settle(() => void due.splice(0).forEach((run) => run()));
    expect(sentFrom(m)).toEqual(["Sent from Kai's iPhone"]);
  });
});

describe("a view that has gone", () => {
  it("stops looking for the devices its captions wanted", async () => {
    const due: (() => void)[] = [];
    const cleared: unknown[] = [];
    const m = mountView(async () => ({ status: 200, body: { devices: [MAC] } }), { timers: { set: (callback) => void due.push(callback) as unknown as number, clear: (h) => void cleared.push(h) } });
    await settle(() => void m.transport.last.send(...approvalAnsweredBy("device-1")));
    await settle();
    expect(m.reads).toHaveLength(1);
    const before = due.length;
    expect(before).toBeGreaterThan(0);
    m.unmount();
    expect(cleared.length).toBeGreaterThan(0);
    due.splice(0).forEach((run) => run());
    await settle();
    expect(m.reads).toHaveLength(1);
  });
});

describe("a device that was signed out", () => {
  it("reads another device, not the name it still has in the list", async () => {
    const m = mountView(devices({ id: "device-1", name: "Kai's iPhone", revoked: true, this_device: false }, MAC));
    await settle(() => void m.transport.last.send(...approvalAnsweredBy("device-1"), ...messageFrom("device-1").slice(-2)));
    await settle();
    expect(text(requestRow(m))).toContain("Allowed on another device");
    expect(sentFrom(m)).toEqual(["Sent from another device"]);
    expect(text(m.el)).not.toContain("Kai's iPhone");
  });

  it("is told by a tailnet sign-in that was revoked too", async () => {
    const m = mountView(async () => ({ status: 200, body: { devices: [MAC], signins: [{ id: "tailnet:n1", node_name: "studio", revoked: true }] } }));
    await settle(() => void m.transport.last.send(...approvalAnsweredBy("tailnet:n1")));
    await settle();
    expect(text(requestRow(m))).toContain("Allowed on another device");
  });
});

describe("an answer given from a notification", () => {
  it("says so, from any device, and asks the hub for nothing", async () => {
    const m = mountView(devices(PHONE, MAC));
    await settle(() => void m.transport.last.send(...approvalAnsweredBy("ntfy-action")));
    await settle();
    expect(text(requestRow(m))).toContain("Allowed from a notification");
    expect(text(requestRow(m))).not.toContain("another device");
    expect(m.reads).toHaveLength(0);
  });
});

describe("a device that was renamed", () => {
  it("shows the name it was given, not the one it was paired with", async () => {
    const m = mountView(devices({ id: "device-1", name: "iPhone", display_name: "Kai's iPhone", this_device: false }, MAC));
    await settle(() => void m.transport.last.send(...approvalAnsweredBy("device-1")));
    await settle();
    expect(text(requestRow(m))).toContain("Allowed on Kai's iPhone");
  });
});

describe("what the view does not know", () => {
  it("says nothing before the list has come, and does not guess", async () => {
    let release: (value: { status: number; body: unknown }) => void = () => {};
    const m = mountView(() => new Promise((resolve) => (release = resolve)));
    await settle(() => void m.transport.last.send(...approvalAnsweredBy("device-1")));
    expect(text(requestRow(m))).not.toContain(" on ");
    await settle(() => release({ status: 200, body: { devices: [PHONE, MAC] } }));
    expect(text(requestRow(m))).toContain("Allowed on Kai's iPhone");
  });

  it("says nothing when the list cannot be read", async () => {
    for (const read of [async () => ({ status: 500, body: {} }), async () => ({ status: 200, body: "nope" }), async (): Promise<{ status: number; body: unknown }> => Promise.reject(new Error("down"))]) {
      const m = mountView(read);
      await settle(() => void m.transport.last.send(...approvalAnsweredBy("device-1")));
      await settle();
      expect(text(requestRow(m))).not.toContain(" on ");
    }
  });

  it("says nothing with no directory, and asks the hub for nothing", async () => {
    const m = mountView(devices(PHONE, MAC), { provider: false });
    await settle(() => void m.transport.last.send(...approvalAnsweredBy("device-1")));
    await settle();
    expect(text(requestRow(m))).not.toContain(" on ");
    expect(m.reads).toHaveLength(0);
  });

  it("asks the hub once for any number of captions", async () => {
    const m = mountView(devices(PHONE, MAC));
    await settle(() => void m.transport.last.send(...approvalAnsweredBy("device-1"), ...messageFrom("device-1").slice(-2)));
    await settle();
    expect(m.reads).toHaveLength(1);
  });
});

void KEY;
