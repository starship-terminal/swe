// Why a session has no message box, from its row. Pure, so every case is tested without a screen.
//
// The hub's own words are never rewritten: a `control_reason` is shown as it arrived. Where the hub says nothing
// (a session started in a terminal is simply not attached), the sentence is this view's, and says only what the
// row says.
import type { SessionState } from "../core";
import { cleanName } from "../multidevice";
import { clip } from "../session/format";

export type CauseKind =
  /** The hub says the session is read-only, and why (`control`, `control_reason`). */
  | "hub"
  /** Started in a terminal on another machine, which the hub lists as a satellite's row. */
  | "machine"
  /** Observed, with a tmux pane kept. */
  | "tmux"
  /** Started in a terminal on the hub's machine. */
  | "terminal";

export interface Cause {
  kind: CauseKind;
  /** The sentence for the bar: the hub's reason as sent for `hub`; this view's words otherwise. Never empty. */
  sentence: string;
  /** Characters of the hub's reason that were cut (only a very long one). */
  hidden: number;
  /** The machine the session is on, drawn as text, when it is not the hub's. */
  machine: string | null;
  /** The hub lists the session as one it can resume (`attachable`), so Continue in SWE is offered. */
  canContinue: boolean;
  /** Changes when the bar says something different: a settle starts again. */
  key: string;
}

/** The most of a hub reason the bar draws. */
export const REASON_CHARS = 1000;
export const REASON_LINES = 6;

/** What the bar says when the hub marks a session read-only and gives no reason (as `readOnlyReason` does in the core). */
export const NO_REASON = "This session cannot be controlled from here";

const ANOTHER_MACHINE = "another machine";

function text(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

/** The sentence's end: a full stop after a letter or digit, so the hub's words read as a sentence without being changed. */
function closed(sentence: string): string {
  return /[\p{L}\p{N}]$/u.test(sentence) ? `${sentence}.` : sentence;
}

/**
 * The cause the bar shows for a row, or null when the session can be written to (or its row is not known).
 * Checked in this order: the hub's own `control`, then where an observed session is.
 */
export function readOnlyCause(row: SessionState["row"]): Cause | null {
  if (row === null) return null;
  const canContinue = row["attachable"] === true;
  const control = row["control"];
  if (typeof control === "string" && control !== "full") {
    const reason = text(row["control_reason"]);
    const shown = clip(reason === "" ? NO_REASON : reason, REASON_CHARS, REASON_LINES);
    return { kind: "hub", sentence: closed(shown.text.trim()), hidden: shown.hidden, machine: null, canContinue, key: `hub|${reason}|${canContinue}` };
  }
  if (row["ownership"] !== "observed") return null;
  const machine = row["remote"] === true ? cleanName(row["machine_id"]) || ANOTHER_MACHINE : null;
  let kind: CauseKind = "terminal";
  let sentence = "Started in a terminal.";
  if (machine !== null) {
    kind = "machine";
    sentence = `Started in a terminal on ${machine}.`;
  } else if (row["kept"] === true || text(row["tmux"]) !== "") {
    kind = "tmux";
    sentence = "Running in tmux, read-only here.";
  }
  if (row["attachable"] === false) sentence += " SWE cannot continue this kind of session.";
  return { kind, sentence, hidden: 0, machine, canContinue, key: `${kind}|${machine ?? ""}|${canContinue}|${sentence}` };
}
