# G21: read-only view, Continue in SWE, device captions

Status: written before the code; every row of the tables is one test (`app/web-session/src/readonly/*.test.tsx`, `multidevice/*.test.tsx`). Depends on G13. Owns `app/web-session/src/readonly/**` and `src/multidevice/**`.

The session view draws every session the hub lists. A session SWE cannot drive gets a bar in place of the composer that says why, and, where the hub can resume it, a "Continue in SWE" button. A session several devices work on says which device answered an approval or sent a message.

## What the hub already does

| Need | The hub today | Consequence here |
|---|---|---|
| Continue in SWE | `POST /v1/sessions/{key}/control {op: "attach"}` (`hub.py::_attach`, `_continue_in_swe`). A local session answers `200 {ok, note}` once the keeper is starting, or a refusal: `409 not_idle` (mid-turn, or the transcript moved a moment ago), `409 session_in_use` (a harness process in a terminal still has it open; the message names the pid), `422 not_attachable` (no id to resume it by, or the harness cannot be resumed), `422 bad_command`. A session on another machine answers `202 {ok, queued}` and the satellite runs its own attach later | no hub change; the view posts that route |
| The result of a satellite's attach | the satellite's `command.result` reaches the stream with an empty `command_id` (`_local_result`), which the reducer ignores | the view cannot see a satellite's refusal; it shows what it knows (see "Another machine") |
| The row after a continue | `catalog.patch` sets `ownership: attached`, `mode: keeper`, `control: full`; `_emit_ownership` makes the stream send a `session.row` frame and a state frame | the view becomes live when the row says so; no reload, and the journal (so the earlier timeline) is the same one |
| Why a harness cannot be driven | only `row.control = "read_only"` with `row.control_reason`, set for a session SWE let go of (`runtime._read_only`). The fallback's reason (`adapters/registry.adapter_for(...).reason`) is not in any row | the bar shows `control_reason` as it arrived. A harness with no structured protocol shows no reason of its own until the hub sends one (open question 1) |
| Which device did it | `approval.resolved.data.by`, `message.completed.data.by` (user), `turn.started.data.by`, `queue[].by` are the device id (`runtime.send/respond` take the caller's `device_id`). The name is not in the event: `GET /v1/devices` lists `devices[]` (`id`, `name`, `this_device`) and the owner's `signins[]` (`id` `tailnet:<node>`, `node_name`, `this_device`) | names come from that list, which the hub sends. No new field is needed |
| The person's own access | a device row has a `role` of `phone` or `satellite`; no role is read-only. A revoked credential is a 401/403, which the connection state already shows (`unauthorized`) | there is no "your access does not allow sending" state; the table lists it as absent |

## What the view reads from the row

`readOnlyCause(row)` decides, in this order. On an observed row, `attachable: false` adds " SWE cannot continue this kind of session." and no button; a row with no `attachable` gets no button either (an older hub). A row of `null` (not loaded yet) or without these fields is writable, as before.

| # | Row | Cause | Bar says | Continue |
|---|---|---|---|---|
| 1 | `control` is a string other than `full` | `hub` | `control_reason` exactly as arrived (the generic sentence only when the hub sent none) | offered when `attachable` is true |
| 2 | `ownership: observed`, `remote: true` | `machine` | "Started in a terminal on {machine}." ({machine} is `machine_id`, cut and shown as text) | offered when `attachable` is true |
| 3 | `ownership: observed`, `kept: true` or a `tmux` pane name | `tmux` | "Running in tmux, read-only here." | offered when `attachable` is true |
| 4 | `ownership: observed`, otherwise | `terminal` | "Started in a terminal." | offered when `attachable` is true |
| 6 | anything else (`attached`, or no `ownership`) | none | the composer | |

`ownership: attached` with a legacy `mode` (tmux, headless, serve, appserver, acp) stays writable: the old route still takes its sends. G22 turns those into observed rows with a `control_reason`.

## The press

One press is one post with one command id: `{op: "attach", mode: "auto", command_id}`. The hub ignores the id for this op; it is the view's own key for "one command per press".

| State | Shown | Button |
|---|---|---|
| `idle` | the cause's sentence | "Continue in SWE" |
| `pending` | "Continuing in SWE..." with a spinner; the sentence stays | off, aria-disabled, focus stays on it. Pressed again: nothing is sent |
| `waiting` (202 from a satellite) | "Asked {machine} to continue this session. Waiting for it to answer." | off for `WAIT_MS` (30 s), then back as `idle` with "{machine} has not answered. Nothing has changed here yet." |
| `refused` | the hub's message exactly as sent (`error.message`), and its code as small text | "Try again" (a new command id) |
| `failed` (no answer, 408, 5xx: a gateway error does not say the attach failed) | "The hub did not answer. The session may or may not have been continued: check before trying again." and the message if any | "Try again" |
| `unsent` (not live: connecting, reconnecting, offline, hub down, catching up) | the connection's own sentence from the store's refusal | off |
| `live` | nothing: the row says `attached`, the composer is drawn, the timeline is unchanged | |

A press is settled the way G13's presses are: the button takes the click on release only if the press began on it (`press.ts`), and `SETTLE_MS` (500 ms) after the bar first shows a new cause the button is off, so a press aimed at something else that the bar slid under does not continue a session.

## The state table

Each cell is one test. "Live" means `connection.state === "live"` and `caughtUp`.

| Cause | Idle (live) | Turn running | Reconnect | Snapshot (first load, row not yet seen) | A second device continued it first |
|---|---|---|---|---|---|
| `hub` (reason as sent) | bar with the reason; Continue posts; 200 turns live | the reason; Continue posts and the hub's `not_idle` is shown as sent; bar stays | bar stays with the last row; Continue off with the connection's sentence; back on when live | no bar; the composer's `connecting` state, then the bar when the row arrives | row flips to `attached`: the bar goes, the composer is drawn, a pending or refused press is forgotten |
| `terminal` | same | same (`status: active` changes nothing the view shows; the hub decides) | same | same | same |
| `terminal` not attachable | the sentence with "SWE cannot continue this kind of session.", no button | same, no button | same, no button | same | same |
| `tmux` | bar, Continue | same | same | same | same |
| `machine` | bar names the machine; Continue posts; 202 shows `waiting`; the row flipping ends it | same | same | same | same |
| access refused | does not exist: see above | | | | |

Pinned beyond the grid:

- A press sent while the row said `terminal` and answered after the row flipped to `attached`: the answer is dropped, nothing is drawn.
- A press answered `200` while the row has not flipped yet shows `pending` until the row says so, for at most `WAIT_MS`; then "The hub said it continued this session but the view has not seen it change. Reload the page if the box does not appear." (the stream catches up on its own; the sentence is the honest wording for a missed row frame).
- The stream's `session.snapshot` after a continue (the journal's epoch can change on a satellite) is applied by the store as for any snapshot; the timeline is the journal the hub serves, so earlier history stays when the hub keeps it. A satellite's hub copy starts over when the satellite continues a session it tailed before (G15's note); the view shows what the hub sends.
- Reduced motion: the bar has no entrance animation; the spinner and the button's colour change are `motion-safe` only.

## Device captions

`DeviceDirectory` loads `GET /v1/devices` when an event first names a device, and again when a name is missing (at most once a minute): a look-up the minute put off runs when the minute is up, and a device still missing is looked for up to 3 more times a minute apart, then given up. It reads `devices[].id/display_name/name/this_device` (the name the device was given by `/v1/devices/rename` wins over the one it paired with) and `signins[].id/node_name/this_device`, and keeps nothing else.

| Event | Caption | When shown |
|---|---|---|
| `approval.resolved` with `source: user` and a `by` | "Allowed on iPhone", "Denied on iPhone", "Always allowed on iPhone", "Chose: {label} on iPhone", "Answered: {text} on iPhone" | `by` is a device that is not this one |
| user message with a `by` | "Sent from iPhone" under the bubble | `by` is a device that is not this one |
| queued message with a `by` | the same, in the tray | the same |

| Directory state | Caption |
|---|---|
| loaded, `by` is this device | none (as today) |
| loaded, `by` is another device with a name | the name |
| loaded, `by` is not in the list (a revoked or removed device) | "another device" |
| not loaded yet, or the list could not be read | none: the view does not guess whether `by` is this device |
| `by` absent (the terminal, the harness, autonomy) | none |

A name comes from the hub and is untrusted text: control, format and bidirectional characters are dropped, runs of whitespace become one space, it is cut at 40 characters with an ellipsis, and it is rendered as a text node (never markup). An empty result reads "another device". The id is never shown.

## Verification

1. `pnpm test` (one test per table row; every guard has a test that fails when it is removed, recorded in the PR).
2. End to end against a real hub with a throwaway `HOME`: a terminal-started session, the bar, Continue in SWE, the view going live with the earlier timeline above it, then a second browser seeing "Allowed on {device}" after the first answers an approval.
3. Screens (`composer-readonly-*`, `readonly-*`, `caption-*`), 1280x800 and 390x844, light and dark.

## Open questions for the hub

1. **The reason a harness has no structured protocol.** `adapter_for(...).reason` is not in the row, so a terminal-started session of such a harness shows the generic "Started in a terminal." and its Continue press falls to the old tmux attach path (`_attach`, since `can_drive` is false). It needs `row.control = "read_only"` with `row.control_reason = <fallback reason>` for an observed row whose harness has no adapter (set where `catalog.refresh` calls `read_only_reason`), so the view shows the reason as sent and the press can be refused by name.
2. **A satellite's refusal.** The satellite's attach result carries no `command_id`, so the view shows `waiting` and never a refusal. Echoing the control body's `command_id` onto that `command.result` would let the view show it.
3. **Device name in the event.** Not needed (the list serves it); noted so nobody adds it.
