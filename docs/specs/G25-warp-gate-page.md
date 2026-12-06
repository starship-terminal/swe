# G25: The Warp-Gate view of the MCP servers page

warp-gate is planned to become one MCP server: each harness holds a single
`warp-gate` entry and reaches every service behind it through a few
meta-tools. This spec covers swe's part: the commands, the sync mode and
the page that manages it, on the Mac app and the web app.

The design of warp-gate itself is in the warp-gate repo,
`docs/specs/G1-single-endpoint.md`
([starship-terminal/warp-gate](https://github.com/starship-terminal/warp-gate/blob/main/docs/specs/G1-single-endpoint.md)).
Read it first. Its milestones G2, G3, G5 and G7 are what swe's milestones
wait on.

Milestones G25 to G30 are in
[docs/roadmap/milestones.yaml](../roadmap/milestones.yaml).

## Words

| Word | Meaning |
|---|---|
| Service | One MCP server behind the gate. A hub entry with `"shared": true`. |
| Catalogue | The services warp-gate ships knowledge of: titles, key names, read-only tool lists. |
| Connected | A harness whose config holds the one `warp-gate` entry. |
| On demand | A service whose tools agents reach through search. The default. |
| Listed | A service whose tools also appear by name in every session. |
| Per harness view | Today's page: the server by harness grid. |
| Warp-Gate view | The new view this spec adds. |

## What stays the same

- The Per harness view, unchanged, and still the default.
- Servers that cannot go behind the gate keep their per-harness switches:
  a server that keeps state per session (Playwright, a REPL, computer
  use) and, until warp-gate's G9, a server reached at a URL.
- `gateway.mode` defaults to `per_server`, which is today's behaviour:
  one `/mcp/<name>` entry per shared server.
- The hub (`~/.swe/mcp.json`) stays the source of truth for which servers
  exist. swe keeps owning add, remove, rename and secrets.

## Who does what

| Job | Owner |
|---|---|
| Serving `/mcp`, the meta-tools, the tool index, the catalogue | warp-gate |
| Service list with state, tool counts and key names as JSON | `warp-gate services --json` |
| A service's tools as JSON | `warp-gate tools <id> --json` |
| Writing harness configs | `swe mcp sync` |
| Which harnesses are connected | swe's per-harness enable and disable |
| Every screen | swe's Mac app and web app |

swe runs the `warp-gate` binary it finds on PATH and reads its `--json`
output. It does not port warp-gate's logic. When the binary is missing,
every command below says so and exits 1, and the page shows the "not
installed" state.

## Commands (G26)

`swe mcp gateway` gains these subcommands. Each takes `--json` and prints
swe's usual envelope.

| Command | What it does |
|---|---|
| `swe mcp gateway services` | Passes through `warp-gate services --json`, and adds `connected`: one row per harness with `{harness, connected, supported, why_not}`. |
| `swe mcp gateway tools <id>` | Passes through `warp-gate tools <id> --json`. |
| `swe mcp gateway set <id> --expose=on_demand\|listed` | Runs `warp-gate set`. |
| `swe mcp gateway mode [per_server\|single]` | Prints or writes `gateway.mode`. Writing it prints the sync that has to follow. |
| `swe mcp gateway install` / `uninstall` | Runs `warp-gate install` or `uninstall`. This is the header switch. |
| `swe mcp gateway add <catalogue id>` / `update <id>` | Runs `warp-gate add` or `update`, which pulls and builds a built-in service's code. Waits for warp-gate's G13. |
| `swe mcp gateway connect <harness...>` / `disconnect <harness...>` | Turns the `warp-gate` entry on or off for those harnesses, then syncs them. Ships with G27, because only the single-entry sync can write that entry. |

`share`, `unshare` and `status` stay as they are.

Two fixes ride along:

- `settings_of` in `src/swe/mcp/gateway.py` also returns `mode`
  (`per_server` when absent or unknown).
- `_save_settings` in `src/swe/mcp/gateway_commands.py` rewrites the
  `gateway` key with only `enabled` and `port` today. It must change only
  the keys it sets and keep the rest, or it would drop `mode`,
  `idle_minutes`, `token` and `services`.

Each new command's `--json` shape goes into
[docs/json-contracts.md](../json-contracts.md) with a fixture for the
Mac app's contract tests.

As built in G26 (2026-12-05):

- Each of the six commands names swe's hub file to warp-gate with
  `--manifest`, so the two never read different files.
- `services` rows under `connected` carry a fifth field, `off`: the
  harness is on the per-harness off list under `warp-gate`. `connected`
  is what the harness's file holds now; `off` is what the user asked
  for. The connect sheet needs both: in `per_server` mode no file holds
  the entry, and "would connect" is `supported` and not `off`.
- `tools` also passes `--schemas` and `--refresh` through. A failed
  refresh prints its document and exits 1, as warp-gate's does.
- `set`, `install` and `uninstall` have no `--json` in warp-gate. swe
  prints its own document for them (`{service, expose}` and
  `{enabled, port, mode, sync}`) and sends warp-gate's words to stderr.
- `mode --json` adds `changed` and `sync` to warp-gate's `{mode}`.
  `sync` is `swe mcp sync swe --all --force` after a write while the
  gateway is on, else null.
- `gateway status --json` gained `mode`, `endpoint` and `binary` (the
  `warp-gate` on PATH, or null). It runs no warp-gate, so it is how the
  page tells "not installed" from a gateway that is off.
- `set` runs `warp-gate set`, which is warp-gate's G4 and was not merged
  when G26 shipped. swe depends only on the argv form
  `set <id> --expose=<value>` and the exit status. Against a warp-gate
  without the command it says to update warp-gate and exits 1.
- `add` and `update` are not built: they wait for warp-gate's G13.

## Sync with `gateway.mode: single` (G27)

When the gateway is enabled and the mode is `single`, a hub sync changes
in three ways:

1. It writes one entry named `warp-gate`, with the definition
   `{"url": "http://127.0.0.1:<port>/mcp"}`, into each connected harness.
2. It writes no `/mcp/<name>` entry for a shared server, and removes one
   it wrote earlier. Otherwise a session would see each tool twice.
3. Every other server syncs exactly as today.

Rules:

- `warp-gate` is a name swe reserves. It is not stored in `mcpServers`;
  sync adds it from the gateway settings. A hub or harness server already
  named `warp-gate` with a different definition is reported as a conflict
  and left alone.
- Whether a harness is connected uses the existing per-harness off list
  (`swe.disabled.<harness>`), under the name `warp-gate`. A harness is
  connected unless it is on that list. `connect` and `disconnect` edit it.
- A harness whose config file takes local servers only (Claude Desktop)
  cannot hold a URL entry. It gets no `warp-gate` entry and is reported
  as `supported: false`, `why_not: "local servers only"`, until
  warp-gate's stdio bridge (its G11) exists.
- The sync summary line counts the entry once: "1 through the gateway
  (warp-gate, 18 services)".
- `--dry-run` shows the `warp-gate` entry to add and each per-server
  gateway entry to remove.
- Switching the mode back to `per_server` and syncing restores the
  per-server entries and removes the `warp-gate` entry.
- With the gateway not enabled, the mode has no effect: shared servers
  sync as their stdio definitions, as today.

When warp-gate's access token is on, sync also writes the
`Authorization` header into the `warp-gate` entry and into every
per-server gateway entry. That part is built with warp-gate's G10, not in
G27.

As built in G27 (2026-12-05). The rules above left these open:

- **A disconnected harness runs its own copies.** A harness on the off
  list gets no `warp-gate` entry and, for each shared server, the
  server's own definition, as a harness that takes local servers only
  does. The other reading, no shared server at all, would take servers
  away from a harness without saying so. A `/mcp/<name>` URL swe wrote
  there earlier is replaced by the copy without `--force`: left, the
  harness would still use the gateway it was taken off.
- **A hub with no server still settles the entry.** A sync from an
  empty hub used to stop at once. It now goes on when there is an entry
  to add, move or remove, so a connect or disconnect after the last
  server went does what it says.
- **What sync removes without `--force`.** Only what swe wrote for a
  server the harness now reaches through the entry: its `/mcp/<name>`
  URL, or the hub's own definition unchanged (written before the
  gateway was on, or while the harness was disconnected), and the entry
  itself once it should not be there. A definition the harness changed
  (other arguments, say) is a conflict like any other: kept and counted
  as skipped, or removed with `--force`. So a plain sync, and the one
  `swe setup` runs, leave no second road to a server beside the entry.
- **A conflict falls back to one entry per server.** A harness that
  holds its own server named `warp-gate` keeps it, is reported, and has
  its shared servers written as `/mcp/<name>` URLs, so it still reaches
  them. A hub server by that name stops the entry for the whole run and
  syncs as the server it is; the run says to rename it. Where that run
  was asked about the name, an entry swe wrote under it earlier is
  removed first, so the hub's server takes the name and no server is
  reached twice. A run that leaves the name or a shared server out
  (`--only`, `--except`) leaves that entry, and the servers behind it,
  as they are. A hub server by that name with the gateway's own
  definition is taken as the entry.
- **The entry is never the price of a narrowed run.** It may be a
  harness's only road to the shared servers, so sync removes it only in
  a run that also settles every shared server for that harness. A run
  narrowed away from any of them (`--only`, `--except`, the picker)
  keeps the entry and says so. `tests/test_mcp_gateway_single.py`
  (`SyncInvariantsTest`) runs all 3,456 combinations of what a harness
  holds, the gateway settings, the selection, `--force` and whether the
  shared server's key has a value, and holds each to six rules: no
  shared server becomes unreachable, swe never leaves a second road to
  one, nothing the harness changed goes without `--force`, the hub's
  servers are not changed, a run that is not narrowed leaves the entry
  exactly where the settings ask for it, and no `${NAME}` with no value
  is ever written into a harness.
- **The name is selectable.** `--only` and `--except` match `warp-gate`
  like a server name. A run that leaves it out leaves the entry as it
  is, and writes no `/mcp/<name>` URL beside an entry already in place.
  A run that settles the entry clears every per-server gateway URL in
  that harness, selected or not, because either one beside the entry
  shows a server's tools twice.
- **A key with no value no longer stops a `single` sync** for a server
  every target reaches through the entry: no harness is handed its
  definition. It still stops a run that has to hand the definition to a
  harness (a local-only or disconnected one), and `per_server` mode is
  unchanged.
- **The per-harness switch of a shared server says nothing in `single`
  mode.** Every connected harness reaches every service (Q1). The
  Per harness view should say so for a shared server.
- **`connect` and `disconnect` sync one harness at a time**, the entry
  and the shared servers only, without `--force`, and adopt nothing. A
  definition the harness changed therefore stays through both, counted
  as skipped. A harness whose file cannot be written gets its switch
  put back. A connect that leaves the harness without the entry (its
  own server sits under the name) is reported as failed; its switch
  stays on, since that is what was asked. A disconnect leaves out a
  copy whose key has no value and names it. Both refuse a harness that
  takes local servers only, and both refuse outright while the hub
  holds its own server named `warp-gate`: no entry could be written,
  and the switch under the name would be that server's.
- **The name is reserved everywhere.** `swe mcp add` (and the web
  page's Add, through `add_server`), `enable` and `disable` refuse
  `warp-gate`, and `rename` refuses it as the new name. `rename
  warp-gate <new>` and `remove warp-gate` move or delete only a server
  that merely has the name: the gateway's own entry stays, and so does
  the off list under the name, which is the entry's switch (renaming a
  hub server of that name takes that server's marks along, as any
  rename does). `--prune` never takes the entry. Adoption and
  `discover` never pull the entry into the hub.
- **A shared server behind the entry is held.** While any harness holds
  the entry, `discover` calls no shared server orphaned, whatever the
  gateway settings say, so `--prune` cannot delete it from the hub: a
  mode change or an uninstall touches no harness file until the sync
  that follows, and the entry is still the server's only trace in
  between. `discover` never treats the entry as a definition either, so
  it cannot overwrite a hub server that has the name. `swe mcp enable
  <shared server> --for=<h>` for a connected harness only clears the
  mark: restoring an entry beside the gateway's would show the tools
  twice.
- **A server switched off for a harness stays off when the entry goes.**
  In `single` mode a connected harness reaches a shared server even if
  the server is on that harness's own off list (Q1: same services for
  all). The mark is still there: when the entry leaves (back to
  `per_server`, the gateway off, a disconnect), that server is not
  written for that harness. `swe mcp disable <shared server> --for=<h>`
  finds nothing to switch off while the harness is connected.
- **A key with no value, when the entry goes.** A plain sync that has to
  hand a harness a definition whose key has no value stops and writes
  nothing, so the entry stays. `swe setup` and `disconnect` leave that
  one server out and name it, and take the entry out: the server could
  not run through the gateway without its key either, and the next sync
  after the key is stored writes it.
- **Going back to `per_server` writes fresh entries.** Keys a user added
  to a `/mcp/<name>` entry by hand (a timeout, say) went with the entry
  when the harness connected, and are not restored.
- **Owed to the web page (G30).** Its per-row sync has its own writer
  (`webapp/pages/mcp.py::_write`), which does not know the gateway: in
  `single` mode it shows a connected harness as missing a shared server
  and can write that server's own definition beside the entry. The next
  hub sync takes an unchanged copy out again. G30 should hide those
  targets. Done in G30: `_plan` leaves the connected harnesses out of a
  shared server's targets and refuses one named (422 `via_gateway`), and
  `_write` stops before writing a copy beside the entry.
- **Sync report fields.** Each target row gains `gateway_entry`,
  `gateway_services` and `gateway_removed`; `via_gateway` keeps its
  meaning. See [docs/json-contracts.md](../json-contracts.md).

## Previewing a change (G32)

The page shows the sync preview before the strip's switch, the mode
control or a service's On switch changes anything. A plain dry run plans
from the hub as stored, so it could only show that preview after the
change. A dry run from the hub therefore takes four more flags:

| Flag | Previews |
|---|---|
| `--assume-gateway=on\|off` | what `swe mcp gateway install` or `uninstall` would leave |
| `--assume-mode=per_server\|single` | `swe mcp gateway mode` |
| `--assume-shared=a,b` | `swe mcp gateway share` |
| `--assume-unshared=a,b` | `swe mcp gateway unshare` |

They change the gateway settings and the `shared` flags in memory for
that run. Nothing is written, the hub included, and the report keeps
its shape. They are refused without `--dry-run`, from another source
than the hub, and for a name the hub does not hold.

The rule, which `tests/test_mcp_gateway_single.py` (`SyncAssumeTest`)
holds on 13,824 combinations of what a harness holds, what the hub
stores, the change, the selection, `--force` and a missing key: a dry
run with the flags says exactly what a plain dry run says once the
change is really in the hub (exit status, report and printed lines).

What each control runs:

| Control | Preview | On confirm |
|---|---|---|
| Strip switch on / off | `swe mcp sync swe --all --gateway-only --dry-run --assume-gateway=on\|off`, which also reports the full sync's catch-up apart | `gateway install\|uninstall`, then `--gateway-only` for real, or the full `--force` sync when the catch-up box is ticked |
| Use one entry per harness (or per service) | `swe mcp sync swe --all --gateway-only --dry-run --assume-mode=single` (or `per_server`), which also reports the full sync's catch-up apart | `gateway mode single\|per_server`, then `--gateway-only` for real, or the full `--force` sync when the catch-up box is ticked (see "Turning one entry per harness on or off") |
| A service's On switch, gateway on, either mode | `swe mcp sync swe --all --gateway-only --only=NAME --dry-run --assume-shared=NAME` (or `--assume-unshared`), with the catch-up apart | `gateway share\|unshare NAME`, then the same sync for real, or `--only=NAME --force` when the box is ticked |
| A service's On switch, gateway off | none: the hub flag alone | `gateway share\|unshare NAME` |
| Finish the sync (after a sync that stopped part way) | the same sync with no `--assume-*` flag: `--only=NAME` for a service, every server otherwise; `--gateway-only` unless the box was ticked, and the full sync for a service just added | the sync for real |

## The access token (G33)

warp-gate's G10 adds an access token: with `gateway.token: true` in
`~/.swe/mcp.json` (the JSON value `true` only) it refuses every request
that does not send `Authorization: Bearer <token>`. The token sits in
warp-gate's token file, `$WARP_GATE_HOME/token`, else
`~/.warp-gate/token`; `warp-gate token on` writes it.

A hub sync with the gateway on and the token on:

- reads the token file once. A file that is missing, unreadable, over
  4096 bytes, or that holds no single token of 32 characters or more
  stops the run before any write: exit 1 and "Not syncing:
  gateway.token is on, but <path> holds no usable token. Run: warp-gate
  token on". The value is never printed, logged or put in the report.
- writes the header into the `warp-gate` entry (`single` mode) and every
  `/mcp/<name>` entry (`per_server` mode), in each harness's own
  spelling: `headers` for most, `http_headers` for Codex, which does
  not read a `headers` table. Any other header the harness holds on
  swe's own entry stays.
- rewrites an entry whose header is missing or holds another token (the
  token turned on, or rotated) without `--force`, when it sits at the
  gateway's own URL: the entry is swe's own. One at another loopback
  port stays a conflict. For Codex only `http_headers` counts as sent.
- reports `gateway_header` per harness: `written` when every gateway
  entry it holds sends the token, `stale` when one the run did not
  rewrite (a narrowed run) still sends another or none, `unsupported`
  when its config has no place for a header, and null with the token
  off or no gateway entry. `stale` and `unsupported` each print a line.

The token stays in harness files. Switching off a server whose entry
sits at the gateway's URL (`swe mcp disable`) keeps no copy of it:
enable syncs it from the hub again, and does the same for a copy kept
before G33 at that URL. An entry at another port keeps its copy like
any other. A `/mcp/<name>` entry with no hub server is refused by
`disable`, which names the `swe mcp remove` to run. A `/mcp/<name>` entry left behind
is never adopted into the hub or offered by `discover`, and is not
counted in `gateway_header`. A token file that is not a regular file
(a FIFO, a folder) reads as no token, without waiting.

With the token off, sync leaves a header the harness holds where it is:
it cannot tell a header it wrote from one the user added. Account homes
(`swe init` linking an account's MCP file) render gateway entries the
same way, and leave a shared server out, with the reason, when the
token is on and the file holds no usable token. There swe records each
entry it writes by digest, so it knows the header is its own: with the
token off a recorded entry is written again without it. The gateway being off
needs no token.

## The page

The Mac app builds it first (G28, G29). The web app follows (G30) with
the same regions and labels. Both use the existing design tokens and
components: the catalogue card and category tabs from the service
catalogue sheet on the Service status page, the server sheet's Facts
rows, and the state arrows for running, idle and error.

### View switch

A two-part control in the page header: **Per harness** and **Warp-Gate**.
The choice is remembered per device. The Warp-Gate part is shown even
when warp-gate is not installed, so the feature can be found.

### Warp-Gate view

| Region | Content |
|---|---|
| Strip | A switch labelled **Warp-Gate**, the endpoint `http://127.0.0.1:8478/mcp` in the code font, and a **Connect harnesses** button showing how many are connected. |
| Tools row | A search field with the prompt "Search services", and **Add custom service**. |
| Category tabs | All, Dev, Productivity, Research, Social, Search, Other. These are the hub's existing type labels. |
| On | A two-column grid of cards for services that are on, with the count in the section title. |
| Catalogue | Cards for catalogue entries not added yet, each with **Add**, or the reason it cannot be added. Add runs `swe mcp gateway add`, which clones and builds the service; the card shows "Adding" until it finishes and the error with the log path when it fails. |
| Not through the gate | Rows for servers that stay per harness, each with its reason ("Keeps state per session", "Reached at a URL") and a link to the Per harness view. |
| Footer | "N of M" for the filter in effect. |

A service card shows: the service icon or its first letter, the title,
one line with the tool count and the key state ("24 tools · key saved",
"8 tools · no key needed", "Needs MCP_NOTION_TOKEN"), and the state on
the right (a state arrow with "Running", "Idle" or "Error"). Clicking a
card opens the service sheet.

The strip's switch runs `swe mcp gateway install` or `uninstall`. Before
it runs, a confirmation shows the sync preview: which harness files will
change and how. Turning it off puts each shared server back as its own
entry in every harness that had it.

States the view must handle:

| State | What shows |
|---|---|
| warp-gate not installed | The strip with the switch off and one line: "Warp-Gate is not installed", with the install command. No cards. |
| Installed, switch off | The strip, and the catalogue greyed out. |
| On, not answering | The strip with "Not answering on port 8478" and a Retry button. Cards show their last known data. |
| Loading | Card placeholders in the grid. |
| No services on | The catalogue section first, with one line inviting the user to turn a service on. |
| A service in error | Its card shows the error state; the sheet shows the message. |
| Search with no match | "No services match" and a Clear button. |

### Service sheet

| Region | Content |
|---|---|
| Header | Back to Services, the icon, the title, a line with "Built in" or "Custom", the repo and the service id, and the **On** switch. |
| Facts | State, Tools, Calls, Last call. |
| Keys | One row per key name with "Saved" or "Missing", and **Replace** or **Set**. Values are never shown or fetched. |
| How agents see it | **On demand** or **Listed**, with one line explaining each. Listed shows the tool count that will be added to every session. |
| Tools | A search field and one row per tool: the name, a "Read only" or "Can write" chip, and a disclosure that shows the description. |
| Footer | **Done**. A custom service also has **Remove**. |

The On switch runs `swe mcp gateway share` or `unshare`, and then brings
the harness files in line, because those two commands only change the hub
flag and print a hint:

- With the gateway on, in either mode, the switch previews and then runs
  `swe mcp sync swe --all --gateway-only --only=NAME`, with
  `--assume-shared=NAME` or `--assume-unshared=NAME` in the preview, and
  offers the full `--only=NAME --force` sync as the catch-up box (see
  "The strip's switch and a service's On switch"). In `per_server` mode every
  harness swaps between its gateway URL and its own command; without it a
  service turned off would leave harnesses pointing at a URL warp-gate no
  longer serves. In `single` mode warp-gate stops serving a service that is
  turned off, so each connected harness, which holds no copy, needs its own,
  and the sync writes one; turning a service on takes out the copies the
  one entry now covers.
- With the gateway off the switch is the hub flag alone, and the sheet
  says no harness file changes. So is turning a service off while one of
  its keys is not saved (see "As built in G30").

A failed sync leaves the switch showing the hub's real state and names
the harnesses that did not update. The strip then offers **Finish the
sync**, which runs that same sync again (no `--assume-*`, the hub as it
is), for the service alone.

Setting a key uses `swe mcp secret set`, as the server sheet does today.
The choice between on demand and listed runs `swe mcp gateway set`.

### Connect harnesses sheet

The endpoint, then one row per harness: its icon and name, and either
**Connected**, a **Connect** button, or the reason it cannot connect
("Local servers only"). Connect and disconnect run
`swe mcp gateway connect` and `disconnect`, which sync that harness.

In `per_server` mode there is no single entry to connect, so the rows
show which harnesses would connect and the sheet has one control at the
top: **Use one entry per harness**, which sets the mode to `single`
after showing the dialog below. In `single` mode the same place offers
**Use one entry per service**, which sets it back to `per_server`
through the same dialog.

A row's Connect and Disconnect were already scoped: `gateway connect`
and `disconnect` sync that one harness, the `warp-gate` entry and the
shared servers only, without `--force`.

### Turning one entry per harness on or off

Approved by Kai from a mockup on 2026-12-06. The first version of this
dialog ("Use one entry per harness?") previewed and ran the full hub
sync, so beside "Adds the warp-gate entry" each harness also listed
catch-up nobody asked for: hub servers never synced there ("adds
dv__sentry, dv__vercel, sr__context7, sr__exa and 2 more") and a
definition the harness had changed (Codex's `node_repl`). Claude
Desktop, which takes local servers only, would have received 20 local
servers, the 18 shared ones among them.

The mode change now runs a scoped sync, `swe mcp sync swe --all
--gateway-only`, which changes the gateway's own entries and nothing
else (see [docs/json-contracts.md](../json-contracts.md)):

- the `warp-gate` entry, added or removed;
- for each shared server, the `/mcp/<name>` entry swe wrote, or swe's
  unchanged copy of the hub's definition: taken out where the entry now
  reaches it, written where the entry goes (it reached every shared
  service, so each comes back), swapped for the server's own definition
  for a disconnected harness;
- a `/mcp/<name>` URL of a server unshared since it was written,
  swapped for the server's own definition;
- nothing in a harness that takes local servers only, and nothing for a
  server the harness was never given or a definition it changed (that
  one is kept and counted as skipped).

Its dry run reports the rest apart, as `catch_up`: what the full
`--force` sync would also change. The dialog:

| Part | Content |
|---|---|
| Title | "Turn on Warp-Gate for N harnesses" (mode to `single`) or "Turn off Warp-Gate for N harnesses" (back to `per_server`). N counts the harnesses whose `warp-gate` entry the run adds, keeps or moves (on) or removes (off). "1 harness" when N is 1; "Turn on Warp-Gate" alone while the preview loads. |
| Lead | On: "Each gets one entry, `warp-gate`, which reaches the M shared services. Nothing else in their configs changes." Off: "Each loses its `warp-gate` entry and gets its own entry back for each of the M shared services. Nothing else in their configs changes." M is `gateway_services` from the report ("service" when 1). |
| Rows | One per harness: its icon and name, then what changes. "Adds `warp-gate`", plus "removes K per-server entries" only when it holds some (`gateway_removed`). "Removes `warp-gate`", plus "puts back K per-server entries" (`added`). "Already has `warp-gate`", "Moves `warp-gate` to the new port". "Keeps its own NAME" when a definition it changed stays (`skipped`). A disconnected harness (`off`) reads "Disconnected: K entries become their own copies" (`updated`), or "Skipped: disconnected" with nothing to change; any other harness with `updated` adds "rewrites K per-server entries". Skipped rows read "Skipped: takes local servers only" (`local_only`), "Skipped: has its own server named warp-gate" (`conflict` with nothing else to change; with changes the row reads "Keeps its own server named warp-gate" and then what changes, since its shared servers keep an entry each), and are muted. "No change" for anything else. |
| Also out of sync | Shown only when `catch_up` has a row or an error: the heading "Also out of sync (not changed unless ticked)" and one unticked checkbox. Its label sums the catch-up: "Add N hub servers missing from H harnesses" (the distinct names in every row's `added`), a line with the first three names and "and N more", "Rewrite NAME in HARNESS" for each `updated` (grouped per harness), and "Remove NAME from HARNESS" for each `removed`. With `error` set the checkbox is disabled and the line says the full sync would stop, and why. |
| Buttons | Cancel, and **Turn on** or **Turn off**. |

Confirm sets the mode (`swe mcp gateway mode single|per_server`), then
runs `swe mcp sync swe --all --gateway-only`, or with the box ticked the
full `swe mcp sync swe --all --force --no-adopt`, which does both parts
in one apply. As for every change, confirm reads the preview again first
and stops, showing the new one, when the files moved since; with the box
ticked the catch-up rows are compared too.

What changes animates (the count in the title, rows, the section, the
checkbox's detail), within reduced motion. No all caps; the design
tokens and components of the change sheet.

### The strip's switch and a service's On switch

Approved by Kai from a mockup on 2026-12-06: the same split. Each
previews and runs the gateway-only sync (`--gateway-only`, with
`--only=NAME` for a service) and offers the rest under "Also out of
sync (not changed unless ticked)", the one unticked box with the mode
dialog's words ("Add 1 hub server missing from 3 harnesses" and the
names under it for a single service too). The sheet keeps its title,
rows and buttons; its lead ends "Nothing else in their configs
changes." With the box ticked confirm runs the full sync, narrowed the
same way, in one apply.

A run narrowed with `--only` keeps the `warp-gate` entry (G27), and
settles the named server's road in each harness that keeps it: where
the entry no longer reaches the server (turned off in `single` mode,
or the gateway off), the harness gets the server's own definition. A
run that is not narrowed cannot tell a server the entry reached until
now from one the harness was never given, and leaves both to the full
sync. `tests/test_mcp_gateway_scoped.py` (`ScopedMatrixTest`) holds
both runs, over 2,304 combinations of what a harness holds, the hub,
the change and a missing key, to six rules: the preview is the dry run
after the change, catch-up included; nothing but the gateway's entries
changes; no `${NAME}` with no value is written; a narrowed run keeps
the entry and never leaves the server out of reach; swe writes no
second road; and the full sync afterwards changes exactly the
catch-up.

### Add custom service sheet

Fields: Display name, Runs as (Command or URL; URL is disabled with
"Not supported yet" until warp-gate's G9), Command, Keys it needs, and a
checkbox "Keeps state per session, so don't share it". **Add** writes
the hub entry through `swe mcp add` and, unless the checkbox is ticked,
shares it.

### As built on the Mac (G28)

- **Hub services that are off go first in the Catalogue.** The spec's
  regions had no place for a service that is in the hub and off. It is
  listed in the Catalogue ahead of the entries not added yet, as the
  same row, reading "In the hub" and its category. Its sheet (G29)
  holds the On switch, so the row opens the sheet.
- **A hub server reached at a URL stays per harness** with the reason
  "Reached at a URL", whatever warp-gate says about it. warp-gate can
  serve one since its G9, but `swe mcp gateway share` and the sync
  cannot write one yet.
- **Reasons** read: "Keeps state per session" (`stateful`), "Reached at
  a URL" (`url`), "Needs a sign-in" (`oauth`), "Uses the older SSE
  transport" (`sse`), "Its hub entry cannot be served" (`invalid`),
  "Set up by hand" (`manual`). A reason warp-gate adds later shows as
  its own word.
- **The preview comes before the change** (G32). The strip's switch and
  "Use one entry per harness" open a sheet that reads the dry run with
  the matching `--assume-*` flag. Its confirm button stays off until
  the preview is read, and a preview that cannot be read changes
  nothing. On confirm the app runs the gateway command and then the
  full sync that command names.
- **With the gateway off, the mode is only a setting.** "Use one entry
  per harness" then sets it at once, with no preview: no sync follows,
  so none is shown or promised. The sheet says harness files change
  when Warp-Gate is turned on, after that switch's own preview.
- **The preview and the sync after it skip adoption** (`--no-adopt`).
  The preview shows harness files only, so confirm changes nothing
  else: a harness's own servers are pulled into the hub by the next
  ordinary sync, as before.
- **One write at a time.** `WarpGateModel` refuses a second change or
  connect while one runs, whichever sheet asks, and the change sheet
  stays up until its change and sync are over.
- **Confirm reads the preview again.** The model refuses a change that
  syncs without the preview the user confirmed, and dry-runs it again
  first: if any harness file's plan changed since, nothing is changed
  and the sheet shows the new preview to confirm instead. While a sync
  is owed, every change needs its preview, the mode switch with the
  gateway off included.
- **A disconnect names what it left out.** A shared server whose key
  has no value gets no copy in the disconnected harness; the Connect
  sheet says which and which key (`targets[].missing`).
- **A sync that did not finish is owed.** When a change went through
  and the sync after it failed, the strip says so and offers "Finish
  the sync", and the next change runs the full sync even if swe names
  none (a second "Turn off" finds the gateway already off).
- **The strip's count** reads "2 connected" in `single` mode with the
  gateway on, and "2 would connect" before that.
- **The install command** shown when warp-gate is missing is
  `pipx install git+https://github.com/starship-terminal/warp-gate`
  (`WarpGate.installCommand`), the same string the web app shows.
- **The Per harness view** hides the gateway's own `warp-gate` row
  (`in_hub: false`, at a loopback `/mcp` address) and, in `single`
  mode, says under the grid that a shared server's switch does nothing
  for a connected harness. A harness's own server by that name stays
  in the grid, and a harness that holds only the entry keeps its
  column.
- **"Add custom service" opens the page's Add server sheet** until the
  sheet of its own lands with G29. Cards do not open and every
  catalogue entry reads "Set up by hand" until then.
- **A service list that cannot be read** (a warp-gate too old for
  `services`) shows swe's message with Retry above the last list read.

### As built on the Mac (G29)

- **A service's On switch previews while the gateway is on, in either
  mode.** In `per_server` mode harnesses swap the server's entry; in
  `single` mode a connected harness reaches a service through the one
  entry only while it is shared, so turning it off gives each its own
  copy and turning it on takes copies out. Both preview `swe mcp sync
  swe --all --only=<id> --force --dry-run --assume-shared|unshared=<id>`
  and run that sync after `gateway share` or `unshare`. A narrowed run,
  so the `warp-gate` entry stays. With the gateway off only the hub flag
  changes. This replaces "In `single` mode no harness file changes"
  above, which was untrue for turning a service off.
- **Turning off a service with a key not saved changes the hub alone**
  (Kai's call, "Turn off, with a note"). While the gateway is on, in
  either mode, unsharing would give each harness its own copy, which
  cannot start without the key, so no preview and no sync: `gateway
  unshare` clears the flag, the gate stops serving it, nothing is owed,
  and the sheet says "Off. Not added to your harnesses until you save
  MCP_X_KEY." with the real key names. The service is reachable nowhere
  until the key is saved; a normal sync then adds it. Turning a service
  on, or off with every key saved, still previews. The web view (G30)
  does the same.
- **A sync that stopped is owed by its own change.** Until it runs, the
  model takes only that change again or "Finish the sync", which
  previews and reruns that change's sync (no `--assume-*`, since the
  hub holds it). No other change's preview stands for it.
- **Catalogue Add** runs `swe mcp gateway add <id>` (warp-gate's G13);
  the row reads "Adding" meanwhile, a failure shows warp-gate's reason
  with the log path under the catalogue, and success opens the preview
  of the sync that hands the service to the harnesses.
- **Add custom service** writes the hub entry through `swe mcp add` with
  one `${NAME}` reference per key name (no value passes through the
  app) and no harness target, shares it unless "Keeps state per
  session" is ticked, then previews its sync either way (a stateful one
  goes to each harness as its own copy). Runs as URL stays off:
  `swe mcp gateway share` refuses a server reached at a URL.
- **An add owes its sync.** From the moment a catalogue Add or Add
  custom service lands in the hub, that service's sync is owed: a
  cancelled preview, or one that stops on a key with no value yet,
  leaves "Finish the sync" on the strip, and another add waits for it.
  A share or unshare owes its sync before the command runs, so a reply
  that cannot be read still leaves the sync on offer.
- **One write at a time, sheets included.** Expose, Set key, Remove and
  "List again" wait for any change running elsewhere, as the switch
  does, and the add form's fields lock while it runs. A name with a
  comma is never previewed or synced alone (`--only` cannot escape it),
  and the `sync` command swe prints escapes `*`, `?` and `[` in a name.
- **The service sheet** has no repo for a custom service; a built-in
  one shows the folder of its pulled checkout (`dir`) and gets Update.
  Keys are set through `swe mcp secret set` on stdin. "List again" runs
  `tools --refresh`, which starts the service.

### As built in the web app (G30)

The rules above left these open (2026-12-05):

- **Connect and Disconnect in `per_server` mode edit only the off
  list.** There is no `warp-gate` entry to add or remove then, so the
  switch records what the harness will get once the mode is `single`
  (the rows read "Would connect" and "Disconnected") and writes no
  harness file.
- **A service's On switch rewrites files with the gateway on, in either
  mode** (see the service sheet above), and is the hub flag alone with it
  off. A sync that stops part way leaves **Finish the sync** on the strip.
- **Turning a service off with a key not saved is the hub flag alone.**
  With the gateway on (either mode) and at least one of the service's
  keys not saved, the view does not preview or sync: it runs `swe mcp
  gateway unshare <id>` only, owes no sync, and shows "Off. Not added to
  your harnesses until you save MCP_X_KEY." with the missing key names
  joined by ", ". The service is reached nowhere until the key is saved,
  and a normal sync after that adds it. Turning a service on, or off one
  whose keys are all saved, keeps the preview and the sync. The Mac view
  does the same.
- **An add owes its sync, as on the Mac.** A catalogue Add or Add
  custom service opens the preview of that service's sync, and the
  strip offers "Finish the sync" until it runs.
- **The page refuses to apply a preview whose dry run failed**
  (409 `plan_failed`), and stops before the sync when the settings after
  the change are not what the preview assumed.
- **The entry is decided per harness.** A `warp-gate` row where one
  harness holds the loopback entry and another its own server is an
  ordinary server for the second; the first is never a sync source or
  target.

### Rules for both clients

- Animate what changes: the view switch, cards appearing, the sheet, the
  switch. Honour reduced motion.
- No text in all caps, and the code font only for ids, key names, tool
  names and the endpoint.
- The catalogue's category labels and every state word are sentence
  case.
- Secret values never reach the client. The page shows key names and
  whether each is saved.

## Files

| Area | Files |
|---|---|
| Commands | `src/swe/mcp/gateway.py`, `src/swe/mcp/gateway_commands.py`, the `swe mcp` help and completion tables, `tests/test_mcp_gateway.py` |
| Sync | `src/swe/mcp/cli.py` (the sync path), `tests/test_mcp_gateway_single.py` |
| Contracts | `docs/json-contracts.md`, fixtures under `app/mac/Tests/SWECoreTests/Fixtures/` |
| Mac model | `app/mac/Sources/SWECore/Mcp/WarpGate.swift` (new), tests under `app/mac/Tests/SWECoreTests/` |
| Mac view | `app/mac/Sources/SWEApp/Pages/McpWarpGateView.swift` (new), `McpWarpGateSheets.swift` (new), and the view switch in `McpServersPage.swift` |
| Web | `src/swe/webapp/static/pages/mcp.js`, `mcp.css`, the page data in `src/swe/webapp/api.py`, `docs/web-app/mcp.md` |
| Inventory | `FEATURES.md`, `docs/ported-logic.md` for logic written in both Swift and JavaScript |

## Milestones

| Id | Title | Needs | Tier |
|---|---|---|---|
| G25 | This spec and the milestones | | standard |
| G26 | Gateway settings and `swe mcp gateway` commands | warp-gate G5 and G7 | standard |
| G27 | Single-entry sync | G26, warp-gate G3 | hard: it rewrites every harness config |
| G28 | Mac app: Warp-Gate view and connect sheet | G26, G27, G32 | standard |
| G29 | Mac app: service sheet and add sheet | G28 | standard |
| G30 | Web app: Warp-Gate view | G26, G27 | standard |
| G32 | Sync preview of a gateway change (`--assume-*`) | G27 | hard: it is in the sync path |
| G33 | Sync writes the access token's header | G27, warp-gate G10 | hard: it is in the sync path and handles a secret |

Both views wait for G27 as well as G26: their Connect controls and the
mode switch do nothing until the single-entry sync exists.

The catalogue's Add button waits for warp-gate's G13. Until then a
catalogue card shows "Set up by hand".

## Screens to capture

Each UI milestone attaches screenshots at desktop width, and the web app
at phone width too:

- G28: Warp-Gate view with services on; not installed; not answering;
  loading; no services on; search with no match; the connect sheet.
- G29: service sheet for a service with a saved key, one with a missing
  key and one in error; the tools list with a row open; the add sheet
  empty and with a validation error.
- G30: the same states as G28 and G29 in the web app, in light and dark.

## Answered questions

The owner answered these on 2026-11-20.

| Id | Question | Answer |
|---|---|---|
| Q1 | Should one connected harness see a different set of services from another? | No. Same for all. Use the Per harness view for servers that need it. |
| Q5 | How does a machine with swe get warp-gate? | As its own package on PATH. The page shows the install command when it is missing. swe does not bundle it. |
| Q6 | Should the Warp-Gate view become the default once a machine is in `single` mode? | No. The page opens on the last view used, and on Per harness the first time. |
