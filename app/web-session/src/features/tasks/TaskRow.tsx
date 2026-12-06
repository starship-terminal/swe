import { useEffect, useId, useState } from "react";

import type { SessionStore } from "../../core";
import { formatDuration, plural } from "../../session/format";
import { ToolRow, type Toggles } from "../../session/WorkGroup";
import { cx, Icon, Spinner } from "../../ui";
import { elapsed, shownStatus, taskName, type TaskRow as Row, type TaskShown } from "./model";
import { StopTask } from "./StopTask";

const STATUS_WORD: Record<TaskShown, string> = {
  running: "Running",
  completed: "Done",
  failed: "Failed",
  stopped: "Stopped",
  ended: "Ended with the session",
};

function Mark({ status }: { status: TaskShown }) {
  switch (status) {
    case "running":
      return <Spinner />;
    case "completed":
      return <Icon className="size-3.5 shrink-0 text-success" name="check" />;
    case "failed":
      return <Icon className="size-3.5 shrink-0 text-danger-text" name="alert" />;
    case "stopped":
    case "ended":
      return <Icon className="size-3.5 shrink-0 text-muted" name="stop" />;
  }
}

/** The time now, in seconds, moving each second while `running`; still otherwise. */
function useNow(running: boolean, clock: () => number): number {
  const [now, setNow] = useState(clock);
  useEffect(() => {
    if (!running) return;
    setNow(clock());
    const timer = setInterval(() => setNow(clock()), 1000);
    return () => clearInterval(timer);
  }, [running, clock]);
  return now;
}

const seconds = (): number => Date.now() / 1000;

/**
 * A subagent or background task under the turn that started it (G20): its name, status and elapsed time, and the
 * tool steps it made, behind a disclosure like a work group's (open while it runs, closed once it ends; a person's
 * own choice wins). Stop sits beside the header, never inside it, while it may be offered.
 */
export function TaskRow({ row, store, toggles, clock = seconds }: { row: Row; store: SessionStore; toggles: Toggles; clock?: () => number }) {
  const { task, steps } = row;
  const status = shownStatus(row);
  const running = status === "running";
  const now = useNow(running, clock);
  const spent = elapsed(task, now);
  const name = taskName(task);
  const id = `task-${task.task_id}`;
  const open = toggles.isOpen(id, running);
  const panel = useId();
  const [made, setMade] = useState(open);
  if (open && !made) setMade(true);
  const kind = task.kind === "subagent" ? "Subagent" : "Background task";
  const failed = steps.filter((step) => step.status === "error").length;

  return (
    <div className="rounded-card border border-border bg-subtle p-0.5" data-open={open} data-task={status}>
      <div className="flex flex-wrap items-center gap-1">
        <button
          aria-controls={panel}
          aria-expanded={open}
          className="group flex min-h-9 min-w-0 flex-1 items-center gap-2 rounded-control px-1.5 py-1.5 text-left text-sm motion-safe:transition-colors hover:bg-hover focus-visible:outline-2 focus-visible:outline-interactive"
          onClick={() => toggles.set(id, !open)}
          type="button"
        >
          <Icon className={cx("sv-chevron size-3.5 shrink-0 text-muted", open && "sv-chevron-open")} name="chevron" />
          <Mark status={status} />
          {/* On a phone the facts go under the name, so the name keeps the width; from sm up they sit beside it. */}
          <span className="flex min-w-0 flex-1 flex-col sm:flex-row sm:items-center sm:gap-2">
            <span className="min-w-0 truncate font-medium sm:flex-1" data-untrusted="task-title">
              {name}
            </span>{" "}
            <span className="truncate text-xs text-secondary sm:shrink-0">
              {kind}
              {spent !== null ? ` · ${spent < 1 ? "under 1s" : formatDuration(spent)}` : ""}
              {steps.length > 0 ? ` · ${plural(steps.length, "step")}` : ""}
            </span>
          </span>{" "}
          <span className={cx("shrink-0 text-xs", status === "failed" ? "text-danger-text" : "text-muted")}>
            {STATUS_WORD[status]}
          </span>
        </button>
        {row.canStop ? (
          <div className="ml-auto pr-1">
            <StopTask name={name} store={store} taskId={task.task_id} />
          </div>
        ) : null}
      </div>
      <div className="sv-collapse" data-open={open} id={panel} inert={!open}>
        <div className="sv-collapse-inner">
          {made ? (
            <div className="px-1 pb-1">
              {steps.length === 0 ? (
                <p className="py-1 pl-7 text-xs text-muted">{running ? "No steps yet." : "No steps were recorded for this task."}</p>
              ) : (
                steps.map((step) => <ToolRow key={`tool-${step.seq}`} ended={!running} tool={step} toggles={toggles} />)
              )}
              {failed > 0 ? <p className="pl-7 text-xs text-danger-text">{`${failed} failed`}</p> : null}
            </div>
          ) : null}
        </div>
      </div>
    </div>
  );
}
