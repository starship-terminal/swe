// The changes panel (G19): what each turn (or restore) changed in the working folder, as the keeper measured it, a
// diff per file, and Restore. A right panel at 1024 px and wider, a sheet over the page below that.
import "./changes.css";

import { createContext, useCallback, useContext, useEffect, useId, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from "react";

import { useSessionStore, type ChangedFile, type ChangeSet, type CheckpointInfo, type SessionStore } from "../../core";
import { clip, diffLines, plural } from "../../session/format";
import { Button, cx, Icon } from "../../ui";
import { checkpointOfTurn } from "../checkpoints/plan";
import { RestoreControl } from "../checkpoints/RestoreControl";
import { cutPath, fileName, kindLabel, noDiffText, setLabel, viewOf } from "./model";

export interface ChangesUI {
  /** Open the panel on one change set; `restore` also opens its restore confirm (the footer's first press). */
  open(seq: number, options?: { restore?: boolean }): void;
  /** Whether a footer offers Restore now: the hub can, and no turn is running. */
  canRestore: boolean;
}

const ChangesContext = createContext<ChangesUI | null>(null);

/** What a turn footer reads to offer "Changes" and "Restore to before this turn": null outside a provider. */
export function useChanges(): ChangesUI | null {
  return useContext(ChangesContext);
}

interface Selection {
  seq: number;
  restore: boolean;
  /** Counts up on every open, so the same set opened again re-arms its confirm. */
  n: number;
  /** The element focus goes back to when the panel closes. */
  from: Element | null;
}

const WIDE = "(min-width: 1024px)";

function useWide(): boolean {
  const query = useMemo(() => (typeof window !== "undefined" && typeof window.matchMedia === "function" ? window.matchMedia(WIDE) : null), []);
  const [wide, setWide] = useState(() => query?.matches ?? true);
  useEffect(() => {
    if (query === null) return;
    const on = () => setWide(query.matches);
    query.addEventListener?.("change", on);
    return () => query.removeEventListener?.("change", on);
  }, [query]);
  return wide;
}

/** Holds which change set is open, and draws the panel beside (or over) its children. */
export function ChangesProvider({ store, children }: { store: SessionStore; children: ReactNode }) {
  const [selection, setSelection] = useState<Selection | null>(null);
  const counter = useRef(0);
  const supported = useSessionStore(store, (s) => s.restoreSupported);
  const turnOpen = useSessionStore(store, (s) => s.session.openTurn !== null || s.session.phase === "running" || s.session.phase === "waiting");
  const canRestore = supported === true && !turnOpen;
  const ui = useMemo<ChangesUI>(
    () => ({
      open(seq, options) {
        counter.current += 1;
        setSelection({ seq, restore: options?.restore === true, n: counter.current, from: document.activeElement });
      },
      canRestore,
    }),
    [canRestore],
  );
  // Another change set from the panel's own picker: the panel is drawn again, and focus still goes back to what first
  // opened it.
  const pick = useCallback((seq: number) => {
    counter.current += 1;
    const n = counter.current;
    setSelection((now) => ({ seq, restore: false, n, from: now?.from ?? document.activeElement }));
  }, []);
  const close = useCallback(() => {
    setSelection((now) => {
      const back = now?.from;
      if (back instanceof HTMLElement && back.isConnected) setTimeout(() => back.focus(), 0);
      return null;
    });
  }, []);
  return (
    <ChangesContext.Provider value={ui}>
      <div className="flex min-h-0 flex-1">
        <div className="relative flex min-h-0 min-w-0 flex-1 flex-col">{children}</div>
        {selection !== null ? <ChangesPanel key={selection.n} onClose={close} onPick={pick} selection={selection} store={store} /> : null}
      </div>
    </ChangesContext.Provider>
  );
}

function ChangesPanel({
  store,
  selection,
  onClose,
  onPick,
}: {
  store: SessionStore;
  selection: Selection;
  onClose(): void;
  onPick(seq: number): void;
}) {
  const wide = useWide();
  const titleId = useId();
  const changeSets = useSessionStore(store, (s) => s.session.changeSets);
  const checkpoints = useSessionStore(store, (s) => s.session.checkpoints);
  const turns = useSessionStore(store, (s) => s.session.turns);
  const set = changeSets.find((c) => c.seq === selection.seq) ?? changeSets[changeSets.length - 1];
  const heading = useRef<HTMLHeadingElement | null>(null);

  // Focus goes to the heading, unless the confirm the footer asked for took it (it focuses itself as it opens). A
  // Restore with nothing to do opens no confirm, so the heading still takes it: a sheet must never leave focus
  // behind it.
  useEffect(() => {
    if (!selection.restore) {
      heading.current?.focus();
      return;
    }
    const timer = setTimeout(() => {
      const here = heading.current?.closest("[data-changes]");
      if (here !== null && here !== undefined && !here.contains(document.activeElement)) heading.current?.focus();
    }, 0);
    return () => clearTimeout(timer);
  }, [selection.restore]);

  const onKey = (event: KeyboardEvent<HTMLElement>) => {
    if (event.key === "Escape") {
      event.stopPropagation();
      onClose();
      return;
    }
    // A sheet is modal: Tab goes round inside it.
    if (event.key === "Tab" && !wide) {
      const inside = Array.from(event.currentTarget.querySelectorAll<HTMLElement>("button:not([disabled]), select, [tabindex='0']"));
      const first = inside[0];
      const last = inside[inside.length - 1];
      if (first === undefined || last === undefined) return;
      // Focus on something that is not in the list (the heading the sheet opens on) counts as before the first.
      const at = inside.indexOf(document.activeElement as HTMLElement);
      if (event.shiftKey && at <= 0) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && at === inside.length - 1) {
        event.preventDefault();
        first.focus();
      }
    }
  };

  // Newest first in the picker; turns are numbered in the order they ran.
  const options = useMemo(() => {
    let turn = 0;
    const numbered = changeSets.map((c) => ({ set: c, n: c.cause === "restore" ? 0 : ++turn }));
    // A turn the keeper measured as changing nothing has nothing to show.
    return numbered.filter(({ set: c }) => c.files.length + (c.more ?? 0) > 0).reverse();
  }, [changeSets]);

  const body =
    set === undefined ? (
      <p className="px-4 py-6 text-sm text-secondary">No changes yet. Each turn that changes a file adds its changes here.</p>
    ) : (
      <SetView key={set.seq} armed={selection.restore && set.seq === selection.seq} checkpoints={checkpoints} set={set} store={store} />
    );

  return (
    <>
      {!wide ? <div aria-hidden="true" className="sv-sheet-backdrop fixed inset-0 z-40 bg-wash" onClick={onClose} /> : null}
      <aside
        aria-labelledby={titleId}
        aria-modal={wide ? undefined : true}
        className={cx(
          "flex min-h-0 flex-col bg-panel",
          wide ? "sv-panel-enter w-96 shrink-0 border-l border-border" : "sv-sheet fixed inset-x-0 bottom-0 z-50 rounded-t-dialog border-t border-border-strong pb-safe-bottom shadow-lg",
        )}
        data-changes={wide ? "panel" : "sheet"}
        onKeyDown={onKey}
        role={wide ? "complementary" : "dialog"}
      >
        <header className="flex shrink-0 items-center gap-2 border-b border-border px-4 py-2.5">
          <h2 ref={heading} className="min-w-0 flex-1 truncate text-sm font-semibold text-primary outline-none" id={titleId} tabIndex={-1}>
            Changes
          </h2>
          <button
            aria-label="Close changes"
            className="inline-flex size-7 items-center justify-center rounded-control text-secondary hover:bg-hover focus-visible:outline-2 focus-visible:outline-interactive motion-safe:transition-colors"
            onClick={onClose}
            type="button"
          >
            <Icon className="size-4" name="x" />
          </button>
        </header>
        {options.length > 1 ? (
          <div className="shrink-0 border-b border-border px-4 py-2">
            <label className="flex items-center gap-2 text-xs text-secondary">
              <span className="shrink-0">Showing</span>
              <select
                className="h-7 min-w-0 flex-1 rounded-field border border-border bg-card px-2 text-xs text-primary focus-visible:outline-2 focus-visible:outline-interactive"
                onChange={(event) => onPick(Number(event.target.value))}
                value={set?.seq ?? ""}
              >
                {options.map(({ set: c, n }) => (
                  <option key={c.seq} value={c.seq}>
                    {setLabel(c, turns, n)} ({plural(c.files.length + (c.more ?? 0), "file")})
                  </option>
                ))}
              </select>
            </label>
          </div>
        ) : null}
        <div className="min-h-0 flex-1 overflow-y-auto">{body}</div>
      </aside>
    </>
  );
}

function SetView({ store, set, checkpoints, armed }: { store: SessionStore; set: ChangeSet; checkpoints: readonly CheckpointInfo[]; armed: boolean }) {
  const view = useMemo(() => viewOf(set), [set]);
  const [open, setOpen] = useState<string | null>(null);
  const list = useRef<HTMLDivElement | null>(null);
  // The checkpoint a Restore here goes back to: the turn's own, or for a restore the one it saved first (Undo).
  const target =
    set.cause === "restore"
      ? (() => {
          const restored = checkpoints.find((c) => c.checkpoint_id === set.checkpointId);
          // The restore's change set and its checkpoint.restored share a command id; other events may come between them.
          const same = restored?.restoredBy !== undefined && set.commandId !== undefined ? restored.restoredBy === set.commandId : restored?.restoredSeq === set.seq + 1;
          const undoId = same ? restored?.undoId : undefined;
          return undoId === undefined ? undefined : checkpoints.find((c) => c.checkpoint_id === undoId);
        })()
      : set.turnId !== undefined
        ? checkpointOfTurn(checkpoints, set.turnId)
        : undefined;

  // Arrow keys move between the files, as in a list.
  const onKey = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
    const buttons = Array.from(list.current?.querySelectorAll<HTMLButtonElement>("button[data-file]") ?? []);
    const at = buttons.indexOf(document.activeElement as HTMLButtonElement);
    if (at < 0) return;
    event.preventDefault();
    buttons[Math.max(0, Math.min(buttons.length - 1, at + (event.key === "ArrowDown" ? 1 : -1)))]?.focus();
  };

  return (
    <div className="space-y-3 px-4 py-3">
      <p className="text-xs text-secondary" data-summary="">
        {plural(view.files, "file")} <span className="text-success">+{view.added}</span> <span className="text-danger-text">−{view.removed}</span>
        {set.cause === "restore" ? " by a restore" : ""}
      </p>
      {target !== undefined && target.skipped !== true ? (
        <RestoreControl armed={armed} checkpoint={target} label={set.cause === "restore" ? "Undo this restore" : "Restore to before this turn"} store={store} />
      ) : target?.skipped === true ? (
        <p className="text-xs text-muted">{target.note ?? "No checkpoint was taken before this turn."}</p>
      ) : null}
      <div ref={list} aria-label="Changed files" className="space-y-2" onKeyDown={onKey} role="list">
        {view.groups.map((group) => (
          <div key={group.folder} className="space-y-0.5" role="listitem">
            {group.folder !== "" ? (
              <p className="flex items-center gap-1.5 px-1 pt-1 text-xs text-muted">
                <Icon className="size-3.5 shrink-0" name="folder" />
                <span className="min-w-0 truncate" title={group.folder}>
                  {cutPath(group.folder)}
                </span>
              </p>
            ) : null}
            <ul className="space-y-0.5">
              {group.files.map((file) => (
                <li key={file.path}>
                  <FileRow file={file} onToggle={() => setOpen((now) => (now === file.path ? null : file.path))} open={open === file.path} />
                </li>
              ))}
            </ul>
          </div>
        ))}
      </div>
      {view.hidden > 0 ? <p className="text-xs text-muted">and {plural(view.hidden, "more file")} not listed here.</p> : null}
    </div>
  );
}

function FileRow({ file, open, onToggle }: { file: ChangedFile; open: boolean; onToggle(): void }) {
  const diffId = useId();
  return (
    <div>
      <button
        aria-controls={diffId}
        aria-expanded={open}
        aria-label={`${kindLabel(file)}: ${file.path}${file.added !== undefined ? `, ${file.added} lines added, ${file.removed ?? 0} removed` : ""}`}
        className="flex w-full min-w-0 items-center gap-2 rounded-control px-1.5 py-1 text-left text-xs hover:bg-hover focus-visible:outline-2 focus-visible:outline-interactive motion-safe:transition-colors"
        data-file={file.kind}
        onClick={onToggle}
        type="button"
      >
        <Icon className={cx("sv-chevron size-3 shrink-0 text-muted", open && "sv-chevron-open")} name="chevron" />
        <Icon className="size-3.5 shrink-0 text-muted" name="file" />
        <span className={cx("min-w-0 flex-1 truncate", file.kind === "delete" ? "text-secondary line-through" : "text-primary")}>{cutPath(fileName(file.path))}</span>
        {file.kind !== "modify" ? <span className="shrink-0 text-muted">{kindLabel(file)}</span> : null}
        {file.added !== undefined || file.removed !== undefined ? (
          <span className="shrink-0 tabular-nums">
            <span className="text-success">+{file.added ?? 0}</span> <span className="text-danger-text">−{file.removed ?? 0}</span>
          </span>
        ) : null}
      </button>
      <div className="sv-collapse" data-open={open} id={diffId}>
        <div className="sv-collapse-inner">{open ? <FileDiff file={file} /> : null}</div>
      </div>
    </div>
  );
}

function FileDiff({ file }: { file: ChangedFile }) {
  if (file.big === true) return <p className="py-1.5 pl-7 text-xs text-muted">This file is too large to keep a copy of, so there is no diff.</p>;
  if (file.binary === true) return <p className="py-1.5 pl-7 text-xs text-muted">A binary file: there is no diff to show.</p>;
  if (file.diff === undefined || file.diff === "") {
    return <p className="py-1.5 pl-7 text-xs text-muted">{noDiffText(file)}</p>;
  }
  // Cut as G12 cuts a tool's diff: lines, then characters.
  const { text: shown, hidden } = clip(file.diff);
  const lines = diffLines(shown);
  return (
    <div className="py-1.5 pl-1.5">
      <pre className="max-h-96 overflow-auto rounded-block border border-border bg-subtle py-1.5 font-mono text-xs leading-5">
        <code className="block min-w-max">
          {lines.map((line, index) => (
            <span
              key={index}
              className={cx(
                "block px-2.5",
                line.kind === "add" && "text-success",
                line.kind === "remove" && "text-danger-text",
                (line.kind === "hunk" || line.kind === "header") && "text-muted",
              )}
            >
              {line.text === "" ? " " : line.text}
            </span>
          ))}
        </code>
      </pre>
      {hidden > 0 ? <p className="mt-1 text-xs text-muted">{plural(hidden, "more character")} not shown.</p> : null}
    </div>
  );
}


