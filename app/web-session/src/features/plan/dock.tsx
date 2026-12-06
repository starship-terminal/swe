// What the G13 dock shows differently for a plan approval (G20): its words and the plan itself. Every rule of the dock
// (the settle wait, one decision per request, answers keyed on the option's `kind`, a lasting answer never one press)
// stays in the dock; this file only names things.
import type { DockKind } from "../dock-kinds";
import { clip } from "../../session/format";
import { Prose } from "../../ui";

/** The dock's words for a plan's fixed answers. A lasting answer (standing) keeps the dock's own words. */
const PLAN_WORD: Record<string, string> = { allow: "Approve plan", deny: "Keep planning" };

/** The hub's short names for the meanings, which add nothing under a plan's words. */
const GENERIC = new Set(["allow", "always", "always allow", "deny", "approve", "reject"]);

/** Our word for a fixed answer of a plan approval, or null to use the dock's own. */
export function planWord(meaning: "allow" | "always" | "deny", option: { standing?: boolean }): string | null {
  if (option.standing === true) return null;
  return PLAN_WORD[meaning] ?? null;
}

/** Whether what the agent called an answer is only the hub's generic name for it (then nothing is shown under a plan's word). */
export function genericName(label: string): boolean {
  return GENERIC.has(label.trim().toLowerCase());
}

/**
 * The plan above the answers: the agent's Markdown (the prompt of a Claude ExitPlanMode is the whole plan), cut as a
 * reply is, in an area of its own that scrolls, taller than a tool call's prompt gets.
 */
export function PlanText({ text }: { text: string }) {
  const shown = clip(text);
  return (
    <div className="mt-1.5 text-sm" data-untrusted="plan">
      <Prose text={shown.text} />
      {shown.hidden > 0 ? <p className="mt-1 text-xs text-muted">{`${shown.hidden.toLocaleString("en-US")} more characters not shown.`}</p> : null}
    </div>
  );
}

/**
 * The dock's text area for a plan: taller than a tool call's (`max-h-40`) from `sm` up, so the plan reads above the
 * answers; on a phone the same as a tool call's, so the heading and up to three fixed answers (two rows of buttons)
 * still fit the half of the view the composer may take at 390x844. The plan scrolls inside it.
 */
export const PLAN_AREA = "max-h-40 sm:max-h-48";

/** The plan's row of the dock's kinds (src/features/dock-kinds.ts). */
export const PLAN_DOCK: DockKind = {
  word: planWord,
  showsAgentName: (label) => !genericName(label),
  Body: PlanText,
  area: PLAN_AREA,
};
