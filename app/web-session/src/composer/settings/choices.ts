// What the sheet draws of an agent's list of values (models, efforts). The list comes from the agent or its
// provider, so it is untrusted: every entry is read as plain strings, every text has a size cap, the number of
// entries read and the number of rows drawn at once are capped, and a letter that is shown is the letter that
// arrived (a cut only ends a text, and says so with an ellipsis).
import type { OptionChoice } from "../../core";
import { cut } from "../text";

/** How many entries of an agent's list are read at all. A list longer than this is cut, and the sheet says so. */
export const CHOICES_READ = 2000;
/** How many rows one list draws at once, whatever the list holds; the search narrows the rest. */
export const ROWS_SHOWN = 100;
/** How many characters of a name show (the label, or the id when there is none). */
export const NAME_CHARS = 120;
/** How many characters of a description show under a name. */
export const DESCRIPTION_CHARS = 240;
/** How many characters of the model's name show on the chip. */
export const CHIP_CHARS = 24;
/** How much of an entry's id and label the search looks at. */
const SEARCH_CHARS = 400;
/** The id the agent gives its own default model (Claude lists one); no other adapter names a default. */
export const DEFAULT_ID = "default";

export interface Choice {
  /** The agent's id, whole: it is what the store's `setOption` sends. */
  id: string;
  /** What shows as its name: the label, else the id, cut. */
  name: string;
  /** What shows under the name, or null. */
  detail: string | null;
  /** The agent's own default (an id of `default`). */
  isDefault: boolean;
  /** Lower case, for the search only. */
  haystack: string;
}

/** A text with a cut marked by an ellipsis. */
export function shown(text: string, max: number): string {
  const part = cut(text, max);
  return part.cut ? `${part.text}…` : part.text;
}

/** One entry as plain text, or null when it is not an entry (no string id). */
function read(entry: unknown): Choice | null {
  if (typeof entry !== "object" || entry === null) return null;
  const raw = entry as Partial<OptionChoice>;
  if (typeof raw.id !== "string" || raw.id === "") return null;
  const label = typeof raw.label === "string" && raw.label.trim() !== "" ? raw.label : null;
  const detail = typeof raw.description === "string" && raw.description.trim() !== "" ? raw.description : null;
  return {
    id: raw.id,
    name: shown(label ?? raw.id, NAME_CHARS),
    detail: detail === null ? null : shown(detail, DESCRIPTION_CHARS),
    isDefault: raw.id === DEFAULT_ID,
    haystack: `${raw.id.slice(0, SEARCH_CHARS)}\n${(label ?? "").slice(0, SEARCH_CHARS)}`.toLowerCase(),
  };
}

export interface ChoiceList {
  /** What was read, at most `CHOICES_READ`. */
  list: Choice[];
  /** How many entries the agent sent in all. */
  total: number;
  /** How many entries the agent sent beyond what was read. */
  unread: number;
}

/** The agent's list as the sheet reads it; null when the agent sent none (or nothing that is an entry). */
export function readChoices(choices: readonly OptionChoice[] | null): ChoiceList | null {
  if (choices === null || !Array.isArray(choices)) return null;
  const list: Choice[] = [];
  // An id the agent lists twice is one entry (the first): two rows with one id could not both be the value in force.
  const seen = new Set<string>();
  const end = Math.min(choices.length, CHOICES_READ);
  for (let i = 0; i < end; i++) {
    const entry = read(choices[i]);
    if (entry === null || seen.has(entry.id)) continue;
    seen.add(entry.id);
    list.push(entry);
  }
  return list.length === 0 ? null : { list, total: choices.length, unread: Math.max(0, choices.length - CHOICES_READ) };
}

/** The entries whose id or label holds `query` (any case), in the agent's order. An empty query keeps all. */
export function filterChoices(list: readonly Choice[], query: string): Choice[] {
  const needle = query.trim().toLowerCase();
  return needle === "" ? [...list] : list.filter((entry) => entry.haystack.includes(needle));
}

/** The chip's text: the current value's name from the list when it is there, else the value as the agent spelled it. */
export function chipName(value: string, list: ChoiceList | null): string {
  if (value === "") return "";
  const found = list?.list.find((entry) => entry.id === value);
  return shown(found?.name ?? value, CHIP_CHARS);
}

/** Whether the value in force is not in the agent's list: the sheet then shows it as a row of its own, above the list. */
export function offList(value: string, list: ChoiceList): boolean {
  return value !== "" && !list.list.some((entry) => entry.id === value);
}

/** The chip's name on a phone: its first two words, cut with an ellipsis. The letters are the agent's. */
export function shortName(name: string): string {
  const words = name.trim().split(/\s+/).slice(0, 2).join(" ");
  return shown(words, 14);
}

/**
 * The options as the sheet draws them: a value that is not the kind of thing it should be (a hub that sent a number for
 * a model, or text for plan mode) is read as nothing named yet, so one bad value costs its own row's text and not the sheet.
 */
export function safeOptions<T extends { model?: unknown; effort?: unknown; permission_mode?: unknown; plan_mode?: unknown }>(view: T): T {
  const text = (option: unknown): unknown =>
    typeof option === "object" && option !== null && typeof (option as { value?: unknown }).value !== "string" ? { ...option, value: "" } : option;
  const flag = (option: unknown): unknown =>
    typeof option === "object" && option !== null && typeof (option as { value?: unknown }).value !== "boolean" ? { ...option, value: false } : option;
  return { ...view, model: text(view.model), effort: text(view.effort), permission_mode: text(view.permission_mode), plan_mode: flag(view.plan_mode) };
}
