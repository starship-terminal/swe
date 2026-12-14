# G13: composer, approvals, queued tray

Status: built. Everything over the bottom of the session view
([G12](G12-timeline.md) drew the timeline and left a disabled box): a floating
glass bar with icon-only controls (attach, the message box, Send or Queue, Stop),
the menu behind the primary button (the steer item, "Stop and send" or "Send now"), the approval and question
dock, and the queued tray. The data layer is [G11](G11-client-core.md) and is
unchanged: the composer imports `src/core/index.ts` and nothing else from the
core. The view is still behind `remote.session_view`, which is off by default.

| File (under `app/web-session/src/composer/`) | What it holds |
|---|---|
| `Composer.tsx` | the floating bar and what stacks above it (notes, tray, dock); a bar with the reason in place of all of it for a read-only session |
| `Menu.tsx`, `composer.css` | the glass menu (attach, send options, a queued message's), and the rules a utility class cannot say: the glass, the keyboard inset, the timeline's end padding |
| `submit.ts` | `submitMessage`: the one place a message goes to the store, with its guards |
| `keys.ts` | `enterAction`: what Enter means (pure) |
| `draft.ts`, `useDraft.ts` | the draft kept in storage (with its age limit and sign-out clearing), and the hook that writes it |
| `press.ts` | what counts as a press of an answer that cannot be taken back (its own pointer or key start, no repeat) |
| `Menu.tsx` | the glass menu: safe first focus, no repeat, no key held from opening |
| `RequestDock.tsx`, `answer.ts` | the approval and question dock, and `answer`: a press that lands on the request shown |
| `QueueTray.tsx` | the tray: a strip that opens upward into a list; edit, remove, and send now in each item's menu |
| `steer.ts` | what steer is called and says, from `caps.steer_effect` |
| `ErrorNote.tsx` | a message that must be read: its own solid backing, full ink, a red border and arrow |
| `AnswerButton.tsx`, `Guard.tsx`, `text.ts` | the button for answers, the error boundary, the cut and clip rules for text from an agent |
| `upload.ts` | staging a file on the hub (`POST .../attachments`) |
| `scenes.ts` | the composer's scenes for the screens page (dev only) |
| `harness.tsx`, `*.test.ts(x)` | the tests |

Edits outside `src/composer/`, each the smallest that mounts the composer:

| File | Edit |
|---|---|
| `src/session/SessionView.tsx` | mounts `<Composer>` in a `Guard` where `ComposerPlaceholder` was, inside a host that also holds the timeline, so the bar floats over it; `ComposerPlaceholder.tsx` is deleted |
| `src/session/index.ts` | `COMPOSER_PLACEHOLDER` now comes from `../composer` |
| `src/session/Timeline.tsx` | a send the hub holds in `session.queue` is left out of the timeline, since the tray draws it (G11: "draw that instead of the pending bubble") |
| `src/session/model.ts` | a comment only |
| `src/ui/Icon.tsx` | eight icons: `attach`, `stop`, `edit`, `plus`, `queue`, `more`, `folder`, `photo` |
| `src/swe/webapp/static/tokens.css`, `src/index.css` | the glass tokens (below), and their names for Tailwind (`rounded-bar`, `rounded-glass`, `border-glass-border`) |
| `src/session/Timeline.tsx` (again) | the timeline's content leaves `--sv-composer-h` of padding at its end, and "Jump to latest" sits that far above the bottom (two class names: `sv-pad-end`, `sv-jump`); its resize observer watches the border box, since that padding is the composer's height and a content box does not change with it, so a taller bar keeps a reader at the end |
| `src/ui/Prose.tsx`, `src/ui/index.ts` | `InlineText`: one run of text with code spans drawn as code and every character kept (nothing else is read) |
| `src/session/Rows.tsx` | the timeline's request row draws its prompt through `InlineText`, cut with the timeline's `clip` (6000 characters, 300 lines), so a prompt shows the same in the row and in the dock |
| `src/session/WorkGroup.tsx` | a step stopped by the end of its turn has its own mark (the square), not the cancelled step's cross |
| `src/swe/webapp/static/app.js` | `pairForget` also removes the saved drafts (`swe.sv.draft.v1:*`), 13 lines |
| `src/session/screens/main.tsx`, `shoot.mjs` | the composer's scenes (`composer-*`) |
| `SessionShell.test.tsx`, `SessionView.test.tsx` | the tests that described the placeholder now describe the composer |

`src/core/**` and `src/swe/remote/` are untouched. `THIRD_PARTY_NOTICES.md` is
unchanged: **nothing is copied from t3code** (the checkout is still not
available), the dock and the tray were written for this repository.

## The bar

**Where it sits.** One floating bar pinned to the bottom of the view, over the
timeline, not a card in the page: a pill (a soft rectangle when the box grows)
of translucent glass with a hairline border, inset from the edges, above the
home indicator, and above the keyboard when `--keyboard-inset` says there is one
(`max(var(--safe-bottom), var(--keyboard-inset, 0px))` plus 0.5 rem; the iPhone
embed sets the variable, G1 section 4 and G18). The timeline scrolls under it:
the composer reports the height of everything it draws, and of the keyboard or home indicator
under it, as `--sv-composer-h` on the view's host (measured again when the stack changes size and when the
host's padding changes, which is how the keyboard arrives), the timeline's content ends with that much padding (so the last
line is never hidden, and a dock that appears moves the content, which keeps
following the end if the person was there), and "Jump to latest" sits above it.
The same bar on desktop, centred at the timeline's width (`max-w-3xl`).
Everything the composer draws is held to half of the space above the keyboard or the home
indicator (`max-h-1/2` on the stack, `max-h-3/4` while a request waits or the send menu is open; the bottom padding is
the host's, so the keyboard is not counted); the tray's list and the request's text shrink and scroll inside what is left,
and the bar never leaves the screen. Below the `sm` width the box takes the bar's whole width, with attach, the settings
chip and stop and send on a row under it (2026-12-13).

**Measurements.** t3code's source is not on this machine (the same as for G12),
so nothing was read from it. The numbers below are estimated from Kai's
reference screenshot of its iPhone app (924 px wide, which is about 2.35 px to
the point at a 393 pt screen) and are marked as estimates: the bar is about 47 pt
high and about 367 pt wide, inset about 13 pt from each side, with a plus at
the left, the box, a model chip with a chevron, a microphone and a filled round
send button at the right (about 34 pt). Here: a 24 px radius and 12 px inset
(estimated from that, set by tokens), buttons 36 px (a thumb's width, not
measured from t3code). No microphone: SWE has no voice input.

**The glass** is three tokens with a light and a dark value, added to
`src/swe/webapp/static/tokens.css` (the shared sheet, which the Mac app's
`Theme.swift` follows by name; these are not in `Theme.swift` yet), and one
rule, `.sv-glass`, in `composer.css`:

| Token | Light | Dark | Is |
|---|---|---|---|
| `--glass` | `rgba(254,254,254,.86)` | `rgba(37,37,37,.84)` | the translucent surface |
| `--glass-solid` | `#fefefe` | `#252525` | the surface without `backdrop-filter`, and under `prefers-reduced-transparency` |
| `--glass-border` | `rgba(6,6,6,.12)` | `rgba(255,255,255,.14)` | the hairline |
| `--glass-blur` | `20px` | | the blur radius (`blur(20px) saturate(1.5)`) |
| `--bar-radius` | `24px` | | a pill at one line |
| `--glass-radius` | `18px` | | the docks, the tray, the menus and the notes |

`.sv-glass` is `background: var(--glass-solid)`; inside `@supports
(backdrop-filter: blur(1px))` it is `var(--glass)` with the blur; inside
`@media (prefers-reduced-transparency: reduce)` it is solid and unblurred again.
No arbitrary value is in a class name and `lint:tokens` is clean.

**Contrast** (WCAG, computed from the token values by `G13-contrast.mjs` in the shared notes folder: the glass composited over a
backdrop, then the text over that. Not a measurement of pixels; the screenshots over a code block and over a red diff line were also read by eye):

| Over | Text | Placeholder and icons | Error message |
|---|---|---|---|
| light: plain timeline | 15.1 | 4.4 | 15.2 |
| light: a code block | 14.9 | 4.4 | 15.2 |
| light: dense text behind (35% ink) | 13.8 | 4.3 | 15.2 |
| light: a red diff line | 14.1 | 4.3 | 15.2 |
| light: worst case (70% ink) | 12.7 | 4.2 | 15.2 |
| dark: plain timeline | 12.9 | 5.3 | 12.6 |
| dark: a code block | 12.7 | 5.2 | 12.6 |
| dark: dense text behind (35% ink) | 11.0 | 4.8 | 12.6 |
| dark: a red diff line | 12.2 | 5.1 | 12.6 |
| dark: worst case (70% ink) | 9.2 | 4.3 | 12.6 |
| solid fallback, light and dark | 15.2, 12.6 | 4.4, 5.2 | 15.2, 12.6 |

How the error column got there. An error message first used `--danger-text` on the glass, which measured 4.8 at best
and 2.9 over the dark worst case (that token is 4.2 on a plain dark card by itself), and raising the glass alpha bought
under one point for a surface that stops looking like glass. So no danger- or warning-coloured text goes on the glass
now (`glass.test.ts` reads the sources and fails on one). A message the person must read (a refused send, a refused
answer, a failed save, a tray item's error) is an `ErrorNote`: its own opaque backing (the `--card` token), the text in
full ink, and the red in a border and an arrow. Ink on the card is 15.2 in light and 12.6 in dark whatever is behind
the bar, so the column holds at 4.5 and above over every backdrop tried. The same went for the dock's "Approval
needed" line (warning text measured 3.9 over the light worst case; it is ink now, with the yellow arrow), and for
Deny and Skip (ink with a red border). The red trash icon in a queued message is secondary ink, red only on hover.
Text is 9.2 or more everywhere. The placeholder and icon colour is `--text-muted`, 4.4 on the plain light card by itself,
so the glass costs it 0.2 at the most except over a worst case, where it is 4.2 to 4.3; a placeholder is not a message
the person must read, and it is left as the token has it.

**Controls**, all icon-only, each with an accessible name and a tooltip (`title`),
none with a visible word:

- left: **Attach** (plus). It opens a small glass menu over the bar with what the
  browser offers: "Choose files", and "Photo library" on a touch screen (a picker
  for `image/*`). Each file is posted to
  `/v1/sessions/<key>/attachments?name=...` as raw bytes with the same credential
  as the stream (the store has no action for it, so the box does the request,
  `upload.ts`), and the hub's `ref` goes in the message's `attachments`. A file
  shows as a chip above the box while it uploads, with the hub's reason if it
  fails (a failure never stops a message without the file). A message takes at
  most ten, counted as each file is accepted; the hub caps a file at 20 MB and takes
  image, PDF and text types only, and says so with a 422 that the chip shows.
  Send waits while an upload is open.
- middle: a plain growing `<textarea>` (to 200 px, then it scrolls), "Ask anything"
  when idle and "Queue a message" while a reply runs. Enter sends, Shift+Enter adds
  a line. On a touch screen (`pointer: coarse`) Enter adds a line and Ctrl or
  Cmd+Enter sends.
- a slot for the model chip: `ComposerProps.chip`, a `ReactNode` drawn between
  the box and the buttons. Empty in G13: nothing is drawn, not a disabled chip. [G35](G35-session-settings.md) fills it with the settings chip.
- right, idle: one filled round **Send** (arrow up).
- right, a reply running (`openTurn` is set, or the phase is `running` or
  `waiting`): **Stop** (a square on a danger-coloured circle; posts `interrupt`,
  a gated action: off, with the store's reason as its title, while the connection is
  down or has not caught up; "Stopping" in its title after a successful press, until
  the turn ends or five seconds) and the filled primary button, now **Queue**
  (a different picture: a list with a plus).

Both send through `store.send` with `mode: "queue"`, so the message is kept on the
device first (G11's outbox) and the timeline draws its bubble and its reason.

**The menu behind the primary button.** While a reply runs, holding the primary
button (450 ms), a right click, or the ArrowUp key (or Shift+F10) opens a glass
menu in the stack just above the bar, in the flow after the dock and the tray (not over the button, where on a phone a draft of several lines has its first line; not floating over the dock, which would hide the request it is about: the dock makes room and stays in view: while the menu is open what is above the bar keeps at least 5 rem, the menu scrolls inside what is left, and the stack may stand a little over its half-height limit rather than hide a waiting request, as on a phone with the keyboard up and a draft of several lines; while the menu is open the stack's height limit is three quarters of the view, not a half, so at 390 px a waiting request's answers stay whole) with two items: **Queue** ("Sent when the current reply ends.") and
the steer item, which is named and worded from `caps.steer_effect` ("Stop and send"
only when the session says its steer stops the reply, "Send next" for the two that wait, "Send now" when the field is absent; see
"What steer does, per agent"; for `next_turn` it is not offered at all, and with it the menu: a steer that lands when the reply ends is Queue again). The
menu opens on Queue, never on the steer item. That is a rule of `Menu` itself: an item is `safe` (may take the first
focus) only if choosing it sends nothing, stops nothing, steers nothing and removes nothing in a way that cannot be undone
(Queue and the file choices are; the steer item and the tray's steer menu are not), and a menu with no safe
item opens with the focus on the menu itself, so a key still down from opening it chooses nothing. A repeat of any key
chooses nothing, and neither does a key's click while the Enter or Space that was down when the menu opened is still down
(the page tracks which keys are down; a pointer's click is not held back). The arrow keys move, Escape (from wherever the focus is: a touch release can leave it on the button) or Tab closes it, and so does a press elsewhere, once its click has happened (not at the pointer going down: the menu is in the flow, so closing it then would move what is under the finger, and the press would land on nothing; the tail of the hold that opened it began before the menu and closes nothing)
and the focus goes back to the button. The steer item is disabled, with the
reason in the menu and beside the bar, when `caps.steer` is not true ("This agent
cannot be steered."), which is also the case of an ACP agent. With no steer and a message typed, the line beside the bar
says what is true: "This agent cannot send a message ahead of the queue. A message sent now waits and goes when the reply ends." If the turn ended
between the menu opening and the item being chosen, the message goes as a plain
send: the hub refuses a steer with no turn open (`idle`, G16), and "send now" is
what the person asked for. The press that opened the menu never also sends,
in whatever order the browser delivers the events of its release: the button is a small state machine
(`primary.ts`, one test per cell in `primary.test.ts`), and `sv-press` also stops the iOS callout and text selection.

*The press machine.* States: **idle** (nothing held); **pressed** (a pointer is down, the hold timer runs, no menu);
**held** (a hold opened the menu, the pointer is still down); **released** (a hold opened the menu and the pointer is up or
gone: its click, if one comes, is not a press). Inputs: pointerdown, pointerup, pointerleave, pointercancel, the hold timer,
click (with its `detail`), contextmenu, a key, blur.

| State | pointerdown | hold timer | pointerup | pointerleave / cancel | click, `detail` > 0 (a pointer) | click, `detail` 0 (key, assistive) | contextmenu | key | blur |
|---|---|---|---|---|---|---|---|---|---|
| idle | pressed (start hold) | none | none | none | **send** | **send** | open menu | none | none |
| pressed | pressed (restart) | **held**, open menu | idle (stop hold); its click sends | idle (stop hold) | **send** | **send** | held, open menu | none | idle (stop hold) |
| held | pressed | none | **released** | **released** | swallow, idle | **send**, idle | open menu | none | none (the menu takes the focus) |
| released | pressed (a new press ends it) | none | none | none | swallow, idle | **send**, idle | open menu | idle (a new press) | none |

The rule that falls out: once a hold has opened the menu, a click that comes from a pointer and not from a new pointerdown
sends nothing, and nothing sends until a new press begins. An assistive technology's bare click (`detail` 0) is always a
press of its own: it does not hold. The orders a browser sends, and what the tests record for each:

| Device | Order of the hold's release | Result |
|---|---|---|
| mouse | pointerdown, (menu), pointerup, click | nothing sent |
| touch (Chrome, recorded) | pointerdown, (menu), pointerup, pointerout, pointerleave, click | nothing sent |
| touch, click first | pointerdown, (menu), pointerup, click, pointerleave | nothing sent |
| pen | as mouse or as touch | nothing sent |
| released off the button | pointerdown, (menu), pointerleave, (pointerup elsewhere), no click | nothing sent; the next press sends |
| cancelled | pointerdown, (menu), pointercancel | nothing sent |
| control click | pointerdown, contextmenu, pointerup, click | menu open, nothing sent |
| right click | pointerdown (button 2), contextmenu, pointerup | menu open, nothing sent |
| keyboard | ArrowUp or Shift+F10 opens the menu with no pointer; Enter or Space on the button is a click with `detail` 0 | sends |
| assistive | a bare click | sends |

A short press, with no menu, sends once. A hold that outlasts the reply (the button turns from Queue to Send during the press) opens no menu: the timer looks again when it runs, and the release is a plain press that sends.
There is no menu while idle.

## Message safety

One press sends once. Each guard below is tested, and each test was run against
a copy of the code with that guard removed and fails there (see Verification).

| Case | Guard |
|---|---|
| Double click, or two presses in one task | `Composer.submit` takes a ref (set before the first `await`) and returns while it is held; the button's `disabled` waits for the next render and would not stop it |
| A hold that opens the menu, then its release | the press machine above: the pointer's click that follows is swallowed whatever the order of the release's events; a right click and the key open the menu without a press at all |
| A key that opened a menu, held or pressed twice | `Menu` ignores key repeats, ignores the click a key makes while the key that was down at opening is still down, and never starts the focus on an item that is not `safe`; see "The menu behind the primary button" |
| A second press by any other route (a held key, a form `requestSubmit`, a re-render's replay, a second composer on the same store) | `submitMessage` keeps a `WeakSet` of stores with a send in flight and answers `busy` ("Still sending your last message.") without touching the store |
| Enter held down | `enterAction` returns `swallow` for `repeat`: the first Enter sent, the rest neither send nor type blank lines into the next draft |
| IME composition | Enter does nothing while `isComposing`, while `keyCode` is 229 (Safari fires `compositionend` before the key press that ended the composition), or while `compositionstart` has no `compositionend` yet |
| Send while the outbox is `loading` | the button is disabled with "Loading the sends kept on this device.", and `submitMessage` refuses with `loading` for any other route: sending then would draw beside entries that may be about to change, and in a browser whose IndexedDB never answers (G11 Limit 4) `send()` would never settle |
| A message over 200,000 characters | disabled with the reason; `submitMessage` refuses too. The text is never cut |
| Refused or thrown | the draft is cleared only when `store.send` answers `ok`. A refusal (read-only, gone, outdated) or an exception keeps the text in the box and in storage, and says why in an alert |
| While the message is being saved | the box is read-only (not disabled, so focus stays) with the draft in it, and the Send button is off |

**The draft.** It is kept in `localStorage`, one key per session
(`swe.sv.draft.v1:<session key>`), with the staged file refs. Why there: it is
read synchronously when the box first draws, so it does not flash empty and fill
later (IndexedDB answers after the first draw); it is small; and it is text the
person has *not* sent, which is a different thing from the outbox's IndexedDB
store of messages they have (G11). It is written 250 ms after typing stops, at
once on `pagehide`, when the page is hidden and when the box unmounts, so a
reload loses at most the last keystrokes. It is removed only after the outbox has
the message (`useDraft.clear`, which writes storage itself rather than trust the
timer: a copy older than the box must not come back). A browser that refuses
storage, or a draft over 200,000 characters, keeps the draft in memory for the
life of the page and the box says "This draft cannot be kept on this device, so it
will not survive a reload." A reconnect never touches it: the box is not
unmounted by the connection.

*What is stored, and for how long.* Per session: the text, the staged file refs (name, size, ref: not the bytes) and
the time it was last edited, nothing else. It is removed when its send is accepted (above), when the box empties, and
when the credential is forgotten: the web app's `pairForget` (`app.js`) removes every `swe.sv.draft.v1:` key with the
saved pairing, and a `storage` event for the pairing's key being removed, or `localStorage.clear()`, in another tab
does the same (`dropDraftsOnSignOut`, which clears only when no credential remains once the events settle: banking a new credential also removes the legacy key, and a re-pair keeps what is typed); a box that is showing a draft at that moment forgets its text and its pending save, so
nothing is written back (`onDraftsCleared`). A draft last edited more than 14 days ago is dropped when it is read, also the copy a page holds in memory (it is
timed too), and by a sweep when the box opens (`sweepDrafts`). A draft with no time on it is treated as expired. The files in it are timed too: the hub deletes staged files after seven days (`attachments.MAX_AGE_S`, and at session end), so a restored draft offers a file only if it was staged within six days (`FILE_MAX_AGE_MS`); an older one, or one with no time on it, is left out, its name is said in a note ("The hub no longer keeps 1 attachment from this draft (old.log), so it was left out. Your text is kept. Attach it again.", dismissable), and a send of a draft whose file has aged out while the page was open is not made: the file is taken out, the text kept, and the same note shown.

**Offline and storage down.** The box stays usable offline: a message is accepted,
kept, and its bubble says "Waiting: you are offline. It will be sent when you are
back." (`describeSends`, unchanged). The banner under the header already says it
for every state after the session has loaded, so the composer repeats it only
before that (the `connecting` state). Gated actions (an answer, Stop, the tray)
are off with `store.refusal()`'s message. When the outbox's storage does not
survive a reload the box shows the outbox's own note ("IndexedDB failed (...).
Sends saved before are not sent until it answers again, and new ones are kept in
memory and will not survive a reload until then"), and a stuck send shows "Not
sent yet: this device's storage did not answer, and sending now could send it
twice. Trying again." in the timeline, as in G12.

**Read-only.** A session whose row says `control` is not `full` shows a bar with
`readOnlyReason(row)` in place of the box, the dock and the tray. "Continue in
SWE" is G21's.

## The dock

The oldest open request in `session.pending` is docked above the box; others wait
behind it ("2 more waiting"). An approval shows its prompt, its answers from
`options` (or Allow and Deny when it has none), and the tool call it asks about
(found by `call_id`) under a "Details" disclosure. An `input.requested` of kind
`choice` shows its options. Nothing in the dock takes focus: a key the person is
typing never lands on an answer, and the destructive answer (Deny, Skip) is never
the one focus would start on.

**An approval answers exactly the request shown.** A request is named to the hub
by its id alone, and an agent that restarts counts its ids again (G11: the fake
agent reuses `perm-1`). Each press carries the request's `seq`; `answer()` looks
the id up again at press time, takes the latest open request with that id, and
refuses with "That request changed while you were looking. Nothing was sent: read
the new one." (or "no longer open") unless its `seq` is the one shown. Check and
post run in one synchronous step. Every request that
newly becomes the shown one, the first or one that replaces another, keeps its answers off for `SETTLE_MS` (500 ms, one
named constant, the composer's default `settleMs`), shown as a state: the buttons are dimmed and the line under them
says "A new request just appeared. Read it before you answer." A dock appears over the page and pushes it up, so a press
aimed at the tray strip or a line of the timeline can arrive under it; in real Chrome one 60 ms later posted a deny
(G13 review, scenario D). A request already open when the page loads is treated the same. A press also has to be its own
(`press.ts`): a click from a pointer counts only if that pointer went down on that button after it could be pressed; a
click with no pointer (a key's, or a screen reader's or voice control's bare activation) counts unless it comes from a
key that went down on the button while it could not be pressed and is held, or was let go, after the wait (a Space's click
follows its key's release in the same turn); a key repeat is never a press. The in-flight set in `answer` takes one answer at a time per request (the dock keeps no
ref of its own: a second press that gets that far is refused as "busy" and shows nothing), and after the first the
answers stay off until the request ends.

**One request, at most one decision.** This is the invariant of the dock, kept in `answer.ts` over a record (`posted.ts`) per request and `seq` that outlives the
dock, the page and the tab, so a dock drawn again for the same request knows, after a reload too: for one request this view posts at most one decision value, and once an
answer is posted the answers do not come back for a different choice. The reason is the hub: each answer is its own command, and for a
machine that is asleep (`HELD_OPS` includes `respond`) two answers are both held and delivered in order when it wakes, so the first
wins and a second, different one would be a lie the person cannot undo. After a press the dock says what was sent and what it waits
for, from the hub's receipt: "You answered: Allow. The hub took it. Waiting for the agent." (`accepted`), "...The hub queued it..."
(`queued`), "You answered: Allow. Your answer waits for that machine to wake." (`held`); if the request is still open after `confirmMs`
it adds "Still waiting: the request has not ended", and nothing else. Only a definite refusal (a 4xx, the connection gate) brings the
answers back, with the hub's reason, because nothing was posted. When the outcome is not known (no HTTP answer, a timeout, a 5xx) the dock says "We could not tell whether your answer (Deny) reached the hub." and offers exactly one action, **Send the same answer again**, which posts the same decision (a duplicate is harmless: the second fails on a request that is already closed); the other answers stay off and the answer itself refuses any
other decision (`reason: "decided"`). "Always allow" and "Always deny" follow the same rule. The request leaving the store (answered by this or another device) ends the dock as before.

**The record.** It lives where a draft does: `localStorage`, one key per session (`swe.sv.answer.v1:<session key>`), one small entry for each request, named by the journal's epoch, the request's id and its `seq` (a keeper's log that restarts changes the epoch and counts `seq` again, so a new request is never taken for an old one that was answered): the decision, the label shown, the outcome (`taken` or `unknown`), the receipt, and the time it was written. It holds nothing else (not the prompt, not a tool's input, not any text the person typed). It is written before the post leaves, as `unknown`, and becomes `taken` when the hub answers 2xx; a definite refusal removes it. So a page that goes while the post is on its way finds the answer already in doubt and offers only the same one again. Every dock reads it when it is drawn. It is dropped when its request is no longer open in `session.pending` (checked only once the connection has caught up: before that, and while a replay fills `pending` one event at a time, the list is not complete and the entries of requests that have not arrived yet would go; checked again when it changes), when it is more than 14 days old (as a draft), and with the drafts when the device's credential is forgotten (`clearAllDrafts`; the web app's `pairForget` removes the keys). A post that was on its way when the device signed out writes nothing when it ends (a count of sign-outs is taken before the post and compared at each write), so a private option's label does not come back after sign-out. When a write to storage fails after an earlier one succeeded, the newer copy in memory is the one read, as with a draft. Two tabs agree: a `storage` event for the key makes an open dock read it again, so the second tab shows "You answered: Allow." and cannot post Deny. Storage that is off or full keeps the record in memory for as long as the page lives.

**What is sent.** An option whose id is `allow`, `always` or `deny` sends that
word; any other option sends its 1-based place in the request's full option list
(the hub reads it that way, `runtime.respond`), also when the list is cut. A
standing option (`standing: true`, G16 gap 9) is worded "Always allow" when the
hub's own label is just "Always" (any other label is the hub's, cut and not
changed), and takes a second press. The first press changes the button to "Press
again to always allow", which stays off for `SETTLE_MS` ("One moment, then press again." says so), so the second click of a
double click, which lands on the new button, grants nothing. The second press must also be a press of its own (above; a pointer that went down during the wait does not count when it is let go after it), so a press held
through the wait or a Space let go late confirms nothing, while a bare click from assistive technology, after the wait, does. The note beside it says what the second press does: "Always allow Bash?
Pressing again turns off later questions of the same kind for this session.
Cancel to go back." (the tool is named from the call the request asks about, else
"this kind of call"). Only the first allowing option is filled.

**Layout: what the agent writes scrolls, the answers do not.** The dock is a column: its heading (what it is), then the request's text
(prompt, details, the agent's own choices, "N more options") in an area of its own that scrolls past 10 rem (`max-h-40 overflow-y-auto`), and
under it the status line, the standing note and the decisions (Allow, Always allow, Deny, Skip). The decisions are never cut,
whatever the text holds, and nothing depends on a kept scroll position (WebKit on an iPhone lost one, 2026-12-13): when the stack is
short (a short view, the keyboard up, the tray open, the send menu open) the tray's list shrinks to its strip and the request's text
shrinks and scrolls, while the heading and the decisions keep their size; should even they not fit, the area above the bar and the
dock give way at their top (`justify-end`, clipped), never at their bottom. `src/session/screens/layout.mjs` (Chrome) and
`webkit.swift` (WebKit) check it at 390x600. The fixed answers are the options whose `kind` the hub gives as `allow`, `always` or `deny`, with `standing` saying that it lasts beyond this request (a standing option that is not a refusal is a lasting grant, "Always allow"; a standing refusal, ACP's `reject_always` (`kind: deny`, `standing: true`), is "Always deny", still a refusal with the refusal's border, and asks twice too: "Press again to always deny", "Pressing again refuses later requests of the same kind for this session"): the hub sets it
for every adapter whatever the agent's own ids and labels are (Claude, Codex and opencode send ids `allow`, `always`, `deny`; an ACP agent sends `o1`..`oN`
with the meaning in `kind`, `acp.py` mapping `allow_once`, `allow_always`, `reject_once`, `reject_always`). Each is drawn in our own
word ("Allow", "Always allow", "Deny") with what the agent called it under it (cut to 60 characters on the button, the whole of it, to the label cap, in its tooltip and accessible name), unless that is the same word; when two answers share a kind (Reject once, Reject always) the agent's name is the larger, plain text, since it is what tells them apart, and the small print only when it is alone; at most two
of a kind are pinned, the rest are the agent's choices; an option with a kind this view does not know, or none, is an agent choice.
So an option of kind `allow` that the agent labels "Deny" reads "Allow" with "Deny" under it, and the first allow is the filled one.
The cut at 20 applies to the agent's choices only, so no number of them hides Allow or Deny.
Every other option is the agent's own choice: a full-width dashed button, numbered ("1."), its label cut to two lines
with the whole label (to 300 characters) in its tooltip and accessible name ("Option 2: ..."), and, when any is
over 80 characters, listed in full under "Options in full". A choice labelled "Allow" or "Deny" therefore never looks
like an answer: it is in the scroll area, dashed, numbered. 

*Nothing moves under a finger.* What comes and goes in the pinned area (the status line, the standing note and its Cancel) is above the
answers, so it moves the text up and never an answer: the dock is anchored at the bottom. "Always allow" holds the width of its armed
text ("Press again to always allow") at all times, one of the two only hidden, so arming it changes neither its size nor its row. The
answers wait with `aria-disabled` and a press ignored, not the `disabled` attribute: they stay in the tab order and keep the focus
they have. Arming keeps the focus on the same button; the tray's Remove moves the focus to its confirmation (and back to the trash
on "Keep it"); a request that replaces one the person had the focus in takes it on its heading, never on an answer, and
one that appears while the focus is elsewhere takes none. The status line is one live region that is there from the first draw and
changes text in place ("A new request just appeared...", "You can answer now.", "One moment, then press again.", "Ready. Press again
to confirm.", "You answered: Allow. ..."), so the wait and the end of the wait are announced.

**A question in words cannot be answered.** `input.requested` of kind `text` has
no route that carries text (G11 "Schema gaps"). The dock says "This view cannot
send a typed answer yet. Answer it in the terminal, or skip the question." and
offers **Skip this question**, which sends `deny`. Nothing pretends to send words.

**Text from an agent** (the prompt, the tool name, the tool input, the options'
labels, a queued message) is drawn as text in a bounded number of nodes, never as
HTML. The prompt goes through `InlineText`: a run of backticks and what it encloses is drawn as code, with the
backticks kept, and nothing else is read: no bold, no italic (`rm *.log *.txt` is not italics: an approval must show
what will run), no link, no heading, no table. Every character that arrived is drawn. Only the first 2000
characters of the prompt are looked at for code spans, which caps its nodes at about 700; the rest is one text node. The other texts are plain. The prompt is cut at 6000 characters or
300 lines, whichever comes first, with "N more characters not shown."; the tool
input is JSON in one `pre` cut the same way, only once opened; the tool name at
120 characters; an option label at 300 (with an ellipsis); at most 20 options with
"N more options are not shown. Answer in the terminal."; a queued message at 2000
characters; at most 20 queued messages. The dock sits in a stack held to a share of the view, its decisions never shrink, and the request's own text scrolls in 10 rem or less, so a
long request cannot push the bar or the answers off a phone. A letter that is shown is the
letter that arrived. Nodes: a request is about 20 whatever its size, plus one
button per option (at most 20). Each dock, the tray, each queued row and the whole
composer sit in a `Guard` (an error boundary) whose message says what part failed;
a request that throws costs the dock only, and the next request draws.

## The tray

`session.queue` is the hub's list, drawn as a compact glass strip just above the
bar ("Queued: 2 messages", with a chevron that points up while closed) that
opens upward into the list. The list is not made until the strip is first opened
(a long queue costs nothing closed), has its own height (`max-h-44`, `max-h-72` while a message is being edited, which needs the room) and its own
scroll, and stays open under the person's hands while one of its messages is being
edited. Each item has icon buttons with names and tooltips: **Edit**, **Remove**
(`cancel`), and **More**, whose menu holds the steer item (`steer`, worded as
above; disabled, with its reason, when `caps.steer` is not true). Edit opens the
message in place with **Save the edit** and **Cancel the edit** (icons). All are
gated actions: off, with the store's reason, while the connection is down. One
press is one request (a ref per row). **Remove** is two presses, the same as "Always allow" and under the same
rule: the first shows "Press again to remove" (and "Keep it"), off for `SETTLE_MS`, the second counts only as a
press of its own (`press.ts`); a message is typed text and is not taken out by a double click. A save the hub refuses keeps the editor
and the person's words, with the hub's reason. A save the hub *accepts* is not a save that happened (for a session on another machine the hub says accepted before the agent has run it, and the store has no later result for a queue edit or an answer): the editor closes and the words are kept aside ("Saving your edit. Your words are kept until it shows here.") until the queue shows the new text; if the message leaves the queue first they come back in the card ("The hub took your edit, but the message left the queue before it showed: it may have gone as it was."); if nothing shows within `confirmMs` (15 s) they come back in the editor ("The hub did not show your edit in the queue..."). What counts as the edit showing is the queue having the saved text, or that text as the keeper writes it back (it hides secrets: `[REDACTED]` appears where one was, `adapters` and the keeper's `_redact_secrets`); any other change is another device's, is not taken for this edit, keeps it pending, and makes the conflict card, so nothing is saved over it unseen. When that happens, if the draft is still the saved words they are let go (also after the wait gave up: a connection that came back late); if the person has typed since, what they typed is kept and the queue's text becomes the new baseline, so reverting to the old text is a change they can save, and the person's own earlier save arriving is never called a change from another device. The hub's reply can come after the person dismissed the card (moved its words or let them go): a late reply does not bring it back. An answer is different, and follows the invariant above: it is never offered again for a different choice, because a held answer cannot be taken back. What the view sees is all it has; a later result channel for these commands is a core change, see Limits. An edit remembers the text it started from. If another device changes the message meanwhile, the editor shows the new text
under "This message was changed on another device while you were editing it", **Save** is off, and the person chooses
**Use the new text** or **Keep my words** (which then saves over it, knowingly). A message that left the queue (sent
or taken out) while its edit was open leaves the edited words in a card. It says which happened when the session knows (the
timeline shows a user message made by the same command: "This message was sent before your edit was saved, so your edit did not
change it."); otherwise it says only that it left the queue ("it is being sent, or it was taken out on another device") and says
it was sent once the timeline shows it. The words are to move into the message box or let go; they are never dropped quietly. The
tray's error boundary, and each row's, try again when the queue (or that row's text) changes. Closing a message's menu returns the
focus to its More button, as the bar's menus do. A send
that is in the queue is drawn by the tray, not also as a bubble in the timeline.

## What steer does, per agent

Claude's steer cuts the reply and kills a running tool call, an open approval is withdrawn. Codex's cuts the reply but
lets a running command finish, and an open approval holds the steer back. opencode's cuts nothing: the steer lands
when the current step ends, whether that is the reply or a command. ACP has no steer (G16 gap 6; G7). `Caps.steer` is a boolean, true for
the first three alike, and the view must not branch on a harness name (AGENTS.md: capabilities first), so the hub says
which it is: `session.caps.steer_effect`, one of `"stops_reply"`, `"after_tool"`, `"next_turn"` (added by G34; read
here as an optional field, `steer.ts`, and not in the generated types, which the hub's schema owns). The control reads
it:

| `steer_effect` | Label | Sentence |
|---|---|---|
| `"stops_reply"` (Claude, Codex) | Stop and send | Stops the reply being written and sends this message now. A command that is already running may keep going. |
| `"after_tool"` (opencode) | Send next | Sends this message when the current step ends. Nothing is stopped. |
| `"next_turn"` (no adapter sends it today) | Send next | Sends this message when the reply ends. Not offered: see below. |
| absent, or a value this view does not know | Send now | Sends this message ahead of the queue. Some agents stop the current reply to do it. |

A steer that lands when the reply ends (`next_turn`) is what Queue does, so it is not offered: the send menu does not open
(the main button queues, as before) and a queued message has no "More" button. `steerWording` keeps its words for the day an
adapter sends the value and the item means something else.

While a request (an approval or a question) is waiting, the two sentences that cannot rule it out (`stops_reply` and
absent) add: "A request waiting for your answer may be withdrawn, or may hold this message back until you answer
it." That is true of Claude (withdrawn) and of Codex (held back). The store does not stop a steer for a waiting
request, it posts it and the hub decides; `after_tool` and `next_turn` say nothing about it because nothing known
says what they do there.

The label and the sentence are the steer item's in the send menu (with its picture: a square for a stopping steer, the
queue picture otherwise), its tooltip, and the item in a queued message's menu. Only a session that says `stops_reply`
is ever told that the reply is stopped. The sends are the same whatever the words (`mode: "steer"`, `queue {op:
"steer"}`). `steer.test.tsx` has the four cases for the send menu and for the tray, an unknown value, and the reader;
the screenshots `composer-menu-send` (absent), `composer-menu-steer-stops`, `-steer-after-tool`, `-steer-next-turn` and
`composer-queued-menu` show each.

## Left out, and why

What each would need, so the next milestone can pick it up. For the model chip: the store action `setOption(name, value)` below; the current model, from a new `value` on each option of `session.caps` (or a `session.options` event) so the chip can show it; and the list of models, which the hub has only for ACP agents (kept in `AcpState.models`) and as `provider/model` strings for opencode, and not at all for Claude or Codex (their lists are the harness's own, G7 and G16): a field `models: [{id, label, default?}]` on the same event, filled by each adapter.

| Left out | Why | What it needs |
|---|---|---|
| Model and effort pickers (the chip) | the slot is `ComposerProps.chip`; `caps.options` lists the option names a session can set (`model`, `permission_mode`, ...), but the store has no action that sets one, and `src/core/**` was not this milestone's to change | a store action `setOption(name, value)` that posts `POST /v1/sessions/{key}/control {op: "set_option", name, value, command_id}` (the hub's `_KEPT_OPS` already has `set_option` with `name` and `value`); the values to offer: Claude has no list (G7), ACP agents list their own modes and models (`AcpState.modes`, `.models`) and no v2 event carries them yet, opencode models are `provider/model`, Codex `permission_mode` is `untrusted`, `on-request` or `never` (G16): a new field on `session.caps` or a `session.options` event |
| Plan toggle | the same missing action; G20 owns plan mode | `setOption("plan_mode", true|false)` through the same route, shown only when `caps.plan_mode` |
| Queue reorder | the hub has `edit`, `cancel` and `steer` on a queued message and nothing that moves one | a hub op `queue {op: "move", client_id, before}` in `hub.py`'s queue handler and the keeper's queue, then `queueAction("move", id, ...)` in the store |
| A typed answer to a question | no route carries the text | `POST .../approval {request_id, text}` reading `text` into the adapter's `Answer.text` (the field exists in `adapters/base.py` and `claude_wire.answer` uses it), and `respond(requestId, decision, text?)` in the store |
| Slash commands and `@` files | not in this milestone; the placeholder no longer promises them | G20/G21's |
| "Allowed on iPhone" captions | | G21 |
| t3code's `ComposerPendingApprovalActions` | not copied (no checkout); written from the description in G1 | |

## Limits

1. **The box is locked while a message is being saved.** If `store.send` never
   settles (G11 Limit 4, Safari's IndexedDB open that never answers) the box
   stays read-only with the draft in it. `loading` is checked first, which is
   the same wait, so the box is refused with a reason before it gets that far;
   a hang inside the first write itself is not timed out here.
2. **A reload between the outbox taking a message and the draft being cleared**
   (a window of a few microtasks) brings the draft back beside the sent
   message. The draft is cleared after, never before, so the other order cannot
   lose a message.
3. **Two tabs.** A draft is read once, when the box mounts. A tab that sent a
   message clears the stored draft, and another tab that still holds the same
   text in its box writes it back on its next keystroke.
4. **The answer names the id, not the instance.** The `seq` check closes the
   window between what was drawn and the press; it cannot close the round trip
   after the post leaves, where an agent that reuses an id between the post and
   its delivery gets the answer. The hub would need to take the `seq` too.
5. **Steer wording depends on a field the hub adds.** `steer_effect` is read when present (G34); a hub that
   does not send it gets "Send now" with the sentence that is true of every agent, which undersells a steer that does stop the reply.
6. **Attachments are not checked for the harness.** The hub stages any file of an
   allowed type; whether the harness can read it is `attachments.capability`'s
   (G8), which the view does not know.
7. **`session.row` with no `row`.** The core stores `undefined` for a `session.row`
   frame whose `data` has no `row`, which makes `readOnlyReason` and the header
   read a field of `undefined`. The composer guards its own read (`?? null`); the
   header (G12) and the core (G11) do not.
8. **Nothing sets `--keyboard-inset` yet.** The bar rides it when a shell sets it
   (the iPhone embed, G18, which also has to decide the hardware-keyboard case); in a
   plain browser it relies on the browser resizing the viewport, which `bottom: 0`
   of an absolutely placed host follows. The screens simulate the variable
   (`composer-keyboard`).
9. **jsdom, not a browser.** As in G12, the tests run in jsdom and the screenshots
   are for a person to read. Real IME input and real pointer timing were exercised
   only in the end-to-end run's Chrome (key press, click), not with an input method.
10. **Glass costs a blur.** `backdrop-filter` over a scrolling timeline repaints the bar's backdrop as the page moves; on a very old phone this is the first thing to turn off (`prefers-reduced-transparency` does). The bar and its docks are each one blurred surface, not one per item.
11. **Hold on a touch screen is a timer.** 450 ms, not a platform gesture: a finger that slides off the button cancels it (`pointerleave`), and the menu is chosen with a second tap, not by sliding to an item. iOS Safari was not tried with a real finger; the tests drive pointer events.
12. **Accepted is not applied, and the store cannot tell later.** The hub answers a queue edit or an approval answer before an agent on another machine has run it (`202`), and the core store has no later result for these commands (only sends have `command.result` through the outbox). This view keeps the person's words until it sees the edit in the queue, and, for an answer, says what it sent and what it is waiting for and never offers a different one (the first held answer wins at the hub); it cannot say *why* an accepted command failed, and cannot cancel a held answer. For more the core would need a result for `queueAction` and `respond` (the command id they already send, and the `command.result` frame the hub already writes) and a cancel for a held answer: a change for a later milestone.
13. **What this view answered is known to this browser only.** The record is in this browser's storage, so another device (or another browser profile) that shows the same open request offers its answers, and the hub applies whichever arrives first: this view cannot know of it, and the store has no cancel for a held answer. A browser that refuses storage keeps the record in memory, and a reload there forgets it, so a held answer can be followed by a different one. An entry older than 14 days is dropped even if the request is still open (a machine asleep for two weeks). The fix for all three is the hub's: the answer the hub holds for a request, in the snapshot, so any view can say it.

## Screens

`pnpm exec vite --config src/session/screens/vite.config.ts`, then
`node src/session/screens/shoot.mjs <dir> composer-empty ...`. Scenes:
`composer-empty`, `-typing`, `-multiline`, `-sending`, `-busy`, `-queued`,
`-queued-edit`, `-queued-many`, `-approval`, `-approval-confirm`, `-approval-offline`, `-input-text`, `-input-choice`,
`-offline`, `-storage-down`, `-loading`, `-no-steer`, `-read-only`,
`-attachments`, `-hostile`, `-menu-send` (steer_effect absent), `-menu-steer-stops`, `-menu-steer-after-tool`, `-menu-steer-next-turn` (no menu opens: nothing to show but the bar), `-menu-steer-approval` (the steer menu with a request open), `-menu-send-multiline` (the menu above the whole bar, over a draft of five lines), `-queued-conflict`, `-queued-remove`, `-hostile-labels`, `-approval-reloaded` (Allow was held, the page reloaded: the dock still says it), `-queued-menu`, `-error-note`, `-approval-error`, `-menu-attach`, `-over-code` and `-over-diff` (the bar over a long scrolled timeline, under a code block and under a red diff line), `-keyboard` and `-keyboard-approval` (the phone with `--keyboard-inset` at 336 px, without and with a dock); each at 1280x800 and a 390x844 phone, light and dark.
`scenes.ts` scripts each over the recorded fixtures plus a few hand-built frames,
and clears the stored draft first so one scene does not show another's.

## Dependencies

None added.

## Verification

Run on 2026-11-22, macOS 27.3, Node 22.23.1.

| Check | Result |
|---|---|
| `pnpm typecheck`, `pnpm lint:tokens`, `pnpm test` (39 files, 868 tests; the composer's are in `src/composer/*.test.ts(x)`), `pnpm build` | pass |
| The built files under `src/swe/webapp/static/session/` equal a fresh build; `tests.test_webapp_session_view` | pass |
| **Each guard, removed.** 260 one-line edits of the source, each followed by the composer's tests and `SessionView.test.tsx`: every guard in the "Message safety" table (the store's in-flight set, the box's ref, the loading and length refusals, the steer downgrade, read-only while saving, clear only on success, the draft write on unmount and in `clear`, the four IME and key rules), every dock guard (the `seq` check, the latest request with an id, the in-flight set, the settle delay, offline and sent staying off, the standing confirmation, the option, label, prompt and input cuts, the deep-input catch), every tray guard (press ref, orphans, offline, no-steer, the cap), the error boundary, the timeline's queued-bubble rule and the read-only bar | every edit makes at least one test fail. The first 46 covered the guards above; 11 more covered the inline reader (code spans only, every character kept, the read cap), the standing wording and its second press, the tool named in it, and the layout contract (the stack and tray caps, icon-only buttons); 19 more covered the bar (the hold and its swallowed click, the menu's keys, focus and disabled items, the touch-only photo item, the file slots, draft ownership and the newer-in-memory copy, a replacement after a request left, the closed tray, the timeline's end padding, the floating host, the solid fallback); 10 more covered the steer wording (the reader, each of the four cases, the tray's read) and the rule that no danger-coloured text goes on the glass. Four edits first survived (the last rounds added 5 more edits, for the keyboard-opened menu, the code-span reader and the host's resize watch, all killed) (a double press in the dock and its `answer()` guard covered each other; "latest request with an id" could not be reached through the reducer; a "busy" message hidden behind "Answer sent"; the idle right click, which the menu's own close-on-idle hid): the dock's own ref was dropped in favour of `answer()`'s set, the id case is built by hand, and the message now wins over "Answer sent", the idle test reads whether the browser's own menu was left alone, and all four then failed their edits. The strong-tier review round added 41 more edits: the dock's settle for every request, the confirm's wait and its press rules (`press.ts`), the menu's key rules (safe first focus, repeats, the key held from opening), the three pointer flags, the tray's two-press Remove, edit conflict and boundary reset, the draft's age, sweep and sign-out, the timeline row's clip, the stopped mark, the untrue steer sentence and the label's text; a later round added 11 for the hold's blur, the border-box observer, the sign-out reset, the memory copy's age, the menu's focus return and the assistive and held-key clicks. Three survived first: a `confirmReady` check that the disabled button already covers (removed), a pointer going down on a button that is off, and a cancelled pointer (the 80 ms timer also cleared it); the last two now have tests that fail without them. The second review pass added 25 more: the press machine (each state's click, leave, up and new press), the dock's pinned answers by `kind` (the cap per kind, the agent's name, the id no longer deciding), the aria-disabled waiting, the focus to the heading and the kept focus, the always-there status line and its ready text, the held width of the armed button, the re-pair check, the menu in the flow, the tray's focus to the confirmation and back, the orphan's "sent" and the removed second no-steer sentence. Two survived (an equivalent mutation and a missing assertion on `hidden`, then on the orphan's command id) and have tests that fail without them. Greptile's three threads on that pass (the pointer down during the confirm wait, a standing refusal worded Always allow, the send menu hiding a waiting request with the keyboard up) added 6 more, all caught; the pass after it (an edit or answer accepted but not shown, files the hub has deleted) added 8 more, all caught; the third review pass (one decision per request, the receipt wording, the unknown-outcome resend, the agent's name as title and tell-apart, the 3/4 stack cap, the hold's re-check) added 12 more, all caught; the record that survives a reload (`posted.ts`: the write before the post, the age, the shape, the bound, the prune and its wait for the snapshot, the storage event, sign-out, the memory fallback) added 26 more, 24 caught first and two more after tests were added, and Greptile's four findings on it (the prune during a replay, a write after sign-out, the epoch in a request's identity, the newer memory copy) added 13 more, all caught or equivalent (two are the same check in two places: a forget after sign-out cannot be reached while the first post is in flight, and the in-flight key's epoch); one more (the age check on parse) is the same check as the age check on read and changes nothing a person can see. |
| **A real hub.** `swe remote serve` on a throwaway HOME, harness.json pointing Claude's adapter at `tests/fakes/fake_claude.py` in `approval` mode, headless Chrome on the built page (`/session/index.html?key=...`) with the saved credential: the first turn's approval shows in the dock with nothing focused; a real mouse click on Allow answers it; text typed with the keyboard and sent with Enter arrives once; the second turn's approval is answered with a click. The hub's v2 messages hold the typed message once (`["list the build folder","now list it again please"]`) and both approvals as `source user, decision allow` | pass; screenshots `G13-e2e/` in the shared notes folder, script `G13-e2e_view.mjs` (run with `swe` as `PYTHONPATH=src python3 -m swe.cli`, since this was a worktree) Re-run on the review round's build: scenario D (a real mouse press on Deny right after the dock appeared answers nothing, the hub sees no approval) and scenario E (while an approval is open, a message queued with Enter, then a held and repeating Enter on the tray's More button: the menu opens with the focus on the menu, the hub's queue still holds the message), then three approvals answered and three messages arriving once each. The second pass added a real touch hold (CDP touch input on a 390 px mobile viewport, Chrome's own order recorded: pointerdown, pointerup, pointerout, pointerleave, click with `detail` 1): the menu opens, the click that ends the hold sends nothing, the draft stays, the hub's queue is unchanged, and Escape closes the menu (a touch release leaves the focus on the button). |
| Screenshots, 40 composer scenes x desktop 1280 and phone 390 x light and dark (160 files; the review round's new scenes are `-menu-steer-approval`, `-menu-send-multiline`, `-queued-conflict`, `-queued-remove`, `-hostile-labels`; the second pass adds `-acp-approval` and `-acp-many`; the third `-approval-reloaded`) | read; `G13-screens-glass/` in the shared notes folder. Findings fixed on the way: a request with many options pushed the answers off the screen (the stack above the bar now scrolls inside half the view), a long label overflowed its button, a long tool name overflowed its disclosure, a typed draft from one scene showed in the next (scenes clear it), the offline sentence was said twice (the banner and the box), "Question" was said twice in a question's header |
