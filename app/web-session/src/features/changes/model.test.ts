import { describe, expect, it } from "vitest";

import type { ChangeSet } from "../../core";
import { cutPath, FILES_SHOWN, PATH_CHARS, setLabel, viewOf } from "./model";

const set = (files: ChangeSet["files"], extra: Partial<ChangeSet> = {}): ChangeSet => ({ seq: 1, ts: 1, files, ...extra });

describe("viewOf", () => {
  it("groups files by folder, the top folder first, in path order, with totals", () => {
    const view = viewOf(
      set([
        { path: "src/b.ts", kind: "modify", added: 2, removed: 1 },
        { path: "README.md", kind: "add", added: 5 },
        { path: "src/a.ts", kind: "delete", removed: 4 },
        { path: "docs/x.md", kind: "modify" },
      ]),
    );
    expect(view.groups.map((g) => [g.folder, g.files.map((f) => f.path)])).toEqual([
      ["", ["README.md"]],
      ["docs", ["docs/x.md"]],
      ["src", ["src/a.ts", "src/b.ts"]],
    ]);
    expect(view).toMatchObject({ files: 4, added: 7, removed: 5, hidden: 0 });
  });

  it("draws at most FILES_SHOWN files and counts the rest with the keeper's own count", () => {
    const files = Array.from({ length: FILES_SHOWN + 5 }, (_, i) => ({ path: `f${i}`, kind: "add" as const }));
    const view = viewOf(set(files, { more: 10 }));
    expect(view.groups.flatMap((g) => g.files)).toHaveLength(FILES_SHOWN);
    expect(view).toMatchObject({ files: FILES_SHOWN + 15, hidden: 15 });
  });
});

describe("cutPath", () => {
  it("keeps short paths and cuts long ones from the front", () => {
    expect(cutPath("a/b.txt")).toBe("a/b.txt");
    const long = "x/".repeat(400) + "name.txt";
    const cut = cutPath(long);
    expect(cut).toHaveLength(PATH_CHARS);
    expect(cut.endsWith("name.txt")).toBe(true);
  });
});

describe("setLabel", () => {
  it("names a turn by what was asked, and a restore as one", () => {
    const turns = [{ id: "t1", text: "  fix   the\nbug  " }];
    expect(setLabel(set([], { turnId: "t1", cause: "turn" }), turns, 3)).toBe("Turn 3: fix the bug");
    expect(setLabel(set([], { turnId: "t2" }), turns, 4)).toBe("Turn 4");
    expect(setLabel(set([], { cause: "restore" }), turns, 0)).toBe("A restore");
    expect(setLabel(set([], { turnId: "t1" }), [{ id: "t1", text: "y".repeat(80) }], 1)).toHaveLength("Turn 1: ".length + 48);
  });
});
