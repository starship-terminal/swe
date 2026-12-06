// The press of "Continue in SWE" and what it shows, as a small state machine. The store does the post
// (`continueInSwe`, one command id per call); this decides what one press may do and what the bar says after.
import type { ContinueResult } from "../core";

export const WAIT_MS = 30_000;

export type Phase =
  | { name: "idle" }
  /** The post is out, or the hub took it and the row has not changed yet. */
  | { name: "pending" }
  /** Another machine's session: the hub passed it on (202) and that machine answers later, if at all. */
  | { name: "asked" }
  /** `asked` for `WAIT_MS` with no change in the row. */
  | { name: "quiet" }
  /** The hub took it (200) and the row has not changed in `WAIT_MS`. */
  | { name: "unseen" }
  /** The hub refused, in its own words. */
  | { name: "refused"; message: string; code: string }
  /** No answer, or one that says nothing: the session may or may not have been continued. */
  | { name: "failed"; message: string }
  /** This view had no live connection to ask on: the store's own sentence. */
  | { name: "unsent"; message: string };

/** What a store's answer to a press turns the phase into. */
export function afterAnswer(answer: ContinueResult): Phase {
  if (answer.ok) return answer.queued ? { name: "asked" } : { name: "pending" };
  switch (answer.reason) {
    case "refused":
      return { name: "refused", message: answer.message, code: answer.code };
    case "network":
      return { name: "failed", message: answer.message };
    default:
      return { name: "unsent", message: answer.message };
  }
}

/** Whether the press may go now: no press in flight, the bar settled, and nothing waiting on the hub. */
export function canPress(phase: Phase, settled: boolean, live: boolean): boolean {
  if (!settled || !live) return false;
  return phase.name === "idle" || phase.name === "quiet" || phase.name === "unseen" || phase.name === "refused" || phase.name === "failed" || phase.name === "unsent";
}
