# G17: the session view inside the Mac app, behind a flag

Status: built, behind Settings › Experimental › New session view (UserDefaults `sessionWebView`, off by default). With the switch off the Mac app is what it was: every session opens in the native chat (`SessionChatPage`). With it on, a session opens in the web app's React session view (`app/web-session`, G10 to G21, G35) inside a `WKWebView`, loaded from this Mac's own loopback API. G23 flips the default, not this milestone. Depends on G2 (the shell), G13 (the composer) and G15 (the loopback API).

| File | What |
|---|---|
| `app/shared/SessionWebShell/Sources/SessionWebShell/SessionWebPhase.swift` | `ShellEvent`, `ShellFailure`, `SessionWebPhase` and `SessionWebLoad`: the phase the native layer shows, as a pure function of what the shell saw |
| `app/shared/SessionWebShell/Sources/SessionWebShell/SessionWebModel.swift` | `SessionWebModel` (`@Observable`): owns the controller, feeds the reducer, retries, follows a hub that moved, reloads once on a refusal, checks the view drew. `SessionWebTarget`, the host's answer to "where is the hub" |
| `app/shared/SessionWebShell/Sources/SessionWebShell/LocalAPI.swift` | `local.json`: `LocalAPI.parse`, `LocalAPI.read`, `LocalAPIFile` (re-parses only when the file changed, and reports `.stopped` unless the recorded swe is alive, this user's and listening), and `LocalAPIProcess`, that check |
| `app/shared/SessionWebShell/Sources/SessionWebShell/{HubSchemeHandler,RequestRewriter,ShellCache,SessionWebView,HubEndpoint}.swift` | the G2 shell, extended: `onResponse` (`ShellAnswer`, with `isMainDocument`) and `onFailure` hooks, the `X-Swe-Shell-Saved-At` header on a cached answer, one cache key for `/session/` whatever its `?key=`, `SessionWebController.onEvent` and `loadSession(key:)`, an open panel for the composer's attach button on macOS, `HubEndpoint.dataStoreID(named:)` |
| `app/mac/Sources/SWEApp/Pages/SessionWebPage.swift` | the page: the native bar, the banner, the native screens and their words (`SessionWebWords`), the web view host, `MacSessionWeb` (where `local.json`, the cache and the data store are) and `SessionWebFlag` |
| `app/mac/Package.swift` | `SWEApp` and `SWEAppUITests` depend on the shared package by path |
| `app/mac/Tests/SWEAppUITests/SessionWebPageTests.swift` | the page in a real window: closing it releases its model and web view |
| `src/swe/remote/agent.py`, `tests/test_remote_agent.py` | outside `owns`, agreed in review: `LocalApi.close` clears the address it recorded |
| `app/mac/Sources/SWEApp/Pages/SessionsPage.swift`, `ExperimentalSection.swift` | outside this milestone's `owns`, one switch each: the choice between the two pages, the launch argument, and the setting's row |

## What a person sees

| Switch | Open a session | Over the view |
|---|---|---|
| off | the native chat, as before | nothing new |
| on | the new view, beside the same session rail | a bar: "Sessions" back (⌘[), a "New session view" badge, "Old chat", Details |

With the switch on, a row on this Mac opens the new view even while the hub is down (the list's own read found no hub), so its saved page or its native screen shows instead of Details. A mirrored copy (`mirrored`, a session swe restored from its transcript mirror) always opens in the native chat, as G14 keeps it in the web app's old chat. "Old chat" shows the native chat for that session until another session is picked; opening it again from the list shows the new view (G14's choice is per link too). The page's own header names the session (project / title) and its connection, so the native bar carries no title.

## How the page loads

```
SessionWebPage ── SessionWebModel ── SessionWebController ── WKWebView
                        │                    │
                 LocalAPIFile.read()   HubSchemeHandler (swe-hub://local/…)
                 (local.json)                 │  + Authorization: Bearer <token>
                                              │  + X-Swe-Pair: 1, Origin: <url>
                                              ▼
                                  swe's loopback API at local.json's url
                                  (/session/ files, /v1/sessions/…, /v1/status …)
```

1. `MacSessionWeb.makeModel` reads `<home>/.swe/data/remote/local.json` (the home is `AppHome`, so `SWE_APP_HOME` moves it). `url` is the address: the port is never assumed (8476, or `remote.local_port`, or any free port with `0`). Only `http://` on 127.0.0.1 or localhost with a port is accepted (swe binds 127.0.0.1; `[::1]` is refused, since `HubEndpoint` cannot pin an IPv6 literal); a token with a space or control byte is refused, so it can never split a header.
2. The page is `swe-hub://local/session/?key=<key>`. The handler rewrites every request to the API's origin and adds the token. Nothing the page can read carries it (G2's rules: no URL, response header or cache file).
3. The credential is read per request through `LocalAPIFile`, which `stat`s the file and parses it again only when its time, size or inode changed. A token that changed in the file is used by the next request with no reload.
4. **The record must still be swe's.** swe used to leave `url` and `pid` in `local.json` after it stopped, so whatever bound the port next would have been sent the token. Now both sides guard it:
   - `LocalApi.close` (`src/swe/remote/agent.py`) takes `url`, `port` and `pid` out of the file and keeps the token, and only from a record its own process wrote. It does so before it closes the socket, so no other process can bind the port while the file still names it. Every read-check-write of the file (`local_token`, `start`, `_forget_address`) holds `flock` on the sibling `local.json.lock` (`locked_beside`; a sibling, since the atomic rename replaces the file's inode), so a replacement swe that starts during a close keeps its record, and two first uses agree on one token. While serving, the API checks its record every 5 s (`LOCAL_HEAL_S`) and writes it back when it is missing or names a dead process, never when it names another live service, and never after `close`.
   - `LocalAPIFile.read` reports `.stopped` unless `pid` is alive (`kill(pid, 0)`), is this user's (`sysctl` `KERN_PROC_PID`, `cr_uid == getuid()`), and holds a listening TCP socket on the recorded port. The socket check uses libproc: `proc_pidinfo(PROC_PIDLISTFDS)`, then `proc_pidfdinfo(PROC_PIDFDSOCKETINFO)` per socket, matching `TSI_S_LISTEN` and the local port. All three checks run on every read, that is before every request is handed a credential: a verdict kept even for 2 s let a process that took the port in that time receive the token (found in review). A record without a `pid` never counts.
   - The handler asks the model before every request (`HubSchemeHandler.reachable`). Once the record stops naming the page's origin (`.stopped`, no address, or a moved port), nothing reaches the network: a cacheable GET is answered from the saved copy, anything else fails as a refused connection.
5. The page's web data (IndexedDB outbox, drafts) is in a persistent `WKWebsiteDataStore` whose id comes from a fixed name with the home in it (`HubEndpoint.dataStoreID(named: "mac-local:<home>")`), not from the port: an API that moved port keeps it, and a scratch home (`SWE_APP_HOME`) never shares the real one's waiting messages.
6. The shell's offline copies are in `<home>/.swe/cache/session-web/local/` (`DiskShellCache`: 8 MiB per answer, 64 MiB on disk).

The local API serves `/session/`, `/tokens.css` and the hub's `/v1/sessions` routes, `/v1/status`, `/v1/events`, `/v1/machines`, `/v1/folders`, `/v1/inbox` and `/v1/launches/*`, and refuses a request whose `Host` is not loopback. Its token is the only gate on the session routes: they do not check `Origin` (a request with the token and `Origin: http://evil.example` was answered in review). The handler sends the API's own origin anyway. The page cannot set `Authorization`, `Origin`, `X-Swe-Pair` or `X-SWE-Device` (the header the API records the caller's device from): the shell owns them.

## The states

Every state but `ready` has native words. A spinner, not a blank page, covers the view until the page has loaded.

| Phase | When | What shows | Leaves by itself |
|---|---|---|---|
| `loading` | a load started | a spinner and "Opening the session…" | yes, when the page answers |
| `ready` | the page came from the API and drew | the view | |
| `savedCopy(savedAt)` | the page came from the shell's copy: the API could not be reached, timed out, or answered 502 to 504 | the view, under "Showing the copy of this view saved <time>: this Mac's session service didn't send a live one. It goes live when the service answers." and Try again | yes: the first answer from the API lifts the banner |
| `reconnecting` | the page was live, then a request found the API gone | the view, with no native banner: the page's own header and banner already say "The hub is not answering" and when it retries (a native line said the same thing twice) | yes, the same way |
| `unreachable` | the recorded swe is alive and holds the port but did not answer, and no copy was saved (a first launch, a cleared cache) | "Can't reach this Mac's session service": swe remote is running at the address but didn't answer; Try again, Use the old chat | yes: the model retries every 3 s, without a spinner |
| `unavailable(.notStarted)` | no `local.json`: neither `swe remote serve` nor `swe remote agent` has run as this account | "This Mac's session service hasn't started", and how to start it | yes, once the file appears |
| `unavailable(.notBound)` | `local.json` has a token and no `url`: swe remote stopped (it now clears the address) or could not bind its port | "swe remote isn't serving sessions on this Mac", how to start it, and `remote.local_port` | yes, once the file names an address |
| `unavailable(.stopped)` | `local.json` names an address, but its `pid` is gone, another user's, or not listening there | "swe remote isn't running": SWE can't reach the swe that wrote the address, so it sends nothing to that port | yes, once a live swe writes the file |
| `unavailable(.unreadable)` | the file is not what swe writes | "SWE can't read where the session service is" | yes, once the file is good |
| `refused` | the API answered 401 or 403, for the page or for a request the page made (including its first, while it loads) | "The session service refused SWE": swe keeps the token across restarts and makes a new one only when the file is removed | yes, when the token in the file changes |
| `notBuilt` | the API answered 503 for the page: this swe has no bundle | "This copy of swe has no new session view", Try again, Use the old chat | no; Try again reloads |
| `broken(words)` | the page answered another error, or loaded and drew no `.swe-sv` within 6 s (G14's check), or its script gave no answer to that check within 6 s | "The session view didn't load" and the words, Try again | no |

The three cases the milestone names:

- **The hub is down.** A swe that stopped clears its address (or, from an older swe, leaves a dead `pid`): the page shows `unavailable(.notBound)` or `(.stopped)` with how to start it, retries every 3 s, and sends nothing anywhere. With a page shown before, the view stays and the page's own banner says the hub is not answering; the handler's gate keeps its retries off the network until a live swe writes the file. A swe that is alive and holds the port but does not answer (hung, or busy past the 6 s timeout) gives the page from the shell's copy (`savedCopy`, with the time it was saved). After the first request the hub fails to answer, the handler answers every cacheable GET that has a copy from it at once for 10 s (`offlineWindow`), so the page's dozen files do not each wait 6 s; streams and sends still try, and any live answer ends the window. The cache key for `/session/` ignores `?key=`, so any session gets the saved page. The timeline does not come back offline: the view reads it from the stream, and the hub sends every JSON answer with `Cache-Control: no-store`, which the shell honours, so no session's state is ever saved. The page says so in its own words ("Cannot load this session yet. The hub is not answering. Trying again. Messages you send wait on this device.") and its composer still queues into the outbox (IndexedDB, kept in the fixed data store).
- **The token changes.** The next request reads the new one. If a request is refused anyway (a 401 or 403 from the API), the model reloads once, silently. A second refusal with the same token shows `refused`, and the model reloads again as soon as the file's token is different. Only Open and Try again reset that count: the page's files load without a credential, so a page that drew proves nothing about the token, and resetting there would reload forever.
- **A first launch with nothing cached.** With no `local.json` at all it is `unavailable(.notStarted)`. With a record whose swe is gone, `unavailable(.stopped)`. With a live swe that does not answer and no saved copy, `unreachable` with the address it tried. Each retries every 3 s, without a spinner, so the page comes up by itself once swe serves. A retry that never settles (WebKit cancelled its load and started nothing) is tried again after 15 s rather than waited on forever.

A hub that moved port (the file's `url` changed while a page was up) shuts the old controller's gate at once, so its next request fails and the model makes a new controller for the new origin and loads the page there. The old controller is detached (no events, no delegate, its load stopped). A credential is only ever given for the origin the file names, so the token never follows the old address.

## How the native layer knows

`HubSchemeHandler` writes one debug line per request it starts and answers (page path, network or cache, status; the query is private) and per failure, and `SessionWebModel` one per phase it publishes, under the `swe.session-shell` subsystem; never the credential: `log stream --level debug --predicate 'subsystem == "swe.session-shell"'`.

WebKit hands its navigation delegate a plain `URLResponse` for a custom scheme, with no status and no headers, so the main document's status cannot come from `decidePolicyFor navigationResponse`. The scheme handler reports every answer instead (`onResponse`, `ShellAnswer`), and marks the frame's own document by `request.mainDocumentURL == request.url` (a subresource names the page that asked for it). The controller turns that into `ShellEvent.mainDocument`, and the navigation delegate supplies `loadStarted`, `loadFinished` and `loadFailed`. `SessionWebLoad` turns events into the phase; it has no I/O, so every phase meets every event in a test.

## The flag and the launch argument

`sessionWebView` is an `@AppStorage` key, read by `SessionsPage` and switched in Settings › Experimental. It is independent of `remote.session_view` (the hub's keeper runtime, G8 and G14): the Mac reads the view from its own loopback API, which serves the view's routes whether or not the hub's runtime is on. With the runtime off, sessions open through the compat layer (G9), as in the web app.

`--args -openSessionChat <key>` opens a session at launch. It is read once per process from the argument domain only, so it never sticks in the app's defaults. It is how the screenshots below reach a session without clicking.

## Verification

| Check | Result |
|---|---|
| `swift test` in `app/shared/SessionWebShell` | 98 tests pass. The reducer's matrix (`SessionWebPhaseTests`, every phase against 28 events, plus the table above). `local.json` parsing, the reader following an atomic rewrite, and the process check: a dead pid, root's launchd, no pid, and a port this process does not listen on are all `.stopped`, and the socket is checked on every read, so a port another process (`python3 -m http.server`) took is `.stopped` at the next read (`LocalAPITests`). The handler's hooks, the saved-at header, the shared cache key, the shut gate, the offline window after a failure, `X-SWE-Device`, a local answer waiting for the next main-queue turn, a stopped local answer dropped at once and never delivered, and queries kept private in the log (`SessionWebHooksTests`). The model end to end against a real HTTP server on 127.0.0.1 with a real `WKWebView` (`SessionWebModelTests`): live with the token; a first launch that recovers by itself with no phase change while down (every change recorded through Observation, not sampled); a slow load the retry timer does not cancel; a load that never settles retried; down then saved copy then back; a changed token; a moved port, the old controller detached, and the token never following the old address; a stale record that sends nothing to whoever holds the port; a record that stops holding shutting the live page off; no record then a record; no bundle; a page that never drew; a page whose script never answers the draw check, which becomes `broken`; `stop` dropping the host's callbacks |
| `swift test --filter SessionWebPageTests` in `app/mac` | passes, and fails on the code before the review fix (web view and model both still alive after the page closed) |
| `python3 -m unittest tests.test_remote_agent.TestLocalApi` | passes: `close` clears `url`, `port` and `pid` and keeps the token, before the socket closes, and leaves another process's record alone; a replacement whose real `start(0)` runs inside the old one's close keeps its record; four first uses of `local_token` at once agree on one token; a serving API puts a deleted record back, leaves one naming another live process, replaces one naming a dead one, and stops after `close`. The race and token tests fail with the lock removed |
| `swift build` and `script/build-app.sh debug` in `app/mac` | pass |
| `app/web-session`: `pnpm typecheck`, `pnpm test`, `pnpm build` | pass (1,254 tests); the build leaves the committed bundle unchanged. Nothing under `app/web-session` changed |
| The debug app against `swe remote serve` on a throwaway HOME (`SWE_APP_HOME`), the fake Claude agent, `remote.local_port 0` (the API landed on a random port) | the screenshots listed in the PR: switch off, switch on with a live session, the hub down while open, swe remote stopped (cleared address, and a dead `pid`), a hung swe (the hub sent `SIGSTOP`: the saved copy, then nothing cached), recovery after `SIGCONT`, no `local.json`, and the setting, in light and dark |

## Limits

1. **Feel was not judged on a person's Mac.** The screenshots are of the debug build driven by launch arguments; typing, scrolling and the attach panel were not exercised by hand.
2. **No timeline offline.** G2 proved the shell can answer a saved snapshot, but against its stub hub. The real hub marks every JSON answer `no-store` and the view takes its timeline from the stream, so with the API down a session shows the saved page and its own "Cannot load this session yet", never the messages it showed before. Showing them needs the page to keep its own copy (as the outbox does in IndexedDB), or the hub to let a snapshot be stored; the shell does not override `no-store`.
3. **503 means "not built".** On the Mac nothing sits between the app and the API. Behind `tailscale serve` (the iPhone) a stopped hub also answers 502 to 504; 502 and 504 read as unreachable, but a 503 with no saved copy would read as `notBuilt`. G18 should tell the two apart (the hub's own page carries `Cache-Control: no-store`).
4. **The bridge.** `sweNative.back()` goes back and `open(key)` opens another session; `wake()` does nothing on the Mac (the page's own retries and the model's timer cover it). The page does not call any of them yet.
5. **One web view per page.** Leaving the Sessions page releases the model, the web view and its WebContent process (`SessionWebPageTests`); opening a session again starts them again. Switching sessions from the rail keeps them.
6. **Outside `owns`.** `SessionsPage.swift` and `ExperimentalSection.swift` gained a switch each, the Mac test target a dependency, and `LocalApi.close` in `agent.py` clears the address it recorded (agreed in review). `docs/data-model.md` lists the new cache folder and defaults key; `docs/roadmap/milestones.yaml` marks G17 done with the commands that run its tests.
7. **CI.** `ios-unit-tests.yml` runs the shared package's `swift test` on pull requests that change `app/shared/SessionWebShell/**`, and `native.yml` runs it nightly. `mac-unit-tests.yml` builds the Mac app on `app/mac/**` changes only, so a change to the shared package alone does not rebuild the Mac app before merge.
8. **The socket check is Mac-only.** `LocalAPIProcess` scans sockets through libproc on macOS; on iOS (which has no `local.json`) only the liveness and owner checks compile in.
9. **A window WebKit has not painted looks blank in a capture.** Behind a hung swe (the hub stopped by `SIGSTOP`), some early window captures showed the saved-copy banner over an empty page. Every one of them was of a window that was not frontmost (grey traffic lights), and in the last run the draw check, now bounded by 6 s, answered that the view had drawn in the one launch whose capture was blank too: WebKit had built the page and not painted an occluded window. The rig of ten launches against one hung hub (five light, five dark) ended on the drawn saved page every time by the draw check, and nine of the ten captures show it; a page whose script truly never answers ends on the native "The session view didn't load" screen with Try again (`aPageWhoseScriptNeverAnswersIsCalledBroken`). A person looking at the window sees it painted.

## What G18 must know

- **Reuse `SessionWebModel` whole.** Give it a `source` that returns `.hub(origin:credential:)` for the paired hub (the iPhone's device credential, not `local.json`) or `.unavailable(...)`; add an iPhone reason such as "not paired" to `SessionWebUnavailable` if the words need it. Draw `phase`: `coversPage` says when to replace the view with a native screen, `retriesByItself` which phases the model is already retrying. `SessionWebWords` on the Mac is the pattern for the words, not shared code.
- **The first-launch blank page from G2 is answered.** With nothing cached and no hub, the phase is `unreachable` (a native screen), and the model retries every 3 s; over the tailnet a dead hub is a timeout rather than a refusal, so expect up to `cacheableTimeout` (6 s) per try before the screen shows. Consider a longer `retryInterval` on a phone.
- **The gate.** The model sets `HubSchemeHandler.reachable` so nothing reaches an origin the source no longer names. The iPhone's source decides what "no longer names" means (an unpaired or removed hub); returning `.unavailable` shuts the page off the network at once.
- **Close cleanly.** Call `stop()` when the view leaves the screen; it drops `onBridge` and `onOpenExternally`. Never capture the hosting view in those closures (Limit 5).
- **Main-document status comes from the handler** (`ShellAnswer.isMainDocument`), never from the navigation response: WebKit strips it for a custom scheme on iOS as on macOS.
- **The data store id.** Use `HubEndpoint.dataStoreID(named:)` with a name for the hub, not the origin, if the hub's address can change (a tailnet name that moves); `HubEndpoint.dataStoreID` still hashes the origin.
- **`savedCopy` and 503.** See Limit 3: behind `tailscale serve` decide what a 503 means before showing "not built".
- **The cache key for `/session/` ignores the query**, so the saved page serves every session. The hub's JSON is `no-store`, so the shell saves the page and its files only, never a session's state (Limit 2): an offline iPhone shows the page and its "Cannot load this session yet", not the last timeline.
- **The load stall.** The blank pages first seen behind a hung hub here were occluded windows WebKit had not painted (Limit 9), not a stalled page. G18's open question on the stall under load stands; the `swe.session-shell` debug log (each request, and each phase the model publishes) is the first place to look, and the bounded draw check turns a page that truly stops answering into a native screen.
- **Keyboard and safe area** are still the controller's (G2); nothing in G17 touched them. G18's open questions (the form bar, a hardware keyboard, the load stall under heavy machine load) stand.
