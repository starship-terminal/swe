// What the view knows about the devices that work on a session, from the hub's own list (`GET /v1/devices`).
// Pure, so it is tested without a screen. A name is another person's (or another machine's) text: it is
// cleaned and cut here, and drawn as a text node.

/** The longest name drawn, in characters; the rest is an ellipsis. */
export const NAME_MAX = 40;

/** What stands in for a device the hub's list does not have, or whose name is empty once cleaned. */
export const ANOTHER_DEVICE = "another device";

// Control characters, the format characters that reorder or hide text (bidirectional marks and overrides,
// zero-width spaces and joiners, the byte order mark), and line and paragraph separators.
const UNSEEN = /[\p{Cc}\p{Cf}\u2028\u2029]/gu;

/** A device name as it is drawn: unseen characters dropped, white space made one space, cut at `NAME_MAX`. Empty when nothing is left. */
export function cleanName(raw: unknown): string {
  if (typeof raw !== "string") return "";
  const text = raw.replace(UNSEEN, " ").replace(/\s+/gu, " ").trim();
  const chars = Array.from(text);
  return chars.length > NAME_MAX ? `${chars.slice(0, NAME_MAX - 1).join("").trimEnd()}…` : text;
}

/** One device the hub lists. */
export interface Device {
  name: string;
  /** The hub says this is the device asking. */
  thisDevice: boolean;
  /** The hub still lists the row, but its credential is gone: its name no longer says who answered. */
  revoked: boolean;
}

/** The devices by id: paired devices and the owner's tailnet sign-ins. */
export type DeviceList = ReadonlyMap<string, Device>;

const IDS_MAX = 500;

function rowsOf(value: unknown): Record<string, unknown>[] {
  return Array.isArray(value) ? value.filter((row): row is Record<string, unknown> => typeof row === "object" && row !== null).slice(0, IDS_MAX) : [];
}

/** Read the hub's answer: `devices[]` (`id`, `name`) and `signins[]` (`id`, `node_name`), each with `this_device`. Null when it is not that. */
export function parseDevices(body: unknown): DeviceList | null {
  if (typeof body !== "object" || body === null) return null;
  const answer = body as { devices?: unknown; signins?: unknown };
  if (!Array.isArray(answer.devices) && !Array.isArray(answer.signins)) return null;
  const list = new Map<string, Device>();
  // A device renamed from its own settings keeps its paired `name` and gains a `display_name`: that is the one it was given.
  for (const [rows, nameFields] of [
    [rowsOf(answer.signins), ["node_name"]],
    [rowsOf(answer.devices), ["display_name", "name"]],
  ] as const) {
    for (const row of rows) {
      const id = row["id"];
      if (typeof id !== "string" || id === "") continue;
      const name = nameFields.map((field) => cleanName(row[field])).find((cleaned) => cleaned !== "") ?? "";
      const revoked = row["revoked"] === true || (typeof row["revoked_at"] === "number" && row["revoked_at"] > 0);
      list.set(id, { name, thisDevice: row["this_device"] === true, revoked });
    }
  }
  return list;
}

/** Who an event's `by` names, as far as the list says. */
export type Who = { kind: "unknown" } | { kind: "none" } | { kind: "this" } | { kind: "notification" } | { kind: "other"; name: string };

/** The id the hub gives an approval answered from a notification's button (no device did it). */
export const NOTIFICATION_ID = "ntfy-action";

/**
 * `unknown`: no list yet (or it could not be read): the view does not guess whether `by` is this device.
 * `none`: the event names no device (the terminal, the harness, autonomy). `this`: the device asking. `other`:
 * another one, with its cleaned name, or "another device" when the list has none for that id or the device has
 * been signed out since. `notification`: answered with a button on a notification, not from any device.
 */
export function whoIs(list: DeviceList | null, by: string | undefined): Who {
  if (by === undefined || by === "") return { kind: "none" };
  if (by === NOTIFICATION_ID) return { kind: "notification" };
  if (list === null) return { kind: "unknown" };
  const device = list.get(by);
  if (device?.thisDevice === true) return { kind: "this" };
  return { kind: "other", name: device === undefined || device.revoked || device.name === "" ? ANOTHER_DEVICE : device.name };
}
