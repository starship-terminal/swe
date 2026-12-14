import "./composer.css";

import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type ComponentProps, type FormEvent, type KeyboardEvent, type PointerEvent, type ReactNode, type RefObject } from "react";

import { useSessionStore, type SessionStore } from "../core";
import { readOnlyCause, ReadOnlyNotice, WAIT_MS, type Cause } from "../readonly";
import { asArrived } from "../session/format";
import { cx, Icon, Spinner, StateArrow, type IconName } from "../ui";
import { dropDraftsOnSignOut, fileKept, FILES_KEPT, sweepDrafts, type StagedFile } from "./draft";
import { replyRunning } from "./busy";
import { ErrorNote } from "./ErrorNote";
import { Guard } from "./Guard";
import { enterAction, touchScreen } from "./keys";
import { Menu, type MenuItem } from "./Menu";
import { stepPrimary, type PrimaryAction, type PrimaryEvent, type PrimaryState } from "./primary";
import { QueueTray } from "./QueueTray";
import { RequestDock, SETTLE_MS } from "./RequestDock";
import { allot } from "./room";
import { SettingsChip } from "./settings";
import { steerEffectOf, steerWording } from "./steer";
import { MAX_MESSAGE_CHARS, submitMessage } from "./submit";
import { cut, plural } from "./text";
import { httpUpload, type Upload } from "./upload";
import { useDraft } from "./useDraft";

export const COMPOSER_PLACEHOLDER = "Ask anything";
const QUEUE_PLACEHOLDER = "Queue a message";

/** What the file picker offers; the hub's own list decides (it answers 422 with its reason for anything else). */
const ACCEPT = ".png,.jpg,.jpeg,.gif,.webp,.heic,.pdf,.txt,.md,.csv,.json,.log,.diff,.patch";
/** How long the primary button is held, while a reply runs, before its menu opens. */
export const HOLD_MS = 450;
/** The default wait for an accepted answer or edit to show. */
export const CONFIRM_MS = 15_000;

export interface ComposerProps {
  store: SessionStore;
  sessionKey: string;
  /** How a file is staged on the hub. Tests pass their own; the default posts to the hub. */
  upload?: Upload;
  /** How long a request's answers stay off when it replaces the one being read. */
  settleMs?: number;
  /** How long the primary button is held before its menu opens. */
  holdMs?: number;
  /**
   * How long an accepted answer or edit waits to be seen taking effect (an answer's request ending, an edit showing in the
   * queue) before the view stops waiting and says it was not confirmed. The hub accepts a command before an agent on
   * another machine has run it, and the store has no later result for these, so what the view sees is all it has.
   */
  confirmMs?: number;
  /** How long a Continue in SWE the hub took waits for the row to change before the bar says it did not (G21). */
  continueWaitMs?: number;
  /**
   * The slot between the box and the buttons. By default it holds the settings chip (G35), which is not drawn when
   * the session offers nothing the page may change. A caller passes its own node, or `null` for an empty slot.
   */
  chip?: ReactNode;
}

type Uploading = { id: number; name: string; error: string | null };

/**
 * What the connection means for a message typed now. Once the session has loaded the banner under the header
 * says it for every state that needs it (offline, reconnecting, hub down, signed out), so this speaks only
 * before that, when the timeline's own state does not mention messages.
 */
function connectionNote(state: string, loaded: boolean): string | null {
  return state === "connecting" && !loaded ? "Not connected to the hub yet. A message is kept on this device and sent once it is." : null;
}

/**
 * Where the composer sits: over the bottom of the view, not in its flow. Reports its height as
 * `--sv-composer-h` on the view's host (its parent), which the timeline leaves as padding at its end.
 */
function useFloating(): { host: RefObject<HTMLDivElement | null>; stack: RefObject<HTMLDivElement | null> } {
  const host = useRef<HTMLDivElement>(null);
  const stack = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const stackEl = stack.current;
    const parent = host.current?.parentElement;
    if (stackEl === null || parent === null || parent === undefined) return;
    // From the top of the stack to the bottom of the view: the stack, and the keyboard or home indicator it rides above.
    const report = (): void => parent.style.setProperty("--sv-composer-h", `${Math.max(0, Math.ceil(parent.getBoundingClientRect().bottom - stackEl.getBoundingClientRect().top))}px`);
    report();
    if (typeof ResizeObserver === "undefined") return () => parent.style.removeProperty("--sv-composer-h");
    // The stack changes size with its content; the host's content box changes when the keyboard or the home
    // indicator changes the padding it rides on, with the stack the same size and in a new place.
    const watcher = new ResizeObserver(report);
    watcher.observe(stackEl);
    if (host.current !== null) watcher.observe(host.current);
    return () => {
      watcher.disconnect();
      parent.style.removeProperty("--sv-composer-h");
    };
  }, []);
  return { host, stack };
}

/** What room.ts decided that the parts draw differently, not only at another height. */
interface Fit {
  squeezeList: boolean;
  hideStrip: boolean;
  compactBar: boolean;
}

/**
 * Shares the room between the top of the view and the keyboard among the composer's parts (room.ts has the rule): it
 * measures what does not give way, sets the heights of what does as CSS variables on the stack (`data-room` turns them
 * on), and says what must be drawn differently. It runs when the room or the content changes size, and after `deps`.
 */
function useRoom(
  refs: { host: RefObject<HTMLDivElement | null>; stack: RefObject<HTMLDivElement | null>; above: RefObject<HTMLDivElement | null>; inner: RefObject<HTMLDivElement | null>; box: RefObject<HTMLTextAreaElement | null> },
  queued: boolean,
  deps: readonly unknown[],
): Fit {
  const [fit, setFit] = useState<Fit>({ squeezeList: false, hideStrip: false, compactBar: false });
  const applied = useRef(fit);
  applied.current = fit;
  const measure = useRef<() => void>(() => {});
  const stripSeen = useRef(0);
  const textSeen = useRef(0);
  // Where the room last scrolled a question's text to (its first choice), or null when it did not.
  const textScrolled = useRef<number | null>(null);
  // The choice and the room the text was last scrolled for: it is scrolled again only when one of them changes.
  const revealed = useRef<{ choice: HTMLElement; room: string } | null>(null);
  // The queued row whose editor the person was last in (its id).
  const activeEdit = useRef<string | null>(null);
  // The rows open in their editors at the last measure (their ids).
  const openEdits = useRef<Set<string>>(new Set());
  measure.current = () => {
    const host = refs.host.current;
    const stack = refs.stack.current;
    const above = refs.above.current;
    const inner = refs.inner.current;
    const box = refs.box.current;
    if (host === null || stack === null || above === null || inner === null || box === null || host.clientHeight === 0) return;
    const pad = getComputedStyle(host);
    const room = host.clientHeight - parseFloat(pad.paddingTop) - parseFloat(pad.paddingBottom);
    // What the stack's content takes, not the stack (held to the room, it can be smaller): the area above the bar at its
    // whole content, and every other part, with the gaps between them.
    const parts = Array.from(stack.children) as HTMLElement[];
    const gap = parseFloat(getComputedStyle(stack).rowGap) || 0;
    const total = parts.reduce((sum, el) => sum + (el === above ? inner.offsetHeight : el.offsetHeight), 0) + gap * Math.max(0, parts.length - 1);
    // Every size below is measured, or in rem: a larger root font (text scaling) keeps the rule true.
    const rem = parseFloat(getComputedStyle(document.documentElement).fontSize) || 16;
    const text = stack.querySelector<HTMLElement>("[data-dock-text]");
    const tray = stack.querySelector<HTMLElement>("[data-tray]");
    const strip = tray?.querySelector<HTMLElement>("[data-tray-strip]") ?? null;
    const list = tray?.getAttribute("data-tray-open") === "true" ? tray.querySelector<HTMLElement>("[data-tray-list]") : null;
    const editing = list?.getAttribute("data-editing") === "true";
    // The list's area as it is drawn now, open, closed or between the two (it slides): what the rest is measured without.
    const listShown = tray?.querySelector<HTMLElement>("#sv-queue-list")?.offsetHeight ?? 0;
    // The strip as hiding it would give back: the strip, the tray's padding and border, and the stack's gap. Kept from when it
    // was last drawn, for the moments it is hidden.
    let stripShown = 0;
    if (tray !== null && tray !== undefined && strip !== null) {
      const chrome = tray.offsetHeight - (Array.from(tray.children) as HTMLElement[]).reduce((sum, el) => sum + el.offsetHeight, 0);
      stripShown = strip.offsetHeight + chrome + gap;
      stripSeen.current = stripShown;
    }
    // The row being edited, whole, with the list's own padding: what the list keeps whatever else gives way.
    // With several rows open in their editors, the one the person is in (the focus is in it), else one just opened, else the
    // one they were last in, else the lowest: only that one is kept whole and brought into view; the others stay put.
    let editRow: HTMLElement | null = null;
    if (editing && list !== null && list !== undefined) {
      const open = (Array.from(list.querySelectorAll("[data-queued] textarea")) as HTMLElement[]).map((t) => t.closest<HTMLElement>("[data-queued]")).filter((r): r is HTMLElement => r !== null);
      const focused = open.find((r) => r.contains(document.activeElement));
      // One opened since the last measure (its Edit was just pressed) comes before the one remembered.
      const opened = open.find((r) => !openEdits.current.has(r.getAttribute("data-queued") ?? ""));
      editRow = focused ?? opened ?? open.find((r) => r.getAttribute("data-queued") === activeEdit.current) ?? open.at(-1) ?? null;
      activeEdit.current = editRow?.getAttribute("data-queued") ?? null;
      openEdits.current = new Set(open.map((r) => r.getAttribute("data-queued") ?? ""));
    } else openEdits.current = new Set();
    const listMin = editRow !== null && list !== null && list !== undefined ? editRow.offsetHeight + parseFloat(getComputedStyle(list).paddingBottom) + parseFloat(getComputedStyle(list).paddingTop) : 0;
    const choice = text?.querySelector<HTMLElement>("[data-choices] [data-option]");
    const choiceEnd = text !== null && text !== undefined && choice !== null && choice !== undefined ? choice.getBoundingClientRect().bottom - text.getBoundingClientRect().top + text.scrollTop + 0.25 * rem : 0;
    // A question's least, when everything else has given way: one whole choice (the text then scrolls to it), not the prompt.
    const choiceAlone = choice !== null && choice !== undefined ? choice.offsetHeight + 0.5 * rem : 0;
    // The text's own height; while it is not drawn (it gave way entirely), as it was when last drawn.
    if (text !== null && text !== undefined && text.getClientRects().length > 0) textSeen.current = text.scrollHeight;
    const wide = window.matchMedia?.("(min-width: 640px)").matches === true;
    // The bar's second row (a round button and the row's gap), in what was measured unless the bar is on one row now.
    const button = stack.querySelector<HTMLElement>("form[aria-label='Composer'] button[aria-label='Send message'], form[aria-label='Composer'] button[aria-label='Queue message']");
    const barRow = wide ? 0 : (button?.offsetHeight ?? 2.25 * rem) + 0.25 * rem;
    const result = allot(
      {
        room,
        fixed: total - (text?.offsetHeight ?? 0) - box.offsetHeight - listShown - stripShown + (applied.current.compactBar ? barRow : 0),
        request: text !== null,
        text: text === null ? 0 : textSeen.current,
        // About a line of prose (its top margin and a line), or one whole choice; at the least, nothing of prose.
        textMin: choiceEnd > 0 ? choiceEnd : 1.875 * rem,
        textFloor: choiceAlone,
        textCap: (text?.closest("[data-dock-kind=plan]") !== null && wide ? 12 : 10) * rem,
        box: box.scrollHeight,
        boxMin: parseFloat(getComputedStyle(box).minHeight) || 2.25 * rem,
        list: list?.scrollHeight ?? 0,
        listCap: (editing ? 18 : 11) * rem,
        listRow: 2.75 * rem,
        listMin,
        strip: queued ? stripShown || stripSeen.current || 3.125 * rem : 0,
        stripLocked: editing || tray?.querySelector("[data-orphan]") != null,
        barRow,
      },
      rem,
    );
    stack.style.setProperty("--sv-text-max", `${Math.floor(result.text)}px`);
    stack.style.setProperty("--sv-box-max", `${Math.floor(result.box)}px`);
    stack.style.setProperty("--sv-list-max", `${Math.floor(result.list)}px`);
    stack.setAttribute("data-room", result.overflow ? "overflow" : "fits");
    // The request's prose gave way entirely: its area is not drawn (and what is in it, a Details button, is out of the tab
    // order) until there is room again. A question's text never does: it scrolls to its first choice instead.
    stack.toggleAttribute("data-text-none", text !== null && result.text < 1);
    // When the room comes back (the keyboard goes down, the text gets smaller), a question this scrolled goes back to its
    // top: its prompt shows again. Not when the person scrolled it further since: it stays where they left it. (A taller
    // area holds less to scroll, so the browser may have brought it back part of the way itself.)
    // It scrolls to the choice only when the room changes (or a new question comes), never on a measure for content alone
    // (a label opened in full): a person who scrolled the text elsewhere keeps their place.
    if (text !== null && choice !== null && choice !== undefined) {
      const roomKey = `${Math.floor(result.text)}:${rem}`;
      if (result.text < choiceEnd) {
        if (revealed.current?.choice !== choice || revealed.current.room !== roomKey) {
          text.scrollTop = Math.max(0, choice.getBoundingClientRect().top - text.getBoundingClientRect().top + text.scrollTop - 0.25 * rem);
          textScrolled.current = text.scrollTop;
          revealed.current = { choice, room: roomKey };
        }
      } else {
        if (textScrolled.current !== null && text.scrollTop <= textScrolled.current + 1) text.scrollTop = 0;
        textScrolled.current = null;
        revealed.current = null;
      }
    } else {
      textScrolled.current = null;
      revealed.current = null;
    }
    // The row being edited in view: in its list (which may be scrolled to another row), and, when the room is too short for
    // everything (rule D), in the area above the bar, whose resting place is otherwise its bottom (the answers). The person is
    // typing there. Only these two scroll areas move, never the page.
    if (editRow !== null && list !== null && list !== undefined) {
      const inList = (): void => {
        const row = editRow.getBoundingClientRect();
        const area = list.getBoundingClientRect();
        if (row.top < area.top) list.scrollTop -= area.top - row.top;
        else if (row.bottom > area.top + list.clientHeight) list.scrollTop += row.bottom - (area.top + list.clientHeight);
      };
      inList();
      if (result.overflow) {
        const row = editRow.getBoundingClientRect();
        const area = above.getBoundingClientRect();
        if (row.top < area.top) above.scrollTop -= area.top - row.top;
        else if (row.bottom > area.bottom) above.scrollTop += row.bottom - area.bottom;
      }
    }
    const same = applied.current.squeezeList === result.squeezeList && applied.current.hideStrip === result.hideStrip && applied.current.compactBar === result.compactBar;
    if (same) return;
    // A guard against flipping back and forth (a drawing that, once changed, measures as needing the old one): going back to
    // the state of two changes ago within a quarter of a second does not happen; the drawing stays as it is.
    const next = { squeezeList: result.squeezeList, hideStrip: result.hideStrip, compactBar: result.compactBar };
    const key = JSON.stringify(next);
    const now = Date.now();
    const [before, last] = [flips.current.at(-2), flips.current.at(-1)];
    // Only with everything the person changes as it was (the room, the width, the draft, the request, the queue): a keyboard
    // going up and down again, or a draft growing, is a real change.
    const where = [room, host.clientWidth, box.scrollHeight, text?.scrollHeight ?? -1, list?.scrollHeight ?? -1, queued].join(":");
    if (before !== undefined && last !== undefined && before.key === key && before.where === where && now - last.at < 250) {
      // Looked at again once the quarter has passed: a real change (the keyboard went down again) still lands.
      if (retry.current === null) retry.current = setTimeout(() => {
        retry.current = null;
        measure.current();
      }, 120);
      return;
    }
    flips.current = [...flips.current.slice(-1), { key, at: now, where }];
    setFit(next);
  };
  const flips = useRef<{ key: string; at: number; where: string }[]>([]);
  const retry = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => () => {
    if (retry.current !== null) clearTimeout(retry.current);
  }, []);
  // At once when what is drawn changes (a request, a menu, the queue, the draft), so the first frame is already shared out.
  useLayoutEffect(() => measure.current(), deps);
  useLayoutEffect(() => {
    if (typeof ResizeObserver === "undefined") return;
    let timer: ReturnType<typeof setTimeout> | null = null;
    // Later, not in the observer's own callback: the heights it sets change the sizes it watches.
    const soon = (): void => {
      if (timer === null) timer = setTimeout(() => {
        timer = null;
        measure.current();
      }, 0);
    };
    const watcher = new ResizeObserver(soon);
    for (const el of [refs.host.current, refs.stack.current, refs.inner.current, refs.box.current]) if (el !== null) watcher.observe(el);
    const content = new MutationObserver(soon);
    if (refs.stack.current !== null) content.observe(refs.stack.current, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ["aria-expanded", "data-open", "data-tray-open"] });
    return () => {
      if (timer !== null) clearTimeout(timer);
      watcher.disconnect();
      content.disconnect();
    };
  }, deps);
  return fit;
}

function ReadOnlyBar({ store, cause, settleMs, waitMs }: { store: SessionStore; cause: Cause; settleMs: number; waitMs: number }) {
  const { host, stack } = useFloating();
  return (
    <div ref={host} className="sv-composer-host pointer-events-none absolute inset-0 z-10 flex flex-col justify-end" data-composer="read-only" data-composer-host>
      <div ref={stack} className="sv-composer mx-auto flex w-full max-w-3xl flex-col">
        <div className="sv-glass pointer-events-auto rounded-glass px-3.5 py-2.5 shadow-sm">
          <ReadOnlyNotice cause={cause} settleMs={settleMs} store={store} waitMs={waitMs} />
        </div>
      </div>
    </div>
  );
}

/** A round button with a picture and a name: the bar has no visible words. */
function RoundButton({
  label,
  icon,
  tone = "ghost",
  className,
  children,
  ...rest
}: {
  label: string;
  icon?: IconName;
  tone?: "ghost" | "primary" | "danger";
} & ComponentProps<"button">) {
  return (
    <button
      aria-label={label}
      className={cx(
        "sv-press grid size-9 shrink-0 place-items-center rounded-full motion-safe:transition-colors focus-visible:outline-2 focus-visible:outline-interactive disabled:cursor-not-allowed disabled:opacity-40",
        tone === "ghost" && "text-secondary hover:bg-hover hover:text-primary",
        tone === "primary" && "bg-primary text-card",
        tone === "danger" && "bg-danger text-card",
        className,
      )}
      title={rest.title ?? label}
      type="button"
      {...rest}
    >
      {children ?? (icon !== undefined ? <Icon className="size-4.5" name={icon} /> : null)}
    </button>
  );
}

function Form({ store, sessionKey, upload, settleMs, holdMs, confirmMs, chip }: Required<Omit<ComposerProps, "chip" | "continueWaitMs">> & { chip: ReactNode }) {
  const { draft, latest, update, clear, kept } = useDraft(sessionKey);
  const { host, stack } = useFloating();
  const [submitting, setSubmitting] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  // Attachments the restored draft lost because the hub no longer keeps them: said once, until the person dismisses it.
  const [dropped, setDropped] = useState<string[]>(() => draft.dropped ?? []);
  const [uploads, setUploads] = useState<Uploading[]>([]);
  const [stopState, setStopState] = useState<"idle" | "sending" | "sent">("idle");
  const [menu, setMenu] = useState<"attach" | "send" | null>(null);
  const guard = useRef(false);
  const stopGuard = useRef(false);
  const box = useRef<HTMLTextAreaElement>(null);
  const above = useRef<HTMLDivElement>(null);
  const inner = useRef<HTMLDivElement>(null);
  const picker = useRef<HTMLInputElement>(null);
  const primary = useRef<HTMLButtonElement>(null);
  const plus = useRef<HTMLButtonElement | null>(null);
  const composing = useRef(false);
  const uploadCount = useRef(0);
  const openUploads = useRef(0);
  const aborts = useRef(new Set<AbortController>());
  const hold = useRef<ReturnType<typeof setTimeout> | null>(null);
  const primaryState = useRef<PrimaryState>("idle");
  // Whether the menu behind the primary button applies now (a reply is running and has a second way to send), read when the hold timer runs.
  const holdApplies = useRef(false);
  const reasonId = useId();

  const busyTurn = useSessionStore(store, replyRunning);
  const steerOk = useSessionStore(store, (s) => s.session.caps?.steer === true);
  const steerEffect = useSessionStore(store, (s) => steerEffectOf(s.session.caps));
  const requestOpen = useSessionStore(store, (s) => s.session.pending.length > 0);
  const queue = useSessionStore(store, (s) => s.session.queue);
  const steerWords = steerWording(steerEffect, requestOpen);
  // A steer that lands when the reply ends is what Queue does: it is not offered as a second way to do the same thing.
  const menuOffered = steerEffect !== "next_turn";
  holdApplies.current = busyTurn && menuOffered;
  const connection = useSessionStore(store, (s) => s.connection.state);
  const refusalReason = useSessionStore(store, (s) => s.refusal()?.reason ?? null);
  const refusalMessage = useSessionStore(store, (s) => s.refusal()?.message ?? null);
  const loaded = useSessionStore(store, (s) => s.session.loaded);
  const loading = useSessionStore(store, (s) => s.outbox.loading);
  const persistent = useSessionStore(store, (s) => s.outbox.persistent);
  const outboxNote = useSessionStore(store, (s) => s.outbox.note);

  const text = draft.text;
  const files = draft.files;
  const uploading = uploads.some((u) => u.error === null);
  const hasContent = text.trim() !== "" || files.length > 0;

  // Why the message cannot go now, for the person: shown above the bar and tied to it for a screen reader.
  let blockedBy: string | null = null;
  if (refusalReason === "gone" || refusalReason === "outdated") blockedBy = refusalMessage;
  else if (loading) blockedBy = "Loading the sends kept on this device.";
  else if (uploading) blockedBy = "Waiting for the attachment to upload.";
  else if (text.length > MAX_MESSAGE_CHARS) blockedBy = `This message is over ${MAX_MESSAGE_CHARS.toLocaleString("en-US")} characters. Shorten it to send it.`;

  // Grow with the text, up to a ceiling, then scroll. The ceiling is the box's max-height: 200 px (`max-h-50`), or what
  // room.ts gives it when the room is short or a request waits.
  useLayoutEffect(() => {
    const el = box.current;
    if (el === null) return;
    el.style.height = "auto";
    if (el.scrollHeight > 0) el.style.height = `${el.scrollHeight}px`;
  }, [text]);

  const fit = useRoom({ host, stack, above, inner, box }, queue.length > 0, [requestOpen, menu, queue.length, text]);

  // Drafts that were not touched for two weeks are dropped when the box opens, and all of them when the device signs out.
  useEffect(() => {
    sweepDrafts();
    return dropDraftsOnSignOut();
  }, []);

  useEffect(() => {
    const open = aborts.current;
    return () => {
      for (const controller of open) controller.abort();
      if (hold.current !== null) clearTimeout(hold.current);
    };
  }, []);

  // A stop that was sent stays "sent" until the turn ends, and for no more than a few seconds after.
  useEffect(() => {
    if (stopState !== "sent") return;
    if (!busyTurn) {
      setStopState("idle");
      return;
    }
    const timer = setTimeout(() => setStopState("idle"), 5000);
    return () => clearTimeout(timer);
  }, [stopState, busyTurn]);

  // A reply that ends while the menu for it is open takes the menu away.
  useEffect(() => {
    if (!busyTurn && menu === "send") setMenu(null);
  }, [busyTurn, menu]);

  const submit = async (mode: "queue" | "steer"): Promise<void> => {
    // A second press, a held key or a second render gets here before `submitting` is drawn: this is the guard.
    if (guard.current) return;
    guard.current = true;
    const sent = latest.current;
    // A file the hub has probably deleted (the page was left open for days) is taken out, the text is kept, and nothing is sent.
    const stale = sent.files.filter((file) => !fileKept(file));
    if (stale.length > 0) {
      guard.current = false;
      update((now) => ({ ...now, files: now.files.filter((file) => fileKept(file)) }));
      setDropped(stale.map((file) => file.name));
      return;
    }
    setSubmitting(true);
    setNotice(null);
    try {
      const outcome = await submitMessage(store, { text: sent.text, attachments: sent.files.map((file) => file.ref), mode });
      if (outcome.ok) {
        clear(sent.text);
        box.current?.focus();
      } else if (outcome.reason !== "empty") {
        // The draft stays exactly as it was.
        setNotice(outcome.message);
      }
    } finally {
      guard.current = false;
      setSubmitting(false);
    }
  };

  const stop = async (): Promise<void> => {
    if (stopGuard.current) return;
    stopGuard.current = true;
    setStopState("sending");
    setNotice(null);
    try {
      const result = await store.getState().interrupt();
      if (result.ok) setStopState("sent");
      else {
        setStopState("idle");
        setNotice(result.message);
      }
    } finally {
      stopGuard.current = false;
    }
  };

  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>): void => {
    const action = enterAction(
      {
        key: event.key,
        shiftKey: event.shiftKey,
        altKey: event.altKey,
        metaKey: event.metaKey,
        ctrlKey: event.ctrlKey,
        repeat: event.repeat,
        keyCode: event.keyCode,
        isComposing: event.nativeEvent.isComposing,
      },
      composing.current,
      touchScreen(),
    );
    if (action === "none") return;
    event.preventDefault();
    if (action === "send" && !blockedBy && hasContent) void submit("queue");
  };

  // The primary button: a press sends (or queues). While a reply runs, holding it, a right click, or the
  // arrow-up key opens a menu with the other way to send. The press that opened the menu never also sends, in
  // whatever order the browser delivers the events of its release: `primary.ts` is the table, this is its wiring.
  const stopHold = (): void => {
    if (hold.current !== null) clearTimeout(hold.current);
    hold.current = null;
  };
  const feed = (event: PrimaryEvent): PrimaryAction => {
    const step = stepPrimary(primaryState.current, event);
    primaryState.current = step.state;
    if (step.action === "stop-hold") stopHold();
    return step.action;
  };
  const openSendMenu = (): void => {
    stopHold();
    if (menuOffered) setMenu("send");
  };

  const addFiles = (list: FileList | null): void => {
    if (list === null) return;
    for (const file of Array.from(list)) {
      // Slots are taken here, one file at a time, not read back from state: a pick of many files would
      // otherwise all see the same count.
      if (latest.current.files.length + openUploads.current >= FILES_KEPT) {
        setNotice(`A message takes at most ${plural(FILES_KEPT, "attachment")}.`);
        break;
      }
      openUploads.current++;
      const id = ++uploadCount.current;
      const controller = new AbortController();
      aborts.current.add(controller);
      setUploads((now) => [...now, { id, name: file.name, error: null }]);
      upload(file, controller.signal)
        .then((staged: StagedFile) => {
          update((now) => ({ ...now, files: [...now.files, { ...staged, at: staged.at ?? Date.now() }] }));
          setUploads((now) => now.filter((entry) => entry.id !== id));
        })
        .catch((error: unknown) => {
          if (controller.signal.aborted) return;
          const why = error instanceof Error && error.message !== "" ? error.message : "The upload failed.";
          setUploads((now) => now.map((entry) => (entry.id === id ? { ...entry, error: why } : entry)));
        })
        .finally(() => {
          openUploads.current--;
          aborts.current.delete(controller);
        });
    }
    if (picker.current !== null) picker.current.value = "";
  };

  const choose = (kind: "files" | "photos"): void => {
    const input = picker.current;
    if (input === null) return;
    input.accept = kind === "photos" ? "image/*" : ACCEPT;
    input.click();
  };

  const keep = (words: string): void => {
    update((now) => ({ ...now, text: now.text === "" ? words : `${now.text}\n\n${words}` }));
    box.current?.focus();
  };

  const note = connectionNote(connection, loaded);
  const steerReason = busyTurn && !steerOk ? "This agent cannot send a message ahead of the queue. A message sent now waits and goes when the reply ends." : null;
  const reason = notice ?? blockedBy ?? (hasContent ? steerReason : null) ?? note;
  const stopDisabled = refusalMessage !== null || stopState !== "idle";
  const canSend = !submitting && hasContent && blockedBy === null;

  const attachItems: MenuItem[] = [{ id: "files", label: "Choose files", icon: "folder", safe: true, onSelect: () => choose("files") }];
  // A photo library is something a phone or a tablet has; a desktop browser's file picker already shows pictures.
  if (touchScreen()) attachItems.push({ id: "photos", label: "Photo library", icon: "photo", safe: true, onSelect: () => choose("photos") });
  // The safe item first: the menu opens on it, and the one that stops the reply is never the one it opens on.
  const sendItems: MenuItem[] = [
    { id: "queue", label: "Queue", icon: "queue", safe: true, hint: "Sent when the current reply ends.", disabled: !canSend, reason: "Write a message first.", onSelect: () => void submit("queue") },
    {
      id: "steer",
      label: steerWords.label,
      icon: steerWords.stops ? "stop" : "queue",
      hint: steerWords.sentence,
      disabled: !canSend || !steerOk,
      reason: !steerOk ? "This agent cannot be steered." : "Write a message first.",
      onSelect: () => void submit("steer"),
    },
  ];
  const closeMenu = useMemo(
    () => () => {
      setMenu((now) => {
        // The focus goes back to what opened the menu, unless it is somewhere the person put it (the box, the button).
        queueMicrotask(() => {
          if (document.activeElement === null || document.activeElement === document.body) (now === "attach" ? plus.current : primary.current)?.focus();
        });
        return null;
      });
    },
    [],
  );

  // The attach button sits before the box from `sm` up and on the row under it on a phone. It is drawn in both places, one
  // of them hidden (display: none), so the keyboard goes through the bar in the order it is on screen at every width: on a
  // phone the box, attach, the chip, send. Its menu opens in the stack, above the bar, as the send menu does.
  const attachButton = (where: "wide" | "phone"): ReactNode => (
    <div className={cx("relative", where === "wide" ? "hidden sm:block" : "sm:hidden")} data-attach={where}>
      <RoundButton
        aria-expanded={menu === "attach"}
        aria-haspopup="menu"
        disabled={submitting}
        icon="plus"
        label="Attach"
        onClick={(event) => {
          plus.current = event.currentTarget;
          setMenu((now) => (now === "attach" ? null : "attach"));
        }}
        title="Attach files"
      />
    </div>
  );

  return (
    <div ref={host} className="sv-composer-host pointer-events-none absolute inset-0 z-10 flex flex-col justify-end" data-composer="form" data-composer-host>
      <div ref={stack} className="sv-composer mx-auto flex max-h-full w-full max-w-3xl flex-col gap-2">
        {/* Everything here fits between the top of the view and the keyboard or the home indicator (the host's padding): the
            stack may take the whole of that room, and room.ts shares it out when it is short (useRoom). A waiting request's
            answers never shrink; the open tray's list, the request's text, the box and the tray's strip give way, in that
            order. What still does not fit scrolls: this area is a scroll area anchored at its bottom by layout alone
            (column-reverse, one child), so the answers are in view at rest and the rest is reached by scrolling, never cut
            off. A menu opened above the bar takes its room from here, and scrolls when it has too little. */}
        <div
          ref={above}
          className="pointer-events-auto flex min-h-0 flex-col-reverse overflow-y-auto overscroll-contain"
          data-composer-above
        >
          <div ref={inner} className="flex shrink-0 flex-col gap-2">
          {(!persistent && outboxNote !== "") || (kept === "memory" && text !== "") || reason !== null || dropped.length > 0 ? (
            <div className="flex max-h-24 shrink-0 flex-col gap-1.5 overflow-y-auto">
              {!persistent && outboxNote !== "" ? (
                <p className="sv-glass pointer-events-auto rounded-glass px-3 py-1.5 text-xs text-secondary" data-outbox-note role="status">
                  {asArrived(outboxNote)}
                </p>
              ) : null}
              {dropped.length > 0 ? (
                <p className="sv-glass pointer-events-auto flex items-start gap-2 rounded-glass px-3 py-1.5 text-xs text-secondary" data-dropped-files role="status">
                  <span className="min-w-0 flex-1 break-words">{`The hub no longer keeps ${plural(dropped.length, "attachment")} from this draft (${dropped.slice(0, 3).map((name) => cut(name, 40).text).join(", ")}${dropped.length > 3 ? ", ..." : ""}), so ${dropped.length === 1 ? "it was" : "they were"} left out. Your text is kept. Attach ${dropped.length === 1 ? "it" : "them"} again.`}</span>
                  <button aria-label="Dismiss this note" className="shrink-0 underline focus-visible:outline-2 focus-visible:outline-interactive" onClick={() => setDropped([])} type="button">
                    Dismiss
                  </button>
                </p>
              ) : null}
              {kept === "memory" && text !== "" ? (
                <p className="sv-glass pointer-events-auto rounded-glass px-3 py-1.5 text-xs text-secondary" data-draft-note role="status">
                  This draft cannot be kept on this device, so it will not survive a reload.
                </p>
              ) : null}
              {reason !== null && notice !== null ? (
                <ErrorNote aria-live="polite" data-composer-reason="error" id={reasonId}>
                  {reason}
                </ErrorNote>
              ) : reason !== null ? (
                <p
                  aria-live="polite"
                  className="sv-glass pointer-events-auto rounded-glass px-3 py-1.5 text-xs text-secondary"
                  data-composer-reason={blockedBy !== null ? "blocked" : note !== null ? "connection" : "none"}
                  id={reasonId}
                  role="status"
                >
                  {reason}
                </p>
              ) : null}
            </div>
          ) : null}
          <Guard message="The queue could not be shown. Queued messages are still sent when the reply ends." part="tray" resetKey={queue}>
            <QueueTray concealed={fit.hideStrip} confirmMs={confirmMs} onKeep={keep} settleMs={settleMs} squeezed={fit.squeezeList} store={store} />
          </Guard>
          <Guard message="This request could not be shown. Answer it in the terminal or on another device." part="dock">
            <RequestDock confirmMs={confirmMs} queuedHidden={fit.hideStrip ? queue.length : 0} scope={sessionKey} settleMs={settleMs} store={store} />
          </Guard>
          </div>
        </div>
        {/* In the stack, between what is above the bar and the bar: it does not cover a request that is waiting (the dock
            makes room and stays in view) or the draft (a draft of several lines has its first line level with the button). */}
        {menu === "send" ? (
          <div className="flex min-h-10 items-start justify-end overflow-y-auto" data-send-menu>
            <Menu items={sendItems} label="Send options" onClose={closeMenu} placement="inline" />
          </div>
        ) : null}
        {/* The attach menu too: in the stack, so it covers neither a waiting request's answers nor anything above the view. */}
        {menu === "attach" ? (
          <div className="flex min-h-10 items-start justify-start overflow-y-auto" data-attach-menu>
            <Menu items={attachItems} label="Attach" onClose={closeMenu} placement="inline" />
          </div>
        ) : null}
        <form
          aria-label="Composer"
          className="sv-glass pointer-events-auto relative flex shrink-0 flex-col gap-1 rounded-bar px-1.5 py-1.5 shadow-sm focus-within:border-border-strong"
          onSubmit={(event: FormEvent) => {
            event.preventDefault();
            if (canSend) void submit("queue");
          }}
        >
          {files.length > 0 || uploads.length > 0 ? (
            <ul aria-label="Attachments" className="flex flex-wrap gap-1.5 px-2 pt-1">
              {files.map((file) => {
                const name = cut(file.name, 60);
                return (
                  <li key={file.ref} className="flex items-center gap-1 rounded-full border border-border bg-subtle py-0.5 pr-1 pl-2.5 text-xs" data-file={file.ref}>
                    <Icon className="size-3.5 text-muted" name="file" />
                    <span className="max-w-40 truncate">{name.text}</span>
                    <button
                      aria-label={`Remove ${name.text}`}
                      className="grid size-5 place-items-center rounded-full hover:bg-hover focus-visible:outline-2 focus-visible:outline-interactive"
                      disabled={submitting}
                      onClick={() => update((now) => ({ ...now, files: now.files.filter((entry) => entry.ref !== file.ref) }))}
                      type="button"
                    >
                      <Icon className="size-3" name="x" />
                    </button>
                  </li>
                );
              })}
              {uploads.map((entry) => (
                <li key={`u${entry.id}`} className="flex items-center gap-1 rounded-full border border-border bg-subtle py-0.5 pr-1 pl-2.5 text-xs" data-upload={entry.error === null ? "uploading" : "failed"}>
                  {entry.error === null ? <Spinner /> : <StateArrow colour="red" />}
                  <span className="max-w-40 truncate">{cut(entry.name, 60).text}</span>
                  {entry.error !== null ? (
                    <>
                      <span>{entry.error}</span>
                      <button
                        aria-label={`Dismiss ${cut(entry.name, 60).text}`}
                        className="grid size-5 place-items-center rounded-full hover:bg-hover focus-visible:outline-2 focus-visible:outline-interactive"
                        onClick={() => setUploads((now) => now.filter((e) => e.id !== entry.id))}
                        type="button"
                      >
                        <Icon className="size-3" name="x" />
                      </button>
                    </>
                  ) : null}
                </li>
              ))}
            </ul>
          ) : null}
          {/* One row from `sm` up: attach, the box, the chip, stop, send. On a phone the box takes the whole width on a row of its
              own, and attach, the chip and stop and send sit on the row under it, in the order a keyboard goes through them. */}
          <div className="flex flex-wrap items-end gap-1 sm:flex-nowrap">
            <input ref={picker} accept={ACCEPT} aria-label="Choose files to attach" className="hidden" multiple onChange={(event) => addFiles(event.currentTarget.files)} tabIndex={-1} type="file" />
            {attachButton("wide")}
            <textarea
              ref={box}
              aria-busy={submitting}
              aria-describedby={reason === null ? undefined : reasonId}
              aria-label="Message"
              className={cx("sv-box max-h-50 min-h-9 min-w-0 flex-1 resize-none bg-transparent px-1.5 py-1.5 text-sm leading-6 placeholder:text-muted focus:outline-none", !fit.compactBar && "max-sm:basis-full max-sm:px-2.5")}
              onChange={(event) => {
                const value = event.currentTarget.value;
                update((now) => ({ ...now, text: value }));
              }}
              onCompositionEnd={() => {
                composing.current = false;
              }}
              onCompositionStart={() => {
                composing.current = true;
              }}
              onKeyDown={onKeyDown}
              placeholder={busyTurn ? QUEUE_PLACEHOLDER : COMPOSER_PLACEHOLDER}
              readOnly={submitting}
              rows={1}
              value={text}
            />
            {attachButton("phone")}
            {chip}
            {/* On a phone: pushes stop and send to the right of the row under the box. */}
            <span aria-hidden="true" className={cx("flex-1 sm:hidden", fit.compactBar && "hidden")} data-bar-spacer />
            {busyTurn ? (
              <RoundButton
                aria-describedby={stopDisabled && refusalMessage !== null ? reasonId : undefined}
                disabled={stopDisabled}
                label="Stop the reply"
                onClick={() => void stop()}
                title={refusalMessage ?? (stopState === "sent" ? "Stopping" : "Stop the reply in progress")}
                tone="danger"
              >
                {stopState === "sending" ? <Spinner className="text-card" /> : <Icon className="size-4" name="stop" />}
              </RoundButton>
            ) : null}
            <div className="relative">
              <RoundButton
                ref={primary}
                aria-expanded={busyTurn ? menu === "send" : undefined}
                aria-haspopup={busyTurn ? "menu" : undefined}
                disabled={submitting || !hasContent || blockedBy !== null}
                label={busyTurn ? "Queue message" : "Send message"}
                onBlur={() => void feed({ type: "blur" })}
                onClick={(event) => {
                  if (feed({ type: "click", detail: event.detail }) === "swallow") {
                    // The tail of a hold that opened the menu: not a press.
                    event.preventDefault();
                    return;
                  }
                  if (canSend) void submit("queue");
                }}
                onContextMenu={(event) => {
                  if (!busyTurn || !menuOffered) return;
                  event.preventDefault();
                  if (feed({ type: "contextmenu", menuOffered }) === "open-menu") openSendMenu();
                }}
                onKeyDown={(event) => {
                  feed({ type: "key" });
                  if (busyTurn && (event.key === "ArrowUp" || (event.shiftKey && event.key === "F10"))) {
                    event.preventDefault();
                    openSendMenu();
                  }
                }}
                onPointerCancel={() => void feed({ type: "cancel" })}
                onPointerDown={(event) => {
                  if (event.button !== 0) return;
                  const holdable = busyTurn && menuOffered;
                  if (feed({ type: "down", holdable }) === "start-hold") {
                    stopHold();
                    hold.current = setTimeout(() => {
                      hold.current = null;
                      // The reply may have ended during the hold (the button became Send): then it is only a long press, and no menu applies.
                      if (!holdApplies.current) return;
                      if (feed({ type: "hold" }) === "open-menu") openSendMenu();
                    }, holdMs);
                  }
                }}
                onPointerLeave={() => void feed({ type: "leave" })}
                onPointerUp={() => void feed({ type: "up" })}
                title={busyTurn ? "Queue this message (hold for more)" : "Send"}
                tone="primary"
              >
                {submitting ? <Spinner className="text-card" /> : <Icon className="size-4.5" name={busyTurn ? "queue" : "send"} />}
              </RoundButton>
            </div>
          </div>
        </form>
      </div>
    </div>
  );
}

/**
 * The message bar, the approval and question dock, and the queued tray: everything over the bottom of the
 * timeline. A session that cannot be driven gets a bar with the reason in place of all of it.
 */
export function Composer({ store, sessionKey, upload, settleMs = SETTLE_MS, holdMs = HOLD_MS, confirmMs = CONFIRM_MS, continueWaitMs = WAIT_MS, chip }: ComposerProps) {
  const row = useSessionStore(store, (s) => s.session.row ?? null);
  const cause = useMemo(() => readOnlyCause(row), [row]);
  // A part that failed tries again when the options change (the value that broke it may be gone).
  const optionsView = useSessionStore(store, (s) => s.sessionOptions);
  const stage = useMemo<Upload>(() => upload ?? httpUpload(sessionKey), [upload, sessionKey]);
  if (cause !== null) return <ReadOnlyBar cause={cause} settleMs={settleMs} store={store} waitMs={continueWaitMs} />;
  const slot =
    chip === undefined ? (
      <Guard fallback={<span data-composer-failed="chip" hidden />} message="The settings could not be shown." part="chip" resetKey={optionsView}>
        <SettingsChip settleMs={settleMs} store={store} />
      </Guard>
    ) : (
      chip
    );
  return <Form key={sessionKey} chip={slot} confirmMs={confirmMs} holdMs={holdMs} sessionKey={sessionKey} settleMs={settleMs} store={store} upload={stage} />;
}
