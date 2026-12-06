// What the changes panel draws, worked out with no React in it (G19). Paths and diff lines come from the agent's
// folder: they are text, cut to fixed sizes, never markup.
import type { ChangedFile, ChangeSet, TurnInfo } from "../../core";

/** At most this many files are drawn in one change set (the keeper lists at most 1,000 too). */
export const FILES_SHOWN = 1000;
/** A path longer than this is cut in its label; its accessible name keeps it whole. */
export const PATH_CHARS = 300;

export interface FolderGroup {
  /** The folder, "" for the top of the working folder. */
  folder: string;
  files: ChangedFile[];
}

export interface ChangeView {
  groups: FolderGroup[];
  files: number;
  added: number;
  removed: number;
  /** Files changed and not drawn: the keeper's `more`, and any past `FILES_SHOWN`. */
  hidden: number;
}

/** Cut a path for a label: the end stays, since the file name is the part a person reads. */
export function cutPath(path: string, max = PATH_CHARS): string {
  return path.length <= max ? path : `…${path.slice(path.length - max + 1)}`;
}

function folderOf(path: string): string {
  const at = path.lastIndexOf("/");
  return at < 0 ? "" : path.slice(0, at);
}

export function fileName(path: string): string {
  const at = path.lastIndexOf("/");
  return at < 0 ? path : path.slice(at + 1);
}

/** A change set's files by folder (folders and files in path order), with its totals. */
export function viewOf(set: Pick<ChangeSet, "files" | "more">): ChangeView {
  const shown = set.files.slice(0, FILES_SHOWN);
  const byFolder = new Map<string, ChangedFile[]>();
  let added = 0;
  let removed = 0;
  for (const file of set.files) {
    added += file.added ?? 0;
    removed += file.removed ?? 0;
  }
  for (const file of [...shown].sort((a, b) => (a.path < b.path ? -1 : a.path > b.path ? 1 : 0))) {
    const folder = folderOf(file.path);
    const list = byFolder.get(folder);
    if (list === undefined) byFolder.set(folder, [file]);
    else list.push(file);
  }
  const groups = [...byFolder]
    .sort(([a], [b]) => (a === "" ? -1 : b === "" ? 1 : a < b ? -1 : a > b ? 1 : 0))
    .map(([folder, files]) => ({ folder, files }));
  return {
    groups,
    files: set.files.length + (set.more ?? 0),
    added,
    removed,
    hidden: set.files.length - shown.length + (set.more ?? 0),
  };
}

/** The words for one change set in the panel's picker: whose change it was, and when. */
export function setLabel(set: ChangeSet, turns: readonly TurnInfo[], index: number): string {
  if (set.cause === "restore") return "A restore";
  const turn = set.turnId === undefined ? undefined : turns.find((t) => t.id === set.turnId);
  const said = turn?.text?.replace(/\s+/g, " ").trim() ?? "";
  if (said !== "") return `Turn ${index}: ${said.length > 48 ? `${said.slice(0, 47)}…` : said}`;
  return `Turn ${index}`;
}

export const KIND_LABEL: Record<ChangedFile["kind"], string> = {
  add: "Added",
  modify: "Changed",
  delete: "Deleted",
};

/** What a file's row calls its change: "Added" only when the keeper is sure the agent made it. */
export function kindLabel(file: Pick<ChangedFile, "kind" | "unsure">): string {
  return file.kind === "add" && file.unsure === true ? "Appeared" : KIND_LABEL[file.kind];
}

/** Why a changed file has no diff to show. */
export function noDiffText(file: Pick<ChangedFile, "no_diff">): string {
  switch (file.no_diff) {
    case "secret":
      return "Diff not shown for this file: its name or its content looks like it holds a secret.";
    case "budget":
      return "No diff for this file: this turn changed more than could be diffed in time.";
    default:
      return "The diff of this file is too long to show here.";
  }
}
