// What a restore to a checkpoint will do, worked out from the change sets the client holds (G19,
// docs/specs/G19-checkpoints.md, "The plan the confirm shows"). Pure, so every rule is tested on its own.
//
// The keeper decides with the full picture and refuses whatever this cannot see (a file changed since the last turn
// ended); this list is what the person reads before the second press, and the restore carries `at` and `files` so
// the keeper refuses when the list it would act on is not this one.
import type { ChangeSet, CheckpointInfo, SessionState } from "../../core";

/** `remove_if_new`: a file a later turn added that the keeper was not sure that turn made; the keeper decides again. */
export type RestoreAction = "put_back" | "remove" | "remove_if_new" | "bring_back";

export interface PlanFile {
  path: string;
  action: RestoreAction;
}

export interface RestorePlan {
  checkpointId: string;
  /** Files the checkpoint's own turn added that the keeper cannot be sure it made (the checkpoint did not look where
   * they are, or their dates say they may be older): the keeper keeps them. Named in the confirm and counted in the
   * restore's `files`. */
  kept: string[];
  /** The `seq` of the newest checkpoint or change event the plan was drawn from: the restore's `at`. */
  at: number;
  /** Every file the restore changes, by path. */
  files: PlanFile[];
  /** Files changed between turns (by someone else, as far as the change sets show): the restore is not offered. */
  conflicts: string[];
  /** Files too large to keep a copy of: the restore is not offered. */
  big: string[];
  /** Every change set after the checkpoint listed all its files: `files.length` is the exact count. */
  complete: boolean;
  /** Files changed but not listed by those change sets. */
  unlisted: number;
}

type Held = Pick<SessionState, "checkpoints" | "changeSets" | "items">;

/** The `seq` of the newest checkpoint or change event held: what the keeper compares a restore's `at` with. */
export function checkpointHead(session: Held): number {
  let head = 0;
  for (const c of session.checkpoints) head = Math.max(head, c.seq, c.restoredSeq ?? 0);
  for (const set of session.changeSets) head = Math.max(head, set.seq);
  for (const item of session.items) if (item.kind === "checkpoint") head = Math.max(head, item.seq);
  return head;
}

/** The checkpoint a turn started from, if the keeper took one (or tried to). */
export function checkpointOfTurn(checkpoints: readonly CheckpointInfo[], turnId: string): CheckpointInfo | undefined {
  // The newest, should a turn id ever come back after an agent restart.
  for (let i = checkpoints.length - 1; i >= 0; i--) {
    const c = checkpoints[i] as CheckpointInfo;
    if (c.turn_id === turnId) return c;
  }
  return undefined;
}

/** The change set a turn ended with (the keeper's measure of what the agent changed), if it changed anything. */
export function changeSetOfTurn(sets: readonly ChangeSet[], turnId: string): ChangeSet | undefined {
  for (let i = sets.length - 1; i >= 0; i--) {
    const set = sets[i] as ChangeSet;
    if (set.cause !== "restore" && set.turnId === turnId) return set;
  }
  return undefined;
}

/** The change sets after `seq`, oldest first. */
function after(sets: readonly ChangeSet[], seq: number): ChangeSet[] {
  return sets.filter((set) => set.seq > seq);
}

interface Track {
  from: string | undefined;
  to: string | undefined;
  broken: boolean;
  big: boolean;
  /** How many change sets touch it. */
  sets: number;
  /** Its first listing was an add the keeper was not sure the agent made. */
  unsure: boolean;
  /** That first listing is the checkpoint's own turn's: `unsure` was judged against this checkpoint. */
  own: boolean;
}

/**
 * The plan of a restore to `checkpoint`. For each path the change sets after it touch: what it held at the
 * checkpoint (the first set's `from`) and what it holds now (the last set's `to`). A path whose two agree is left out:
 * the agent changed it back. A path whose `from` in one set is not the `to` of the set before it changed between
 * them, outside the agent's turns.
 */
export function restorePlan(session: Held, checkpoint: CheckpointInfo): RestorePlan {
  const tracks = new Map<string, Track>();
  let unlisted = 0;
  for (const set of after(session.changeSets, checkpoint.seq)) {
    unlisted += set.more ?? 0;
    for (const file of set.files) {
      const known = tracks.get(file.path);
      if (known === undefined) {
        tracks.set(file.path, {
          from: file.from,
          to: file.to,
          broken: false,
          big: file.big === true,
          sets: 1,
          unsure: file.kind === "add" && file.unsure === true,
          own: set.cause !== "restore" && set.turnId !== undefined && set.turnId === checkpoint.turn_id,
        });
      } else {
        if (known.to !== file.from) known.broken = true;
        known.to = file.to;
        known.sets += 1;
      }
    }
  }
  const files: PlanFile[] = [];
  const conflicts: string[] = [];
  const big: string[] = [];
  const kept: string[] = [];
  for (const [path, track] of [...tracks].sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))) {
    if (track.from === track.to) continue;
    // A restore removes a file only when sure the agent made it. The keeper's doubt about a file the checkpoint's own
    // turn added is this checkpoint's: kept. A later turn's doubt was about its own start, so the keeper decides.
    if (track.from === undefined && track.unsure && track.own && track.sets === 1) {
      kept.push(path);
      continue;
    }
    files.push({
      path,
      action: track.from === undefined ? (track.unsure ? "remove_if_new" : "remove") : track.to === undefined ? "bring_back" : "put_back",
    });
    if (track.broken) conflicts.push(path);
    // `big` is about either side of one change set: it speaks for the checkpoint and now only when one set touches the
    // file. Otherwise the keeper, which has both, decides.
    if (track.big && track.sets === 1) big.push(path);
  }
  return {
    checkpointId: checkpoint.checkpoint_id,
    kept,
    at: checkpointHead(session),
    files,
    conflicts,
    big,
    complete: unlisted === 0,
    unlisted,
  };
}

/** Whether the timeline holds the checkpoint's own event, so every change set after it is held too. */
export function checkpointLoaded(session: Pick<SessionState, "items">, checkpointId: string): boolean {
  return session.items.some((item) => item.kind === "checkpoint" && item.what === "created" && item.checkpointId === checkpointId);
}

export const ACTION_LABEL: Record<RestoreAction, string> = {
  put_back: "Put back",
  remove: "Remove",
  remove_if_new: "Remove if new",
  bring_back: "Bring back",
};
