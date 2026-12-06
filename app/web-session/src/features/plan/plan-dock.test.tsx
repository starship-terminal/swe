// G20: a plan approval in the G13 dock: worded for a plan, the plan above the answers, every dock rule kept.
import { describe, expect, it } from "vitest";

import { all, btn, feed, frame, idle, mount, off, posts, q, settle, text, type Mounted } from "../../composer/harness";
import { SHOWN_CHARS } from "../../session/format";
import { genericName, planWord } from "./dock";

const PLAN = "# Plan: append done\n\n## Steps\n1. Read **notes.txt**\n2. Append `done`";
const ok = () => ({ status: 200, body: { ok: true, receipt: "accepted", command_id: "x" } });
const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));
/** Longer than the harness's settle time (40 ms). */
const ready = () => settle(() => wait(120));

const ask = (seq: number, options?: object[]) =>
  frame("approval.requested", seq, {
    request_id: "p1",
    kind: "plan",
    prompt: PLAN,
    options: options ?? [
      { id: "allow", label: "Allow", kind: "allow" },
      { id: "deny", label: "Deny", kind: "deny" },
    ],
  }, { turn_id: "t3" });

async function withPlan(options?: object[], settled = true): Promise<Mounted> {
  const m = mount();
  m.transport.on("/approval", ok, "POST");
  await idle(m);
  await feed(m, frame("turn.started", 40, {}, { turn_id: "t3" }), ask(41, options), frame("session.state", 42, { state: "waiting" }));
  if (settled) await ready();
  return m;
}
const dock = (m: Mounted) => q(m.el, "[data-dock]") as HTMLElement;
const answers = (m: Mounted) => all(dock(m), "button[data-option]");

describe("a plan approval in the dock", () => {
  it("is worded for a plan, with the plan as Markdown above the answers", async () => {
    const m = await withPlan();
    expect(text(q(dock(m), "p"))).toContain("Approval needed · Plan");
    expect(answers(m).map(text)).toEqual(["Approve plan", "Keep planning"]);
    // The hub's generic names add nothing under a plan's words.
    expect(q(dock(m), "[data-agent-name]")).toBeNull();
    const area = q(dock(m), "[data-dock-text]") as HTMLElement;
    expect(text(q(area, "h2"))).toBe("Plan: append done");
    expect(text(q(area, "strong"))).toBe("notes.txt");
    expect(area.className).toContain("max-h-48");
    // The plan comes before the answers.
    expect(area.compareDocumentPosition(q(dock(m), "[data-dock-answers]") as Node) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("cuts a 5 MB hostile plan, and the answers are still there", async () => {
    const m = mount();
    m.transport.on("/approval", ok, "POST");
    await idle(m);
    const hostile = "<div>".repeat(5000) + "<script>alert(1)</script><img src=x onerror=alert(1)>[a](javascript:alert(1)) " + "x".repeat(5_000_000);
    await feed(m, frame("turn.started", 40, {}, { turn_id: "t3" }), frame("approval.requested", 41, { request_id: "p1", kind: "plan", prompt: hostile }, { turn_id: "t3" }));
    await ready();
    const area = q(dock(m), "[data-dock-text]") as HTMLElement;
    expect(area.textContent?.length ?? 0).toBeLessThan(SHOWN_CHARS + 200);
    expect(text(area)).toContain("more characters not shown.");
    expect(q(area, "script")).toBeNull();
    expect(q(area, "img")).toBeNull();
    expect(q(area, 'a[href^="javascript"]')).toBeNull();
    expect(answers(m).map(text)).toEqual(["Approve plan", "Keep planning"]);
  });

  it("keeps its answers off while it settles", async () => {
    const m = await withPlan(undefined, false);
    expect(answers(m).every(off)).toBe(true);
    await settle(() => (btn(m, "Approve plan") as HTMLElement).click());
    expect(posts(m, "approval")).toEqual([]);
    await ready();
    expect(answers(m).some(off)).toBe(false);
  });

  it("Approve plan sends allow once, and says so in a plan's words", async () => {
    const m = await withPlan();
    await settle(() => (btn(m, "Approve plan") as HTMLElement).click());
    expect(posts(m, "approval")).toEqual([{ request_id: "p1", decision: "allow", command_id: "id1" }]);
    expect(text(q(m.el, "[data-dock-status]"))).toBe("You answered: Approve plan. The hub took it. Waiting for the agent.");
    await settle(() => (btn(m, "Keep planning") as HTMLElement).click());
    expect(posts(m, "approval")).toHaveLength(1);
  });

  it("Keep planning sends deny", async () => {
    const m = await withPlan();
    await settle(() => (btn(m, "Keep planning") as HTMLElement).click());
    expect(posts(m, "approval")).toEqual([{ request_id: "p1", decision: "deny", command_id: "id1" }]);
  });

  it("answered on another device: the dock goes", async () => {
    const m = await withPlan();
    await feed(m, frame("approval.resolved", 43, { request_id: "p1", source: "user", decision: "allow", by: "phone" }, { turn_id: "t3" }));
    expect(q(m.el, "[data-dock]")).toBeNull();
  });

  it("a lasting answer keeps the dock's own words and still asks twice", async () => {
    const m = await withPlan([
      { id: "allow", label: "Allow", kind: "allow" },
      { id: "always", label: "Approve and stop asking", kind: "allow", standing: true },
      { id: "deny", label: "Deny", kind: "deny" },
    ]);
    const always = q(dock(m), '[data-option="always"]') as HTMLElement;
    expect(text(always)).toContain("Always allow");
    await settle(() => always.click());
    expect(posts(m, "approval")).toEqual([]);
    expect(always.getAttribute("data-armed")).toBe("true");
  });
});

describe("a kind with no row of its own", () => {
  it("keeps the dock's words and text, whatever the kind is called", async () => {
    const m = mount();
    m.transport.on("/approval", ok, "POST");
    await idle(m);
    await feed(m, frame("approval.requested", 41, { request_id: "r9", kind: "constructor", prompt: "Run **ls**?" }, { turn_id: "t3" }));
    await ready();
    expect(answers(m).map(text)).toEqual(["Allow", "Deny"]);
    expect(q(dock(m), "strong")).toBeNull();
    expect((q(dock(m), "[data-dock-text]") as HTMLElement).className).toContain("max-h-40");
  });
});

describe("the plan words", () => {
  it("name allow and deny, never a lasting answer", () => {
    expect(planWord("allow", {})).toBe("Approve plan");
    expect(planWord("deny", {})).toBe("Keep planning");
    expect(planWord("allow", { standing: true })).toBeNull();
    expect(planWord("always", {})).toBeNull();
    expect(genericName(" Allow ")).toBe(true);
    expect(genericName("Approve and stop asking")).toBe(false);
  });
});
