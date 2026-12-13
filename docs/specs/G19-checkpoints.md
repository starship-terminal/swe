# G19: Checkpoints and changes

Status: built in G19. Milestone G19 of [milestones.yaml](../roadmap/milestones.yaml).
Decision D7 of [G1-session-runtime-redesign.md](G1-session-runtime-redesign.md): checkpoints live in a shadow
store under `~/.swe/data/checkpoints/`, never as refs in the person's repos, and a restore puts back files only.

A restore rewrites the person's files. Every rule below exists so that a restore either does exactly what the
person was shown, or does nothing and says why.

## What is built

| Part | Where |
|---|---|
| The shadow store: snapshots, object store, diffs, restore plans, the restore itself, crash recovery, pruning | `src/swe/remote/checkpoints.py` |
| The keeper takes the snapshots and runs a restore as a command | `keeper/process.py` (the `restore` op, two calls around a turn) |
| The route `POST /v1/sessions/{key}/restore` and the `checkpoint_restore` feature | `hub.py` |
| A restore of a satellite's session travels as a kept command | `agent.py` (`_KEPT_OPS`, not `HELD_OPS`) |
| Event fields | `adapters/events.py`, `schema/session_v2.json`, `core/generated` |
| Each turn's changes are timeline events, so a snapshot carries them | `sync.py` (`changes.updated` left `BOOKKEEPING_TYPES`) |
| The client keeps every change set; `restore(checkpointId, at, files)` | `core/reducer.ts`, `core/state.ts`, `core/store.ts` |
| The changes panel (file tree, `+N −M`, a diff per file; right panel on desktop, sheet on a phone) | `app/web-session/src/features/changes/**` |
| The restore plan the client shows, and Restore with its two-press confirm | `app/web-session/src/features/checkpoints/**` |
| The turn footer's "Changes" and "Restore to before this turn" links, the panel's mount | `session/Rows.tsx`, `session/SessionView.tsx` |

Nothing was copied from t3code: `ChangedFilesTree` and `DiffStatLabel` were read for the layout only, and
`THIRD_PARTY_NOTICES.md` needs no new entry.

## What a checkpoint holds

A **state** is a snapshot of the working folder (the session's `cwd`, symlinks resolved once at keeper start:
the **root**). It records, per path relative to the root:

| Entry | Recorded | Restored as |
|---|---|---|
| Regular file | content (SHA-256, stored once in the object store), permission bits (`0o777`), size, and its stat (`mtime_ns`, `ctime_ns`, inode) for the next snapshot's cache | the same bytes and permission bits |
| Symlink | its target text, never followed | a symlink with the same text, wherever it points |
| File over `MAX_FILE_BYTES` (32 MiB) | size and stat only (`big`); no content | never: a restore that needs its content is refused |
| Folder | nothing (like git); a file's parent folders are made when a restore needs them | an empty folder is never removed |
| Anything else (socket, fifo, device) | nothing | nothing |

**Which paths.** In a git work tree, `git ls-files -z --cached --others --exclude-standard` from the root
(`core.fsmonitor` off, so the person's git config runs no command): tracked files and untracked ones git does
not ignore. Whatever `.gitignore` hides (build output, `node_modules`, `.env` when ignored) is not in a
checkpoint, and a restore never touches it. Elsewhere, a walk that never descends a symlink and skips
`files.SKIP_DIRS` and the version-control folders. Both skip any path with a `.git`, `.hg` or `.svn` part
(a worktree's `.git` file too), and submodules (a git link is a folder). Names that are not valid UTF-8 are
skipped in both, the walk included (the events are JSON). On a volume that ignores case (most Macs) the `.git`
check and `SKIP_DIRS` compare names case-folded, so `.GIT` and `Node_Modules` are skipped too.

A file the last state had stays in the next one while it is on disk, even when the listing no longer shows it
(a turn that adds it to `.gitignore`): ignoring a file is no change to it, and a restore never tries to bring back
a file that is still there. Those still on disk count toward `MAX_FILES` with the listed ones. SWE's own data
folder (`~/.swe/data`, with this store and the keeper's log) is never in a snapshot, for a session that runs from
the home folder.

**What it did not look at.** A state also records the areas it did not list in full, up to `HIDDEN_MAX` (10,000;
past that, or when the root itself was not listed in full, it records that it cannot say, and counts as having
seen nothing): in git, the ignored files and folders (`git ls-files -z --others --ignored --exclude-standard
--directory`), nested repositories and anything git names with a `.git` part, any listed name that is still there
but gave no entry (a submodule's folder, a file it could not read), and the folder of any name that is not UTF-8; elsewhere, the folders the walk skipped or could not read,
and the folder of any name that is not UTF-8.

**Seen from the filesystem.** Which folders a state saw in full comes from reading them, never from a listing
alone: in git mode git names the files to copy, and the checkpoint also reads every folder git did not report as
ignored (`os.scandir` through the same `O_NOFOLLOW` chain), because `git ls-files` skips a folder it cannot read
and still exits 0. A folder that could not be read (permissions, an I/O error, a race) is unseen, with all under
it. The folder reads never enter a folder with a `.git` of its own (a nested repository or a
submodule, git's to hide with its own ignore rules: unseen), and stop past four times `MAX_FILES` entries, where
the state records that it cannot say what it left out. Paths compare by the volume's own name rules, each probed on its own once per root: whether it ignores
case, and whether it ignores Unicode normalisation (NFC and NFD as one name; APFS does whether or not it ignores
case, so a case-sensitive APFS volume still holds `café` one way). The probes compare directory entries without
following a link (a dangling link decides nothing it should not), skip a name they cannot look at, and with no
name to judge by take macOS volumes as ignoring both. The probes decide refusals, wording and which name
the last state carries forward; a removal never rests on them. Every check that can let a path be removed (is it
under an unseen folder, is it a skipped or ignored folder, is it SWE's own data) compares paths with case folded
and NFC on every volume, whatever the probes say: an extra match can only keep a file. And a path the checkpoint
lacks is removed only on what the disk shows: every name the checkpoint held that shares its case-folded NFC form
is looked at with `lstat` (never through a link), when the plan is made and again right before the unlink. One
file (same device and inode) keeps it ("Kept README.md: the checkpoint holds it as Readme.md, and this disk holds
both names as one file."), a name it cannot look at keeps it ("could not tell whether this disk holds it and
Readme.md as one file"), and only a missing name or another file lets it go. A folder on another device (a volume mounted inside the folder, with name rules
of its own) is never entered: it is unseen, and its files are in no checkpoint. A path under one that was a link
in the state is unseen too: a state never reads through a link. Two planned names that are one file
on such a volume (a rename that changed only case or accents) refuse the restore: "Nothing was restored: the
agent's turns renamed a file between README.md and Readme.md, two names this disk holds as one file (their names
differ only in case), so a restore cannot put back one name without removing the other."

**The removal rule.** This is why no restore deletes a file that existed before its checkpoint: a restore removes
a path only when the target checkpoint positively recorded it as absent, that is its folder was read in full by
that checkpoint (not ignored, skipped, a nested repository or submodule, unreadable, or holding a name that is not
UTF-8) and the path was not in it. Anything the checkpoint did not see is kept, and the result says so. The birth
time (macOS `st_birthtime`, Linux `statx`) is a second guard on top, never the reason to remove: a file whose
birth time is not after the checkpoint is kept too, and so is one whose birth time cannot be read. Linux stamps
files from `CLOCK_REALTIME_COARSE`, which moves once a timer tick and reads up to a tick (1 to 10 ms) behind
`time.time_ns()`, the checkpoint's time: a file made within a tick after a checkpoint would be born before it. So a
snapshot a restore may go back to (`before`, `pre`), once it has listed the folder and read its time, waits until
that clock has passed it (`_settle`, what is left of the tick, given up after 250 ms) and only then reads the files:
every file made once the snapshot is taken is born after it (one made after a wait that was given up is kept, as
before), no file made before one is, and an edit made during the wait to a file it listed is in the snapshot. A path
the snapshot listed and could not look at (its folder may be listed and not searched) is unseen, not absent.

**Never outside the root.** Every look, read and write opens the path one folder at a time from the root, each with
`O_NOFOLLOW` (reads also `O_NONBLOCK`, and check the type of what they opened, so a file swapped for a FIFO
cannot hold the keeper's command loop), and works through that folder's descriptor (a snapshot keeps the chain of folders open while it walks
the sorted paths) (`openat`, `renameat`, `unlinkat`, `symlinkat`), so a
folder swapped for a symlink cannot lead a read or a write outside. A path with a `..` part, an absolute path,
or a `.git` part is refused before anything is opened. Files the agent changed outside the root (`/tmp`,
`~/.zshrc`) are not in any checkpoint; the panel only knows the root.

## When a checkpoint is taken

| Moment | State kind | Event |
|---|---|---|
| Right before the keeper hands a turn to the agent (`_send_now`, before `send_turn`: a new message or a queued one; the only place that sees the folder before the agent does) | `before` | `checkpoint.created {checkpoint_id, files, note?, skipped?}` with the turn's `turn_id`, logged once `send_turn` has returned the id |
| When that turn ends (`turn.ended` of any status, or the agent going down mid-turn) | `after` | `changes.updated {cause: turn, checkpoint_id, files[], more?}` with the turn's `turn_id`; `files` is empty when the turn left the folder as it found it, so the footer says nothing instead of counting the tools' edits |
| Right before a restore writes anything | `pre` (the recovery checkpoint) | `checkpoint.created {note: "Saved before a restore"}` with no turn, logged before any file changes |
| Right after a restore | `restored` | `changes.updated {cause: restore, checkpoint_id}`, then `checkpoint.restored {checkpoint_id, files, by?, undo_id}` |

Per tool call was rejected: the agent runs its own tools, and the keeper sees a tool's start only after the
harness began it. A steer adds to the turn in progress and takes no checkpoint. A turn the agent starts on its own
(no `send_turn`) has no `before`, so its changes count as made outside a turn (below). A send that fails to
start a turn drops its snapshot.

**Segments.** Two states in a row make a segment, and each segment is one of three kinds. The restore rules
read them:

| From, to | Kind |
|---|---|
| `before` of turn T, `after` of turn T | **turn**: the agent's doing |
| anything, `restored` | **restore**: a restore's doing (it checked the folder against the state before it) |
| anything else (`after` then `before`: the time between turns; a `before` with no `after` because the keeper died; a skipped snapshot) | **outside**: someone else's doing, as far as the store can tell |

## The time budget, and very large folders

The snapshot before a turn delays the turn, so it is budgeted:

| Limit | Value | When it is passed |
|---|---|---|
| Files in the folder | `MAX_FILES` 50,000 | skipped: "No checkpoint: this folder has more than 50,000 files." |
| Time for one snapshot | `BUDGET_S` 2 s | skipped: "No checkpoint: reading this folder took longer than 2 s. The next turn tries again." |
| New bytes to store in one snapshot | `MAX_NEW_BYTES` 512 MiB | skipped, same kind of note |

A snapshot reuses the last one's hash for every file whose size, `mtime_ns`, `ctime_ns` and inode are unchanged,
unless its `mtime` is within 2 s of when that snapshot was taken (a write in the same instant as a read). So
only the first snapshot of a session reads every file. Work a skipped snapshot finished (hashes, stored objects)
is kept in a stat cache, so a first snapshot that runs out of time makes the next one faster, and it usually
succeeds.

A skipped `before` still logs `checkpoint.created` with `skipped: true` and the note; the turn footer shows the
note in place of Restore. A restore to an earlier checkpoint whose plan touches a file changed during a turn
with no checkpoint is refused, because that change counts as made outside a turn.

The diffs at the end of a turn are budgeted too: 1 s, the first 200 changed files (path order), `DIFF_MAX_CHARS`
8,000 and 300 lines per file, 48,000 characters for the whole event, and at most 1,000 files listed (`more`
counts the rest). A file whose diff was not made still has its `+N −M` while the 1 s lasts: an exact count when
both sides are under 5,000 lines, else a count of lines that appear more often on one side than the other. Once
the second is spent, or for a file over 4 MiB, nothing more is read: the file is listed without counts. A file
with no diff says why in `no_diff`: `budget` (the time or file budget ran out), `long` (over the per-file cut),
or `secret` (below).

A diff leaves the machine (the keeper's log, the hub's stream), so it goes through the same secret redaction as
message text (`_redact_secrets`). A file whose name says it holds secrets (`.env` and `.env.*`, `.envrc`, `*.pem`,
`*.key` and other key files, `id_*`, `credentials*`, `.netrc` and the like: `secret_name`) never has a diff, nor
does one where the redaction found anything, nor one whose diff adds or removes a line that looks like it sets a
secret (`*SECRET*=`, `*_TOKEN=`, `*PASSWORD*=`, `*API_KEY=`, `*PRIVATE_KEY=` in any case, or a URL with
`user:pass@`): all get `no_diff: secret` and keep their `+N −M`, and the panel says
"Diff not shown for this file". The stored file contents are never redacted: they are what a restore writes back.

**Added, or appeared.** A path in `after` with no entry in `before` is an add. It is `unsure: true` unless the
removal rule would let a restore to `before` remove it. The panel calls a sure add "Added" and an unsure one
"Appeared".

## How it is stored and pruned

`~/.swe/data/checkpoints/<session slug>/` (the slug of `protocol.key_slug`, 0700):

| File | Holds |
|---|---|
| `objects/ab/<sha256>` | one file's content, zlib level 1, written to a temporary name, fsynced and renamed |
| `states/<n>.json.z` | one state: kind, checkpoint id, turn id, time, and the entries (zlib), fsynced |
| `cache.json.z` | the stat cache of the last snapshot, finished or not |
| `restore.json` | the restore journal, only while a restore runs |

Pruning runs after each new state, never during a turn's start:

- a session keeps its newest `MAX_STATES` (100) states, and none older than `MAX_AGE_S` (30 days);
- objects no state and no cache names are removed every tenth state, and whenever states were dropped;
- other sessions' folders are swept only when a keeper starts (after its own recovery), never after a state: a
  folder whose newest state is older than 30 days is removed, and while all sessions together hold more than
  `MAX_TOTAL_BYTES` (4 GiB) the folders used least recently go first. The starting keeper's own folder, a folder
  whose session may have a running keeper and a folder with a journal are never removed. The sweep looks at
  `data/remote/keepers/<slug>/` without taking that keeper's lock (so a keeper starting at that moment never finds
  it taken): the pid in `keeper.json` is a live process, or the lock file was touched in the last ten minutes (a
  keeper starting before it wrote `keeper.json`). When unsure, it keeps the folder.

A restore to a pruned checkpoint is refused: "That checkpoint was removed to save space."

`remote.checkpoints: false` in config.json turns snapshots off for new keepers (a keeper reads it at start): the
keeper takes no snapshot and refuses a restore ("This session takes no checkpoints."). It still opens the store,
so a restore left unfinished before the setting changed is rolled back (below) whatever the setting says.

## What a restore does

A restore to checkpoint C (`before` of turn T, or a `pre`) runs in the keeper's command loop, so no turn can
start while it runs.

1. **Refuse while a turn is open, or while a request waits.** The keeper refuses whatever the client shows. A
   turn that ended a moment before, whose end the keeper's loop has not handled yet, gets its `after` snapshot
   first, so its changes count as the turn's.
2. **Refuse an unknown, skipped or pruned checkpoint**, and a stale view: the command carries `at`, the `seq` of
   the newest checkpoint or change event the client had when it drew the confirm. If the keeper has logged a
   newer one (a turn ran, another device restored), it refuses: "The files changed since you looked. Nothing
   was restored; look again." The command may also carry `files`, the number of files the client listed (the
   kept ones of step 4 included); when given, a different count is refused the same way.
3. **Take the `pre` snapshot P** of the folder as it is now (the full snapshot, not budgeted).
4. **Plan.** The paths to restore are those changed in any **turn** or **restore** segment after C whose entry
   in C differs from P. For each: put back C's entry, remove the file (C had none), or bring back the file (P
   has none). A file C had none of is removed only under the removal rule above. Otherwise it is **kept**, and
   the result names it with the reason, never claiming it existed before: "Kept .env: the checkpoint did not look
   there, so the restore cannot be sure the agent made it.", "Kept vend.txt: its dates say it may be older than
   the checkpoint, so ...", or "Kept new.txt: could not tell when it was made, so ...". A plan left with
   nothing but kept files says so: "Nothing to restore: every file it would change is one it keeps." The confirm
   lists kept files under the same phrase ("the restore cannot be sure the agent made them").
5. **Refuse on conflict**, listing up to ten paths and a count of the rest:
   - a planned path changed in an **outside** segment after C (between turns, during a turn with no
     checkpoint, or since the last turn ended): "changed outside the agent's turns";
   - a planned path whose content in C is not stored (`big`);
   - a planned path that is now a folder, or whose parent is now a symlink or a file, or that differs from P when
     looked at once more. Each is said as it is, without claiming who changed it: "d was a link at that checkpoint
     and is now a folder", "a folder on the way to x is now a link or a file, so a restore cannot reach it
     safely", "x changed while the restore was being prepared. Look again."
   Paths changed only outside turns are not in the plan, and a restore leaves them alone. An empty plan is refused
   too: "Nothing to restore: the files already match that checkpoint.", with the kept files named after it when
   keeping them is why it is empty.
6. **Write the journal** (`restore.json`, fsynced): the target, P's id, the restore's command id, and for each
   path its entry in P, its entry in C, and the temporary name it will use.
7. **Stage**: every new file is written in full beside its target (`.swe-restore-<id>-<n>`, `O_EXCL`,
   `O_NOFOLLOW`), its bits set with `fchmod`, fsynced. Folders a path needs are made and recorded in the journal.
8. **Apply**, removals first, then the renames: for each path the keeper looks at the disk once more (`lstat`,
   and the content's hash when it is a file) and requires P's entry; then `renameat` (atomic per file) or
   `unlinkat`.
9. **Commit**: look at every planned path once more and require C's entry; the `restored` state is P with those
   paths' entries, as just looked at, put in (not a new snapshot of the whole folder); save it. The keeper then
   logs the events and deletes the journal.

**Failure half way.** Any error from staging to saving the `restored` state (a full disk, a permission, a file
that changed in the moment between its check and its rename, a path that is not as step 9 requires) rolls back
at once: every path the restore already changed, and that still holds
what the restore wrote, is put back to its entry in P, temporary files and folders it made are removed, the journal is deleted, and the command's result
says "Nothing was restored: <why>". A path that changed under the restore itself is left as it is and named. A
path the rollback cannot write (a full disk) keeps the journal: the next restore refuses until the rollback has
been tried again and succeeded, and the next keeper start tries it too. Every small file the store writes is
written in full (a short write is continued, never taken for the whole), renamed into place, and its folder
synced, so the journal's name survives a power loss before any working file changes. In the working folder, every
folder whose entries a restore or a rollback changes is synced too: after a rename or removal, and after making a
folder a restored file needs. A journal that cannot be
synced restores nothing; for the store's other files the folder sync is best effort, since the file is already in
place and its row already counts.

**Crash half way.** A keeper that dies with a journal on disk leaves the rollback to the next keeper of the
session, before it starts the agent; a journal kept by a rollback that could not write is tried again the same
way before each turn and each restore. For each path, one that has C's entry gets P's back, one that has P's is
left, one that has neither is left and named. A path it cannot write keeps the journal for the next try. Then the
journal goes and an `error` event (`restore_interrupted`, not fatal) says "A restore did not finish. The files
were put back as they were before it." The command gets the same sentence as a failed `command.result`, so the
hub's reconcile never calls it lost.

The journal stays after the commit until the keeper has logged the restore's `changes.updated`,
`checkpoint.restored` and `command.result`, and the log has synced them to disk (`EventLog.flush()` says whether
it did); only then does it go. A journal whose restore saved its own `restored` state (the row names P as `of`)
therefore means the restore finished and its outcome may not be on disk: its keeper stopped first, or its log
could not save it. The next recovery (at keeper start, or before the next turn or restore) logs whichever of those
three events the log lacks (with `undo_id` and the command id), and removes the journal once they are synced. It
says "A restore finished, and its keeper stopped or could not save its outcome before closing its record: N files
restored." When the log already held all three (the keeper stopped between logging them and removing the journal),
the journal just goes, and nothing is said. P itself is logged (`checkpoint.created`)
before any file changes, so Undo is offered after any recovery.

A rollback never runs once the store holds another state saved after P (a rollback that could not write kept the
journal, and a turn has run since): it would undo that turn's work too. The journal goes, the files stay as they
are, and the note says so, naming the files still as the restore wrote them: "A restore did not finish, and the
folder has been worked on since, so it was not undone: the files are left as they are."

A rollback that cannot write a path makes the result say so from its first words, with the version each such
path holds: "The restore failed part way: Input/output error. a.txt has the checkpoint's version; the rest is as
it was. The rollback could not write it back; it is tried again before the next turn or restore." A rollback write
that fails removes its own temporary copy, so trying again on a full disk never leaves one more each time. A path someone else changed during
the restore is named as such: "Left as someone else changed it during the restore: notes.md." A keeper that
dies once the journal is written leaves the command's true result to the next keeper, from the journal. One that
dies after its "accepted" receipt but before the journal is written leaves no journal, and nothing has changed:
the hub's reconcile (G31) then answers "lost when the session's keeper stopped; send it again", which is true
there.

**Undo.** The `pre` state is a checkpoint like the others: `checkpoint.restored` carries its id as `undo_id`, and
a restore to it puts back what the restore changed, under the same rules.

**Conversation.** A restore puts back files only. The agent's conversation still holds the turns after C; the
confirm says so. Rolling back the conversation as well, where an adapter declares `rollback`, is left for later.

## The command

`POST /v1/sessions/{key}/restore {checkpoint_id, at, files?, command_id}`. The keeper's op is `restore`
(`checkpoint_id`, `at`, `files`, `device`).

| Answer | When |
|---|---|
| 200 `{ok, receipt: "accepted", command_id}`, then `command.result {op: "restore", ok}` on the stream | the keeper took it; the result says whether it worked |
| 200 `{ok, duplicate: true, receipt}` | the same `command_id` again: the stored answer, never a second restore (a refused one is refused again with its sentence) |
| 409 `restore_refused` with the keeper's sentence | refused before anything was written (every rule in steps 1, 2 and 5) |
| 409 `control_failed` "the session is not running" | no keeper answers |
| 409 `machine_offline` | a satellite's session while that machine is asleep: never held for later |
| 202 `{receipt: "queued"}` | a satellite's session: the hub stored it and put it on that machine's stream; the result comes as `command.result` (a refusal included, with the same sentence) |

`/v1/status` lists `checkpoint_restore` in `features`; the client offers Restore only then.

A restore is a command in the keeper's log like any other: its receipt is fsynced before it acts, and the id is
remembered (`_seen`, rebuilt at start from the last 64 MiB of the log, the same bound as the rest of the
rebuild), so a repeat answers `duplicate`. On a satellite `agent.py` carries it
under `_KEPT_OPS["restore"]`; it is not in `HELD_OPS` (nor `runtime.REDELIVERED_OPS`), so a hub that restarted
before delivering it fails it, and a satellite reading it more than `KEPT_FRESH_S` late refuses it.

## States

| State | What the person sees | What the keeper does | Test |
|---|---|---|---|
| A turn is running (or a request waits) | the footer of a finished turn shows Restore off, "Wait for the turn to end" | refuses `busy` | `test_restore_refused_while_turn_open`, `restore.test.tsx` |
| Idle | Restore, the confirm with the file list, then "Restored 3 files" | restores | `test_restore_roundtrip_*` |
| Agent parked or down, keeper up | the same as idle (files only, no agent needed) | restores | `test_restore_with_agent_parked` |
| Keeper down (process gone) | the hub's 409 "the session is not running" | nothing | `test_restore_route_keeper_down` |
| Keeper dies mid-restore | after the next start: the files as before, and the `restore_interrupted` note | rolls back from the journal | `test_crash_mid_restore_rolls_back` |
| Hub restarts mid-restore | the result arrives on the replay | finishes; the result is in its log | keeper-owned, nothing to add |
| Satellite awake | as idle, the result arriving as `command.result` | restores on the satellite | `test_restore_forwarded_to_satellite` |
| Satellite asleep | "that machine is asleep; this needs it awake" | nothing: not held | `test_restore_not_held_for_sleeping_machine` |
| Two devices press Restore | the first restores; the second gets "The files changed since you looked" | the second's `at` is stale | `test_two_devices_second_refused` |
| The same command sent twice | the first's answer | `duplicate` | `test_restore_duplicate_id_restores_once` |
| A file changed since the turn ended | "Nothing was restored: 1 file changed outside the agent's turns: notes.md" | refuses | `test_restore_refused_file_changed_since` |
| Connection not live, or catching up | Restore off with the connection's reason | nothing sent | `restore.test.tsx` |
| Folder too large | the footer note "No checkpoint: ..." | snapshot skipped | `test_skipped_when_too_many_files` |

## Client

**Change sets.** The reducer keeps every `changes.updated` as a change set (`session.changeSets`, by `seq`), from
the stream, a snapshot's `messages[]` and older pages. `session.changes` stays the last one, as G9 says.

**The plan the confirm shows** (`features/checkpoints/plan.ts`): for checkpoint C at `seq` s, the change sets
after s in order; per path the first set's `from` and the last's `to`; a path whose `from` and `to` agree is left
out (the agent changed it back); a path whose `from` differs from the `to` of the set before it changed between
turns and is shown as a conflict, with Restore off. A file only the checkpoint's own turn touched, added `unsure`,
is listed as kept (that doubt was judged against this checkpoint); an `unsure` add from a later turn is listed as
"Remove if new" and the keeper decides. `big` says either side of one change set was too large, so it turns Restore
off only for a file one change set touched; otherwise the keeper, which has both ends, decides. Undo pairs a
restore's change set with its `checkpoint.restored` by their shared command id. The keeper decides with the full picture, and refuses
whatever the client could not see (a change since the last turn ended).

Restore is offered on a finished turn's footer when: the hub lists `checkpoint_restore`; the turn has a
checkpoint that was not skipped and is in the loaded timeline (so every later change set is too); its change set
says what each file held (`from`, `to`); no turn is open; the connection is live and caught up; the row is not
read-only. A plan with nothing to change (every file kept, or already back) shows why in place of the button. An
unsure add is listed as kept in the confirm, not as a file to remove. A skipped checkpoint heads its run
"Checkpoint skipped: <why>".

**Two presses** (G13's rule): the first press opens the confirm, which names every file that will change ("Put
back", "Remove", "Bring back"), says that the conversation stays, and keeps its Restore button off for
`SETTLE_MS` (500 ms), shown as a state; only a press of its own counts (`press.ts`). The second press posts once
(a ref and an in-flight check), with `at` and `files`; the button then says "Restoring…" until the result or the
refusal (a rejected receipt alone counts as one), which the confirm shows in place: the keeper's own note (so kept files are named), or after 90 s with no
result, "The restore has not reported back", never a wait for ever. A reconnect while it waits for the result catches up through a snapshot, which carries no command results: each
catch-up then asks the hub for the command (`GET .../commands/{id}`, G31) and shows its stored result. A new
change set while the confirm is open closes it ("The files
changed while you were looking"), so a press never confirms a list the person did not read.

**Untrusted text.** Paths and diff lines are text, never markup. The tree shows at most 1,000 files; a path is
cut at 300 characters in a label (the full path in its accessible name); a diff is cut at 300 lines and 6,000
characters (G12's cut); the confirm lists at most 50 paths and the count of the rest.

**Layout.** At 1024 px and wider the panel opens on the right of the timeline (resizable no, closable yes); below
that it is a sheet over the page, with its own close button and Escape. Design tokens only, System, Dark and
Light, reduced motion honoured, keyboard reachable (the tree is a list of buttons, arrows move between files),
mono only for paths and diff lines.

## Limits

1. **Edits during a turn by someone else count as the agent's.** A file the person changes while the agent
   works (an approval waiting, say) is in the turn's segment.
2. **Background processes.** A process the agent left running can write while a restore runs. Each file is
   checked right before its rename, which narrows the window to that moment.
3. **Ignored files** (by git or `SKIP_DIRS`) and files outside the root are never in a checkpoint.
4. **Empty folders** a restore leaves behind are not removed.
5. **Turns with no checkpoint** (skipped, or begun by the agent) block restores past them on the files they
   changed.
6. **Conversation rollback** is not done.
7. **A chmod-only change** shows "+0 −0" in the panel (the mode is restored all the same).
8. **A volume mounted inside the folder** is not in a checkpoint: it is never entered, and a restore never
   touches it.
9. **A keeper killed between a restore's commit and its events** loses the result's "Kept ..." note; the next
   keeper still logs the restore, its Undo and an ok result.

## Verification

See the PR for the run: Python tests (`tests/test_remote_checkpoints*.py`), the web tests, the end-to-end run
against a real hub with the fake adapter editing a throwaway folder, and the screenshots.
