import { useEffect, useMemo, useRef, useState } from "react";

import { useSessionStore, type SessionStore } from "../../core";
import { cx, Icon, Spinner } from "../../ui";
import { chipName, readChoices, shortName } from "./choices";
import { SettingsSheet } from "./SettingsSheet";

/**
 * The model chip in the bar's slot: the model in force, as the agent lists it, with a chevron, and it opens the
 * session settings. With plan mode on it says so first ("Plan", and a plan icon), so a message is never sent unaware. On a
 * phone it shows the model's first two words on the row under the box. Not drawn when the
 * session offers nothing the page may change (no options known, or only the permission mode, which is shown and
 * never changed from here). A spinner takes the icon while any change is out.
 */
export function SettingsChip({ store, settleMs }: { store: SessionStore; settleMs: number }) {
  const view = useSessionStore(store, (s) => s.sessionOptions);
  const [target, setTarget] = useState<HTMLElement | null>(null);
  const button = useRef<HTMLButtonElement>(null);
  const wasOpen = useRef(false);
  const choices = view.model?.choices ?? null;
  const list = useMemo(() => readChoices(choices), [choices]);

  const open = target !== null;
  // Back to the chip when the sheet closes, however it closed.
  useEffect(() => {
    if (wasOpen.current && !open) button.current?.focus();
    wasOpen.current = open;
  }, [open]);

  const changeable = [view.model, view.effort, view.plan_mode].filter((option) => option !== undefined && option.reason !== "not_allowed");
  const visible = view.known && changeable.length > 0;
  // The chip going away takes the sheet with it: it must not come back open when the chip does.
  useEffect(() => {
    if (!visible) setTarget(null);
  }, [visible]);
  if (!visible) return null;
  const changing = [view.model, view.effort, view.plan_mode].some((option) => option?.pending != null);
  // A value that is not text (a hub that sent something else) is no name: the chip stays, and says nothing of the model.
  const name = view.model === undefined || typeof view.model.value !== "string" ? "" : chipName(view.model.value, list);
  // Plan mode in force is said before the model: the agent will only plan, whatever is typed.
  const planning = view.plan_mode?.value === true;
  const said = [...(planning ? ["plan mode on"] : []), ...(name === "" ? [] : [name])].join(", ");
  const label = `Session settings${said === "" ? "" : `: ${said}`}${changing ? ". Changing" : ""}`;

  return (
    <div data-slot="model-chip">
      <button
        ref={button}
        aria-busy={changing}
        aria-expanded={open}
        aria-haspopup="dialog"
        aria-label={label}
        className={cx(
          "sv-press flex h-9 min-w-9 items-center justify-center gap-1 rounded-full px-1.5 text-secondary hover:bg-hover hover:text-primary focus-visible:outline-2 focus-visible:outline-interactive motion-safe:transition-colors sm:px-2.5",
          open && "bg-hover text-primary",
        )}
        data-chip
        onClick={() => {
          if (open) {
            setTarget(null);
            return;
          }
          // Drawn in the view's host (the composer's parent) so it covers the timeline and stands above the bar.
          setTarget(button.current?.closest<HTMLElement>("[data-composer-host]")?.parentElement ?? document.body);
        }}
        // A held Enter or Space repeats; the repeat must not open and shut the sheet again.
        onKeyDown={(event) => {
          if (event.repeat) event.preventDefault();
        }}
        title={label}
        type="button"
      >
        {changing ? <Spinner className="size-4.5 p-0.5" /> : <Icon className="size-4.5" name={planning ? "plan" : "sliders"} />}
        {planning ? (
          <span className="shrink-0 text-sm font-medium text-primary" data-chip-plan>
            Plan
          </span>
        ) : null}
        {planning && name !== "" ? (
          <span aria-hidden="true" className="text-muted">
            ·
          </span>
        ) : null}
        {name !== "" ? <span className="hidden max-w-36 truncate text-sm sm:inline" data-chip-name>{name}</span> : null}
        {/* On a phone the bar puts the chip on a row of its own under the box: the short name always fits there. */}
        {name !== "" ? <span className="max-w-28 truncate text-sm sm:hidden" data-chip-short>{shortName(name)}</span> : null}
        <Icon className="hidden size-3 rotate-90 sm:block" name="chevron" />
      </button>
      {target !== null ? (
        <SettingsSheet onClose={() => setTarget(null)} settleMs={settleMs} store={store} target={target} />
      ) : null}
    </div>
  );
}
