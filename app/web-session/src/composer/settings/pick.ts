// The one place the sheet changes an option. It reads the store's answer at the moment of the press, never what
// was drawn a moment ago, so a double tap, a held key or a render that has not happened yet cannot send twice.
// Nothing here can name `permission_mode`: the type of `name` leaves it out, and the store refuses it as well.
import type { OptionName, OptionValue, OptionView, SessionStore } from "../../core";

export type ChangeName = Exclude<OptionName, "permission_mode">;

/**
 * - `sent`: handed to the store (which sends it now, or after the change in flight).
 * - `same`: the hub's value is already this one and nothing is in flight: nothing to say.
 * - `pending`: this very value is already on its way.
 * - `refused`: the option cannot change now.
 */
export type PickResult = "sent" | "same" | "pending" | "refused";

export function pickOption<N extends ChangeName>(store: SessionStore, name: N, value: OptionValue<N>): PickResult {
  const view = store.getState().sessionOptions[name] as OptionView | undefined;
  if (view === undefined || !view.canChange) return "refused";
  if (view.pending !== null) {
    if (view.pending.value === value) return "pending";
  } else if (view.value === value) return "same";
  // With another value in flight this is the store's `next` rule: the latest value asked for goes when that settles.
  void store.getState().setOption(name, value);
  return "sent";
}
