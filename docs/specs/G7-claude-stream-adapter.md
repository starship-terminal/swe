# G7: Claude stream adapter, protocol recorder, recorded fixtures

Status: built (pure additions; nothing calls it yet). G8 wires it into
the keeper and the hub. The fixtures are real recordings of Claude Code
2.1.328 (14 scenarios), not hand-written.

| File | What it holds |
|---|---|
| [`src/swe/remote/adapters/claude_wire.py`](../../src/swe/remote/adapters/claude_wire.py) | the only code that knows the wire: the spawn line, encoders, `decode`, `Handshake`, `StreamState` (CLI lines to v2 events), `replay` |
| [`src/swe/remote/adapters/claude_stream.py`](../../src/swe/remote/adapters/claude_stream.py) | `ClaudeStreamAdapter` (`adapter_id = "claude_stream"`): the process, the reader threads, the locks and the bounded waits |
| [`scripts/record_protocol.py`](../../scripts/record_protocol.py) | runs the real CLI through scripted scenarios, redacts, writes a fixture and its golden events |
| [`tests/fixtures/protocols/claude_stream/2.1.328/`](../../tests/fixtures/protocols/claude_stream/2.1.328/) | one `<scenario>.jsonl` per scenario and its `<scenario>.events.json` (2.1.330 and 2.1.346 beside it hold later scenarios) |
| [`tests/fakes/fake_claude.py`](../../tests/fakes/fake_claude.py) | a stdlib fake CLI speaking the recorded protocol, for the contract suite |
| [`tests/test_remote_claude_adapter.py`](../../tests/test_remote_claude_adapter.py) | fixture replay, wire unit tests, the adapter over the fake |

The adapter registers itself (`registry.BUILTIN_MODULES`). Every
feature stays off in `SESSION_FALLBACK`; harness.json turns on the ones
listed as proven below.

## The proven spawn line

```
claude --output-format stream-json --verbose --input-format stream-json \
       --permission-prompt-tool stdio --include-partial-messages \
       --session-id=<uuid>            # new session
       --resume=<id>                  # resume (no --session-id)
       --resume=<id> --fork-session --session-id=<new uuid>   # fork
       [--model=<m>] [--effort=<e>] [--permission-mode=<mode>]
```

with `CLAUDE_CODE_EMIT_SESSION_STATE_EVENTS=1` in the environment and
`CLAUDECODE` removed from it. The base argv comes from
`capabilities.session.argv` (or the fallback); the adapter appends any
of the five protocol flags it lacks, then the per-session arguments, all
in `--flag=value` form. No `-p` is needed: stream-json input puts the
CLI in print mode.

- `--permission-prompt-tool stdio` routes every permission prompt to us
  as a `can_use_tool` control request (the Agent SDK passes it when the
  host has a `can_use_tool` callback).
- `--include-partial-messages` adds the `stream_event` lines live text
  comes from.
- `--session-id` lets `start` return the id before the first turn: the
  init message, the only other place the id appears, arrives with the
  first turn. A fork's init message carries the new id we passed.
- `CLAUDE_CODE_EMIT_SESSION_STATE_EVENTS=1` makes the CLI print
  `session_state_changed` (`running`, `requires_action`, `idle`). `idle`
  is the only reliable turn end: a steer, or a background subagent that
  wakes the session, puts two `result` lines in one running stretch.
- The fallback row's argv lacks the last two protocol flags. It was left
  as it is: the adapter supplies them, so the default is incomplete but
  not wrong.

The first stdin line is `{"type": "control_request", "request_id": R,
"request": {"subtype": "initialize", "hooks": null}}`. Its answer
carries `claude_code_version`, `current_permission_mode`, `models`,
`capabilities` and `session_state`; `start` checks `min_version`
against the version there (default floor `2.0.0`, the Agent SDK's own
`MINIMUM_CLAUDE_CODE_VERSION`).

## Mapping, wire to v2

What we write:

| SessionAdapter call | Wire line |
|---|---|
| `start` | spawn, then `control_request` `initialize` |
| `send_turn` | `{"type": "user", "message": {"role": "user", "content": "@/a.png text"}, "parent_tool_use_id": null}` (attachments as `@path` refs) |
| `steer` | the same line with `"priority": "now"`, into the open turn (see "Steer") |
| `respond` allow / always / deny | `control_response` success `{"behavior": "allow", "updatedInput": <input>}`, plus `updatedPermissions` for always (the CLI's `permission_suggestions` with every `destination` set to `session` and `setMode` ones dropped); `{"behavior": "deny", "message": <text>}` |
| `respond` to a question (AskUserQuestion) | an option or a typed answer: `{"behavior": "allow", "updatedInput": {<input>, "answers": {<question text>: <label or words>}}}`; Skip (`deny`): `{"behavior": "deny", "message": <QUESTION_SKIPPED>}`; a bare allow raises ValueError and the question stays open (see "AskUserQuestion") |
| `interrupt` | `control_request` `interrupt`; answer `{"still_queued": []}` |
| `set_option("model", m)` | `control_request` `set_model {model}` |
| `set_option("permission_mode", m)` | `control_request` `set_permission_mode {mode}`; answer `{"mode": m}`. `m` must be one of `PERMISSION_MODES` (plus `bypassPermissions` when the spawn line has `--dangerously-skip-permissions`, `--allow-dangerously-skip-permissions` or `--permission-mode=bypassPermissions`): `Caps.values` carries the set, so `check_option` refuses another before anything is sent. A mode the CLI itself declines raises `AdapterError` `refused` |
| `set_option("plan_mode", true/false)` | `set_permission_mode` `plan`, then back to the mode before it (or `default`) |
| `stop_task(id)` | `control_request` `stop_task {task_id}`; answer `{}` |
| `close` | stdin EOF through the writer thread (the CLI drops pending prompts and exits 0), then terminate, then kill; a writer stuck on a full pipe skips the EOF and goes straight to terminate |
| (any CLI control request but `can_use_tool`) | `control_response` error, so the CLI never waits on us |

What the CLI prints:

| CLI line | v2 events |
|---|---|
| `control_response` | none; wakes the call waiting on that request id |
| `control_request` `can_use_tool` | `approval.requested` (`kind` plan for ExitPlanMode, command for Bash, tool otherwise; `request_id` is the CLI's; options allow, always (only when a suggestion survives session scoping: a Write's lone `setMode` does not), deny; the prompt's path relative to the session's folder, see "Paths"), then `session.state` waiting |
| `control_request` `can_use_tool` for AskUserQuestion | `input.requested` kind `choice` (one single-select question), or `approval.requested` kind `question` with Skip only (anything else); then `session.state` waiting. See "AskUserQuestion" |
| `control_cancel_request` | `approval.resolved` `source: harness` (nothing when a steer already retired it) |
| `system` `session_state_changed` `running` | `turn.started` + `session.state` running when no turn is open (a turn the CLI started itself) |
| `system` `session_state_changed` `requires_action` | `session.state` waiting |
| `system` `session_state_changed` `idle` | open requests retired (`turn_ended`), `turn.ended` (interrupted if we interrupted, failed if the result was an error, else completed), `session.state` idle |
| `system` `init` (once per turn) | `session.caps` when its `capabilities` array narrows the caps |
| `system` `task_started` | `task.updated` running (`subagent` for `local_agent`, else `background`; `title` from `description`, `parent_turn_id` the open turn) |
| `system` `task_progress` | nothing: its description names the step the task is on ("Reading notes.txt"), the title stays the task's own description, and `task.updated` has no field for a step. A task that started untitled takes the first one as its title |
| `system` `task_updated` (`patch.status`) / `task_notification` (`status`) | `task.updated` completed / failed / stopped (`killed` is stopped); duplicates dropped |
| `system` `compact_boundary` | `context.compacted` (`tokens_before` from `compact_metadata.pre_tokens`) |
| `system` `status` | none (records `permissionMode`) |
| `stream_event` `content_block_delta` text / thinking | `message.delta` (`id` `<api message id>:<block index>`, `seq` from 1, `offset`), redacted before it goes out (see "Live text and redaction") |
| `assistant` text block | `message.completed` assistant, same id as its deltas |
| `assistant` thinking block | `thinking.completed` (`duration_s` from `thinking_duration_ms`) |
| `assistant` tool_use block | `tool.started` (`summary` like `Bash · ls` or `Read · calc.py`, `input` redacted key-aware with the whole path, `task_id` when a subagent made it) |
| `user` tool_result block | `tool.completed` (ok, error, or cancelled when `tool_use_result.interrupted` or when the call's approval was withdrawn; `output` cut at 8000 chars; `file_edits` from a Write or Edit result's `structuredPatch`) |
| `result` | first, any stream a client has deltas of but no completion (a block the CLI abandoned) gets its last delta and its completion; then `usage.updated` (tokens, `cost_usd`, and `context_window` from the `modelUsage` entry of the active model only: the init message's `model`, or the resolved id a `set_model` answer names; no entry, no window); `error` when `is_error` and we did not interrupt; ends the turn itself only for a CLI that sends no state frames |
| a subagent's lines (`parent_tool_use_id` set) | tool rows only, under the subagent's `task_id`; its text is not forwarded |
| anything else (`rate_limit_event`, `command_lifecycle`, `background_tasks_changed`, unknown types, non-JSON) | nothing; counted in `StreamState.unknown` |

The adapter emits `turn.started`, `session.state` running and the user's
`message.completed` itself in `send_turn`, once the line is written; the
user's `message.completed` (and the retirement of open approvals) in
`steer`; and `approval.resolved` (`source: user`) in `respond`.

Turn ids are `t-<run>-<n>`: `<run>` is 8 random hex digits per start of
the adapter, so one session's log, which spans many starts (a resume
after a keeper restart, Continue in SWE), never repeats a turn id or a
user message id (`<turn id>:user`). `replay` passes a fixed run id
(`00000001` for a fixture's first process) so goldens stay stable.

### Live text and redaction

Every event is redacted before it is emitted, live text included. A
secret can arrive split across deltas, so each streamed block keeps the
raw text it has received and sends only a prefix whose redaction cannot
change (`claude_wire.stable_cut`): text up to the last whitespace; the
whole line (and the one before it, since a name and its value can sit
on two lines) when it names a credential (`authorization`, `api_key`,
`token`, `secret`, `passw`, `private_key`); everything from an open
`-----BEGIN` until its `-----END ...-----` has arrived. The rest goes out
as the block's last delta (`done: true`) just before its
`message.completed` or `thinking.completed`. So offsets always equal the
length already sent, `seq` runs 1, 2, 3, no text is taken back, and the
deltas add up to the redacted completed text. Prose streams word by
word; a line that mentions a credential name streams when it ends.

Tool input and other structured values go through `claude_wire.redact`,
which is key-aware: a value under a key that names a credential
(`api_key`, `accessToken`, `client_secret`, `password`, `Authorization`,
`cookie`, at any depth) is masked whatever it holds; every other string
goes through the transcript redactor. So does every other CLI string
that reaches an event: task titles (`description` of `task_started` and
`task_progress`, also as stored), tool names, the approval prompt
(including `title` and `display_name`), error codes and messages,
`turn.ended` and `session.state` reasons (the stderr tail included),
user message text and attachment paths.

### Writing to the CLI

One writer thread owns the CLI's stdin. A caller queues its line and
waits at most `write_timeout` (10 s) for it to reach the pipe; the
reader thread's own replies are queued without waiting, so a CLI that
stops reading can never stall the reader. A write that misses its
deadline raises `AdapterError(code="timeout")` and kills the child (its
exit sequence follows: `agent_down`; the kill breaks the blocked write,
and the writer then closes stdin and ends), since the pipe may hold half a
line. `close` cannot be held up by a stuck writer.

## Proven by fixture, and unverified

Every scenario ran against the real `claude` 2.1.328 on the owner's
account, model `haiku`, in a throwaway work folder, with a throwaway
`CLAUDE_CONFIG_DIR`, `--safe-mode`, `--setting-sources=project` and an
empty `--strict-mcp-config`. `steer_tool` and `steer_approval` were
recorded on 2026-11-21, the rest on 2026-11-20.

| Capability | Status | Fixture |
|---|---|---|
| Handshake, streaming deltas, turn end on `idle` | proven | `hello` |
| `can_use_tool` allow and deny | proven | `approval` |
| `interrupt` mid-reply | proven | `interrupt` |
| `set_permission_mode` plan and back (`plan_mode`, `permission_mode`) | proven | `plan_mode` |
| ExitPlanMode: `can_use_tool` with `tool_name: "ExitPlanMode"`, input `{plan, planFilePath}`; deny keeps plan mode, allow leaves it (`system status permissionMode: default`) and the turn goes on | proven, `kind: plan` | `plan_mode`, `plan_approve` |
| `set_model` (`model`) | proven | `set_model` |
| Subagent task rows (`task_started`, `task_progress`, `task_updated`, `task_notification`) | proven | `subagent` |
| `stop_task` | proven | `stop_task` |
| Resume by id, fork with `--fork-session --session-id` | proven | `resume` |
| `rewind_files` restores files (with `CLAUDE_CODE_ENABLE_SDK_FILE_CHECKPOINTING=true` and a user message `uuid`) | proven on the wire; no SessionAdapter method uses it | `rewind` |
| Steer (`priority: "now"`): the reply in progress is cut and the message answered in the same turn | proven; offered only when the init lists `interrupt_send_now_v1` | `steer` |
| Steer while a tool call runs: the call is killed (its result says `interrupted`, exit code 145), the file it would write never appears (checked at idle and 25 s after the call began), one `idle` | proven | `steer_tool` |
| Steer while a `can_use_tool` is open: the CLI withdraws it (`control_cancel_request`, 16 ms later), the call fails "Tool permission request aborted" and never runs | proven | `steer_approval` |
| "Always allow": the CLI's suggestions sent back with every `destination` set to `session` (`setMode` ones dropped). The CLI took them, did not ask again for the same call in that session (its result says `reason_type: "rule"`), and wrote no settings file in the work folder or the throwaway `CLAUDE_CONFIG_DIR` (both checked before and after) | proven; offered only when a suggestion is left after scoping (an "always" answer otherwise counts as, and is recorded as, `allow`) | `always` |
| `--effort` at start; effort mid-session | flag not recorded; no control request exists | |
| AskUserQuestion: an allow whose `updatedInput` adds `answers` (`{question text: label}`) is read back to the model ("Your questions have been answered: ..."); a label not among the options (the terminal's "Other") works the same; a deny's message reaches the model as the tool's error | proven (2.1.346) | `ask_question`, `ask_question_multi` |
| `set_permission_mode` with an unknown mode, and with bypassPermissions in a CLI started without `--dangerously-skip-permissions`: both answered with an error (`invalid_mode`, `bypass_not_launched`); the error lists the six modes the CLI takes | proven (2.1.346) | `set_mode_refused` |
| An interrupt while a `can_use_tool` is open | fake only | |
| Conversation rollback | no wire form | |

Caps the adapter can ever offer (`claude_wire.PROVEN`): `steer`,
`plan_mode`, `fork`, `stop_task`, options `model` and `permission_mode`.
`rollback` and `effort` stay off whatever harness.json says. The caps in
force are harness.json's met with `PROVEN`, then with the handshake
(`models` present for `model`, `current_permission_mode` present for
modes), then with each init message's `capabilities` array under
`REQUIRED_CAPABILITIES` (`steer` needs `interrupt_send_now_v1`).

## Steer

The owner accepted Claude Code's "send now" as Claude's steer
([decision 0001](../decisions/0001-session-runtime-redesign.md)).
`steer(turn)` writes the user line with `"priority": "now"` into the
open turn. What the CLI does with it, from the three recordings:

1. it stops what the turn is doing: a reply being streamed arrives as
   an `assistant` message with `aborted: true` and the partial text
   (`steer`); a running Bash call is killed, and its `tool_result` says
   `is_error` with `tool_use_result.interrupted: true` (`steer_tool`);
   an open `can_use_tool` is withdrawn with `control_cancel_request`,
   and the call it asked about fails "Tool permission request aborted"
   without running (`steer_approval`);
2. it ends that stretch with a `result` (`subtype: success`,
   `is_error: false`, `terminal_reason` `aborted_streaming` or
   `aborted_tools`), without going idle;
3. it prints a new `init` and answers the new message, with its own
   `result`;
4. then one `session_state_changed: idle`.

### What a client sees

All in the one turn the steer joined (`turn_id` unchanged):

| Order | Event | When |
|---|---|---|
| 1 | `message.completed` user, id `<turn id>:user2` (`:user3` for a second steer), `text`, `by`, `attachments`; envelope `command_id` | at once, from `steer` |
| 2 | `approval.resolved` `source: superseded` per open approval, then `session.state` running | only when an approval was open; from `steer` |
| 3 | the cut reply's last `message.delta` (`done: true`) and its `message.completed` with the partial text, redacted, the deltas adding up to it | when a reply was streaming |
| 4 | `tool.completed` `status: cancelled` | for a running call (`<error>Command was aborted before completion</error>`) or the withdrawn approval's call |
| 5 | `usage.updated` | the cut stretch's `result`; the turn does not end here |
| 6 | `message.delta`s and `message.completed` assistant | the answer to the steer |
| 7 | `usage.updated`, `turn.ended` `completed`, `session.state` idle | at `idle` |

The user's message can land between the cut reply's deltas and that
reply's completion (rows 1 and 3): the CLI's aborted message comes
after our line. Clients key streams by `id`, so the open bubble still
closes. No stream stays open: if the CLI abandons a block instead of
sending it cut (`abandoned_blocks` on `message_stop`), the `result`
closes it with the text so far.

### The gate, and the edges

- Steer is offered when harness.json says `steer`, `PROVEN` allows it,
  and the turn's init lists `interrupt_send_now_v1`. The initialize
  answer has its own, shorter array that never lists it, so the
  handshake cannot tell: `session.caps` at start says `steer: true`,
  and an init without the string (or with no array at all, as before
  2.1.205) narrows it off with a second `session.caps`.
- A steer sent before this process's first init waits for it (bounded
  by `call_timeout`, `timeout` past it): only that message says whether
  the CLI takes "now". It then checks again, so a CLI that narrowed
  steer off gets `Unsupported`, not the line.
- No turn open: `AdapterError(code="idle")`, as the fake adapter; the
  keeper sends a normal turn instead.
- A write that fails or times out emits nothing and raises
  `agent_down` or `timeout`, as `send_turn`.
- An approval open at the steer is retired at once (`superseded`), so
  no device can answer it after the steer; the CLI's own cancel then
  finds nothing open. `respond` to it raises `UnknownRequest`.
- `replay` maps a recorded `priority: "now"` line through the same
  `StreamState.steer` the adapter calls, so the goldens are what a live
  session emits.

## Contract gaps

Places the wire does not fit G3 as written; the adapter does the
closest correct thing and nothing in G3 was bent.

1. **Turns the CLI starts itself.** A background subagent's result wakes
   the session for a turn of its own (`session_state_changed: running`
   with no user message). The adapter opens a turn with no `by`, `text`
   or `command_id`; `send_turn` during it raises `busy`.
2. **Subagents run in the background by default.** The CLI launched the
   `general-purpose` subagent with `is_backgrounded: true` without being
   asked; the turn's first `result` came while it ran, and the session
   stayed `running` until a second, self-started reply. One v2 turn
   covers both.
3. **No conversation rollback.** `rewind_files` restores files only.
   G3's `rollback` is conversation-only and the keeper owns file
   checkpoints, so Claude's native file checkpoints have no method.
4. **Effort is start-only.** `--effort` is a spawn flag; no control
   request changes it mid-session, so `options` never includes
   `effort`. `StartSpec.model`, `effort` and `permission_mode` are
   spawn flags and are honoured whatever `Caps.options` says.
5. **Approval options are synthesized.** `can_use_tool` carries no
   option list. The adapter offers allow, deny and, when the CLI sent
   `permission_suggestions`, always. The CLI's suggestions name their
   own `destination` (`localSettings` for a Bash rule, which would write
   the project's `.claude/settings.local.json`) and can include a
   `setMode` to `acceptEdits`. "Always" sends them back scoped to the
   session and without the mode change, so a tap on a phone never
   writes a settings file or widens the session's mode (mode changes
   are `set_option`'s). A text-only answer is sent as a deny with that
   text.
6. **The init message is per turn.** Feature narrowing from its
   `capabilities` array happens at the first turn, not at `start`; the
   adapter emits a second `session.caps` then.
7. **`steer` stops the reply.** G3 says steer "adds a message to the
   turn in flight". Claude's "now" does that inside the same turn, but
   first cuts what the turn was doing: the reply stops mid-sentence, a
   running tool call is killed, an open approval is withdrawn. The
   Steer control must say so (G13).
8. **AskUserQuestion** comes through `can_use_tool`, and a device can
   send one option or Skip, never several. So only one single-select
   question becomes a question with its choices; several questions, a
   multiSelect one or an unknown kind are shown whole with Skip as the
   only answer (see "AskUserQuestion").
9. **`transcript_position`** is derived (`<CLAUDE_CONFIG_DIR or
   $HOME/.claude>/projects/<cwd with non-alphanumerics as ->/<id>.jsonl`,
   the rule seen on disk, read from the environment the child was
   started with), not reported by the CLI.
10. **Live text lags at credential names.** To keep secrets out of
   `message.delta`, a line that mentions `token`, `secret`, `api_key`
   and the like streams only when it ends (see "Live text and
   redaction").
11. **The cut reply interleaves with the steer.** The user's
   `message.completed` from `steer` can come between a streaming
   reply's deltas and that reply's (partial) completion. G3's ordering
   rules hold (deltas before their own completion), but a client that
   draws messages strictly in arrival order shows the user's bubble
   before the end of the cut reply.
12. **`session.caps` says steer before the CLI has.** The handshake
   cannot report `interrupt_send_now_v1`, so steer is on from `start`
   until the first init narrows it, and a steer in that window waits for
   the init.

## AskUserQuestion

Claude asks the person something with its AskUserQuestion tool. In ask
mode the call arrives as a `can_use_tool` (with
`requires_user_interaction: true`), and the answer is an allow whose
`updatedInput` is the call's input plus `answers`, keyed by each
question's text (`ask_question`, 2.1.346):

```json
{"behavior": "allow", "updatedInput": {"questions": [...],
 "answers": {"Should I proceed?": "No"}}}
```

The CLI writes back "Your questions have been answered:
"Should I proceed?"="No"" as the tool's result, and the model replied
"No". A label that is none of the options ("Purple") is taken the same
way. A raw recording (not committed, since the adapter never sends it)
showed a multiSelect answer as the labels joined by ", " ("Red, Blue").
A deny with a message is the tool's error, and the model goes on
without an answer (`ask_question_multi`).

| The call asks | Event | Options | Answers the adapter sends |
|---|---|---|---|
| one question, single-select, every option labelled | `input.requested` kind `choice`; prompt the question, then each option's description | `o1`..`oN` (the labels, redacted), then `deny` "Skip" | the option's label as the model wrote it; typed words (`Answer.text`) as they are |
| one question of kind `text`, no options | `approval.requested` kind `question`; prompt the question and "This view cannot send a typed answer yet, so this question can only be skipped. Skipping tells the agent the question was not answered." | `deny` "Skip" only | typed words (`Answer.text`), when a client can send them |
| anything else: several questions, multiSelect, kind `number`, an unlabelled option | `approval.requested` kind `question`; prompt every question, its options, and "This view cannot answer this kind of question yet (it answers one single-choice question), so it can only be skipped. Skipping tells the agent the question was not answered." | `deny` "Skip" only | none: only Skip |

A skip-only question is an approval, not an `input.requested` kind
`text`: `runtime.v1` has no frame for the latter, so a v1 client (and
the hub's inbox) would not show it and could not skip it.

Skip (decision `deny`, or option `deny`) denies with `QUESTION_SKIPPED`
or the answer's own text. An allow with no option and no words, or an
option the question does not have, raises ValueError and leaves the
question open, so it can still be answered or skipped: no answer ever
allows the call without `answers`. A replay maps a recorded allow back
to the option whose label it carries.

## Paths

A card or an approval on a phone shows about thirty characters, so a
path is shown short (`claude_wire.display_path`): relative to the
session's folder when it is inside it (`Read · calc.py`, `.` for the
folder itself), else whole with the home folder as `~`.

- **The folder** is the one the session started in (`StartSpec.cwd`),
  its real path (`/tmp` is `/private/tmp` on a Mac), and the `cwd` of
  the first init message when it is the same folder by another
  spelling (or when no start folder was given, as in a replay). A later
  init reports where a `cd` left the agent; it never joins, or
  `/work/app/.env` and `/work/app/src/.env` would both read `.env`.
- **What is left** after the folder never reads as an absolute or a
  home path: `/work/app//etc/passwd` is `.//etc/passwd`,
  `/work/app/~/.ssh/x` is `./~/.ssh/x`.
- **Escapes:** a path is shown whole on one line, never stripped or
  split; a newline, a tab, any other control or invisible format
  character and the backslash are written as escapes (`\n`, `\x1b`,
  `\u202e`, `\\`), so a path can never look like a shorter one.
- **Which arguments:** `file_path`, `notebook_path` and `path`; Glob and
  Grep show their pattern, then ` in <folder>` when the folder is not
  the session's (a Glob pattern that is an absolute path is shortened
  too). A Bash command's paths are never touched.
- **A card** (`limit`, 160 characters) shows one line of a longer text
  and says how many follow (`Bash · echo hi (+1 line)`). Past 160 a path
  loses its middle (a third from the start and the rest from the end,
  so the first folders and the file name stay), and a search loses the
  end of its pattern, never its folder.
- **An approval** (`limit=None`) is never cut and keeps a command's
  lines, so it names exactly what Allow allows (`Allow Bash?\nBash ·
  echo hi\nrm -rf ~/x`); the client wraps a long line and clips the
  whole prompt. A Glob or Grep approval shows `Pattern:` and `Folder:`
  on lines of their own, since " in " can sit inside either.

Only the text changes: `tool.started`'s `input` keeps the whole path,
and that is what the client's Details shows. `tool_summary` takes `cwd`,
`home` and `limit`; every adapter's state (`SessionCore`,
`StreamState`) is given the folder and home at start and calls it
through `summary()`.

## Recording again for a new CLI version

```bash
python3 scripts/record_protocol.py list
python3 scripts/record_protocol.py record --scenario=hello \
    --scenario=approval --raw-dir=/some/scratch/dir   # outside the repo
python3 scripts/record_protocol.py golden   # rebuild goldens after a wire change
python3 scripts/record_protocol.py scrub    # re-apply the field blanking
```

`record` reads the version from `claude --version` and writes under
`tests/fixtures/protocols/claude_stream/<version>/`. It refuses to write
a fixture that still holds the home path, the user name, the account's
email or ids, an API key, a temp-folder name, or a name from the owner's
plugin, skill or command lists. Before committing:

1. read every new fixture;
2. `gitleaks detect --no-git --source tests/fixtures/protocols`;
3. `grep -rn -i "<user name>\|@gmail\|/Users/\|/var/folders/" tests/fixtures/protocols`
   must find nothing (`git grep` misses untracked files);
4. `python3 -m unittest tests.test_remote_claude_adapter`. A golden
   mismatch on an old version's fixtures means the mapping changed; on
   the new version's it means the wire did. Fix `claude_wire.py`, run
   `golden`, and read the diff of the `.events.json` files.

Each recorded result reports at most about three US cents, and a
scenario takes under a minute. Scenarios can run in parallel (each has
its own folders).

## What G8 must know

- harness.json must turn the proven features on for claude
  (`steer`, `plan_mode`, `fork`, `stop_task`, `options: ["model",
  "permission_mode"]`); with the fallback alone the adapter reports
  every feature off. Whether the fallback seeds `steer` is G8's call.
- `steer` raises `idle` with no turn open: route the message to
  `send_turn`. On Claude it stops the reply in progress (see "Steer");
  the G13 control must be labelled to match.
- The adapter's events start with `session.caps`, `session.state idle`;
  the first turn's init may send a second `session.caps`.
- The CLI still writes its own transcript under `~/.claude/projects/`,
  as for a terminal session; `TailManager` must skip SWE-owned sessions
  (G1, section 2) or the timeline doubles.
- Approval `request_id`s are the CLI's UUIDs; respond with them as is.
- In plan mode the CLI answered with another model than the session's
  (`plan_mode`: init says haiku, `modelUsage` lists only sonnet), so that
  turn's `usage.updated` carries no `context_window`.
- Turn ids are `t-<8 hex>-<n>`, unique across starts of one session;
  never parse them. The constructor's `run_id` fixes the prefix (tests).
- A stdin write that times out (`write_timeout`, 10 s) raises `timeout`
  and kills the child; the keeper sees `agent_down` and restarts it.
- A plan approval's `prompt` is the whole plan in Markdown; allowing it
  takes the CLI out of plan mode by itself.
- Implicit turns (gap 1) and background subagents (gap 2) mean a turn
  can be open that no `send_turn` started.
- A user message with a `uuid` gets `command_lifecycle` frames
  (`queued`, `started`, `completed`) back (`msg_lifecycle_v1`); the
  adapter sends no uuid yet. These could back `command.receipt`.
- `system background_tasks_changed` lists the running tasks; it could
  rebuild the task list after a keeper restart.
- `close` sends stdin EOF; the CLI exited 0 on it in every recording.
