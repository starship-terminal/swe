// The session state the reducer builds from v2 frames. Plain data, no
// classes: the store holds it and the timeline reads it.
import type {
  ApprovalResolvedData,
  Caps,
  ChangedFile,
  Checkpoint,
  FileEdit,
  FrameOf,
  PlanUpdatedData,
  QueuedMessage,
  Row,
  SessionOptions,
  SessionPhase,
  TaskUpdatedData,
  TurnEndedData,
  UsageUpdatedData,
} from "./types";

/**
 * An id to `seq` map that can be updated without copying all of it: the ids are spread over 256
 * buckets and only the bucket touched, and the list of buckets, are copied. A plain object copied
 * for every tool call made a long session cost the square of its length.
 */
export type IdIndex = readonly (Readonly<Record<string, number>> | undefined)[];

const BUCKETS = 256;

export function emptyIndex(): IdIndex {
  return new Array<undefined>(BUCKETS).fill(undefined);
}

function bucketOf(key: string): number {
  let hash = 5381;
  for (let i = 0; i < key.length; i++) hash = ((hash << 5) + hash + key.charCodeAt(i)) | 0;
  return (hash >>> 0) % BUCKETS;
}

export function indexGet(index: IdIndex, key: string): number | undefined {
  return index[bucketOf(key)]?.[key];
}

export function indexSet(index: IdIndex, key: string, value: number): IdIndex {
  const at = bucketOf(key);
  const next = index.slice();
  next[at] = { ...index[at], [key]: value };
  return next;
}

/** The reply, thinking or tool text still being written, as far as this client holds it. */
export interface LiveText {
  id: string;
  kind: "assistant" | "thinking" | "tool_use";
  text: string;
  /** The text's length in code points: the unit the hub's `offset` counts in. */
  length: number;
  turnId?: string;
  done?: boolean;
}

/** A request the agent is waiting on: an approval, or a question for the user. */
export type RequestEvent = FrameOf<"approval.requested"> | FrameOf<"input.requested">;

export interface Resolution {
  seq: number;
  /** When it was answered (the hub's `ts`, seconds): a work group's "Worked for" leaves out the time the agent waited. */
  ts?: number;
  /** What closed it. `dropped` is the client's own: the hub's state frame stopped listing it. */
  source: ApprovalResolvedData["source"] | "dropped";
  decision?: ApprovalResolvedData["decision"];
  optionId?: string;
  text?: string;
  by?: string;
}

interface ItemBase {
  /** Where the item sits in the session's journal. Timeline items are keyed by it. */
  seq: number;
  ts: number;
  turnId?: string;
}

export interface MessageItem extends ItemBase {
  kind: "message";
  /** The message's own id; it pairs the message with the live text it ended. */
  id: string;
  role: "user" | "assistant" | "system";
  text: string;
  by?: string;
  attachments?: string[];
  /** The command that sent it, for a user message. */
  commandId?: string;
}

export interface ThinkingItem extends ItemBase {
  kind: "thinking";
  id: string;
  text: string;
  durationS?: number;
}

export interface ToolItem extends ItemBase {
  kind: "tool";
  callId: string;
  name?: string;
  summary?: string;
  input?: unknown;
  taskId?: string;
  status: "running" | "ok" | "error" | "cancelled";
  /** The latest `tool.updated` text. */
  text?: string;
  output?: string;
  fileEdits?: FileEdit[];
  completedSeq?: number;
  completedAt?: number;
}

export interface RequestItem extends ItemBase {
  kind: "request";
  requestId: string;
  event: RequestEvent;
  resolution?: Resolution;
}

export interface CompactedItem extends ItemBase {
  kind: "compacted";
  summary?: string;
  tokensBefore?: number;
}

export interface ErrorItem extends ItemBase {
  kind: "error";
  code: string;
  message: string;
  fatal?: boolean;
}

export interface CheckpointItem extends ItemBase {
  kind: "checkpoint";
  what: "created" | "restored";
  checkpointId: string;
  files?: number;
  note?: string;
  /** No checkpoint was taken (G19): `note` says why. */
  skipped?: boolean;
  by?: string;
}

export type TimelineItem =
  | MessageItem
  | ThinkingItem
  | ToolItem
  | RequestItem
  | CompactedItem
  | ErrorItem
  | CheckpointItem;

export interface TurnInfo {
  id: string;
  startedSeq?: number;
  startedAt?: number;
  by?: string;
  text?: string;
  endedSeq?: number;
  endedAt?: number;
  status?: TurnEndedData["status"];
  reason?: string;
  durationS?: number;
}

export interface TaskInfo extends TaskUpdatedData {
  /** The `seq` of its latest update. */
  seq: number;
  /** The `seq` of the first update this client holds: where its row sits. Absent for a task known only from a snapshot's `tasks`. */
  firstSeq?: number;
  /** When that first update was made (the hub's `ts`, seconds). */
  startedAt?: number;
  /** When the update that ended it was made: absent while it runs. */
  endedAt?: number;
  /**
   * Its agent went while it still ran (the session went down, parked or closed, or its keeper was lost): no update
   * will ever end it, and a restarted agent does not know it. Shown ended; never offered Stop again.
   */
  lost?: boolean;
}

/**
 * Where the plan card sits (G20): the `seq` of the newest `plan.updated` this client holds, its turn, and the
 * earliest `seq` of a plan update in that turn (the card stays there while the turn updates it).
 */
export interface PlanAt {
  seq: number;
  firstSeq: number;
  turnId?: string;
}

export interface CheckpointInfo extends Checkpoint {
  /** The `seq` of the `checkpoint.restored` that last restored it. */
  restoredSeq?: number;
  /** The checkpoint saved right before that restore (G19): restoring to it undoes the restore. */
  undoId?: string;
  /** The command id of that restore: its change set carries the same one. */
  restoredBy?: string;
}

/**
 * One `changes.updated` (G19): the files one turn changed, or one restore, as the keeper measured them. Every one is
 * kept, by `seq`, because a turn's footer and a restore's plan need the change sets after a checkpoint, not only the
 * last (`changes`).
 */
export interface ChangeSet {
  seq: number;
  ts: number;
  turnId?: string;
  commandId?: string;
  cause?: "turn" | "restore";
  checkpointId?: string;
  files: ChangedFile[];
  /** Files changed but not listed. */
  more?: number;
}

/** How many change sets the state keeps (the oldest go first). */
export const CHANGE_SETS_KEPT = 500;

export interface CommandRecord {
  commandId: string;
  receipt?: { status: string; reason?: string; op?: string; ts: number };
  result?: {
    op: string;
    ok: boolean;
    note?: string;
    degraded?: boolean;
    cancelled?: boolean;
    requestId?: string;
    launchId?: string;
    ts: number;
  };
}

export interface Notice {
  /** Counts up with each notice, so a view can tell two equal ones apart. */
  n: number;
  kind: string;
  message: string;
  status?: string;
  ts: number;
}

export interface SessionState {
  /** The session key, from the first snapshot or event. */
  session: string | null;
  epoch: number | null;
  /** The highest journaled `seq` seen, raised to the `head` of each state frame and ping. */
  cursor: number;
  /** The hub's boot id, from the last snapshot. A change means the hub restarted. */
  bootId: string | null;
  /** Something to draw: a snapshot, or a catch-up, has been applied. */
  loaded: boolean;
  /** The state frame that ends a catch-up has arrived on the current connection. */
  caughtUp: boolean;
  row: Row | null;
  phase: SessionPhase | null;
  phaseReason: string | null;
  harnessSessionId: string | null;
  caps: Caps | null;
  /**
   * What the session offers to change and the values in force (G34), from the last `session.options` or the
   * snapshot. Null until either has said: a hub without the `session_options` feature never does.
   */
  options: SessionOptions | null;
  /** The `seq` of the `session.options` that last changed each option's value; unknown after a snapshot. */
  optionChangedSeq: Record<string, number>;
  openTurn: string | null;
  turns: TurnInfo[];
  /** Timeline items in journal order, one per `seq`. */
  items: TimelineItem[];
  index: { tool: IdIndex; request: IdIndex };
  /** Messages in progress. */
  live: LiveText[];
  /** Messages a hole in the deltas stopped: appends are ignored until `live[]` replaces the text. */
  stopped: string[];
  /** The requests still open, in the order they were asked. */
  pending: RequestEvent[];
  /** Answers that arrived before their request did (frames out of order), kept until it shows up. */
  earlyAnswers: Record<string, Resolution>;
  plan: PlanUpdatedData | null;
  /** Where the plan card sits; null when no `plan.updated` this client holds says (a plan from before the loaded history). */
  planAt: PlanAt | null;
  tasks: TaskInfo[];
  checkpoints: CheckpointInfo[];
  changes: ChangedFile[] | null;
  /** Every change set held, in `seq` order (G19). */
  changeSets: ChangeSet[];
  queue: QueuedMessage[];
  usage: UsageUpdatedData | null;
  commands: Record<string, CommandRecord>;
  commandOrder: string[];
  lastNotice: Notice | null;
  hasMore: boolean;
  nextBefore: number | null;
  /** The `seq` each kind of state event last applied at; an older one that arrives later is ignored. */
  stateSeq: Record<string, number>;
  /** Frames applied since the state was made: lets a test see work was done. */
  applied: number;
}

export function emptySession(): SessionState {
  return {
    session: null,
    epoch: null,
    cursor: 0,
    bootId: null,
    loaded: false,
    caughtUp: false,
    row: null,
    phase: null,
    phaseReason: null,
    harnessSessionId: null,
    caps: null,
    options: null,
    optionChangedSeq: {},
    openTurn: null,
    turns: [],
    items: [],
    index: { tool: emptyIndex(), request: emptyIndex() },
    live: [],
    stopped: [],
    pending: [],
    earlyAnswers: {},
    plan: null,
    planAt: null,
    tasks: [],
    checkpoints: [],
    changes: null,
    changeSets: [],
    queue: [],
    usage: null,
    commands: {},
    commandOrder: [],
    lastNotice: null,
    hasMore: false,
    nextBefore: null,
    stateSeq: {},
    applied: 0,
  };
}

/** How many answers that came before their request are kept. */
export const EARLY_ANSWERS_KEPT = 50;

/** How many command records the state keeps. */
export const COMMANDS_KEPT = 200;
