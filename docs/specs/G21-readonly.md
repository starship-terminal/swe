# G21: read-only view, Continue in SWE, device captions

Status: every row of the tables is one test (`app/web-session/src/readonly/*.test.tsx`, `multidevice/*.test.tsx`). Depends on G13. Owns `app/web-session/src/readonly/**` and `src/multidevice/**`.

The session view draws every session the hub lists. A session SWE cannot drive gets a bar in place of the composer that says why, and, where the hub can resume it, a "Continue in SWE" button. A session several devices work on says which device answered an approval or sent a message.

## What the hub already does

| Need | The hub today | Consequence here |
|---|---|---|
| Continue in SWE | `POST /v1/sessions/{key}/control {op: "attach"}` (`hub.py::_attach`, `_continue_in_swe`). A local session answers `200 {ok, note}` once the keeper is starting, or a refusal: `409 not_idle` (mid-turn, or the transcript moved in the last 5 s), `409 session_in_use` (see "What Continue checks"), `422 not_attachable` (no id to resume it by), `422 bad_command`. A session on another machine answers `202 {ok, queued}` and the satellite runs its own attach later | the view posts that route, with `keeper_only: true` |
| Which path a continue takes | `can_drive(harness)` false sends `auto` to the old attach (`supervise.attach`: a tmux or ACP pane, and SIGTERM to the terminal's own `<harness> --resume <id>`). Nothing in the row said so | **new, this PR:** `row.continue_via` is `"keeper"` or `"attach"` (from the same `can_drive`), `row.continue_reason` is why not (the adapter's own words); the body flag `keeper_only: true` makes the hub refuse with `422 keeper_only` and that reason instead of falling to the old path. The old chat's attach is unchanged (G22 owns it) |
| The result of a satellite's attach | the satellite's `command.result` reaches the stream with an empty `command_id` (`_local_result`), which the reducer ignores | the view cannot see a satellite's refusal; it shows what it knows (see "Another machine") |
| The row after a continue | `catalog.patch` sets `ownership: attached`, `mode: keeper`, `control: full`; `_emit_ownership` makes the stream send a `session.row` frame and a state frame | the view becomes live when the row says so; no reload, and the journal (so the earlier timeline) is the same one |
| Why a harness cannot be driven | `row.control = "read_only"` with `row.control_reason` for a session SWE let go of; and now `row.continue_reason` for an observed row whose harness has no keeper (`adapter_for(...).reason`, or that session control is off here) | the bar shows each as it arrived; the second as a line under the sentence, with no button |
| Which device did it | `approval.resolved.data.by`, `message.completed.data.by` (user), `turn.started.data.by`, `queue[].by` are the device id (`runtime.send/respond` take the caller's `device_id`); an approval answered with a notification's button has `by: "ntfy-action"`. The name is not in the event: `GET /v1/devices` lists `devices[]` (`id`, `display_name`, `name`, `revoked`, `this_device`) and the owner's `signins[]` (`id` `tailnet:<node>`, `node_name`, `revoked`, `this_device`) | names come from that list, which the hub sends. No new field is needed |
| The person's own access | a device row has a `role` of `phone` or `satellite`; no role is read-only. A revoked credential is a 401/403, which the connection state already shows (`unauthorized`) | there is no "your access does not allow sending" state; the table lists it as absent |

## What Continue checks

`_continue_in_swe` refuses, in this order, and the view shows each message as sent:

1. `422 not_attachable`: no id to resume it by. `409 not_idle`: a turn is running, or the transcript moved in the last 5 s.
2. `409 session_in_use` when `supervise._local_writer_pids` finds a process of the harness with the session id as an argument (`claude --resume <id>`), naming the pid.
3. `409 session_in_use` when `supervise.local_folder_writer_pids` finds a process of the harness whose current directory is the session's folder, **whatever its arguments**: a plain `claude` typed in a terminal has no id in its arguments, and is still writing the same transcript. The message is "A claude process running in {folder} may have this session open; close it, then continue (pid N)." (several: "3 claude processes running in {folder} may have this session open; close them, then continue (pids N, M, K)."). What counts as "a process of the harness":
   - its program's basename is one of the names `supervise.harness_process_names` reads from what is declared: harness.json's `command`, `aliases`, optional `process_names`, and the program of `capabilities.session.argv` and `capabilities.acp.argv`; then the session and ACP fallback tables the adapters already use (`cursor-agent` for `cursor`, `qwen` for `qwen-code`); then the tool name itself;
   - or, when the program is an interpreter (`node`, `bun`, `deno`, `python*`, a shell, `env` and what it runs), the basename of the first script argument is one of those names (`node /opt/homebrew/bin/claude`);
   - never a piece of the rest of the command line: `vim notes/claude` is not a harness.
   The list comes from `/proc` (Linux, so no `ps` is needed) or `ps` (macOS), read as text (an unmatched quote or a space in a path does not hide a process), and the directories from `/proc/<pid>/cwd` or `lsof -d cwd`. The hub's own process and anything under a keeper (found by `-m swe.remote.keeper` in its command line, or the discovery files) never count. **Trade-off:** a false positive (another session of the same harness open in the same folder) costs one clear refusal; a false negative puts two processes on one transcript. So when the processes cannot be listed, or a running process's folder cannot be read (`lsof` failing, an error status, a process missing from its answer), that is a refusal too ("SWE could not check ..."), not a pass. **Still missed:** a process of another user (its directory cannot be read), a harness run under a name none of the declarations above carry (add it to its harness.json entry as `process_names`), a script whose interpreter takes a flag with a value before it (`node --require x claude` reads `x` as the script), and a harness whose terminal program does not run from the session's folder.
   **Claude Code's process records narrow this check** (`supervise.claude_process_records`). Claude Code writes one file per live process at `<config dir>/sessions/<pid>.json` (`pid`, `sessionId`, `procStart` as `ps -o lstart` prints it in UTC, `entrypoint`, `name`, ...); the config dir is the session's account home, else `~/.claude`. The format is undocumented, so a record counts only when it reads as a JSON object, its `pid` is the integer in its filename, it has a `sessionId`, and its `procStart` is within one second of the live process's start time (`_START_SLACK_S`; a file left by an earlier process with the same pid does not). A folder process whose trusted record names **another** session does not block: several Claude desktop-app sessions open in one repo no longer block each other. One whose trusted record names **this** session blocks with where it is open: `entrypoint: claude-desktop` gives "This session is open in the Claude desktop app as \"{name}\". Close or archive it there, then try again.", anything else the terminal wording of step 2 with that pid. A process with no trusted record blocks as above. The message names every pid that blocks and no other: after the holder's sentence, any blocking process without a record follows ("A claude process running in {folder} may have it open too; close it as well (pid N)."), so closing what it lists is enough. The record is read only when it is a regular file of at most 64 KiB, opened without following a link or blocking (a FIFO or a link to a device is no record), and the quoted name loses control and format characters and is cut to 80 characters. Records are read for claude only, and never clear a process found by step 2.
4. A per-session lock around the check-and-adopt step (`runtime.continue_session`): two presses from two devices in the same instant start one keeper. The writer checks run once before the lock (a quick refusal) and **again inside it, right before the keeper starts**, because a press that waited can be minutes behind its first check. A press that finds the session already SWE's answers `200` without checking: its own agent is the process in the folder. The lock exists only while a press holds or waits for it.

With `keeper_only: true` the hub refuses `422 keeper_only` (the reason as the message) before any of that when the session would go the old attach way: no adapter for the harness, `remote.session_view` off, or a kept tmux pane. For a session on another machine the hub checks the row's own `continue_via`, and passes the flag to the machine's agent, which refuses the same way.

## What the view reads from the row

`readOnlyCause(row)` decides, in this order. The button is offered only when `attachable` is true **and** `continue_via` is `"keeper"` (a row from an older hub says neither, so it gets no button). On an observed row, `attachable: false` adds " SWE cannot continue this kind of session."; any other row without a keeper shows the hub's `continue_reason` as a line under the sentence. A row of `null` (not loaded yet) or without these fields is writable, as before.

| # | Row | Cause | Bar says | Continue |
|---|---|---|---|---|
| 1 | `control` is a string other than `full` | `hub` | `control_reason` exactly as arrived (the generic sentence only when the hub sent none) | offered when `attachable` is true and `continue_via` is `keeper` |
| 2 | `ownership: observed`, `remote: true` | `machine` | "Started in a terminal on {machine}." ({machine} is `machine_id`, cut and shown as text) | offered when `attachable` is true and `continue_via` is `keeper` |
| 3 | `ownership: observed`, `kept: true` or a `tmux` pane name | `tmux` | "Running in tmux, read-only here." | offered when `attachable` is true and `continue_via` is `keeper` |
| 4 | `ownership: observed`, otherwise | `terminal` | "Started in a terminal." | offered when `attachable` is true and `continue_via` is `keeper` |
| 5 | anything else (`attached`, or no `ownership`) | none | the composer | |

`ownership: attached` with a legacy `mode` (tmux, headless, serve, appserver, acp) stays writable: the old route still takes its sends. G22 turns those into observed rows with a `control_reason`.

## The press

One press is one post with one command id: `{op: "attach", mode: "auto", keeper_only: true, command_id}`. The hub ignores the id for this op; it is the view's own key for "one command per press".

| State | Shown | Button |
|---|---|---|
| `idle` | the cause's sentence | "Continue in SWE" |
| `pending` | "Continuing in SWE..." with a spinner; the sentence stays | off, aria-disabled, focus stays on it. Pressed again: nothing is sent |
| `waiting` (202 from a satellite) | "Asked {machine} to continue this session. Waiting for it to answer." | off for `WAIT_MS` (30 s), then back as `idle` with "{machine} has not answered. Nothing has changed here yet." |
| `refused` | the hub's message exactly as sent (`error.message`), and its code as small text | "Try again" (a new command id), off for the settle: a button that changes what it does settles again, so the second click of a double click posts nothing |
| `failed` (no answer, 408, 5xx: a gateway error does not say the attach failed) | "The hub did not answer. The session may or may not have been continued: check before trying again." and the message if any | "Try again", off for the settle as for `refused` |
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
| `terminal` with no keeper (`continue_via: attach`) | the sentence, the hub's `continue_reason` under it, no button | same | same | same | same |
| `tmux` | bar, Continue | same | same | same | same |
| `machine` | bar names the machine; Continue posts; 202 shows `waiting`; the row flipping ends it | same | same | same | same |
| access refused | does not exist: see above | | | | |

Pinned beyond the grid:

- A press sent while the row said `terminal` and answered after the row flipped to `attached`: the answer is dropped, nothing is drawn.
- A press answered `200` while the row has not flipped yet shows `pending` until the row says so, for at most `WAIT_MS`; then "The hub said it continued this session but the view has not seen it change. Reload the page if the box does not appear." (the stream catches up on its own; the sentence is the honest wording for a missed row frame).
- The stream's `session.snapshot` after a continue (the journal's epoch can change on a satellite) is applied by the store as for any snapshot; the timeline is the journal the hub serves, so earlier history stays when the hub keeps it. A satellite's hub copy starts over when the satellite continues a session it tailed before (G15's note); the view shows what the hub sends.
- Reduced motion: the bar has no entrance animation; the spinner and the button's colour change are `motion-safe` only.

## Device captions

`DeviceDirectory` loads `GET /v1/devices` when an event first names a device, and again when a name is missing (at most once a minute): a look-up the minute put off runs when the minute is up, and a device still missing is looked for up to 3 more times a minute apart, then given up. It reads `devices[].id/display_name/name/revoked/this_device` (the name the device was given by `/v1/devices/rename` wins over the one it paired with) and `signins[].id/node_name/revoked/this_device`, and keeps nothing else. The directory closes with its view (the put-off look-up is cleared, a read still out schedules none) and opens again for a strict-mode remount, which resumes the look-ups it had.

| Event | Caption | When shown |
|---|---|---|
| `approval.resolved` with `source: user` and a `by` | "Allowed on iPhone", "Denied on iPhone", "Always allowed on iPhone", "Chose: {label} on iPhone", "Answered: {text} on iPhone" | `by` is a device that is not this one |
| user message with a `by` | "Sent from iPhone" under the bubble | `by` is a device that is not this one |
| queued message with a `by` | the same, in the tray | the same |

| Directory state | Caption |
|---|---|
| loaded, `by` is this device | none (as today) |
| loaded, `by` is another device with a name | the name |
| loaded, `by` is not in the list, or the hub lists it as `revoked` (its name no longer says who answered) | "another device" |
| `by` is `ntfy-action` | "Allowed from a notification" (no list needed) |
| not loaded yet, or the list could not be read | none: the view does not guess whether `by` is this device |
| `by` absent (the terminal, the harness, autonomy) | none |

A name comes from the hub and is untrusted text: control, format and bidirectional characters are dropped, runs of whitespace become one space, it is cut at 40 characters with an ellipsis, and it is rendered as a text node (never markup). An empty result reads "another device". The id is never shown.

## Verification

1. `pnpm test` (one test per table row), and the Python tests for the hub edits (`tests/test_remote_hub_keeper.py::TestContinueInSwe`, `tests/test_remote_supervise.py::TestFolderWriters`). Each guard was removed once to see a test fail (the lists are in the PR); a guard that no test could catch was removed instead.
2. End to end against a real hub with a throwaway `HOME`: a terminal-started session, the bar, Continue in SWE, the view going live with the earlier timeline above it, then a second browser seeing "Allowed on {device}" after the first answers an approval.
3. Screens (`readonly-*`, `caption-*`, `composer-read-only`), 1280x800 and 390x844, light and dark.

## Limits

1. **A satellite's refusal is never shown.** The satellite agent's `command.result` for an attach carries no `command_id` (the control body's id is dropped for `attach` on the way to the agent), and the reducer ignores a result with no id. So a press on a session on another machine says "Asked {machine}..." and, if the row never changes, "{machine} has not answered. Nothing has changed here yet." The hub would need to keep the body's `command_id` in the queued `attach` command and put it on the agent's `command.result`; the view already reads a result by id.
2. **What the folder check still misses** is the list at the end of item 3 of "What Continue checks": another user's process, a harness under an undeclared name, an interpreter flag's value read as the script.
3. **The folder check is the hub's machine only.** For a session on another machine the satellite's own attach route runs the same checks there (`agent.py` calls the machine's local route); the hub cannot see that machine's processes.
4. **A device renamed or removed after an event** reads by its list entry now, not as it was then: the view keeps no history of names.
