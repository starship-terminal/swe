// Task rows (G20), with no React in it: where each subagent or background task sits, the tool steps it holds,
// whether Stop is offered, and its elapsed time.
import type { SessionPhase, SessionState, TaskInfo, TimelineItem, ToolItem } from "../../core";
import type { Anchored } from "../plan/model";

export interface TaskRow {
  kind: "task";
  key: string;
  task: TaskInfo;
  /** The tool steps the task made (their `task_id` is its id), in journal order. */
  steps: ToolItem[];
  /** The session ended (its agent is down, parked or closed): a task still "running" never will finish. */
  sessionEnded: boolean;
  /** Stop is offered: it runs, the session allows `stop_task`, the task allows it, and the session is up. */
  canStop: boolean;
}

export type TaskInput = Pick<SessionState, "tasks" | "items" | "caps" | "phase">;

/** The states in which no task of the session can still be running. */
const ENDED: ReadonlySet<SessionPhase> = new Set<SessionPhase>(["agent_down", "parked", "closed"]);

export function sessionEnded(phase: SessionPhase | null): boolean {
  return phase !== null && ENDED.has(phase);
}

/** Whether Stop may be offered for this task now: never for one that ended, nor where the session cannot stop one. */
export function stopOffered(task: TaskInfo, session: Pick<SessionState, "caps" | "phase">): boolean {
  return task.status === "running" && task.lost !== true && session.caps?.stop_task === true && task.can_stop !== false && !sessionEnded(session.phase);
}

/** The ids of the tasks this client knows: their steps go in their rows, out of the work groups. */
export function taskIds(tasks: readonly TaskInfo[]): Set<string> {
  return new Set(tasks.map((task) => task.task_id));
}

/** Whether a timeline item is a step of a known task (and so drawn in that task's row). */
export function isTaskStep(item: TimelineItem, ids: ReadonlySet<string>): item is ToolItem {
  return item.kind === "tool" && item.taskId !== undefined && ids.has(item.taskId);
}

/** Every task's row and where it goes: at its first update, or at the top for one known only from a snapshot. */
export function taskAnchors(session: TaskInput): Anchored<TaskRow>[] {
  if (session.tasks.length === 0) return [];
  const ids = taskIds(session.tasks);
  const steps = new Map<string, ToolItem[]>();
  for (const item of session.items) {
    if (!isTaskStep(item, ids)) continue;
    const own = steps.get(item.taskId as string);
    if (own === undefined) steps.set(item.taskId as string, [item]);
    else own.push(item);
  }
  const ended = sessionEnded(session.phase);
  return session.tasks.map((task) => ({
    seq: task.firstSeq ?? -1,
    row: {
      kind: "task",
      key: `task-${task.task_id}`,
      task,
      steps: steps.get(task.task_id) ?? [],
      sessionEnded: ended,
      canStop: stopOffered(task, session),
    },
  }));
}

export type TaskShown = TaskInfo["status"] | "ended";

/**
 * What the row says the task is: a running one whose agent went (the session is down now, or it went at some point
 * since, `lost`) is "ended", not spinning for ever.
 */
export function shownStatus(row: Pick<TaskRow, "task" | "sessionEnded">): TaskShown {
  return row.task.status === "running" && (row.sessionEnded || row.task.lost === true) ? "ended" : row.task.status;
}

/** Seconds the task has run (to `now`, seconds, while it runs), or null when its start is not known. */
export function elapsed(task: TaskInfo, now: number): number | null {
  if (task.startedAt === undefined) return null;
  const end = task.status === "running" && task.lost !== true ? now : (task.endedAt ?? task.startedAt);
  return Math.max(0, end - task.startedAt);
}

/** What the row calls the task: its title, else what kind of task it is. */
export function taskName(task: TaskInfo): string {
  const title = (task.title ?? "").trim();
  if (title !== "") return title;
  return task.kind === "subagent" ? "Subagent" : "Background task";
}
