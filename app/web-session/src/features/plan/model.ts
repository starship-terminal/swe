// The plan card's place and what it shows (G20), with no React in it. One card per session: every protocol sends the
// whole plan each time, so the newest `plan.updated` is the plan, and the core's `planAt` says where it sits.
import type { PlanAt, PlanUpdatedData, SessionState } from "../../core";

/** How much of one step is drawn, and how many steps: a plan is the agent's text, of any size. */
export const STEP_SHOWN = 400;
export const STEPS_SHOWN = 50;

export interface PlanRow {
  kind: "plan";
  key: "plan";
  plan: PlanUpdatedData;
  /** The turn that last updated it is still open: a step in progress spins. */
  live: boolean;
  /** No update this client holds places it (it is older than the loaded history): it sits at the top. */
  earlier: boolean;
}

/** Where a row the core holds no item for sits in the timeline: the `seq` it goes at (-1: the top). */
export interface Anchored<R> {
  seq: number;
  row: R;
}

export type PlanInput = Pick<SessionState, "plan" | "planAt" | "openTurn">;

/** Whether a plan has anything to show: an empty one is how an agent clears its plan. */
export function hasPlan(plan: PlanUpdatedData | null): plan is PlanUpdatedData {
  return plan !== null && (plan.items.length > 0 || (plan.text ?? "").trim() !== "");
}

/** The plan card and where it goes, or nothing. */
export function planAnchor(session: PlanInput): Anchored<PlanRow> | null {
  if (!hasPlan(session.plan)) return null;
  const at: PlanAt | null = session.planAt;
  return {
    seq: at === null ? -1 : at.firstSeq,
    row: {
      kind: "plan",
      key: "plan",
      plan: session.plan,
      live: at !== null && at.turnId !== undefined && at.turnId === session.openTurn,
      earlier: at === null,
    },
  };
}

/** How far along the plan is, for the card's header. */
export function progress(plan: PlanUpdatedData): { done: number; total: number } {
  return { done: plan.items.filter((item) => item.status === "completed").length, total: plan.items.length };
}
