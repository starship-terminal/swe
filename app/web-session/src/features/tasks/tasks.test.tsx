// G20: task rows and Stop, one row of the spec's state table ("States", "A task") per test, and a test per guard.
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, describe, expect, it, vi } from "vitest";

import { emptySession, reduceAll, type Frame, type SessionState, type TaskInfo } from "../../core";
import { applyHistory } from "../../core/reducer";
import { snapshotFrame } from "../../core/test-support";
import { buildRows, type Row } from "../../session/model";
import { all, bodyOf, button, click, frame, q, settle, setup, text } from "../../session/test-harness";
import { useToggles } from "../../session/WorkGroup";
import { elapsed, shownStatus, stopOffered, taskAnchors } from "./model";
import { NAME_SHOWN } from "../../composer/text";
import { STOP_SETTLE_MS } from "./StopTask";
import { TaskRow } from "./TaskRow";

const T0 = 1760000200;
const task = (seq: number, status: string, extra: object = {}, ts = T0 + seq): Frame =>
  ({ ...frame("task.updated", seq, { task_id: "a1", kind: "subagent", status, parent_turn_id: "t1", title: "Read the notes", can_stop: status === "running", ...extra }), ts }) as Frame;
const started = (seq: number, turn = "t1") => frame("turn.started", seq, {}, { turn_id: turn });
const ended = (seq: number, turn = "t1") => frame("turn.ended", seq, { status: "completed" }, { turn_id: turn });
const tool = (seq: number, call: string, extra: object = {}) => frame("tool.started", seq, { call_id: call, name: "Read", summary: `Read ${call}`, ...extra }, { turn_id: "t1" });
const said = (seq: number, words: string, kind = "user") => frame("message.completed", seq, { id: `m${seq}`, kind, text: words }, { turn_id: "t1" });
const caps = (stop: boolean) => frame("session.caps", 0, { caps: { steer: true, plan_mode: true, rollback: false, fork: true, stop_task: stop, options: [] } });
const phase = (seq: number, state: string) => frame("session.state", seq, { state });

const state = (...frames: Frame[]): SessionState => reduceAll(emptySession(), frames).state;
const rowsOf = (s: SessionState): Row[] => buildRows(s, []);
const taskRow = (s: SessionState) => rowsOf(s).find((row) => row.kind === "task");

describe("a task in the state (reducer and rows)", () => {
  it("running: a row in its turn, at its first update, holding its own steps out of the work group", () => {
    const s = state(caps(true), started(1), said(2, "go"), tool(3, "main"), task(4, "running"), tool(5, "sub", { task_id: "a1" }), tool(6, "main2"));
    const rows = rowsOf(s);
    expect(rows.map((row) => row.kind)).toEqual(["user", "work", "task"]);
    const work = rows[1];
    expect(work?.kind === "work" && work.entries.map((e) => (e.kind === "tool" ? e.callId : e.kind))).toEqual(["main", "main2"]);
    expect(taskRow(s)).toMatchObject({ canStop: true, sessionEnded: false, steps: [{ callId: "sub" }] });
    expect(s.tasks[0]).toMatchObject({ firstSeq: 4, startedAt: T0 + 4 });
    expect(s.tasks[0]?.endedAt).toBeUndefined();
  });

  it("idle: a background task outlives its turn and still offers Stop", () => {
    const s = state(caps(true), started(1), said(2, "go"), task(3, "running", { kind: "background" }), ended(4), phase(5, "idle"));
    expect(taskRow(s)).toMatchObject({ canStop: true });
  });

  it("finished: its end time is kept, Stop is never offered", () => {
    const s = state(caps(true), started(1), task(2, "running"), task(3, "completed", { can_stop: true }), task(9, "completed"));
    expect(s.tasks[0]).toMatchObject({ status: "completed", startedAt: T0 + 2, endedAt: T0 + 3 });
    expect(taskRow(s)).toMatchObject({ canStop: false });
  });

  it("reconnect: a replayed or older update changes nothing", () => {
    const once = state(caps(true), started(1), task(2, "running"), task(5, "stopped"));
    const again = reduceAll(once, [task(2, "running"), task(5, "stopped")]).state;
    expect(again.tasks).toEqual(once.tasks);
    // An older update arriving after a newer one (frames out of order) does not bring the task back to life.
    const late = reduceAll(state(caps(true), started(1), task(5, "stopped")), [task(2, "running")]).state;
    expect(late.tasks[0]).toMatchObject({ status: "stopped", firstSeq: 2, startedAt: T0 + 2 });
    expect(taskRow(late)).toMatchObject({ canStop: false });
  });

  it("snapshot: from the messages; a task only the snapshot's list knows has no start and sits at the top", () => {
    const body = bodyOf("default");
    const s = state(snapshotFrame({ ...body, messages: [], tasks: [{ task_id: "bg", kind: "background", status: "running", title: "Watch the build" }] }));
    expect(s.tasks[0]?.task_id).toBe("bg");
    expect(s.tasks[0]?.firstSeq).toBeUndefined();
    expect(s.tasks[0]?.startedAt).toBeUndefined();
    expect(rowsOf(s)[0]?.kind).toBe("plan");
    expect(rowsOf(s)[1]).toMatchObject({ kind: "task", task: { task_id: "bg" } });
    // A page of older history that holds its first update gives it its place and its start.
    const paged = applyHistory(s, { messages: [frame("task.updated", 3, { task_id: "bg", kind: "background", status: "running" })], has_more: false, next_before: null } as never);
    expect(paged.tasks[0]).toMatchObject({ firstSeq: 3, startedAt: T0 });
  });

  it("an agent that went takes its running tasks with it, and they stay ended after it comes back", () => {
    const s = state(caps(true), started(1), task(2, "running"), phase(3, "agent_down"), phase(4, "idle"), started(5, "t2"), phase(6, "running"));
    const row = taskRow(s);
    expect(s.tasks[0]).toMatchObject({ status: "running", lost: true, endedAt: T0 });
    expect(row).toMatchObject({ canStop: false, sessionEnded: false });
    expect(row?.kind === "task" && shownStatus(row)).toBe("ended");
    // A task that started after the agent came back is not touched.
    const later = reduceAll(s, [task(7, "running", { task_id: "b2" })]).state;
    expect(later.tasks.find((t) => t.task_id === "b2")?.lost).toBeUndefined();
  });

  it("a lost keeper takes the tasks too, in a snapshot's messages as live", () => {
    const body = bodyOf("default");
    const lost = frame("turn.ended", 6, { status: "keeper_lost" }, { turn_id: "t1" });
    const s = state(snapshotFrame({ ...body, messages: [started(1), task(2, "running"), lost] as never, tasks: [], state: "idle" }));
    expect(s.tasks[0]).toMatchObject({ lost: true });
    expect(taskRow(s)).toMatchObject({ canStop: false });
  });

  it("the footer counts what a subagent changed, though its steps sit in its row", () => {
    const edit = { path: "src/a.ts", kind: "modify", diff: "@@ -1,1 +1,2 @@\n-a\n+b\n+c\n" };
    const s = state(
      caps(true),
      started(1),
      said(2, "go"),
      task(3, "running"),
      tool(4, "sub", { task_id: "a1" }),
      frame("tool.completed", 5, { call_id: "sub", status: "ok", file_edits: [edit] }, { turn_id: "t1" }),
      task(6, "completed"),
      ended(7),
    );
    expect(rowsOf(s).find((row) => row.kind === "footer")).toMatchObject({ files: 1, added: 2, removed: 1 });
  });

  it("a snapshot of a session whose agent is down shows its running task ended, with no Stop", () => {
    const body = bodyOf("default");
    const s = state(snapshotFrame({ ...body, messages: [started(1), task(2, "running")] as never, plan: null, tasks: [], state: "agent_down", open_turn: null }));
    const row = taskRow(s);
    expect(row).toMatchObject({ sessionEnded: true, canStop: false });
    expect(row?.kind === "task" && shownStatus(row)).toBe("ended");
  });

  it("a task only a snapshot's list knows is lost with its keeper too", () => {
    const body = bodyOf("default");
    const head = body.head;
    const s = state(
      snapshotFrame({ ...body, messages: [], plan: null, state: "running", open_turn: "t1", caps: { ...(body.caps as NonNullable<typeof body.caps>), stop_task: true }, tasks: [{ task_id: "bg", kind: "background", status: "running", title: "Watch" }] }),
      frame("turn.ended", head + 1, { status: "keeper_lost" }, { turn_id: "t1" }),
      frame("session.state", head + 2, { state: "agent_down" }),
      frame("session.state", head + 3, { state: "idle" }),
    );
    expect(s.tasks[0]).toMatchObject({ lost: true });
    expect(taskRow(s)).toMatchObject({ canStop: false });
  });

  it("older history with a past keeper loss leaves a task that runs now alone", () => {
    const s = state(caps(true), started(40, "t9"), task(50, "running"));
    const paged = applyHistory(s, { messages: [started(9, "t0"), frame("turn.ended", 10, { status: "keeper_lost" }, { turn_id: "t0" })], has_more: false, next_before: null } as never);
    expect(paged.tasks[0]?.lost).toBeUndefined();
    expect(taskRow(paged)).toMatchObject({ canStop: true });
  });

  it("placed in its parent turn: a task whose start is not held, or came after the turn's end, goes after the turn's last item", () => {
    const body = bodyOf("default");
    const msgs = [started(1), said(2, "go"), said(3, "done", "assistant"), ended(4), started(5, "t2"), frame("message.completed", 6, { id: "m6", kind: "user", text: "next" }, { turn_id: "t2" })];
    const s = state(snapshotFrame({ ...body, messages: msgs as never, plan: null, state: "idle", open_turn: null, tasks: [{ task_id: "bg", kind: "background", status: "running", parent_turn_id: "t1", title: "Watch" }] }));
    expect(rowsOf(s).map((row) => row.kind)).toEqual(["user", "assistant", "task", "user"]);
    // Its first update arrives later, in another turn's stretch: it stays in its own turn.
    const later = reduceAll(state(caps(true), ...msgs), [task(7, "running")]).state;
    expect(rowsOf(later).map((row) => row.kind)).toEqual(["user", "assistant", "task", "user"]);
    // Its turn not loaded: at its first update.
    const orphan = state(caps(true), started(5, "t2"), frame("message.completed", 6, { id: "m6", kind: "user", text: "next" }, { turn_id: "t2" }), task(7, "running", { parent_turn_id: "t0" }));
    expect(rowsOf(orphan).map((row) => row.kind)).toEqual(["user", "task"]);
  });

  it("a second device: the same events give the same rows", () => {
    const list = [caps(true), started(1), task(2, "running"), tool(3, "sub", { task_id: "a1" })];
    expect(rowsOf(state(...list))).toEqual(rowsOf(state(...list)));
  });
});

describe("when Stop is offered (each guard)", () => {
  const base: TaskInfo = { task_id: "a1", kind: "subagent", status: "running", seq: 1 };
  const up = { caps: { steer: false, plan_mode: false, rollback: false, fork: false, stop_task: true, options: [] }, phase: "running" as const };
  it("only for a running task, where the session allows stop_task, the task allows it, and the session is up", () => {
    expect(stopOffered(base, up)).toBe(true);
    expect(stopOffered({ ...base, can_stop: true }, up)).toBe(true);
    for (const status of ["completed", "failed", "stopped"] as const) expect(stopOffered({ ...base, status }, up)).toBe(false);
    expect(stopOffered(base, { ...up, caps: { ...up.caps, stop_task: false } })).toBe(false);
    expect(stopOffered(base, { ...up, caps: null })).toBe(false);
    expect(stopOffered({ ...base, can_stop: false }, up)).toBe(false);
    for (const ended of ["agent_down", "parked", "closed"] as const) expect(stopOffered(base, { ...up, phase: ended })).toBe(false);
    expect(stopOffered(base, { ...up, phase: "idle" })).toBe(true);
  });

  it("a running task in a session that ended shows ended, not running", () => {
    const s = state(caps(true), started(1), task(2, "running"), phase(3, "agent_down"));
    const row = taskRow(s);
    expect(row).toMatchObject({ sessionEnded: true, canStop: false });
    expect(row?.kind === "task" && shownStatus(row)).toBe("ended");
  });

  it("elapsed time: to now while it runs, to its end once it ended, none without a start", () => {
    expect(elapsed({ ...base, startedAt: 100 }, 130)).toBe(30);
    expect(elapsed({ ...base, status: "completed", startedAt: 100, endedAt: 112 }, 999)).toBe(12);
    expect(elapsed(base, 130)).toBeNull();
    expect(taskAnchors({ tasks: [], items: [], caps: null, phase: null })).toEqual([]);
  });
});

/** The session view over a running subagent. */
async function withTask(over: { stop?: boolean; status?: string } = {}) {
  const t = setup();
  const body = bodyOf("default");
  const head = body.head;
  await settle(() =>
    void t.transport.last.send(
      snapshotFrame({ ...body, messages: [], plan: null, tasks: [], state: "running", open_turn: "t1", caps: { ...(body.caps as NonNullable<typeof body.caps>), stop_task: over.stop ?? true } }),
      frame("session.state", 0, { state: "running", live: [], pending: [], head, epoch: 0 }),
      started(head + 1),
      said(head + 2, "Count slowly"),
      task(head + 3, over.status ?? "running"),
      tool(head + 4, "sub", { task_id: "a1" }),
    ),
  );
  return { ...t, head };
}
const rowEl = (t: { el: HTMLElement }) => q(t.el, "[data-task]") as HTMLElement;
const stopBtn = (t: { el: HTMLElement }) => q(rowEl(t), "[data-stop] button") as HTMLButtonElement | null;
const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));
const press = (el: Element | null) =>
  settle(() => {
    el?.dispatchEvent(new MouseEvent("pointerdown", { bubbles: true, button: 0 }));
    el?.dispatchEvent(new MouseEvent("click", { bubbles: true, detail: 1 }));
  });

describe("a task row, drawn", () => {
  it("says its name, kind, status and steps; open while it runs", async () => {
    const t = await withTask();
    const header = q(rowEl(t), "button[aria-expanded]") as HTMLElement;
    expect(text(header)).toMatch(/^Read the notes Subagent · \S+.* · 1 step Running$/);
    expect(header.getAttribute("aria-expanded")).toBe("true");
    expect(text(q(rowEl(t), ".sv-collapse"))).toContain("Read sub");
    expect(q(rowEl(t), ".sv-spin")).not.toBeNull();
  });

  it("closes once it ends, with no Stop; a person's own toggle wins", async () => {
    const t = await withTask();
    await settle(() => void t.transport.last.send(task(t.head + 5, "completed")));
    const header = q(rowEl(t), "button[aria-expanded]") as HTMLElement;
    expect(header.getAttribute("aria-expanded")).toBe("false");
    expect(text(header)).toContain("Done");
    expect(stopBtn(t)).toBeNull();
    await click(header);
    expect(header.getAttribute("aria-expanded")).toBe("true");
  });

  it("cuts a 5 MB title to a name's length, in the row and in Stop's name", async () => {
    const t = await withTask();
    await settle(() => void t.transport.last.send(task(t.head + 5, "running", { title: "T".repeat(5_000_000) })));
    const shown = text(q(rowEl(t), '[data-untrusted="task-title"]'));
    expect(shown.length).toBe(NAME_SHOWN + 1);
    expect(shown.endsWith("…")).toBe(true);
    expect((stopBtn(t)?.getAttribute("aria-label") ?? "").length).toBeLessThan(NAME_SHOWN + 10);
  });

  it("a new step of a task shows in its row though the task itself did not change", async () => {
    const t = await withTask();
    await settle(() => void t.transport.last.send(tool(t.head + 5, "sub2", { task_id: "a1", summary: "Read the second file" })));
    expect(text(q(rowEl(t), ".sv-collapse"))).toContain("Read the second file");
  });

  it("draws an untrusted title as text, cut by the row", async () => {
    const t = await withTask();
    await settle(() => void t.transport.last.send(task(t.head + 5, "running", { title: '<b onclick="x()">bold</b>' })));
    expect(q(rowEl(t), "b")).toBeNull();
    expect(text(q(rowEl(t), '[data-untrusted="task-title"]'))).toBe('<b onclick="x()">bold</b>');
  });

  it("a row that cannot be drawn says so, and the rest stays", async () => {
    const t = await withTask();
    await settle(() => void t.transport.last.send(task(t.head + 5, "running", { title: { not: "text" } })));
    expect(text(q(t.el, '[data-row-kind="task"] [data-row="failed"]'))).toBe("This item could not be shown.");
    expect(text(q(t.el, '[data-row-kind="user"]'))).toContain("Count slowly");
  });

  it("no Stop where the session cannot stop a task", async () => {
    const t = await withTask({ stop: false });
    expect(stopBtn(t)).toBeNull();
  });
});

describe("Stop", () => {
  const ok = () => ({ status: 200, body: { ok: true, receipt: "accepted" } });

  it("asks twice: the first press arms, a quick second press does nothing, a press after the wait sends one stop_task", async () => {
    const t = await withTask();
    t.transport.on("/command", ok, "POST");
    expect(stopBtn(t)?.getAttribute("aria-label")).toBe("Stop Read the notes");
    await press(stopBtn(t));
    expect(text(stopBtn(t))).toBe("Press again to stop");
    expect(text(q(rowEl(t), '[role="status"]'))).toContain("what it has not finished is lost");
    await press(stopBtn(t)); // too soon: the settle wait
    expect(t.transport.posts("/command")).toEqual([]);
    await settle(() => wait(STOP_SETTLE_MS + 80));
    await press(stopBtn(t));
    expect(t.transport.posts("/command")).toEqual([{ op: "stop_task", task_id: "a1", command_id: "id1" }]);
    expect(text(stopBtn(t))).toBe("Stopping");
    expect(stopBtn(t)?.getAttribute("aria-disabled")).toBe("true");
    await press(stopBtn(t));
    expect(t.transport.posts("/command")).toHaveLength(1);
    // The task ends: its Stop goes.
    await settle(() => void t.transport.last.send(task(t.head + 5, "stopped")));
    expect(stopBtn(t)).toBeNull();
    expect(text(q(rowEl(t), "button[aria-expanded]"))).toContain("Stopped");
  });

  it("a bare click (a screen reader's) inside the wait does not count; one after it does", async () => {
    const t = await withTask();
    t.transport.on("/command", ok, "POST");
    await settle(() => stopBtn(t)?.click());
    expect(stopBtn(t)?.getAttribute("data-armed")).toBe("true");
    await settle(() => stopBtn(t)?.click());
    expect(t.transport.posts("/command")).toEqual([]);
    await settle(() => wait(STOP_SETTLE_MS + 80));
    await settle(() => stopBtn(t)?.click());
    expect(t.transport.posts("/command")).toHaveLength(1);
  });

  it("a pointer that went down on Stop before it was armed does not count after", async () => {
    const t = await withTask();
    t.transport.on("/command", ok, "POST");
    // Down on Stop, let go elsewhere: no click. Then the keyboard arms it.
    await settle(() => stopBtn(t)?.dispatchEvent(new MouseEvent("pointerdown", { bubbles: true, button: 0 })));
    await settle(() => stopBtn(t)?.click());
    expect(stopBtn(t)?.getAttribute("data-armed")).toBe("true");
    await settle(() => wait(STOP_SETTLE_MS + 80));
    // A click whose pointer went down somewhere else (a drag ending on it) is not the press that went down before.
    await settle(() => stopBtn(t)?.dispatchEvent(new MouseEvent("click", { bubbles: true, detail: 1 })));
    expect(t.transport.posts("/command")).toEqual([]);
  });

  it("a click whose pointer went down somewhere else is no press", async () => {
    const t = await withTask();
    await settle(() => stopBtn(t)?.dispatchEvent(new MouseEvent("click", { bubbles: true, detail: 1 })));
    expect(stopBtn(t)?.getAttribute("data-armed")).toBeNull();
    expect(text(stopBtn(t))).toBe("Stop");
  });

  it("taken, then refused by the agent: the reason shows and Stop is offered again", async () => {
    const t = await withTask();
    t.transport.on("/command", ok, "POST");
    await press(stopBtn(t));
    await settle(() => wait(STOP_SETTLE_MS + 80));
    await press(stopBtn(t));
    expect(text(stopBtn(t))).toBe("Stopping");
    await settle(() => void t.transport.last.send(frame("command.result", t.head + 5, { op: "stop_task", ok: false, note: "claude refused stop_task: no such task" }, { command_id: "id1" })));
    expect(text(q(rowEl(t), '[role="status"]'))).toBe("Not stopped: claude refused stop_task: no such task");
    expect(text(stopBtn(t))).toBe("Stop");
    expect(stopBtn(t)?.getAttribute("aria-disabled")).toBeNull();
  });

  it("taken, then rejected by the hub: the reason shows", async () => {
    const t = await withTask();
    t.transport.on("/command", ok, "POST");
    await press(stopBtn(t));
    await settle(() => wait(STOP_SETTLE_MS + 80));
    await press(stopBtn(t));
    await settle(() => void t.transport.last.send(frame("command.receipt", t.head + 5, { status: "rejected", reason: "unsupported", op: "stop_task" }, { command_id: "id1" })));
    expect(text(q(rowEl(t), '[role="status"]'))).toBe("Not stopped: unsupported");
    expect(text(stopBtn(t))).toBe("Stop");
  });

  it("a result for another command changes nothing", async () => {
    const t = await withTask();
    t.transport.on("/command", ok, "POST");
    await press(stopBtn(t));
    await settle(() => wait(STOP_SETTLE_MS + 80));
    await press(stopBtn(t));
    await settle(() => void t.transport.last.send(frame("command.result", t.head + 5, { op: "set_option", ok: false, note: "no" }, { command_id: "other" })));
    expect(text(stopBtn(t))).toBe("Stopping");
  });

  it("Cancel disarms it", async () => {
    const t = await withTask();
    await press(stopBtn(t));
    await click(button(rowEl(t), "Cancel"));
    expect(text(stopBtn(t))).toBe("Stop");
    expect(t.transport.posts("/command")).toEqual([]);
  });

  it("a refusal says why and offers Stop again", async () => {
    const t = await withTask();
    t.transport.on("/command", () => ({ status: 409, body: { error: { code: "not_kept", message: "this session is not run by a session keeper" } } }), "POST");
    await press(stopBtn(t));
    await settle(() => wait(STOP_SETTLE_MS + 80));
    await press(stopBtn(t));
    expect(text(q(rowEl(t), '[role="status"]'))).toContain("Not stopped:");
    expect(text(stopBtn(t))).toBe("Stop");
  });

  it("stopped on another device: the arm here goes with the row's Stop", async () => {
    const t = await withTask();
    await press(stopBtn(t));
    expect(stopBtn(t)?.getAttribute("data-armed")).toBe("true");
    await settle(() => void t.transport.last.send(task(t.head + 5, "stopped")));
    expect(stopBtn(t)).toBeNull();
    expect(all(rowEl(t), "[data-stop]")).toHaveLength(0);
  });

  it("the session ending takes Stop away and says the task ended with it", async () => {
    const t = await withTask();
    await settle(() => void t.transport.last.send(frame("session.state", t.head + 5, { state: "agent_down" })));
    expect(stopBtn(t)).toBeNull();
    expect(text(q(rowEl(t), "button[aria-expanded]"))).toContain("Ended with the session");
  });

  it("offline: Stop does nothing and says why", async () => {
    const t = await withTask();
    await settle(() => t.environment.goOffline());
    await press(stopBtn(t));
    expect(stopBtn(t)?.getAttribute("aria-disabled")).toBe("true");
    expect(text(stopBtn(t))).toBe("Stop");
    expect(t.transport.posts("/command")).toEqual([]);
  });
});

describe("elapsed time ticks while it runs", () => {
  afterEach(() => vi.useRealTimers());

  function Host({ row, clock }: { row: Extract<Row, { kind: "task" }>; clock: () => number }) {
    const toggles = useToggles();
    return <TaskRow clock={clock} row={row} store={null as never} toggles={toggles} />;
  }

  it("each second, and stops once it ended", () => {
    vi.useFakeTimers();
    let now = T0 + 10;
    const s = state(caps(false), started(1), task(10, "running"));
    const row = taskRow(s) as Extract<Row, { kind: "task" }>;
    const host = document.createElement("div");
    const root = createRoot(host);
    act(() => root.render(<Host clock={() => now} row={row} />));
    expect(text(host)).toContain("under 1s");
    now += 5;
    act(() => vi.advanceTimersByTime(1000));
    expect(text(host)).toContain("Subagent · 5s");
    const done = taskRow(reduceAll(s, [task(20, "completed")]).state) as Extract<Row, { kind: "task" }>;
    act(() => root.render(<Host clock={() => now} row={done} />));
    now += 100;
    act(() => vi.advanceTimersByTime(3000));
    expect(text(host)).toContain("Subagent · 10s");
    act(() => root.unmount());
  });
});
