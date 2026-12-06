// The reducer keeps every change set (G19): from the stream, a snapshot's messages and older pages, each once.
import { describe, expect, it } from "vitest";

import { emptySession, reduce, reduceAll, type Frame, type SessionState } from "../../core";
import { applyHistory } from "../../core/reducer";
import { loadFixture } from "../../core/test-support";

const K = "claude:session-1";
const changes = (seq: number, path: string, extra: object = {}): Frame =>
  ({ v: 2, type: "changes.updated", session: K, seq, ts: 1, turn_id: `t${seq}`, data: { files: [{ path, kind: "add", to: "X" }], cause: "turn", ...extra } }) as unknown as Frame;

const run = (frames: Frame[], from: SessionState = emptySession()) => reduceAll(from, frames).state;

describe("change sets", () => {
  it("keeps each one by seq, once, in order, and the last as `changes`", () => {
    const s = run([changes(5, "a"), changes(9, "b"), changes(5, "a"), changes(7, "c")]);
    expect(s.changeSets.map((c) => [c.seq, c.turnId, c.files[0]?.path])).toEqual([
      [5, "t5", "a"],
      [7, "t7", "c"],
      [9, "t9", "b"],
    ]);
    expect(s.changes?.[0]?.path).toBe("b");
  });

  it("are read from a snapshot's messages and from an older page", () => {
    const fixture = loadFixture("default");
    const snapshot = fixture.connections[0]?.frames[0] as Frame;
    const base = reduce(emptySession(), snapshot).state;
    const body = (snapshot as { data: { messages: Frame[] } }).data;
    const inSnapshot = body.messages.filter((m) => m.type === "changes.updated").length;
    expect(base.changeSets).toHaveLength(inSnapshot);
    const paged = applyHistory(base, { session: K, messages: [changes(2, "old")], has_more: false, next_before: null } as never);
    expect(paged.changeSets.map((c) => c.seq)).toContain(2);
    // The same page again adds nothing.
    expect(applyHistory(paged, { session: K, messages: [changes(2, "old")], has_more: false, next_before: null } as never).changeSets).toEqual(paged.changeSets);
  });

  it("carries the undo id of a restore onto its checkpoint, and a skipped checkpoint's mark", () => {
    const s = run([
      { v: 2, type: "checkpoint.created", session: K, seq: 3, ts: 1, turn_id: "t1", data: { checkpoint_id: "c1", files: 2 } },
      { v: 2, type: "checkpoint.created", session: K, seq: 4, ts: 1, turn_id: "t2", data: { checkpoint_id: "c2", skipped: true, note: "No checkpoint" } },
      { v: 2, type: "checkpoint.restored", session: K, seq: 8, ts: 1, data: { checkpoint_id: "c1", files: 1, undo_id: "pre" } },
    ] as unknown as Frame[]);
    expect(s.checkpoints.map((c) => [c.checkpoint_id, c.restoredSeq, c.undoId, c.skipped])).toEqual([
      ["c1", 8, "pre", undefined],
      ["c2", undefined, undefined, true],
    ]);
  });
});

describe("a restore in the timeline", () => {
  it("makes a run of its own, so the turn before keeps its own time", async () => {
    const { buildRows } = await import("../../session/model");
    const s = run([
      { v: 2, type: "turn.started", session: K, seq: 1, ts: 100, turn_id: "t1", data: {} },
      { v: 2, type: "checkpoint.created", session: K, seq: 2, ts: 100, turn_id: "t1", data: { checkpoint_id: "c1", files: 1 } },
      { v: 2, type: "thinking.completed", session: K, seq: 3, ts: 110, turn_id: "t1", data: { id: "th", text: "hm" } },
      { v: 2, type: "turn.ended", session: K, seq: 4, ts: 112, turn_id: "t1", data: { status: "completed" } },
      { v: 2, type: "checkpoint.created", session: K, seq: 5, ts: 900, data: { checkpoint_id: "pre", files: 1, note: "Saved before a restore" } },
      { v: 2, type: "checkpoint.restored", session: K, seq: 6, ts: 901, data: { checkpoint_id: "c1", files: 1, undo_id: "pre" } },
      { v: 2, type: "turn.started", session: K, seq: 7, ts: 1000, turn_id: "t2", data: {} },
      { v: 2, type: "thinking.completed", session: K, seq: 8, ts: 1005, turn_id: "t2", data: { id: "th2", text: "hm" } },
    ] as unknown as Frame[]);
    const groups = buildRows(s, []).filter((r) => r.kind === "work");
    expect(groups.map((g) => [g.turnId, g.entries.map((e) => e.seq), g.span])).toEqual([
      ["t1", [2, 3], 10],
      [undefined, [5, 6], 1],
      ["t2", [8], null],
    ]);
  });
});
