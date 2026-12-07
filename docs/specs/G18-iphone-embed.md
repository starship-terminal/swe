# G18: the session view inside the iPhone app, behind a flag

Status: built, behind the Sessions menu's Experimental › New session view (UserDefaults `sessionWebView`, off by default). With the switch off the iPhone app is what it was: every session opens in the classic chat (`ChatView`). With it on, a session opens in the web app's React session view (`app/web-session`, G10 to G21, G35) inside a `WKWebView`, loaded from the paired hub through `SessionWebShell`. G23 flips the default, not this milestone. Depends on G17 (the shared model and phases), which depends on G2 (the shell).

Kai answered G18's four questions on 2026-12-07 (recorded in [milestones.yaml](../roadmap/milestones.yaml)): start now with the flag off; remove WebKit's form bar with the runtime workaround, guarded, with the bar kept as the fallback; lay out a hardware keyboard so nothing covers the composer; and give a first launch with nothing cached a native "Can't reach the hub" screen. Kai's own check on a real iPhone gates G23, not G18 ([Limits](#limits)).

| File | What |
|---|---|
| `app/ios/Sources/SWERemote/Views/SessionWebView.swift` | the screen: `SessionRoute` (the flag's choice), `SessionWebScreen` (the native bar, the banner, the native screens, the web view host), `PhoneSessionWeb` (where the page loads from, the cache, the data store, clearing them), `PhoneSessionWebWords`, `SessionWebFlag`, and the check hooks `SessionWebProbe` and `SessionWebLaunch` |
| `app/ios/project.yml` | the app links the shared package by path; a scene manifest |
| `app/shared/SessionWebShell/Sources/SessionWebShell/FormBar.swift` | `FormBar`, `FormBarPlan` (the pure choice) and `FormBarRemover` (the guarded swap) |
| `app/shared/SessionWebShell/Sources/SessionWebShell/SessionWebView.swift` | the controller removes the bar (or keeps it when asked), watches focus from its own content world, lays out a hardware keyboard (`KeyboardInset.reserved`), and passes the safe area as `--safe-top`/`--safe-bottom` too |
| `app/shared/SessionWebShell/Sources/SessionWebShell/SessionWebModel.swift` | `keepsFormBar`, handed to each controller it makes |
| `app/ios/Sources/SWERemote/SWERemoteApp.swift`, `Views/SessionsView.swift`, `Hub/AppModel.swift` | outside `owns`, one wiring change each: the route, the switch in the hub menu, and clearing a hub's page data when it is unpaired |
| `app/ios/Tests/SWERemoteTests/SessionWebTests.swift`, `app/ios/Tests/SWERemoteUITests/SessionWebUITests.swift` | the unit and UI tests |
| `app/ios/script/session_web_check.py` | the live check: a real hub on a throwaway HOME, a session from the fake Claude agent, the UI tests and screenshots |

## What a person sees

| Switch | Open a session | Over the view |
|---|---|---|
| off | the classic chat, as before | nothing new |
| on | the new view, full height, the tab bar hidden | a slim bar: back, "New session view", and a menu with Classic chat and Copy session id |

The switch is a toggle in the hub menu (the chip at the top right of Sessions), in an Experimental section above Unpair. The iPhone app has no settings page; the hub menu already holds the per-hub actions. A mirrored copy (`mirrored`, a session swe restored from its transcript mirror) always opens in the classic chat, as on the Mac and the web. "Classic chat" shows the classic chat for that open and releases the page (`SessionWebModel.release`: its controller, web view, WebContent process and streams go); going back and opening the session again shows the new view.

The screen keeps the phone's read tracking as the classic chat does: once the page is `ready` it calls `AppModel.chatOpened`, each change of the session's activity while it is up calls `chatGotMessage`, and leaving (or switching to the classic chat) calls `chatClosed`, so the row's unread dot goes and the hub hears the read. A page that never showed the session marks nothing read.

Coming back to the screen after something covered it (WebKit's camera for an attachment) resumes the page that is up (`SessionWebModel.resume`) rather than reloading it. The model is made on first use, not on every redraw of the list behind it, and the screen is keyed by the hub, so another hub gets a new one.

The page's own header names the session and its connection under the native bar, so the bar carries no title. The page lays itself out from `--safe-bottom` (the home indicator) and `--keyboard-inset` (the keys), so the web view runs to the bottom edge and SwiftUI never resizes it for the keyboard.

## How the page loads

The same path as the Mac's (see [G17](G17-mac-embed.md#how-the-page-loads)), with the paired hub in place of `local.json`:

1. `PhoneSessionWeb.target` reads the hub from `AppModel` on every request, so a re-pair (a new credential) or an unpair reaches the page at once. The origin is the paired address's scheme, host and port; a path on it is dropped, as `HubClient` drops it. The credential is the device credential the app already sends.
2. The page is `swe-hub://hub/session/?key=<key>`. The handler rewrites every request to the hub's origin and adds `Authorization: Bearer <credential>`, `X-Swe-Pair: 1` and the hub's own `Origin`. Nothing the page can read carries the credential (G2's rules).
3. The page's web data (the outbox and drafts in IndexedDB) is in a persistent `WKWebsiteDataStore` per hub: `HubEndpoint.dataStoreID(named: "ios-hub:<hub id>")`, where the hub id is its paired address. The shell's offline copies are in `Caches/session-web/<that id>/` (`DiskShellCache`: 8 MiB per answer, 64 MiB on disk).
4. Unpairing a hub from the hub menu clears both: the cache folder is deleted on the caches' shared writer queue (`DiskShellCache.erase`), after any answer still being saved, so a write in flight cannot bring it back; and the store's data is cleared with `removeData(ofTypes:modifiedSince:)`, only if the page ever made that store. Never `WKWebsiteDataStore.remove(forIdentifier:)`, which crashed inside WebKit as the first WebKit call in a process (G2's finding). A hub that refuses this phone (which also unpairs it) keeps both, so a re-pair gets the page's unsent messages back.
5. `SessionWebModel` retries every 5 s (`PhoneSessionWeb.retryInterval`; the Mac's is 3 s). Over the tailnet a gone hub is a timeout, up to the handler's 6 s per try, not an instant refusal.

## The states

The phases are G17's (`SessionWebPhase`), with the iPhone's words (`PhoneSessionWebWords`). Every native screen has Try again and an "Open the classic chat" link (G23 removes the link with the classic chat).

| Phase | What shows |
|---|---|
| `loading` | "Opening the session…" with a spinner, over the view |
| `ready` | the view |
| `savedCopy` | the view, under "Showing the copy of this view saved <time>: the hub didn't send a live one. It goes live when the hub answers." and Try again |
| `reconnecting` | the view, with the page's own "The hub is not answering" banner |
| `unreachable` | "Can't reach the hub" / "Check that Tailscale is on, then try again." (`HubError.detail(underUnreachableTitle: HubError.networkMessage)`, the words of the app's other offline cards), "Trying again every few seconds." |
| `unavailable(.notStarted)` and the other "no record" reasons | "This phone isn't paired with the hub any more": the hub was unpaired while the screen was open |
| `unavailable(.unreadable)` | "The hub's address isn't one the session view can use" |
| `refused` | "The hub refused this phone" |
| `notBuilt` | "This hub has no new session view" |
| `broken(words)` | "The session view didn't load" and the words |

**A first launch with nothing cached** is `unreachable`: the handler fails the page's load, nothing is saved to answer it with, and the native screen covers the empty view. The model's timer tries again every 5 s without a spinner, so the page comes up by itself once the hub answers. `testAFirstLaunchWithNothingCachedShowsTheNativeErrorScreen` checks the words, that the screen is still there after more than two retries, and that the link opens the classic chat.

**A 503.** G17 asked G18 to tell a hub without the bundle from a stopped hub behind `tailscale serve`. A 503 for the page reads as `notBuilt`, unchanged. The hub's own 503 for a missing bundle is the only 503 it sends for `/session/`; `tailscale serve` is a Go reverse proxy, whose default for a backend it can't reach is 502, which the shell already reads as unreachable (and answers from the saved copy when there is one). guessing: Tailscale keeps Go's default there; a proxy that answered 503 would show "This hub has no new session view" with Try again and the classic chat link, never a blank page.

## The keyboard

### WebKit's form bar

`FormBarRemover.apply` takes the up, down and Done row away when the controller is made. WebKit has no switch for it, so the shell finds the content view (the first subview of the scroll view whose class name starts with `WKContent`), checks that its class overrides `inputAccessoryView` (every view answers the selector, since `UIResponder` declares it; the bar comes from WebKit's own override), makes a subclass of its class named `SWEShellNoFormBar_<class>` whose `inputAccessoryView` returns nil, and sets the view's class to it. The subclass is made once per process and shared by every web view; applying it twice changes nothing.

Every step is guarded, and `FormBarPlan.decide` is the pure choice, tested for each way out:

| What the runtime offered | `FormBar` |
|---|---|
| a `WKContent…` view that answers `inputAccessoryView`, and the subclass was made | `removed` |
| the host asked to keep it (`-sessionWebKeepFormBar YES`, to check the fallback) | `kept(.asked)` |
| no content view, or one WebKit renamed | `kept(.noContentView)` |
| the view's class does not override `inputAccessoryView` (WebKit draws the bar some other way) | `kept(.noAccessoryView)` |
| the runtime would not make or register the subclass | `kept(.noSubclass)` |
| the Mac | `kept(.notTouch)` (no bar there) |

With the bar kept, the keyboard frame iOS reports includes the bar, so `--keyboard-inset` already counts it on the keys, as in G2.

### A hardware keyboard

With a hardware keyboard iOS sends no keyboard frame (G2's finding on the simulator), so the controller watches focus itself. A script in the shell's own content world (`WKContentWorld.defaultClient`, which the page's scripts cannot see or call into) posts when a text field, text area or editable element takes or loses focus. When a field takes focus and no keyboard frame covering the view arrives within 0.6 s (`hardwareKeyboardGrace`), the controller calls it a hardware keyboard and sets `--keyboard-inset` to `KeyboardInset.reserved`:

- the bar removed: 0, so the composer keeps its place over the bottom safe area (`--safe-bottom`) and nothing covers it;
- the bar kept: the bar's own height (measured from the content view's accessory view, 44 pt if WebKit has not made it yet) plus the bottom safe area it docks over.

Focus leaving gives the space back. Keys that go away while the field keeps focus (a keyboard was connected mid-edit) follow the keys down to the reserved inset at once. A new load or a WebContent process that died ends the editing state too (the field went with no focusout), and the script posts a loss of focus on `pagehide`. It counts only trusted events, so a page script cannot move the layout with a synthetic `focusin`.

### The safe area

The session view's composer pads its bottom by `max(var(--safe-bottom), var(--keyboard-inset))`, and `tokens.css` defines `--safe-bottom` from `env(safe-area-inset-bottom)`. G2 found that `env()` can read 0 at first paint, so the shell set its own copy, but under the names `--safe-area-top` and `--safe-area-bottom`, which the session view never reads. The shell now sets `--safe-top` and `--safe-bottom` as well (inline on `<html>`, which wins over `tokens.css`), so the composer clears the home indicator from the first paint.

## The flag and the launch arguments

`sessionWebView` is an `@AppStorage` key, read by `SessionRoute` and switched in the hub menu; like any user default it can be set at launch with `-sessionWebView YES`. It is independent of the hub's `remote.session_view` (the keeper runtime): with the runtime off, sessions open through the compat layer (G9), as on the web and the Mac.

For checks and screenshots, in any build:

- `-sessionWebKeepFormBar YES` keeps the form bar (the fallback layout).

Debug builds only:

- `-sessionWebReset YES` clears the hub's saved page and web data before the first load, once per process: a first launch with nothing cached.
- `-sessionWebStateFile <path>` writes the screen's state as JSON every 250 ms: route (web or classic), phase, the words shown, `keyboardInset`, `hardwareKeyboard`, `formBar`, `safeBottom`, how many times the shell put the outer scroll view back, and the page's own measure of its layout (`page`: viewport and document width, zoom, the inset it applied, the composer's top and bottom).

- `-uiTestHubURL <url> -uiTestCredential <credential>` puts a hub in memory (`AppModel(hub:)`, a `MemoryHubStore`): no pairing, no Keychain, no widget writes.
- `-uiTestOpenSession <key>` opens that session at launch.
- `-sessionWebOrigin <url>` loads from another origin while keeping the hub's saved copies and data store: the offline relaunch points it at a closed port.

## G2's findings, acted on

| Finding | Here |
|---|---|
| UI tests that polled the accessibility tree stalled the page | `SessionWebUITests` reads the state file `-sessionWebStateFile` writes and queries the tree only once a phase has settled |
| An iOS 27 app with no scene manifest is stopped at launch | `UIApplicationSceneManifest` (one scene) in `project.yml` |
| `remove(forIdentifier:)` crashed inside WebKit | `PhoneSessionWeb.forget` clears with `removeData` |
| `env(safe-area-inset-bottom)` read 0 at first paint | the shell's own value now under the names the page reads (above) |
| The form bar, and a hardware keyboard with only the bar | removed, with the guarded fallback (above) |
| A first launch with nothing cached stayed blank | the native `unreachable` screen (above) |

## Verification

All on this Mac (load around 3 to 12 on 12 cores), Xcode 27, a fresh "iPhone 18 Pro" simulator on iOS 27.0 made for this work (the 27.1 runtime offers no iPhone 18 Pro here), so no other session's simulator or pairing was touched.

| Check | Result |
|---|---|
| `swift test` in `app/shared/SessionWebShell` | 108 tests pass: the 99 before, plus `FormBarTests` (every way the plan keeps or removes the bar, the hardware keyboard's reserved inset, the focus and zoom scripts), the new safe-area names, and `ReleaseAndEraseTests` (`release` drops the controller and shuts its gate, `resume` opens when nothing is up, `erase` runs after the writes already queued) |
| `SessionWebTests` (iOS unit, in `SWERemoteTests`) | 14 pass (unpairing also drops the record of the hub's store): the flag is off by default; the origin, the credential, and no target for no hub or a bad address; one store and cache per hub; Kai's words for a first launch; words for every covering phase and none for the rest; only the saved copy has a banner; unpairing clears the cache; **the swap on a real `WKWebView` on iOS 27**: removed, idempotent, one shared subclass; keeping it leaves the view alone; the fallback choice and its reserved height; a controller removes it unless the host keeps it; a hardware keyboard gets the reserved layout (0 with the bar gone, the bar's height with it kept) and focus leaving gives it back |
| the whole iOS scheme (`xcodebuild test -scheme SWERemote`), with the live hub passed in | pass: 549 unit tests (4 skipped, as on main), the 5 `SessionWebUITests`, and `LaunchSheetsUITests` skipped (they need a paired hub). The first full run caught a crash, fixed: `WKWebsiteDataStore.allDataStoreIdentifiers` as the first WebKit call in the process crashed inside WebKit (`WebsiteDataStore::fetchAllDataStoreIdentifiers`, `RunLoop::dispatch`), as `remove(forIdentifier:)` did in G2, so the app records the hubs whose page made a store (`PhoneSessionWeb.storesKey`) instead of asking WebKit |
| `SessionWebUITests` with no hub (`127.0.0.1:9`) | pass: the flag off opens the classic chat (state file `route: classic`, no web view); a first launch with nothing cached shows "Can't reach the hub" / "Check that Tailscale is on, then try again." with Try again, is still that screen after more than two 5 s retries, and "Open the classic chat" opens the classic chat |
| `SessionWebUITests` against a real hub (`app/ios/script/session_web_check.py`: `swe remote serve` from this checkout on a throwaway HOME, the keeper runtime on, the fake Claude agent, a credential from the hub's own `/v1/pair`, one session with two turns) | pass, in light and dark, on the on-screen keyboard and in hardware-keyboard mode (switched with CoreSimulator's `setHardwareKeyboardEnabled`): the composer ends above the keys by the page's own numbers (`textarea` bottom 415 px, viewport 724 px, inset 294 px), no form bar (no Done button on screen; the same check finds it when the bar is kept), zoom 1 and the page as wide as the screen (402 px); with the bar kept (`-sessionWebKeepFormBar YES`) the bar sits between the composer and the keys and is counted; in hardware-keyboard mode with the bar gone the inset is 0 and the composer keeps its place over the 34 pt safe area; with the bar kept it sits above the docked bar; an offline relaunch (`-sessionWebOrigin` at a closed port) shows the saved page under the native banner |
| switching to a hardware keyboard mid-edit (the composer focused, keys up, then the simulator's hardware keyboard turned on) | the keys go, the field keeps focus, `hardwareKeyboard` turns true after the grace and the inset drops to 0: the composer returns to the bottom with its caret |
| `swift build` in `app/mac` | pass: the Mac app builds against the changed package |

The UI tests never poll the accessibility tree while a page loads: they read `-sessionWebStateFile` (every 250 ms the app writes the route, the phase, the words, the shell's keyboard numbers and the page's own measure of its layout) and query the tree once a phase has settled. Two layout faults first showed up in those numbers and are fixed in the shell: WebKit zoomed the page to 1.14 when the composer took focus (the composer's text is under 16 px), which cut the page's right edge off and put the composer under the keys; and the shell's safe-area values went under names the page never reads.

### Screenshots

Each in light and dark (`-light.png`, `-dark.png`), in the shared notes folder `~/Library/Application Support/Claude/side-session-notes/local_fc89cf47-8699-4aaa-896d-9a2a461306af/G18-screens/`:

| File | State |
|---|---|
| `flag-off-classic-chat` | the flag off: the classic chat, unchanged |
| `hub-menu-switch-light` | the switch in the hub menu's Experimental section (light only) |
| `first-launch-error` | a first launch with nothing cached and no hub |
| `keyboard-up` | the flag on, the on-screen keyboard up, no form bar |
| `hardware-keyboard` | hardware-keyboard mode, the composer focused at the bottom |
| `form-bar-kept-keyboard-up`, `form-bar-kept-hardware-keyboard` | the fallback: the bar kept and counted |
| `offline-relaunch-saved-copy` | an offline relaunch from the saved copy, under the native banner |

Once, in a dark run against a hub that had been up for seven minutes, `keyboard-up` showed the page's own "Offline" header with the shell's phase `ready`; two later runs (one in each look) showed it live, and it did not come back.

## Limits

1. **Not yet on a real iPhone.** Everything above ran on the simulator against loopback. Kai's own check on a device (the load stall under load, a one-frame jump when the composer takes focus, scroll and keyboard feel) gates G23, as decided on 2026-12-07. The flagged debug build (with the flag off) was installed on Kai's paired iPhone 13 with `SWE_DEVELOPMENT_TEAM=MAK855QGSV app/ios/build_ios.sh`; nothing was run on it. To check: open the hub menu (the chip at the top right of Sessions), switch on Experimental › New session view, open a session.
2. **The form bar workaround is undocumented.** It swaps the class of WebKit's private content view. Apple can rename the view or stop asking it for `inputAccessoryView`; the guard then keeps the bar and the layout counts it (`FormBarKept`), so the composer is never covered, but the bar comes back until the shell learns the new shape. `SessionWebTests.testTheFormBarIsRemovedOnThisIOS` fails on the iOS where that happens.
3. **The hardware keyboard is inferred.** iOS sends no keyboard frame for one, so a focused field with no frame for 0.6 s counts as one. On a slow device the keys could arrive later than that: the composer then sits at the bottom for a moment and moves up when the frame comes. Detected on the simulator's hardware-keyboard switch only; a Bluetooth or Smart Keyboard on a device is part of Kai's check.
4. **Pinch zoom is off.** `maximum-scale=1` stops WebKit's zoom on focus and pinch zoom with it, as the shell already kept the zoom at 1 (G2). Text size follows Dynamic Type through the page, not zoom.
5. **No timeline offline**, as on the Mac (G17 Limit 2): the saved copy is the page and its files, never a session's messages, so an offline relaunch shows the page's skeleton and "Not connected to the hub yet".
6. **503** is still read as "no new session view", on the reasoning above; not checked behind a real `tailscale serve`.
7. **The page's `open(key)`** is not wired on the iPhone (the page does not call it yet, G17 Limit 4); `back()` closes the screen.
8. **The flag is per phone,** in the app's own defaults, not per hub; the classic chat link stays until G23.
9. **Outside `owns`.** The shared package (`FormBar.swift`, the controller's keyboard and focus handling, the safe-area names, the zoom cap, `SessionWebModel.keepsFormBar`), one line each in `SWERemoteApp.swift` (the route, and the debug launch hub), `SessionsView.swift` (the switch) and `AppModel.swift` (clearing a hub's data on unpair), the tests, `app/ios/script/session_web_check.py`, and `docs/roadmap/milestones.yaml` (Kai's answers for G18 and G23, G18 done).
10. **CI** runs the shared package's tests and the iPhone unit tests (`ios-unit-tests.yml`); the UI tests need a simulator and, for the live half, a hub, so they run by hand.
