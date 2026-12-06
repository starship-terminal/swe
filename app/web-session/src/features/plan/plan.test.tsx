// G20: the plan card, one row of the spec's state table per test ("States", "The plan" and "The plan approval").
import { describe, expect, it } from "vitest";

import { emptySession, reduceAll, type Frame, type SessionState } from "../../core";
import { applyHistory } from "../../core/reducer";
import { snapshotFrame } from "../../core/test-support";
import { buildRows, type Row } from "../../session/model";
import { all, bodyOf, button, click, frame, q, settle, setup, text } from "../../session/test-harness";
import { SHOWN_CHARS } from "../../session/format";
import { STEP_SHOWN, STEPS_SHOWN } from "./model";

const steps = (...list: [string, string][]) => list.map(([status, words]) => ({ text: words, status }));
const plan = (seq: number, turn: string, items: { text: string; status: string }[], extra: object = {}) =>
  frame("plan.updated", seq, { items, ...extra }, { turn_id: turn });
const started = (seq: number, turn: string) => frame("turn.started", seq, {}, { turn_id: turn });
const ended = (seq: number, turn: string) => frame("turn.ended", seq, { status: "completed" }, { turn_id: turn });
const said = (seq: number, turn: string, words: string, kind = "user") => frame("message.completed", seq, { id: `m${seq}`, kind, text: words }, { turn_id: turn });

function state(...frames: Frame[]): SessionState {
  return reduceAll(emptySession(), frames).state;
}
const rowsOf = (s: SessionState): Row[] => buildRows(s, []);
const kinds = (s: SessionState) => rowsOf(s).map((row) => row.kind);
const planRow = (s: SessionState) => rowsOf(s).find((row) => row.kind === "plan");

const FIRST = steps(["completed", "Read the file"], ["in_progress", "Change the greeting"], ["pending", "Run the tests"]);

describe("the plan in the state (reducer and rows)", () => {
  it("no plan: no card", () => {
    expect(kinds(state(started(1, "t1"), said(2, "t1", "hi"), ended(3, "t1")))).not.toContain("plan");
  });

  it("first update while the turn runs: the card sits at it, in that turn, live", () => {
    const s = state(started(1, "t1"), said(2, "t1", "plan it"), plan(3, "t1", FIRST), said(4, "t1", "on it", "assistant"));
    expect(kinds(s)).toEqual(["user", "plan", "assistant"]);
    expect(planRow(s)).toMatchObject({ live: true, earlier: false });
    expect(s.planAt).toEqual({ seq: 3, firstSeq: 3, turnId: "t1" });
  });

  it("idle: once the turn ended the card stays and nothing is live", () => {
    const s = state(started(1, "t1"), said(2, "t1", "plan it"), plan(3, "t1", FIRST), ended(4, "t1"));
    expect(planRow(s)).toMatchObject({ live: false });
  });

  it("an update in the same turn changes the steps in place: the card does not move", () => {
    const later = steps(["completed", "Read the file"], ["completed", "Change the greeting"], ["in_progress", "Run the tests"]);
    const s = state(started(1, "t1"), said(2, "t1", "go"), plan(3, "t1", FIRST), said(4, "t1", "working", "assistant"), plan(5, "t1", later));
    expect(kinds(s)).toEqual(["user", "plan", "assistant"]);
    expect(s.planAt).toEqual({ seq: 5, firstSeq: 3, turnId: "t1" });
    expect(planRow(s)?.kind === "plan" && planRow(s)).toMatchObject({ plan: { items: later } });
  });

  it("an update in a later turn takes the card: it is drawn once, in the later turn", () => {
    const s = state(started(1, "t1"), said(2, "t1", "go"), plan(3, "t1", FIRST), ended(4, "t1"), started(5, "t2"), said(6, "t2", "again"), plan(7, "t2", steps(["pending", "New"])));
    expect(kinds(s)).toEqual(["user", "user", "plan"]);
    expect(kinds(s).filter((k) => k === "plan")).toHaveLength(1);
  });

  it("a cleared plan (no steps, no text) draws nothing", () => {
    const s = state(started(1, "t1"), said(2, "t1", "go"), plan(3, "t1", FIRST), plan(4, "t1", []));
    expect(kinds(s)).not.toContain("plan");
    // A plan with only its text still shows.
    expect(kinds(state(started(1, "t1"), plan(3, "t1", [], { text: "Thinking about it" })))).toContain("plan");
  });

  it("reconnect: a replayed or older update changes nothing", () => {
    const once = state(started(1, "t1"), plan(3, "t1", FIRST), plan(5, "t1", steps(["completed", "All"])));
    const again = reduceAll(once, [plan(3, "t1", FIRST), plan(5, "t1", steps(["completed", "All"]))]).state;
    expect(again.plan).toEqual(once.plan);
    expect(again.planAt).toEqual(once.planAt);
  });

  it("older history: an older update of the same turn moves the card earlier; of another turn, never", () => {
    let s = state(started(10, "t2"), said(11, "t2", "go"), plan(12, "t2", FIRST), said(13, "t2", "ok", "assistant"), plan(14, "t2", FIRST));
    // A page of older history with an update of t2 before the one held, and one of t1.
    const page = { messages: [plan(5, "t1", steps(["pending", "Old plan"])), started(9, "t2"), plan(11, "t2", FIRST)], has_more: false, next_before: null };
    s = applyHistory(s, page as never);
    expect(s.planAt).toEqual({ seq: 14, firstSeq: 11, turnId: "t2" });
    expect(s.plan?.items).toEqual(FIRST);
  });

  it("snapshot: placed at its plan.updated in the messages", () => {
    const body = bodyOf("default");
    const s = state(snapshotFrame(body));
    // The recorded session's plan update is seq 11, in turn t1, among its work.
    expect(s.planAt).toEqual({ seq: 11, firstSeq: 11, turnId: "t1" });
    expect(kinds(s).slice(0, 4)).toEqual(["user", "work", "plan", "task"]);
  });

  it("snapshot: a plan with no update in the messages sits at the top, from earlier", () => {
    const body = bodyOf("default");
    const s = state(snapshotFrame({ ...body, messages: body.messages.filter((m) => m.type !== "plan.updated") }));
    expect(s.planAt).toBeNull();
    expect(kinds(s)[0]).toBe("plan");
    expect(planRow(s)).toMatchObject({ earlier: true, live: false });
  });

  it("a second device: the same events give the same card", () => {
    const list = [started(1, "t1"), said(2, "t1", "go"), plan(3, "t1", FIRST), plan(4, "t1", FIRST)];
    expect(rowsOf(state(...list))).toEqual(rowsOf(state(...list)));
  });
});

describe("the plan card, drawn", () => {
  async function shown(items: { text: string; status: string }[], extra: object = {}, openTurn = true) {
    const t = setup();
    const body = bodyOf("default");
    const list: Frame[] = [
      snapshotFrame({ ...body, messages: [], plan: null, tasks: [], state: openTurn ? "running" : "idle", open_turn: openTurn ? "t9" : null }),
      frame("session.state", 0, { state: openTurn ? "running" : "idle", live: [], pending: [], head: body.head, epoch: 0 }),
      started(body.head + 1, "t9"),
      said(body.head + 2, "t9", "Plan the change"),
      plan(body.head + 3, "t9", items, extra),
    ];
    if (!openTurn) list.push(ended(body.head + 4, "t9"));
    await settle(() => void t.transport.last.send(...list));
    return { t, card: q(t.el, 'section[aria-label="Plan"]') as HTMLElement };
  }

  it("lists each step with its status for a screen reader, and how far along it is", async () => {
    const { card } = await shown(FIRST, { text: "Greeting **change**" });
    expect(text(q(card, "h3"))).toBe("Plan 1 of 3 steps done");
    expect(all(card, "li").map((li) => li.getAttribute("data-step"))).toEqual(["completed", "in_progress", "pending"]);
    expect(all(card, "li .sr-only").map(text)).toEqual(["Done:", "In progress:", "To do:"]);
    expect(text(q(card, "strong"))).toBe("change");
    // The step in progress turns while the turn is open.
    expect(q(card, 'li[data-step="in_progress"] .sv-spin')).not.toBeNull();
  });

  it("stops turning once the plan's turn ended", async () => {
    const { card } = await shown(FIRST, {}, false);
    expect(q(card, ".sv-spin")).toBeNull();
    expect(card.getAttribute("data-plan")).toBe("settled");
  });

  it("draws the agent's text as text: no markup, every character", async () => {
    const { card } = await shown(steps(["pending", '<img src=x onerror="alert(1)"> & `rm -rf /`']), { text: "<script>alert(1)</script>" });
    expect(q(card, "img")).toBeNull();
    expect(q(card, "script")).toBeNull();
    expect(text(q(card, "li"))).toContain('<img src=x onerror="alert(1)"> &');
    expect(text(card)).toContain("<script>alert(1)</script>");
  });

  it("cuts a long step and a long plan, and says how many steps are not shown", async () => {
    const many = Array.from({ length: STEPS_SHOWN + 7 }, (_, i) => ({ text: i === 0 ? "x".repeat(STEP_SHOWN + 500) : `Step ${i}`, status: "pending" }));
    const { card } = await shown(many);
    expect(all(card, "li")).toHaveLength(STEPS_SHOWN);
    expect(text(card)).toContain("7 more steps not shown.");
    expect(text(q(card, "li")).length).toBeLessThan(STEP_SHOWN + 20);
  });

  it("cuts a 5 MB plan text as the timeline cuts a reply", async () => {
    const { card } = await shown(FIRST, { text: "w ".repeat(2_500_000) });
    expect((q(card, '[data-untrusted="plan-text"]')?.textContent ?? "").length).toBeLessThan(SHOWN_CHARS + 200);
    expect(text(card)).toContain("more characters not shown.");
  });

  it("a card that cannot be drawn says so, and the rest of the timeline stays", async () => {
    const { t } = await shown([{ text: null, status: "pending" } as never]);
    expect(text(q(t.el, '[data-row-kind="plan"] [data-row="failed"]'))).toBe("This item could not be shown.");
    expect(text(q(t.el, '[data-row-kind="user"]'))).toContain("Plan the change");
  });
});

describe("a plan approval in the timeline", () => {
  const ask = (seq: number) =>
    frame("approval.requested", seq, { request_id: "p1", kind: "plan", prompt: "# Plan: append done\n\n1. Read **notes.txt**\n2. Append `done`", options: [{ id: "allow", label: "Allow", kind: "allow" }, { id: "deny", label: "Deny", kind: "deny" }] }, { turn_id: "t1" });
  const answered = (seq: number, decision: string, source = "user") => frame("approval.resolved", seq, { request_id: "p1", source, decision }, { turn_id: "t1" });

  async function withPlanRequest(...after: Frame[]) {
    const t = setup();
    const body = bodyOf("default");
    await settle(() =>
      void t.transport.last.send(
        snapshotFrame({ ...body, messages: [], plan: null, tasks: [], state: "running", open_turn: "t1" }),
        frame("session.state", 0, { state: "running", live: [], pending: [], head: body.head, epoch: 0 }),
        started(40, "t1"),
        said(41, "t1", "Plan it"),
        ask(42),
        ...after,
      ),
    );
    return t;
  }
  const row = (t: { el: HTMLElement }) => q(t.el, '[data-request-kind="plan"]') as HTMLElement;

  it("waits, worded as a plan, with the plan behind a disclosure as Markdown", async () => {
    const t = await withPlanRequest();
    expect(text(q(row(t), "button"))).toContain("Plan Waiting for your answer");
    await click(button(row(t), "Show plan"));
    expect(text(q(row(t), "h2"))).toBe("Plan: append done");
    expect(text(q(row(t), "strong"))).toBe("notes.txt");
  });

  it("cuts a 5 MB plan behind the disclosure", async () => {
    const t = setup();
    const body = bodyOf("default");
    await settle(() =>
      void t.transport.last.send(
        snapshotFrame({ ...body, messages: [], plan: null, tasks: [], state: "running", open_turn: "t1" }),
        frame("session.state", 0, { state: "running", live: [], pending: [], head: body.head, epoch: 0 }),
        frame("approval.requested", 42, { request_id: "p1", kind: "plan", prompt: "p ".repeat(2_500_000) }, { turn_id: "t1" }),
      ),
    );
    await click(button(row(t), "Show plan"));
    expect((q(row(t), '[data-untrusted="plan"]')?.textContent ?? "").length).toBeLessThan(SHOWN_CHARS + 200);
    expect(text(row(t))).toContain("more characters not shown.");
  });

  it("approved: says Plan approved", async () => {
    const t = await withPlanRequest(answered(43, "allow"));
    expect(text(q(row(t), "button"))).toContain("Plan approved");
  });

  it("kept: says Kept planning", async () => {
    const t = await withPlanRequest(answered(43, "deny"));
    expect(text(q(row(t), "button"))).toContain("Kept planning");
  });

  it("ended unanswered: says why", async () => {
    const t = await withPlanRequest(answered(43, undefined as never, "turn_ended"));
    expect(text(q(row(t), "button"))).toContain("The turn ended before it was answered");
  });

  it("a tool approval keeps the timeline's own row", async () => {
    const t = setup();
    const body = bodyOf("default");
    await settle(() =>
      void t.transport.last.send(
        snapshotFrame({ ...body, messages: [], plan: null, tasks: [], state: "running", open_turn: "t1" }),
        frame("session.state", 0, { state: "running", live: [], pending: [], head: body.head, epoch: 0 }),
        frame("approval.requested", 42, { request_id: "r1", kind: "tool", prompt: "Run ls?" }, { turn_id: "t1" }),
      ),
    );
    expect(q(t.el, '[data-request-kind="plan"]')).toBeNull();
    expect(text(q(t.el, '[data-request="open"]'))).toContain("Run ls?");
  });
});
