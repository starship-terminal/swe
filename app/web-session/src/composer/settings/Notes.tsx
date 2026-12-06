import type { FailedChange, PendingChange } from "../../core";
import { asArrived } from "../../session/format";
import { Spinner } from "../../ui";
import { ErrorNote } from "../ErrorNote";

/**
 * What sits under a row of the sheet about the change that concerns it: where the change is (sent and waiting for
 * the hub, or next behind another one, and why it is waiting), or why it did not take, in the hub's own words.
 * The error is an `ErrorNote`: no danger-coloured text goes on the glass (G13).
 */
export function Notes({ pending, error, doing }: { pending: PendingChange<unknown> | null; error: FailedChange<unknown> | null; doing: string }) {
  return (
    <>
      {pending !== null ? (
        <p className="flex items-start gap-1.5 px-3 pb-2 text-xs text-secondary" data-pending={pending.commandId === null ? "next" : "sent"} role="status">
          <Spinner className="mt-0.5" />
          <span className="min-w-0 break-words">
            {pending.commandId === null ? "Next: sent once the change before it is done." : `${doing}. Waiting for the hub to confirm.`}
            {pending.waiting !== null ? ` Waiting: ${asArrived(pending.waiting)}` : ""}
          </span>
        </p>
      ) : null}
      {error !== null ? (
        <div className="px-2 pb-2">
          <ErrorNote data-change-error>{`Not changed: ${asArrived(error.message)}`}</ErrorNote>
        </div>
      ) : null}
    </>
  );
}
