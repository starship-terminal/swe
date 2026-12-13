import "./settings.css";

import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent, type MutableRefObject, type ReactNode } from "react";
import { createPortal } from "react-dom";

import { useSessionStore, type SessionStore } from "../../core";
import { cx, Icon, Spinner } from "../../ui";
import { Guard } from "../Guard";
import { usePresses, type Presses } from "../press";
import { ChoiceList } from "./ChoiceList";
import { NAME_CHARS, offList, readChoices, safeOptions, shown } from "./choices";
import { Notes } from "./Notes";
import { pickOption } from "./pick";
import { turnNote } from "./words";

/** How far down a swipe on the header must go to close the sheet. */
export const SWIPE_PX = 60;
const FOCUSABLE = 'button:not([disabled]):not([tabindex="-1"]), input:not([disabled]), [tabindex="0"]';

function Section({ title, note, children }: { title: string; note?: string | null; children: ReactNode }) {
  const id = useId();
  return (
    <section aria-labelledby={id} className="pt-3" data-section={title}>
      <h3 className="px-1 pb-1.5 text-xs font-medium text-secondary" id={id}>
        {title}
      </h3>
      {children}
      {note !== null && note !== undefined ? (
        // What happens if this is changed now, in the line style of a row's pending note.
        <p className="flex items-start gap-1.5 px-1 pt-2 text-xs text-secondary" data-turn-note>
          <Icon className="mt-0.5 size-3.5 shrink-0" name="clock" />
          <span className="min-w-0 break-words">{note}</span>
        </p>
      ) : null}
    </section>
  );
}

/** How many models the sheet lists: the agent's, and the value in force when it is not among them (it is a row of its own). */
function modelCount(listed: number, extra: boolean): string {
  const rows = listed + (extra ? 1 : 0);
  return `${rows.toLocaleString("en-US")} ${rows === 1 ? "model" : "models"}`;
}

/** Why a row cannot be changed now, in the selector's own sentence. */
function WhyNot({ message }: { message: string | null }) {
  return message === null ? null : (
    <p className="px-1 pb-1.5 text-xs text-secondary" data-why-not role="status">
      {message}
    </p>
  );
}

interface BodyProps {
  store: SessionStore;
  presses: Presses;
  ready: boolean;
  closing: MutableRefObject<boolean>;
}

/** The scrolling part and the search field. Inside its own error boundary: a list that breaks the drawing costs this, not the frame. */
function Body({ store, presses, ready, closing }: BodyProps) {
  const raw = useSessionStore(store, (s) => s.sessionOptions);
  const view = useMemo(() => safeOptions(raw), [raw]);
  const agent = useSessionStore(store, (s) => {
    const harness = s.session.row?.["harness"];
    return typeof harness === "string" && harness.trim() !== "" ? harness.trim() : null;
  });
  const [query, setQuery] = useState("");
  const models = useMemo(() => readChoices(view.model?.choices ?? null), [view.model?.choices]);
  const efforts = useMemo(() => readChoices(view.effort?.choices ?? null), [view.effort?.choices]);
  const plan = view.plan_mode;
  const mode = view.permission_mode;

  return (
    <>
      <div className="min-h-0 flex-1 overflow-y-auto px-3 pb-3" data-settings-body>
        {view.model !== undefined ? (
          <Section note={view.model.canChange && models !== null ? turnNote(view.model, view.turnOpen) : null} title="Model">
            <WhyNot message={view.model.message} />
            <div className="flex items-baseline justify-between px-1 pb-1.5 text-sm">
              <span className="min-w-0 break-words capitalize" data-agent>
                {shown(agent ?? "This agent", 40)}
              </span>
              {models !== null ? (
                <span className="shrink-0 text-xs text-secondary" data-model-count>
                  {modelCount(models.list.length, offList(view.model.value, models))}
                </span>
              ) : null}
            </div>
            <ChoiceList closing={closing} list={models} name="model" noun="model" presses={presses} query={query} ready={ready} store={store} view={view.model} />
            {typeof view.model.reported === "string" && view.model.reported !== view.model.value ? (
              <p className="px-1 pt-2 text-xs text-secondary" data-reported>{`The agent calls it ${shown(view.model.reported, NAME_CHARS)}.`}</p>
            ) : null}
          </Section>
        ) : null}
        {view.effort !== undefined ? (
          <Section note={view.effort.canChange && efforts !== null ? turnNote(view.effort, view.turnOpen) : null} title="Effort">
            <WhyNot message={view.effort.message} />
            <ChoiceList closing={closing} list={efforts} name="effort" noun="effort" presses={presses} query="" ready={ready} store={store} view={view.effort} />
          </Section>
        ) : null}
        {plan !== undefined ? (
          <Section note={plan.canChange ? turnNote(plan, view.turnOpen) : null} title="Plan mode">
            <WhyNot message={plan.message} />
            <div className="overflow-hidden rounded-glass border border-border bg-subtle">
              <button
                aria-checked={plan.value}
                aria-disabled={!plan.canChange}
                className={cx(
                  "flex min-h-11 w-full items-center gap-3 px-3 py-2.5 text-left text-sm focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-interactive motion-safe:transition-colors",
                  plan.canChange ? "hover:bg-hover" : "cursor-not-allowed opacity-60",
                )}
                data-plan-mode
                onClick={(click) => {
                  if (!presses.counts(click, "plan_mode") || closing.current || !ready) return;
                  // The turn is made from what the hub says now: a second press before it answers asks for the same value, and sends nothing.
                  const now = store.getState().sessionOptions.plan_mode;
                  if (now !== undefined) pickOption(store, "plan_mode", !now.value);
                }}
                onKeyDown={(key) => presses.key(key, "plan_mode", ready && !closing.current)}
                onKeyUp={() => presses.keyUp()}
                onPointerDown={() => presses.down("plan_mode", ready && !closing.current)}
                role="switch"
                type="button"
              >
                <span className="flex min-w-0 flex-1 flex-col">
                  <span>Plan mode</span>
                  <span className="text-xs text-secondary">Ask the agent to plan before it makes changes.</span>
                </span>
                {plan.pending !== null ? <Spinner /> : null}
                <span aria-hidden="true" className={cx("relative h-6 w-10 shrink-0 rounded-full border border-border-strong motion-safe:transition-colors", plan.value ? "bg-accent-fill" : "bg-selected")} data-switch={plan.value ? "on" : "off"}>
                  <span className={cx("absolute top-0.5 size-4.5 rounded-full bg-card shadow-sm motion-safe:transition-all", plan.value ? "left-4.5" : "left-0.5")} />
                </span>
              </button>
              <Notes doing={plan.pending?.value === true ? "Turning plan mode on" : "Turning plan mode off"} error={plan.error} pending={plan.pending} />
            </div>
          </Section>
        ) : null}
        {mode !== undefined ? (
          <Section title="Permission mode">
            <div className="rounded-glass border border-border bg-subtle px-3 py-2.5 text-sm" data-permission-mode>
              <p className="break-words" data-current-value>
                {mode.value === "" ? "Not named yet." : shown(mode.value, NAME_CHARS)}
              </p>
              <p className="mt-1 text-xs text-secondary">{mode.message ?? "Change the permission mode where the session runs."}</p>
            </div>
          </Section>
        ) : null}
      </div>
      {models !== null && view.model !== undefined ? (
        <div className="shrink-0 px-3 pt-1 pb-3">
          <label className="sv-glass flex h-11 items-center gap-2 rounded-full px-3.5 focus-within:border-border-strong">
            <Icon className="size-4 shrink-0 text-muted" name="search" />
            <input
              aria-label="Find a model"
              autoCapitalize="off"
              autoComplete="off"
              className="min-w-0 flex-1 bg-transparent text-sm placeholder:text-muted focus:outline-none"
              enterKeyHint="search"
              onChange={(event) => setQuery(event.currentTarget.value)}
              placeholder="Find a model"
              spellCheck={false}
              type="text"
              value={query}
            />
          </label>
        </div>
      ) : null}
    </>
  );
}

export interface SheetProps {
  store: SessionStore;
  /** Where the sheet is drawn: the view's host, so it covers the timeline and rides above the bar. */
  target: HTMLElement;
  /** Closes the sheet. It sends and cancels nothing. */
  onClose(): void;
  /** How long the sheet ignores a press after it appears (a press aimed at what was under the finger a moment ago). */
  settleMs: number;
}

/**
 * The session settings: a bottom sheet on a phone, a panel above the bar on a wider screen. It shows what the hub
 * says is in force and changes the model, the effort and plan mode through `setOption`; closing it never sends or
 * cancels anything. Done, Escape, a press on the scrim and a swipe down on the header close it; the arrow keys move through a list.
 */
export function SettingsSheet({ store, target, onClose, settleMs }: SheetProps) {
  const dialog = useRef<HTMLDivElement>(null);
  const closing = useRef(false);
  const titleId = useId();
  const presses = usePresses();
  const optionsView = useSessionStore(store, (s) => s.sessionOptions);
  const [ready, setReady] = useState(settleMs <= 0);
  // A press on the scrim closes the sheet only if its pointer went down on the scrim, after the sheet could be used.
  const armed = useRef(false);
  // Where a press on the header began, for a swipe down.
  const swipe = useRef<{ x: number; y: number } | null>(null);

  useEffect(() => {
    dialog.current?.focus();
    // The sheet is modal: a focus that lands behind it (a message being saved gives the box its focus back) is brought back in.
    const keep = (event: FocusEvent): void => {
      const root = dialog.current;
      if (root !== null && event.target instanceof Node && !root.contains(event.target)) root.focus();
    };
    document.addEventListener("focusin", keep);
    return () => document.removeEventListener("focusin", keep);
  }, []);

  useEffect(() => {
    if (settleMs <= 0) return;
    const timer = setTimeout(() => setReady(true), settleMs);
    return () => clearTimeout(timer);
  }, [settleMs]);

  const close = (): void => {
    // Whatever arrives in the same moment (a second key, a click already on its way) picks nothing.
    closing.current = true;
    onClose();
  };

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>): void => {
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      close();
      return;
    }
    const root = dialog.current;
    if (root === null) return;
    if (event.key === "Tab") {
      // The sheet is modal: Tab goes round inside it.
      const items = Array.from(root.querySelectorAll<HTMLElement>(FOCUSABLE));
      if (items.length === 0) return;
      const at = items.indexOf(document.activeElement as HTMLElement);
      const next = event.shiftKey ? (at <= 0 ? items.length - 1 : at - 1) : at === items.length - 1 ? 0 : at + 1;
      event.preventDefault();
      items[next]?.focus();
    } else if (event.key === "ArrowDown" && (event.target === root || (event.target as HTMLElement).tagName === "INPUT")) {
      // From the sheet itself or the search field into the first list, onto the value in force (else the row the Tab stop is on).
      const first = root.querySelector<HTMLElement>('button[role="option"][aria-selected="true"]') ?? root.querySelector<HTMLElement>('button[role="option"][tabindex="0"]');
      if (first !== null) {
        event.preventDefault();
        first.focus();
      }
    }
  };

  const round = "grid size-10 shrink-0 place-items-center rounded-full border border-transparent bg-primary text-card focus-visible:outline-2 focus-visible:outline-interactive motion-safe:transition-colors";

  return createPortal(
    // A click that lands on the root (the press began on the scrim and ended on the sheet) ends the press that armed the scrim.
    <div className="sv-sheet-root absolute inset-0 z-30 flex flex-col justify-end" data-settings-sheet onClick={() => void (armed.current = false)}>
      <div
        aria-hidden="true"
        className="absolute inset-0 bg-scrim sm:bg-transparent"
        onClick={() => {
          if (armed.current) close();
        }}
        onPointerDown={() => {
          armed.current = ready;
        }}
      />
      <div className="sv-sheet-align pointer-events-none relative mx-auto flex max-h-full min-h-0 w-full max-w-3xl flex-col justify-end">
        <div
          ref={dialog}
          aria-labelledby={titleId}
          aria-modal="true"
          className="sv-sheet sv-sheet-enter sv-glass pointer-events-auto flex min-h-0 flex-col rounded-t-glass focus:outline-none sm:rounded-glass"
          onKeyDown={onKeyDown}
          role="dialog"
          tabIndex={-1}
        >
          {/* A swipe down on the header closes the sheet (a phone's way); it is a press of its own, like every other. */}
          <header
            className="sv-swipe flex shrink-0 flex-col items-center gap-1 px-3 pt-2 pb-1"
            data-swipe
            onPointerCancel={() => void (swipe.current = null)}
            onPointerDown={(event) => {
              swipe.current = ready && !closing.current ? { x: event.clientX, y: event.clientY } : null;
            }}
            onPointerUp={(event) => {
              const from = swipe.current;
              swipe.current = null;
              if (from === null || closing.current) return;
              const down = event.clientY - from.y;
              if (down >= SWIPE_PX && down > 2 * Math.abs(event.clientX - from.x)) close();
            }}
          >
            <span aria-hidden="true" className="h-1 w-9 rounded-full bg-border-strong sm:hidden" />
            <div className="flex w-full items-center justify-between gap-2">
              <span aria-hidden="true" className="size-10 shrink-0" />
              <h2 className="min-w-0 truncate text-base font-semibold" id={titleId}>
                Session settings
              </h2>
              <button aria-label="Done" className={round} onClick={close} title="Done" type="button">
                <Icon className="size-4.5" name="check" />
              </button>
            </div>
          </header>
          <Guard message="The settings could not be shown. Close this and open it again. Nothing was changed." part="settings" resetKey={optionsView}>
            <Body closing={closing} presses={presses} ready={ready} store={store} />
          </Guard>
        </div>
      </div>
    </div>,
    target,
  );
}
