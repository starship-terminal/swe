import { useEffect, useState } from "react";

import { useSessionStore, type SessionStore } from "../../core";
import { usePresses } from "../../composer/press";
import { cx, Icon, Spinner } from "../../ui";

/** How long an armed Stop waits before the second press counts: the dock's settle wait (G13). */
export const STOP_SETTLE_MS = 500;

type Phase = "idle" | "armed" | "sending" | "sent";

/**
 * Stop for one running task (G20). Stopping loses the task's unfinished work (it never reaches the agent and cannot
 * be resumed), so it asks twice, as G13's lasting answers do: the first press arms it, and the second counts only
 * after `settleMs` and only from a press that started then. Cancel, or the task ending, disarms it. One press sends
 * one `stop_task` command with its own command id; nothing more is sent while it is on its way or once it was taken.
 * A taken command is followed to its end: the hub's receipt only says the keeper has it, and the agent can still
 * refuse it or time out (`command.result` `ok: false`, or a `rejected` receipt); then the reason shows and Stop is
 * offered again.
 */
export function StopTask({ store, taskId, name, settleMs = STOP_SETTLE_MS }: { store: SessionStore; taskId: string; name: string; settleMs?: number }) {
  const [phase, setPhase] = useState<Phase>("idle");
  const [ready, setReady] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [sent, setSent] = useState<string | null>(null);
  // What the hub says became of the command sent: null while nothing says it failed.
  const failure = useSessionStore(store, (s) => {
    const record = sent === null ? undefined : s.session.commands[sent];
    if (record?.result !== undefined && !record.result.ok) return record.result.note || "The agent did not stop it.";
    if (record?.receipt?.status === "rejected") return record.receipt.reason || "The hub refused it.";
    return null;
  });
  useEffect(() => {
    if (failure === null || phase !== "sent") return;
    setSent(null);
    setPhase("idle");
    setError(failure);
  }, [failure, phase]);
  const refusal = useSessionStore(store, (s) => s.refusal()?.message ?? null);
  const presses = usePresses();

  useEffect(() => {
    if (phase !== "armed") return;
    setReady(false);
    presses.clear();
    const timer = setTimeout(() => setReady(true), settleMs);
    return () => clearTimeout(timer);
  }, [phase, settleMs]);

  const blocked = refusal !== null || phase === "sending" || phase === "sent";
  const press = async (): Promise<void> => {
    setPhase("sending");
    setError(null);
    const result = await store.getState().stopTask(taskId);
    if (result.ok) {
      setSent(result.commandId);
      setPhase("sent");
    } else {
      setPhase("idle");
      setError(result.message);
    }
  };
  const armedWaiting = phase === "armed" && !ready;
  const label = phase === "armed" ? "Press again to stop" : phase === "sending" || phase === "sent" ? "Stopping" : "Stop";

  return (
    // Two children of the row it sits in: the buttons beside the header (they wrap under it when the row is narrow)
    // and the note on a line of its own, so arming never squeezes the header.
    <>
      <div className="ml-auto flex shrink-0 items-center gap-2 pr-1" data-stop={phase}>
        <button
          aria-disabled={blocked || armedWaiting ? true : undefined}
          aria-label={phase === "idle" ? `Stop ${name}` : phase === "armed" ? `Press again to stop ${name}` : `Stopping ${name}`}
          className={cx(
            "inline-flex h-7 shrink-0 items-center gap-1.5 rounded-control border px-2.5 text-xs font-medium motion-safe:transition-colors focus-visible:outline-2 focus-visible:outline-interactive",
            phase === "armed" ? "border-danger text-danger-text" : "border-border text-primary",
            blocked || armedWaiting ? "cursor-not-allowed opacity-60" : "hover:bg-hover",
          )}
          data-armed={phase === "armed" ? true : undefined}
          onClick={(click) => {
            if (!presses.counts(click, "stop") || blocked) return;
            if (phase === "idle") {
              setError(null);
              setPhase("armed");
              return;
            }
            if (phase === "armed" && ready) void press();
          }}
          onKeyDown={(key) => presses.key(key, "stop", !blocked && !armedWaiting)}
          onKeyUp={() => presses.keyUp()}
          onPointerDown={() => presses.down("stop", !blocked && !armedWaiting)}
          title={refusal ?? undefined}
          type="button"
        >
          {phase === "sending" || phase === "sent" ? <Spinner /> : <Icon className="size-3" name="stop" />}
          {label}
        </button>
        {phase === "armed" ? (
          <button
            className="text-xs text-secondary underline focus-visible:outline-2 focus-visible:outline-interactive"
            onClick={() => setPhase("idle")}
            type="button"
          >
            Cancel
          </button>
        ) : null}
      </div>
      <p aria-live="polite" className={cx("basis-full px-2 pb-1 text-right text-xs", error !== null ? "text-danger-text" : "text-secondary", error === null && phase !== "armed" && "sr-only")} role="status">
        {error !== null
          ? `Not stopped: ${error}`
          : phase === "armed"
            ? `Stopping ends it now; what it has not finished is lost.${ready ? "" : " One moment."}`
            : phase === "sent"
              ? "Asked the agent to stop it."
              : refusal !== null
                ? refusal
                : ""}
      </p>
    </>
  );
}
