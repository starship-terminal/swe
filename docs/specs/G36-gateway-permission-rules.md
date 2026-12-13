# G36: harness allow rules from warp-gate's read and write permissions

warp-gate's G19 gave every service two settings in `~/.swe/mcp.json`:

```json
"gateway": {"services": {"pd__wispr": {"reads": "allow", "writes": "ask"}}}
```

Each is `allow`, `ask` or `off`; reads default to `allow`, writes to `ask`.
warp-gate enforces `off` itself (the tools are not offered and a call is
refused). `allow` versus `ask` is data for swe: until now nothing used it,
so `writes: allow` still prompted in every harness. This milestone makes
`swe mcp sync` write each harness's own allow rules from those settings.

The warp-gate side is `docs/specs/G15-remote-catalogue.md`, sections "G19"
and "As built in G19", in the warp-gate repo.

## What sync grants

A grant is "this harness entry's tool runs without a prompt". Sync works
out the grants from what the harness file holds after the run: gateway
entries only, never a server the harness reaches some other way. An entry
still at another port than `gateway.port` (a narrowed or older run kept
it) gets no grant until a sync moves it: the settings were read for the
gateway at that port. A service is one warp-gate serves: a hub entry with
`"shared": true`.

### Per-server mode: an entry `S` at `/mcp/S`

warp-gate passes everything through, so each grant names `S`'s own tools.

| reads | writes | Grant |
|---|---|---|
| allow | allow | every tool of `S` |
| allow | ask or off | each read of `S`, by name |
| ask or off | allow | each write of `S`, by name |
| anything else | | none |

With the other kind `off`, a whole-entry rule would be safe through
warp-gate, which refuses that kind. It is still written tool by tool:
Claude Code's rules are global, so a project's own `.mcp.json` server by
the same name, run directly, would match `mcp__S__*` too.

### Single mode: the one `warp-gate` entry at `/mcp`

One entry reaches every service, so a grant on a meta-tool must hold for
every service that is on.

| Tool | Granted when |
|---|---|
| `list_services`, `search_tools`, `get_tool_schemas` | any service that is on has `allow` for reads or writes. They read warp-gate's own index and never call a service. |
| `call_read_tool` | no service that is on has reads `ask`, and one has reads `allow`. It runs reads only. |
| `call_tool` | never. It runs any tool of any service, and a service added later (`warp-gate add`) is served at once with writes `ask` by default, so a rule written for today's services would let the new one's writes run unasked until the next sync. |
| a listed `<id>__<tool>` | the service is `listed`, the tool's kind is `allow`, and the name is one warp-gate lists: not longer than 64 characters, not shared by two pairs (warp-gate's clash rule), not a meta-tool's name. |

`call_read_tool` keeps a smaller window of the same kind: it is granted
while no service asks about reads, and a change made outside swe (`warp-gate
set <id> --reads=ask`, or sharing a service whose stored reads are `ask`)
takes effect for it only at the next hub sync. A new service's reads
default to `allow`, so adding one opens no window.

`ask` writes nothing, and so does a service with no setting stored (reads
`allow` still applies by default, exactly as warp-gate reads it). Only the
exact words count; any other value reads as the default, as in warp-gate.

### A tool's kind

From `warp-gate tools <id> --json`: a row with `read_only: true` is a
read, any other row a write. That is warp-gate's own rule (the tool's
`readOnlyHint` or the catalogue's `read_only_tools`). Sync asks only when
it needs names: a per-server service with one kind `allow` and the other
`ask`, or a listed service. With no index, a stale one, or no warp-gate on
`PATH`, that service gets no per-tool grant and the run names it (build
the index with `warp-gate tools <id> --refresh`). The careful side is a
prompt, never an allow.

## Harness formats

Each format was read from the harness's own docs (2026-12-11).

| Harness | File | Whole entry | One tool | Source |
|---|---|---|---|---|
| Claude Code | `~/.claude/settings.json`, `permissions.allow` | `mcp__<entry>__*` | `mcp__<entry>__<tool>` | code.claude.com/docs/en/permissions, "MCP" |
| Devin | `~/.config/devin/config.json`, `permissions.allow` | `mcp__<entry>__*` | `mcp__<entry>__<tool>` | docs.devin.ai/cli/reference/permissions |
| Codex | `~/.codex/config.toml`, in `[mcp_servers.<entry>]` | `default_tools_approval_mode = "approve"` | `[mcp_servers.<entry>.tools.<tool>]` `approval_mode = "approve"` | learn.chatgpt.com/docs/extend/mcp, the `chrome_devtools` example |
| Cursor CLI | `~/.cursor/cli-config.json`, `permissions.allow` | `Mcp(<entry>:*)` | `Mcp(<entry>:<tool>)` | the `cursor-agent` 2026.12.10 bundle, read 2026-12-11 (its docs page now redirects elsewhere) |

Claude Code and Devin replace any character outside `A-Z a-z 0-9 _ -` in
a server or tool name with `_`; sync does the same when it builds a rule.
Claude Code skips an `mcp__` rule with parentheses, and sync never makes
one.

Names can meet: `a.b` and `a_b` spell the same rule, and an entry or tool
name may hold `__` (entry `pd` with tool `wispr__x` and entry `pd__wispr`
with tool `x` are both `mcp__pd__wispr__x`; `mcp__pd__*` matches both). A
rule is dropped when it could match a tool sync knows and does not grant,
or any name under another entry the harness holds whose tools sync does
not know. Codex keeps its keys inside the server's own table, so its
names never meet.

### Cursor CLI

Read from the installed `cursor-agent` (2026.12.10-878bda3), its
permissions service and config schema, and checked by running it against
a throwaway `CURSOR_CONFIG_DIR`:

- The CLI reads `cli-config.json` from `$CURSOR_CONFIG_DIR`, else
  `$XDG_CONFIG_HOME/cursor`, else `~/.cursor`. Sync always writes
  `~/.cursor/cli-config.json`, beside the `~/.cursor/mcp.json` it writes:
  a path that moved with the environment would let one run leave rules in
  a file the ledger no longer names. With either variable set, the CLI
  reads its rules elsewhere and its tools prompt.
- Its schema needs `permissions.allow` and `permissions.deny`, so a
  `permissions` sync makes holds both (a `deny` of `null` becomes `[]`;
  any other `deny` that is not a list leaves the file alone, named as
  unwritable), and an `allow` sync emptied stays `[]`. A file sync creates
  holds only `permissions`; the CLI fills in its own defaults on its next
  start and keeps the rules (checked). When sync takes its last rule out of
  a file that holds nothing else (`{"permissions": {"allow": [], "deny":
  []}}`), the file is left as `{}`, which the CLI treats the same. The file
  also holds the CLI's sign-in, so a new one is private.
- A rule is `Mcp(<server>:<tool>)`, split at the first `:`. Each half is
  trimmed and lowercased, `*` is the only wildcard and the match is
  anchored. `<server>` is the key in `~/.cursor/mcp.json` as it is, with
  any `::mcpScope:` suffix cut off.
- With no rule an MCP tool prompts (`approvalMode: "allowlist"`, the
  default). `approvalMode: "unrestricted"` (what `--force` turns on) runs
  every tool and makes the rules moot. A deny rule always wins. A
  project's `.cursor/cli.json` `allow` list replaces this one.
- "Always allow" in a prompt appends `Mcp(<server>:<tool>)` to the same
  list, trimmed and lowercased. Sync keeps the entry's and tool's own
  case; the two match the same calls, and a tool sync already allows
  never prompts, so its click never comes up.
- The Cursor app does not read `cli-config.json`; it keeps its own
  approvals. Sync writes the CLI's rules only.
- The CLI also reads `~/.claude/settings.json`, but takes no `mcp__`
  allow rule from it (only hook matchers), so Claude Code's rules do not
  reach it.

Names meet by case: `Mcp(api:*)` also matches an entry `API`. A rule is
dropped when it could match a tool sync knows and does not grant, or any
tool of another held entry, with tools sync does not know, that Cursor
reads as the same server. A name Cursor cannot match exactly gets no rule:
empty, longer than 256 characters, holding `:`, `*` or a control
character, with space at either end, or outside ASCII. The CLI's own rule
builder refuses empty, long, `:` and `*`; the rest is sync's own care:
JS `trim` and `toLowerCase` (Unicode 17 in that build) differ from
Python's on U+FEFF and on case pairs newer than Python's tables.

### Left out, with the reason

Checked against the installed binaries and their docs on 2026-12-11.

| Harness | Why |
|---|---|
| opencode (v2.5.1) | Every agent starts from a `*: allow` rule, so an MCP tool with no rule runs without a prompt: allow rules change nothing, and `ask` could only be kept by writing ask rules, which this design does not do ("ask writes nothing"). The rest is settled: `permission` (v1 object, still read) and `permissions` (v2 array of `{action, resource, effect}`) are merged in that order, the last matching rule wins, and an MCP tool's action is `<server>_<tool>` with characters outside `A-Z a-z 0-9 _ -` made `_` (so `a_*` also matches server `a_b`'s tools). An agent's own block comes after the top-level rules and wins, and a top-level allow would also undo a user's `tools: {"*": false}`. |
| Kilo (7.8.40) | The same engine as opencode v1: its `code` agent starts from `*: allow`, so MCP tools run without a prompt. Only the `permission` object is read (a `permissions` array makes the config invalid). A `-` in a server name stays `-` (`pd-api_get_item`). Its `plan` and `ask` agents add `<server>_*: ask` after the top-level rules, which a top-level allow cannot beat. |
| Cline (CLI 3.0.76) | The CLI drops `autoApprove` when it parses a server entry, and approves every tool by default; its only switch is the global `toolAutoApprove`. The VS Code extension, which the docs say reads `autoApprove` (exact names, no wildcard), is not installed here to check. |
| Gemini (Antigravity) | swe now writes Antigravity's MCP servers to `~/.gemini/config/mcp_config.json`, the path it reads since its October 2026 move (it was `~/.gemini/antigravity/mcp_config.json`). The `agy` CLI's rules are documented (`permissions.allow` in `~/.gemini/antigravity-cli/settings.json`, `mcp(<server>/<tool>)` or `mcp(<server>/*)`, MCP tools ask by default, deny over ask over allow), but how a name with `-`, `.` or `/` is matched is not, and the app keeps its own rules elsewhere. Check the escaping against the real `agy` first. |
| Copilot | approvals are stored per project folder only. |
| Factory Droid | approvals are kept by `droid mcp permissions`, not in a file swe writes. |
| Claude Desktop, Windsurf, LM Studio | no per-tool approval in their files. |

## Ownership

Sync keeps a ledger of the rules it wrote, per harness, in
`~/.swe/data/mcp-permissions.json` (`data/` is never committed):

```json
{"schema": 1, "harnesses": {"claude": ["mcp__warp-gate__call_read_tool"]}}
```

Codex entries are `<entry>` for the whole entry and `<entry>\t<tool>` for
one tool.

On each run, per harness, with `want` the rules the grants give, `held`
the rules the file holds and `ours` the ledger's:

- Add `want - held`, and record each as ours.
- Remove `ours - want` from the file, and from the ledger.
- A rule in `want` that the file already held and that is not ours stays
  the user's: sync never records it, so a later change never removes it.
- A rule in the ledger the file no longer holds is dropped from the ledger.
- Codex: a key holding a value other than `"approve"` is the user's; sync
  neither changes nor records it.

Before a run adds a rule, the ledger records it; after the write, the
ledger holds what sync owns. A crash between the two leaves a ledger rule
the file lacks, which the next run drops (a ledger rule counts only while
the file holds it). The other order would leave an allow rule in the file
that no ledger names: it would read as the user's and never be removed.

A rule file that cannot be read (a half-edited `settings.json`) changes
nothing, and the ledger keeps what sync owned, so a later `ask` still
takes the old rule out.

A ledger that exists and cannot be read or parsed, or holds no
`harnesses` map of rule lists, stops a real run before it writes the harness it has
reached: read as empty, every rule sync wrote would pass for the user's
and stay, and the next record would replace the file and lose the other
harnesses' records. The run ends with the reason and what to do (fix the
file, or remove it to keep every rule in place as the user's own). No
ledger at all is an empty one. A dry run reads it leniently.

### Two syncs at once

A sync reads the hub, the ledger and every harness file at its start and
writes at its end, and a picker can sit open for minutes in between. A
change made meanwhile (a service shared with reads `ask`, `warp-gate set
<id> --reads=ask`) is followed by its own sync, which takes rules out.
The older run must not put them back from the hub it read earlier, so on
a real run each harness's rules are settled like this, under a lock
beside the ledger (`mcp-permissions.json.lock`, an `flock`):

1. Read the hub again (its settings and which services are shared) and
   the tool indexes. warp-gate owns a tool's kind and can change it (a
   read made a write) with the hub left as it is, so an index read at
   the run's start could put back a rule a newer sync took out for that
   tool. A real run reads the indexes here only, once per harness; a
   service whose index could not be read for one harness is not asked
   again in that run and gets no rule by name.
2. Read the ledger again. The copy from the run's start may lack a rule
   another run recorded since, and saving it would leave that rule in a
   file with no ledger naming it.
3. Read the harness file again, strictly. When the run changes no entry
   of this harness, work from the entries it holds now. The run will not
   save that file, so the entries stay as another run left them (a
   service added and shared meanwhile), and a rule fitted to the entries
   read at the start could cover a tool of an entry it never saw
   (`mcp__pd__*` beside a new `pd__wispr`). A file that cannot be read
   then (a half-made edit, bytes that do not decode) is not taken for an
   empty one, whether or not the run has entries to change: the entries
   read at the start may be older than what it holds, or none at all
   where the first read failed too. This harness's rules and their
   ledger records are left as they are, and the run reports the rule
   file as `unwritable`, as for a rule file that cannot be read. Nothing
   is recorded for a save that will be refused. When the run has an
   entry to write there, that save then stops the run, as it does for
   any harness file sync cannot read: `swe mcp sync` ends with the error
   and prints no `--json` document, the harnesses after it are not
   synced, and the ledger and the file are left as they were, so the
   next run on a readable file settles the rules. A file that reads
   here and stops reading before the save a moment later is refused by
   the save in the same way. By then the rules were settled as for a
   readable file, so a rule file of its own may already be changed and
   a planned rule recorded: no record is lost, and a recorded rule the
   file turns out not to hold is dropped by the next run.
4. Codex only (it changes nothing after step 3's read, so it matters
   when the run does change an entry): drop from each entry
   the approval keys `config.toml` no longer holds for it. The run saves
   that file whole, so a key another run took out would go back in with
   the save. A key stays only when the entry carried it at the start and
   the file still holds the same one: one given since is not carried
   over, since it may belong to another server put under the name
   meanwhile, which this run's save replaces. A value other than
   `approve` that the file holds now (the user's `prompt`) is kept as it
   is, so the save does not undo it and sync writes no approval over it.
5. Work out the grants from that hub and those entries, change the
   rules, save the harness file where the run or an entry format changed
   it, and save the ledger.

The lock is held from step 1 to the end of step 5, so two runs settle a
harness one after the other. The later one has read whatever hub the
earlier one wrote its rules from, or a newer one, so the rules end as
the newest hub wants them once that hub's own sync has run. A dry run
takes no lock and reads nothing again: it writes nothing.

The entries an older run writes, when it has any to write, still come
from the hub and the harness file it read at its start (a stale
`/mcp/<name>` entry, a copy the newer run took out), and its save
replaces what the newer run wrote there. The rules then follow the
entries that save leaves and the hub as it reads now, so no rule is left
for a tool the hub asks about, and the next sync puts the entries right.

The record a run makes before its write (see "Ownership") only adds: a
rule the ledger held stays recorded until the write that takes it out
has gone through, so a save that fails leaves no rule without a record.

## When it runs

At the end of each target's turn in `swe mcp sync <hub>`, `--gateway-only`
included, whatever `--only` or `--except` narrowed: the grants depend only
on the gateway settings and on the entries the file holds after the run.
A `--dry-run` works the rules out from the planned file and writes nothing.
A sync from a harness never touches rules.

A missing rule file and its folder are created. A file sync cannot write
(a read-only file, such as a home-manager link into `/nix/store`, for
Claude Code's settings or Codex's `config.toml`) is left alone. The
run names the file and the rules it would have written, so they can go
into the dotfiles by hand.

A rule that could not be added only means a prompt. A rule sync wrote
that is wanted no longer and could not be taken out is different: it
still lets its tools run without the prompt the settings now ask for.
That run is not done:

- `swe mcp sync` marks the harness `!` in place of `✓`, says "still
  allowed without a prompt: <rules>", ends with "Not done." and what to
  do, and exits 1. The other harnesses are still synced. `--json` still
  prints its document.
- The web app's Warp-Gate page lists the harness under `failed` with
  that reason, so the strip keeps offering Finish the sync.
- The Mac app keeps the sync owed and names the file and the rules.

A dry run tried nothing, so it exits 0. A rule file that cannot be read
counts the same on a real run: sync cannot say the rule is gone.

Tool indexes are read side by side for every service that may need names
(one kind `allow` and the other not, or `listed`): each `warp-gate tools
<id> --json` takes about a sixth of a second. A dry run reads them once,
a real run once per harness with a rule format, when it settles that
harness's rules (see "Two syncs at once").

## Report

`swe mcp sync --json` gains `permissions` on each target row:

```json
{"added": ["mcp__warp-gate__call_read_tool"], "removed": [],
 "unwritable": null, "unindexed": ["pd__wispr"]}
```

`unwritable` is the file's path when it could not be written (then
`added` and `removed` say what was not done). With `unwritable` set and
`removed` not empty, those rules are still in the file and the command
exits 1 (see "When it runs"). The text output adds one part per target,
such as `2 allow rules added, 1 removed`.

## Rules the state-matrix test checks

`tests/test_mcp_permission_matrix.py` runs every combination of reads and
writes (`allow`, `ask`, `off`, unset, a wrong word) for two services, both
modes, `listed` or not, indexed or not, every harness format (Claude Code,
Devin, Codex, Cursor CLI, each checked with its own matcher written out
again in the test) and each starting state of the file: no rules; rules
the user wrote by hand, for another server, for a tool sync also grants
and for one it never grants; and, for Cursor, a server of the user's
named `API`, which Cursor reads as `api`. Rules sync wrote come from the
runs before. After each run:

1. No tool whose kind is `ask` for its service is allowed by a rule sync
   wrote, through any path (a whole-entry rule, a meta-tool or a name).
2. Every tool whose kind is `allow` has a rule, when its kind can be told.
3. Every rule the user wrote is still there, unchanged and in order.
4. Every rule sync wrote is in the ledger, and every ledger rule is in the
   file.
5. A second run changes nothing.
6. Changing a setting back to the start and syncing gives back the
   starting file.

`tests/test_mcp_permission_stale_sync.py` runs an older sync against a
newer change and its sync ("Two syncs at once"): each gateway mode, a
change that takes a grant away or gives one (a service shared, unshared,
its reads or writes changed), a stdio or a hosted service, the starting
files, the older hub's rules already written or not, and the newer sync
landing after the older run, between its two reads of the hub, after it
has read everything and before it writes, or before it. After both,
rules 1, 3 and 4 hold against the newer hub, and one more sync gives the
rules the newer hub gives when synced alone. A second test adds and
shares a service whose name starts with another's (`api__sub` beside
`api`) while the older run changes no entry: the whole-entry rule for
`api` must not come back.
