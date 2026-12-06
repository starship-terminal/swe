import { useMemo, useState, type KeyboardEvent, type MutableRefObject } from "react";

import type { OptionView, SessionStore } from "../../core";
import { cx, Icon, Spinner } from "../../ui";
import type { Presses } from "../press";
import { CHOICES_READ, filterChoices, ROWS_SHOWN, shown, type Choice, type ChoiceList as Read, NAME_CHARS } from "./choices";
import { Notes } from "./Notes";
import { pickOption, type ChangeName } from "./pick";

interface Props {
  store: SessionStore;
  name: Extract<ChangeName, "model" | "effort">;
  /** "model", "effort": for the list's name and its empty search. */
  noun: string;
  view: OptionView<string>;
  /** The agent's list as read; null when it sent none. */
  list: Read | null;
  query: string;
  presses: Presses;
  /** The sheet has been up long enough for a press to count, and is not closing. */
  ready: boolean;
  /** The sheet is closing: a pick that arrives then sends nothing. */
  closing: MutableRefObject<boolean>;
}

/** The change that concerns `value`, or any change with `null` (a list with no row to put it under). */
function NotesFor({ view, value, noun }: { view: OptionView<string>; value: string | null; noun: string }) {
  const pending = view.pending !== null && (value === null || view.pending.value === value) ? view.pending : null;
  const error = view.error !== null && (value === null || view.error.value === value) ? view.error : null;
  return <Notes doing={`Changing the ${noun}`} error={error} pending={pending} />;
}

/**
 * The agent's own list of values for one option, as rows with a check on the one the hub says is in force. A row
 * is a press that sends once (`pickOption`), counts only if it is its own (`press.ts`) and never while the sheet is
 * closing. A list the agent did not send shows the current value alone and says so.
 */
export function ChoiceList({ store, name, noun, view, list, query, presses, ready, closing }: Props) {
  // The row a Tab or the arrow keys land on: the one the person last moved to, else the value in force, else the first.
  const [active, setActive] = useState<number | null>(null);
  const matches = useMemo(() => (list === null ? [] : filterChoices(list.list, query)), [list, query]);

  if (list === null) {
    return (
      <div className="rounded-glass border border-border bg-subtle px-3 py-2.5 text-sm" data-choices="none">
        <p className="break-words" data-current-value>
          {view.value === "" ? `No ${noun} is named yet.` : shown(view.value, NAME_CHARS)}
        </p>
        <p className="mt-1 text-xs text-secondary">{`The list of ${noun}s was not available, so the ${noun} cannot be changed from here.`}</p>
        <NotesFor noun={noun} value={null} view={view} />
      </div>
    );
  }

  const searching = query.trim() !== "";
  let rows: Choice[] = matches.slice(0, ROWS_SHOWN);
  // A long list keeps the value in force in view, at the top, even when it is past the rows drawn.
  if (!searching && view.value !== "" && !rows.some((row) => row.id === view.value)) {
    const found = list.list.find((entry) => entry.id === view.value);
    if (found !== undefined) rows = [found, ...rows.slice(0, ROWS_SHOWN - 1)];
  }
  const offList = !searching && view.value !== "" && !list.list.some((entry) => entry.id === view.value);
  const hidden = Math.max(0, matches.length - ROWS_SHOWN);
  const inForce = rows.findIndex((row) => row.id === view.value);
  const tabbable = Math.min(active ?? Math.max(0, inForce), Math.max(0, rows.length - 1));
  const label = `${noun[0]?.toUpperCase() ?? ""}${noun.slice(1)}s`;

  const onKeyDown = (event: KeyboardEvent<HTMLUListElement>): void => {
    const keys = ["ArrowDown", "ArrowUp", "Home", "End"];
    if (!keys.includes(event.key)) return;
    const options = Array.from(event.currentTarget.querySelectorAll<HTMLElement>('[role="option"]'));
    if (options.length === 0) return;
    event.preventDefault();
    const at = options.indexOf(document.activeElement as HTMLElement);
    const next = event.key === "Home" ? 0 : event.key === "End" ? options.length - 1 : Math.max(0, Math.min(options.length - 1, at + (event.key === "ArrowDown" ? 1 : -1)));
    options[next]?.focus();
    setActive(next);
  };

  return (
    <div data-choices={name}>
      <ul aria-disabled={!view.canChange} aria-label={label} className="flex flex-col overflow-hidden rounded-glass border border-border bg-subtle" onKeyDown={onKeyDown} role="listbox">
        {offList ? (
          <li className="border-b border-divider last:border-b-0" role="presentation">
            <div aria-selected="true" className="flex items-start gap-2 px-3 py-2.5 text-sm" data-choice-off-list role="option">
              <span className="flex min-w-0 flex-1 flex-col">
                <span className="break-words">{shown(view.value, NAME_CHARS)}</span>
                <span className="text-xs text-secondary">{`In force now, and not in the agent's list of ${noun}s.`}</span>
              </span>
              <Icon className="mt-0.5 size-4 shrink-0" name="check" />
            </div>
          </li>
        ) : null}
        {rows.map((row, index) => {
          const current = row.id === view.value;
          const waiting = view.pending !== null && view.pending.value === row.id;
          const id = `${name}:${index}`;
          return (
            <li key={`${index}:${row.id}`} className="border-b border-divider last:border-b-0" role="presentation">
              <button
                aria-disabled={!view.canChange}
                aria-selected={current}
                className={cx(
                  "flex min-h-11 w-full items-start gap-2 px-3 py-2.5 text-left text-sm focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-interactive motion-safe:transition-colors",
                  view.canChange ? "hover:bg-hover" : "cursor-not-allowed opacity-60",
                  current && "bg-selected",
                )}
                data-choice={row.id}
                data-current={current}
                onClick={(click) => {
                  // Counted first: it spends what the press was made of, whether or not the pick goes on.
                  if (!presses.counts(click, id) || closing.current || !ready) return;
                  pickOption(store, name, row.id);
                }}
                onFocus={() => setActive(index)}
                onKeyDown={(key) => presses.key(key, id, ready && !closing.current)}
                onKeyUp={() => presses.keyUp()}
                onPointerDown={() => presses.down(id, ready && !closing.current)}
                role="option"
                tabIndex={index === tabbable ? 0 : -1}
                title={row.id.length > 400 ? `${row.id.slice(0, 400)}…` : row.id}
                type="button"
              >
                <span className="flex min-w-0 flex-1 flex-col">
                  <span className="flex min-w-0 items-center gap-2">
                    <span className="min-w-0 break-words">{row.name}</span>
                    {row.isDefault ? <span className="shrink-0 rounded-control bg-selected px-1.5 py-0.5 text-xs text-secondary" data-default-badge>Default</span> : null}
                  </span>
                  {row.detail !== null ? <span className="line-clamp-2 break-words text-xs text-secondary">{row.detail}</span> : null}
                </span>
                {waiting ? <Spinner className="mt-1" /> : current ? <Icon className="mt-0.5 size-4 shrink-0" name="check" /> : null}
              </button>
              <NotesFor noun={noun} value={row.id} view={view} />
            </li>
          );
        })}
      </ul>
      {searching && matches.length === 0 ? (
        <p className="px-1 pt-2 text-xs text-secondary" data-no-match role="status">{`No ${noun} matches “${shown(query.trim(), 60)}”.`}</p>
      ) : null}
      {hidden > 0 || list.unread > 0 ? (
        <p className="px-1 pt-2 text-xs text-secondary" data-more role="status">
          {hidden > 0 ? `Showing ${rows.length.toLocaleString("en-US")} of ${matches.length.toLocaleString("en-US")}. Type to narrow the list. ` : ""}
          {list.unread > 0 ? `The agent listed ${list.total.toLocaleString("en-US")}; only the first ${CHOICES_READ.toLocaleString("en-US")} can be searched.` : ""}
        </p>
      ) : null}
      {/* A change whose value is not in a row (the list moved on, or the row is past the cap) is still said. */}
      {view.pending !== null && !rows.some((row) => row.id === view.pending?.value) ? <NotesFor noun={noun} value={view.pending.value} view={view} /> : null}
      {view.error !== null && !rows.some((row) => row.id === view.error?.value) ? <NotesFor noun={noun} value={view.error.value} view={view} /> : null}
    </div>
  );
}
