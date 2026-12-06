// Shared by the read-only tests: the composer's harness, and the rows the hub sends for each cause. Tests only.
import { act } from "react";

import { feed, frame, KEY, mount as mountComposer, q, settle, snapshotWith, text, type Mounted } from "../composer/harness";
import type { ComposerProps } from "../composer";
import { loadFixture } from "../core/test-support";

export { all, click, feed, frame, KEY, posts, q, settle, text } from "../composer/harness";
export type { Mounted } from "../composer/harness";

/** How long a bar stays settling in these tests: long enough that a slow machine still sees the button off right after it shows. */
export const SETTLE = 200;

export function mount(over: Parameters<typeof mountComposer>[0] = {}): Mounted {
  const props: Partial<ComposerProps> = { settleMs: SETTLE, ...over.props };
  return mountComposer({ ...over, props });
}

const base = (): Record<string, unknown> => ({ ...(loadFixture("default").snapshots[0]?.body.row as Record<string, unknown>) });

/** The row the hub sends for a session SWE is not driving: observed, with no `mode` or `control`. */
export function observed(over: Record<string, unknown> = {}): Record<string, unknown> {
  const row = base();
  delete row["mode"];
  delete row["control"];
  return { ...row, ownership: "observed", attachable: true, continue_via: "keeper", ...over };
}

/** The row after a continue: attached to a keeper, fully controlled. */
export const attachedRow = (): Record<string, unknown> => ({ ...base(), ownership: "attached", mode: "keeper", control: "full", attachable: true });

export type Cause = "hub" | "terminal" | "terminal-no-resume" | "terminal-no-keeper" | "tmux" | "machine";

/** What the hub says when it has no keeper for the harness: the adapter's own reason. */
export const NO_KEEPER = "gemini has no structured session protocol SWE can drive; its sessions are read-only";

/** One row per cause, as the hub sends it today. */
export const ROWS: Record<Cause, () => Record<string, unknown>> = {
  hub: () => observed({ control: "read_only", control_reason: "resumed in a terminal while it was parked; it is read-only here until that run ends" }),
  terminal: () => observed(),
  "terminal-no-resume": () => observed({ attachable: false, continue_via: null }),
  "terminal-no-keeper": () => observed({ continue_via: "attach", continue_reason: NO_KEEPER }),
  tmux: () => observed({ kept: true, tmux: "swe-ab12cd" }),
  machine: () => observed({ remote: true, machine_id: "studio" }),
};

/** What the bar says for each, without the closing words the view adds for a missing full stop. */
export const SENTENCE: Record<Cause, string> = {
  hub: "resumed in a terminal while it was parked; it is read-only here until that run ends.",
  terminal: "Started in a terminal.",
  "terminal-no-resume": "Started in a terminal. SWE cannot continue this kind of session.",
  "terminal-no-keeper": "Started in a terminal.",
  tmux: "Running in tmux, read-only here.",
  machine: "Started in a terminal on studio.",
};

export const CAUSES = Object.keys(ROWS) as Cause[];

const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

/** The settle the tests mount with (the composer's `settleMs`), and a little more. */
export async function afterSettle(ms = SETTLE + 80): Promise<void> {
  await act(async () => void (await wait(ms)));
}

/** Show a session with this row, caught up. */
export function showRow(m: Mounted, row: Record<string, unknown>, body: Record<string, unknown> = {}): Promise<void> {
  return feed(m, ...snapshotWith("default", { row: { ...row, key: KEY }, ...body }));
}

export const flip = (m: Mounted, row: Record<string, unknown>): Promise<void> => feed(m, frame("session.row", undefined, { row: { ...row, key: KEY } }));

export const bar = (m: Mounted) => q(m.el, '[data-composer="read-only"]');
export const barText = (m: Mounted) => text(bar(m));
export const continueButton = (m: Mounted) => q(m.el, "[data-continue]") as HTMLButtonElement | null;
export const isOff = (b: Element | null) => b?.getAttribute("aria-disabled") === "true";
export const hasBox = (m: Mounted) => q(m.el, "textarea") !== null;

