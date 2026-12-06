// The changes panel and Restore, drawn by the real session view over a real store (G19).
import { afterEach, describe, expect, it, vi } from "vitest";

import type { Frame } from "../../core";
import { loadFixture } from "../../core/test-support";
import { all, button, click, frame, play, q, settle, setup, text } from "../../session/test-harness";

type T = ReturnType<typeof setup>;

const FILES = [
  { path: "a.txt", kind: "modify", from: "A0", to: "A1", added: 2, removed: 1, diff: "--- a/a.txt\n+++ b/a.txt\n@@ -1,2 +1,3 @@\n one\n-two\n+TWO\n+three" },
  { path: "src/new.py", kind: "add", to: "N1", added: 1, removed: 0, diff: "--- /dev/null\n+++ b/src/new.py\n@@ -0,0 +1 @@\n+x = 1" },
  { path: "old.md", kind: "delete", from: "O0", added: 0, removed: 0 },
];

const turn = (n: number, files: unknown[], cp: Record<string, unknown> = { checkpoint_id: `cp-${n}`, files: 3 }): Frame[] => {
  const t = `t${n}`;
  const base = n * 10;
  return [
    frame("turn.started", base, {}, { turn_id: t }),
    frame("session.state", base + 1, { state: "running" }),
    frame("checkpoint.created", base + 2, cp, { turn_id: t }),
    frame("turn.ended", base + 3, { status: "completed" }, { turn_id: t }),
    ...(files.length > 0 ? [frame("changes.updated", base + 4, { files, cause: "turn", checkpoint_id: cp["checkpoint_id"] }, { turn_id: t })] : []),
    frame("session.state", base + 5, { state: "idle" }),
  ];
};

async function scenario(over: { features?: string[]; files?: unknown[]; cp?: Record<string, unknown> } = {}): Promise<T> {
  const t = setup();
  t.transport.on("/v1/status", () => ({ status: 200, body: { ok: true, features: over.features ?? ["sync_v2", "checkpoint_restore"], boot_id: "boot-1" } }), "GET");
  await play(t, "default");
  await settle(() => void t.transport.last.send(...turn(9, over.files ?? FILES, over.cp)));
  return t;
}

const footerOf = (t: T) => all(t.el, "[data-row=footer]").at(-1) as HTMLElement;
const panel = (t: T) => q(t.el, "[data-changes]") as HTMLElement | null;
const wait = (ms: number) => settle(() => new Promise((resolve) => setTimeout(resolve, ms)));
const restoreButton = (t: T) => button(panel(t) as HTMLElement, "Restore 3 files") as HTMLButtonElement;

afterEach(() => vi.unstubAllGlobals());

describe("the turn footer", () => {
  it("counts what the keeper measured and opens the changes panel on it", async () => {
    const t = await scenario();
    const changes = q(footerOf(t), "[data-footer=changes]") as HTMLElement;
    expect(text(changes)).toBe("3 files +3 −1");
    await click(changes);
    expect(panel(t)?.dataset["changes"]).toBe("panel");
    expect(text(q(panel(t) as HTMLElement, "[data-summary]"))).toBe("3 files +3 −1");
    const files = all(panel(t) as HTMLElement, "button[data-file]");
    expect(files.map((b) => b.getAttribute("aria-label"))).toEqual([
      "Changed: a.txt, 2 lines added, 1 removed",
      "Deleted: old.md, 0 lines added, 0 removed",
      "Added: src/new.py, 1 lines added, 0 removed",
    ]);
    await click(files[0]);
    const lines = all(panel(t) as HTMLElement, "pre code span").map(text);
    expect(lines).toContain("+TWO");
    expect(lines).toContain("-two");
    await click(files[1]);
    expect(text(panel(t))).toContain("too long to show here");
  });

  it("offers no Restore when the hub does not list checkpoint_restore", async () => {
    const t = await scenario({ features: ["sync_v2"] });
    expect(q(footerOf(t), "[data-footer=restore]")).toBeNull();
    expect(q(footerOf(t), "[data-footer=changes]")).not.toBeNull();
  });

  it("says why a turn has no checkpoint", async () => {
    const t = await scenario({ cp: { checkpoint_id: "cp-9", skipped: true, note: "No checkpoint: this folder has more than 50,000 files." } });
    expect(text(q(footerOf(t), "[data-footer=skipped]"))).toBe("No checkpoint: this folder has more than 50,000 files.");
    expect(q(footerOf(t), "[data-footer=restore]")).toBeNull();
  });

  it("offers no Restore while a turn runs", async () => {
    const t = await scenario();
    expect(q(footerOf(t), "[data-footer=restore]")).not.toBeNull();
    await settle(() => void t.transport.last.send(frame("turn.started", 100, {}, { turn_id: "t10" }), frame("session.state", 101, { state: "running" })));
    expect(all(t.el, "[data-footer=restore]")).toEqual([]);
    await click(q(t.el, "[data-footer=changes]"));
    const open = button(panel(t) as HTMLElement, "Restore to before this turn") as HTMLButtonElement;
    expect(open.disabled).toBe(true);
    expect(text(panel(t))).toContain("Wait for the turn to end.");
  });
});

describe("Restore", () => {
  it("asks twice, names every file, settles before the second press, and posts once with at and files", async () => {
    const t = await scenario();
    t.transport.on("/restore", () => ({ status: 200, body: { ok: true, receipt: "accepted", command_id: "x" } }), "POST");
    await click(q(footerOf(t), "[data-footer=restore]"));
    const group = q(panel(t) as HTMLElement, "[data-restore]") as HTMLElement;
    expect(group.dataset["restore"]).toBe("settling");
    expect(all(group, "li").map(text)).toEqual(["Put back a.txt", "Bring back old.md", "Remove src/new.py"]);
    expect(text(group)).toContain("The conversation stays as it is");
    expect(restoreButton(t).disabled).toBe(true);
    expect(text(q(group, "[data-status]"))).toBe("One moment, then press again.");
    await wait(150);
    expect(restoreButton(t).disabled).toBe(true);
    await wait(410);
    expect(restoreButton(t).disabled).toBe(false);
    // A click from a pointer that went down elsewhere is no press of it.
    await settle(() => restoreButton(t).dispatchEvent(new MouseEvent("click", { bubbles: true, detail: 1 })));
    expect(t.transport.posts("/restore")).toEqual([]);
    // The same button pressed twice (a double click): one post.
    const press = restoreButton(t);
    await settle(() => {
      press.click();
      press.click();
    });
    const posts = t.transport.posts("/restore");
    expect(posts).toHaveLength(1);
    expect(posts[0]).toMatchObject({ checkpoint_id: "cp-9", at: 94, files: 3 });
    expect(button(panel(t) as HTMLElement, "Restoring")?.disabled).toBe(true);
    const commandId = posts[0]?.["command_id"] as string;
    await settle(() =>
      void t.transport.last.send(
        frame("command.receipt", 100, { status: "accepted", op: "restore" }, { command_id: commandId }),
        frame("checkpoint.restored", 101, { checkpoint_id: "cp-9", files: 3, undo_id: "cp-pre" }, { command_id: commandId }),
        frame("command.result", 102, { op: "restore", ok: true, note: "Restored 3 files." }, { command_id: commandId }),
      ),
    );
    expect(text(q(panel(t) as HTMLElement, "[data-outcome=done]"))).toBe("Restored 3 files.");
    // In the timeline the restore is a row of its own, not more work of the turn before.
    const works = all(t.el, "[data-row-kind=work]").map(text);
    expect(works.at(-1)).toContain("Restored files to a checkpoint");
    expect(works.at(-1)).not.toContain("Worked");
  });

  it("asks the hub for the result after a reconnect that skipped it", async () => {
    const t = await scenario();
    t.transport.on("/restore", () => ({ status: 200, body: { ok: true, receipt: "accepted", command_id: "x" } }), "POST");
    await click(q(footerOf(t), "[data-footer=restore]"));
    await wait(560);
    await click(restoreButton(t));
    const commandId = t.transport.posts("/restore")[0]?.["command_id"] as string;
    expect(q(panel(t) as HTMLElement, "[data-restore=waiting]")).not.toBeNull();
    t.transport.on(`/commands/${commandId}`, () => ({
      status: 200,
      body: { ok: true, command_id: commandId, op: "restore", receipt: "accepted", result: { ok: true, note: "Restored 3 files." } },
    }));
    // The stream drops; the next one catches up through a snapshot, which carries no command results.
    const fixture = loadFixture("default");
    await settle(() => void t.transport.last.end({ kind: "closed" }));
    await settle(() => t.timers.advance(60_000));
    const recorded = fixture.connections[0]?.frames[0] as unknown as { data: Record<string, unknown> & { messages: Frame[] } };
    const messages = [...recorded.data.messages, ...turn(9, FILES).filter((f) => f.type !== "session.state")];
    const snapshot = { ...recorded, data: { ...recorded.data, head: 99, state: "idle", open_turn: null, messages } } as unknown as Frame;
    const state = frame("session.state", 0, { state: "idle", live: [], pending: [], head: 99, epoch: 0 });
    await settle(() => void t.transport.last.send(snapshot, state));
    expect(text(q(panel(t) as HTMLElement, "[data-outcome=done]"))).toBe("Restored 3 files.");
  });

  it("shows the keeper's refusal in its own words and changes nothing else", async () => {
    const t = await scenario();
    const why = "Nothing was restored: 1 file changed outside the agent's turns: notes.md.";
    t.transport.on("/restore", () => ({ status: 409, body: { ok: false, error: { code: "restore_refused", message: why } } }), "POST");
    await click(q(footerOf(t), "[data-footer=restore]"));
    await wait(560);
    await click(restoreButton(t));
    expect(text(q(panel(t) as HTMLElement, "[data-outcome=failed]"))).toBe(why);
  });

  it("closes the confirm when the files change while it is open", async () => {
    const t = await scenario();
    await click(q(footerOf(t), "[data-footer=restore]"));
    await settle(() =>
      void t.transport.last.send(frame("changes.updated", 98, { files: [FILES[0]], cause: "restore", checkpoint_id: "cp-9" })),
    );
    expect(q(panel(t) as HTMLElement, "[data-outcome=stale]")).not.toBeNull();
    expect(button(panel(t) as HTMLElement, "Restore 3 files")).toBeUndefined();
    expect(t.transport.posts("/restore")).toEqual([]);
  });

  it("is not offered across a file changed between turns", async () => {
    const t = await scenario();
    // A later turn whose change to a.txt does not start where this one left it.
    await settle(() => void t.transport.last.send(...turn(11, [{ path: "a.txt", kind: "modify", from: "SOMEONE", to: "A2", added: 1, removed: 1 }])));
    const footers = all(t.el, "[data-row=footer]");
    await click(q(footers.at(-2) as HTMLElement, "[data-footer=restore]"));
    await wait(560);
    const group = q(panel(t) as HTMLElement, "[data-restore]") as HTMLElement;
    expect(text(q(group, "[data-status]"))).toContain("changed between the agent's turns (a.txt)");
    expect((all(group, "button").find((b) => text(b).startsWith("Restore ")) as HTMLButtonElement).disabled).toBe(true);
  });

  it("turns its button off when a turn starts while the confirm is open", async () => {
    const t = await scenario();
    await click(q(footerOf(t), "[data-footer=restore]"));
    await wait(560);
    await settle(() => void t.transport.last.send(frame("turn.started", 100, {}, { turn_id: "t10" }), frame("session.state", 101, { state: "running" })));
    const group = q(panel(t) as HTMLElement, "[data-restore]") as HTMLElement;
    expect(text(q(group, "[data-status]"))).toBe("Wait for the turn to end.");
    expect((all(group, "button").find((b) => text(b).startsWith("Restore ")) as HTMLButtonElement).disabled).toBe(true);
  });

  it("takes the store's gate: a session that became read-only cannot be restored", async () => {
    const t = await scenario();
    await click(q(footerOf(t), "[data-footer=restore]"));
    await wait(560);
    const row = t.store.getState().session.row ?? {};
    await settle(() => void t.transport.last.send(frame("session.row", 0, { row: { ...row, control: "read_only", control_reason: "Started in a terminal" } })));
    const group = q(panel(t) as HTMLElement, "[data-restore]") as HTMLElement;
    expect(text(q(group, "[data-status]"))).toBe("Started in a terminal");
    expect((all(group, "button").find((b) => text(b).startsWith("Restore ")) as HTMLButtonElement).disabled).toBe(true);
  });

  it("refuses without touching the network while the connection is down", async () => {
    const t = await scenario();
    await click(q(footerOf(t), "[data-footer=restore]"));
    await settle(() => void t.transport.last.end({ kind: "closed" }));
    await wait(560);
    const group = q(panel(t) as HTMLElement, "[data-restore]") as HTMLElement;
    expect((all(group, "button").find((b) => text(b).startsWith("Restore ")) as HTMLButtonElement).disabled).toBe(true);
    expect(t.transport.posts("/restore")).toEqual([]);
  });
});

describe("the panel", () => {
  it("draws paths and diff lines as text, cut to size", async () => {
    const hostile = "<img src=x onerror=alert(1)>" + "/deep".repeat(100) + ".txt";
    const t = await scenario({ files: [{ path: hostile, kind: "add", to: "H1", added: 1, removed: 0, diff: "+<b>bold</b>\n".repeat(400) }] });
    await click(q(footerOf(t), "[data-footer=changes]"));
    expect(q(panel(t) as HTMLElement, "img")).toBeNull();
    expect(q(panel(t) as HTMLElement, "b")).toBeNull();
    const folder = all(panel(t) as HTMLElement, "p span").find((s) => s.getAttribute("title") !== null) as HTMLElement;
    expect(text(folder).length).toBeLessThanOrEqual(300);
    await click(q(panel(t) as HTMLElement, "button[data-file]"));
    expect(all(panel(t) as HTMLElement, "pre code span").length).toBeLessThanOrEqual(300);
  });

  it("closes on Escape and gives focus back to what opened it", async () => {
    const t = await scenario();
    const opener = q(footerOf(t), "[data-footer=changes]") as HTMLButtonElement;
    opener.focus();
    await click(opener);
    const aside = panel(t) as HTMLElement;
    await settle(() => aside.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })));
    await wait(5);
    expect(panel(t)).toBeNull();
    expect(document.activeElement).toBe(q(footerOf(t), "[data-footer=changes]"));
  });

  it("is a sheet, a dialog, on a narrow screen", async () => {
    vi.stubGlobal("matchMedia", (query: string) => ({ matches: false, media: query, addEventListener() {}, removeEventListener() {} }));
    const t = await scenario();
    await click(q(footerOf(t), "[data-footer=changes]"));
    expect(panel(t)?.dataset["changes"]).toBe("sheet");
    expect(panel(t)?.getAttribute("role")).toBe("dialog");
    expect(panel(t)?.getAttribute("aria-modal")).toBe("true");
    // Shift+Tab from the heading the sheet opens on stays inside it.
    const heading = q(panel(t) as HTMLElement, "h2") as HTMLElement;
    expect(document.activeElement).toBe(heading);
    const inside = all(panel(t) as HTMLElement, "button:not([disabled]), select");
    await settle(() => heading.dispatchEvent(new KeyboardEvent("keydown", { key: "Tab", shiftKey: true, bubbles: true })));
    expect(document.activeElement).toBe(inside.at(-1));
    // Tab goes round inside the sheet.
    (inside.at(-1) as HTMLElement).focus();
    await settle(() => inside.at(-1)?.dispatchEvent(new KeyboardEvent("keydown", { key: "Tab", bubbles: true })));
    expect(document.activeElement).toBe(inside[0]);
  });

  it("moves between files with the arrow keys", async () => {
    const t = await scenario();
    await click(q(footerOf(t), "[data-footer=changes]"));
    const files = all(panel(t) as HTMLElement, "button[data-file]") as HTMLButtonElement[];
    files[0]?.focus();
    await settle(() => files[0]?.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true })));
    expect(document.activeElement).toBe(files[1]);
  });
});

describe("the final review's rules", () => {
  it("calls a file the keeper is not sure the agent made \"Appeared\", and a restore keeps it", async () => {
    const files = [...FILES, { path: ".env", kind: "add", to: "E1", added: 1, removed: 0, unsure: true, no_diff: "secret" }];
    const t = await scenario({ files });
    t.transport.on("/restore", () => ({ status: 200, body: { ok: true, receipt: "accepted", command_id: "x" } }), "POST");
    await click(q(footerOf(t), "[data-footer=changes]"));
    const labels = all(panel(t) as HTMLElement, "button[data-file]").map((b) => b.getAttribute("aria-label"));
    expect(labels).toContain("Appeared: .env, 1 lines added, 0 removed");
    expect(labels).toContain("Added: src/new.py, 1 lines added, 0 removed");
    await click(all(panel(t) as HTMLElement, "button[data-file]").find((b) => b.getAttribute("aria-label")?.startsWith("Appeared")));
    expect(text(panel(t))).toContain("Diff not shown for this file: its name or its content looks like it holds a secret.");
    await click(button(panel(t) as HTMLElement, "Restore to before this turn"));
    const group = q(panel(t) as HTMLElement, "[data-restore]") as HTMLElement;
    expect(all(group, "li").map(text)).toEqual(["Put back a.txt", "Bring back old.md", "Remove src/new.py"]);
    expect(text(q(group, "[data-kept]"))).toBe("Kept, since the restore cannot be sure the agent made it: .env.");
    await wait(560);
    await click(restoreButton(t));
    // The count names every file the confirm named, the kept one too.
    expect(t.transport.posts("/restore")[0]).toMatchObject({ files: 4 });
    const commandId = t.transport.posts("/restore")[0]?.["command_id"] as string;
    const note = "Restored 3 files. Kept .env: the checkpoint did not look there, so the restore cannot be sure the agent made it.";
    await settle(() =>
      void t.transport.last.send(
        frame("command.receipt", 100, { status: "accepted", op: "restore" }, { command_id: commandId }),
        frame("command.result", 101, { op: "restore", ok: true, note }, { command_id: commandId }),
      ),
    );
    expect(text(q(panel(t) as HTMLElement, "[data-outcome=done]"))).toBe(note);
  });

  it("says why there is nothing to restore instead of offering a button", async () => {
    const t = await scenario({ files: [{ path: ".env", kind: "add", to: "E1", added: 1, removed: 0, unsure: true }] });
    // The footer does not offer it; the panel says why.
    expect(q(footerOf(t), "[data-footer=restore]")).toBeNull();
    await click(q(footerOf(t), "[data-footer=changes]"));
    const nothing = q(panel(t) as HTMLElement, "[data-restore=nothing]") as HTMLElement;
    expect(text(nothing)).toContain("Nothing to restore: the restore cannot be sure the agent made the file it added");
    expect(all(panel(t) as HTMLElement, "button").filter((b) => text(b).startsWith("Restore"))).toEqual([]);
  });

  it("names why a diff is missing: the time budget, or its length", async () => {
    const t = await scenario({
      files: [
        { path: "a.txt", kind: "modify", from: "A0", to: "A1", no_diff: "budget" },
        { path: "b.txt", kind: "modify", from: "B0", to: "B1", added: 900, removed: 0, no_diff: "long" },
      ],
    });
    await click(q(footerOf(t), "[data-footer=changes]"));
    const files = all(panel(t) as HTMLElement, "button[data-file]");
    await click(files[0]);
    expect(text(panel(t))).toContain("No diff for this file: this turn changed more than could be diffed in time.");
    await click(files[1]);
    expect(text(panel(t))).toContain("The diff of this file is too long to show here.");
  });

  it("offers no Restore on a change set that does not say what each file held", async () => {
    const t = await scenario({ files: [{ path: "a.txt", kind: "modify", added: 1, removed: 1 }] });
    expect(q(footerOf(t), "[data-footer=changes]")).not.toBeNull();
    expect(q(footerOf(t), "[data-footer=restore]")).toBeNull();
  });

  it("says so when a restore the keeper took never reports back", async () => {
    const t = await scenario();
    t.transport.on("/restore", () => ({ status: 200, body: { ok: true, receipt: "accepted", command_id: "x" } }), "POST");
    await click(q(footerOf(t), "[data-footer=restore]"));
    await wait(560);
    const late: Array<() => void> = [];
    const real = globalThis.setTimeout;
    vi.stubGlobal("setTimeout", ((fn: () => void, ms?: number, ...rest: unknown[]) =>
      ms === 90_000 ? (late.push(fn), 0) : real(fn, ms, ...rest)) as typeof setTimeout);
    await click(restoreButton(t));
    expect(q(panel(t) as HTMLElement, "[data-restore=waiting]")).not.toBeNull();
    expect(late).toHaveLength(1);
    await settle(() => late[0]?.());
    expect(text(q(panel(t) as HTMLElement, "[data-outcome=late]"))).toContain("The restore has not reported back.");
  });

  it("heads a skipped checkpoint's run \"Checkpoint skipped\" with its reason", async () => {
    const t = await scenario({ cp: { checkpoint_id: "cp-9", skipped: true, note: "No checkpoint: this folder has more than 50,000 files." } });
    const works = all(t.el, "[data-row-kind=work]").map(text);
    expect(works.some((w) => w.includes("Checkpoint skipped: this folder has more than 50,000 files."))).toBe(true);
  });
});

describe("Greptile's fourth review", () => {
  const pickSet = async (t: T, seq: number) => {
    const select = q(panel(t) as HTMLElement, "select") as HTMLSelectElement;
    select.focus();
    await settle(() => {
      select.value = String(seq);
      select.dispatchEvent(new Event("change", { bubbles: true }));
    });
  };

  it("leaves a later turn's doubtful new file to the keeper, and counts it", async () => {
    const t = await scenario();
    t.transport.on("/restore", () => ({ status: 200, body: { ok: true, receipt: "accepted", command_id: "x" } }), "POST");
    await settle(() => void t.transport.last.send(...turn(11, [{ path: ".env", kind: "add", to: "E1", added: 1, removed: 0, unsure: true }])));
    const footers = all(t.el, "[data-row=footer]");
    await click(q(footers.at(-2) as HTMLElement, "[data-footer=restore]"));
    const group = q(panel(t) as HTMLElement, "[data-restore]") as HTMLElement;
    expect(all(group, "li").map(text)).toEqual(["Remove if new .env", "Put back a.txt", "Bring back old.md", "Remove src/new.py"]);
    expect(q(group, "[data-kept]")).toBeNull();
    await wait(560);
    await click(button(panel(t) as HTMLElement, "Restore 4 files"));
    expect(t.transport.posts("/restore")[0]).toMatchObject({ files: 4 });
  });

  it("does not hold a file too large in between against a restore of its ends", async () => {
    const t = await scenario({ files: [{ path: "a.txt", kind: "modify", from: "A0", to: "A1", big: true }] });
    await settle(() => void t.transport.last.send(...turn(11, [{ path: "a.txt", kind: "modify", from: "A1", to: "A2" }])));
    const footers = all(t.el, "[data-row=footer]");
    await click(q(footers.at(-2) as HTMLElement, "[data-footer=restore]"));
    await wait(560);
    expect((button(panel(t) as HTMLElement, "Restore 1 file") as HTMLButtonElement).disabled).toBe(false);
  });

  it("ends the wait on a rejected receipt with its reason", async () => {
    const t = await scenario();
    t.transport.on("/restore", () => ({ status: 202, body: { ok: true, receipt: "queued", command_id: "x" } }), "POST");
    await click(q(footerOf(t), "[data-footer=restore]"));
    await wait(560);
    await click(restoreButton(t));
    const commandId = t.transport.posts("/restore")[0]?.["command_id"] as string;
    const why = "Nothing was restored: the files changed since you looked. Look again.";
    await settle(() => void t.transport.last.send(frame("command.receipt", 100, { status: "rejected", op: "restore", reason: why }, { command_id: commandId })));
    expect(text(q(panel(t) as HTMLElement, "[data-outcome=failed]"))).toBe(why);
  });

  it("offers Undo when another event came between a restore's change set and its checkpoint.restored", async () => {
    const t = await scenario();
    const id = { command_id: "cmd-r" };
    await settle(() =>
      void t.transport.last.send(
        frame("checkpoint.created", 100, { checkpoint_id: "cp-pre", files: 3, note: "Saved before a restore" }, id),
        frame("changes.updated", 101, { files: [{ path: "a.txt", kind: "modify", from: "A1", to: "A0", added: 1, removed: 2 }], cause: "restore", checkpoint_id: "cp-9" }, id),
        frame("usage.updated", 102, { input_tokens: 1, output_tokens: 1 }),
        frame("checkpoint.restored", 103, { checkpoint_id: "cp-9", files: 1, undo_id: "cp-pre" }, id),
      ),
    );
    await click(q(footerOf(t), "[data-footer=changes]"));
    await pickSet(t, 101);
    expect(button(panel(t) as HTMLElement, "Undo this restore")).toBeDefined();
  });

  it("gives focus back to the footer after the picker changed the set", async () => {
    const t = await scenario();
    await settle(() => void t.transport.last.send(...turn(11, [{ path: "b.txt", kind: "add", to: "B1", added: 1, removed: 0 }])));
    const opener = q(footerOf(t), "[data-footer=changes]") as HTMLButtonElement;
    opener.focus();
    await click(opener);
    await pickSet(t, 94);
    const aside = panel(t) as HTMLElement;
    await settle(() => aside.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })));
    await wait(5);
    expect(panel(t)).toBeNull();
    expect(document.activeElement).toBe(q(footerOf(t), "[data-footer=changes]"));
  });
});

describe("Greptile's fifth review", () => {
  it("says nothing under a turn the keeper measured as changing nothing, whatever its tools edited", async () => {
    const t = await scenario({ files: [] });
    const before = all(t.el, "[data-row=footer]").length;
    await settle(() =>
      void t.transport.last.send(
        frame("turn.started", 100, {}, { turn_id: "t10" }),
        frame("checkpoint.created", 101, { checkpoint_id: "cp-10", files: 3 }, { turn_id: "t10" }),
        frame("tool.started", 102, { call_id: "e1", name: "Edit", summary: "Edit a.txt", input: { file_path: "a.txt" } }, { turn_id: "t10" }),
        frame("tool.completed", 103, { call_id: "e1", name: "Edit", ok: true, file_edits: [{ path: "a.txt", diff: "@@ -1 +1 @@\n-a\n+b" }] }, { turn_id: "t10" }),
        frame("turn.ended", 104, { status: "completed" }, { turn_id: "t10" }),
        frame("changes.updated", 105, { files: [], cause: "turn", checkpoint_id: "cp-10" }, { turn_id: "t10" }),
      ),
    );
    expect(all(t.el, "[data-row=footer]")).toHaveLength(before);
  });
});

describe("Greptile's seventh review", () => {
  it("moves focus into the sheet when an armed Restore has nothing to do", async () => {
    vi.stubGlobal("matchMedia", (query: string) => ({ matches: false, media: query, addEventListener() {}, removeEventListener() {} }));
    const t = await scenario();
    // The turn's files already match its checkpoint: a restore that came after it put them back.
    await settle(() =>
      void t.transport.last.send(
        frame("changes.updated", 100, { files: FILES.map((f) => ({ ...f, from: f.to, to: f.from })), cause: "restore", checkpoint_id: "cp-9" }, { command_id: "r" }),
      ),
    );
    const restore = q(footerOf(t), "[data-footer=restore]") as HTMLButtonElement;
    restore.focus();
    await click(restore);
    await wait(5);
    expect(q(panel(t) as HTMLElement, "[data-restore=nothing]")).not.toBeNull();
    expect(panel(t)?.contains(document.activeElement)).toBe(true);
  });
});

