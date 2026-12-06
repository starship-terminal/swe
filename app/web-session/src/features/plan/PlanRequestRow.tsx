import type { RequestItem } from "../../core";
import { clip } from "../../session/format";
import type { Toggles } from "../../session/WorkGroup";
import { Collapsible, cx, Prose, StateArrow, type ArrowColour } from "../../ui";

/** Whether a request is a plan approval: drawn as a plan, in the timeline and the dock. */
export function isPlanRequest(item: RequestItem): boolean {
  return item.event.type === "approval.requested" && item.event.data.kind === "plan";
}

/** How a plan approval ended, in a plan's words (G20). The reasons it ended unanswered are the timeline's (G12). */
export function planAnswer(item: RequestItem): { text: string; arrow: ArrowColour } {
  const resolution = item.resolution;
  if (resolution === undefined) return { text: "Waiting for your answer", arrow: "yellow" };
  const approved = resolution.decision === "allow" || resolution.decision === "always";
  switch (resolution.source) {
    case "user":
      if (resolution.decision === undefined) return { text: "Answered", arrow: "green" };
      return approved ? { text: "Plan approved", arrow: "green" } : { text: "Kept planning", arrow: "grey" };
    case "autonomy":
      return approved ? { text: "Plan approved automatically", arrow: "green" } : { text: "Kept planning automatically", arrow: "grey" };
    case "dropped":
      return { text: "No longer waiting for an answer", arrow: "grey" };
    case "expired":
      return { text: "Expired before it was answered", arrow: "grey" };
    case "superseded":
      return { text: "Replaced by a newer request", arrow: "grey" };
    case "turn_ended":
      return { text: "The turn ended before it was answered", arrow: "grey" };
    case "agent_exit":
      return { text: "The agent stopped before it was answered", arrow: "grey" };
    case "closed":
      return { text: "The session closed before it was answered", arrow: "grey" };
    case "harness":
      return { text: "Answered in the agent's own prompt", arrow: "grey" };
  }
}

/**
 * A plan the agent asked to have approved, in the timeline: what it said ("Plan approved", "Kept planning") and the
 * plan itself, as Markdown, behind a disclosure (the dock shows it in full while it waits). Closed by default; a
 * person's own choice is kept, as for a work group.
 */
export function PlanRequestRow({ item, toggles }: { item: RequestItem; toggles: Toggles }) {
  const { text, arrow } = planAnswer(item);
  const waiting = item.resolution === undefined;
  const id = `plan-request-${item.seq}`;
  const open = toggles.isOpen(id, false);
  const shown = clip(item.event.data.prompt);
  return (
    <div className={cx("rounded-card border px-1 py-1", waiting ? "border-warning bg-subtle" : "border-border")} data-request={waiting ? "open" : "closed"} data-request-kind="plan">
      <Collapsible
        buttonClassName="min-h-8 px-2 py-1 text-sm"
        header={
          <>
            <span className="font-medium">Plan</span>{" "}
            <span className="flex min-w-0 flex-1 items-center gap-1.5 text-xs text-secondary">
              <StateArrow colour={arrow} />
              <span className="truncate">{text}</span>
            </span>{" "}
            <span className="shrink-0 text-xs text-muted">{open ? "Hide plan" : "Show plan"}</span>
          </>
        }
        onToggle={(next) => toggles.set(id, next)}
        open={open}
      >
        <div className="px-2 pt-1 pb-2 text-sm" data-untrusted="plan">
          <Prose text={shown.text} />
          {shown.hidden > 0 ? <p className="mt-1 text-xs text-muted">{`${shown.hidden.toLocaleString("en-US")} more characters not shown.`}</p> : null}
        </div>
      </Collapsible>
    </div>
  );
}
