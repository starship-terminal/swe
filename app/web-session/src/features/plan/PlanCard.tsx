import type { PlanUpdatedData } from "../../core";
import { clip, plural } from "../../session/format";
import { cx, Icon, InlineText, Prose, Spinner } from "../../ui";
import { progress, STEP_SHOWN, STEPS_SHOWN, type PlanRow } from "./model";

type PlanItem = PlanUpdatedData["items"][number];

const STATUS_WORD: Record<PlanItem["status"], string> = { pending: "To do", in_progress: "In progress", completed: "Done" };

/** A step's mark: a hollow ring to do, a turning ring (a filled dot once its turn ended) in progress, a tick done. */
function StepMark({ status, live }: { status: PlanItem["status"]; live: boolean }) {
  if (status === "completed") return <Icon className="mt-1 size-3.5 shrink-0 text-success" name="check" />;
  if (status === "in_progress" && live) return <Spinner className="mt-1 text-interactive" />;
  return (
    <svg aria-hidden="true" className={cx("mt-1 size-3.5 shrink-0", status === "in_progress" ? "text-interactive" : "text-muted")} fill="none" viewBox="0 0 16 16">
      <circle cx="8" cy="8" r="5.5" stroke="currentColor" strokeWidth="1.4" />
      {status === "in_progress" ? <circle cx="8" cy="8" fill="currentColor" r="2.5" /> : null}
    </svg>
  );
}

/** One step, its text cut to `STEP_SHOWN` (one step of a plan is a line, not a document). */
function Step({ item, live }: { item: PlanItem; live: boolean }) {
  const shown = clip(item.text, STEP_SHOWN, 8);
  return (
    <li className="flex gap-2 py-0.5" data-step={item.status}>
      <StepMark live={live} status={item.status} />
      <span className={cx("min-w-0 flex-1 text-sm leading-6 break-words whitespace-pre-wrap", item.status === "completed" ? "text-secondary" : "text-primary", item.status === "in_progress" && "font-medium")}>
        <span className="sr-only">{`${STATUS_WORD[item.status]}: `}</span>
        <InlineText text={shown.text} />
        {shown.hidden > 0 ? "…" : null}
      </span>
    </li>
  );
}

/**
 * The agent's plan: its steps with their status, one card per session, updated in place as the agent works through
 * it (G20). The text with the plan (Codex's explanation, a finished plan item) is Markdown, cut as any reply is.
 */
export function PlanCard({ row }: { row: PlanRow }) {
  const { plan, live, earlier } = row;
  const { done, total } = progress(plan);
  const steps = plan.items.slice(0, STEPS_SHOWN);
  const more = plan.items.length - steps.length;
  const note = clip(plan.text ?? "");
  return (
    <section aria-label="Plan" className="rounded-card border border-border bg-card px-3 py-2.5" data-plan={live ? "live" : "settled"}>
      <h3 className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-sm">
        <span className="flex items-center gap-1.5 font-medium">
          <Icon className="size-3.5 shrink-0 text-muted" name="queue" />
          Plan
        </span>{" "}
        {total > 0 ? <span className="text-xs text-secondary">{`${done} of ${plural(total, "step")} done`}</span> : null}{" "}
        {earlier ? <span className="text-xs text-muted">From earlier in this session</span> : null}
      </h3>
      {note.text.trim() !== "" ? (
        <div className="mt-1.5 text-sm text-secondary" data-untrusted="plan-text">
          <Prose text={note.text} />
          {note.hidden > 0 ? <p className="mt-1 text-xs text-muted">{`${note.hidden.toLocaleString("en-US")} more characters not shown.`}</p> : null}
        </div>
      ) : null}
      {steps.length > 0 ? (
        <ol aria-label="Plan steps" className="mt-1.5" data-untrusted="plan-steps">
          {steps.map((item, index) => (
            <Step key={index} item={item} live={live} />
          ))}
        </ol>
      ) : null}
      {more > 0 ? <p className="mt-1 text-xs text-muted">{`${plural(more, "more step")} not shown.`}</p> : null}
    </section>
  );
}
