import { useCallback, useEffect, useRef, useState } from "react";

import { gateConnected, useSessionStore, type SessionStore } from "../core";
import { usePresses } from "../composer/press";
import { asArrived } from "../session/format";
import { cx, Spinner, StateArrow } from "../ui";
import type { Cause } from "./cause";
import { afterAnswer, canPress, WAIT_MS, type Phase } from "./continue";

/** How long after the bar shows a new cause its button stays off: a press aimed at what the bar slid under. */
export const SETTLE_MS = 500;

export interface ReadOnlyNoticeProps {
  store: SessionStore;
  cause: Cause;
  settleMs?: number;
  waitMs?: number;
}

/** A line of the bar. `code` is the hub's error code, kept on the line for tests and tools, never shown to the person. */
function Line({ children, alert = false, code }: { children: string; alert?: boolean; code?: string }) {
  return (
    <p className={cx("text-xs", alert ? "text-danger-text" : "text-secondary")} data-refusal-code={code === undefined || code === "" ? undefined : code} role={alert ? "alert" : undefined}>
      {children}
    </p>
  );
}

/**
 * What stands in the composer's place for a session this view cannot write to: the reason, as the hub gave it, and
 * where the hub can resume the session, "Continue in SWE". One press posts one command. The row decides when it
 * worked: the session becomes attached, and the composer replaces this bar, so nothing here clears itself.
 */
export function ReadOnlyNotice({ store, cause, settleMs = SETTLE_MS, waitMs = WAIT_MS }: ReadOnlyNoticeProps) {
  const [phase, setPhase] = useState<Phase>({ name: "idle" });
  const [settled, setSettled] = useState(false);
  const presses = usePresses();
  const connection = useSessionStore(store, (s) => s.connection);
  const caughtUp = useSessionStore(store, (s) => s.session.caughtUp);
  const refusal = gateConnected(connection, { caughtUp });
  const live = refusal === null;
  const sending = useRef(false);
  const mounted = useRef(true);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      if (timer.current !== null) clearTimeout(timer.current);
    };
  }, []);

  const label = phase.name === "refused" || phase.name === "failed" ? "Try again" : "Continue in SWE";

  // A new bar settles, and forgets what a press of the old one did (a post still out keeps its place: its answer is
  // still true). A button that changes what it does ("Try again" after a refusal) settles again too: the second
  // click of a double click must not post a second attach.
  const lastCause = useRef(cause.key);
  useEffect(() => {
    if (lastCause.current !== cause.key) {
      lastCause.current = cause.key;
      if (!sending.current) {
        if (timer.current !== null) clearTimeout(timer.current);
        setPhase({ name: "idle" });
      }
    }
    setSettled(false);
    presses.clear();
    const wait = setTimeout(() => setSettled(true), settleMs);
    return () => clearTimeout(wait);
  }, [cause.key, label, settleMs, presses]);

  const press = useCallback(async () => {
    // One press, one request: a second click gets in before the phase is drawn.
    if (sending.current) return;
    sending.current = true;
    setPhase({ name: "pending" });
    try {
      const answer = await store.getState().continueInSwe();
      // The row changed meanwhile and the composer took this bar's place: nothing is left to draw.
      if (!mounted.current) return;
      const next = afterAnswer(answer);
      setPhase(next);
      if (next.name === "pending" || next.name === "asked") {
        // The hub took it. The row says when it worked; if it does not, say so rather than spin for ever.
        timer.current = setTimeout(() => {
          if (mounted.current) setPhase(next.name === "asked" ? { name: "quiet" } : { name: "unseen" });
        }, waitMs);
      }
    } finally {
      sending.current = false;
    }
  }, [store, waitMs]);

  const ready = canPress(phase, settled, live);
  const busy = phase.name === "pending" || phase.name === "asked";
  const where = cause.machine ?? "that machine";
  return (
    <div className="flex flex-col gap-1.5" data-readonly={cause.kind}>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <p className="flex min-w-0 flex-1 basis-56 items-start gap-2 text-sm text-secondary" role="status">
          <StateArrow className="mt-1" colour="grey" />
          <span className="min-w-0 break-words whitespace-pre-wrap" data-untrusted="reason">
            {cause.sentence}
          </span>
        </p>
        {cause.canContinue ? (
          <button
            aria-disabled={ready ? undefined : true}
            className={cx(
              "sv-press inline-flex h-8 shrink-0 items-center gap-1.5 rounded-control border border-border bg-card px-3 text-sm font-medium text-primary motion-safe:transition-colors",
              "hover:bg-hover focus-visible:outline-2 focus-visible:outline-interactive aria-disabled:cursor-not-allowed aria-disabled:opacity-50 aria-disabled:hover:bg-card",
            )}
            data-continue
            onClick={(click) => {
              if (!presses.counts(click, "continue") || !ready) return;
              void press();
            }}
            onKeyDown={(key) => presses.key(key, "continue", ready)}
            onKeyUp={() => presses.keyUp()}
            onPointerDown={() => presses.down("continue", ready)}
            type="button"
          >
            {busy ? <Spinner /> : null}
            {label}
          </button>
        ) : null}
      </div>
      {cause.detail !== "" ? (
        <p className="min-w-0 pl-5 text-xs break-words whitespace-pre-wrap text-secondary" data-untrusted="continue-reason">
          {asArrived(cause.detail)}
        </p>
      ) : null}
      {cause.detailHidden > 0 ? <Line>{`${cause.detailHidden.toLocaleString("en-US")} more characters not shown.`}</Line> : null}
      {cause.hidden > 0 ? <Line>{`${cause.hidden.toLocaleString("en-US")} more characters not shown.`}</Line> : null}
      {phase.name === "pending" ? <Line>Continuing in SWE.</Line> : null}
      {phase.name === "asked" ? <Line>{`Asked ${where} to continue this session. Waiting for it to answer.`}</Line> : null}
      {phase.name === "quiet" ? <Line>{`${where === "that machine" ? "That machine has" : `${where} has`} not answered. Nothing has changed here yet.`}</Line> : null}
      {phase.name === "unseen" ? <Line>The hub said it continued this session, but this view has not seen it change. Reload the page if the message box does not appear.</Line> : null}
      {phase.name === "refused" ? (
        <Line alert code={phase.code}>
          {asArrived(phase.message)}
        </Line>
      ) : null}
      {phase.name === "failed" ? <Line alert>{`The hub did not answer, so the session may or may not have been continued. Check it before trying again. ${asArrived(phase.message)}`}</Line> : null}
      {phase.name === "unsent" ? <Line alert>{asArrived(phase.message)}</Line> : null}
      {!live && phase.name !== "unsent" && refusal !== null && refusal.message !== "" ? <Line>{asArrived(refusal.message)}</Line> : null}
    </div>
  );
}
