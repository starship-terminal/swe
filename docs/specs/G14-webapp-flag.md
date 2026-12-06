# G14: the web app shows the new view behind a flag

Status: built, behind `remote.session_view` (off by default). With the
setting off the web app is byte for byte what it was: every chat opens in
`pages/chat.js`. With it on, opening a session in the web app shows the
React session view ([G10](G10-session-view-toolchain.md), G11 to G13, G34)
in place of the old chat, with a visible way back. The default is G23's
to flip, not this milestone's.

| File | What |
|---|---|
| `src/swe/webapp/static/pages/session-frame.js` | the page logic: read the setting, choose a view, open the frame, fall back, carry text between the two |
| `src/swe/webapp/static/pages/session-frame.css` | the bar over the frame and the old chat's link and note |
| `src/swe/webapp/static/sessions.js` | `openChatRoute`: every `#/sessions?chat=<key>` goes through it |
| `src/swe/webapp/static/pages/chat.js` | the old chat's link to the view, and what the old chat does with the typed text |
| `src/swe/remote/hub.py` | `GET /v1/status` gains `session_view` |
| `tests/test_webapp_session_frame.py` | the choice, the fallbacks, drafts, the dispatch and the hub side |

Nothing under `app/web-session/` changed, and `static.py` needed nothing:
G10 already serves `/session/` and `session_file` already knows the names.

## What a person sees

| Setting | Open a session | The old chat | The new view |
|---|---|---|---|
| off | the old chat, as before | no link, no note | not offered |
| on | the new view | a "New session view" button in its bar | a bar with back and "Old chat" over it |

The web app's own header and sidebar are untouched in both: only `#panel`
is painted, and the sidebar keeps Sessions selected (the route is still
`sessions`).

## The routes

There is one route, the one every link in the web app and every
notification already uses:

```
#/sessions?chat=<session key>[&view=old|new]
```

`view` is optional. It is how a link picks a view; the setting decides when
there is none.

| Address | With the setting on | With it off |
|---|---|---|
| `#/sessions?chat=K` | the new view (or a fallback below) | the old chat |
| `#/sessions?chat=K&view=old` | the old chat | the old chat |
| `#/sessions?chat=K&view=new` | the new view (or a fallback below) | the old chat: `view=new` never turns anything on |

The "Old chat" link in the bar over the view is `&view=old`; the button in
the old chat's bar is `&view=new`. The address is the state: a reload,
the back button and a shared link all land where the address says. The
choice is per link, not remembered: with the setting on, the next session
opened from the list opens in the new view again.

Opening the view is `/session/?key=<key>` in a frame, so the same page is
also reachable alone at that address, as G10 left it.

## The setting: how it reaches the page, and how fast

`remote.session_view` lives in `config.json` and the hub reads it once, when
it starts ([G8](G8-hub-on-keepers.md)): it decides whether the hub runs
sessions through keepers. The page cannot read `config.json`, so the hub
says what it read in `GET /v1/status`:

```json
{"ok": true, "v": 1, "protocols": [1, 2], "features": [...], "boot_id": "...", "session_view": true}
```

`session_view` is `runtime.enabled and runtime.active`: the setting was on
and the runtime's store opened. It is `false` with the setting off, and
with the setting on when the store could not open. It is not `features`'s
`session_runtime`, which a hub with the setting off also lists while it
still serves a keeper that was running (G8). A hub from before this change
leaves the field out. `/v1/status` is public and already read by the
view's own client, and a boolean names nothing about the machine.

The page reads the answer when a chat opens and keeps it for 30 seconds
(`FLAG_TTL_MS`), sharing one request between callers in flight. The request
is cut after 3 seconds (`STATUS_MS`): a hub that stalls is a hub that did
not answer. Every outcome is kept for the 30 seconds, a failed read as off,
so a failing hub costs one wait, not one per chat. The page reads the
setting as on only from a hub that answers 200 with `session_view: true` and
lists protocol 2. Who waits:

| The answer the page holds | A chat opens |
|---|---|
| none yet (the first chat of a page load) | waits for the read: normally one request to the hub, at most 3 seconds |
| off, fresh or stale | at once, as the old chat; a stale answer is asked for again in the background |
| on, fresh | at once, as the view |
| on, stale | waits for the read, at most 3 seconds |

So with the setting off only the first chat of a page load can wait, and
every later one opens as fast as it did before G14. When it changes:

| Event | When the web app notices |
|---|---|
| `swe config set remote.session_view true`, hub not restarted | never: the hub is still running without keepers, and the status still says off. The setting needs a restart, as before |
| the hub restarts with the setting turned on | a chat opened 30 seconds or more after the last read is still the old chat (the stale off is used, and read again behind it); the next one is the view. A reload at once |
| the hub restarts with the setting turned off | the first chat opened 30 seconds or more after the last read waits for the read, then is the old chat |
| a chat is open when the hub restarts | nothing moves: an open view or chat is never switched under the person |
| the status request fails or takes over 3 seconds | off for 30 seconds (the old chat); the first chat after that opens as the old chat and asks again behind it |

This is the one change to the hub (the `Status` schema in
`session_v2.json` lists the field as optional, and the generated type in
`app/web-session` follows it; the bundle's files are unchanged), and it adds
one request per 30 seconds at most.

## The view runs in a frame

The view runs in an `<iframe>` on `/session/?key=<key>` under the web app's
bar, not mounted into the web app's page.
G10 asked that clashes between Tailwind's utility class names and the web
app be checked. They exist: `session-view.css` defines `grid`, `hidden`,
`inline`, `table` and `underline`, which the web app's own sheets and
markup also use, and the web app's unlayered `styles.css` outranks the
view's layered utilities in the other direction. A frame removes both
directions at once. The frame is same origin, so it shares what the view
needs from the web app: the device credential in `localStorage`, the
appearance (`swe.appearance`, followed through a `storage` event), the
drafts, and IndexedDB for the outbox. `frame-ancestors 'self'` on every
`/session/` response is what allows it.

The view saves its draft on `pagehide`, and its stream ends when the frame
is removed, so leaving a chat leaves no connection behind.

## Choosing the view

`sessions.js` `openChatRoute(chat, key)` runs for every chat route.
`SessionFrame.choose(key, row)` answers, in this order:

| # | Condition | Opens |
|---|---|---|
| 1 | no frame script (it failed to load) | the old chat, as before G14 |
| 2 | the setting is off, an older hub, or the status could not be read | the old chat, no note |
| 3 | `view=old` | the old chat, no note |
| 4 | the view failed to load earlier in this page load | the old chat, with a note |
| 5 | a deep link, so no list row: `GET /v1/sessions?key=` says 401 | the pair card (`renderGate`) |
| 6 | the hub does not list the session (404) | the old chat, which says so in its own words |
| 7 | the row is a mirrored copy (`mirrored`) | the old chat, no note: it words that calmly and the view has no wording for it |
| 8 | anything else, including a row read the hub did not answer or took over 3 seconds (`STATUS_MS`, as for the status read) | the new view, which retries by itself |

Row 8 includes the sessions the view cannot drive: a session whose row says
`control: read_only` gets the view's own read-only bar with the reason in
place of the composer ([G13](G13-composer.md), `ReadOnlyBar`; G21 adds
"Continue in SWE" to it). A legacy session (a terminal's, tmux, no keeper)
opens in the view too: the view reads it through the compat layer
([G9](G9-sync-v2.md)) and sends through the legacy route.

A choice that is still waiting when the person moves on (`sessionsPage.gen`
changed) opens nothing.

## Fallbacks

Nothing lands on a blank page. Each row was run against a real hub in
Chrome ("Verification"); the first five are tests too.

| What goes wrong | How the page knows | What opens | Test |
|---|---|---|---|
| no bundle in this copy of SWE | the frame's page is the hub's 503 page, which has no `#root` | the old chat, with "The new session view is not built in this copy of SWE, so this is the old chat." | `TestTheFrame`, `TestHubSide` |
| a script or chunk of the bundle fails | the page has `#root` but no `window.SWESessionView` | the old chat, with "The new session view did not load, so this is the old chat. Reload the page to try it again." | `TestTheFrame` |
| the view loads and never draws | no `.swe-sv` in the frame six seconds after it loaded (`READY_MS`) | the same | `TestTheFrame` |
| the hub does not answer the frame | Chromium gives the frame no document at all after `load`; another browser's error page throws when read | the same, at once | `TestTheFrame`, and the end-to-end run |
| the frame's page or a script stalls | no `load` event 15 seconds after the frame opened (`LOAD_MS`) | the same | `TestTheFrame` |
| an older hub, no v2 | `/v1/status` has no `session_view` or no protocol 2 | the old chat, no link, no note | `TestTheFlag`, `TestTheChoice` |
| the status read fails or stalls | the request fails, answers oddly, or takes over 3 seconds | the old chat, no note; the failure is kept as off for 30 seconds, so a failing hub costs one wait, not one per chat | `TestTheFlag` |
| the session is read-only | the snapshot's row says `control: read_only` | the new view with its read-only bar | the end-to-end run |
| a mirrored copy | the row says `mirrored` | the old chat | `TestTheChoice` |
| the hub refuses this browser | the row read answers 401 (a deep link) | the pair card | `TestTheChoice` |

After any of the five load failures the page remembers (`view.broken`) and opens
the old chat for every chat until it is reloaded, instead of trying and
failing again for each session. The old chat's link to the view is not
shown after a failure. A reload tries the view again.

The "does not draw" check and the missing-bundle check both read the
frame's document, which only a same-origin frame allows.

## Going between the two: drafts

The two chats keep what is being typed in different places. The old chat
keeps nothing: its box lives in the page, and a reload or leaving the
route empties it (it always did). The view keeps one draft per session in
`localStorage` under `swe.sv.draft.v1:<key>`, with its attached files,
for 14 days ([G13](G13-composer.md)); `pairForget` removes them with the
credential. `session-frame.js` copies text between the two when a person
uses the link, and never overwrites it. **Carried text lives in the view's
draft until it is sent or the person edits it away; it is in the old chat's
box as well while the old chat is open.** The copy in the view is spent when
the hub accepts (2xx) any message that left the box that received it (edited,
shortened or whole: the person may have fixed a typo), if the view's draft is
still what was given, so later typing in the view is never thrown away and
the view never offers a sent text again. A message from an old chat opened
empty since, or from another session's, spends nothing; the claim is made as
the message leaves, so a 202 that arrives after the old chat was left still
counts. If the view is open in this tab when the send is accepted, it holds
the text in memory and would write it back: it is asked to save, and when
its draft is still what was given and its own message box shows that same
text (the box is the view's word for its current draft: storage may hold less
than the box when it is full, off, or the draft is too long to keep), the box
is emptied the way typing would, through the native setter and an `input`
event, so the view drops its draft itself. The frame is never reloaded, so
what else the view holds (an upload under way, the scroll position, its
stream) stays. A box with other text, or a
view not drawn yet, is left alone:

| From | To | What happens |
|---|---|---|
| the view | the old chat | the view's draft text is put into the old chat's box, if the view still holds that text when the old chat has opened (so a draft dropped by a sign-out is not brought back). The view's draft stays, so leaving the old chat without sending loses nothing, and goes when the old chat sends from that box; a draft that was not carried, or that changed since, is left alone |
| the view fails to load | the old chat | whatever the view's draft holds goes into the old chat's box, so text carried to a view that then fails is in front of the person again |
| the old chat | the view | the box's text is written to the view's draft. An empty draft takes it; the same text changes nothing; text that the box in front of the person was given from the view and was then edited replaces that same text instead of repeating it (an old chat opened empty since has no such record, so its text is added beside the draft, never over it); two different texts are both kept, the view's first, with a blank line between |
| the old chat | the view, text typed while the choice is still out | the link copies the box when it is clicked, and the page copies it again once the choice is made, over its first copy (not beside it), before the box is replaced; if the old chat is what opens (the setting turned out off, or the view failed), the latest text is put back in its box |
| the old chat | the view, storage off or full | the text cannot be stored for the view, so the link is cancelled: the old chat stays open with its text and a note says why |
| any | any | attached files do not travel: the view's stay in its draft; a file attached in the old chat stays where the hub staged it (seven days) and is not in the view |

Going by the browser's back button, or by typing an address, carries
nothing: the view's draft is still stored, and the old chat has none to
lose. Signing out clears the drafts (`pairForget`) and the text waiting in
memory for the old chat (`SessionFrame.forget()`). A sign-out in another tab
is heard through the storage event for the saved pairing (and a credential
kept under the other name is not a sign-out). A switch that was started
before a sign-out writes nothing after it: its copy of the box was private
text the sign-out deleted.

## Navigation

| Action | Result |
|---|---|
| back, forward | each address is a chat route; the page paints the view or chat that address names, always one frame |
| reload | the same view as the address says; a cold deep link reads the row, then opens |
| the same session in two tabs | two frames, two streams. The hub's sync and the outbox (G11, "Two tabs") agree on the messages; a send in one tab shows in the other. The draft of one session is one `localStorage` key: a tab that sent clears it, and another tab still holding the same text writes it back on its next keystroke (G13, Limit 3) |
| switching sessions | the bar's back arrow, or any link: the frame is a new element for each route, never reused, so the history gets no extra entries and the old stream closes |
| the sidebar and header | untouched; the panel is the only part painted |
| the window | `body.chat-open` is added for the frame as for the old chat, so the window stops scrolling and the frame takes the height; leaving removes it |

The web app's unread dots follow the old chat's rules where the view lets
them: the read cursor moves when the view opens and when it closes (that
post covers what was shown), and again when the tab becomes visible. While
the view is open the cursor does not move each time a reply arrives (the
view's messages are not visible to the page), so another device can show a
dot for a reply that this tab has on screen.

## What stays the same

`#/sessions?chat=<key>` and every place that builds it (the list, launches,
the inbox, tasks, repositories, `notify.py`). The old chat, whole, with no
change to its code paths (one link in its bar). `app.js`, the sidebar, the
pages, the pair flow and `pairForget`. The hub's routes: the permission
handling is not touched ("Limits").

## Verification

| Check | Result |
|---|---|
| `tests/test_webapp_session_frame.py`: the setting read and its cache, the choice and every fallback, the drafts, the frame's load checks, the dispatch in `sessions.js`, the hub's `session_view` with the setting off, on, and off with a keeper still running, the page the frame loads with and without a bundle | pass |
| end to end, in Chrome, against `swe remote serve` over a throwaway HOME with the fake Claude agent: the setting off (list, open a session: the old chat, no frame, no link); the setting on after a hub restart (a row opens the view; one message sent through the view with the keyboard reaches the hub once; "Old chat" carries the unsent text and the view's draft stays; a reload stays on the old chat with an empty box; "New session view" merges the drafts; back and forward; two tabs; switching to a legacy session; a read-only session; a cold deep link); the five fallbacks above by intercepting the page's requests; a mirrored copy | pass: 12 screens at 1280 and 390, light and dark (48 files) |

## Limits

1. **The view is in a frame.** It scrolls inside its own box, and the
   phone's on-screen keyboard was not tried with it: the 390 px screens are
   Chrome's phone emulation, not a phone. The Mac and iPhone apps do not
   use this path.
2. **Features only the old chat has stay there while the setting is on.**
   The session rail (switching sessions without going back to the list),
   Details, Attach, Detach and the tmux chip. Pin, Rename and Fork stay in
   the list's row menu. The bar's "Old chat" link is the honest route to
   them; G19 to G21 and G35 bring most of them into the view.
3. **No setting in the web app.** `remote.session_view` is changed with
   `swe config set remote.session_view true` and a hub restart; no page
   toggles it, and a changed setting is not noticed before a restart.
4. **One choice per link, not per person.** Going back to the old chat for
   one session does not stick for the next.
5. **Drafts.** The old chat has no draft, so text left there by leaving
   the route is lost as before. A file attached in the old chat does not
   go with the text. When the view's draft memory only holds the text
   (storage full or off), the carry reads storage and finds none.
6. **A browser without a credential.** A deep link with no credential
   reads the row first and gets the pair card. A credential revoked while
   the view is open shows the view's own "not signed in" banner; the pair
   card comes with the next navigation to a page that reads the hub.
7. **Unread dots on other devices** may lag while the view is open (above).
8. **The permission mode.** The view's session sheet (G35) and the hub's
   `set_option` route let any signed-in browser switch a running session to
   its most permissive mode, with no check and no confirmation
   ([G34](G34-session-options.md), Limits). Turning the setting on in the web
   app exposes that route to every browser paired with the hub. Whether the
   hub should restrict it, the view should confirm, or it stays, is the
   open question on G14 in `milestones.yaml`; this milestone does not
   change it.
9. **Two tabs carrying the same text.** Tab A and tab B both hold the view's
   draft in their old chat's box (each was given it). A sends; the view's copy
   is spent. B's box still holds the text, and B's "New session view" link
   writes it back into the view's draft. This is G13's Limit 3 seen from the
   old chat: a tab that sent clears the draft and another tab holding the same
   text writes it back. Nothing tells B that A sent.

## What G23 must know

- To flip the default: the setting's default in `config`, then retire
  `chat.js` last. `openChatRoute` and `choose` already treat the old chat
  as the fallback, so the old chat can go once its fallbacks are
  covered by the view's read-only bar (a mirrored copy and a session the hub
  does not list need wording there first).
- `session-frame.js` copies the view's draft key (`swe.sv.draft.v1:`) and
  its 14-day limit; `tests/test_webapp_session_frame.py` fails if they
  drift from `app/web-session/src/composer/draft.ts`.
- The frame needs `session-view`'s page to keep `#root` and
  `window.SWESessionView`; the test reads both from the built bundle.
