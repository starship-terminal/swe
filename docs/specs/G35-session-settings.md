# G35: session settings, the model chip and its sheet

Status: built. The view is still behind `remote.session_view`, which is off by default.

[G34](G34-session-options.md) gave the store `sessionOptions` and `setOption`; [G13](G13-composer.md) left an empty
`chip` slot in the bar. This milestone fills the slot: a chip that names the model in force and opens a sheet for the
running session's model, effort and plan mode. It imports `src/core/index.ts` and nothing else from the core, and
changes nothing in `src/core/**` or `src/swe/remote/`.

| File (under `app/web-session/src/composer/settings/`) | What it holds |
|---|---|
| `SettingsChip.tsx` | the chip in the bar's slot, and the state that opens and closes the sheet |
| `SettingsSheet.tsx` | the dialog (header, sections, search field), its keys, its settle rule |
| `ChoiceList.tsx` | an agent's list of values as a listbox of rows (arrow keys move over the buttons only), with each row's pending state and error, once per value |
| `Notes.tsx` | what sits under a row: where its change is, or why it did not take |
| `choices.ts` | reading an agent's list as untrusted text: the caps, the search, the chip's name |
| `pick.ts` | `pickOption`, the one place the sheet changes an option |
| `words.ts` | the mid-turn wording |
| `settings.css` | where the sheet sits, and how it arrives |
| `scenes.ts` | the screens page's `settings-*` scenes (dev only) |
| `settings.test.tsx` | the tests |

Edits outside that folder, each the smallest that does the job:

| File | Edit |
|---|---|
| `src/composer/Composer.tsx` | the `chip` prop defaults to `<SettingsChip>` in a `Guard` that tries again when the options change; `chip={null}` leaves the slot empty; the slot no longer wraps what it is given (the chip draws its own `data-slot="model-chip"`, and nothing is drawn when there is no chip) |
| `src/ui/Icon.tsx` | three icons: `sliders` (the chip), `search` (the search field), `clock` (the mid-turn note) |
| `src/swe/webapp/static/tokens.css`, `src/index.css` | one token, `--scrim` (light `rgba(0,0,0,.32)`, dark `rgba(0,0,0,.56)`), named `bg-scrim` for Tailwind. Not in `Theme.swift` yet |
| `src/composer/Guard.tsx` | an optional `fallback` node that stands in for a part that failed (the bar has no room for a sentence) |
| `src/composer/busy.ts` | new: `replyRunning`, the bar's rule for "a reply is being written" (a turn is open, or the phase is running or waiting), which `Composer.tsx` and the chip now both read |
| `src/composer/scenes.ts` | the screens' `SceneContext.transport` gains `on(match, handler)`, a type only |
| `src/session/screens/main.tsx`, `shoot.mjs` | the scripted transport answers the routes a scene registers (the hub's `/v1/status` feature list, a held or refused command), and the `settings-*` scenes are listed |

## What the chip does

Drawn between the box and the buttons. Its name is the model in force as the agent lists it (`label ?? id`, cut at 24
characters with an ellipsis), else the value as the agent spelled it, with a chevron. Below 40 rem the icon is joined by a
short name (the label's first two words, cut at 14 characters with an ellipsis: "Claude Sonnet"), but only while no reply
runs: with a reply running (`replyRunning`, the bar's own rule: a turn open, or the phase running or waiting) Stop and Queue need the room and the chip is the icon alone, so the bar's controls
(attach, box, Stop, Queue or Send) never move or wrap. The accessible name and tooltip are the full name either way
("Session settings: Claude Sonnet 5.5"). A session with plan mode and no model gets the icon and no name.

*Absent* (nothing drawn, not a disabled chip) when the hub has not said what the session offers, or when none of model,
effort and plan mode is offered with a reason other than `not_allowed` (the caps do not let the page change it). A session that
offers only the permission mode, which the page never changes, has no chip. A session whose options cannot change *now*
(offline, catching up) keeps its chip: the sheet opens and says why every row is off.

*While a change is out* (any of the three has `pending`) a spinner replaces the icon, and `aria-busy` and the accessible
name say "Changing". The name on the chip is still the value the hub confirmed: the chip never shows a pending value.

*Keys.* Enter and Space open it (a button). A repeat of a held key is cancelled, so a held Enter does not open and shut the
sheet. `aria-haspopup="dialog"` and `aria-expanded` say what it does. When the sheet closes, by any route, the focus goes back
to the chip.

## What the sheet does

**Where.** It is drawn in the view's host (the composer's parent element, through a portal), not in the bar: the bar is a
`backdrop-filter` surface, which would make a fixed child position against the bar. In the host it covers the timeline and
rides above the bar. Below 40 rem (a phone) it is a bottom sheet the width of the view, above the home indicator or the
keyboard (`--safe-bottom`, `--keyboard-inset`), over a `--scrim` backdrop. From 40 rem it is a 26 rem panel standing just
above the bar (`--sv-composer-h`), right-aligned with the bar's width, over a transparent backdrop that still takes the
press that closes it. Both are in the glass of G13 (`sv-glass`: solid without `backdrop-filter` and under reduced
transparency), with the radius `--glass-radius`; it arrives with a 220 ms rise that runs only under
`prefers-reduced-motion: no-preference`.

**Shape**, from Kai's reference ("Thread settings" of t3code, `2-t3code-thread-settings-model-picker.webp`). The title
"Session settings" and one round filled control at the top right, **Done** (a check). t3code draws a close control as well;
here it would do what Done does, because a pick already sends at once and nothing waits to be confirmed, so it is left out
(the check only closes). The sheet also closes with Escape, with a press on the scrim, and, on a phone, with a swipe down on
the header (60 px or more, mostly vertical, started after the sheet could be used; a small grip on the header says so).
None of these sends or cancels anything. The list is a card with
rows, grouped under the session's agent (`row.harness`, as it arrived, shown with the first letter capitalised by style
only), a name and a line under each row, a check at the right of the value in force, a Default badge, and a search pill at
the bottom. Closing, by any route, sends nothing and cancels nothing (a change in flight goes on, and the chip keeps its mark). The
filter button beside t3code's search field is not drawn (it would do nothing), nor the star, nor collapsible groups (one agent,
one group).

Sizes are estimates from the screenshot (924 px wide, about 2.35 px to the point): rows about 44 pt high, a 40 px round
header button (the reference's are about 44 pt), a 44 px search pill (the reference's about 48 pt). They are not t3code's measured values.

**What each row of G34's table is, and where it comes from**

| The sheet shows | From | Where |
|---|---|---|
| a list of models with a check on the one in force | `model.choices`, the check where `id === model.value` | `ChoiceList`; the check is `aria-selected` |
| the value alone, and that the list was not available | `choices` null (or a list with no entry that is one) | "The list of models was not available, so the model cannot be changed from here." |
| a value not in the list | `value` not among the ids | its own row at the top, "In force now, and not in the agent's list of models." |
| a name and a line under each model | `label ?? id`, `description` | cut at 120 and 240 characters |
| a Default badge | the entry whose id is `default` | `data-default-badge`; no other id gets one |
| a search field | filters on the page by id and label, any case, in the agent's order | "Find a model"; drawn only when there is a list |
| effort | `effort`, as rows when it is listed, else its value alone with "This agent does not list its effort levels, so it is changed where the session runs." | under "Effort" |
| plan mode | `plan_mode` as a switch (`role="switch"`, `aria-checked` is the hub's value) | "Plan mode" |
| a spinner on the row being changed | `pending.value`; with a second pick behind it, the value this sheet sent that is still out as well (the selector names only the last value asked for) | the row's right edge, "Changing the model. Waiting for the hub to confirm." on the one out, "Next: ..." on the one behind; the check stays on the confirmed value |
| "next" and the reason it waits | `pending.commandId` null, and `pending.waiting` | "Next: sent once the change before it is done. Waiting: <reason>" |
| the permission mode | `permission_mode.value`, `message` | read-only text, no control; "Change the permission mode where the session runs." |
| an error under the row | `error.message` | an `ErrorNote` (own backing, full ink: no danger-coloured text on the glass), "Not changed: <the hub's words>" |
| disabled rows and why | `canChange`, `message` | `aria-disabled` on every row of that option (still focusable, a press ignored), the message once above them |
| what a change does mid-turn | `turnOpen`, `midTurn`, `changedThisTurn`, `fromNextMessage` | below |
| the agent's own spelling | `reported` | "The agent calls it claude-sonnet-5-5." |

*Mid-turn wording* (a note under the section's rows while a turn is open, and only under rows that can be changed: none under a list the agent did not send, or an option the caps do not allow, in the line style of a row's pending note with a small
clock, so it reads as what happens if the option is changed now; `words.ts`): `fromNextMessage` "From your next
message."; else `reply_finishes` with `changedThisTurn` "After the current reply."; else by `midTurn`: `next_turn` "Applies to
the next turn.", `reply_finishes` "The current reply finishes first.", `unverified` "Sent now; its effect on the current reply
is not known." These are the table's phrases with a capital and a full stop. With no turn open there is no such line.

**The phone's bottom edge.** The sheet, its search field included, is lifted by `max(--safe-bottom, --keyboard-inset)`, as the bar is,
so the field and the filtered list stay above the home indicator and above the on-screen keyboard when the iPhone embed sets the
variable (scenes `settings-safe-area`, `settings-keyboard`).

**Keys.** Focus moves to the dialog when it opens (not into the search field, whose focus would raise a phone's keyboard).
Arrow Down from the dialog or the search field goes to the list, onto the value in force (else onto the row the Tab stop is on); Up, Down, Home and End move through
the rows (a listbox with roving `tabindex`: one Tab stop); Enter and Space choose; Escape closes; Tab goes round inside the
sheet (`aria-modal`). A name for a screen reader on every control; the lists are `role="listbox"` with `aria-selected`, the
switch is `role="switch"`.

## Safety

One pick sends once, and the sheet never shows a value the hub has not confirmed as current. Each guard has a test that
fails without it (Verification).

| Case | Guard |
|---|---|
| Double tap, two presses in one task, a re-render between | `pickOption` reads the store at the press (`sessionOptions`, fresh), never what was drawn: a value already `pending` sends nothing (`pending`) |
| The value already in force | nothing is in flight and `value === picked`: nothing is sent (`same`) |
| A pick while one is out | the store's `next` rule (G34): the latest value goes when the first settles; the row shows "Next: ...". Picking the value in force while another is in flight is handed to the store too, since that is how a person goes back |
| A press that began before the sheet could be used (the finger that opened it, a second tap), a key still down from the chip | `usePresses` (G13's `press.ts`): a click counts only if its pointer went down on that row after `settleMs` (500 ms, the composer's default); a key that went down before, and a held key's repeat, never count. The same for the plan switch and the scrim |
| A pick as the sheet closes | `close()` sets a ref before it asks to close, and the pick checks it: whatever arrives in the same turn picks nothing |
| A swipe down | counts only if it began after the sheet could be used and not while it closes, went down 60 px or more, and went more down than across (`SWIPE_PX`) |
| A held key on the chip | the repeat's default is prevented |
| Focus behind the sheet | the sheet is modal: a `focusin` outside it (the box takes the focus back when a message finishes saving) is brought back into the dialog, and the listener ends when the sheet closes |
| A value the hub has not confirmed | the check, the chip, the switch and the in-force row come from `value` only; `pending.value` is drawn as a spinner and a line, never as the answer |
| `permission_mode` | `ChangeName` leaves it out of `pickOption`'s type, no control draws it, and the store refuses it as well (`display_only`); a test presses every control of the sheet and finds no post that names it |
| Closing | nothing sends or cancels on close, done or Escape |

Plan mode's switch sends `!value` of what the hub says now. Pressing it twice before the hub answers asks for the same
value twice and sends once; after the hub answers, a press turns it back.

## An agent's list is untrusted text

Model ids, labels and descriptions come from the agent or its provider. They are drawn as text nodes (no `dangerouslySetInnerHTML`, no markup read,
no links), every letter that is shown is the letter that arrived, and these caps hold (`choices.ts`):

| Cap | Value | Then |
|---|---|---|
| entries read from the agent's list | 2,000 (`CHOICES_READ`) | the sheet says "The agent listed N; only the first 2,000 can be searched." |
| rows drawn at once | 100 (`ROWS_SHOWN`), the value in force first when it is past them | "Showing 100 of N. Type to narrow the list." |
| a name | 120 characters | cut, with an ellipsis |
| a description | 240 characters, two lines | cut, with an ellipsis, `line-clamp-2` |
| the chip's name | 24 characters | cut, with an ellipsis |
| what the search reads of an entry | the first 400 characters of the id and of the label | |
| an id in a tooltip | 400 characters | |

An entry with no string id (a number, null, a string, an object with no id) is left out, and an id listed twice is one entry (the first). The id is kept whole and is what
is sent; no DOM attribute holds more than 80 characters of it (`data-id`; `data-choice` is the row's index). A reason from the hub under a row
(a refusal) shows its first 600 characters, with an ellipsis. A hub value that is not the kind of thing it should be (a number for the
model) is read as not named yet: the chip stays, with no name. The list scrolls inside the sheet, which is held to the height of the view. A list of 5,000 draws about 100 rows
(test: `a list from an agent`). The sheet's body is in a `Guard` that tries again when the options change, so a part that
cannot be drawn costs the body, not the header and its Done control; the chip's `Guard` in the bar (a hidden marker, not a sentence) does the same for the chip.

## Left out

| Left out | Why | What it would need |
|---|---|---|
| Stars (favourites) | swe stores no favourite models, and a star that does nothing is not drawn | a per-user list keyed by harness, in config or the hub's store, with a route to read and change it; the sheet would sort starred models first (G34 "Favourites"). `recent_models` could stand in for "recent" |
| A per-agent default model (t3code's badge for it) | swe has no such setting; only the id `default`, which Claude lists, gets the badge | a config key such as `remote.default_models.<harness>` read by the launch routes (G34 "A per-agent default"); it is a launch setting, so it would change no running session |
| Models of other agents | switching agent is a new session | |
| Effort lists | G34 keeps no efforts (only ids and names are committed from a provider's answer): the effort shows its value, and rows only when an adapter ever lists them | the adapters keeping Codex's `supportedReasoningEfforts` and opencode's `variants` |
| The permission mode as a control | the page never changes it (G34 Limits); G14 owns whether to allow it | |
| A filter button beside the search field, a drag handle on the sheet | they would do nothing here | |
| The steer control's label | already G13's, from `caps.steer_effect` | |

## Limits

1. **Sizes are estimates.** t3code's source is not on this machine; the proportions come from Kai's screenshot.
2. **The search covers what was read.** The first 2,000 entries of the agent's list. A list longer than that is never fully reachable, and the sheet says so.
3. **The list shows no efforts for a model.** Effort is per session here, as G34 has it.
4. **Plan mode off is the adapter's.** What "off" returns to (the mode from before plan, or the fallback G34 gives per adapter) is the keeper's; the sheet only sends `false`.
5. **A change the hub took and never settled** ends unconfirmed after two minutes (G34), and the row then shows "Not changed: The hub took this change but its result was not seen."
6. **jsdom, not a browser.** The tests run in jsdom; the screenshots and the end-to-end run are in real Chrome (a mouse and Escape; a phone-sized view with touch emulation), not a real finger, a real keyboard on a phone or a screen reader.
7. **The sheet sits over the view's host.** A host that clips its children, or a shell that draws the view in a frame shorter than the sheet, would clip it; the sheet's own height limit is the host's.
8. **Closing does not wait for a change.** The sheet closes at once; a change in flight goes on and the chip's spinner says so.

## Screens

`pnpm exec vite --config src/session/screens/vite.config.ts`, then `node src/session/screens/shoot.mjs <dir> settings-chip ...`. Scenes:
`settings-chip`, `-chip-long`, `-chip-busy` (a reply running: Stop and Queue beside it), `-chip-pending`, `-sheet`, `-pending`,
`-pending-next`, `-many` (40 models), `-safe-area` (a 34 px home indicator), `-keyboard` (a 336 px keyboard, a search typed), `-many-search`, `-no-list`, `-effort-plan`, `-effort-choices`, `-disabled`, `-offline`,
`-error`, `-mid-turn`, `-mid-turn-changed`, `-hostile` (5,000 entries), `-hostile-search`; each at 1280x800 and a 390x844 phone, light and dark.
The scenes answer `/v1/status` with a feature list that has `session_options`, and a held or refused command route, so the store behaves as against a G34 hub.

## Dependencies

None added.
