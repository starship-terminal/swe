# MCP servers

The Mac app's MCP servers page (`McpServersPage`, `McpModel`,
`McpServerRepoModel`) in the web app, for the machine the hub runs on, laid
out as the two panes of
[docs/specs/G38-mcp-two-panes.md](../specs/G38-mcp-two-panes.md) (G43).
Its writes are a row's switch and the Add servers sheet's Add, a server's
Sync with its Preview, its Remove, New server, Secrets and the Warp-Gate
pane's.

The page has two panes, switched in the header: **Harnesses** (which servers
each harness is given) and **Warp-Gate** (how each one runs, below). The
choice is remembered per device in `localStorage` (`swe.mcpView`); the page
opens on Harnesses the first time, then on the last pane used.

## The Harnesses pane

Its script is `static/pages/mcp-harness.js` (and `mcp-harness.css`), a port of
the Mac's `McpHarnessBoard` rules; it loads after `mcp-gate.js` and before
`mcp.js`, and the three share only `globalThis` (`mcpGate`, `mcpHarness`,
`mcpShared`).

- The header's **New server**, **Check health** and Refresh. Health is never
  probed on a page load: only the button asks for it, and Refresh keeps it on
  once a list with health is showing, as in the app. Refresh reads the list
  and the gateway.
- **Gateway line**: a state arrow, "Warp-Gate", its state and service count,
  and the endpoint ("Warp-Gate is not installed" with none). It opens the
  Warp-Gate pane.
- **Rail**: a row per harness that reads MCP servers, with its logo, name and
  how many servers it is given, in the order saved in the Mac app's Provider
  visibility on the hub machine (`harness_order` in the payload), with any
  harness it does not name after, in swe's order; a hub with no saved order
  (Linux) keeps swe's order. On a phone it is a menu above the list. The selected harness
  is remembered (`swe.mcpControlHarness`).
- **Harness header**: the name, "N on · M turned off", "Takes local servers
  only" for Claude Desktop, and **Add servers**.
- **Given**: a row per server: logo or first letter, the hub's title (else
  its id), "Through Warp-Gate · 41 tools", "Own copy · local" or "Own copy ·
  remote", the tags "Differs from the hub" and "Not in the hub yet", a health
  arrow after Check health, a warning mark for a `${NAME}` with no value, and
  a switch. The row opens the server sheet. The list folds after twenty rows.
- **Turned off, copy kept · M**: a folded group of the servers on the off
  list, each saying only Local or Remote.
- **Footer**: "K more servers are not in <harness>." and **Add servers**.
- The switch and the sheet's Add are `POST /v1/app/mcp/toggle` (below).
- **Add servers to <harness>**: search, category tabs, **Running on
  Warp-Gate** and **In the hub**, each row with **Add** (disabled with "Takes
  local servers only" for a URL server on Claude Desktop), "N more in the
  catalogue" (opens the Warp-Gate pane) and **Done**. A server's category is
  the hub's type, else the gateway's, else Other.
- **Server folders**, under the pane: every folder in `~/.swe/mcp/servers`
  with "Used by ..." or "Not in the hub" and its git state.

### Where a server stands

A server's state in a harness is Given, Turned off or Not given. With
`given_to` in the list (G39) that list decides. Without it the page works it
out as the Mac does: given when the harness holds an entry, or, in `single`
mode, when it is connected and the server is shared (the switch is then
locked: "Every connected harness reaches it until warp-gate filters by
harness"); turned off when `disabled_in` names it; else not given. Until the
gateway has answered, a server without `given_to` that the harness does not
hold is unknown, so the pane shows loading; if the read fails, the servers
marked shared are locked ("Warp-Gate could not be read") and a note says
so. A later read that fails counts the same: an earlier one only still
supplies titles, logos and which servers may be shared. Every case is a test in `tests/test_webapp_mcp.py`.

### The server sheet

A row opens it: its type ("Local · stdio", "Remote · http"), health detail,
the command line or URL, env var and header **names**, which harnesses hold
each definition, where it is missing, **Secrets**, **Sync** and **Remove**.

- **Secrets** lists every `${NAME}` the hub definition uses, as the Mac
  app's Settings › Providers › Inference lists keys: a set value shows
  masked (`ntn_••••••••1234`, the app's `APIKeyMask`), with an eye to
  reveal it, a copy button and **Replace**; a missing one is a password
  field with **Save**. Saving writes `~/.swe/secrets/mcp/.api_keys` on
  the hub (`set_secret`, as `swe mcp secret set NAME` does), clears the
  field and repaints the sheet. Revealed values are forgotten when the
  sheet closes.
- **Sync** is **Copy from** (each definition's first harness, plus the SWE
  hub when `mcp.json` holds the server), then a switch per harness that lacks
  the server (on by default for harnesses that use MCP) and per harness with
  a different definition ("replaces its own definition", always opt-in).
  **Preview** shows swe's sentence ("Would add to claude. Would update
  codex.") and, per harness, the file it writes, the command line it gets
  (and the one it loses when replaced), the env var and header names it gains
  (+), loses (−) or whose value changes (~), and the harness's own keys it
  keeps (`disabled`, `autoApprove`, …). **Sync** opens an inline confirm that
  lists every file it will write and, when a definition is replaced, says
  whose ("Replace their definitions?"); confirming writes exactly the
  previewed plan. Changing a switch or the source drops the preview. While a
  `${NAME}` the hub copy uses has no value, Preview and Sync from the hub are
  off with "Set the values above first.", and the hub refuses them too.

## Payload

`GET /v1/app/mcp` (add `?health=1` to probe):

```json
{
  "harnesses": ["claude", "cursor", "codex"],
  "harness_order": ["codex", "claude"],
  "servers": [{
    "name": "linear", "transport": "stdio",
    "summary": "node ~/srv/linear-mcp/build/index.js --token …",
    "env_keys": ["LINEAR_API_KEY"], "header_keys": [],
    "harnesses": ["claude", "codex"], "conflict": true,
    "variants": [["claude"], ["codex"]],
    "secrets_missing": ["LINEAR_API_KEY"], "in_hub": true, "remote_in": [],
    "secrets": [{"name": "LINEAR_API_KEY", "set": false, "masked": null}],
    "health": "ok", "detail": null
  }],
  "caps": {"claude": {"remote": true, "sse": true}, "codex": {"remote": true, "sse": false}},
  "health": true,
  "error": null,
  "folders": {
    "root": "~/.swe/mcp/servers", "exists": true, "error": null,
    "items": [{"name": "linear-mcp", "group": "custom",
               "path": "~/.swe/mcp/servers/custom/linear-mcp",
               "git": {"branch": "main", "ahead": 0, "behind": 1,
                       "has_changes": true, "is_repo": true},
               "used_by": ["linear"]}]
  },
  "machine": "home-server"
}
```

`servers` is `swe mcp list --json`'s rows from `server_inventory`, built in
process with the registry read without its migration write, with
`command`, `args` and `url` replaced by `summary` and `gate_url` (the URL is
swe's own `/mcp/<name>` entry at the gateway's loopback address).
`given_to` passes through when the list has it. `health` and `detail`
appear only with `?health=1` (`swe mcp status --json`'s values). `error`
is set when the harness configs could not be read; the folders are still
listed then, as in the app.

### Toggle

`POST /v1/app/mcp/toggle` with `{"server", "harness", "on"}` runs `swe mcp
enable` or `disable <server> --for=<harness>` in process, under the page's
write lock, for one harness and one server. It answers `{"server", "harness",
"on", "enabled_in", "disabled_in", "failed_in", "stayed", "message",
"page"}`: `stayed` is true when the harness did not end up as asked and
`message` is swe's reason; `page` is the list after the write. An unknown
harness is 404 `unknown_harness`, a server the list does not hold 404
`unknown_server`, a bad shape 422, and a refusal with no
document (the reserved name `warp-gate`, a server the harness holds nothing
for) 409 `toggle_refused`.

### Sync

`POST /v1/app/mcp/preview` and `POST /v1/app/mcp/sync`, both with:

```json
{"server": "linear", "source": "claude",
 "targets": ["cursor", "codex"], "replace": ["cursor"],
 "fingerprint": "…"}
```

`source` is a harness or `swe` (the hub; `quiver`, its name before the
rename, is read the same so an open page from an older hub keeps
working); `targets` are harnesses from
the page's own list; `replace` names the targets whose own definition the
user agreed to replace. `fingerprint` (sync only) is the preview's. Both
answer:

```json
{
  "server": "linear", "source": "claude",
  "from": {"transport": "stdio", "summary": "node /srv/linear.js --token …",
           "env_keys": ["LINEAR_API_KEY"], "header_keys": []},
  "fingerprint": "9f2c…",
  "report": {"source": "claude", "dry_run": true, "selected": ["linear"],
             "targets": [{"name": "codex", "added": ["linear"], "updated": [],
                          "skipped": [], "pruned": [], "unsupported": []}, …]},
  "harnesses": [{
    "harness": "cursor", "action": "replace", "outcome": "replace",
    "path": "~/.cursor/mcp.json", "creates": false, "unverified": false,
    "before": {"transport": "stdio", "summary": "node /old/linear.js", …},
    "after": {"transport": "stdio", "summary": "node /srv/linear.js --token …", …},
    "command_changes": true,
    "env": {"added": ["LINEAR_API_KEY"], "removed": ["OLD_KEY"], "changed": ["DEBUG"]},
    "headers": {"added": [], "removed": [], "changed": []},
    "kept": ["disabled"]
  }],
  "files": ["~/.cursor/mcp.json", "~/.codex/config.toml"],
  "error": null
}
```

`report` is `McpSyncReport` (`swe mcp sync … --no-interactive --json`),
two runs merged as `McpModel.sync` merges them. `outcome` is what swe's
report says happened to that harness (`add`, `replace`, `skip`, or
`not_run` when an earlier call failed). A sync's answer adds `page`, the
`GET /v1/app/mcp` payload after the write, which the page repaints from
(keeping the health it already had).

How it runs:

- Preview calls `mcp/cli.py`'s `_sync` in process, exactly as the Mac
  app runs swe: `_sync([source, *adding, "--only=<name>",
  "--no-interactive", "--dry-run"])` for the harnesses that lack the
  server, then the same with `--force` for the ones whose definition is
  replaced. `--only` gets the name as a glob that matches only itself
  (`McpServer.onlyPattern`). `_sync`'s printing is captured, never shown,
  and its last line becomes the error when it refuses.
- Sync writes the snapshot the fingerprint was checked against, with
  `_sync`'s own per-target steps (`convert_server_for_target`,
  `_merge_format_keys` for a replace, `get_tool_saver`), adds first. It
  does not call `_sync` for the write, because `_sync` reads the source
  again, once per call, and an edit landing after the check would reach a
  target unpreviewed. Each target is read again just before its save and
  left alone if its entry changed.
- Everything is checked against what the server reads itself, fresh, under
  one lock: the server must be in the inventory (404 `unknown_server`),
  the source one of its sources (422 `bad_source`), each target a harness
  the page lists (422 `unknown_harness`), and still what the page showed:
  a target to add must still lack the server and a target to replace must
  still have its own (409 `target_changed`). A name with a comma can't be
  synced alone (422 `comma_name`, as the app says). Bad shapes are 422.
- **The fingerprint.** Preview returns an HMAC-SHA256, keyed per hub
  process, over the source's definition and each target's current
  definition, action and config path. Sync recomputes it and refuses with
  409 `plan_changed` when anything differs, so a config edited between
  Preview and Sync (or a hub restart) asks for a new preview instead of
  writing a plan nobody saw. The page's Sync button always previews first
  when the picks changed, so its confirm lists what is on disk now.
- **`${NAME}` with no value.** From the hub, a server whose `${NAME}` has
  no value in `~/.swe/secrets/mcp/.api_keys` is refused with 409
  `secrets_missing` ("Not syncing: no value for NOTION_TOKEN (used by
  notion). Set NOTION_TOKEN in this server's sheet, or on the hub with: swe
  mcp secret set NOTION_TOKEN"),
  before `_sync` runs, and `_sync` refuses it again on its own. Nothing is
  written as a literal `${NAME}`.
- A failure part way (a config that won't parse or save, or a target that
  changed mid-sync) stops there and comes back with `error` set, and the
  report lists only the targets that were saved (the rest read
  `not_run`); if nothing was saved it is a 409 `sync_refused`. The page reads the list again after
  any failed sync.

### Remove

The sheet's footer has **Remove…** (red text) on the left, as the app's
does. It opens a confirm above the footer: "Remove demo? It goes from
Claude Code, SWE hub on box." with the command, `swe mcp remove demo
--from=claude,swe`, and a red Remove. On success the sheet closes and
the list repaints from the answer, with "Removed demo from Claude Code,
SWE hub." above it until the list is read again; a refusal stays in
the sheet and the list is read again.

`POST /v1/app/mcp/remove` with `{"server", "from": [places]}` (`swe`
is the hub, and `quiver` still reads as it) runs `mcp/cli.py`'s `remove_places` and `remove_server`, the
two halves of `swe mcp remove <name> --from=<places>`, under the sync
lock. `from` is what the confirm listed: every place must still hold the
server (409 `state_changed` otherwise), and a place it has reached since
is left alone, because the confirm didn't name it. 404 `unknown_server`,
422 `bad_server` / `bad_from` for bad shapes. The answer is `{"server",
"removed", "absent", "failed", "page"}` — `failed` names the places whose
config could not be written — `page` being the list after the write.

### Secrets

`POST /v1/app/mcp/secret_set` with `{"name", "value"}` stores a value
(trimmed; empty, multi-line or over 16 KB is 422 `bad_value`) and answers
`{"name", "page"}`, never the value. `POST /v1/app/mcp/secret_value` with
`{"name"}` answers `{"name", "value"}`: the one reply that carries a
value, sent only when the eye or copy button asks. Both take only a name
some hub definition refers to (404 `unknown_secret`), so the page can't
read the rest of the store; an unset name is 404 `secret_not_set`. Error
messages never include a value.

### Add server

The header's **New server** opens the Mac app's "Add a server" sheet. It
starts with where the server runs: **Local: runs on
<hub machine>** (a command the hub's harnesses launch) or **Remote** (a
URL, reached from any machine). Only that kind's fields show.

- **Local**: Name; the command line with the app's "command npx · args …"
  hint and its shell-like splitting; **Env vars**, a row per key and value
  with a Secret switch that turns itself on for a key named like a
  credential until flipped by hand, and "saved as ${GITHUB_GITHUB_TOKEN}"
  under a secret. A working folder isn't offered: the hub's server shape
  has no `cwd`.
- **Remote**: Name; the URL with HTTP or SSE; **Sign-in**, one of None,
  **Bearer token** (a password field with an eye, stored as a secret and
  sent as `Authorization: Bearer ${SERVER_TOKEN}`) and **OAuth** (nothing
  is saved: each harness signs in the first time it connects, if it
  supports OAuth); and **Other headers**, rows like the env vars.
- **Where**: Add to, defaulting to the harnesses that use MCP, with All active
  and None; "Always saved to the SWE hub too"; Replace if it already
  exists. For a Remote server a harness that can't take it is switched off
  with the reason: Claude Desktop takes local servers only in its config,
  and opencode and Codex can't use an SSE server. The page reads this from
  `caps` (`{harness: {"remote", "sse"}}`) in the payload.

A secret's value is a password field. On success the sheet closes and the
list repaints with "Added github in SWE hub, Codex." above it.

`POST /v1/app/mcp/add` with `{"name", "kind": "command" | "url",
"command": [words] | "url" + "transport": "http" | "sse" + "sign_in":
"none" | "bearer" | "oauth" (+ "token"), "vars": [{"key", "value",
"secret"}], "targets": [harnesses], "force"}` runs `swe mcp add`
in process: `mcp/cli.py`'s `add_plan` (the definition and targets,
checked) and `add_server` (the writes), the two halves the CLI shares.
A secret var's value goes to `~/.swe/secrets/mcp/.api_keys` through
`set_secret` under `SERVER_KEY` (the app's `mcpSecretName`). The hub's
`mcp.json` keeps `${SERVER_KEY}`; the harness configs picked get the value
itself, as `swe mcp add` and a sync write them. A value already written as
`${NAME}` is kept. Nothing is stored or written for an add the hub
refuses: every value is checked as storable first, a name already in the
hub or a picked harness without `force` is 409 `exists`, a `SERVER_KEY`
another hub server already refers to is 409 `secret_taken` (two servers
would otherwise share one saved value), two keys that fold to the same
name are 422 `secret_clash`, swe's own refusals are 422 `add_refused` (an
unknown harness, an SSE server for a harness that can't take one) or 409
(a `${NAME}` the store can't fill, counting the values this add would
store), and bad shapes are 422. The answer is swe's `--json` report, `{"name", "hub",
"targets"}`, with `page`, the list after the write, and never a value.

## Warp-Gate pane

The Mac app's gateway pane (G42), from
[docs/specs/G38-mcp-two-panes.md](../specs/G38-mcp-two-panes.md) and
[G25](../specs/G25-warp-gate-page.md): warp-gate fronts every shared service
behind one endpoint. Its script is `static/pages/mcp-gate.js` (and
`mcp-gate.css`). The pane is shown even when warp-gate is not installed.

### What it shows

- **Strip**: a **Warp-Gate** switch, the endpoint in the code font, the
  summary ("2 connected", or "2 would connect" while the mode or the gateway
  has no entry to hold) and **Mode**. Under it one button per harness: its
  logo, a ring and a green arrow when it goes through the gate, a grey arrow
  when one entry per harness would connect it, dimmed when it cannot, with a
  hover tip and a label saying which. In `single` mode a click connects or
  disconnects it; the buttons wait while a write runs, and do not click after
  a failed read. Off the switch runs `swe mcp gateway uninstall`, on it
  `install`, previewed first (below).
- **Tools row**: a search field ("Search services") and **Add custom service**
  marked Beta, then category tabs: All, Dev, Productivity, Research, Social,
  Search, Other (the hub's `type` labels; a label outside them counts as
  Other).
- **Local** ("Started on <hub machine>") and **Remote** ("Reached at a URL"),
  ruled rows. The hub entry decides the side; a catalogue entry's `kind`
  decides for one not in the hub. Services that are on come first, then hub
  services that are off, then catalogue entries. A service row has its logo,
  title, a "One per session" tag when warp-gate runs a copy per session, a
  line ("24 tools · key saved", "Needs `MCP_NOTION_TOKEN`"), its state arrow
  and word, and an On switch that previews the sync before it changes
  anything. A catalogue entry has an **Install** (download) or **Connect**
  (plug) icon button, "Adding" while it runs, or why it cannot be added.
- **Own copies**: the servers that cannot go behind the gate, each with its
  title (the id when it has none) and reason. A row opens the server sheet.
- Each section folds after ten rows ("Show N more"), except under a search or
  category. The footer reads "N of M".
- States: **not installed** (the strip with the install command and a copy
  button), **switch off** (the sections greyed out and inert), **on but not
  answering** ("Not answering on port N" with **Retry**; rows keep what was
  last known), **loading** (row placeholders), **no services on** (one line
  inviting you to turn one on), **a service in error** (its title in red),
  and **search with no match** ("No services match" and **Clear**).
- The **service sheet**: Back to Services, the mark, the title, "Built in"
  or "Custom" and the id, and the **On** switch; Facts (State, Tools,
  Calls, Last call); **Keys**, a row per key name with "Saved" or
  "Missing" and **Replace** or **Set** (a password field and Save, through
  the existing `secret_set`; the value is cleared from the page as it is
  sent); **How agents see it**, **On demand** or **Listed** with a line
  each, Listed saying how many tools it adds to every session (`swe mcp
  gateway set`); **Tools**, a search field and a row per tool with a
  "Read only" or "Can write" chip and a disclosure for its description,
  and **List again**; **Done**, and **Remove…** for a custom service (the
  existing `remove`, from the hub and every harness that holds it).
- The **How harnesses connect** sheet (the strip's Mode button): the
  endpoint, what a connected harness holds, and one control, **Use one entry
  per harness** (sets the mode to `single` after showing the sync preview) or
  **Use one entry per service**.
- The mode dialog the control opens ("Turn on Warp-Gate for N harnesses",
  or "Turn off ..."): a row per harness saying what changes in its file
  ("Adds warp-gate, removes 5 per-server entries", "Skipped: takes local
  servers only"), then, only when there is any, "Also out of sync (not
  changed unless ticked)" with one unticked box summing the catch-up a full
  sync would do. Its preview is `swe mcp sync --gateway-only --dry-run
  --assume-mode=...` per harness (`_mcp_gate._run_sync`), which carries the
  catch-up apart (`plan.catch_up`, `plan.services`, each row's
  `local_only`); confirm runs `--gateway-only`, or the full `--force` sync
  when `gateway_apply` gets `catch_up: true` (refused with 409
  `catch_up_failed` when the catch-up's own dry run would stop). A mode
  change that does not finish owes `{kind: "sync", scope: "gateway"}`, its
  own scoped sync. The strip's switch and a service's switch keep their
  own sheet (title, "These N files change", buttons), with rows from the
  same gateway-only preview (`--only=NAME` for a service), a lead ending
  "Nothing else in their configs changes." and the same box under the
  rows (`gateCatchUpHtml`); a ticked box runs the full sync narrowed the
  same way. The words come from `gateModeRow`, `gateModeTitle`,
  `gateModeLead` and `gateCatchUp` in `mcp-gate.js`, the same as the Mac's
  `WarpGateModePlan` ([G25](../specs/G25-warp-gate-page.md#turning-one-entry-per-harness-on-or-off)).
- The **Add custom service** sheet: Display name, Runs as (Command; URL is
  disabled, "not supported yet"), Command, Keys it needs (names only) and
  "Keeps state per session, so don't share it" (unticked). Add writes the hub
  entry through the page's Add server (`swe mcp add`'s own checks) and shares
  it unless the box is ticked; problems show under their field.

### The warp-gate entry and the server sheet

In `gateway.mode: single` every harness whose file holds the one `warp-gate`
entry reaches every shared server through it (a harness not synced yet, or
one with a server of its own under that name, does not):

- the server sheet's Sync leaves those harnesses out of its targets and says
  that a switch for them does nothing here;
- `preview` and `sync` refuse a connected harness (422 `via_gateway`) and
  `_write` stops before writing a copy beside the entry, so a shared
  server's own definition is never written next to it. A harness that does
  not hold the entry (switched off and synced, or not synced yet) may be
  given a copy;
- the `warp-gate` row `swe mcp list` shows for the entry itself
  (`gate_entry: true`: not in the hub, and every harness holding it has the
  loopback `/mcp` URL) is left out of the Harnesses pane: the strip's buttons
  are its switches. Where one harness holds the entry and another a server of
  its own under that name, the row is an ordinary one (`gate_in` lists the
  harnesses holding the entry) and a harness holding the entry is never a
  source or target (422 `reserved_name`).

Each server row of `GET /v1/app/mcp` also carries `via_gate` (the harnesses
that reach it through the entry), `gate_entry` and `gate_in`, and the payload
`gateway: {"enabled", "mode", "connected": [harness]}`.

### Payload

`GET /v1/app/mcp?view=gateway`, built in process from the functions the
`swe mcp gateway` commands use (`gateway_status`, warp-gate's `services
--json`, `connection_rows`) with the hub's own facts joined on. It reads
only: no file is written and no gateway started.

```json
{
  "view": "gateway",
  "state": "not_installed | off | not_answering | on",
  "machine": "home-server",
  "settings": {"enabled": true, "port": 8478, "mode": "single",
               "endpoint": "http://127.0.0.1:8478/mcp"},
  "binary": true, "installed": true, "reachable": true,
  "error": null,
  "install": {"command": "pipx install git+https://github.com/starship-terminal/warp-gate"},
  "services": [{
    "id": "pd__notion", "title": "Notion", "description": "…", "category": "productivity",
    "source": "builtin", "on": true, "gateable": true, "why_not": null,
    "state": "running", "error": null, "tools": 3, "tools_unlisted": 0,
    "indexed_at": "2026-12-05T15:54:17", "expose": "on_demand",
    "keys": [{"name": "MCP_NOTION_TOKEN", "saved": true}],
    "calls": 42, "call_errors": 0, "last_call": "2026-12-05T15:54:17",
    "icon": "harness-notion.svg", "in_hub": true, "places": ["swe", "claude"],
    "remote": false, "kind": "hosted", "host": null, "runs": null
  }],
  "not_through": [{"id": "repl", "why_not": "stateful", "…": "same fields"}],
  "catalogue": [{"id": "dv__supabase", "title": "Supabase", "category": "dev",
                 "addable": false, "why_not": "manual", "kind": "hosted", "icon": "harness-supabase.svg"}],
  "connected": [{"harness": "claude", "connected": true, "supported": true,
                 "why_not": null, "off": false}],
  "connected_count": 1, "connectable": 3, "would_connect": 3, "hub_conflict": false,
  "categories": [{"id": "all", "label": "All"}, {"id": "dev", "label": "Dev"}],
  "can_add": false,
  "offers": {"connect_rows": {"claude": "connected"}, "switch": true,
             "switch_on": true, "catalogue_enabled": true, "mode_control": true}
}
```

`services` and `not_through` are the rows `swe mcp gateway services
--json` prints, split on `gateable`; every field but `icon`, `in_hub` and
`places` and `remote` (the gateway pane's side: the hub entry's URL or
command) is warp-gate's, passed on
(`docs/json-contracts.md`, `swe mcp gateway services`). `icon` is the
shipped logo file: warp-gate's own `icon` id when the web app ships that
logo, else `_mcp_gate.icon_file`'s map and the id, or null for the first
letter; each Harnesses row carries the same `icon`. `why_not` is
warp-gate's word (`stateful`, `oauth`, `sse`, `invalid`) and the page words
it itself (an unknown word shows as itself); a hub entry `swe mcp gateway
share` refuses (a URL marked `sse`, or one with its own `oauth` key
warp-gate does not sign in to) is not gateable here whatever warp-gate
says, and a hosted service warp-gate serves is gateable like a stdio
server. `places` are the places a Remove would take the service
from. A key is a name and whether it is saved, never a value. `state`
`unreadable` (the hub file will not parse) carries only `error`. `error`
holds why warp-gate's services could not be read (it is missing a command,
too old, or failed): the page then shows no cards and says so.

`offers` is the page's rule for what to offer, written once in
`_mcp_gate.offers` and tested for every combination (gateway state,
mode, and a harness that is supported, off, connected or not):
The page reads `switch_on`, `catalogue_enabled` and `mode_control` from it;
the strip's harness buttons go by the `connected` rows, and `connect_rows`
is still sent.

| Harness row | When |
|---|---|
| `unsupported` | its config takes local servers only: "Local servers only" |
| `blocked` | warp-gate is not installed |
| `connected` | its file holds the entry |
| `off` | it is switched off under `warp-gate`: its button turns it back on |
| `connect` | single mode, the gateway on, not off: its button connects it |
| `would` | per_server mode or the gateway off: "Would connect" |

### Writes

All are `POST /v1/app/mcp/<action>`, with the device bearer and the same
Origin check as every write here. Each answers with `gate`, the payload
above after the write.

- `gateway_preview` and `gateway_apply` take `{"change": {"kind":
  "install" | "uninstall" | "mode" | "service" | "sync", "value", "id", "on"}}`;
  apply also takes the preview's `fingerprint`, an HMAC over the
  per-harness plan and over hashes of the hub file, the secrets store and
  each harness's config, so an edit to any of them after the preview is a
  new plan (409 `plan_changed`) and a forced sync never overwrites it
  unseen. A preview is swe's own
  `_sync --dry-run` (with `--gateway-only --no-interactive`, and the full
  sync's catch-up reported apart as `catch_up`) given the
  change as `--assume-gateway=on|off`, `--assume-mode=…`,
  `--assume-shared=NAME` or `--assume-unshared=NAME` (G32), so it names
  the files the sync that follows will write and nothing, the hub
  included, is written. The sync runs on one harness at a time. `kind:
  service` with the gateway on previews and runs `--gateway-only
  --only=NAME` on every harness, in either mode: in `per_server` mode each harness is
  swapped between its own entry and its gateway URL; in `single` mode
  turning a service off gives each connected harness its own copy (the
  one entry no longer reaches it) and turning it on takes out the copies
  the entry now covers. With the gateway off it answers `sync: false` and
  a note that no harness file changes, and apply changes the hub alone.
  So does turning a service off with the gateway on while a `${NAME}` key
  of its hub entry has no saved value (the copy could not be written): the
  note reads "Off. Not added to your harnesses until you save A, B.", only
  the hub flag changes and no sync is owed; turning it on keeps the
  preview, which hands no harness a copy, so the key does not stop it. A `mode` change
  with the gateway off answers the same (`swe mcp gateway mode` names no sync
  then): the mode is saved alone and the note says files change when
  Warp-Gate is turned on. `kind: sync` is the sync a failed change still
  owes, from the hub as it is and with no warp-gate command and no
  `--assume-*` (`id` names a service: its `--only=NAME` sync, otherwise
  every server's; with `scope: "gateway"` the gateway-only sync, otherwise
  the full one, which a ticked box or a service just added owes); the strip offers it as **Finish the sync** after a sync that
  stopped part way (a second uninstall of a gateway already off names no
  sync, so repeating the change would not run it). Apply recomputes the
  preview, refuses with 409 `plan_changed` when it differs from the
  fingerprint and with 409 `plan_failed` when the preview's own dry run
  stopped (nothing is changed), then runs
  `swe mcp gateway install`, `uninstall`, `mode <value>` or `share` /
  `unshare`, then the sync (`swe mcp sync swe --all --gateway-only` for the
  first three, with `--only=NAME` for a service; with `catch_up: true` the
  full `--force` sync narrowed the same way, refused with 422
  `no_catch_up` where the preview offered none). Between the command and
  the sync it checks the hub reads as the preview assumed (the gateway
  on or off, its mode and port, which services are shared); if not it
  stops before the sync with `error` and every harness in `failed`. A
  refusal before anything changes is a 409; a sync that fails
  after the change is a 200 with `error` and `failed`: `[{"harness",
  "error"}]` naming each harness whose file did not take it, since the hub
  did change. `install` and `uninstall` answer 409 `not_installed` when
  warp-gate is not on PATH.

  Each row of `harnesses`, in a preview and in apply's answer, carries
  `rules`: null for a harness swe writes no allow rules for, else
  `{"path", "added", "removed", "unwritable"}`: the file that holds the
  harness's allow rules, the rules the sync adds and removes (G36) as
  that file spells them, and the file's path again when sync could not
  write it (in a preview, could not read it).
  The sheet lists them ("Adds allow rules", "Removes allow rules"), and a
  row whose rules alone change counts as a file that changes. The mode
  dialog's one-line rows say the same in words ("Adds warp-gate, removes 5
  per-server entries, removes 1 allow rule"). The rules
  are part of the fingerprint. When apply's sync could not take a rule
  out (`unwritable` set and `removed` not empty), that harness is in
  `failed` and `error` names the rule and the file: the tools it allows
  may still run without a prompt. The sync goes on to the other harnesses,
  the row reads "Not updated" with "Still allowed without a prompt", and
  the strip offers Finish the sync until a run takes the rule out. A rule
  that could not be added fails nothing: the row says "Add by hand".
- `gateway_connect`: `{"harnesses": [...], "connect": true | false}`,
  `swe mcp gateway connect` / `disconnect`. Answers `synced`, `failed`
  (the command exits 1 with its document when any failed), `harnesses`
  (the connection rows after) and `targets`. A refusal (a harness that
  takes local servers only, the hub's own server named `warp-gate`) is a
  409 `connect_refused` with swe's sentence.
- `gateway_set`: `{"id", "expose": "on_demand" | "listed"}`,
  `swe mcp gateway set`. Answers `{"service", "expose", "changed", "sync"}`
  with swe's `changed` and `sync` passed on. A non-null `sync` (the gateway
  is on in `single` mode and `expose` changed) is the gateway-only run that
  rewrites the harness allow rules (G36): the page owes it from then on, as
  the sync of a change that did not finish, and opens its preview; the
  strip says the allow rules are out of date and offers Finish the sync.
- `gateway_tools`: `{"id", "refresh"}`, `swe mcp gateway tools`: `{"tools":
  [{"name", "description", "read_only"}] | null, "indexed_at", "stale",
  "error", "failed"}`. `refresh` has warp-gate list the tools again, which
  may start the service. Input schemas are not passed on.
- `gateway_add_custom`: `{"name", "command": [words], "keys": [names],
  "stateful"}`. The hub entry goes through the Add server path (`_add`:
  `add_plan` and `add_server`, no harness targets), each key as a
  `${NAME}` env reference, then `swe mcp gateway share` unless `stateful`.
  `shared` and `share_error` say how that went; swe's own refusals keep
  their codes (`bad_name`, `bad_command`, `bad_keys`, `exists`,
  `add_refused`).
- `gateway_add`: `{"id", "verb": "add" | "update"}`, `swe mcp gateway add`
  and `update`. They come with G29; until then it answers 404
  `unavailable`, `can_add` is false and every catalogue card says "Set up
  by hand".
- A key's value is set with the existing `secret_set`, a custom service
  removed with the existing `remove`.

No answer holds a secret value.

### What it leaves out

- **Adding a URL service by hand.** `warp-gate add --name` writes only
  stdio entries, so Add custom service shows URL as "not supported yet".
  A hosted service already in the hub (a catalogue add, or `swe mcp add`)
  is shared and listed like any other.
- **The repo** the spec puts in the service sheet's header: neither
  `services --json` nor the catalogue rows carry it, so the sheet shows
  "Built in" or "Custom" and the id.
- **Sign-in** (G37) is Mac only: no Sign-in filter, signed-in state or
  Account section, and Connect runs `swe mcp gateway add` as before.
- **An access token** (warp-gate's G10) is not built on either side.

## Security

- Env and header values are never in the payload; swe sends only their
  names. A `${NAME}`'s value is in the payload only masked, and in full
  only in a `secret_value` answer. A sync's preview compares values on the hub and sends only which
  names change. The command lines in a plan are swe-scrubbed (known secret
  values swapped back to `${NAME}`) and then redacted like `summary`.
- swe scrubs the credentials it recognises from commands, arguments and
  URLs. The page module then redacts again with a port of the app's
  `McpRedaction` (secret flags, header values, env assignments, URL
  userinfo, query values, fragments, key-shaped words and path segments),
  and sends only that one line, so an unrecognised token stays on the hub.
- The health probe is `swe mcp status`'s: a command is looked up on PATH,
  never started; a URL gets one HEAD request with a 5-second timeout.
  Probes run eight at a time and the whole check is capped at 30 seconds;
  a probe still running then reads "unknown, check timed out".
- Git runs `git status --porcelain=v1 --branch` per checkout with optional
  locks off, so a read never rewrites a repository's index; four at a
  time, five seconds each.

## Differences from the Mac app

- **New server's "Add to"** is a list of switches under the face ("2 of 3
  harnesses") rather than the app's popover checklist, and a secret value
  has an eye to show it while typing. Secret values are cleared from the
  sheet once sent, whether or not the hub took them. Enter in a field adds;
  the sheet can't be closed while the hub is adding.
- **Secrets look like Inference keys.** The Mac sheet pastes a missing
  value only; the web sheet also shows set values masked, with reveal,
  copy and Replace.
- **Remove's confirm is inline** and names the command; the app's is a
  dialog. Both say what was removed on success, and on a `failed` place
  both keep the sheet open naming the copy that is still there — it would
  adopt back into the hub on the next sync.
- **Preview says more.** The Mac app's Preview is swe's one sentence; the
  web page adds the per-harness plan (files, command line, key names
  gained, lost or changed), since the confirm has to name the files.
- **Sync always confirms.** The Mac app asks only when a definition is
  replaced; the web page always shows the inline confirm with the files,
  and writes only a previewed plan (the fingerprint). A Mac sync that
  finds a target changed since it was ticked drops it quietly; the web
  page refuses and asks for a refresh.
- **Show in Finder and Open in editor** are Mac only; a folder's full path
  shows on hover instead.
- **The servers folder is always `~/.swe/mcp/servers`.** The Mac app
  reads a Settings > Files override from its own preferences, which the
  web app never reads.
- **Git state arrives with the list** rather than filling in row by row.
- **No saved snapshot.** The app shows its last list from disk at launch;
  the web app keeps the last list in memory while the tab is open and reads
  again after a minute, as `loadIfStale` does.
- Sheet harness rows show each logo with the harness's full name.
- **The server sheet** keeps its Sync form; the Mac's has a switch per
  harness. The row switches on the Harnesses pane are the same on both.
- **A service's On switch** always shows the previewed change; the Mac
  applies it at once where no harness file would change.
- **Own copies** rows open the server sheet over the Warp-Gate pane, or move
  to the Harnesses pane first while the list is still being read.
- With no harness order saved, the rail keeps swe's order, where the Mac
  app uses its own catalogue's.
