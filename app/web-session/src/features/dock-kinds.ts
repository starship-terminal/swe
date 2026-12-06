// What the G13 dock shows differently for one kind of request: its words for the fixed answers, whether the agent's
// own name for an answer shows under them, the request's text above the answers, and how tall that text may grow.
// The dock (src/composer/RequestDock.tsx) looks a request's kind up here; every rule of the dock (the settle wait,
// one decision per request, answers keyed on the option's `kind`, a lasting answer never one press, the record of
// what was posted) stays in the dock. A new kind adds a row here, not an edit to the dock.
import type { ReactNode } from "react";

import { PLAN_DOCK } from "./plan/dock";

export type FixedMeaning = "allow" | "always" | "deny";

export interface DockKind {
  /** Our word for a fixed answer, or null to keep the dock's own. */
  word(meaning: FixedMeaning, option: { label: string; standing?: boolean }): string | null;
  /** Whether what the agent called a fixed answer is shown under our word. */
  showsAgentName(label: string): boolean;
  /** The request's text above the answers. */
  Body(props: { text: string }): ReactNode;
  /** The height cap of the text's scroll area: small enough that the answers stay in view at 390x844. */
  area: string;
}

/** By `approval.requested` kind. */
export const DOCK_KINDS: Readonly<Record<string, DockKind>> = { plan: PLAN_DOCK };
