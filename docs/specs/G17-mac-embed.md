# G17: the session view inside the Mac app, behind a flag

Status: built, behind Settings › Experimental › New session view (UserDefaults `sessionWebView`, off by default). With the switch off the Mac app is what it was: every session opens in the native chat (`SessionChatPage`). With it on, a session opens in the web app's React session view (`app/web-session`, G10 to G21, G35) inside a `WKWebView`, loaded from this Mac's own loopback API. G23 flips the default, not this milestone. Depends on G2 (the shell), G13 (the composer) and G15 (the loopback API).

| File | What |
|---|---|
| `app/shared/SessionWebShell/Sources/SessionWebShell/SessionWebPhase.swift` | `ShellEvent`, `ShellFailure`, `SessionWebPhase` and `SessionWebLoad`: the phase the native layer shows, as a pure function of what the shell saw |
| `app/shared/SessionWebShell/Sources/SessionWebShell/SessionWebModel.swift` | `SessionWebModel` (`@Observable`): owns the controller, feeds the reducer, retries, follows a hub that moved, reloads once on a refusal, checks the view drew. `SessionWebTarget`, the host's answer to "where is the hub" |
| `app/shared/SessionWebShell/Sources/SessionWebShell/LocalAPI.swift` | `local.json`: `LocalAPI.parse`, `LocalAPI.read`, and `LocalAPIFile`, which re-parses only when the file changed |
| `app/shared/SessionWebShell/Sources/SessionWebShell/{HubSchemeHandler,RequestRewriter,ShellCache,SessionWebView,HubEndpoint}.swift` | the G2 shell, extended: `onResponse` (`ShellAnswer`, with `isMainDocument`) and `onFailure` hooks, the `X-Swe-Shell-Saved-At` header on a cached answer, one cache key for `/session/` whatever its `?key=`, `SessionWebController.onEvent` and `loadSession(key:)`, an open panel for the composer's attach button on macOS, `HubEndpoint.dataStoreID(named:)` |
| `app/mac/Sources/SWEApp/Pages/SessionWebPage.swift` | the page: the native bar, the banner, the native screens and their words (`SessionWebWords`), the web view host, `MacSessionWeb` (where `local.json`, the cache and the data store are) and `SessionWebFlag` |
| `app/mac/Package.swift` | `SWEApp` depends on the shared package by path |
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

1. `MacSessionWeb.makeModel` reads `<home>/.swe/data/remote/local.json` (the home is `AppHome`, so `SWE_APP_HOME` moves it). `url` is the address: the port is never assumed (8476, or `remote.local_port`, or any free port with `0`). Only `http://` on 127.0.0.1, localhost or [::1] with a port is accepted; a token with a space or control byte is refused, so it can never split a header.
2. The page is `swe-hub://local/session/?key=<key>`. The handler rewrites every request to the API's origin and adds the token. Nothing the page can read carries it (G2's rules: no URL, response header or cache file).
3. The credential is read per request through `LocalAPIFile`, which `stat`s the file and parses it again only when its time, size or inode changed. A token that changed in the file is used by the next request with no reload.
4. The page's web data (IndexedDB outbox, drafts) is in a persistent `WKWebsiteDataStore` whose id comes from a fixed name with the home in it (`HubEndpoint.dataStoreID(named: "mac-local:<home>")`), not from the port: an API that moved port keeps it, and a scratch home (`SWE_APP_HOME`) never shares the real one's waiting messages.
5. The shell's offline copies are in `<home>/.swe/cache/session-web/local/` (`DiskShellCache`: 8 MiB per answer, 64 MiB on disk).

The local API serves `/session/`, `/tokens.css` and the hub's `/v1/sessions` routes, `/v1/status`, `/v1/events`, `/v1/machines`, `/v1/folders`, `/v1/inbox` and `/v1/launches/*`, and checks that `Host` is loopback and `Origin` (when sent) equals `http://<Host>`. The handler's `Origin` is the API's own, so the check passes.

## The states

Every state but `ready` has native words. A spinner, not a blank page, covers the view until the page has loaded.

| Phase | When | What shows | Leaves by itself |
|---|---|---|---|
| `loading` | a load started | a spinner and "Opening the session…" | yes, when the page answers |
| `ready` | the page came from the API and drew | the view | |
| `savedCopy(savedAt)` | the API could not be reached, so the page came from the shell's copy | the view, under "This Mac's session service isn't answering. Showing the copy saved <time>; it goes live when the service is back." and Try again | yes: the first answer from the API lifts the banner |
| `reconnecting` | the page was live, then a request found the API gone | the view, with no native banner: the page's own header and banner already say "The hub is not answering" and when it retries (a native line said the same thing twice) | yes, the same way |
| `unreachable` | the API could not be reached and no copy was saved (a first launch, a cleared cache) | "Can't reach this Mac's session service", its address, Try again, Use the old chat | yes: the model retries every 3 s, without a spinner |
| `unavailable(.notStarted)` | no `local.json`: neither `swe remote serve` nor `swe remote agent` has run as this account | "This Mac's session service hasn't started", and how to start it | yes, once the file appears |
| `unavailable(.notBound)` | `local.json` has a token and no `url`: the API could not bind its port | "…couldn't open its port", and `remote.local_port` | yes, once the file names an address |
| `unavailable(.unreadable)` | the file is not what swe writes | "SWE can't read where the session service is" | yes, once the file is good |
| `refused` | the API answered 401 or 403, for the page or for a request the page made (including its first, while it loads) | "The session service refused SWE" | yes, when the token in the file changes |
| `notBuilt` | the API answered 503 for the page: this swe has no bundle | "This copy of swe has no new session view", Use the old chat | no |
| `broken(words)` | the page answered another error, or loaded and drew no `.swe-sv` within 6 s (G14's check) | "The session view didn't load" and the words | no |

The three cases the milestone names:

- **The hub is down.** With a page shown before, the view stays (`reconnecting`): the page's own banner says the hub is not answering and its supervisor retries. Opened while it is down, the page comes from the shell's copy (`savedCopy`, with the time it was saved), and the cache key for `/session/` ignores `?key=`, so any session gets the saved page. The timeline does not come back offline: the view reads it from the stream, and the hub sends every JSON answer with `Cache-Control: no-store`, which the shell honours, so no session's state is ever saved. The page says so in its own words ("Cannot load this session yet. The hub is not answering. Trying again. Messages you send wait on this device.") and its composer still queues into the outbox (IndexedDB, kept in the fixed data store).
- **The token changes.** The next request reads the new one. If a request is refused anyway (a 401 or 403 from the API), the model reloads once, silently. A second refusal with the same token shows `refused`, and the model reloads again as soon as the file's token is different. Only Open and Try again reset that count: the page's files load without a credential, so a page that drew proves nothing about the token, and resetting there would reload forever.
- **A first launch with nothing cached.** `unreachable`, with the address it tried, and a quiet retry every 3 s, so the page comes up by itself once swe starts. With no `local.json` at all it is `unavailable(.notStarted)` instead.

A hub that moved port (the file's `url` changed while a page was up) is noticed on the next failed request and on the retry tick; the model makes a new controller for the new origin and loads the page there. The old controller's handler stops sending the token to the old address at once: a credential is only given while the file still names the origin it is for.

## How the native layer knows

WebKit hands its navigation delegate a plain `URLResponse` for a custom scheme, with no status and no headers, so the main document's status cannot come from `decidePolicyFor navigationResponse`. The scheme handler reports every answer instead (`onResponse`, `ShellAnswer`), and marks the frame's own document by `request.mainDocumentURL == request.url` (a subresource names the page that asked for it). The controller turns that into `ShellEvent.mainDocument`, and the navigation delegate supplies `loadStarted`, `loadFinished` and `loadFailed`. `SessionWebLoad` turns events into the phase; it has no I/O, so every phase meets every event in a test.

## The flag and the launch argument

`sessionWebView` is an `@AppStorage` key, read by `SessionsPage` and switched in Settings › Experimental. It is independent of `remote.session_view` (the hub's keeper runtime, G8 and G14): the Mac reads the view from its own loopback API, which serves the view's routes whether or not the hub's runtime is on. With the runtime off, sessions open through the compat layer (G9), as in the web app.

`--args -openSessionChat <key>` opens a session at launch. It is read once per process from the argument domain only, so it never sticks in the app's defaults. It is how the screenshots below reach a session without clicking.

## Verification

| Check | Result |
|---|---|
| `swift test` in `app/shared/SessionWebShell` (`swift test --filter SessionWeb` runs the same suites) | 83 tests pass: the reducer's matrix (`SessionWebPhaseTests`, every phase against 28 events, plus the table above), `local.json` parsing and the reader following an atomic rewrite (`LocalAPITests`), the handler's hooks, the saved-at header and the shared cache key (`SessionWebHooksTests`), and the model end to end against a real HTTP server on 127.0.0.1 with a real `WKWebView` (`SessionWebModelTests`: live with the token, a first launch that recovers by itself with no spinner flashing, a slow load the retry timer does not cancel, down then saved copy then back, a changed token, a moved port, no record then a record, no bundle, a page that never drew) |
| `swift build` and `script/build-app.sh debug` in `app/mac` | pass |
| `app/web-session`: `pnpm typecheck`, `pnpm test`, `pnpm build` | pass (1,254 tests); the build leaves the committed bundle unchanged. Nothing under `app/web-session` changed |
| The debug app against `swe remote serve` on a throwaway HOME (`SWE_APP_HOME`), the fake Claude agent, `remote.local_port 0` (the API landed on a random port) | the screenshots listed in the PR: switch off, switch on with a live session, the hub down (reconnecting, then the saved copy), a first launch with nothing cached, and no `local.json`, in light and dark |

## Limits

1. **Feel was not judged on a person's Mac.** The screenshots are of the debug build driven by launch arguments; typing, scrolling and the attach panel were not exercised by hand.
2. **No timeline offline.** G2 proved the shell can answer a saved snapshot, but against its stub hub. The real hub marks every JSON answer `no-store` and the view takes its timeline from the stream, so with the API down a session shows the saved page and its own "Cannot load this session yet", never the messages it showed before. Showing them needs the page to keep its own copy (as the outbox does in IndexedDB), or the hub to let a snapshot be stored; the shell does not override `no-store`.
3. **503 means "not built".** On the Mac nothing sits between the app and the API. Behind `tailscale serve` (the iPhone) a stopped hub also answers 502 to 504; 502 and 504 read as unreachable, but a 503 with no saved copy would read as `notBuilt`. G18 should tell the two apart (the hub's own page carries `Cache-Control: no-store`).
4. **The bridge.** `sweNative.back()` goes back and `open(key)` opens another session; `wake()` does nothing on the Mac (the page's own retries and the model's timer cover it). The page does not call any of them yet.
5. **One web view per page.** Leaving the Sessions page drops the web view; opening a session again starts its WebContent process again. Switching sessions from the rail keeps it.
6. **Outside `owns`.** `SessionsPage.swift` and `ExperimentalSection.swift` gained a switch each; nothing else in them changed.
7. **CI.** `ios-unit-tests.yml` runs the shared package's `swift test` on pull requests that change `app/shared/SessionWebShell/**`, and `native.yml` runs it nightly. `mac-unit-tests.yml` builds the Mac app on `app/mac/**` changes only, so a change to the shared package alone does not rebuild the Mac app before merge.

## What G18 must know

- **Reuse `SessionWebModel` whole.** Give it a `source` that returns `.hub(origin:credential:)` for the paired hub (the iPhone's device credential, not `local.json`) or `.unavailable(...)`; add an iPhone reason such as "not paired" to `SessionWebUnavailable` if the words need it. Draw `phase`: `coversPage` says when to replace the view with a native screen, `retriesByItself` which phases the model is already retrying. `SessionWebWords` on the Mac is the pattern for the words, not shared code.
- **The first-launch blank page from G2 is answered.** With nothing cached and no hub, the phase is `unreachable` (a native screen), and the model retries every 3 s; over the tailnet a dead hub is a timeout rather than a refusal, so expect up to `cacheableTimeout` (6 s) per try before the screen shows. Consider a longer `retryInterval` on a phone.
- **Main-document status comes from the handler** (`ShellAnswer.isMainDocument`), never from the navigation response: WebKit strips it for a custom scheme on iOS as on macOS.
- **The data store id.** Use `HubEndpoint.dataStoreID(named:)` with a name for the hub, not the origin, if the hub's address can change (a tailnet name that moves); `HubEndpoint.dataStoreID` still hashes the origin.
- **`savedCopy` and 503.** See Limit 3: behind `tailscale serve` decide what a 503 means before showing "not built".
- **The cache key for `/session/` ignores the query**, so the saved page serves every session. The hub's JSON is `no-store`, so the shell saves the page and its files only, never a session's state (Limit 2): an offline iPhone shows the page and its "Cannot load this session yet", not the last timeline.
- **Keyboard and safe area** are still the controller's (G2); nothing in G17 touched them. G18's open questions (the form bar, a hardware keyboard, the load stall under heavy machine load) stand.
