// Restore, with its confirm (G19). A restore rewrites the person's files, so it follows G13's rule for an answer that
// cannot be taken back: the first press only opens the confirm, which names every file that will change and keeps its
// own button off for SETTLE_MS; the second press must be a press of its own (press.ts) and posts once.
import { useEffect, useMemo, useRef, useState } from "react";

import { SETTLE_MS } from "../../composer/RequestDock";
import { usePresses } from "../../composer/press";
import { useSessionStore, type ActionResult, type CheckpointInfo, type SessionStore } from "../../core";
import { Button, cx, Icon, Spinner, StateArrow } from "../../ui";
import { cutPath } from "../changes/model";
import { ACTION_LABEL, checkpointHead, checkpointLoaded, restorePlan, type RestorePlan } from "./plan";

/** At most this many paths are named in the confirm; the rest are counted. */
export const PATHS_NAMED = 50;
/** How long "Restoring…" waits for the result before it says it cannot tell (a result the log could not keep). */
export const RESULT_WAIT_MS = 90_000;

type Phase =
  | { kind: "closed" }
  | { kind: "settling"; plan: RestorePlan }
  | { kind: "ready"; plan: RestorePlan }
  | { kind: "posting"; plan: RestorePlan }
  | { kind: "waiting"; plan: RestorePlan; commandId: string }
  | { kind: "done"; message: string }
  | { kind: "failed"; message: string }
  | { kind: "unknown" }
  | { kind: "late" }
  | { kind: "stale" };

function plural(n: number, one: string, many = `${one}s`): string {
  return `${n.toLocaleString("en")} ${n === 1 ? one : many}`;
}

/** Why Restore cannot run right now, or null. */
function blockedBy(
  supported: boolean | null,
  turnOpen: boolean,
  refusal: { message: string } | null,
  loaded: boolean,
  plan: RestorePlan,
): string | null {
  if (supported !== true) return supported === null ? "Checking what this hub can do." : "This hub cannot restore files.";
  if (turnOpen) return "Wait for the turn to end.";
  if (refusal !== null) return refusal.message;
  if (!loaded) return "Load the earlier messages first: this list needs every turn since that checkpoint.";
  if (plan.conflicts.length > 0) {
    return `${plural(plan.conflicts.length, "file")} changed between the agent's turns (${plan.conflicts.slice(0, 3).map((p) => cutPath(p, 80)).join(", ")}). A restore would undo that too, so it is not offered.`;
  }
  if (plan.big.length > 0) return `${plural(plan.big.length, "file")} too large to keep a copy of (${cutPath(plan.big[0] as string, 80)}).`;
  if (plan.files.length === 0 && plan.complete) return "Nothing to restore: the files already match this checkpoint.";
  return null;
}

export interface RestoreControlProps {
  store: SessionStore;
  checkpoint: CheckpointInfo;
  /** The button that opens the confirm: "Restore to before this turn", or "Undo this restore". */
  label: string;
  /** Open the confirm at once: the first press was the footer's. */
  armed?: boolean;
  settleMs?: number;
  resultWaitMs?: number;
}

function doneMessage(note: string | undefined, files: number): string {
  return note !== undefined && note.trim() !== "" ? note.trim() : `Restored ${plural(files, "file")}.`;
}

export function RestoreControl({ store, checkpoint, label, armed = false, settleMs = SETTLE_MS, resultWaitMs = RESULT_WAIT_MS }: RestoreControlProps) {
  const checkpoints = useSessionStore(store, (s) => s.session.checkpoints);
  const changeSets = useSessionStore(store, (s) => s.session.changeSets);
  const items = useSessionStore(store, (s) => s.session.items);
  const openTurn = useSessionStore(store, (s) => s.session.openTurn);
  const phase = useSessionStore(store, (s) => s.session.phase);
  const supported = useSessionStore(store, (s) => s.restoreSupported);
  const connection = useSessionStore(store, (s) => s.connection);
  const caughtUp = useSessionStore(store, (s) => s.session.caughtUp);
  const commands = useSessionStore(store, (s) => s.session.commands);
  const session = useMemo(() => ({ checkpoints, changeSets, items }), [checkpoints, changeSets, items]);
  const head = useMemo(() => checkpointHead(session), [session]);
  const loaded = useMemo(() => checkpointLoaded(session, checkpoint.checkpoint_id), [session, checkpoint.checkpoint_id]);
  const turnOpen = openTurn !== null || phase === "running" || phase === "waiting";
  // The store's own gate (G11) reads the connection, the catch-up and the row: each is subscribed to, so a change in
  // any of them draws this again and the gate is asked again.
  const row = useSessionStore(store, (s) => s.session.row);
  const refusal = useMemo(() => store.getState().refusal(), [store, connection, caughtUp, row]);

  const [state, setState] = useState<Phase>(() => ({ kind: "closed" }));
  const posting = useRef(false);
  const presses = usePresses();
  const confirmRef = useRef<HTMLDivElement | null>(null);

  const open = () => {
    const plan = restorePlan(session, checkpoint);
    presses.clear();
    // A plan that would change nothing stays closed, where it says why.
    if (plan.complete && plan.files.length === 0 && plan.unlisted === 0) setState({ kind: "closed" });
    else setState({ kind: "settling", plan });
  };

  // The footer's press opened the panel with the confirm already asked for.
  const armedOnce = useRef(false);
  useEffect(() => {
    if (armed && !armedOnce.current) {
      armedOnce.current = true;
      open();
    }
    // `open` reads the session of this render; armed is a one-time signal.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [armed]);

  // The confirm's button stays off for a moment after it appears, so the second click of a double click lands on
  // nothing.
  useEffect(() => {
    if (state.kind !== "settling") return;
    const timer = setTimeout(() => setState((now) => (now.kind === "settling" ? { kind: "ready", plan: now.plan } : now)), settleMs);
    return () => clearTimeout(timer);
  }, [state, settleMs]);

  // New checkpoint or change events while the confirm is open: the list it shows may no longer be true.
  useEffect(() => {
    if ((state.kind === "settling" || state.kind === "ready") && state.plan.at !== head) setState({ kind: "stale" });
  }, [state, head]);

  // The result of the restore that was posted.
  useEffect(() => {
    if (state.kind !== "waiting") return;
    const record = commands[state.commandId];
    const result = record?.result;
    if (result === undefined) {
      // A refusal can arrive as the rejected receipt alone (a satellite's, uploaded before the route's answer).
      if (record?.receipt?.status === "rejected") setState({ kind: "failed", message: record.receipt.reason ?? "The restore was refused." });
      return;
    }
    if (result.ok) setState({ kind: "done", message: doneMessage(result.note, state.plan.files.length) });
    else setState({ kind: "failed", message: result.note ?? "The restore did not run." });
  }, [state, commands]);

  // A result that never comes (the session's log could not keep it): after a while, say so instead of waiting on.
  useEffect(() => {
    if (state.kind !== "waiting") return;
    const commandId = state.commandId;
    const timer = setTimeout(() => setState((now) => (now.kind === "waiting" && now.commandId === commandId ? { kind: "late" } : now)), resultWaitMs);
    return () => clearTimeout(timer);
  }, [state, resultWaitMs]);

  // A reconnect that caught up through a snapshot skips results: each catch-up while waiting asks the hub for this
  // command's stored answer instead.
  const waitingFor = state.kind === "waiting" ? state.commandId : null;
  const waitingFiles = state.kind === "waiting" ? state.plan.files.length : 0;
  const wasCaughtUp = useRef(caughtUp);
  useEffect(() => {
    const came = caughtUp && !wasCaughtUp.current;
    wasCaughtUp.current = caughtUp;
    if (!came || waitingFor === null) return;
    let gone = false;
    void store
      .getState()
      .lookupCommand(waitingFor)
      .then((found) => {
        if (gone || found === null) return;
        setState((now) => {
          if (now.kind !== "waiting" || now.commandId !== waitingFor) return now;
          if (found.result !== undefined) {
            return found.result.ok
              ? { kind: "done", message: doneMessage(found.result.note, waitingFiles) }
              : { kind: "failed", message: found.result.note ?? "The restore did not run." };
          }
          if (found.receipt === "rejected") return { kind: "failed", message: found.reason ?? "The hub refused the restore." };
          return now;
        });
      });
    return () => {
      gone = true;
    };
  }, [caughtUp, waitingFor, waitingFiles, store]);

  // Focus goes to the confirm when it opens, so a keyboard or screen reader lands on the list it must read.
  useEffect(() => {
    if (state.kind === "settling") confirmRef.current?.focus();
  }, [state.kind]);

  const plan = state.kind === "settling" || state.kind === "ready" || state.kind === "posting" || state.kind === "waiting" ? state.plan : null;
  const blocked = plan === null ? null : blockedBy(supported, turnOpen, refusal, loaded, plan);
  const canPress = state.kind === "ready" && blocked === null;

  const confirm = async () => {
    if (state.kind !== "ready" || blocked !== null || posting.current) return;
    posting.current = true;
    const shown = state.plan;
    setState({ kind: "posting", plan: shown });
    let result: ActionResult;
    try {
      result = await store.getState().restore(shown.checkpointId, shown.at, shown.complete ? shown.files.length + shown.kept.length : undefined);
    } finally {
      posting.current = false;
    }
    if (result.ok) setState({ kind: "waiting", plan: shown, commandId: result.commandId });
    else if (result.reason === "network") setState({ kind: "unknown" });
    else setState({ kind: "failed", message: result.message });
  };

  if (state.kind === "closed" || state.kind === "done" || state.kind === "failed" || state.kind === "unknown" || state.kind === "late" || state.kind === "stale") {
    const disabled = supported !== true || turnOpen;
    // Nothing a restore could change: say why instead of offering a button that would restore nothing.
    const preview = state.kind === "closed" ? restorePlan(session, checkpoint) : null;
    if (preview !== null && preview.files.length === 0 && preview.complete) {
      return (
        <p className="text-xs text-secondary" data-restore="nothing">
          {preview.kept.length > 0
            ? `Nothing to restore: the restore cannot be sure the agent made ${preview.kept.length === 1 ? "the file it added, so it keeps it" : "the files it added, so it keeps them"}.`
            : preview.conflicts.length > 0 || preview.big.length > 0
              ? (blockedBy(supported, turnOpen, refusal, loaded, preview) ?? "Nothing to restore.")
              : "Nothing to restore: the files already match this checkpoint, or the session's keeper did not measure these changes."}
        </p>
      );
    }
    return (
      <div className="space-y-2" data-restore={state.kind}>
        <Button
          aria-describedby={disabled ? `why-${checkpoint.checkpoint_id}` : undefined}
          disabled={disabled}
          onClick={open}
          tone="danger"
        >
          <Icon className="size-3.5" name="retry" />
          {state.kind === "stale" ? "Look again" : label}
        </Button>
        {disabled ? (
          <p className="text-xs text-muted" id={`why-${checkpoint.checkpoint_id}`}>
            {supported === true ? "Wait for the turn to end." : supported === null ? "Checking what this hub can do." : "This hub cannot restore files."}
          </p>
        ) : null}
        <Outcome state={state} />
      </div>
    );
  }

  const shown = (plan as RestorePlan).files.slice(0, PATHS_NAMED);
  const rest = (plan as RestorePlan).files.length - shown.length + (plan as RestorePlan).unlisted;
  const status =
    state.kind === "posting" || state.kind === "waiting"
      ? "Restoring the files."
      : blocked !== null
        ? blocked
        : state.kind === "settling"
          ? "One moment, then press again."
          : `Press Restore to change ${plural((plan as RestorePlan).files.length + (plan as RestorePlan).unlisted, "file")}.`;
  const count = (plan as RestorePlan).files.length + (plan as RestorePlan).unlisted;
  return (
    <div
      ref={confirmRef}
      aria-labelledby={`restore-title-${checkpoint.checkpoint_id}`}
      className="space-y-3 rounded-card border border-border-strong bg-card p-3 outline-none"
      data-restore={state.kind}
      role="group"
      tabIndex={-1}
    >
      <div className="space-y-1">
        <p className="text-sm font-medium text-primary" id={`restore-title-${checkpoint.checkpoint_id}`}>
          {label}?
        </p>
        <p className="text-xs text-secondary">
          These files go back to how they were at this checkpoint. The conversation stays as it is: the agent still remembers the turns
          after it.
        </p>
      </div>
      {shown.length > 0 ? (
        <ul aria-label="Files that will change" className="max-h-48 space-y-0.5 overflow-y-auto rounded-block border border-border bg-subtle px-2 py-1.5">
          {shown.map((file) => (
            <li key={file.path} className="flex min-w-0 items-baseline gap-2 text-xs">
              <span className={cx("shrink-0", file.action === "remove" || file.action === "remove_if_new" ? "text-danger-text" : "text-secondary")}>{ACTION_LABEL[file.action]}</span>{" "}
              <code className="min-w-0 truncate font-mono text-primary" title={file.path}>
                {cutPath(file.path)}
              </code>
            </li>
          ))}
        </ul>
      ) : null}
      {rest > 0 ? <p className="text-xs text-secondary">and {plural(rest, "more file")}{(plan as RestorePlan).complete ? "" : " this list does not name"}.</p> : null}
      {(plan as RestorePlan).kept.length > 0 ? (
        <p className="text-xs text-secondary" data-kept="">
          Kept, since the restore cannot be sure the agent made {(plan as RestorePlan).kept.length === 1 ? "it" : "them"}:{" "}
          {(plan as RestorePlan).kept.slice(0, 10).map((path, index) => (
            <span key={path}>
              {index > 0 ? ", " : ""}
              <code className="font-mono text-primary">{cutPath(path, 120)}</code>
            </span>
          ))}
          {(plan as RestorePlan).kept.length > 10 ? ` and ${(plan as RestorePlan).kept.length - 10} more` : ""}.
        </p>
      ) : null}
      <p aria-live="polite" className={cx("flex items-center gap-1.5 text-xs", blocked !== null ? "text-warning-text" : "text-secondary")} data-status="">
        {state.kind === "posting" || state.kind === "waiting" ? <Spinner /> : blocked !== null ? <StateArrow colour="yellow" /> : null}
        {status}
      </p>
      <div className="flex flex-wrap gap-2">
        <Button
          className="min-w-32 justify-center"
          disabled={!canPress}
          onClick={(event) => {
            if (!presses.counts(event, "restore")) return;
            void confirm();
          }}
          onKeyDown={(event) => presses.key(event, "restore", canPress)}
          onKeyUp={() => presses.keyUp()}
          onPointerDown={() => presses.down("restore", canPress)}
          tone="danger"
        >
          {state.kind === "posting" || state.kind === "waiting" ? "Restoring…" : `Restore ${plural(count, "file")}`}
        </Button>
        <Button disabled={state.kind === "posting" || state.kind === "waiting"} onClick={() => setState({ kind: "closed" })}>
          Cancel
        </Button>
      </div>
    </div>
  );
}

function Outcome({ state }: { state: Phase }) {
  if (state.kind === "done") {
    return (
      <p aria-live="polite" className="flex items-start gap-1.5 text-xs text-secondary break-words" data-outcome="done">
        <StateArrow className="mt-0.5" colour="green" />
        <span>{state.message}</span>
      </p>
    );
  }
  if (state.kind === "late") {
    return (
      <p aria-live="polite" className="flex items-start gap-1.5 text-xs text-warning-text" data-outcome="late">
        <StateArrow className="mt-0.5" colour="yellow" />
        The restore has not reported back. The session's keeper took it, but no result has come: check the files before you try
        again.
      </p>
    );
  }
  if (state.kind === "failed") {
    return (
      <p aria-live="polite" className="flex items-start gap-1.5 text-xs text-danger-text break-words" data-outcome="failed">
        <StateArrow className="mt-0.5" colour="red" />
        <span>{state.message}</span>
      </p>
    );
  }
  if (state.kind === "unknown") {
    return (
      <p aria-live="polite" className="flex items-start gap-1.5 text-xs text-warning-text" data-outcome="unknown">
        <StateArrow className="mt-0.5" colour="yellow" />
        We could not tell whether the restore reached the hub. Check the files before you try again.
      </p>
    );
  }
  if (state.kind === "stale") {
    return (
      <p aria-live="polite" className="flex items-start gap-1.5 text-xs text-warning-text" data-outcome="stale">
        <StateArrow className="mt-0.5" colour="yellow" />
        The files changed while you were looking. Nothing was restored; look again.
      </p>
    );
  }
  return null;
}
