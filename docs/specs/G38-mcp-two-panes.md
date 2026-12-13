# G38: The MCP servers page as two panes

The MCP servers page answers two questions that do not depend on each
other:

1. **Which servers is each harness given?** The control pane.
2. **How does each server run?** The gateway pane: once behind warp-gate
   for every session, once per session behind warp-gate, or as each
   harness's own copy.

Today the page mixes them. Its "Per harness" view is a server by harness
grid (9 columns by 36 rows on the owner's Mac on 2026-12-13), and its
Warp-Gate view decides per harness whether the harness is connected at
all. In `gateway.mode: single` every connected harness reaches every
service, so the grid's switch for a shared server says nothing there.

This spec replaces the grid with a harness-first control pane, reworks
the Warp-Gate view into the gateway pane, and changes the single-entry
sync so the two stay independent in every mode. It builds on
[G25](G25-warp-gate-page.md) and changes two of its answers (see
"Answers that change").

Milestones G38 to G44 are in
[docs/roadmap/milestones.yaml](../roadmap/milestones.yaml). The gateway's
own part is in the warp-gate repo, `docs/specs/G22-per-harness-and-per-session.md`
([starship-terminal/warp-gate](https://github.com/starship-terminal/warp-gate)),
milestones G22 to G24 there.

## What the audit found (2026-12-13)

- 19 services ran behind warp-gate and no harness reached them: all 9
  harnesses read "Would connect", and the Connect harnesses sheet has no
  per-harness control in `per_server` mode.
- The view named "Per harness" is organised by server. Seven of its nine
  column headers are an icon with no name.
- "Out of sync 35" of 36: the filter counts a server missing from any
  harness, as if every harness should hold every server.
- Every row's Type read `OTHER` in capitals, while warp-gate knew a
  category for the same servers.
- The grid shows hub ids (`dv__github`) where the Warp-Gate view shows
  titles (GitHub).
- The catalogue sits under the cards for the services that are on, and
  adding from it never asks which harness.

Other tools: gateways that proxy (Docker MCP Toolkit, MetaMCP, MCPHub,
Cloudflare portals) put one object between clients and servers. Tools
that write each client's config (ToolHive, MCP Manager) are server lists
with a per-client toggle. None found was harness-first. A catalogue is
always its own tab or sheet.

## Words

| Word | Meaning |
|---|---|
| Given | A harness is given a server when its sessions can use it now: its file holds an entry for the server, or its `warp-gate` entry reaches it. |
| Turned off | The server is on that harness's off list (`swe.disabled.<harness>`). swe keeps the copy the harness had, if it had one. |
| Not given | Neither: the server is in the hub and this harness was never handed it. `swe mcp add` with no harness leaves a server like this for every harness. |
| Control pane | The view that lists harnesses and, for one harness, the servers it is given. |
| Gateway pane | The view that lists services by where they run, and installs, connects and removes them. |
| Shared | Runs once behind warp-gate for every session. A hub entry with `"shared": true`. |
| Per session | Runs behind warp-gate, one instance for each session that calls it. For a server that keeps state (a browser). warp-gate's G23. |
| Own copy | The harness holds the server's own definition and starts it itself. |
| Local | A server started with a command on this machine. |
| Remote | A server reached at a URL. |

## The two questions in the data

Nothing new is stored. Both answers are already in `~/.swe/mcp.json`:

| Question | Where it lives | Who changes it |
|---|---|---|
| Given to a harness | What the harness's file holds, and `swe.disabled.<harness>`: the names turned off for it | `swe mcp enable` and `disable --for=<harness>` |
| How it runs | The hub entry's `shared` flag, and the catalogue's `stateful` label | `swe mcp gateway share` and `unshare`; the catalogue |

What a harness file holds follows from the two, the gateway settings and
whether the harness can hold a URL:

| Gateway | The server | A harness that can hold a URL holds | A harness that takes commands only holds |
|---|---|---|---|
| Off or not installed | any | its own copy | its own copy |
| On, `per_server` | shared | one `/mcp/<name>` entry | its own copy |
| On, `single` | shared | the one `warp-gate` entry, which reaches it | its own copy until G40; from G40 a `warp-gate` entry that runs the bridge |
| On, either mode | not shared | its own copy | its own copy |

Each row is for a harness that is given the server. One that is not
given it, or has it turned off, holds nothing for it, in every row.

So a harness and a server are in one of three states, and the page
shows each in its own place:

| State | Control pane |
|---|---|
| Given | A row with its switch on |
| Turned off | A row in the folded "Turned off" group, and in the Add servers sheet |
| Not given | A row in the Add servers sheet |

Behind the one entry of `single` mode there are only two: a connected
harness reaches every shared service that is not turned off for it, so
"not given" does not exist there for a shared server. G39 keeps a mode
change from moving a server between states, with one exception that is
never silent: on the way back to `per_server`, a service at a URL that a
command-only harness reached through the bridge stops being given to it
(see below).

Not given is not the same as turned off. A full hub sync
(`swe mcp sync swe --all`) still hands a harness the hub servers it was
never given, as it does today; the page offers that only as the
unticked catch-up box. Turning a server off is what keeps it away.
In `single` mode that means servers that are not shared: a shared one
is reached or turned off, and the run that writes a harness's
`warp-gate` entry, a full sync included, keeps what it reached by
turning off the rest (G39, below).

A harness that takes commands only (Claude Desktop) never holds a URL
entry, so sync leaves the gateway's URL out for it, as it does today.
"Its own copy" there means the server's command; it holds nothing for a
server reached at a URL, shared or not. The bridge entry of G40 is for
`single` mode only.

## Answers that change

G25's owner answers of 2026-11-20, changed by the owner on 2026-12-13:

| Id | Then | Now |
|---|---|---|
| Q1 | One connected harness sees the same services as another. | A harness sees the services it is given. In `single` mode warp-gate filters by harness (warp-gate G22, swe G39). |
| Q6 | The page opens on the last view used, and on Per harness the first time. | The page opens on the control pane the first time, then on the last view used. |

"The Per harness view, unchanged, and still the default" (G25, "What
stays the same") no longer holds: the grid is removed in G41.

## Sync in `single` mode (G39)

Waits for warp-gate G22, which serves a per-harness endpoint.

- The `warp-gate` entry sync writes into a harness names that harness:
  `http://127.0.0.1:<port>/mcp?for=<harness>`. warp-gate G22 fixes the
  exact form; swe uses the one it documents.
- warp-gate reads `swe.disabled.<harness>` from the manifest and leaves
  those services out for that caller: out of `list_services`, the tool
  search, the schemas and the listed tools, and a call to one is refused.
  This is a filter for the user's convenience. Any local process can ask
  as any harness, so it is not a permission boundary; the access token
  (G33) and the per-service reads and writes (G36) are unchanged.
- `swe mcp enable` and `disable <shared server> --for=<harness>` for a
  connected harness change the off list, and then bring that harness's
  allow rules (G36) in line with the services it now reaches, as
  `connect` does for one harness. The `warp-gate` entry itself does not
  change. This replaces G27's "finds nothing to switch off while the
  harness is connected".
- The order closes the gap between the two writes. warp-gate does not
  hold a call back for `ask`: that prompt is the harness's own, driven by
  its allow rules (G36). So when the change takes a grant away (enabling
  a service whose reads or writes are `ask` for a harness that holds the
  grant), the allow rules are written first and the off list second, and
  the service is never reachable under the older grant. When it adds a
  grant, the off list is written first. If the rules cannot be written
  the off list is left as it was and the command fails, naming the file.
- Whether a harness holds the `warp-gate` entry is still decided by
  `connect` and `disconnect` alone, as in G27. A connected harness keeps
  the entry when it is given no service at all, so giving it its first
  one, or taking away its last, never has to add or remove the entry.
- Turning `single` mode on keeps what each harness reaches. In the same
  run that writes the entry, each shared server the harness held no entry
  for, and that is not already turned off for it, goes on its off list.
  Without that the entry would hand every harness every service. The
  mode dialog's row says it ("reaches 3 of 19 services"). Going back to
  `per_server` writes a `/mcp/<name>` entry for each shared server the
  harness is given, as G27 does.
- One loss is accepted on the way back. From G40 a harness that takes
  commands only reaches a shared service at a URL through the bridge,
  and `per_server` mode has no entry that harness can hold for it. Going
  back to `per_server` therefore takes those services away from that
  harness: it holds nothing for them and they read "Takes local servers
  only" again. A shared service started with a command is kept, as that
  harness's own copy.
- That loss never happens unasked. From G40, a sync that would cause it
  is refused, naming the harness and the services, unless the run
  carries `--accept-bridge-loss`; its dry run lists them either way. So
  the guard ships with the bridge itself. The dialog row that names the
  loss, and passes the flag once the user confirms, is G44; until then
  the apps show the refusal as they show any preview that cannot go
  ahead, and the switch back cannot be made from them for that harness.
- `swe mcp list --json` reports, for each server, `given_to`: the
  harnesses that hold an entry for it or reach it through their
  `warp-gate` entry. `harnesses` keeps meaning "holds an entry for it",
  and `disabled_in` keeps listing the harnesses it is turned off for. A
  harness in neither `given_to` nor `disabled_in` is not given the
  server. The control pane reads all three.
- G27's invariant test gains two rules: after any sync a connected
  harness reaches a shared server if and only if it is not turned off
  for it, and a mode change leaves every harness reaching exactly the
  servers it reached before, but for the one loss above, which the
  preview has to name.
- The allow rules of G36 are worked out from the services a harness
  reaches, not from every service that is on.

Until G39 ships, the control pane shows a shared server as given to
every connected harness in `single` mode, with its switch disabled and
the reason on hover ("Every connected harness reaches it until
warp-gate filters by harness").

### The mode dialog's new rows (G44)

The sync report is where the dialog gets its rows, so the two halves
have separate owners:

| Part | Owner |
|---|---|
| The dry-run report lists, per harness, the shared servers turned off to keep its reach (`gateway_kept_off`) | G39 |
| The dry-run report lists, per harness, the URL services it loses on the way back to `per_server` (`gateway_bridge_lost`) | G40 |
| The Mac's report decoder (`McpSyncReport.Target` in `McpServers.swift`), its mode plan (`WarpGateModePlan.swift`) and the web dialog read both and draw the rows | G44 |

G39 and G40 fix the field names in
[docs/json-contracts.md](../json-contracts.md); the names here are the
proposal. The rows, after G25's "Adds `warp-gate`" and "Removes
`warp-gate`" words: "reaches N of M services" when turning the mode on
leaves some turned off, and "loses N services it reached through the
bridge" with their names under it, in the warning colour, on the way
back; confirming that dialog is what passes `--accept-bridge-loss`.
Until G44 the dialog shows its G25 rows, which stay true about which
entries change, and a switch back that would lose a service stops at
G40's refusal, shown as the dialog shows any preview error.

## Claude Desktop through the bridge (G40)

Claude Desktop's config takes commands only. warp-gate has
`warp-gate bridge` (its G11): stdio in, the single endpoint out. In
`single` mode sync writes, for a harness that takes local servers only,
a `warp-gate` entry whose command is the `warp-gate` binary on PATH with
`bridge` and the harness's name. `swe mcp gateway services` then
reports it `supported: true`. In `per_server` mode nothing changes for
such a harness: it keeps its own command copies, and it cannot hold a
service reached at a URL. Going from `single` back to `per_server`
removes the bridge entry, gives it back its own copy of each shared
service started with a command, and takes away the URL services it
reached through the bridge. That last part is refused without
`--accept-bridge-loss`, as "Sync in `single` mode" says.

## The page

Both panes share the header: the title, a two-part switch **Harnesses**
and **Warp-Gate**, and Refresh. The choice is remembered per device.

Mockups approved by the owner on 2026-12-13.

### Control pane (G41)

| Region | Content |
|---|---|
| Gateway line | One line: a state dot, "Warp-Gate", its state and service count, the endpoint. Clicking it opens the gateway pane. Not a card of its own height. |
| Rail | One row per harness that reads MCP servers: its logo, its full name and how many servers it is given. The selected row is highlighted. The rail keeps the user's harness order. |
| Harness header | The harness's name, "N on · M turned off", and **Add servers**. A harness that takes local servers only says so here. |
| Given | One row per server the harness is given: the logo or first letter, the title (the hub id when it has none), one line of detail, and a switch. |
| Turned off | A folded group "Turned off, copy kept · M": servers on this harness's off list, each with its switch off. |
| Footer | "K more servers are not in <harness>." and the same Add servers action. |

A row's detail line says how the server reaches this harness, in these
words: "Through Warp-Gate · 41 tools", "Own copy · local" or "Own copy ·
remote". A server whose definition in this harness differs from the hub
carries a warning tag "Differs from the hub"; clicking the row opens the
existing server sheet, which already explains it. A server found in a
harness and not yet in the hub carries "Not in the hub yet".

The switch runs `swe mcp enable` or `disable <name> --for=<harness>`,
as the grid's cells do today. Nothing else about those commands changes
in G41.

Until `given_to` is in the list (G39) the pane works the three states
out from what the list has today: given when the harness is in the
server's `harnesses`, turned off when it is in `disabled_in`, and not
given otherwise. In `single` mode a shared server counts as given to
every connected harness until G39 ships, as "Sync in `single` mode"
says.

**Add servers** opens a sheet titled "Add servers to <harness>":

| Region | Content |
|---|---|
| Search | "Search N servers". |
| Category tabs | All, Dev, Productivity, Research, Social, Search, Other. |
| Running on Warp-Gate | Services that are on and that this harness does not have, turned off or never given, each with **Add**. |
| In the hub | Every other hub server this harness does not have, each with **Add**. |
| Footer | "N more in the catalogue", which closes the sheet and opens the gateway pane, and **Done**. |

Add gives the server to this one harness (`enable --for`), which
restores a kept copy, writes the hub's definition where the harness
never had one, or in `single` mode takes the server off the harness's
off list. So the sheet is the full list of what a harness can still be
given, and the folded group is a shortcut to the ones turned off.
Installing a catalogue entry is the gateway pane's job, so the sheet
never installs.

A server this harness cannot take is listed with Add disabled and the
reason beside it, in both sections. Today that is a server reached at a
URL for a harness that takes commands only ("Takes local servers
only"), the case the server sheet already marks "commands only". The
sheet never runs an `enable` that sync would skip. From G40, in
`single` mode, such a harness reaches a shared URL service through the
bridge, so Add is enabled for those.

What the grid did that moves or goes:

| Grid feature | Now |
|---|---|
| A checkbox per server and harness | The switch on the harness's row |
| Row checkbox (every harness at once) | The server sheet's master switch, unchanged |
| Out of sync and Conflicts tabs | Gone. A differing definition is a tag on the row. |
| Compare chips, column reorder | Gone with the columns |
| Host and Type filters | Gone from this pane; the gateway pane splits Local and Remote |
| Check health | Kept, in the header of the control pane |
| Server folders section | Kept under the control pane, unchanged |
| Server sheet (definition, harness switches, tools, files, remove) | Kept, opened from a row |

### Gateway pane (G42)

| Region | Content |
|---|---|
| Strip | The Warp-Gate switch, the endpoint, and one small button per harness (its logo) showing whether it goes through the gate. Each has a hover tip with the harness's name and state, and a VoiceOver label. A harness that cannot is dimmed with the reason. This replaces the Connect harnesses sheet's rows. The mode control and its dialog stay where they are; the dialog gains two rows in G44. |
| Tools row | Search, category tabs, and **Add custom service** marked "Beta". |
| Local | Services that run on this machine. On ones first, each with its title, tool count, key state, state arrow and On switch. Catalogue entries not installed yet have an **Install** icon button. |
| Remote | Services reached at a URL, laid out the same way. Catalogue entries not connected yet have a **Connect** icon button. |
| Own copies | Servers that cannot go behind the gate, each with its reason. Clicking one opens the server sheet. |

Rules:

- Install and Connect are icon buttons (a download arrow and a plug)
  with a hover tip and an accessibility label. They run today's
  `swe mcp gateway add`, with its "Adding" state and its error line.
  Connect also runs the sign-in warp-gate's `add` already runs for a
  hosted entry.
- Local or Remote comes from the hub entry (a command or a URL) for a
  service in the hub, and from the catalogue entry's `kind` for one that
  is not. The Mac reads the hub's side from the server list the page
  already loads.
- A service warp-gate runs once per session shows the tag "One per
  session" (warp-gate G23). Nothing on the page chooses between shared
  and per session: the catalogue's `stateful` label decides.
- Sections are ruled rows, not cards, and fold after ten rows.
- Installing or connecting a service keeps today's previewed sync, which
  hands it to every harness that is not switched off for it. Giving it
  to some harnesses only is the control pane's job.
- Custom services keep working. A custom service has no label, so
  warp-gate runs it per session unless its sheet says it can be shared
  (the existing "Keeps state per session" checkbox, ticked by default
  from G23 on).

### States

The control pane must work with no warp-gate installed: every server is
then an own copy and the switches write entries as today. The gateway
line reads "Warp-Gate is not installed" and opens the gateway pane, which
shows G25's "not installed" state.

### Rules for both panes

- Animate what changes: the view switch, the rail selection, rows
  appearing, a group folding. Honour reduced motion.
- No text in all caps. The code font only for ids, key names, tool names
  and the endpoint.
- Secret values never reach the client.
- Use the existing design tokens and components: `Card`, `Tabs`,
  `CatalogueRow`, `AccentSwitchStyle`, `HarnessMarkView`, the state
  arrows, `hoverTip`.

### Web app (G43)

The same two panes with the same regions and labels, at desktop and
phone width. On a phone the rail becomes a menu above the list. The page
data gains `given_to` per server once G39 has shipped; before that it
derives it as the Mac does.

## Files

| Area | Files |
|---|---|
| Sync | `src/swe/mcp/cli.py`, `src/swe/mcp/gateway.py`, `src/swe/mcp/gateway_commands.py`, `src/swe/mcp/inventory.py`, `src/swe/mcp/models.py`, `tests/test_mcp_gateway_single.py`, `tests/test_mcp_gateway_access.py` (new), `tests/test_mcp_gateway_bridge.py` (new) |
| Contracts | `docs/json-contracts.md`, fixtures under `app/mac/Tests/SWECoreTests/Fixtures/` |
| Mac control pane | `app/mac/Sources/SWEApp/Pages/McpServersPage.swift`, `McpHarnessesView.swift` (new), `McpAddToHarnessSheet.swift` (new), `app/mac/Sources/SWECore/Mcp/McpServers.swift`, `McpHarnessBoard.swift` (new) |
| Mac gateway pane | `app/mac/Sources/SWEApp/Pages/McpWarpGateView.swift`, `McpWarpGateSheets.swift`, `app/mac/Sources/SWECore/Mcp/WarpGate.swift`, `app/mac/Sources/SWEApp/Components/CatalogueRow.swift` |
| Web | `src/swe/webapp/static/pages/mcp*.js`, `mcp*.css`, `src/swe/webapp/pages/mcp.py`, `_mcp_gate.py`, `docs/web-app/mcp.md` |
| Inventory | `FEATURES.md`, `docs/ported-logic.md` |

## Milestones

| Id | Title | Needs | Tier |
|---|---|---|---|
| G38 | This spec and the milestones | | standard |
| G39 | Single-entry sync gives each harness its own services | G27, G36, G37, warp-gate G22 | hard: it rewrites every harness config |
| G40 | Claude Desktop through `warp-gate bridge` | G39 | hard: it is in the sync path |
| G41 | Mac app: control pane | G38 | standard |
| G42 | Mac app: gateway pane | G37, G38 | standard |
| G43 | Web app: both panes | G41, G42 | standard |
| G44 | Mode dialog rows for kept reach and the bridge loss, Mac and web | G39, G40, G42, G43 | standard |

G41 and G42 share no file and run together. Neither waits for G39: both
work on today's payloads, and G41 enables the shared rows' switches in
`single` mode once `given_to` is in the list.

G37, the Warp-Gate sign-in ([G37-warp-gate-sign-in.md](G37-warp-gate-sign-in.md)),
changed the same Warp-Gate view files and `gateway_commands.py`, and
merged on 2026-12-13, so G42 and G39 build on it. G42 keeps what
G37 adds (the sign-in filter, the signed-in state on a card, and the
sheet's Account, Tools and Information sections) and moves it into the
new layout: a Remote row shows the sign-in state where a card did, and
Connect starts G37's sign-in for an entry that needs one.

In the warp-gate repo: G22 (the per-harness endpoint), G23 (one instance
per session for a `stateful` entry) and G24 (a catalogue batch with
Playwright as the first `stateful` entry). G42's "One per session" tag
shows once G23 reports it and needs no change here.

## Screens to capture

- G41: a harness with servers on and some turned off; a harness with
  none; a harness that takes local servers only; a row that differs from
  the hub; the Add servers sheet with results, with no match and with
  nothing left to add; loading; warp-gate not installed; a narrow window.
- G44: the mode dialog turning the mode on with some services kept off,
  and turning it off with a harness that loses bridged services; Mac and
  web.
- G42: both sections with services on; a catalogue entry installing and
  one that failed; the strip with every harness through the gate, with
  one that cannot, and in `per_server` mode; not installed; not
  answering; search with no match.
- G43: the same states in the web app at desktop and phone width, light
  and dark.

## Not in this spec

- Profiles or presets of servers. Copying one harness's set to another
  can come later.
- Swapping a custom hub entry for its catalogue twin.
- `node_repl` and other servers that need the session's project folder
  stay own copies until warp-gate can pass that folder through.
- The landing page's MCP screenshot and video.
