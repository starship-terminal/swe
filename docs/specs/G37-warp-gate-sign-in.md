# G37: Warp-Gate sign-in

Sign-in for hosted MCP services behind warp-gate, in swe's CLI and in the
Mac app's Warp-Gate view. warp-gate owns the sign-in (its G15 spec,
"Explicit sign-in state", and the `--events` stream); swe passes it
through and the app reads it. swe ports none of it.

## CLI

| Command | What it does |
|---|---|
| `swe mcp gateway login <id> [--no-browser] [--json\|--events]` | runs `warp-gate login` against the hub file |
| `swe mcp gateway logout <id> [--json\|--events]` | runs `warp-gate logout` |
| `swe mcp gateway add <id> [--no-sign-in] [--no-browser]` | passes both flags on |

- The output is warp-gate's, unchanged: text straight to the terminal,
  one `--json` document at the end (the steps on stderr as they
  happen), or `--events` JSON Lines, each written on and flushed as it
  arrives. The exit status is warp-gate's: 0, 1, or 130 for `stopped`.
- warp-gate runs in its own process group. SIGINT or SIGTERM sent to swe
  is passed to it once, and it ends the run `stopped` and still prints
  how it ended. There is no time limit: warp-gate gives up on the
  browser by itself.
- A warp-gate missing from PATH, or too old for `login` or a flag
  (argparse's refusal, which swe holds back), is named in one plain line
  with exit 1 and nothing on stdout.
- `services --json` rows gain `host`, the host of the hub entry's URL
  (never its path or query), for the app's "Reached at".
- No token, code or query value is printed: warp-gate prints none, and
  swe reads nothing of `~/.warp-gate/oauth`.

## Mac app

The Warp-Gate view, extended (no new page).

- **Board.** A "Sign-in" dropdown beside the search field: Any sign-in,
  Browser sign-in, Key, None. A catalogue entry whose kind warp-gate
  does not say (a built one) shows under Any sign-in only. A hosted
  catalogue card reads "Hosted by <developer> · browser sign-in" (or
  "· needs a key", "· no sign-in"); for an `oauth` entry its button is
  "Sign in", which adds it with `--no-sign-in` and runs the sign-in in
  its sheet. An on card reads "<n> tools · signed in", or "Not signed
  in" in the warning style with a "Sign in" button.
- **Account** replaces Keys on a service warp-gate signs in to. Signed
  in: "Signed in", "since <date> · refreshes on its own", Sign in again,
  Sign out (confirmed first). Not signed in: Sign in. While a run goes on,
  each step with its state; the browser step shows its time left, "Open
  the page again" (the `url` event's address, never shown) and Cancel
  (SIGINT to swe; the run ends `stopped`). When it ends: the declared
  state, and on failure the failed step's reason and Try again. After
  Cancel the box shows whatever the last line declares (a failure
  already reported wins over the stop). A run with no state line ends
  "The sign-in ended without a result." and offers Try again; it never
  shows swe's or warp-gate's stderr (it can hold the sign-in address),
  only swe's own refusals (warp-gate missing or too old, a usage line).
  Cancel pressed and no state line reads stopped. The service list read
  after a run says where the sign-in stands; when that read fails, the
  run's declared sign-in or sign-out stands in for the row. The run
  belongs to the model, so closing the sheet does not stop it, quitting
  the app interrupts it, and a card's Sign in is off (with a tip) while
  another sign-in runs.
- **Header and State.** The sheet's header names where the service came
  from ("Catalogue · <id>" or "Custom · <id>"). A service that needs a
  sign-in and has none reads State "Not signed in" in the warning style,
  with "Sign in below to start it."
- **Tools** is two rows, Reads and Writes, each open to its tool names,
  each with a dropdown (Always allow, Ask first, Off) bound to the
  service's `reads` or `writes` through `swe mcp gateway set`. A search
  field above them filters both rows ("n of m") and opens a row that
  holds a match; a long row scrolls in place. While the gateway is on
  the allow-rules sync is owed and its preview opens.
- **Information**: Developer (name and site), Reached at (host only),
  Runs ("Hosted by the vendor, through warp-gate", "Built in" or
  "Custom").

### What the Account box shows

`WarpGateAccount.of` holds this table and `theAccountStateMatrix` in
`WarpGateSignInTests.swift` checks every row state against every run
state. A declared `signed in` or `signed out` is the news; otherwise the row
decides whether the service is signed in, and the run supplies the reason
and its steps. A run with no state line counts as stopped after Cancel, else as failed with the reason
"The sign-in ended without a result."

| Row `signed_in` | Run ended | Headline (style) | Under it | Buttons |
|---|---|---|---|---|
| any | still running | Signing in or Signing out | the steps, the browser's time left | Open the page again (browser step), Cancel |
| any | declared signed in | Signed in (success) | since <date> · refreshes on its own | Sign in again, Sign out |
| any | declared signed out | Not signed in (warning) | | Sign in |
| true | sign-in failed | Still signed in (success) | the failed step's reason | Try again, Sign out |
| true | sign-in stopped | Still signed in (success) | The new sign-in was stopped. | Try again, Sign out |
| true | sign-out failed or stopped | Still signed in (success) | the reason, or The sign-out was stopped. | Try again |
| false or null | sign-in failed | Not signed in (danger) | the failed step's reason | Try again |
| false or null | sign-out failed | Not signed out, or Sign-out incomplete (danger) | the reason | Try again |
| false or null | sign-in stopped | Stopped (neutral) | The sign-in was stopped. No sign-in was saved. | Sign in |
| false or null | sign-out stopped | Stopped (neutral) | The sign-out was stopped. | Sign out |
| true | no run | Signed in (success) | since <date> · refreshes on its own | Sign in again, Sign out |
| false | no run | Not signed in (warning) | | Sign in |
| null | no run | no Account box: Keys instead | | |

## Older warp-gate

warp-gate's main branch puts `kind`, `auth`, `developer`, `homepage`
and `signed_in_at` on manifest rows and sends `--events`. An older
warp-gate leaves them out: the app then leaves Developer and "since
<date>" out, reads a URL entry as hosted, and `swe mcp gateway login`
says warp-gate is too old for the command or the flag.

## Debug states

A debug build opens the view in a state with `SWE_WG_STATE`
(`WarpGateDebug`): `filter:<pick>`, `sheet:<id>`, `signin:<id>`,
`cancel`, `tools`, `bottom`.
