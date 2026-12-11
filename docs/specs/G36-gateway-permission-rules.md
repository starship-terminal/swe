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
entries only, never a server the harness reaches some other way. A service
is one warp-gate serves: a hub entry with `"shared": true`.

### Per-server mode: an entry `S` at `/mcp/S`

warp-gate passes everything through, so each grant names `S`'s own tools.

| reads | writes | Grant |
|---|---|---|
| allow | allow | every tool of `S` |
| allow | off | every tool of `S` (warp-gate refuses every write and every tool it cannot tell) |
| off | allow | every tool of `S` (the same, the other way round) |
| allow | ask | each read of `S`, by name |
| ask | allow | each write of `S`, by name |
| anything else | | none |

### Single mode: the one `warp-gate` entry at `/mcp`

One entry reaches every service, so a grant on a meta-tool must hold for
every service that is on.

| Tool | Granted when |
|---|---|
| `list_services`, `search_tools`, `get_tool_schemas` | any service that is on has `allow` for reads or writes. They read warp-gate's own index and never call a service. |
| `call_read_tool` | no service that is on has reads `ask`, and one has reads `allow`. It runs reads only. |
| `call_tool` | no service that is on has `ask` for either kind, and one has an `allow`. It runs any tool. |
| a listed `<id>__<tool>` | the service is `listed`, the tool's kind is `allow`, and the name is one warp-gate lists: not longer than 64 characters, not shared by two pairs (warp-gate's clash rule), not a meta-tool's name. |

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

Claude Code and Devin replace any character outside `A-Z a-z 0-9 _ -` in
a server or tool name with `_`; sync does the same when it builds a rule.
Claude Code skips an `mcp__` rule with parentheses, and sync never makes
one.

Left out of this milestone, with the reason:

| Harness | Why |
|---|---|
| opencode | v2 replaced `permission` with an ordered `permissions` array; which rule wins a tie is not documented. Follow-up. |
| Kilo | `permission` object with `{server}_{tool}` keys; how it writes a `-` in a server name is not documented. Follow-up. |
| Cursor | `permissions.allow` in `~/.cursor/cli-config.json` with `Mcp(server:tool)`; the reference page could not be read to confirm. Follow-up. |
| Cline | `autoApprove` in the server entry; the docs show only an empty list. Follow-up. |
| Gemini (Antigravity) | rules live in `~/.gemini/antigravity-cli/settings.json` as `mcp(server/tool)`, and swe's Antigravity MCP path itself needs checking first. Follow-up. |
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

The ledger saves only after the harness file is written. A crash between
the two leaves a rule sync wrote but did not record, which then reads as
the user's: the safe side.

## When it runs

At the end of each target's turn in `swe mcp sync <hub>`, `--gateway-only`
included, whatever `--only` or `--except` narrowed: the grants depend only
on the gateway settings and on the entries the file holds after the run.
A `--dry-run` works the rules out from the planned file and writes nothing.
A sync from a harness never touches rules.

A file sync cannot write (missing parent folder is created; a read-only
file, such as a home-manager link into `/nix/store`) is left alone. The
run names the file and the rules it would have written, so they can go
into the dotfiles by hand.

## Report

`swe mcp sync --json` gains `permissions` on each target row:

```json
{"added": ["mcp__warp-gate__call_read_tool"], "removed": [],
 "unwritable": null, "unindexed": ["pd__wispr"]}
```

`unwritable` is the file's path when it could not be written (then
`added` and `removed` say what was not done). The text output adds one part
per target, such as `2 allow rules added, 1 removed`.

## Rules the state-matrix test checks

`tests/test_mcp_permission_matrix.py` runs every combination of reads and
writes (`allow`, `ask`, `off`, unset, a wrong word) for two services, both
modes, `listed` or not, indexed or not, every harness format and each
starting state of the file (no rules, rules sync wrote, the same rules
written by hand, rules for another server). After each run:

1. No tool whose kind is `ask` for its service is allowed by a rule sync
   wrote, through any path (a whole-entry rule, a meta-tool or a name).
2. Every tool whose kind is `allow` has a rule, when its kind can be told.
3. Every rule the user wrote is still there, unchanged and in order.
4. Every rule sync wrote is in the ledger, and every ledger rule is in the
   file.
5. A second run changes nothing.
6. Changing a setting back to the start and syncing gives back the
   starting file.
