# swe JSON contracts

The app reads `swe` only through `--json`. Every response is the envelope
`{"schema": 1, "data": ...}`; `SweClient` decodes with
`.convertFromSnakeCase` and `.secondsSince1970` dates, and refuses a schema
other than 1. Each command below names the Swift type that decodes `data`
and the fixture that pins the shape. Fixtures live under
`app/mac/Tests/SWECoreTests/Fixtures/` and run through
`SweContractTests`.

| Command | `data` decodes to | Fixture |
|---|---|---|
| `swe list --json` · `swe list --scope=all --json` · `swe list --usage --json` | `HarnessList` → `[Harness]` | `swe-list-scope-all.json`, `swe-list-usage.json` |
| `swe harness star <name> --json` | `HarnessStateChange` | `swe-harness-star.json` |
| `swe harness archive <name> [why] --json` | `HarnessStateChange` (with `archived`) | `swe-harness-archive.json` |
| `swe edit <name> ... --json` | `HarnessEditResult` | `swe-edit.json` |
| `swe skills --json` | `SkillInventory` — each harness row also carries `mode` (`all` for a whole-folder link, `except`/`only` for a per-skill selection, `none` otherwise) and `enabled`/`disabled` (the shared folders a selection links and holds out); `state` gains `selection` for a folder of per-skill links. A shared skill row can carry `adopted_from` (the harness a swe init / `swe skills adopt` pass moved it out of) and `conflict` (true when a same-named private folder in a harness root holds different bytes — the copy adoption refused to merge); both keys are absent on a skill that was never adopted | `swe-skills.json` |
| `swe skills link|unlink ... --json` | `LinkReply` | `swe-skills-link.json`, `swe-skills-unlink.json` |
| `swe skills enable|disable <name> --harness=<h> --json` | `ToggleReply`: `{action, harness, skill, mode, enabled, changed, converted}` — `mode` is the root's selection after the call (`all`, `except`, `only`); `converted` when this call turned a whole-folder link or an unmanaged folder into a selection. Exits 1 with the reason on stderr when the toggle can't apply | |
| `swe skills sync --json` | `SyncReply`: `{action: "sync", roots: [{label, path, added, removed}]}` — one row per selection root whose links changed to match its record | |
| `swe skills adopt [<name>] [--all] [--dry-run] --json` | `AdoptReply`: `{action: "adopt", dry_run, adopted, deduped, conflicts, failed, held_off}` — `adopted` rows are `{name, from}` (the donor root's registry name), `deduped` `{name, harness}` (identical private copies folded into links), `conflicts` `{name, harnesses, detail}` (left where they sat, never merged), `failed` `{name, error}`, `held_off` `{harness, skills}` (roots that gained an off mark so the new shared skills stay invisible to them). Exits 1 when `failed` is non-empty | |
| `swe skills remove <name> --json` | `RemoveReply`: `{action: "remove", name, removed, links_dropped, private_left, backup}` — `links_dropped` the roots a per-skill link into the deleted folder was dropped from, `private_left` the roots still holding a real folder of the same name (the next adopt pass pulls those back), `backup` where the folder was copied before deletion. Exits 1 when no shared skill matches or the match is nested | |
| `swe skills usage <name> --json` | `{action: "usage", skill, tracked, calls, sessions, last_used, by_harness, unattributed}` — `tracked` is false with only `action`/`skill`/`tracked` when no usable search index exists (`swe session index --on`); `by_harness` is `{harness: calls}`; `unattributed` counts `Skill` calls indexed before the `skill` input key existed, which carry no name | |
| `swe init --check --json` | `InitCheck` — each harness row's `instructions` object also carries `target`, the canonical file init links to (the harness's own `AGENTS.<name>.md` when `targets.json` built it one, else the shared `AGENTS.md`). Also `account_sync` (`{instructions, skills, hooks, mcp}` booleans, null when config.json is unreadable) and `accounts` (`[{account, primitive, path, state, detail}]`, one row per extra-account target; an `mcp` row also has `name`, the server, or null for a row about the whole file, and `path` is the account's `.claude.json` or `config.toml`; `blocked` means that file could not be read or edited safely and was not written; `state` is the init vocabulary in its `would-` form plus `would-unlink`) and `account_notes` (why the account pass was skipped, empty when it ran) and `skills_adoption` (`{adopted, deduped, conflicts}` — the harness-only skills a real run would move into the shared tree, in `swe skills adopt`'s row shapes; null when the pass was off or could not run). `swe init --accounts [--check] --json` is `{account_sync, accounts, notes}` and exits 1 when `notes` is not empty | `swe-init-check.json` |
| `swe setup [--hub=<url>] [--apply] --json --non-interactive` | `SetupPreview`: `harness`, `mcp`, `skills`, then `instructions` (a preview) or `applied` (`--apply`, the `SetupOutcome`), and `hub`: `{can_clone, demo_url, cloned}`. `cloned` is null unless `--hub` cloned this run, else `{url, path, marketplaces, plugins, mcp}`: `marketplaces` is `[{harness, marketplace, error}]`; `plugins` is `[{harness, name, marketplace, skipped, error, retry}]`, one row per plugin a registered hub marketplace lists and harness that is not archived, installed when `skipped` and `error` are null (`skipped` is `"already installed"`, or `"not attempted: setup ran out of time"`); `retry` is the `swe plugins install <plugin>@<marketplace> --harness=<h>` command for a plugin left out (failed or not attempted), null otherwise; `mcp` is `[{harness, name, skipped, error, needs}]`, one row per `mcp.json` server and harness with a known MCP config that setup links into, synced when `skipped` and `error` are null. A server whose `${NAME}` has no value is skipped with `needs: [NAME]` and `skipped: "no value for NAME; set it with: swe mcp secret set NAME"`, and the others still sync; one the harness already has is skipped and left as it is. A row with an empty `harness` and `name` is about the whole hub: its marketplaces couldn't be read (`plugins`), or its `mcp.json` is there but couldn't be read or parsed (`mcp`; an absent one gives no rows). Time budget: after the clone (`git ls-remote` 30 s, `git clone` 600 s), registering marketplaces and installing plugins share 150 s (`HUB_INSTALL_BUDGET_S`); each harness CLI call gets at most 90 s and none starts with under 15 s left. A marketplace that gets no time has `error: "not attempted: setup ran out of time"` and a plugin the `skipped` above. The MCP sync runs in process after them. The Mac app waits 900 s for the whole command. A failed plugin or server is a row and never changes the exit status. An swe from before the install step sends no `plugins` or `mcp`, and one from before the budget no `retry` | |
| `swe instructions check --json` | `{"directory", "index", "output", "index_exists", "output_exists", "output_generated", "chapters": [{"name", "path", "exists", "only", "except"}], "targets", "targets_exists", "entries": [{"name", "enabled"}], "outputs": [{"harness", "path", "exists", "chapters"}], "error", "stale"}` — `chapters` lists active index lines, each with its targets.json rule (`only`/`except` lists or null); `entries` adds off chapters (`enabled` false) in index order; `outputs` lists the shared output (`harness` null) first, then each differing harness sorted, with the chapter names each compiles; `stale` covers per-harness outputs and retired generated `AGENTS.<name>.md` files. `index_exists` false means the shared file is not chapter-managed (flat-file editing); `stale` is null then. `error` carries the compiler's refusal (an invalid targets.json included) while the chapter list still shows what index.txt names. Exits 1 when `error` is set or `stale` is true | |
| `swe instructions build --json` · `swe instructions init --json` | build is `{"changed": bool, "outputs": [{"harness", "path", "changed"}], "relinked": [paths], "removed": [paths], "notes": [str]}` — `harness` null is the shared AGENTS.md, `relinked` the instruction links repointed to their harness's output, `removed` the retired generated `AGENTS.<name>.md` files; init is `{"created": true, "chapter", "source", "built"}` — it folds the flat AGENTS.md into `AGENTS_MD/<chapter>` (compiler comments stripped when it was generated) and builds | |
| `swe hooks list [--harness=<id>] --json` | `{"hooks": [HookRow]}` — `name`, `harness`, `tier` (`shared`/`harness`/`foreign`), `source_path`, `dest_path`, `link_status` (the init link vocabulary plus `foreign`), `enabled`, `events_supported` (normalized event names), `declared` (`{event, matcher, file}`). `source_path` is the key `swe hooks stats` rows join on (`source_paths`; see "`swe hooks stats` shape") | |
| `swe hooks info <name> --json` | `{"script", "harnesses": [row]}` — the `list` row shape plus `detail`, `summary`, and `declared` carrying `timeout` and `command` too | |
| `swe hooks check --json` | `{"findings": [{"kind", "harness", "message"}]}` — `kind` is `declared-missing`/`undeclared`/`unlinked`/`managed` (`managed` is a note, not drift; exit 1 when anything else is present) | |
| `swe hooks sync [--force] --json` | `{"generated": [path], "pruned": [path], "links": {state: count}}` | |
| `swe hooks delete <name> [--harness=<id>] [--foreign] [--yes] --json` | `{"deleted": [str], "declarations_left": [file]}` — deletes need `--yes` or a tty confirm; foreign files need `--foreign` | |
| `swe hooks disable <name>` / `swe hooks enable <name>` `[--harness=<id>] --json` | `{"name", "state": "disabled"|"enabled", "sources": [path], "links": {state: count}}` | |
| `swe hooks new <harness> <name> --json` | `{"path", "harness", "command", "settings": [file], "stanza"}`; `swe hooks new shared <name> --json` returns `{"path", "harness": "shared", "tier", "commands": {h: cmd}, "deploys_to": [h], "stanza"}` | |
| `swe hooks stats [--since=<span>] [--hook=<name>] [--source=<path>] [--harness=<id>] [--repo=<path>] [--no-backfill] [--sum-harnesses] --json` | `{"window", "since", "until", "filters": {"hook", "harness", "repo", "source"}, "sources": {"helper", "transcript", "duplicates", "backfill"}, "totals": {...}, "hooks": [HookStats], "uncertain": [source_path]}`; see "`swe hooks stats` shape" below | |
| `swe hooks log <name>\|--source=<path> [--since=<span>] [--harness=<id>] [--repo=<path>] [--decision=<d>] [--limit=<n>] [--no-backfill] --json` | `{"hook", "source_path", "window", "since", "matched", "events": [HookEvent]}`, newest first; see "`swe hooks stats` shape" below | |
| `swe mcp list --json` · `swe mcp status --json` | `McpInventory` — each `servers[]` row also carries `type`: the hub entry's `swe mcp set-type` label, or null when none is set (a transport word like `sse` is the wire marker, never a label), and `adopted_from`: the harness a sync/discover adoption pulled the hub entry from, or null. Each row also carries `given_to` (G39): the harnesses given the server, in `harnesses`' order. That is every harness that holds an entry for it (`harnesses`, the hub left out) and every harness whose `warp-gate` entry reaches it: a shared server warp-gate serves while the gateway is on, for a plain entry (`/mcp`) always, and for one that names a harness (`/mcp?for=<harness>`) unless the server is on the off list of the harness it names, which is the list warp-gate applies. Two harnesses whose `warp-gate` entries differ only in the harness each names are no `conflict` and one `variants` group. `harnesses` keeps meaning "holds an entry for it", and `disabled_in` keeps listing the harnesses it is turned off for. A harness in neither `given_to` nor `disabled_in` is not given the server: a server added to the hub alone is in neither for any harness. With a plain entry a server can be in both `given_to` and `disabled_in`: a warp-gate before its G22 serves every service whatever the off list says | `swe-mcp-list.json` (the shape before `given_to`), `swe-mcp-list-reach.json` (with `given_to`, in `single` mode with named entries; held byte for byte by `tests/test_mcp_gateway_access.py`, `ListFixtureTest`), `swe-mcp-status.json` |
| `swe mcp sync ... --no-interactive --json` | `McpSyncReport` — plus `adopted`: the harness-only servers the run pulled into the hub at the end (each scoped off for the harnesses that lack it, `swe.adopted_from` holds the donor); `[]` when none or `--no-adopt`. And `legacy_configs`: `[{name, label, path, moved_to, servers}]`, one row per config file a target's harness has stopped reading that still holds servers (Antigravity's `~/.gemini/antigravity/mcp_config.json`, now `~/.gemini/config/mcp_config.json`); sync never writes or removes that file, and `[]` when there is none. Each `targets[]` row also carries three gateway fields (and `gateway_header`, below): `gateway_entry`, what a hub sync did with the one `warp-gate` entry in that harness: `added`, `updated` (a port change, the token, or the entry's form) or `kept` when the harness is connected, `removed` when it held the entry and should not, `conflict` when it holds its own server by that name (left alone; its shared servers keep an entry each), `unsupported` when its config takes local servers only, `off` when it is on the off list, and null when the run was not asked about the entry (another source than the hub, `--only`/`--except` leaving the name out), when it keeps an entry it would otherwise remove because the run leaves out a shared server reached through it, under a hub server of that name, or when there is nothing to say (`per_server` mode with no entry held); `gateway_services`, the hub servers the harness reaches through that entry once the run is done, its off list left out when the entry names it (`[]` unless the settings ask for the entry and it is in place; an entry a narrowed run merely kept is not listed); and `gateway_removed`, the entries taken out because the entry now serves them: swe's own `/mcp/<name>` URLs and unchanged copies of the hub's definition without `--force`, a changed definition only with it. `via_gateway` stays what it was: the servers written as a `/mcp/<name>` URL, so it is `[]` for a connected harness. `updated` lists only the entries whose definition the run changes: with `--force`, writing the definition a harness already holds is not an update, so a run that changes nothing reports `added`, `updated`, `pruned` and `gateway_removed` empty and writes no file (`via_gateway` and `gateway_services` still say what the harness reaches through the gateway). With `gateway.token` on, each row carries `gateway_header`: `written` when every gateway entry the harness holds after the run sends the access token, `stale` when one the run left as it was (a narrowed run) sends another or none, `unsupported` when the harness's config has no place for a header; null with the token off or no gateway entry. The token itself is never in the report. Every row also carries `gateway_kept_off` (G39): the shared servers this run turns off for the harness to keep what it reaches, sorted. They are listed only in the run that puts the `warp-gate` entry in place (`gateway_entry: "added"`), named or not: each shared server warp-gate serves that the harness held no entry for and that was not on its off list already goes on that list, before any harness file is written, so the entry reaches no more than the harness did before. What goes on the list never depends on what warp-gate says on `/health`; only the entry's `?for=` does, so a plain entry written while warp-gate does not answer reaches everything only until a later sync names the harness. That holds whatever the run's flags (`--gateway-only`, a full or `--force` sync, `--only`/`--except`, `swe mcp gateway connect`): behind the one entry a kept-off server is turned off, and no sync takes a name off an off list. A full sync still hands a harness what it always did: servers that are not shared, and shared ones in `per_server` mode; so a `--gateway-only` dry run's `catch_up` names no shared server for a harness in `single` mode. With `--assume-shared` the list also holds what `swe mcp gateway share` would turn off (see `share`). `[]` otherwise, and always for a harness that takes local servers only. The entry names the harness, `http://127.0.0.1:<port>/mcp?for=<harness>` (warp-gate's G22), when warp-gate's `/health` lists `harness` in `features`; for a warp-gate that answers without it the entry is the plain `/mcp`, which reaches every shared server; when nothing answers, an entry the harness holds keeps its form and a new one is plain. The allow rules (`permissions`) for an entry that names the harness are worked out from the services it reaches, its off list left out. With `--dry-run` the same words describe the plan. A dry run from the hub also takes `--assume-gateway=on\|off`, `--assume-mode=per_server\|single`, `--assume-shared=a,b` and `--assume-unshared=a,b`: the plan as if the hub already held that change (what `gateway install`, `uninstall`, `mode`, `share` or `unshare` would leave), in the same shape, with nothing written. Without `--dry-run`, from another source, or for a name the hub does not hold, they are refused: exit 1, a message on stderr, no document. Every row also carries `local_only`: true when the harness's config takes local servers only (Claude Desktop), so it can hold no URL entry. Every row also carries `mode_tightened`: `{"from", "to"}` (octal strings such as `"0644"` and `"0600"`) when the harness's config had group or other permission bits and the run took them off (a write of the file, or a chmod of one it found up to date; with `--dry-run`, what the run would do), and null when the file was private already, is missing, or the change was refused (the printed line then says to set it by hand). Every row also carries `permissions` (G36): null for a harness swe writes no allow rules for (any but Claude Code, Devin, Codex and Cursor) and on a sync from another source than the hub, else `{"added", "removed", "unwritable", "unindexed"}`: the allow rules the run added and removed for warp-gate's `reads`/`writes` settings, spelled as the harness file holds them (`mcp__<entry>__<tool>` or `mcp__<entry>__*` for Claude Code and Devin, `Mcp(<entry>:<tool>)` or `Mcp(<entry>:*)` for the Cursor CLI, `mcp_servers.<entry>.tools.<tool>.approval_mode = "approve"` or `mcp_servers.<entry>.default_tools_approval_mode = "approve"` for Codex); `unwritable`, the rule file's path when it could not be written (read-only, a home-manager link into the Nix store, or not a JSON object; `added` and `removed` then say what was not done) and null otherwise. A real run that leaves a row with `unwritable` set and `removed` not empty exits 1 and still prints this document: those rules swe wrote are still in the file, so their tools run without the prompt the settings now ask for (a rule that could not be added only means a prompt, and exits 0); `unindexed`, the services that needed tool names and had no current tool index, whose tools are asked about. A rule the user wrote is never listed or removed. `--gateway-only` (from the hub; refused with `--force`, `--prune`, `--skip-conflicts` or `--except`) changes only the gateway's own entries: the `warp-gate` entry, and for each shared server its `/mcp/<name>` entry or swe's unchanged copy of the hub's definition, taken out, rewritten or swapped (a `/mcp/<name>` URL of a server no longer shared included, so a preview with `--assume-unshared` matches the run after it); where the run takes the `warp-gate` entry out, the shared servers it reached are handed back. With `--only=NAME` it settles those servers alone and keeps the `warp-gate` entry, and a harness that keeps it gets a named server's own definition where the entry no longer reaches it (unshared, or the gateway off). A server the harness was never given, a definition it changed (listed in `skipped`) and a local-only harness are left as they are. Its report adds `gateway_only: true` and `gateway_services` (the servers the entry reaches after the run, whatever each harness holds), and the row lists keep their meaning for what this run does. A `--gateway-only --dry-run` also carries `catch_up`: `{"targets": [{"name", "added", "updated", "removed"}], "error"}`, what the full sync (`--force --no-adopt`, the same `--assume-*`) would change on top, one row per harness with anything left (`removed` covers `gateway_removed` and `pruned`), or `targets: []` and `error`, the full sync's last line, when it would stop (a key with no value); `error` is null otherwise | `swe-mcp-sync.json`, `swe-mcp-sync-single.json` (a `--dry-run` in `single` mode), `swe-mcp-sync-gateway-only.json` (a `--gateway-only --dry-run --assume-mode=single`) |
| `swe mcp enable/disable NAME [--for=h1,h2] --json` | `ToggleReply`: `{name, enabled_in?, disabled_in?, failed_in?}` — the places the verb switched plus the targets it could not switch: for enable, a restore that could not land; for either, a harness reached through a `warp-gate` entry naming it whose allow rules could not be read or written (the off list is then left as it was, and stderr names the file). For such a harness (G39) the verb changes only its off list and its allow rules, never the entry; a bare disable counts it among the harnesses given the server. A rule that is right only because warp-gate withholds a service (`call_read_tool` once the one service whose reads are `ask` is off) is written only in a run that asked warp-gate and got its confirmation: it says it filters by harness, it is the one at the port the harness's `warp-gate` entry goes to, and it has re-read the off lists since they were written. A toggle or sync without that confirmation (a timeout, a warp-gate rolled back to before its G22, an entry left on an old port) adds only the rules right whatever warp-gate serves; a later sync asks again and writes the rest. A sync keeps such a rule the harness already holds only while warp-gate says it filters at the entry's port, and adds none to a rules file it could not read. The text of such a sync says how many it held back. A sync that would change a harness's `warp-gate` entry but cannot take out a rule the new entry no longer justifies (a read-only rules file) leaves the entry as it was, takes back the marks it made for it, and says so. A failed switch leaves the harness as it was: the mark and kept copy in the hub, its file, its rules and the ledger, put back byte for byte. A harness reached through its entry that also holds its own entry for the server, which cannot be kept (a credential the secrets file cannot store) or taken out, is in `failed_in`, never switched off by the off list alone. Exits 1 when nothing switched; the document still prints | `swe-mcp-disable.json` |
| `swe mcp set-type NAME TYPE --json` · `swe mcp set-type NAME --clear --json` | `{name, type}` — the label after the call, null once cleared | |
| `swe mcp set NAME [--url=…] [--env=K=V] [--unset-env=K] [--header=K=V] [--unset-header=K] [-- command…] --json` | `{name, changed, synced, failed}` — `changed` false when the hub entry already read that way; `synced` the harnesses holding the server that took the new definition, `failed` the ones still on the old one (exit 1) | |
| `swe mcp rename OLD NEW --json` | `{name, renamed_from, hub, renamed_in, failed_in}` — `hub` whether the hub entry moved; `renamed_in` the harness files rewritten. A harness file that cannot be written stops the rename before the hub moves: `failed_in` names it, `name` stays the old name, nothing is renamed (exit 1) | |
| `swe mcp remove NAME [--from=a,b] --json` | `{name, removed, absent, failed}` — `removed` the places deleted (with no `--from`, the hub and every file holding it), `absent` the places that never had it, `failed` the places whose config could not be written (warned, never fatal). Exits 1 when nothing was removed; the document still prints | |
| `swe mcp info NAME --json` | `InfoReply`: the `ServerRow` fields (name, transport, scrubbed command/args/url, env_keys, header_keys, secrets_missing, in_hub, harnesses, conflict, variants, disabled_in, type, adopted_from) plus `shared` (served through the gateway), `places` (`[{place, path, state, updated}]` — one per file defining it or holding its off-mark, `state` is `on`/`off`/`hub`, `updated` the file mtime ISO or null), `health`/`health_detail` (the `mcp status` probe), `updated` (newest place mtime) and `gateway` (the live gateway `/status` row `{name, state, pid, uptime_s, starts, error, calls, calls_by_tool, call_errors, last_call}` or null when unreachable) | |
| `swe mcp tools NAME --json` | `ToolsReply`: `{name, transport, server, protocol_version, tools: [{name, description}], error}` — `server` is the initialize result's `serverInfo`; `error` is set instead when the handshake failed (also exit 1). Stdio and streamable-http servers; a legacy `sse` entry reports an error | |
| `swe sync status [--fetch] --json` | `HubSyncStatus`: `{path, ready, problem, mode: "device"|"single", branch, machine, remote, upstream, base, ahead, behind, base_behind, changes: [{status, path, group}], groups: {group: n}, held_back: [path], fetched, fetch_error}`. Without a usable repo only `{path, ready: false, problem}`, exit 0 under `--json`. `upstream` is null until the branch is on the remote; `base` is `origin/main` in device mode, else null | `swe-sync-status.json` |
| `swe wt list\|show\|add\|remove\|lock\|unlock\|move\|prune\|slim ... --json` | see [`swe wt` shapes](#swe-wt-shapes) (pinned for the Mac and web Worktrees pages) | |
| `swe sync [--dry-run] --json` | `HubSyncResult`: `{result: "synced"|"up-to-date"|"would-sync"|"conflict"|"push-failed", dry_run, mode, branch, machine, base, commit: {message, files: [{status, path, group}]} or null, merges: [{ref, commits, resolved?: [path]}], conflicts: [path], held_back: [path], would_push, pushed, push_error, relinked: {changed, linked, marketplaces, mcp, notes} or null}`. `resolved` is present only on a merge whose `config/harness.json` conflict sync merged harness by harness. Exits 1 on `conflict` and `push-failed` with the envelope still printed; a repo it can't sync at all exits 1 with the reason on stderr | `swe-sync.json`, `swe-sync-conflict.json` |
| `swe mcp gateway status --json` | `{"enabled", "port", "mode", "endpoint", "binary", "installed", "agent", "pid", "reachable", "error", "servers": [{"name", "url", "state", "pid", "uptime_s", "starts", "error", "calls", "calls_by_tool", "call_errors", "last_call"}]}` — one row per shared hub server; `state` is `running` \| `idle` (not started yet) \| `error` \| `down` (the gateway does not answer). `agent` is the LaunchAgent label found (the warp-gate daemon's `com.starship-terminal.warp-gate`, or a retired swe/quiver one a machine still carries), null off macOS or when none is installed. The daemon itself is the standalone `warp-gate` package; `installed`/`pid` describe its agent. The `calls` fields count `tools/call` replies the gateway proxied, persisted in `stats.json` beside the gateway logs, so they survive restarts. A sync report's targets also carry `via_gateway`: the servers written as the gateway's URL `mode` is `gateway.mode` as sync reads it (`per_server`, or `single`); `endpoint` is the one URL `single` mode writes, `http://127.0.0.1:<port>/mcp`; `binary` is the `warp-gate` found on PATH, or null when there is none, which is how a client tells "not installed" from a gateway that is off. `status` runs no warp-gate, so it answers either way | `swe-mcp-gateway-status.json` |
| `swe mcp gateway services --json` | warp-gate's own `services --json` data, passed through, plus `connected`: `{"endpoint", "mode", "reachable", "services": [{"id", "title", "description", "category", "source": "builtin"\|"custom", "on", "gateable", "why_not": null\|"stateful"\|"sse"\|"oauth"\|"invalid", "state": "running"\|"idle"\|"error"\|"off", "error", "tools": n\|null, "tools_unlisted", "indexed_at", "expose": "on_demand"\|"listed", "reads": "allow"\|"ask"\|"off", "writes": "allow"\|"ask"\|"off", "keys": [{"name", "saved"}], "calls", "call_errors", "last_call", "icon", "signed_in", "signed_in_at", "kind", "auth", "developer", "homepage", "host"}], "catalogue": [{"id", "title", "category", "addable", "why_not", "icon", "kind": "hosted"\|"built"\|"manual", "auth": "none"\|"key"\|"oauth"\|null, "developer", "homepage"}], "connected": [{"harness", "connected", "supported", "why_not", "off"}]}`. Everything but `connected` and a row's `host` is warp-gate's and is defined in its `docs/specs/G1-single-endpoint.md` ("CLI and JSON contract"); swe renames nothing there, so a field warp-gate adds later arrives unchanged. swe adds `host` to a service row whose hub entry is reached at a URL: that URL's host alone (never its path or query), what the Mac app's "Reached at" shows; absent for a command entry, or a host given as a `${NAME}` reference. swe changes one thing: a row warp-gate calls gateable whose hub entry `swe mcp gateway share` refuses (`gateway.unservable`: `sse` for a URL marked `type: sse`, `oauth` for a URL with its own `oauth` key warp-gate does not sign in to, `invalid` for both a command and a url or neither) gets `gateable: false` and that `why_not`. A hosted service reached at a URL that warp-gate serves keeps `gateable: true`. `icon` is the logo id warp-gate's catalogue names for a built-in service (`"reddit"`), absent on a custom one and on a warp-gate from before it; `signed_in` is on a row only when warp-gate runs that service's sign-in, and `signed_in_at` (epoch seconds of the first sign-in, kept across refreshes, or null) beside it; `kind`, `auth`, `developer` and `homepage` describe a catalogue entry, and a service row carries them from the warp-gate that adds them to manifest rows (absent before, so a client leaves those lines out); the apps draw swe's own logo file for that id (`WarpGate.logoID`). `connected` has one row per harness a hub sync writes to, in `swe mcp list`'s column order: `connected` is true when that harness's config holds an entry named `warp-gate` at a loopback `/mcp` URL (any port, with no query or one that holds `for` alone, as swe writes it; any other query is the harness's own server) now; `supported` is false for a config that takes local servers only, with `why_not: "local servers only"`, and such a harness is never `connected`; `off` is true when the harness is on the per-harness off list under the name `warp-gate`, so a `single`-mode sync writes it no entry. Key values never appear. Exits 1 with a message on stderr and no document when `warp-gate` is not on PATH, is too old to have the command, or fails | `swe-mcp-gateway-services.json` |
| `swe mcp gateway tools ID [--schemas] [--refresh] --json` | warp-gate's own `tools ID --json` data, passed through: `{"service", "indexed_at", "tools": [{"name", "description", "read_only"}]\|null, "stale", "error"}`; `--schemas` adds `input_schema` to each tool. `tools` is null until the service is indexed. `--refresh` has warp-gate list the tools again first, and exits 1 **with** the document when that fails, the reason in `error`. An id warp-gate does not know exits 1 with its message on stderr and no document | `swe-mcp-gateway-tools.json` |
| `swe mcp gateway set ID [--expose=on_demand\|listed] [--reads=allow\|ask\|off] [--writes=allow\|ask\|off] --json` | `{"service", "expose", "reads", "writes", "changed", "sync"}`: the service's three settings after the call, as `warp-gate set --json` reports them (its `id` named `service`; a setting the service has none stored for reads as warp-gate's default: `on_demand`, `allow`, `ask`). `changed` lists the settings this call changed, in that order (`[]` when each was already set as asked, a default included). `sync` is `"swe mcp sync swe --all --gateway-only"`, the run that rewrites the harness allow rules (G36), when the gateway is on and `reads` or `writes` changed, or `expose` changed in `single` mode; null otherwise. At least one of the three flags is required. A value other than the listed ones is refused before warp-gate runs; a warp-gate that does not take a flag is refused with the update it needs. The call changes no harness file | `swe-mcp-gateway-set.json` |
| `swe mcp gateway mode [per_server\|single] --json` | `{"mode", "changed", "sync"}`: warp-gate's `mode --json` data plus two fields. `changed` is whether this call rewrote the stored `gateway.mode` (always false without an argument). `sync` is the command that has to follow, `"swe mcp sync swe --all --gateway-only"`, when a mode was given and the gateway is on; null on a read, and null while the gateway is off, where the mode changes nothing sync writes. The call itself changes no harness file | `swe-mcp-gateway-mode.json` |
| `swe mcp gateway add ID [--force] [--no-sign-in] [--no-browser] --json` | warp-gate's progress lines (and, for a service it signs in to, the sign-in address) on stderr as they happen, signals passed on as for `login` (a stop, before warp-gate starts or while it runs, ends `add` as a failure: exit 1 and no document, since nothing was added that swe can vouch for); then warp-gate's own `add --json` data, `{"id", "source", "on", "keys": [{"name", "saved"}], "dir"}` (for a service warp-gate signs in to, also `signed_in` and `sign_in`), plus `sync`: always `"swe mcp sync swe --all --only=<id> --force"`, since the new hub entry is in no harness yet. A document in a schema other than 1 is refused (exit 1, no document), as for `update`. Only the catalogue form is passed on; a server of your own goes in with `swe mcp add`. A clone or build that fails exits 1 with warp-gate's message on stderr (it names the step and the log file) and no document. Can take minutes; swe stops warp-gate (and what it started) after 30 minutes and exits 1 | `swe-mcp-gateway-add.json` |
| `swe mcp gateway login ID [--no-browser] --json` · `swe mcp gateway logout ID --json` | warp-gate's own `login --json` or `logout --json` document, byte for byte: `{"schema": 1, "data": {"state", "service", "steps": [{"id", "title", "status", "detail"}], "refused", "lines", ...}}`, defined in warp-gate's `docs/specs/G15-remote-catalogue.md` ("Explicit sign-in state"). `state` is one of `signed in`, `not signed in`, `stopped`, `no sign-in needed`, `signed out`, `sign-out incomplete`; swe exits with warp-gate's status for it (0, 1, or 130 for `stopped`). The steps and state lines go to stderr as they happen. SIGINT, SIGTERM or SIGHUP (passed on as SIGTERM) sent to swe is passed to warp-gate, which ends the run and still prints its document with the state it declares: `stopped`, or a failure already being reported when the stop came. A stop that reaches swe before warp-gate started means it never starts: exit 130 and no document. If swe has to stop warp-gate itself (its own output closed, an error) it stops warp-gate's whole process group; with `--json` nothing goes to stdout until the end, so a closed stdout is noticed only when the document is written (the steps on stderr still notice a closed stderr at once); a swe killed with SIGKILL cannot, and warp-gate then runs until its own browser timeout. warp-gate never prints a token, a code or a query value, and swe adds nothing. A warp-gate missing, or too old for the command or a flag, exits 1 with a plain line on stderr and no document | `swe-mcp-gateway-login-events.jsonl` (the events form) |
| `swe mcp gateway login ID [--no-browser] --events` · `swe mcp gateway logout ID --events` | warp-gate's JSON Lines on stdout, each passed on as it arrives: `{"event": "start", "action", "service", "title", "steps": [{"id", "n", "title"}]}`, then `{"event": "step", "id", "n", "status": "waiting"\|"done"\|"failed"\|"skipped"\|"stopped", "detail"}` per change (`detail` is always a string, `""` for none; in the final state data a step's `detail` may be null), `{"event": "url", "url", "timeout_s"}` when the browser step starts (the address to open again; a client shows it to no one), and last `{"event": "state", "data": {...}}`, the `--json` data. After warp-gate exits, swe goes on writing lines as long as they come: it stops once none came, and none was being written to a reader that paused, for 2 s (counted from warp-gate's exit at the earliest), or 60 s after the exit in all. warp-gate writes its `state` line before it exits, so only a process it started and left writing can lose lines past those limits. A client still reads an end of output with no `state` line as a run that ended without a result. Exit statuses, signals and refusals as for `--json` | `swe-mcp-gateway-login-events.jsonl`, `swe-mcp-gateway-login-events-failed.jsonl`, `swe-mcp-gateway-logout-events.jsonl` |
| `swe mcp gateway update ID --json` | warp-gate's own `update --json` data, unchanged: `{"id", "dir", "ref", "commit", "previous", "changed", "restarted", "tools", "error"}`. Exits 1 with the message and no document on failure | `swe-mcp-gateway-update.json` |
| `swe mcp gateway share NAME... --json` · `swe mcp gateway unshare NAME... --json` | `{"action": "share"\|"unshare", "changed": [names], "kept_off", "sync"}`: the servers whose hub flag this call flipped, and `kept_off` (G39), `{harness: [names]}`: sharing changes how a server runs, never who is given it, so with the gateway on in `single` mode each harness that holds the `warp-gate` entry and no entry of its own for a newly shared server gets it on its off list before the flag flips, whatever warp-gate says on `/health`; `{}` otherwise, and always for `unshare`. A sync's dry run with `--assume-shared` names the same servers in `gateway_kept_off`. The flag and those marks are written in one write of the hub. (Decided for G39 by the orchestrator of the two-pane milestones; the owner may reverse it. `swe mcp gateway add` of a catalogue entry still hands the new service to every harness not switched off for it.) Known limit, for the owner to decide: `unshare` does not take those marks back, since nothing records which marks a share wrote, so after `share` then `unshare` a harness that was never given the server reads it as turned off (in `disabled_in`) where it read "not given", a later full sync does not hand it the server, and a bare `swe mcp enable` of it gives it to every such harness. The rest: and the command that brings harness files in line, `"swe mcp sync swe --all --only=<names> --gateway-only"`, when something changed and the gateway is on; null otherwise. Each name is an fnmatch pattern matching only itself (`*`, `?` and `[` escaped); a name with a comma cannot be named in `--only`, so then the sync is the full, unnarrowed `swe mcp sync swe --all --force` (an unnarrowed gateway-only run would not hand an unshared server back). A refusal prints no document | `swe-mcp-gateway-share.json` |
| `swe mcp gateway install --json` · `swe mcp gateway uninstall --json` | `{"enabled", "port", "mode", "sync"}`: the gateway settings after `warp-gate install` or `uninstall` ran (its own output goes to stderr). `sync` is the command that has to follow, `"swe mcp sync swe --all --gateway-only"`: always after an install, and after an uninstall only when the gateway had been on (harness files still hold its URLs); null otherwise. Exits 1 with warp-gate's reason on stderr and no document when it fails | `swe-mcp-gateway-install.json` |
| `swe mcp gateway connect HARNESS... --json` · `swe mcp gateway disconnect HARNESS... --json` | `{"action": "connect"\|"disconnect", "enabled", "mode", "harnesses": [{"harness", "connected", "supported", "why_not", "off"}], "synced": [harness], "failed": [{"harness", "error"}], "targets": [row]}`. `harnesses` holds the `services` connection row of each named harness after the call. While the gateway is on in `single` mode each harness is synced (the entry and the shared servers only) and `targets` holds its `swe mcp sync --json` target row plus `missing` (`{server: [NAME]}`: copies a disconnect left out because a key has no value). In any other mode nothing is synced: `synced` and `targets` are `[]` and only `off` changes. The sync runs without `--force`, so a definition the harness changed stays and is listed under that row's `skipped`. A harness whose file could not be written gets its switch put back and a `failed` row. A connect that leaves the harness without the entry, because its own server sits under the name, also gets a `failed` row, with its switch left on. Exits 1 when `failed` is not empty, still with the document. An unknown harness, the hub, a harness whose config takes local servers only, or any call while the hub holds its own server named `warp-gate` is refused before anything changes: exit 1, message on stderr, no document | `swe-mcp-gateway-connect.json` |
| `swe find plugins --json` | `PluginDriftReport` | `swe-find-plugins.json` |
| `swe find plugins --fix=<id> --json` | `FixedDrift` | `swe-find-plugins-fix.json` |
| `swe plugins catalog --json` | `PluginCatalog` | `swe-plugins-catalog.json` |
| `swe plugins info <ref> --json` | `{action: "info", ref, plugin, mcp_servers, skills, updated, usage}` — `plugin` is the catalog row for `<plugin>@<marketplace>` (a bare name also resolves when unambiguous; exits 1 otherwise). `mcp_servers` merges what the plugin's `.mcp.json`/manifest declares with the `swe mcp list` row when the server is installed: `{name, env_keys, header_keys, harnesses, disabled_in, in_hub, secrets_missing, usage}` — key names only, values are never read. `skills` is the catalog's skill rows each with `usage` attached. `updated` is the newest mtime under the plugin's folder (ISO, null when no folder). `usage` rolls up `mcp__<server>__*` and `Skill: <name>` calls: `{tracked, calls, skill_calls, mcp_calls, sessions, last_used, by_harness}`; `{tracked: false}` alone when the search index is off | |
| `swe plugins import <ref> --json` | `PluginActionResult`: `action: "import"`, `harness: "swe"`, `ref`, `changed`, `detail`, `ran: []`, `edited` (owned plugin path), `output: null`, `state: {managed: true, path}` | |
| `swe plugins install|uninstall|enable|disable <ref> --harness=<id> --json` | `PluginActionResult` | `swe-plugins-action.json` |
| `swe install --json` | `InstallList` → `[InstallableHarness]` | `swe-install.json` |
| `swe harness usage <devin|cursor> --account-dir=<dir> --json` | `{"name", "account_dir", "status", "remedy", "limit"}` — `status` is `ok` \| `no-sub` \| `signed-out` \| `auth-required` \| `permission-required` \| `unavailable` \| `timeout`; `remedy` is a `Remedy` aimed at this account's own files, null for `ok`; `limit` is a row's `rate_limit` object or null. Exits 1 for any status but `ok`, `no-sub` and `signed-out`, after printing the document | |
| `swe harness usage-events cursor [--account-dir=<dir>] [--since=<s>] --json` | `{"status", "account_id", "events"}` — `status` is `ok` \| `incomplete` \| `signed-out` \| `auth-required` \| `unavailable` (`incomplete` means a 7-day slice filled all 50 pages; the events are real but the window may have more). `account_id` is the Cursor user id from the token's `sub` claim, null when there is no token; each event has `timestamp` (epoch seconds), `model`, `kind`, `conversation_id`, `headless`, `input_tokens`, `output_tokens`, `cache_read_tokens`, `cache_write_tokens`, `cost_usd` (dollars, null when Cursor logged none) | |
| `swe harness usage-daily codex [--account-dir=<dir>] --json` | `{"status", "summary", "days"}` — `status` is `ok` \| `auth-required` \| `unsupported` \| `unavailable`. `summary` is `{lifetime_tokens, peak_daily_tokens, current_streak_days, longest_streak_days}` or null; each `days` entry is `{"date": "YYYY-MM-DD", "tokens": int}` | |
| `swe doctor --json` | `DoctorReport` (`allowFailure`). The transcript mirror adds `mirror.*` findings, never `error`: `mirror.off` (info), `mirror.failed` (warning, the last pass could not copy some), `mirror.untracked` (info, copies the manifest does not know), `mirror.missing` (info, entries whose copy is gone), `mirror.unreadable` (info, manifest entries swe could not read and skips), `mirror.stale-tmp` (warning, fix `swe session mirror --sweep-tmp`) | `swe-doctor.json` |
| `swe session <limit> [--days=N] --json` | `SessionListPayload`. Each row also carries `mirrored`: true when the harness deleted the transcript and only swe's mirror copy is left (`resume` and `status` are then `null`); false otherwise. The Mac app decodes it: a mirrored row shows a Mirrored tag, turns off Resume, Fork, Attach and Send, and offers Restore transcript (`swe session restore`) | `swe-session.json` |
| `swe session mirror [--on\|--off\|--status\|--dry-run\|--handover=on\|off\|--handover-days=<N>] --json` | `{enabled, root, entries, bytes, orphaned, orphaned_bytes, handover, handed_over, handed_over_bytes, last_pass, pass}` : `entries` and `bytes` are what the mirror holds, `orphaned` the copies whose source is gone (the harness deleted it, or a handover did). `handover` is `{enabled, days}`; `handed_over`/`handed_over_bytes` count the copies a handover left as the only copy and no restore has put back. `pass` is the pass this call ran (`{files, copied, cloned, unchanged, orphaned, compressed, failed, conflicts, unreadable, copied_bytes, cloned_bytes, unchanged_bytes, orphaned_bytes, seconds, handover_days, handover_dry_run, handed_over, handed_over_bytes, would_hand_over, would_hand_over_bytes, handover_skipped, handover_skipped_reasons, handover_by_harness}` (`compressed` counts orphaned copies this pass replaced with a zstd frame; `handover_days` is the threshold the pass applied, `null` when it did not hand over (off, a stopped pass, an unreadable manifest); `handed_over` counts harness files it removed, `would_hand_over` what a `--dry-run` would have removed; `handover_skipped` counts stale files kept, `handover_skipped_reasons` maps each reason (`open`, `live session`, `copy differs`, `copy out of date`, `copy not tied`, `no copy`, `symlink`, `written recently`, `restored recently`, `changed while checked`, `open check unavailable`, `not a file`, `error`) to a count; `handover_by_harness` is `{harness: {files, bytes}}` of what was, or in a dry run would be, handed over); `unreadable` counts copies whose manifest entry could not be read, which the pass left alone; `cloned` counts copy-on-write clones made with `clonefile(2)` on APFS, which move no bytes, and `copied` the streamed copies made anywhere else or when a clone failed, each with its `*_bytes`), `null` with `--status`, `--off`, `--handover=`, `--handover-days=`, or while mirroring is off. Exits 1 when another pass holds the lock | |
| `swe session restore <N\|id> [--account=<id\|default>] --json` | `{restored: {harness, session_id, account_home, copy, target, bytes, how, subagents, subagents_skipped}}`: `copy` is the mirror copy read (the one the listing shows), `target` the source path the manifest recorded, which it now holds; `how` is `cloned` or `copied`. `subagents` lists the Claude subagent transcripts put back beside it (`<target without .jsonl>/subagents/<name>`), and `subagents_skipped` the ones left, each `{target, reason}` (a file already there, or an entry recorded anywhere else); either is `[]` for Codex, and a skipped one never fails the restore. `bytes` and the manifest entry's new `ino`/`mtime_ns`/`size` describe the restored file as published, stat'ed before publishing, so a harness append right after reads as a change. A refusal (not mirrored, a file already at `target`, no manifest entry, a copy that is a symlink or behind one, an external source with no link left, a pass running) exits 1 with stdout empty and the reason on stderr | |
| `swe session mirror --purge=<id> [--account=<id\|default>] --yes --json` | `{purged: {harness, session_id, account_home, entries, files, removed, bytes, untracked, search}}`: `entries` are the manifest keys dropped, `files` the plain files planned (copies and `.shrunk-*` backups), `removed` those actually unlinked, `untracked` copies of the session the manifest does not know (left in place), `search` is `forgotten` (the index dropped the session's rows), `none` (this swe's index holds no copy rows) or `not removed from search: <reason>`; the purge stands either way. `--purge` takes a session id or a Codex thread id, never a `#`; an id with rows in two homes is refused (the message names `--account=` and the homes) until `--account=` picks one: `default` for the harness's own home, an account's id (the `<id>` in `~/.swe/accounts/<vendor>/<id>/home`), or its `account_home` path. Without `--yes` under `--json`, or on a refusal, exits 1 with stdout empty | |
| `swe session mirror --sweep-tmp --json` | `{swept: [path]}`: the temp files removed, each untouched for a day: the mirror's own under its root, and a restore's own (`.<source name>.<pid>-<32 hex>.tmp`) in a folder the manifest records a source in | |
| `swe session index --json` | the index status, plus `mirror` (the mirror step of the pass this call ran, same shape as `pass` above, `{error}` if it failed, `null` when mirroring is off) beside `pass` | |
| `swe gh --json` | `{"github": GhEnv, "repos": [PinnedRepo], "catalog": GhCatalog?}` | |
| `swe gh sync --json` | `{"repos": int, "synced_at": epoch, "owners": [name], "failed": [{"owner", "error"}]}` — rewrites the local repo catalog (`~/.swe/data/github/catalog.sqlite`) in place; `failed` names owners whose `gh repo list` errored | |
| `swe gh repo list --json` | `{"repos": [PinnedRepo]}` | |
| `swe gh repo add <name|url> --json` | `{"repo", "pinned": [name]}` — verifies via `gh repo view` before pinning | |
| `swe gh repo remove <name> --json` | `{"removed": bool, "repo", "pinned": [name]}` | |
| `swe gh repo reorder <name>... --json` | `{"pinned": [name]}` — named pins take the given order; unnamed pins keep their relative order at the end | |
| `swe gh repo search <query> --json` | `{"query", "results": [RepoHit], "source": "catalog"\|"github"}` — reads the synced catalog first (no `gh` call on a hit), falls back to the live scoped search on a miss or when never synced; `--all` always searches public GitHub | |
| `swe gh pr [--state=S] [--repo=R] [--limit=N] --json` | `GhResults` — per-repo `pull_requests: [GhPr]` | |
| `swe gh pr status [--repo=R] --json` | `GhResults` — per-repo `current_branch` (`GhPr` or null), `authored: [GhPr]`, `review_requested: [GhPr]` | |
| `swe gh pr view <N|url> --repo=R --json` | `{"github": GhEnv, "repo", "status", "pr": (GhPrDetail + checkout_trusted)?}`: one repo only; `status` is `ok` or a `gh` status, `error` on failure (including a blocked env). `checkout_trusted` is the hub's rule (`github/pulls.checkout_trusted`, below under `GET /v1/pulls/{owner}/{repo}/{n}`): true when `cross_repository` is false, else only when the author is the repo's owner, a member or a collaborator and `head_owner` is the author. The author's association is one more REST read, made only when `cross_repository` is not false; a failed read answers false. A `<url>` ref that names another repo than `--repo` answers false too, since `gh` reads the URL's repo. The Mac app's Open in session asks before it makes the checkout when this is false or missing | |
| `swe gh pr merge <N|url> --repo=R [--method=squash|merge|rebase] [--auto] --json` | `{"github": GhEnv, "repo", "ref", "method", "auto", "merged", "error"?}` — `merged` is false under `--auto` (armed, not merged) | |
| `swe gh pr worktree <N|url> --repo=R --json` | `{"github": GhEnv, "repo", "pr", "path", "head", "created", "error"?}` — `path` is the checkout under `~/.swe/worktrees` a session launches from; `created` false means it already existed | |
| `swe gh run rerun <id> --repo=R [--failed] --json` | `{"github": GhEnv, "repo", "run", "rerun", "failed_only"?, "error"?}` | |
| `swe gh inbox read <id>...|--all --json` | `{"github": GhEnv, "all", "marked": [id], "failed": [{"id","error"}]}` — `--all` reports `marked: ["*"]` | |
| `swe gh issue [--state=S] [--repo=R] [--limit=N] --json` | `GhResults` — per-repo `issues: [GhIssue]` | |
| `swe gh issue view <N|url> --repo=R --json` | `{"github": GhEnv, "repo", "status", "issue": GhIssueDetail?, "error"?}`: `GhIssueDetail` is `{number, title, state (open\|closed), author, labels: [str], assignees: [str], url, body, created_at, updated_at, comments: [{author, association, body, created_at, url}], branch, worktree, suggested_prompt}`: `association` is gh's `authorAssociation` in capitals (`OWNER`, `MEMBER`, `COLLABORATOR`, `CONTRIBUTOR`, `NONE`, ...; `""` when gh gave none), `branch` is `swe/issue-<N>` (`quiver/issue-<N>` when only a pre-rename resolve's branch is in the mirror), `worktree` the absolute path `swe gh issue worktree` checks it out at, `suggested_prompt` the first prompt `POST /v1/issues/resolve` would build (title, body and the owner's, members' and collaborators' comments quoted as untrusted data, other comments only counted, capped near 30k characters, oldest kept comments dropped first) | |
| `swe gh issue comment <N|url> --repo=R --body=TEXT --json` (or `--body-file=PATH`, `-` for stdin, so the text stays off argv) | `{"github": GhEnv, "repo", "status", "issue": N, "comment": {author, body, created_at, url}?, "error"?}`: the body reaches `gh issue comment --body-file -` on stdin, so any text survives; `author` is the signed-in login (`""` when unknown), `created_at` the post time (UTC, ISO 8601), `url` the new comment's. An empty or blank body exits 1 with `error` | |
| `swe gh issue worktree <N|url> --repo=R --json` | `{"github": GhEnv, "repo", "issue", "path", "branch", "base", "created", "error"?}`: branch `swe/issue-<N>` cut from the fetched default branch (`base`, e.g. `origin/main`) and checked out under `~/.swe/worktrees/<owner>__<repo>-issue<N>`; asking again returns the same checkout (`created` false), and a branch whose folder was deleted is checked out again with its commits; a checkout or branch a pre-rename resolve left on `quiver/issue-<N>` resumes on that name, which `branch` reports | |
| `swe gh run [--repo=R] [--limit=N] --json` (aliases `runs`, `actions`, `ci`) | `GhResults` — per-repo `runs: [GhRun]` | |
| `swe gh pages [--repo=R] --json` | `GhResults` — per-repo `pages` (see below) | |
| `swe gh releases [--repo=R] [--limit=N] --json` | `GhResults` — per-repo `releases: [GhRelease]` | |
| `swe gh tags [--repo=R] [--limit=N] --json` | `GhResults` — per-repo `tags: [GhTag]` | |
| `swe gh branches [--repo=R] [--limit=N] --json` | `GhResults` — per-repo `branches: [GhBranch]` plus `default_branch` | |
| `swe gh inbox [--all] [--limit=N] --json` | `{"github": GhEnv, "status", "notifications": [GhNotification]}` — `gh api notifications`, not per-repo; `--all` adds `all=true` so read rows come back too (default is unread-only) | |

## Remote control (`swe remote serve`)

A separate channel from the `--json` envelope: the hub speaks REST + SSE
to phone clients over Tailscale, auth'd by a paired device credential
(`Authorization: Bearer`). Events are `{"v": 1, "type", "session",
"machine", "seq", "ts", "data"}`; `seq` is per-session and `?last=seq`
replays the journal.

A per-session route (`/v1/sessions/{key}/...` and `GET /v1/sessions?key=`)
whose key the catalog doesn't hold, when the catalog is stale (older than
20 s), waits once for a fresh catalog (up to 5 s) before it answers
`404 unknown_session`. A hub that has just started holds no rows until its
first catalog read lands; while that read is still running after the
wait, or while the key's harness has never been read because its parser
failed every time (for up to 10 minutes), the answer is `catalog_loading` instead of 404 (`503`
for a read, `425` for a `POST`: nothing was stored, ask again), so a
per-session route never tells a client that a session the hub holds is
gone. A harness whose parser fails on a later read keeps its rows from the
last read that listed them, and a read that fails whole keeps every row,
for up to 10 minutes of failing; past that the rows go. A satellite row the
hub keeps that way (its satellite hasn't read the harness yet) is listed
as it was but without a status (its ownership stays: nothing ended an
attachment); a `POST` to it other than `pin`, `title`, `read` or `task`
answers `425 catalog_loading` until the satellite's next full read, a
chat read of it is served from the hub's history without asking the
satellite for a tail, and a pending approval on it isn't shown as one.

| Route | Returns |
|---|---|
| `GET /v1/status` | `{ok, v, protocols, features, boot_id, session_view}` (unauthenticated reachability check). `v` is 1; `protocols` is `[1, 2]`; `features` lists `sync_v2`, `snapshot`, `live_resume`, `delta_offset`, `ping`, `command_id`, and, when the hub runs sessions through keepers (its session runtime's store is open), `require_keeper`, `command_lookup` and `session_runtime`; `boot_id` is a random id that is new for every hub process. `session_view` (G14) is `true` when `remote.session_view` was on at the hub's start and its runtime opened, which is when the web app opens its React session view; a hub from before G14 leaves it out, which reads as off. Nothing names the machine. Schema: `Status` in `src/swe/remote/schema/session_v2.json` |
| `POST /v1/pair` | `{device_id, credential, name}` for a live pair token; `429 rate_limited` past 5 attempts/600s per IP |
| `POST /v1/pair/request` | unauthenticated; identifies the caller via `tailscale whois` on the peer IP (behind `tailscale serve`, the `X-Forwarded-For` client). `201 {request_id, poll_secret, code, expires_in_s, node: {name, login}, auto_approved?}`; `auto_approved: true` when owner auto-approve took it (the first poll then answers `approved`); `403 not_tailnet` when the peer can't be identified; `429 rate_limited` past 5 requests/600s per IP; `429 busy` past the pending cap |
| `GET /v1/pair/request/{id}` | unauthenticated; the poll secret goes in an `X-Pair-Secret` header (`?secret=` is still read, for older iPhone builds, but a URL lands in logs); `200 {status: pending, expires_in_s}` or `{status: denied}` or `{status: approved, device_id, credential, name}` (approved answers once, then the row is gone); `404 unknown_request` |
| `GET /v1/pair/requests` | `{requests: [{request_id, name, node_name, login, peer_ip, created_at, expires_in_s}]}`; a paired bearer OR a peer whose tailnet login matches the hub owner's |
| `POST /v1/pair/requests/approve` | `{code, request_id?}` → `200 {ok, device_id, name}`; `401`, `403 self_approval` (a device can't approve itself), `404 no_match`; 5 wrong codes deny the request |
| `POST /v1/pair/requests/deny` | `{code, request_id?}` → `200 {ok}` or `404` |
| `GET /v1/devices` | `{devices: [DeviceRow + paired_via + this_device], requests: [PairRequestRow]}`: every `devices.json` row as `device_view` (no credential), `paired_via` defaulted to `token`, `this_device` marking the caller (a `tailnet:` owner sign-in marks nothing); `requests` is the same pending-request list `GET /v1/pair/requests` serves |
| `POST /v1/devices/revoke` | `{device_id, confirm_this_device?}` → `200 {revoked, this_device, devices: [DeviceRow + paired_via + this_device], signins}`: signs one paired device out and drops its `authorized_keys` line; a `tailnet:<node>` id revokes that owner tailnet sign-in (and devices paired from it). `400 bad_device`, `404 unknown_device`, `409 already_revoked`, `409 confirm_this_device` for the caller's own row without `confirm_this_device: true`, `500 ssh_key_left` |
| `GET /v1/sessions` | `{sessions: [SessionRow + key, machine_id, ownership, attachable, continue_via?, continue_reason?, can_fork, model?, model_modes, mode?, tmux?, kept?, harness_title, pinned, pinned_at, unread], machines, server_time}` — the SessionRow fields are identical to `swe session --json`. `title` is the display name set with `/title` when there is one, else the harness's own; `harness_title` is always the harness's own. `pinned` is a bool and `pinned_at` the epoch seconds of the pin (`null` when unpinned), so a client orders the Pinned section by it. On an attached row, `mode` is the supervised channel (`tmux`, `headless`, `serve`, `appserver`) and `tmux` the `swe-…` pane name when the mode has one (`qv-…` for a pane a hub started before the rename). On an observed row whose pane a `keep` detach left running, `kept` is true and `tmux` names it, and `attachable` covers it (attach adopts the pane live, no resume flags needed). On an `attachable` row, `continue_via` says how `POST .../control {op: "attach", mode: "auto"}` would take the session over: `keeper` (resumed under a keeper, which is what the session view drives) or `attach` (only the old tmux or ACP path, which stops the terminal's own process; a kept pane is always `attach`), and `continue_reason` is why there is no keeper (the adapter's own words, or that session control is off on that machine). A body with `keeper_only: true` is refused `422 keeper_only` (the reason as the message) rather than taking the old path. Continue is refused `409 session_in_use` while a process of the harness is running with the session's folder as its current directory, whatever its arguments, unless Claude Code's own record for that process names another session (and when the processes cannot be listed; see docs/specs/G21-readonly.md). `model` is the model of the newest reply in the session's transcript, absent when unknown; `model_modes` lists the supervised modes in which the `model` control op switches it (`["tmux", "headless"]` for claude, `["tmux", "appserver"]` for codex, `["serve"]` for opencode, else `[]`). `unread` is true when the row's `last_active_at` is newer than the calling device's last-read cursor (`POST /v1/sessions/{key}/read`); a session this device never opened is judged against the later of when the device paired and when the hub's read store began, so old rows start read. `?key=<key>` answers that one row in the same shape (`sessions` holds just it, `machines` just its machine); `404 unknown_session` when the catalog doesn't hold the key. `503 catalog_loading` (whole list or `?key=`) while the hub hasn't finished reading its sessions since it started: an empty list there would tell a client every session it holds is gone, so ask again. `loading_harnesses` names the hub's own harnesses whose sessions the list may lack because no read has listed them yet (`["*"]`: nothing read yet; `[]` once all are read; a harness drops out after 10 minutes of failing): a client keeps the rows it held of those (keys without `@machine`) instead of dropping them. With `?partial=1` the whole list answers 200 once a refresh has landed, even if it read nothing of the hub machine (the satellites' rows and `["*"]`), for a client that keeps its rows that way; before any refresh it is 503 too, since the satellites' rows aren't read yet either |
| `POST /v1/sessions/{key}/pin` | `{pinned: bool}` → `200 {ok, title, harness_title, pinned, pinned_at}`. Stored on the hub, so every device agrees; works for satellite sessions. `404 unknown_session`, `422 bad_command` when `pinned` is not a bool |
| `POST /v1/sessions/{key}/title` | `{title: string}` → `200 {ok, title, harness_title, pinned, pinned_at}`. Whitespace is trimmed and collapsed to one line, the name is capped at 120 characters, and an empty string clears the override. `404 unknown_session`, `422 bad_command` when `title` is not a string |
| `POST /v1/sessions/{key}/read` | `{at?}` → `200 {ok, at}`: moves the calling device's last-read cursor for the session to `at` (epoch seconds), defaulting to now. Any `at` is capped at the later of now and the row's `last_active_at`, and a cursor never moves back, so `at` in the answer is the stored cursor. Hub-side for satellite sessions too; stored per device id in `session_reads.json`. `400 bad_body`, `404 unknown_session`, `422 bad_read` when `at` is not a number, `500 store_failed` |
| `GET /v1/sessions/{key}/events` | SSE of `message.appended`, `session.status`, `session.meta`, `session.ownership` (`ownership` plus the row's `tmux`/`mode`/`kept` on hubs that carry them), `notify`; a compaction is a `message.appended` with `kind: "compaction"`; `?last=seq` replays |
| `GET /v1/sessions/{key}/messages` | `{messages: [events], next_before, has_more}` journal backfill |
| `GET /v1/sessions/{key}/events?v=2` (or the header `X-SWE-Protocol: 2`) | the v2 stream ([G9-sync-v2.md](specs/G9-sync-v2.md)): each frame is `{v: 2, type, session, seq?, ts, turn_id?, command_id?, data}`, one of the event types of `adapters/events.py`, `session.snapshot`, `session.row` or `ping`. `?last=seq&epoch=E` (or `Last-Event-ID`) replays the events after `last` (then `session.row {row}`) when `E` is the session's epoch and the gap is at most 500 seqs, else sends one `session.snapshot`; every catch-up ends with `session.state {state, live: [{id, kind, text, turn_id?, done?}], pending: [request_id], head, epoch}` (`seq` 0). `seq` above 0 is a journaled event and the only kind with an SSE `id:` line; `message.delta` has no `seq` and always carries `offset`; `ping` is `{ts, head}` every 10 s. Schema: `Frame` in `src/swe/remote/schema/session_v2.json`. `404 unknown_session` |
| `GET /v1/sessions/{key}/snapshot` | `{session, epoch, head, boot_id, row, state, reason?, caps, open_turn, pending: [event], queue: [{command_id, text, by?, mode?, attachments?}], live, plan, tasks, checkpoints: [{checkpoint_id, files?, note?, turn_id?, seq, ts}], changes, usage, messages: [event], has_more, next_before}`: the session as v2, true at journal seq `head`. `row` is the `GET /v1/sessions` row; `messages` is the newest 200 timeline events (every durable v2 event except `session.state`, `session.caps`, `queue.updated`, `command.receipt`, `command.result`, `usage.updated`, `changes.updated`, `notify`, `tool.updated`), oldest first; `row`, `caps`, `open_turn`, `plan`, `changes`, `usage` and `next_before` may be null. The same body is the `data` of a `session.snapshot` frame. Schema: `Snapshot`. `404 unknown_session` |
| `GET /v1/sessions/{key}/commands/{command_id}` | `{ok, session, command_id, op, receipt, reason?, result?, received_at, updated_at}`: one command the hub stored (a keeper session's, or a satellite keeper's), kept 7 days after it finished. `receipt` is the stored status (`held`, `queued`, `accepted`, `rejected`), `result` the stored `command.result` data once there is one. Reads only: nothing is written, published or delivered. Listed in `features` as `command_lookup`. Schema: `CommandLookup`. `404 unknown_command` when the store does not hold the id for that session |
| `GET /v1/sessions/{key}/messages?v=2` | `{session, messages: [event], has_more, next_before}`: a page of the same timeline events as v2, newest `limit` (default 500, at most 2000) below `?before=seq`. Schema: `MessagesPage` |
| `GET /v1/sessions/{key}/queue` | `{sends: [{client_id, text, attachments, queued_at}]}`: queue-mode sends with a `client_id` still waiting for idle, oldest first; always empty for a satellite session (its queue-mode sends wait on the satellite). `404 unknown_session` |
| `GET /v1/sessions/{key}/preview?path=` | the raw bytes of one `.html`, `.htm` or `.svg` file under the session's working folder (`path` relative to it), not JSON: `Content-Type` `text/html; charset=utf-8` or `image/svg+xml`, `Cache-Control: no-store`, `Last-Modified`, `X-Content-Type-Options: nosniff` and a `Content-Security-Policy` with `default-src 'none'` and `sandbox` (no scripts, no network). Confined like the `@` file search: no absolute path, no `..`, no symlink out, regular files only, 2 MB cap. Errors are JSON: `404 unknown_session`, `422 bad_path`, `415 unsupported_type`, `403 outside_folder`, `404 not_found`, `422 not_a_file`, `413 too_large`, `403 not_readable`, `422 bad_cwd`, `422 cwd_missing`, `422 preview_unavailable` (satellite session) |
| `POST /v1/sessions/{key}/queue` | `{client_id, op: steer\|cancel\|edit, text?}` → `200 {ok, client_id, op}` (`edit` adds `text`). `404 unknown_send`, `409 not_waiting` (already sent, steered, removed or failed), `409 not_attached` (steer on an observed session), `409 queue_unsupported` (satellite session), `422 bad_command`, `429 backlog_full` (steer queue full) |
| `POST /v1/issues/resolve` | `{repo: "owner/repo", number, harness, prompt?, context?, model?, effort?}` → `202 {ok, launch_id, state: "pending", note: "preparing worktree"}`; follow it with `GET /v1/launches/{launch_id}`, whose `note` names each step while pending ("Cloning mirror…" on a repo's first run, "Creating worktree swe/issue-<n>…", "Starting <harness>…"), whose `cwd` is the worktree once made, whose `title` is the name the session gets on adoption (`<owner>/<repo>#<n> <issue title>`), and whose `origin` is the `TaskRef` the launch was for (the launch links to that task in `tasks.json` while pending, the session on adoption). Hub machine only. `400 bad_body`; `422 bad_command`, `not_pinned` (repo not pinned on the hub), `not_launchable`, `launch_failed` (no tmux), `gh_unavailable` (gh missing or signed out; the message says which); `409 unsupported_launch_option` (a `model`/`effort` the harness's launch can't take, see `POST /v1/sessions`); `409 resolve_pending` while another resolve of the same issue is still starting in its worktree |
| `POST /v1/issues/comment` | `{repo: "owner/repo", number, body}` → `200 {ok, github, repo, number, comment: {author, body, created_at, url}, machine, machine_id}`: posts `body` (trimmed) on a pinned repo's issue as the hub's `gh` login, through `swe gh issue comment`'s code with the text on `gh`'s stdin, never argv; then drops the issue's cached reads. Paired phone or owner device only. `400 bad_body`; `422 bad_repo`, `bad_issue`, `bad_comment` (not a string, or blank), `comment_too_long` (over 65,536 characters); `404 not_pinned`; `409 gh_unavailable`, `gh_auth_required`, `gh_upstream_error` (the `gh auth status` check itself failed or timed out); `404 unknown_issue` and `502 comment_failed` carry `gh`'s words |
| `GET /v1/issues` | `{repos: [{name, status, issues: [GhIssue + mine + agent_running?], error?}], machine, machine_id, github, env_blocked?, fetched_at}` — every pinned repo's issues through the shared 60s `gh` cache; `mine` is the hub's `gh` login authoring the row, `agent_running` joins the row when the task store has the issue's task linked to an active session or a pending launch (absent otherwise). `?state=open|closed|all` picks the `gh issue list --state` the rows come from (`open` default; a non-`open` list caches apart from the open slot `tasks.py` shares); anything else is `422 bad_state`. A repo failure keeps its `status`/`error`, `env_blocked` answers before any fetch when `gh` is missing or signed out, `?refresh=1` bypasses the cache |
| `GET /v1/issues/{owner}/{repo}/{n}` | `{github, repo, machine, machine_id, status, issue: GhIssueDetail, error?, fetched_at}` — `GhIssueDetail` carries `branch` (`swe/issue-<n>`), `worktree` and `suggested_prompt`, what a resolve would start with. `400 bad_repo`, `422 bad_issue`, `404 not_pinned`; a `gh` failure answers `200` with `status`/`issue: null`/`error` |
| `GET /v1/pulls` | `{repos: [{name, status, pulls: [GhPr + mine + review_requested + agent_running], error?}], machine, machine_id, github, env_blocked?, fetched_at}` — every pinned repo's open PRs through the shared 60s `gh` cache; a repo failure keeps its `status`/`error`, `env_blocked` answers before any fetch when `gh` is missing or signed out, `?refresh=1` bypasses the cache. `agent_running` is true when the task store has the PR's task linked to an active session or a pending launch |
| `GET /v1/pulls/{owner}/{repo}/{n}` | `{github, repo, machine, machine_id, status, pr: GhPrDetail + association + checkout_trusted + worktree + suggested_prompt, error?, fetched_at}`: `association` is the PR author's `author_association` in capitals (`OWNER`, `MEMBER`, `COLLABORATOR`, `CONTRIBUTOR`, `NONE`, ...; `""` when the read failed), `worktree` is where an open checks the PR out, `suggested_prompt` the review brief an open would start with (title and body quoted as untrusted data only when `association` is `OWNER`, `MEMBER` or `COLLABORATOR`; failing check names always quoted), `checkout_trusted` true when an open may start an agent in the checkout without `trust_checkout` (`cross_repository` is false, or `association` is `OWNER`, `MEMBER` or `COLLABORATOR` and `head_owner` equals `author`, ignoring case, both non-empty; a blank or missing `head_owner` never counts); when it is false a client warns before it opens. `400 bad_repo`, `422 bad_pr`, `404 not_pinned`; a `gh` failure answers `200` with `status`/`pr: null`/`error` |
| `POST /v1/pulls/{owner}/{repo}/{n}/open` | `{harness, prompt?, model?, effort?, trust_checkout?}` → `202 {ok, launch_id, state: "pending", note: "preparing worktree"}`, the same launch shape as an issue resolve: `note` steps "Cloning mirror…" / "Checking out PR #<n>…" / "Starting <harness>…", `cwd` is the detached `refs/pull/<n>/head` checkout under `~/.swe/worktrees/<owner>__<repo>-pr<n>`, `title` is `<owner>/<repo>#<n> <pr title>` on adoption, and `origin` is the PR's `TaskRef`, as on a resolve. Unless the PR's `checkout_trusted` holds or `trust_checkout` is `true` (a strict bool, false when absent), the launch settles `failed` before any checkout or harness, its `note` starting "Not started:" and naming `swe gh pr worktree` as the review-by-hand route; a PR that can't be read is refused the same way, even with a `prompt`. `400 bad_body`; `422 bad_repo`, `bad_pr`, `bad_command`, `not_pinned`, `not_launchable`, `launch_failed`, `gh_unavailable`; `409 unsupported_launch_option`; `409 open_pending` while another open of the same PR is still starting |
| `GET /v1/tasks` | `{tasks: [TaskRow], repos?: [{name, status, error}], github, linear, notion, env_blocked?, machine, machine_id, fetched_at?}` — the hub's work-item store overlaid on the sources' open items (GitHub: every pinned repo's open issues and PRs, the same cache `/v1/pulls` reads; Linear: the configured key owner's assigned issues plus configured teams', via `api.linear.app/graphql`; Notion: the configured databases' rows owned by the configured user, via `api.notion.com/v1`). `TaskRow` is the `TaskRef` fields plus `{id: "source:kind:scope:ref" lowercased, state, sessions: [session keys], launches: [launch ids], agent_running, linked, last_active_at, created_at?, pr?, updated_at?, state_source, status}`; `state` is derived `open` → `in_progress` → `pr_open` → `merged`\|`closed`, a sort and group key that clients never show as text — for an issue, `pr` is the PR on its `swe/issue-<n>` branch, or the pre-rename `quiver/issue-<n>` (open or merged), for a pull the PR itself, and a Linear `started` state reads `in_progress` on its own. `agent_running` is true while a linked session is `active` or a linked launch is still pending. `?refresh=1` bypasses the cache. Each source reports its env block: `github` as `gh` plus top-level `env_blocked` when it blocks, `linear` and `notion` each as `{status: disabled\|ok\|auth-required\|bad-config\|upstream-error, login, error}` (`disabled` = no such section in `config.json`, `bad-config` = a malformed setting like a non-list `teams` or a Notion property the database doesn't have; a blocked source still serves its stored links with last-known state). `state_source` says where a row's `state` and `pr` came from: `live` (a source read it this round), `cached` (a stored task no source could read this round, because the source is blocked or down or the task is past the 24 most recently active and off the open list; both are its source's last reported values from `cache/task_states.json`, to show as last known), `links` (a stored task never read, so `state` is inferred from its links alone). `status` is the label clients show, in the source's words: for GitHub, `Agent running` while `agent_running`, then `PR open`, `Merged` or `Closed`, `Draft` for a draft pull, otherwise `Open` (a linked session that has ended reads `Open` again); for Linear, the workflow state's own name (`In Review`), or the ladder's word when no read gave one. A `github` block of `upstream-error` (gh timed out or failed) sets no `env_blocked`: GitHub rows are then the store's last-known ones, and clients say so |
| `POST /v1/sessions/{key}/task` | `{task_ref: TaskRef}` (or the ref itself as the body) → `200 {ok, task_id, sessions}`: links the session to the task in `tasks.json` (0600, hub-side — works for satellite session keys). A GitHub task the store doesn't hold yet must be in a repo the hub has pinned (stored under the pin's spelling); one already stored takes links whatever its repo. `400 bad_body`, `422 bad_command`, `422 not_pinned`, `404 unknown_session`, `500 store_failed` |
| `DELETE /v1/sessions/{key}/task` | `{task_ref: TaskRef}?` → `200 {ok, unlinked: [task_id]}`: drops the session's link to that task, or to every task without a ref. `404 unknown_session` |
| `GET /v1/events` | global SSE (all sessions + `machine.*`) |
| `GET /v1/inbox` | `{items: [{key, machine_id, harness, agent, title (the display name when set), cwd, status, last_active_at, request_id?}]}`: pending approvals (`status: approval`, any age), plus sessions in `followup`/`error`/`interrupted` active in the last 3 days, minus rows this device dismissed. `?done=1` adds sessions finished since the hub's local midnight as `status: done`. Unread GitHub notifications follow as one group, newest first: `{kind: "github", key: "gh:<thread id>", repo, subject_type: pr\|issue\|ci\|release\|other, title, reason: review_requested\|assignee\|mention\|comment\|ci_fail\|<github's name>, url, gh_thread_id, updated_at, unread: true, status: "github", last_active_at}` — `last_active_at` is `updated_at` in epoch seconds; being unread, these never hit the 3-day cutoff. Mark a thread read with `POST /v1/app/inbox/read` `{"ids": [gh_thread_id]}` |
| `POST /v1/inbox/dismiss` | `{key, last_active_at}` → `200 {ok}`; hides the row for this device until its `last_active_at` moves past the given one — for a `gh:<thread id>` key, until GitHub bumps the thread's `updated_at`. `422 bad_dismiss` without a key or a numeric `last_active_at` |
| `POST /v1/sessions` | `{harness, cwd, prompt, machine?, model?, effort?, yolo?, provider?, trust_checkout?}` → `202 {ok, launch_id, state: "pending", note}` (`queued: true` for a satellite); follow it with `GET /v1/launches/{launch_id}`. `model` and `effort` are optional single tokens (`[A-Za-z0-9][A-Za-z0-9._:/+@-]{0,127}`, so never a leading `-` or whitespace); absent or `""` means the harness's own default. `model` goes on the harness's command line as its harness.json `capabilities.model` declares (`--model`, `-m`, droid's `--settings <file>`, `opencode mini -m <provider/model>`); `effort` is typed as `/effort <v>` (claude). `yolo` is a strict bool: `true` appends the harness's approval-bypass argv as `capabilities.yolo` declares (`--dangerously-skip-permissions`, `--yolo`, `--auto`, ...), absent or `false` runs the usual checks. `provider` is a slug (`[a-z0-9][a-z0-9_.-]{0,63}`): the launching machine reads that provider's key from its own keys file and starts the harness with only that provider's variables, as `capabilities.provider` declares; `422 unsupported_provider` when the harness doesn't declare the slug or the machine has no key for it. `trust_checkout` is a strict bool: a `cwd` inside a PR checkout (`~/.swe/worktrees/<owner>__<repo>-pr<n>`) launches only when the PR passes the open route's `checkout_trusted` rule or `trust_checkout` is `true`, else `409 untrusted_checkout` (on a satellite that reports `checkout_gate` the launch fails there with the same note; for one whose row doesn't, the hub answers `409 untrusted_checkout` itself, queuing nothing, when `cwd` reads as a `.swe/worktrees/<owner>__<repo>-pr<n>` path; that row check is early feedback only, and the hub never delivers such a launch to a command stream opened without `checkout_gate=1`, settling it `failed` instead). `422 bad_command` for a bad shape; `409 launch_pending` while another launch of that harness is still waiting to be adopted in the same folder (the message names its tmux pane; one new session per folder at a time), `409 unsupported_launch_option` for a pick the harness's launch can't take (no `capabilities.model`/`capabilities.yolo`, a bare opencode name, a satellite whose row doesn't list the harness in `model_at_launch`/`effort_at_launch`/`yolo_at_launch`); also `422 not_launchable`, `bad_cwd`, `launch_failed`, `429 backlog_full`. See docs/remote-control.md |
| `GET /v1/machines` | `{machines}`: each row carries `launchable`, `harness_names`, `untracked_harnesses`, `model_at_launch`, `effort_at_launch` and `yolo_at_launch` (harnesses whose launch takes that pick or switch), `providers_at_launch` (`{harness: [slug, ...]}`, providers the harness takes whose key is set on that machine; slugs only, never a value), `provider_names` (`{slug: label}`), `recent_models` (`{harness: [model, ...]}`, each launchable harness's recently used models, newest first, at most 5, junk names dropped), `last_models` (`{harness: model}`, the head of each list) and `checkout_gate` (true when that machine's swe refuses a launch into one of its own PR checkouts without the PR's trust or `trust_checkout`; a satellite reports it in its `POST /v1/agent/register` body, and every register rewrites it; it only lets `POST /v1/sessions` refuse early, since delivery reads the flag on the command stream request instead) |
| `GET /v1/app/overview?period=&tz=&machine=&rescan=1` | the web app's Overview: `{period, time_zone, range: {start_day, end_day} \| null, first_day, totals: {tokens, input, output, cache_read, cache_write, reasoning, cost_usd, unpriced_tokens, unpriced_models}, harnesses: [{harness, tokens, cost_usd, share, models}], days: [{date, tokens, input, output, cached, cost_usd}], quick: {active_days, tokens_per_day, busiest_day}, top_models: [{model, tokens, share, harnesses}], heatmap: {weeks, days: [{date, tokens, cost_usd, level} \| {date, future}]}, scanned_at, notes, machine, first_run}`. `first_run` is true while the hub machine has no shared `~/.swe/AGENTS.md` (the Setup page's own check), so Overview can offer setup. `period` is `today` \| `7d` \| `month` (default) \| `30d` \| `90d` \| `365d` \| `all`; `tz` is the browser's IANA zone for day boundaries. Also `machines: [{id, name, hub, reported_at, tokens, cost_usd}]` (the hub, then each satellite that reports daily totals, each with its own figures for the period) and `machine_filter`: `machine=` empty or unknown adds every machine up (`"all"`), the hub's id is its own ledger only, a satellite's id is that satellite's daily rows only (no `top_models`). Satellite rows count on their own local dates. Built by `ledger/overview.py`; see docs/web-app.md |
| `GET /v1/app/sessions?rescan=1` | the web app's Sessions: `{sessions: [{key, id, harness, agent, title, cwd, project, project_key, last_active_at, status, location, machine_id, machine, remote, resume, mirrored, ownership, attachable, mode, tmux, kept, model, harness_title, pinned, pinned_at, can_fork, usage, duration_s, trivial, unread}], ledger_harnesses, open_terminal, scanned_at, notes, machine}`. Rows are `/v1/sessions`' catalog; `mode`, `tmux` and `kept` are its supervised fields (empty/false when none); `usage` is `{tokens, input, output, cache_read, cache_write, reasoning, cost_usd, unpriced_tokens, events, first_ts, last_ts, models: [{model, tokens}]}` over all history, joined by `(harness, id)` for hub-machine rows only, else null. `project_key` is the lowercased project, or `other` for hash-like names; `trivial` marks a short or empty session the page hides by default; `ownership` (`attached` \| `observed`) and `attachable` are the catalog's, for the page's chat (docs/web-app/sessions.md). `title`, `harness_title`, `pinned`, `pinned_at` and `can_fork` are the catalog's, as on `GET /v1/sessions` (`pinned_at` is null when unpinned). `unread` is the calling device's flag, as on `GET /v1/sessions`. `mirrored` is the catalog's (false when a row lacks it): the harness deleted the transcript and swe lists its read-only copy; the page then forces `resume` null, `attachable` and `can_fork` false, and `trivial` false (no ledger usage is expected for it). `open_terminal` is true when the hub can open a terminal on a pane (macOS). `loading_harnesses` is `GET /v1/sessions`' (the page keeps its rows of those and reads again in the background until it is empty). Built by `webapp/sessions.py` and `ledger/sessions.py` |
| `GET /v1/app/harnesses` | the web app's Harnesses: `{harnesses: [HarnessRow], window_days, machine}`, the rows of `swe list --scope=all --json` for the hub machine (archived included, `rate_limit` always null; the Accounts page reads limits from `/v1/usage`). `503 registry_unavailable` when the registry can't be read |
| `GET /v1/app/tasks` | the web app's Tasks: the `GET /v1/tasks` answer verbatim — `{tasks: [TaskRow], repos?, github, linear, notion, env_blocked?, machine, machine_id, fetched_at?}` — plus two joins on each `TaskRow`: `session_rows`, its linked session keys joined to catalog rows trimmed to `{key, id?, harness, agent, title, status, cwd, machine, machine_id, remote, ownership, attachable, last_active_at, trivial}` (`{"key", "gone": true}` for a key the catalog lost, `{"key", "loading": true}` for one missing while the hub hasn't read its harness yet, as `catalog_loading` answers on the per-session routes; a remote row's `machine` is its name from `machines.json`), and `launch_rows`, its linked launch ids joined to live launch views `{id, state: pending\|started\|failed\|untracked, harness, note, key, cwd, machine}` (a launch the hub forgot is left off). `?refresh=1` bypasses the cache as on `/v1/tasks`; `?harnesses=1` answers only `{harnesses: [{name, display_name, tracked, launch_model, launch_effort, launch_yolo, last_model, recent_models}], machine}` (`launch_model`/`launch_effort`/`launch_yolo`: the launch takes that pick or switch; `recent_models`: the harness's recently used models, newest first, at most 5; `last_model`: its head, "" when none) — `catalog.launchable_harnesses`. Built by `webapp/pages/tasks.py`; see docs/web-app/tasks.md |
| `GET /v1/app/hooks?stats=<24h\|7d\|30d>` | the web Hooks page's run counts: `{state: "ready", window, since, until, sources, totals, hooks: [HookRun]}` once the read is done, `{state: "loading", window}` while it runs (ask again in a second or two). `sources`, `totals` and the numeric fields are `swe hooks stats --json`'s; `HookRun` is one of its `--sum-harnesses` rows (so no `harness`; `harnesses: [name]` lists the ones that ran it) plus `recent`: the five newest runs, newest first, each a `HookEvent` as `swe hooks log --json` prints it, and `uncertain` is the same list. The page joins a row to the list by `source_paths` against the list row's `source_path`, as the Mac app does; list and detail rows carry no names to match on. The read backfills from Claude Code transcripts and can take seconds, so no request runs it: a background thread does, one per window, and an answer is reused for 30 seconds (an older one is served while the next read runs). `refreshing` is true while a newer read runs behind an answer older than its 30 seconds (keep asking until it is false); `&refresh=1` (the Refresh button) starts a new read even inside them. `422 bad_window` for any other window; `503 stats_unavailable` when the read failed (retried after 5 seconds). Built by `webapp/pages/hooks.py`; see docs/web-app/hooks.md |
| `GET /v1/app/<page>` · `POST /v1/app/<page>/<action>` | a web app page plugin (`swe/webapp/pages/<page>.py`); each payload is documented in `docs/web-app/<page>.md`. `404` for an unknown page or action, `403 bad_origin` on a cross-site POST, `503 page_unavailable` when the page can't read its source |

An `approval.requested` with `auto: true` was answered by the channel
itself (an ACP launch with Autonomy on picking the allow-once option);
its `approval.resolved` follows with `decision: "allow"` and `source:
"autonomy"`, and no push goes out for it.

`message.delta` is live text for a reply still being written (Codex
app-server, opencode serve, headless Claude and ACP sessions only; a
tmux session never streams). The envelope has no `seq` and its SSE frame no
`id:` line: deltas are never journaled, never replayed, and must not
move a client's resume cursor. `data` is `{id, kind, text, seq, done}`:

| Field | Meaning |
|---|---|
| `id` | the channel's id for the streamed message (Codex item id, opencode part id, `<Claude API message id>:<block index>`); one bubble per id |
| `kind` | the RemoteMessage kind it will become: `assistant`, or on ACP sessions also `thinking` (thought chunks) and `tool_use` (a tool call's title). Clients draw only `assistant` and keep the rest for matching |
| `text` | the cleaned, redacted text appended since this id's last delta (concatenate in `seq` order) |
| `seq` | this id's delta count, from 1; a gap means one was dropped, so stop drawing that bubble and wait for the final message |
| `done` | true on the id's last delta |

The source machine coalesces: at most one delta per id every 100 ms,
plus the `done` one. The final `message.appended` stays the record and
replaces the bubble. The transcript does not carry the channel's id, so
a client matches by order: the next `message.appended` of the same
`kind` in the session replaces the oldest open bubble of that kind, and
later deltas for a replaced id are dropped. A client that does not know
`message.delta` ignores it and sees no change.

`message.appended.data` is a RemoteMessage: `{kind: user|assistant|
thinking|tool_use|tool_result|compaction|system|approval|error, text,
ts, tool: {name, call_id, args_summary, args_full}?, result_ref?,
duration_s?}`. `duration_s` is on `thinking` only: how long the model
thought, in seconds rounded to 0.1, and absent when unknown (clients
then show plain "Thought"). For Claude Code and Codex it is the gap from
the record before the thinking record to the thinking record, because
both write each block as its own record when the block finishes; for
opencode it is the part's own `time` span. It is set when the message is
first emitted and never patched later.
Writes (`POST /v1/sessions/{key}/message|approval|control`, `POST
/v1/sessions`) answer `409 not_attached` while a session is `observed`.

`POST /v1/sessions/{key}/message` takes `{text, mode: queue|steer,
attachments: [refs], client_id?}` and answers `202 {ok, queued: true,
client_id, waiting}` — the send runs off the request: `queue` waits for
the session to leave `active` (`waiting` reports whether it is), `steer`
writes immediately. `client_id` is optional, 1-64 chars of
`[A-Za-z0-9_-]`, and comes back both in the response and in the
`command.result` event so a client can settle an optimistic bubble.
`require_keeper: true` (listed in `features` as `require_keeper`) makes
the post the keeper path's or nothing: a session no keeper holds, here
or on its satellite, answers `409 not_kept` and nothing is stored or
queued. A client sets it to repeat a message under its id safely
(docs/specs/G11-client-core.md, "Keeper-only posts and command
lookups").

The send's outcome lands as a `command.result` event on the session key
(same shape satellite results use): `{command_id, op: "message", ok,
note, degraded, client_id}`. Validation failures (bad body, unknown
attachment) still answer synchronously — `400`, `422` — before the 202.
A second send under a `client_id` that is still waiting in queue mode is
`409 duplicate_client_id`.

A waiting queue-mode send can be acted on through `POST .../queue`:
`steer` sends it now as a steer (its `command.result` arrives like any
steer's, `degraded` included), and `cancel` drops it and emits its
`command.result` at once with `ok: false`, `note: "removed before
sending"` and `cancelled: true`. `cancelled` appears only on a removed
send, so a client can tell a removal from a failure. Exactly one
`command.result` is emitted per send, whichever side wins a race.
`edit` takes a non-empty `text`, replaces the waiting send's text in
place and answers `200 {ok, client_id, op, text}`; it emits no event.
An edit that answers `200` is always the text that goes out.

For sessions owned by a satellite (`key@machine`) the same route returns
the same `202` shape, except `waiting` is always `false` — the satellite
re-reads status and decides for itself.

The CLI side of remote also speaks `--json`:

| Command | `data` |
|---|---|
| `swe remote status --json` | `{hub: {ok, v} or {ok:false}, hub_addr, machines: [{id, name, online, last_seen_at}], devices: [DeviceRow]}`; exits 1 when the hub is unreachable but still emits the envelope |
| `swe remote devices --json` | `{devices: [DeviceRow]}`; `--revoke=<id>` → `{revoked, ok}`; `--requests` → `{requests: [PairRequestRow], auto_approve_owner}`; `--auto-approve=on|off` → `{auto_approve_owner}`; `--approve=<code>` → `{ok, device_id, name, node_name, login}`; `--deny=<code>` → `{ok}`. A code that matches nothing answers `{ok: false}`; `--approve` then exits 1 but `--deny` exits 0, so read `ok`. `--request-id=<id>` holds either to that one request; wrong `--approve` codes count toward the request's five-try lockout, wrong `--deny` codes don't |
| `swe remote agent --status --json` | `{configured, hub, supported, problem, installed, running, service, program, log, hub_installed}`: `configured` is true when `agent.json` holds a hub and a credential (`hub` is that URL, never the credential); `supported` is false with `problem` saying why when this machine has no launchd or systemd user manager; `installed` and `running` describe the satellite's own LaunchAgent or systemd unit at `service`, `program` is its command line (null when not installed); `hub_installed` is true when this machine's hub service is installed, which makes `--install` refuse. `--install --json` and `--uninstall --json` do the action, print its prose and any refusal on stderr, and emit the same report after it (nothing on stdout when they fail) |
| `swe remote pair --json` | `{host, port, token, name, url, deep_link, expires_in_s}` — `url` opens the web app's pair handler (`/#pair=…`), `deep_link` is the `quiver://pair?…` form for the iOS app; `expires_in_s` is the token TTL |
| `swe remote setup --json` | `{ready, platform, url, steps: [SetupStep]}` in order: `tailscale.installed`, `tailscale.signed_in`, `tailscale.magicdns`, `tailscale.https`, `tailscale.cert`, `hub.service`, `hub.reachable`, `phone.paired`. `SetupStep` is `{id, title, state, detail, action}`; `state` is `ok`, `todo` (SWE does it with `--apply`), `needs_you`, `failed` or `blocked` (waits for an earlier step). `action` is null or `{kind, label, url? , app?, command?}` with `kind` `open` (a URL), `launch` (a macOS app), `command` (to copy), `apply` (run `swe remote setup --apply`) or `pair`. `url` is the https address phones reach, or `""` before MagicDNS. `--apply` emits the report after doing every `todo` it can; `--recheck` fetches the certificate again instead of using the cached result |
| `swe remote notify --json` | `{notify: {url?, topic?, ntfy_token?, enabled, action_credential?}}` with credential fields redacted to `***` |
| `swe remote ssh --json` | `{enabled, user, port, listening, host_keys: [{key, fingerprint}], devices: [{id, name, fingerprint, installed, revoked}]}`; `--on`/`--off` apply first, and `devices` lists only devices that sent a key |

`DeviceRow`: `{id, name, created_at, last_seen_at, revoked}`.

## Shape notes

- `swe mcp gateway` fixtures (`swe-mcp-gateway-*.json`): written and held
  byte for byte by `tests/test_mcp_gateway.py` (`GatewayEndToEndTest`),
  which runs `swe` against a throwaway `HOME` and a stand-in `warp-gate`
  that prints real warp-gate output captured once from source
  (`tests/fixtures/warp_gate/`, served on scratch port 58478). The Mac
  app decodes `status`, `services`, `connect`, `install` and `mode` in
  `SWECore/Mcp/WarpGate.swift` (`WarpGateStatus`, `WarpGateServices`,
  `WarpGateConnectResult`, `WarpGateSettingsResult`,
  `WarpGateModeResult`), and the three gateway fields of a sync target
  in `McpSyncReport.Target`; `WarpGateTests` reads each fixture. `tools`,
  `set`, `share`, `add` and `update` decode in the same file
  (`WarpGateSheetTests`). In the
  status fixture `binary` is rewritten to `/usr/local/bin/warp-gate`,
  since the real value is the path of that run's stand-in.
  `swe-mcp-gateway-connect.json` and `swe-mcp-sync-single.json` are held
  the same way by `tests/test_mcp_gateway_single.py`
  (`ContractFixturesTest`).
- In `single` mode `swe mcp list --json` changes with the files it reads:
  a shared hub server sits in no connected harness's file, so its row
  has no connected harness under `harnesses`, and the `warp-gate` entry
  is a row of its own with `in_hub: false`. `swe mcp gateway services`
  is the view of what a connected harness reaches.
- `Harness`: `state` is `active` | `starred` | `archived`; `rate_limit` is
  null unless `--usage` and starred; `sessions_100d` decodes through the
  custom key `sessions100D`. `archived` carries `reason`, `archived_at`,
  `usage`, or is null. `no_reading` says why `rate_limit` is null:
  `signed_out` (no credential swe can read with), `error` (credentials,
  but the fetch failed), or null with a reading, without `--usage`, or
  when swe can't tell. Readers that predate it keep showing "no reading";
  treat any other value as null.
- `Harness.issue` (with `--usage`): `{status, remedy}` when the row's usage
  read failed or came back as a sentinel, null on a healthy row. `status` is
  the same vocabulary as `swe harness usage`, finer than `no_reading`.
- `Remedy`: `{kind, title, summary, steps: [str], command?, url?}` from
  `harness/remedies.py`'s `REMEDIES`. `kind` is `relogin`, `run-command`,
  `open-app`, `grant-permission` or `retry`; `command` is a line to copy or
  run in a terminal, `url` a link to open (the macOS privacy pane for
  `grant-permission`). `swe doctor`'s `usage.*` findings carry the same fix.
- `RateLimit`: `status`, `used_percent`, `remaining_percent`,
  `limit_reached`, `reset_at`, `window`, `window_seconds`, `plan_type`,
  `remaining_units`, `total_units`, `fetched_at`, `windows`,
  `extra_usage_usd` (`extraUsageUsd`), `on_demand`, `free_model_reset_at`.
  `free_model_reset_at` is an optional epoch-second UTC deadline observed
  in Devin's CLI error logs. It indicates a separate free-model block only
  while in the future; null, absent or expired means unknown allowance,
  never unlimited or 0% used. It does not alter the plan's quota windows
  or `limit_reached`. Providers differ:
  Claude reports one `7d` window, Cursor several windows plus `on_demand`,
  Devin `1d`/`7d` plus `extra_usage_usd`. A `windows` entry can carry
  `unavailable: true` when the provider left that meter unread — the
  figures are the last known values, and `as_of` (epoch seconds) is when
  they were read; absent keys mean a normal, current window.
- `InstallableHarness`: `uninstall` is an install-method object (`via`,
  `package`, `command`, `available`) for an installed harness whose binary
  resolves into a package manager's tree, else null. `via` is `cask`,
  `brew`, `npm`, `uv` or `nix`; a vendor script install has none.
  `path` is the install evidence — the binary on PATH, or for a
  GUI-only provider its `.app` bundle or Homebrew Caskroom record — and
  `installed` follows it. `app` is the provider's `.app` bundle when one
  is on disk; for a provider with its own CLI it stays informational
  (the IDE existing does not mark the command installed), for a
  GUI-only provider it is what made `installed` true. `website` is the
  vendor's download page for providers swe has audited; absent, or
  null, for the rest.
- `McpInventory`: `harnesses` lists every config read; `servers` carry
  `args`, `command`, `conflict`, `detail`, `env_keys`, `harnesses`,
  `header_keys`, `health` (a string, not an object), `name`, `transport`,
  `url`, `variants`.
- `DoctorReport`: `ok` plus `findings` (`check`, `severity`, `message`,
  `fix`, optional `harness`, `action`, `via`). A finding may also carry
  `source` (the file or place behind it, e.g. `~/.claude/settings.json`)
  and `remedies`: the ways out, best first, each `{kind, title, detail?}`.
  `kind` is `action` (swe can run the fix; `action`/`via` name it),
  `agent` (a `prompt` to hand a coding agent), `command` (a `command` to
  copy) or `steps` (manual work, `steps` listed). An `action` remedy can
  carry the target the runner edits: `script` + `settings` + `targets`
  (the missing command tokens, so a working entry that shares the
  basename survives) for `undeclare`, `settings_entries` + `cli_entries`
  for `marketplace-drop`, `id` (the `swe find plugins` drift id) for
  `plugin-fix` and `plugin-reinstall`, `path` (the broken link) for
  `dangling-link`, `tool` + `server` for `mcp-sync`. `fix` stays the one-line summary for clients
  without remedy support. The command may exit nonzero with valid JSON,
  so the client is called with `allowFailure`.
- `swe doctor --fix --json`: `{dry_run, ran, fixed, still_failing,
  skipped, not_cleared, fixable_left}`. `ran` lists each fix as `{action, fix, findings, error}`
  (`findings` are `{check, message, harness?}`; one `setup`, `discover`
  or `init` run covers every finding naming it), `fixed` the findings
  gone afterwards, `still_failing` the full findings in scope still
  there, `skipped` the ones whose only fixes need a click (`actions`
  lists them), `not_cleared` the ones whose batch fix ran cleanly but
  left them (a person decides next), `fixable_left` the ones a batch fix
  still waits for (never run, or failed). `fixed` counts findings a
  step revealed too. Exits 1 when a fix failed or `fixable_left` is not
  empty.
- `SessionListPayload`: `sessions` (`id`, `harness`, `agent`, `cwd`,
  `title`, `title_source`, `last_active_at`, `status`, `resume`) plus
  `failures` for parsers that crashed.
- `PluginCatalog`: `harnesses`, `actions`, `marketplaces` (each with
  `harnesses` metadata and `plugins`), `errors`. Plugin `components` keys
  like `mcp_servers` stay snake_case in saved snapshots. Per-harness state may
  include `allowed_actions`: an explicit list of supported verbs. Empty or
  malformed lists offer no actions; absent retains legacy state-based actions.
  Devin offers only native removal; OpenCode file plugins offer on/off/removal.
  File plugins may have a file (rather than directory) in `path`.
- No `--json` output carries secret values; MCP env/header values arrive
  as key names only.

### `swe wt` shapes

Pinned for the Mac and web Worktrees pages; the Python API in
`swe.worktrees` (`list_worktrees`, `show`, `add`, `remove`, `lock`,
`unlock`, `move`, `prune`, `slim`) returns the same `data` dicts and
raises `WorktreeError(code, message)`. A failure prints
`{"schema": 1, "error": {"code", "message"}}` on stdout and exits 1 (2 for
`bad_args`). Codes: `bad_args`, `bad_config` (config.json exists but
cannot be read, so protections are unknown), `not_a_repo`, `not_found`,
`not_safe`, `exists`, `git_failed`, `io_error`, `gh_unavailable`, `busy`.
Value flags are `--name=value` only, as everywhere in swe.

The worktree object `W`: `{path, repo, main_checkout, branch, head, state,
pr, last_commit_at, size_bytes, rebuildable_bytes, dirty, untracked,
locked, lock_reason, harness}`. `repo` is the GitHub `owner/name` or null;
`main_checkout` the main checkout's path; `branch` null when detached;
`state` one of `merged-clean`, `merged-dirty`, `open-pr`, `no-pr`,
`orphaned`, `unknown`, `protected` (`~/.swe/cache/install/src` and
`worktree.protect`), `main` (the main checkout, which `list` includes);
`pr` is `{number, url, state}` or null; `last_commit_at` ISO-8601;
sizes are `du` estimates in bytes, null with `--no-size`; `dirty` means
tracked changes or untracked files outside the repo's ignore list;
`harness` is `claude`, `codex`, `devin`, `swe-pr` or `other`. Additive
extras: `detached`, `changes`, `reason` (why it has its state), `hold`
(why prune keeps it whatever its state, or null), `location`,
`registered`, `rebuildable` (`[{path, bytes}]`).

| Command | `data` |
|---|---|
| `list [--all] [--repo=PATH] [--no-size]` | `{scope: "repo"\|"all", generated_at, worktrees: [W], repos, totals: {count, by_state, size_bytes, rebuildable_bytes, prunable, prunable_bytes}}` |
| `show PATH` · `lock PATH [--reason=R]` · `unlock PATH` · `move PATH NEW_PATH` | `{worktree: W}` |
| `add REPO (--branch=B [--new] [--base=REF] \| --pr=N) [--path=P]` | `{worktree: W}`; default path `../<repo folder>-worktrees/<branch, / as ->` (`pr-<N>`) |
| `remove PATH [--force] [--delete-branch]` | `{removed, freed_bytes, branch_deleted}`; main and protected are always `not_safe`, anything else not `merged-clean` (or locked) without `--force` too |
| `prune [--all] [--repo=PATH] [--yes] [--include=merged-dirty] [--branch=B] [--auto] [--delete-branches]` | `{dry_run, candidates: [W], removed: [path], skipped: [{path, reason, state}], freed_bytes, estimated_bytes, branches: [{repo, branch, reason, error?}], registrations, log, scope, repos}`; on a dry run `removed` is empty and `freed_bytes` the `du` estimate, with `--yes` it is free space measured before and after |
| `slim [PATH \| --all \| --repo=PATH] [--days=N] [--yes]` | `{dry_run, dirs: [{path, bytes, worktree}], freed_bytes, estimated_bytes, days, skipped, log}`; `--days` defaults to 14 for a scope, 0 for a PATH |

### `swe gh` shapes

All GitHub data comes from the ambient `gh` login; no tokens are stored.
Repo resolution is `--repo=` first, then the working directory's git
remote, then every pinned repo — a bare query outside a checkout runs
against all pins, so `results` is always a list of per-repo entries.
`--repo=` takes a comma list (`--repo=a/b,c/d`) which resolves every
part in order; one bad part fails the command before any fetch.

- `GhEnv`: `{"status", "login", "error"}` — `status` is `ok` |
  `unavailable` (gh missing) | `auth-required` | `upstream-error`
  (the `gh auth status` probe itself failed, e.g. a timeout — not proof
  the login is gone). `error` carries the probe failure or is null. On a
  blocked env the command exits 1, prints the reason to stderr, and
  still emits the envelope with empty results.
- `GhResults`: `{"github": GhEnv, "results": [entry]}` where each entry
  is `{"repo", "status", <rows>, "error"?}`. `status` is `ok` |
  `not-found` | `unavailable` | `auth-required` | `upstream-error`; on
  `ok` the row list is populated, otherwise it is `[]`/`null` and
  `error` carries gh's stderr. Distinguish `ok` + empty rows (a repo
  with no PRs) from an upstream failure.
- `PinnedRepo`: `{"name": "owner/repo", "added_at": epoch}`.
- `GhCatalog`: `{"repos": int, "synced_at": epoch, "owners": [name]}` —
  the synced repo store `swe gh repo search` reads; `synced_at` is when
  the last `swe gh sync` wrote it. Null until the first sync.
- `RepoHit`: `{name, description, stars, updated_at, url}`.
- `GhPr`: `{number, title, state, draft, author, head_owner, branch,
  base, labels, mergeable, review_decision, checks, updated_at, url}`;
  `head_owner` is the login whose repo holds the head branch ("" when
  `gh` doesn't say — a fork PR names its owner, a same-repo one the
  repo's; `GhPrDetail` reads it too, from `headRepositoryOwner`,
  and a deleted fork leaves it ""). `state` is
  `open`|`closed`|`merged`; `checks` is a rollup `none`|`passing`|
  `running`|`failing`|`unknown`; `review_decision` is `approved`|
  `changes_requested`|`review_required`|`none`; `mergeable` is GitHub's
  value lowercased (`mergeable`|`conflicting`|`unknown`).
- `GhPrDetail`: every `GhPr` field plus `{repo, cross_repository, body, merge_state,
  additions, deletions, changed_files, check_runs, reviews,
  review_requests, auto_merge, created_at, merged_at}`. `check_runs`
  entries are `{name, workflow, status, conclusion, state, url}` where
  `state` folds the entry to `passing`|`running`|`failing`|`none`;
  `reviews`
  are `{author, state, submitted_at}`; `review_requests` is a list of
  names (a user login or a team slug); `auto_merge` is
  `{method, enabled_at}` or null. `cross_repository` is `gh`'s
  `isCrossRepository`: true when the head branch lives in another repo
  (a fork), false when it lives in this one, null when `gh` gave none.
- `GhIssue`: `{number, title, state, author, labels, assignees,
  comments, updated_at, url}`.
- `TaskRef`: `{source: github|linear|notion, kind: issue|pull|card|page,
  repo?|project?, ref, title, url}` — the normalized work item the
  hub's task store keys on. `repo` (`owner/name`) is required for
  `github`; `project` is the scope elsewhere — for a `linear` issue
  that is its team key (`"QUI"`), and its `ref` is the issue
  identifier (`"QUI-123"`); for a `notion` page it is the configured
  database name, and its `ref` is the page id. A github `ref` is the
  issue/PR number as a string.
- `GhRun`: `{id, workflow, title, branch, event, status, conclusion,
  created_at, updated_at, url}`; `conclusion` is null while running.
- `pages` entry: `{"repo", "status", "pages": null | {url, cname,
  status, source_branch, latest_build: null | {status, error, commit,
  updated_at}}}`. `pages: null` means the repo has no Pages site;
  `latest_build: null` means no builds yet, while a failed build read
  arrives as `{"status": "fetch-failed", "error": <gh stderr>}`.
- `GhRelease`: `{tag, name, latest, draft, prerelease, published_at,
  url}`. `GhTag`: `{name, sha, url}`. `GhBranch`: `{name, protected,
  default, sha, url}`.
- `GhNotification`: `{id, repo, title, type, reason, unread,
  updated_at, url}` — `url` is rewritten from the API subject URL to the
  github.com page (`/pulls/N` → `/pull/N`), falling back to the repo
  page when the subject has none. `type` is GitHub's (`PullRequest`,
  `Issue`, `CheckRun`, …), `reason` is `review_requested`, `mention`,
  etc.
- Timestamp fields (`updated_at`, `published_at`, `created_at`,
  `added_at`): `added_at` is epoch seconds; the rest are ISO 8601
  strings straight from `gh` — decode with `.iso8601`, not
  `.secondsSince1970`.

### Cursor plugin controls

Cursor harness state can carry `allowed_actions: [enable|disable|uninstall]` and `control_detail: string|null`. An absent allowlist keeps legacy behavior; an empty list is read-only. Cursor entries use `installed`/`enabled` only after authoritative API reads. Signed-out/unavailable state remains null and cached copies remain unknown. The existing `PluginActionResult` covers account mutations (`ran: []`, `edited: null`, with resulting installed/enabled state and a refresh note). No tokens or configured values enter catalog/action JSON.

### `swe hooks stats` shape

Built by `hooks/events.py::build_stats`; the Hooks pages in the Mac app and
the web app read it, so a field is only ever added, never renamed.
Timestamps are epoch seconds (floats). Counts cover the window
(`--since`, default `7d`; `all` for everything) and the filters.

```json
{
  "window": "7d", "since": 1731000000.0, "until": 1731604800.0,
  "filters": {"hook": null, "harness": null, "repo": null},
  "sources": {"helper": 120, "transcript": 292, "duplicates": 14,
              "backfill": true},
  "totals": {"fires": 412, "blocks": 41, "warns": 3, "errors": 1,
             "allows": 367, "recovered": 28, "block_rate": 0.0995,
             "last_fired": 1731604700.0, "last_block": 1731601000.0,
             "avg_duration_ms": 36, "hooks": 5},
  "hooks": [{
    "hook": "prose-guard", "harness": "claude",
    "fires": 200, "blocks": 30, "warns": 0, "errors": 0, "allows": 170,
    "recovered": 25, "block_rate": 0.15,
    "last_fired": 1731604700.0, "last_block": 1731601000.0,
    "avg_duration_ms": 41,
    "top_reasons": [{"decision": "block", "count": 12,
                     "reason": "done-followups: missing Follow-ups"}]
  }]
}
```

- One `hooks` row per (hook, harness), most blocks first, where a hook is
  the `swe hooks list` row its runs belong to (see "Which script a run
  was" below), else the script that ran, else the name the runs carry. So
  two scripts that share a name are two rows, and one script whose runs
  were logged under two names (`check` by its own `record` call,
  `bundle/check` by the transcript) is one. `source_paths` is the join:
  every `source_path` a `swe hooks list --json` row prints for the file
  that owns the runs (one, unless two rows spell one file two ways), and
  `[]` for runs no listed script owns. `scripts` lists the resolved files
  that ran (a directory hook's executables; `[]` when no run knew its
  file). `hook` is the list's name for the owner without its extension
  (`bundle`, `prose-guard`, `notify`), and for an unowned row the name most
  of its runs carry: shown to people, never a key.
- `uncertain` lists the `source_path` of every list row a run in the
  selection could belong to when swe cannot tell which: a run with no
  script whose name more than one source answers to (an old log line named
  `guard` with `plugins/a/guard.sh` and `plugins/b/guard.sh` both listed)
  is given to none of them, so their counts may be short. A client shows
  dashes for these rows, never a number.
- `fires` is every run; `block_rate` is `blocks / fires` (0 to 1, four
  places; 0 with no runs). `decision` is `block`, `warn`, `allow` or
  `error` (the hook failed open).
- `recovered` counts Stop runs that allowed right after the same hook
  blocked in the same session ("blocked, then the rewrite was accepted").
  `stop_hook_active` alone is not enough, since the harness sets it when
  any Stop hook blocked; transcript runs carry no flag, so it is inferred
  from that same-hook rule; inside a directory hook each executable
  recovers on its own runs, though all count in the folder's row. The
  window reads an hour back so a retry just
  inside it still sees its block.
- `top_reasons` ranks the non-allow runs by `(decision, reason)`, at most
  five, count descending. `reason` is the first line of the hook's own
  message, capped at 200 characters.
- `sources` says where the runs came from after merging: `helper` is the
  hook log (`cache/hooks/events.jsonl`), `transcript` Claude Code
  transcripts, `duplicates` transcript runs the log already held (same
  `session_id`, event name before any `:` and script, timestamps within 5
  seconds, matched one to one; the log's copy wins and keeps its name).
  Two runs that both know their script are the same only when the scripts
  are; when either has none, the name decides (the same name, or a log
  line's name that is the transcript script's stem), after every exact
  match is made. `backfill` is false
  under `--no-backfill`. Counts before the filters apply to `hook`,
  `harness` and `repo`. `--repo` matches an event's recorded repository
  root; only an event with none falls back to its cwd being under the path,
  so a nested repository is a different project. Transcript runs include
  subagent transcripts. A Claude `hook_success` with stderr and no matching
  `hook error` tool result or Stop feedback is a `warn`, not a block.
- `HookEvent` (the `swe hooks log` rows): `ts`, `hook`, `harness`,
  `event`, `session_id`, `cwd`, `repo`, `git_branch`, `decision`,
  `reason`, `duration_ms`, `exit_code`, `stop_hook_active` (null when
  unknown), `source` (`helper` or `transcript`), `script` (the resolved
  file that ran, null when unknown) and `source_paths` (as on the stats
  row it counts in). Any of the strings and `duration_ms`/`exit_code` can
  be null. `hook` is the name the run was logged under, which for one
  script can differ between runs; group by `source_paths`.
- `--sum-harnesses` (stats only) folds every harness into one row per hook
  before the counts and the five-reason cap, so a reason split across
  harnesses totals exactly; each row's `harness` is `""` and `harnesses`
  lists the ones that ran it. In `totals` every figure is unchanged except
  `hooks`, which counts rows and so counts each hook once instead of once
  per harness. The Mac app and the web page ask for it, so each list row
  meets at most one stats row and neither client adds counts up.
- Which script a run was (`hooks/identity.py`, one implementation for the
  CLI, the web page and the app). The shim logs the shared script it ran
  (`script` in the log line; `record` called by a hook itself logs the
  running program). A transcript run's command is read the way `swe hooks
  list` reads a declared command: quotes and spaces, `~` and `$HOME`, a
  variable set once to a path (`f="$HOME/x.py"; python3 "$f"`), symlinks
  resolved, and a generated wrapper resolved to the shared script it wraps
  (its runs are named after that script, as the log names them), and a
  wrapper path whose whole `_generated` folder is gone to the shared
  script of that name, only when nothing is at the path, it is
  `<a harness's hooks root>/_generated/<name>` and
  `~/.swe/hooks/shared/<name>` exists. Claude Code's two hook variables
  resolve where they are knowable: `${CLAUDE_PLUGIN_ROOT}` to the install
  folder of the one plugin in `~/.claude/plugins/installed_plugins.json`
  whose `hooks/hooks.json` (or manifest `hooks`) declares that exact
  command (a transcript stores the command unexpanded and nothing else
  about the plugin), and `$CLAUDE_PROJECT_DIR` to the session's project,
  the first `cwd` its transcript records. A command whose path still holds
  a variable (two plugins declaring one command, any other variable) or is
  relative has no script, and so does a command that runs two scripts
  (`a.py && b.py`: one run, and swe cannot say which file decided it). A
  run with a script belongs to the list row whose source is that file (a
  harness link to it resolves there), whose shared wrapper path holds a
  generated wrapper for it (or holds nothing now and is where swe writes
  that wrapper; another file at that path keeps its own runs), or whose
  folder holds it as a declared executable, every file a declaration runs
  inside the folder counting, two in one command included: an undeclared
  helper inside a directory hook owns nothing. A run with no
  script falls back to its name: a log line to the stems a row is logged
  under (its file's, a directory's declared executables', including one
  declared through a path swe cannot resolve), narrowed to the
  rows on the run's harness when any answers; a transcript run to the
  `command_hook` names of a row's declared commands that have no
  resolvable path. That name fallback is only for what stays unknowable,
  and only when exactly one source answers: a name or path two sources
  answer to belongs to neither (`uncertain`). Ownership is worked out over
  every row whatever `--harness` says, so a row's `source_paths` never
  change with a filter.
- The transcript backfill reads through a parse cache,
  `~/.swe/cache/hooks/transcripts.sqlite` (see docs/data-model.md): a
  transcript whose size, mtime, ctime and inode are unchanged is not read
  again. It keeps only what the file's bytes say; what each command runs,
  the plugin and project behind a variable, and each cwd's repository are
  worked out on every read, so a change on disk shows at once. The answer
  is the same with the cache on or off (`SWE_HOOK_CACHE=0`).
- `--hook=<name>` and `swe hooks log <name>` take a name exactly as the
  runs were logged (`claude-plugin/on-stop`, a folder prefix included,
  wins over the bare `on-stop`) or a stats row's `hook` (`bundle` finds
  every run its row counts, and so does an unowned script's printed name
  for every name its runs carry); a script file name (`prose-guard.py`, a path)
  still finds its hook. `--source=<path>` takes a list row's
  `source_path` instead and selects exactly the runs its stats row counts:
  the clients use it, never a name. `swe hooks log --json` echoes the name
  (`hook`) and the `source_path` it matched.
- A bad `--since`, `--limit` or `--decision` exits 1 with the reason on
  stderr and nothing on stdout.
The web Hooks page reads the same numbers in process through
`GET /v1/app/hooks?stats=24h|7d|30d` (see the route table above): the
`hooks` rows are folded across harnesses, each carrying `harnesses` and
`recent` (the five newest `HookEvent`s) in place of `harness`.
