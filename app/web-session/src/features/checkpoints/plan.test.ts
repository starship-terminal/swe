import { describe, expect, it } from "vitest";

import type { ChangedFile, ChangeSet, CheckpointInfo, TimelineItem } from "../../core";
import { changeSetOfTurn, checkpointHead, checkpointLoaded, checkpointOfTurn, restorePlan } from "./plan";

const cp = (id: string, seq: number, turn?: string, extra: Partial<CheckpointInfo> = {}): CheckpointInfo => ({
  checkpoint_id: id,
  seq,
  ts: 1,
  ...(turn === undefined ? {} : { turn_id: turn }),
  ...extra,
});
const file = (path: string, from: string | undefined, to: string | undefined, extra: Partial<ChangedFile> = {}): ChangedFile => ({
  path,
  kind: from === undefined ? "add" : to === undefined ? "delete" : "modify",
  ...(from === undefined ? {} : { from }),
  ...(to === undefined ? {} : { to }),
  ...extra,
});
const set = (seq: number, files: ChangedFile[], extra: Partial<ChangeSet> = {}): ChangeSet => ({ seq, ts: 1, cause: "turn", files, ...extra });
const held = (checkpoints: CheckpointInfo[], changeSets: ChangeSet[], items: TimelineItem[] = []) => ({ checkpoints, changeSets, items });

describe("restorePlan", () => {
  it("puts back, removes and brings back what the turns after the checkpoint changed", () => {
    const c1 = cp("c1", 10, "t1");
    const plan = restorePlan(
      held([c1], [set(12, [file("a.txt", "A0", "A1"), file("new.py", undefined, "N1"), file("old.md", "O0", undefined)], { turnId: "t1" })]),
      c1,
    );
    expect(plan.files).toEqual([
      { path: "a.txt", action: "put_back" },
      { path: "new.py", action: "remove" },
      { path: "old.md", action: "bring_back" },
    ]);
    expect(plan).toMatchObject({ checkpointId: "c1", at: 12, conflicts: [], big: [], complete: true, unlisted: 0 });
  });

  it("follows a path across turns: first from, last to; a path changed back is left out", () => {
    const c1 = cp("c1", 10, "t1");
    const c2 = cp("c2", 20, "t2");
    const sets = [
      set(12, [file("a", "A0", "A1"), file("b", "B0", "B1")], { turnId: "t1" }),
      set(22, [file("a", "A1", "A2"), file("b", "B1", "B0")], { turnId: "t2" }),
    ];
    expect(restorePlan(held([c1, c2], sets), c1).files).toEqual([{ path: "a", action: "put_back" }]);
    // From the second checkpoint only the second turn counts.
    expect(restorePlan(held([c1, c2], sets), c2).files.map((f) => f.path)).toEqual(["a", "b"]);
  });

  it("names a path changed between turns as a conflict", () => {
    const c1 = cp("c1", 10, "t1");
    const sets = [set(12, [file("a", "A0", "A1")], { turnId: "t1" }), set(22, [file("a", "PERSON", "A2")], { turnId: "t2" })];
    const plan = restorePlan(held([c1], sets), c1);
    expect(plan.conflicts).toEqual(["a"]);
  });

  it("names a file too large to keep a copy of", () => {
    const c1 = cp("c1", 10, "t1");
    expect(restorePlan(held([c1], [set(12, [file("big.bin", "X0", "X1", { big: true })])]), c1).big).toEqual(["big.bin"]);
  });

  it("is incomplete when a change set did not list every file", () => {
    const c1 = cp("c1", 10, "t1");
    const plan = restorePlan(held([c1], [set(12, [file("a", "A0", "A1")], { more: 7 })]), c1);
    expect(plan).toMatchObject({ complete: false, unlisted: 7 });
  });

  it("counts a restore's change set, so an undo puts back what the restore changed", () => {
    const pre = cp("pre", 30);
    const plan = restorePlan(held([pre], [set(31, [file("a", "A2", "A0")], { cause: "restore", checkpointId: "c1" })]), pre);
    expect(plan.files).toEqual([{ path: "a", action: "put_back" }]);
  });

  it("ignores change sets from before the checkpoint", () => {
    const c2 = cp("c2", 20, "t2");
    expect(restorePlan(held([c2], [set(12, [file("a", "A0", "A1")])]), c2).files).toEqual([]);
  });
});

describe("checkpointHead", () => {
  it("is the newest checkpoint, restore or change event held", () => {
    const item = { kind: "checkpoint", what: "restored", seq: 50, ts: 1, checkpointId: "x" } as TimelineItem;
    expect(checkpointHead(held([cp("c1", 10, "t1", { restoredSeq: 40 })], [set(30, [])]))).toBe(40);
    expect(checkpointHead(held([cp("c1", 10)], [set(30, [])], [item]))).toBe(50);
    expect(checkpointHead(held([], []))).toBe(0);
  });
});

describe("lookups", () => {
  it("finds a turn's checkpoint and change set, the newest when an id repeats, and never a restore's", () => {
    const list = [cp("c1", 10, "t1"), cp("c9", 90, "t1")];
    expect(checkpointOfTurn(list, "t1")?.checkpoint_id).toBe("c9");
    expect(checkpointOfTurn(list, "t2")).toBeUndefined();
    const sets = [set(12, [], { turnId: "t1" }), set(13, [], { turnId: "t1", cause: "restore" })];
    expect(changeSetOfTurn(sets, "t1")?.seq).toBe(12);
  });

  it("knows whether the checkpoint's own event is in the loaded timeline", () => {
    const items = [{ kind: "checkpoint", what: "created", seq: 10, ts: 1, checkpointId: "c1" }] as TimelineItem[];
    expect(checkpointLoaded({ items }, "c1")).toBe(true);
    expect(checkpointLoaded({ items }, "c2")).toBe(false);
  });
});
