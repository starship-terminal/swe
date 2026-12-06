# G20: plans, plan mode, subagent rows and stop

Status: built. Milestone G20 of [milestones.yaml](../roadmap/milestones.yaml).
Builds on G7 (Claude's plan approval, task rows and `stop_task`), G16
(the Codex, opencode and ACP adapters), G11 (the client core), G12 (the
timeline), G13 (the dock) and G34 (plan mode as an option; G35 owns its
switch).

The session view now shows:

- **a plan card** from `plan.updated`: the agent's steps with their
  status, one card per session, updated in place;
- **the plan approval** (`approval.requested` kind `plan`) in the G13
  dock, worded for a plan ("Approve plan", "Keep planning") with the plan
  itself readable above the answers, and in the timeline as a plan
  request that says how it ended ("Plan approved", "Kept planning");
- **task rows** from `task.updated`: a subagent or background task with
  its name, status and elapsed time, under the turn that started it,
  holding its own tool steps, collapsible like a work group, with
  **Stop** while it runs where the session allows it.

| File | What it holds |
|---|---|
| [`app/web-session/src/features/plan/`](../../app/web-session/src/features/plan/) | `PlanCard`, `PlanRequestRow`, the dock's plan words and body (`dock.tsx`), the screens' scenes |
| [`app/web-session/src/features/dock-kinds.ts`](../../app/web-session/src/features/dock-kinds.ts) | `DOCK_KINDS`: per approval kind, the dock's words for the fixed answers, whether the agent's name for an answer shows, the text above the answers and its height cap. The plan is its one row; a new kind adds a row, not an edit to the dock |
| [`app/web-session/src/composer/RequestDock.tsx`](../../app/web-session/src/composer/RequestDock.tsx) | ten lines: `Panel` looks the request's kind up in `DOCK_KINDS`; every dock rule unchanged |
| [`app/web-session/src/features/tasks/`](../../app/web-session/src/features/tasks/) | `TaskRow`, `StopTask` (the two-press stop), `taskView` (status and elapsed time), the scenes |
| [`app/web-session/src/core/reducer.ts`](../../app/web-session/src/core/reducer.ts), [`state.ts`](../../app/web-session/src/core/state.ts) | `planAt` (where the card sits), a task's `firstSeq`, `startedAt`, `endedAt` and `lost` |
| [`app/web-session/src/core/store.ts`](../../app/web-session/src/core/store.ts) | `stopTask(taskId)` |
| [`app/web-session/src/session/model.ts`](../../app/web-session/src/session/model.ts), [`Timeline.tsx`](../../app/web-session/src/session/Timeline.tsx) | the `plan` and `task` rows, a subagent's steps taken out of the work groups; the rows drawn, each in its `RowBoundary` |
| [`src/swe/remote/adapters/fallback.py`](../../src/swe/remote/adapters/fallback.py) | the `SESSION_SEED` rows for codex, opencode and qwen-code |
| [`codex_wire.py`](../../src/swe/remote/adapters/codex_wire.py) | a finished `plan` item keeps the last `turn/plan/updated` steps |
| [`claude_wire.py`](../../src/swe/remote/adapters/claude_wire.py), [`sync.py`](../../src/swe/remote/sync.py) | a task still running when the CLI exits or closes ends `stopped`; the snapshot's `tasks` drops running tasks when the agent goes (`agent_down`, `parked`, `closed`) or the keeper is lost |
| [`tests/test_remote_plans_tasks.py`](../../tests/test_remote_plans_tasks.py) | the seed rows, the per-adapter replays, the Claude adapter over the fake |
| [`tests/fakes/fake_claude.py`](../../tests/fakes/fake_claude.py) | `script` mode: a message that says "plan" asks `ExitPlanMode`, one that says "subagent" starts a task |

## harness.json entries

The hub writes `capabilities.session` into harness.json once, for a
registered harness that declares none, when `remote.session_view` is
on (`runtime.seed_capabilities`, from `fallback.SESSION_SEED`). G20 adds
the rows G16 named, each checked against the adapter's `PROVEN` caps,
its `DEFAULT_ARGV` and `MIN_VERSION`, and the recordings:

| Harness | Adapter | Features on | Options | Proven by |
|---|---|---|---|---|
| `claude` (G8) | `claude_stream` | steer, plan_mode, fork, stop_task | model, permission_mode | claude_stream 2.1.328 |
| `codex` | `codex_appserver` | steer, rollback, fork | model, effort, permission_mode | codex_appserver 0.170.0 (`steer`, `rollback`, `resume`, `options`), 0.171.0 (`model_list`) |
| `opencode` | `opencode_serve` | steer, plan_mode, rollback, fork | model, effort | opencode_serve 2.3.2 (`steer`, `plan_mode`, `rollback`, `resume`, `options`) |
| `qwen-code` | `acp` | plan_mode | model, permission_mode | acp qwen-code 0.28.0 (`plan_mode` and `plan_mode_mid` for plan mode and `permission_mode`, `model` and `model_mid` for `model`) |

`steer_effect` is never written: it is the adapter's (G34). The other
ACP harnesses (`gemini`, `kimi`, `devin`, `cursor`, `copilot`) get no
row: only qwen-code was recorded, and `gemini-synthetic` and
`kimi-synthetic` are hand-written. They keep the fallback (every
feature off) until a recording proves one. A test holds each row equal
to its adapter's `PROVEN` (less `steer_effect`), its argv to the
adapter's default and its floor to the recorded version.

An entry a person already wrote is never touched. A machine where the
hub seeded only `claude` before this change gets the new rows at the
next hub start: the seed runs at every start and fills only entries
that declare nothing.

## Per adapter

What each adapter does for each part of G20. A fixture name means a
recording under `tests/fixtures/protocols/<adapter>/<version>/` shows
it; *synthetic* means a test with hand-written wire lines shows the
mapping and no recording does; *unverified* means nothing does; *none*
means the adapter has no wire form for it and the view offers nothing.

| | claude_stream 2.1.328 | codex_appserver 0.170.0 | opencode_serve 2.3.2 | acp (qwen-code 0.28.0) |
|---|---|---|---|---|
| Plan card (`plan.updated`) | none: Claude sends no plan event. TodoWrite is an ordinary tool step; mapping it needs a recording | `turn/plan/updated` steps (`pending`, `inProgress`, `completed`) and a finished `plan` item's text, which keeps the last steps (it carries none): *synthetic* (no recording asks Codex to plan) | none: no plan event; its todo tool is an ordinary tool step, *unverified* | `session/update` `plan` entries, an empty list clears the plan: *synthetic* (the `plan_mode` recording sent no plan) |
| Plan approval (`approval.requested` kind plan) | ExitPlanMode, the plan in Markdown as the prompt, options allow and deny: `plan_mode` (kept), `plan_approve` (approved) | none (plan mode is off) | none: leaving plan mode is `set_option`, no request | none recorded: qwen asked nothing in `plan_mode`; a permission request in plan mode arrives as kind tool |
| Plan mode on and off | `set_permission_mode`: `plan_mode`; an approved plan leaves it by itself: `plan_approve` | none (experimental API only) | the `plan` agent: `plan_mode`, `plan_mode_mid` | `session/set_mode plan`: `plan_mode`, `plan_mode_mid` |
| Subagent rows | `task_started` (`local_agent`), `task_progress`, `task_updated`, `task_notification`, its tool steps under its `task_id`: `subagent` | none: a `collabAgentToolCall` is a tool step, *unverified* | none: its `task` tool is a tool step, *unverified* | none in the protocol |
| Background task rows | the same messages with another `task_type`: *unverified* (only `local_agent` was recorded) | none | none | none |
| Stop | `stop_task`, the task ends `stopped`: `stop_task` | none (`stop_task` off) | none | none |

## Where things go

**Rows with no item.** The core keeps no timeline item for
`plan.updated` or `task.updated`, so the plan card and the task rows are
placed by `seq` among the items. One that falls among a work group's
steps goes right after that group: it never splits a group in two, and
it never says whether work goes on (the last group of an open turn is
still the one marked running).

**The plan card.** One per session: every protocol sends the whole plan
each time, so the newest `plan.updated` is the plan. The card sits in
the turn of the newest update, where that turn first showed a plan
(`planAt.firstSeq`), so updates within a turn change the card in place
and never move it. A later turn that updates the plan takes the card
(it is never drawn twice). A plan from before the history that is
loaded (a snapshot whose messages hold no `plan.updated`) sits at the
top, said to be from earlier. An empty plan (no steps, no text) draws
nothing. A step `in_progress` spins only while the card's turn is open.

**The plan approval.** In the dock (G13 rules unchanged: one panel for
the oldest request, the 500 ms settle, one decision per request, the
fixed answers keyed on the option's `kind`, a standing option never
one press, the record of what was posted). The dock looks the kind up
in `DOCK_KINDS`; for `plan` only the words and the text change: allow
is "Approve plan", deny is "Keep planning", the hub's generic names
("Allow", "Deny") are not shown under them, a lasting answer keeps the
dock's own words, and the plan (the prompt, Markdown) gets an area of
its own above the answers: `max-h-48` (12 rem) from `sm` up against a
tool call's `max-h-40`, and `max-h-40` on a phone. The answers always
stay in view and the plan scrolls inside its area. The dock's heading
stays in view too at 1280x800 with up to three fixed answers, and at
390x844 with two (Claude's plan approval offers two). At 390 a third,
lasting answer with the agent's long name under it wraps the buttons to
three rows, and the heading then scrolls out of the composer's half of
the view, as G13's own dock does for a tall request (screen
`plan-approval-three`). In the timeline the
request draws as a plan, collapsible, ending "Plan approved", "Kept
planning" or the G12 reason.

**Task rows.** In the turn `parent_turn_id` names, when that turn has
items loaded: at the task's first update this device holds
(`firstSeq`) when that falls between the turn's first and last item,
else right after the turn's last item (the first update is older than
the loaded history, or a background task's first update came after its
turn). When the turn is not loaded: at its first update, or at the top
when this device holds no update of it. The row says the name (`title`, else
"Subagent" or "Background task"), the status and the elapsed time, and
holds the tool steps whose `task_id` is the task's (taken out of the
work groups; what they changed still counts in the turn's footer).
Open while it runs, closed once it ends; a person's own choice wins, as
for a work group. Elapsed time is approximate: a finished task's runs
between two hub timestamps (its first update this device holds and the
one that ended it); a running task's is this device's clock against the
hub's start time, ticking each second, so a clock that differs from the
hub's shifts it. A task known only from a snapshot's `tasks` (its start
is older than the loaded history) shows no time. The title is cut to a
name's length (`NAME_SHOWN`, 120), in the row and in Stop's accessible
name.

**Stop.** Offered only while all of these hold: the task is `running`,
`session.caps.stop_task` is true, the task's `can_stop` is not false,
and the session is not `agent_down`, `parked` or `closed`. It is one
`POST .../command {op: "stop_task", task_id, command_id}` through the
store's gate (live connection, keeper-held session), a fresh command id
per press.

**Stop asks twice.** Stopping loses work: in the `stop_task` recording
the subagent was killed mid-count, its work never reached the main
agent ("the count to 50 did not complete. I haven't read its output
file"), and it cannot be resumed, only started again. So the first
press arms ("Press again to stop"), the second counts only after the
G13 settle wait (500 ms), and Cancel or the task ending disarms it.

## States

Each row is one test, named in the last column
(`plan.test.tsx`, `tasks.test.tsx`, `reducer.test.ts`, `model.test.ts`).

### The plan

| State | Turn running | Idle | Reconnect (small gap) | Snapshot | A second device |
|---|---|---|---|---|---|
| No plan | no card | no card | no card | `plan: null`: no card | no card |
| First `plan.updated` | card in this turn at its seq; `in_progress` spins | card stays, nothing spins | replayed frames give the same card; an older update than the one held is ignored | `snapshot.plan` drawn; placed at its `plan.updated` in the messages, else at the top, "From earlier" | same events, same card |
| Update in the same turn | steps change in place, card does not move | (n/a) | the same | the same | the same |
| Update in a later turn | the card moves to the later turn, drawn once | | | | |
| Plan cleared (empty) | card goes | card goes | | `plan` with no steps: no card | |
| Older history loaded | an older update never takes the card back | | | | |

### The plan approval

| State | Turn running | Idle | Reconnect | Snapshot | A second device |
|---|---|---|---|---|---|
| Asked | dock: "Plan" heading, the plan above "Approve plan" and "Keep planning", answers off for 500 ms; timeline: plan waiting | (a turn is open while it waits) | the dock stays the same request (same seq and epoch); answered from here before, it says so and offers nothing new | from `pending`: the dock as live, settle again | each device shows it; the first answer wins |
| Approved | dock goes; row "Plan approved" | | | row from the messages | the other device's dock goes when `approval.resolved` arrives |
| Kept planning | row "Kept planning" | | | | |
| Ended unanswered | row says why (turn ended, agent stopped, replaced) | | | | |

### A task

| State | Turn running | Idle (turn ended) | Reconnect | Snapshot | A second device |
|---|---|---|---|---|---|
| Running | row in its turn, spinner, time ticking, Stop if allowed | a background task outlives its turn: still running, Stop still offered | updates replayed; an older one is ignored | from the messages; or from `tasks` only: no time, after its parent turn's last item (at the top when that turn is not loaded) | same row; both offer Stop |
| Running, session `agent_down` / `parked` / `closed`, or `turn.ended keeper_lost` | | row says "Ended with the session", no Stop, and stays so after the agent comes back (`lost`): a restarted agent never reports on it | `claude_stream` ends each running task `stopped` at exit or close, so the journal says it too | the hub's snapshot drops it from `tasks`; from the messages it is `lost` | |
| Stop armed | "Press again to stop" and Cancel | the same | the arm is kept while the task runs | | |
| Stop sent | "Stopping", no second send | | | | |
| Stop refused | the hub's reason under the row; Stop offered again | | | | |
| Stop taken, then failed | the receipt only says the keeper has it: a later `command.result ok: false` or a `rejected` receipt for that command id shows its reason, and Stop is offered again | | | | |
| Stopped elsewhere | the arm goes, the row says Stopped | | | | stops on device B: device A's row says Stopped, its Stop and arm go |
| Completed / failed / stopped | mark and final time, no Stop, closed unless opened | | | | |

## Untrusted text

Plan steps, the plan's text, the approval prompt, task titles and every
tool output are the agent's: drawn as text (the plan text and the plan
approval as the timeline's Markdown, which never renders HTML), cut with
the timeline's `clip` (lines, then characters), and each card and row
inside its own `RowBoundary` (the dock inside its `Guard`), so one that
cannot be drawn says so and the rest stays. A task title is cut to
`NAME_SHOWN`. A plan step is cut to one
step's length (`STEP_SHOWN`), and at most `STEPS_SHOWN` steps are drawn,
with a line saying how many more.

## Limits

1. Claude has no plan card: its TodoWrite list would need a recording
   before it is mapped to `plan.updated`.
2. Codex and ACP plan cards are mapped by protocol only (*synthetic*).
   Recording `codex_appserver` asked to plan, and an ACP agent that
   sends `plan`, would prove them (owner's account; not done here).
3. The plan card shows one plan per session: an older turn's plan is not
   kept beside a newer one.
4. Elapsed time is approximate: it starts at the task's first update
   this device holds, not at the tool call that launched it, and while
   the task runs it reads this device's clock against the hub's.
5. A task known only from a snapshot's `tasks` has no start time, so no
   elapsed time; it sits after its parent turn's last item, or at the
   top when that turn is not loaded.
6. The dock still offers "Details: ExitPlanMode" under a Claude plan:
   the tool call's input is the plan again, with the path of its plan
   file. Left as G13 draws it, to keep the change to the dock small.

## Verification

- `HOME="$(mktemp -d)" PYTHONPATH=src python3 -m unittest tests.test_remote_plans_tasks`
- `pnpm typecheck`, `pnpm lint:tokens`, `pnpm test`, `pnpm build` in
  `app/web-session`, then `git diff --exit-code src/swe/webapp/static/session`.
- Every guard: removing it fails a test (the run in the PR body).
- End to end: a real hub (`swe remote serve`, throwaway HOME) whose
  Claude session runs the real `claude_stream` adapter over
  `tests/fakes/fake_claude.py` in `script` mode, through the built view
  in headless Chrome with real mouse presses: a plan approved (one
  `allow` in the journal, plan mode off), a plan kept (one `deny`), a
  subagent running and stopped (Stop armed, a press inside the wait
  sends nothing, one `stop_task`).
- Screens at 1280x800 and 390x844, light and dark: `plan-card`,
  `plan-approval`, `plan-approval-three`, `plan-approved`, `tasks-running`, `tasks-finished`,
  `task-stop-confirm`.
