// What the timeline draws, worked out from the store's state with no React in it, so the rules can be
// tested on their own: which items sit together in a work group, where a turn's footer goes, which
// outbox sends are still worth showing. The core keeps the journal as one flat list (`session.items`);
// grouping it is this file's job (G11, "No coalescing in the core").
import type {
  ChangeSet,
  CheckpointInfo,
  CheckpointItem,
  CompactedItem,
  ErrorItem,
  LiveText,
  MessageItem,
  RequestEvent,
  RequestItem,
  SendView,
  SessionState,
  ThinkingItem,
  TimelineItem,
  ToolItem,
  TurnInfo,
} from "../core";
import { changeSetOfTurn, checkpointOfTurn } from "../features/checkpoints/plan";
import { diffStat } from "./format";
import { planAnchor, type Anchored, type PlanRow } from "../features/plan/model";
import { isTaskStep, taskAnchors, taskIds, type TaskRow } from "../features/tasks/model";

/** What a work group holds: the steps between two pieces of prose. */
export type WorkEntry = ThinkingItem | ToolItem | CheckpointItem;

export interface WorkGroup {
  kind: "work";
  key: string;
  /** `work-<seq of the first entry>`: unique among groups, so it is the React key. */
  id: string;
  /** The `seq` of every entry: a person's open or closed choice is kept for any of them, so it survives the group growing at either end. */
  seqs: number[];
  turnId: string | undefined;
  entries: WorkEntry[];
  /** The turn this group belongs to has ended: a step still "running" in it never will finish. */
  ended: boolean;
  /** The agent is still at it: the turn is open and nothing was written after this group. */
  running: boolean;
  /**
   * Seconds from the first entry to the last one's end, less the time the agent spent waiting on the person (an
   * approval or a question open meanwhile), or null while it runs.
   */
  span: number | null;
  /** Seconds within the group's time that the agent waited on an approval or a question. */
  waited: number;
  tools: number;
  thoughts: number;
  failed: number;
}

export interface TurnFooter {
  kind: "footer";
  key: string;
  turn: TurnInfo;
  /** The files this turn changed, counted once each: the keeper's measure when it took one (G19), else the tools'. */
  files: number;
  added: number;
  removed: number;
  /** The `seq` of the keeper's change set for this turn (G19): the changes panel opens on it. */
  changeSeq?: number;
  /** The checkpoint the turn started from, when one was taken (G19). */
  checkpointId?: string;
  /** Why no checkpoint was taken before this turn, when the keeper skipped it (G19). */
  skippedNote?: string;
}

export type Row =
  | { kind: "user"; key: string; item: MessageItem }
  | { kind: "assistant"; key: string; item: MessageItem }
  | { kind: "system"; key: string; item: MessageItem }
  | WorkGroup
  | { kind: "request"; key: string; item: RequestItem }
  | { kind: "notice"; key: string; item: CompactedItem | ErrorItem }
  | { kind: "live"; key: string; live: LiveText; stopped: boolean }
  | { kind: "working"; key: string }
  | TurnFooter
  | { kind: "send"; key: string; send: SendView }
  | PlanRow
  | TaskRow;

/** A row the core holds no item for (the plan card, a task), placed among the items by `seq` (G20). */
interface AnchorItem {
  kind: "anchor";
  seq: number;
  turnId: undefined;
  row: PlanRow | TaskRow;
}

type RunItem = TimelineItem | AnchorItem;

/** The `commandId`s whose message is already in the timeline. */
function deliveredIds(items: readonly TimelineItem[]): Set<string> {
  const ids = new Set<string>();
  for (const item of items) {
    if (item.kind === "message" && item.role === "user") {
      if (item.commandId !== undefined && item.commandId !== "") ids.add(item.commandId);
    }
  }
  return ids;
}

/**
 * The sends still worth a bubble. The timeline draws a send's message itself once the journal has it,
 * and this hides the bubble then, matching by `commandId`: the `command_id` the keeper path echoes on the
 * user's `message.completed`. The outbox entry stays until its `command.result`, so without this a
 * delivered message would show twice.
 *
 * Only the keeper path echoes it. A session no keeper holds (the legacy path) gets its user message from
 * the harness's transcript, which knows nothing of the id the send was posted under: `protocol_compat.to_v2`
 * has no `command_id` to pass on. There the bubble and the message show together until the send's
 * `command.result` removes the entry (or, if that result is lost, until the entry ends unconfirmed), and
 * nothing is guessed from the text. See "Legacy sends" in the G12 spec.
 *
 * A send the hub only queued is shown here until the queue lists it; then the composer's queued tray (G13) draws it
 * and `Timeline` leaves the bubble out.
 */
export function visibleSends(sends: readonly SendView[], items: readonly TimelineItem[]): SendView[] {
  if (sends.length === 0) return [];
  const delivered = deliveredIds(items);
  return sends.filter((send) => !delivered.has(send.commandId));
}

function endOf(entry: WorkEntry): number {
  return entry.kind === "tool" ? (entry.completedAt ?? entry.ts) : entry.ts;
}

/** A time the agent waited on the person: from a request's arrival to its answer (or to now, for one still open). */
export interface Wait {
  from: number;
  to: number;
}

/**
 * The waits of the session's requests, sorted and merged where they overlap. A request with no answer held is waited on
 * up to now only while it is open (`open`, the ids of the session's pending requests): one whose answer this client never
 * loaded (it came before the snapshot, and older history brought the request without it) is no wait at all.
 */
export function waitsOf(items: readonly TimelineItem[], now: number = Date.now() / 1000, open: ReadonlySet<string> = new Set()): Wait[] {
  const spans: Wait[] = [];
  for (const item of items) {
    if (item.kind !== "request") continue;
    if (item.resolution === undefined && !open.has(item.requestId)) continue;
    const to = item.resolution === undefined ? now : item.resolution.ts;
    if (to === undefined || to <= item.ts) continue;
    spans.push({ from: item.ts, to });
  }
  spans.sort((a, b) => a.from - b.from);
  const merged: Wait[] = [];
  for (const span of spans) {
    const last = merged[merged.length - 1];
    if (last !== undefined && span.from <= last.to) last.to = Math.max(last.to, span.to);
    else merged.push({ ...span });
  }
  return merged;
}

/** How much of `[start, end]` the waits cover, in seconds. */
function waitedWithin(waits: readonly Wait[], start: number, end: number): number {
  let total = 0;
  for (const wait of waits) total += Math.max(0, Math.min(end, wait.to) - Math.max(start, wait.from));
  return total;
}

function group(entries: WorkEntry[], turnId: string | undefined, waits: readonly Wait[] = []): WorkGroup {
  const id = `work-${(entries[0] as WorkEntry).seq}`;
  const tools = entries.filter((e) => e.kind === "tool");
  const start = Math.min(...entries.map((e) => e.ts));
  const end = Math.max(...entries.map(endOf));
  // A tool call that waited for an approval ends after the answer: the minutes the agent sat waiting are not work.
  const waited = waitedWithin(waits, start, end);
  return {
    kind: "work",
    key: id,
    id,
    seqs: entries.map((entry) => entry.seq),
    turnId,
    entries,
    ended: false,
    running: false,
    span: Math.max(0, end - start - waited),
    waited,
    tools: tools.length,
    thoughts: entries.filter((e) => e.kind === "thinking").length,
    failed: tools.filter((e) => e.kind === "tool" && e.status === "error").length,
  };
}

interface Segment {
  turnId: string | undefined;
  items: RunItem[];
  /** A restore's own run (G19): nothing that comes after joins it. */
  closed?: boolean;
}

/** A checkpoint event with no turn: a restore's (G19), which belongs to no turn's work. */
function restoreEvent(item: RunItem): boolean {
  return item.kind === "checkpoint" && item.turnId === undefined;
}

/** The items with the anchored rows between them, by `seq` (an anchor at -1 goes first). */
function merged(items: readonly TimelineItem[], anchors: readonly Anchored<PlanRow | TaskRow>[]): readonly RunItem[] {
  if (anchors.length === 0) return items;
  const sorted = [...anchors].sort((a, b) => a.seq - b.seq);
  const out: RunItem[] = [];
  let next = 0;
  for (const item of items) {
    while (next < sorted.length && (sorted[next] as Anchored<PlanRow | TaskRow>).seq < item.seq) {
      const anchor = sorted[next++] as Anchored<PlanRow | TaskRow>;
      out.push({ kind: "anchor", seq: anchor.seq, turnId: undefined, row: anchor.row });
    }
    out.push(item);
  }
  for (const anchor of sorted.slice(next)) out.push({ kind: "anchor", seq: anchor.seq, turnId: undefined, row: anchor.row });
  return out;
}

/**
 * Split the journal into runs of one turn. An item with no turn (an error, say, or an anchored row) stays with the run
 * before it, except a restore's checkpoint events, which make a run of their own: they would stretch that turn's
 * "Worked for" otherwise.
 */
function segments(items: readonly RunItem[]): Segment[] {
  const out: Segment[] = [];
  for (const item of items) {
    const last = out[out.length - 1];
    if (restoreEvent(item)) {
      if (last !== undefined && last.closed === true) last.items.push(item);
      else out.push({ turnId: undefined, items: [item], closed: true });
    } else if (last === undefined || last.closed === true || (item.turnId !== undefined && item.turnId !== last.turnId && last.turnId !== undefined)) {
      out.push({ turnId: item.turnId, items: [item] });
    } else {
      if (last.turnId === undefined && item.turnId !== undefined) last.turnId = item.turnId;
      last.items.push(item);
    }
  }
  return out;
}

/**
 * Whether a change set has a file a restore would change: one that names what it held before and after, and is not
 * a file the keeper is unsure the agent made (a restore keeps those).
 */
function restorable(set: ChangeSet | undefined): boolean {
  return (
    set !== undefined &&
    set.files.some((file) => (file.from !== undefined || file.to !== undefined) && !(file.kind === "add" && file.unsure === true))
  );
}

function footerFor(
  turn: TurnInfo,
  items: readonly RunItem[],
  sets: readonly ChangeSet[] = [],
  checkpoints: readonly CheckpointInfo[] = [],
): TurnFooter | null {
  if (turn.status === undefined && turn.endedAt === undefined) return null;
  const paths = new Set<string>();
  let added = 0;
  let removed = 0;
  // G19: what the keeper measured on disk wins over what the tools said they did.
  const measured = changeSetOfTurn(sets, turn.id);
  const checkpoint = checkpointOfTurn(checkpoints, turn.id);
  const extra = {
    ...(measured === undefined ? {} : { changeSeq: measured.seq }),
    // Restore is offered only on what the keeper measured (each file names what it held before and after).
    ...(checkpoint === undefined || checkpoint.skipped === true || !restorable(measured) ? {} : { checkpointId: checkpoint.checkpoint_id }),
    ...(checkpoint?.skipped === true ? { skippedNote: checkpoint.note ?? "No checkpoint was taken before this turn." } : {}),
  };
  if (measured !== undefined) {
    let measuredAdded = 0;
    let measuredRemoved = 0;
    for (const file of measured.files) {
      measuredAdded += file.added ?? 0;
      measuredRemoved += file.removed ?? 0;
    }
    const files = measured.files.length + (measured.more ?? 0);
    // Measured, and the folder is as the turn found it: nothing to say, whatever the tools edited on the way.
    if (files === 0 && (turn.status === undefined || turn.status === "completed") && extra.skippedNote === undefined) return null;
    return {
      kind: "footer",
      key: `footer-${turn.id}`,
      turn,
      files,
      added: measuredAdded,
      removed: measuredRemoved,
      ...extra,
    };
  }
  for (const item of items) {
    if (item.kind !== "tool" || item.fileEdits === undefined) continue;
    for (const edit of item.fileEdits) {
      paths.add(edit.path);
      const stat = diffStat(edit.diff);
      added += stat.added;
      removed += stat.removed;
    }
  }
  const failed = turn.status !== undefined && turn.status !== "completed";
  // A turn that changed nothing and ended well has nothing to say under it, unless its checkpoint was skipped.
  if (!failed && paths.size === 0 && extra.skippedNote === undefined) return null;
  return {
    kind: "footer",
    key: `footer-${turn.id}`,
    turn,
    files: paths.size,
    added,
    removed,
    ...extra,
  };
}

/**
 * A run of steps that is only a checkpoint the keeper saved before the turn (G19): no work of the agent's, and nothing
 * to read (the turn's footer offers its Restore). A skipped checkpoint and a restore still make a group: they say something.
 */
function onlySavedCheckpoints(run: readonly WorkEntry[]): boolean {
  return run.every((entry) => entry.kind === "checkpoint" && entry.what === "created" && entry.skipped !== true);
}

/** The rows of one run of one turn, with its work groups made. */
function segmentRows(segment: Segment, waits: readonly Wait[] = []): Row[] {
  const rows: Row[] = [];
  let run: WorkEntry[] = [];
  // An anchored row (the plan card, a task) that falls among work steps waits for the group to end, so it never
  // splits a work group: it goes right after the steps it came among (G20).
  let held: Row[] = [];
  const close = () => {
    if (run.length > 0 && !onlySavedCheckpoints(run)) rows.push(group(run, segment.turnId, waits));
    run = [];
    rows.push(...held);
    held = [];
  };
  for (const item of segment.items) {
    switch (item.kind) {
      case "thinking":
      case "tool":
      case "checkpoint":
        run.push(item);
        break;
      case "message":
        close();
        rows.push({ kind: item.role, key: `item-${item.seq}`, item } as Row);
        break;
      case "request":
        close();
        rows.push({ kind: "request", key: `item-${item.seq}`, item });
        break;
      case "compacted":
      case "error":
        close();
        rows.push({ kind: "notice", key: `item-${item.seq}`, item });
        break;
      case "anchor":
        if (run.length > 0) held.push(item.row);
        else rows.push(item.row);
        break;
    }
  }
  close();
  return rows;
}

/** The parts of the session the timeline reads: a view selects these one by one, so a ping redraws nothing. */
export type TimelineInput = Pick<SessionState, "items" | "live" | "turns" | "stopped" | "openTurn" | "phase"> &
  Partial<Pick<SessionState, "plan" | "planAt" | "tasks" | "caps" | "changeSets" | "checkpoints">> & {
    /** Seconds now, for the wait of a request still open (tests pass their own). */
    now?: number;
    /** The requests still open: only these are waited on up to now. */
    pending?: readonly RequestEvent[];
  };

/** The last row that is not an anchored one (the plan card, a task): an anchored row never says whether work goes on. */
function lastFlowRow(rows: readonly Row[]): Row | undefined {
  for (let i = rows.length - 1; i >= 0; i--) {
    const row = rows[i] as Row;
    if (row.kind !== "plan" && row.kind !== "task") return row;
  }
  return undefined;
}

/** Every row of the timeline, top to bottom: the journal's items, live text, turn footers, then unfinished sends. */
export function buildRows(session: TimelineInput, sends: readonly SendView[]): Row[] {
  const turns = new Map(session.turns.map((turn) => [turn.id, turn]));
  // G20: the plan card and the task rows go among the items; a task's own steps go in its row, not in a work group.
  const tasks = session.tasks ?? [];
  const ids = taskIds(tasks);
  const items = ids.size === 0 ? session.items : session.items.filter((item) => !isTaskStep(item, ids));
  const plan = planAnchor({ plan: session.plan ?? null, planAt: session.planAt ?? null, openTurn: session.openTurn });
  const anchors = [...(plan === null ? [] : [plan]), ...taskAnchors({ tasks, items: session.items, caps: session.caps ?? null, phase: session.phase })];
  const runs = segments(merged(items, anchors));
  const waits = waitsOf(session.items, session.now, new Set((session.pending ?? []).map((request) => request.data.request_id)));
  // A live reply whose turn has no item yet still needs a place: a run of its own turn, or, for text
  // with no turn on it (the protocol allows that, and a legacy session's live text has none), the last run.
  for (const live of session.live) {
    if (live.turnId !== undefined && !runs.some((run) => run.turnId === live.turnId)) runs.push({ turnId: live.turnId, items: [] });
  }
  if (runs.length === 0 && session.live.some((live) => live.turnId === undefined)) runs.push({ turnId: undefined, items: [] });
  const lastRunOf = new Map<string | undefined, number>();
  runs.forEach((run, index) => lastRunOf.set(run.turnId, index));
  const stopped = new Set(session.stopped);
  const rows: Row[] = [];
  runs.forEach((run, index) => {
    const own = segmentRows(run, waits);
    const isLastRunOfTurn = lastRunOf.get(run.turnId) === index;
    const isLastRun = index === runs.length - 1;
    // Live text goes after the last items of its turn; text with no turn goes with the last run.
    const live = session.live.filter((entry) => (entry.turnId === undefined ? isLastRun : isLastRunOfTurn && entry.turnId === run.turnId));
    for (const entry of live) own.push({ kind: "live", key: `live-${entry.id}`, live: entry, stopped: stopped.has(entry.id) });
    const open = run.turnId !== undefined && session.openTurn === run.turnId;
    const turnOf = run.turnId === undefined ? undefined : turns.get(run.turnId);
    const finished = turnOf !== undefined && (turnOf.status !== undefined || turnOf.endedAt !== undefined);
    if (finished) for (const row of own) if (row.kind === "work") row.ended = true;
    const tail = lastFlowRow(own);
    if (open && isLastRunOfTurn && tail?.kind === "work") {
      tail.running = true;
      tail.span = null;
    }
    rows.push(...own);
    const turn = run.turnId === undefined ? undefined : turns.get(run.turnId);
    if (turn !== undefined && isLastRunOfTurn) {
      // A subagent's steps sit in its task row, but what they changed is still the turn's (G20).
      const steps = ids.size === 0 ? [] : session.items.filter((item) => item.turnId === turn.id && isTaskStep(item, ids));
      const turnItems = [...runs.filter((other) => other.turnId === turn.id).flatMap((other) => other.items), ...steps];
      const footer = footerFor(turn, turnItems, session.changeSets, session.checkpoints);
      if (footer !== null) rows.push(footer);
    }
  });
  // The agent is between steps: nothing is streaming and no group says it is working.
  const last = lastFlowRow(rows);
  const idle = last === undefined || (last.kind !== "live" && !(last.kind === "work" && last.running));
  if (session.openTurn !== null && session.phase === "running" && idle && !rows.some((row) => row.kind === "request" && row.item.resolution === undefined)) {
    rows.push({ kind: "working", key: "working" });
  }
  for (const send of visibleSends(sends, session.items)) rows.push({ kind: "send", key: `send-${send.commandId}`, send });
  return rows;
}

/** What a tool step is called in a list: its summary, else its name. */
export function toolTitle(tool: ToolItem): string {
  return tool.summary !== undefined && tool.summary !== "" ? tool.summary : (tool.name ?? "Tool call");
}

/** The project and title a session's row names, for the breadcrumb. */
export function rowLabels(row: SessionState["row"]): { project: string | null; title: string | null } {
  if (row === null) return { project: null, title: null };
  const text = (value: unknown): string | null => (typeof value === "string" && value.trim() !== "" ? value.trim() : null);
  const cwd = text(row["cwd"]);
  const project = cwd === null ? null : (cwd.replace(/[\\/]+$/, "").split(/[\\/]/).pop() ?? null);
  return { project: project === "" ? null : project, title: text(row["title"]) ?? text(row["harness_title"]) };
}


/** What makes a row the same row across a change of kind: a reply is one thing while it streams and after. */
export function rowIdentity(row: Row): string {
  if (row.kind === "live") return `reply-${row.live.id}`;
  if (row.kind === "assistant") return `reply-${row.item.id}`;
  return row.key;
}

/**
 * Whether two rows draw the same: the rows are made again on every change, but what they hold (the
 * journal's items, the live text) is the same object until it changes, so a streamed delta finds only
 * its own row different and the other thousands are not drawn again.
 */
export function rowsEqual(a: Row, b: Row): boolean {
  if (a.kind !== b.kind || a.key !== b.key) return false;
  switch (a.kind) {
    case "user":
    case "assistant":
    case "system":
    case "request":
    case "notice":
      return a.item === (b as typeof a).item;
    case "live":
      return a.live === (b as typeof a).live && a.stopped === (b as typeof a).stopped;
    case "work": {
      const other = b as WorkGroup;
      return (
        a.running === other.running &&
        a.ended === other.ended &&
        a.span === other.span &&
        a.waited === other.waited &&
        a.entries.length === other.entries.length &&
        a.entries.every((entry, index) => entry === other.entries[index])
      );
    }
    case "footer": {
      const other = b as TurnFooter;
      return (
        a.turn === other.turn &&
        a.files === other.files &&
        a.added === other.added &&
        a.removed === other.removed &&
        a.changeSeq === other.changeSeq &&
        a.checkpointId === other.checkpointId &&
        a.skippedNote === other.skippedNote
      );
    }
    case "working":
      return true;
    case "plan": {
      const other = b as PlanRow;
      return a.plan === other.plan && a.live === other.live && a.earlier === other.earlier;
    }
    case "task": {
      const other = b as TaskRow;
      return (
        a.task === other.task &&
        a.sessionEnded === other.sessionEnded &&
        a.canStop === other.canStop &&
        a.steps.length === other.steps.length &&
        a.steps.every((step, index) => step === other.steps[index])
      );
    }
    case "send": {
      const other = (b as typeof a).send;
      const own = a.send;
      return (
        own.commandId === other.commandId &&
        own.shown === other.shown &&
        own.reason === other.reason &&
        own.canRetry === other.canRetry &&
        own.canDiscard === other.canDiscard &&
        own.text === other.text
      );
    }
  }
}

/**
 * Names for finding a row again after the rows were made again with older history in front: an item's key,
 * and for a work group the `seq` of each of its entries (its own key changes when older steps join its front).
 */
export function rowAnchorIds(row: Row): string[] {
  return row.kind === "work" ? row.seqs.map((seq) => `seq-${seq}`) : [row.key];
}
