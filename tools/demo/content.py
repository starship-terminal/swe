"""Everything the demo's invented person wrote, asked and was told.

Nothing here comes from a real session, repository or person. The GitHub owner
and the people do not exist; ``sample.py`` turns these into the files the
harnesses would have written.
"""

OWNER = "quillworks-demo"
LOGIN = "robin-quillworks"
MATES = ("mika-quillworks", "sol-quillworks")

REPOS = {
    "tidepool-api": "Tide and weather readings for small harbours, as a JSON API",
    "paper-lantern": "A quiet reading list for the web",
    "field-notes": "Offline notes for people who count birds",
}

# (repo, what was asked, the file it was about, the command that proved it, what came back)
TASKS = [
    ("tidepool-api", "The /v1/tides endpoint returns 500 when a station has no readings yet. Find out why and fix it.",
     "src/tidepool/routes/tides.py", "pytest tests/test_tides.py -q",
     "The handler took `max()` of an empty list. It now returns an empty `readings` array with `last_seen: null`, and "
     "`test_station_without_readings` covers it. All 14 tide tests pass."),
    ("tidepool-api", "Add a rate limit to the public endpoints, 60 requests a minute per key.",
     "src/tidepool/limits.py", "pytest tests/test_limits.py -q",
     "Added a token bucket per API key, kept in memory. A request over the limit gets a 429 with `Retry-After`. "
     "The limit is `TIDEPOOL_RATE_PER_MINUTE`, 60 by default."),
    ("tidepool-api", "Readings from the harbour sensor arrive in feet. Convert them to metres when we store them.",
     "src/tidepool/ingest.py", "pytest tests/test_ingest.py -q",
     "`ingest.normalise` converts feet to metres using the unit the sensor sends, so stations already in metres are "
     "left alone. I added a test for each unit."),
    ("tidepool-api", "Why is the nightly import so slow? It took 11 minutes last night.",
     "src/tidepool/importer.py", "python -m tidepool.importer --profile --limit=500",
     "It ran one INSERT per reading, each in its own transaction. Batching 1,000 rows per transaction takes the same "
     "500-station import from 41 s to 1.9 s."),
    ("tidepool-api", "Write a migration that adds an index on readings(station_id, taken_at).",
     "migrations/0012_readings_index.sql", "python -m tidepool.migrate --check",
     "Migration 0012 adds the index with `CREATE INDEX IF NOT EXISTS`. The station history query now uses it instead "
     "of scanning the table."),
    ("tidepool-api", "The docs still describe the old auth header. Update them.",
     "docs/authentication.md", "python -m tidepool.docs --check-links",
     "The page now shows `Authorization: Bearer <key>` with a curl example, and says the old `X-Key` header stops "
     "working in 0.9."),
    ("tidepool-api", "Add a /healthz route the load balancer can poll.",
     "src/tidepool/routes/health.py", "pytest tests/test_health.py -q",
     "`GET /healthz` answers 200 with the version once the database responds, and 503 when it doesn't. It is left out "
     "of the request log."),
    ("tidepool-api", "Can you explain how the forecast cache decides when to refresh?",
     "src/tidepool/forecast.py", "pytest tests/test_forecast.py -q",
     "A forecast is reused until its `valid_until`, then refreshed by the next request that asks for it. While that "
     "runs, other requests get the old one with `stale: true`, so nobody waits."),
    ("tidepool-api", "Split settings.py, it has grown to 900 lines.",
     "src/tidepool/settings.py", "pytest -q",
     "It is now a `settings/` package with `database`, `http` and `sensors` modules. The old import path still works, "
     "so nothing else changed. All 212 tests pass."),
    ("paper-lantern", "The reading list jumps when images load. Reserve the space for them.",
     "src/components/ArticleCard.tsx", "pnpm test ArticleCard",
     "Each card now sets `aspect-ratio` from the size saved with the article, so the text stays put. Cards with no "
     "saved size keep a 3:2 box."),
    ("paper-lantern", "Add keyboard shortcuts: j and k to move, o to open, e to archive.",
     "src/hooks/useListKeys.ts", "pnpm test useListKeys",
     "The four keys work on the list and are ignored while you type in the search box. Pressing `?` shows them."),
    ("paper-lantern", "Dark mode flashes white on first load.",
     "src/app/theme.ts", "pnpm build && pnpm test theme",
     "The theme was read from storage after React mounted. A small script in the page head now sets it before the "
     "first paint, so there is no flash."),
    ("paper-lantern", "Search should match on the author too, not just the title.",
     "src/lib/search.ts", "pnpm test search",
     "Search now covers title, author and site. A title match still ranks first. I added three cases to the search "
     "tests."),
    ("paper-lantern", "The export button downloads an empty file in Firefox.",
     "src/lib/export.ts", "pnpm test:e2e --project=firefox export",
     "The object URL was revoked before Firefox had read it. It is now revoked a tick later, and the Firefox export "
     "test passes."),
    ("paper-lantern", "Cut the bundle size. The home page ships 480 kB of JavaScript.",
     "vite.config.ts", "pnpm build --report",
     "Most of it was the full date library and an icon set we use nine icons from. Importing only what we use takes "
     "the home page from 480 kB to 171 kB."),
    ("paper-lantern", "Review my branch before I open the PR.",
     "src/pages/Archive.tsx", "git diff main...HEAD --stat",
     "Two things to fix: the archive query has no limit, and `onUndo` is not cleared when the page unmounts. The rest "
     "reads well."),
    ("paper-lantern", "Make the tag picker work with a screen reader.",
     "src/components/TagPicker.tsx", "pnpm test TagPicker",
     "It is now a combobox with a labelled listbox. The active option is announced, and Escape closes the list and "
     "returns focus to the field."),
    ("field-notes", "Notes written offline sometimes appear twice after sync.",
     "lib/sync/merge.dart", "flutter test test/sync",
     "A retry sent the same note with a new id. Notes now keep the id they were given offline, and the server ignores "
     "one it already has. The new test syncs the same note three times and finds one."),
    ("field-notes", "Add a count stepper to the sighting form, long press to go faster.",
     "lib/widgets/count_stepper.dart", "flutter test test/widgets/count_stepper_test.dart",
     "A tap changes the count by one, and holding speeds up to ten a second. It stops at zero and has labels for "
     "VoiceOver and TalkBack."),
    ("field-notes", "The map screen drains the battery. Have a look.",
     "lib/screens/map_screen.dart", "flutter test test/screens/map_test.dart",
     "The location stream stayed open after leaving the map, at the highest accuracy. It now stops with the screen "
     "and asks for a fix every 30 seconds while you stand still."),
    ("field-notes", "Import the 2026 species list and keep people's old names working.",
     "assets/species.json", "dart run tool/check_species.dart",
     "The new list has 41 renamed species. Old names stay as aliases, so past notes and searches still find them."),
    ("field-notes", "Write release notes for 1.8 from the merged PRs.",
     "CHANGELOG.md", "git log --oneline v1.7.0..HEAD",
     "Drafted from 23 merged PRs, grouped into new, fixed and changed. The two that only touch CI are left out."),
    ("field-notes", "Photos are uploaded at full size. Shrink them first.",
     "lib/sync/photos.dart", "flutter test test/sync/photos_test.dart",
     "Photos are scaled to 2048 px on the long side before upload, which takes a typical one from 6 MB to about "
     "500 kB. The original stays on the phone."),
    ("field-notes", "Why did CI fail on the release branch?",
     ".github/workflows/ci.yml", "flutter analyze",
     "The runner moved to a newer Flutter, which reports a deprecated call in `map_screen.dart`. I replaced the call "
     "and pinned the version in the workflow."),
]

# Chores that come round again; {n} is a running number.
CHORES = [
    ("tidepool-api", "Triage last night's CI failures, run {n}.", ".github/workflows/ci.yml", "pytest -q --lf",
     "One failure, and it is the flaky clock test. I froze the time in it and it passed 50 runs in a row."),
    ("paper-lantern", "Weekly dependency bumps, batch {n}. Skip anything major.", "package.json", "pnpm test",
     "Seven minor updates applied and the tests pass. I left the router alone, since its update is a major one."),
    ("field-notes", "Reply to the open review comments on PR {n}.", "lib/sync/merge.dart", "flutter test",
     "Four comments: three fixed, and one answered with why the lock has to stay. Tests pass."),
    ("tidepool-api", "Add the readings for station {n} to the fixtures.", "tests/fixtures/stations.json", "pytest -q",
     "Added a week of readings for the station, trimmed to one an hour. The fixture loads and the tests pass."),
    ("paper-lantern", "Tidy the copy on settings page {n} and keep sentences short.", "src/pages/Settings.tsx",
     "pnpm test Settings", "Rewrote eleven labels and four descriptions. No label is over five words now."),
]

# The title Claude Code gives each of those conversations, in the same order.
TITLES = ["Fix 500 on stations with no readings", "Rate limit the public endpoints", "Convert sensor feet to metres",
          "Speed up the nightly import", "Index readings by station and time", "Update the auth docs", "Add a health check route",
          "Explain the forecast cache", "Split settings into a package", "Stop the list jumping on image load",
          "Keyboard shortcuts for the list", "Fix the white flash in dark mode", "Search by author and site",
          "Fix empty export in Firefox", "Cut the home page bundle", "Review the archive branch",
          "Make the tag picker accessible", "Fix notes appearing twice after sync", "Add a count stepper",
          "Stop the map draining the battery", "Import the 2026 species list", "Draft the 1.8 release notes",
          "Shrink photos before upload", "Fix CI on the release branch"]
CHORE_TITLES = ["Triage CI run {n}", "Dependency bumps, batch {n}", "Review comments on PR {n}", "Fixtures for station {n}",
                "Copy pass on settings page {n}"]

FOLLOWUPS = [
    ("Good. Commit it on a branch.", "Committed on `fix/{slug}` with one commit. The working tree is clean."),
    ("Can you also add a line to the changelog?", "Added one line under Unreleased in `CHANGELOG.md`."),
    ("Is there anything else in that file you would change?",
     "One thing: the retry count is written out in two places. It can wait for its own change."),
]

AGENTS_MD = """# Agent instructions

Shared by every coding agent on this machine. swe links this one file into
each harness, so a rule is written once.

## How we work

- Say what you will change before you change it, in one or two sentences.
- Keep a pull request to one concern. Open a second one for anything else.
- Run the tests that cover your change, and say which ones you ran.

## Code

- Match the style of the file you are in.
- Prefer a small function with a clear name over a comment.
- Never commit a key. Read secrets from the environment.

## Writing

- Short sentences. Lead with the answer.
- No jargon a new teammate would have to look up.
"""

SKILLS = {
    "review-checklist": ("Review a change before it is merged. Use when asked to review a diff, a branch or a pull request.",
                         "1. Read the description, then the diff.\n2. Check what happens with empty input and on failure.\n"
                         "3. Look for a test that fails without the change.\n4. List what must change apart from what could."),
    "debug-systematically": ("Find the cause of a bug before fixing it. Use when something fails and the reason is unclear.",
                             "1. Reproduce it with one command.\n2. Write down what you expected.\n3. Halve the search space and test again.\n"
                             "4. Fix the cause, then run the first command again."),
    "write-release-notes": ("Turn merged pull requests into release notes people can read.",
                            "Group by new, fixed and changed. One line each. Leave out anything a user cannot see."),
    "tidy-commits": ("Split a messy branch into commits that each do one thing.",
                     "Start from the diff against main. Name each commit for what it does, not for the file."),
    "plain-english": ("Rewrite copy so it is short and clear. Use for labels, errors and help text.",
                      "Use the common word. Say what happened and what to do next. Cut anything that says nothing."),
    "accessibility-pass": ("Check a screen for keyboard and screen reader use.",
                           "Tab through it. Every control needs a name, a visible focus and a way out."),
}

SHARED_HOOK = '''"""Stop a push to main that skips review.

events: [PreToolUse]
"""
import json
import sys

call = json.load(sys.stdin)
command = (call.get("tool_input") or {}).get("command", "")
if "git push" in command and " main" in command:
    print("Open a pull request instead of pushing to main.", file=sys.stderr)
    sys.exit(2)
'''

CLAUDE_HOOK = '''#!/usr/bin/env python3
"""Run the formatter on a file the agent just edited."""
import json
import subprocess
import sys

path = (json.load(sys.stdin).get("tool_input") or {}).get("file_path", "")
if path.endswith((".ts", ".tsx")):
    subprocess.run(["pnpm", "prettier", "--write", path], check=False)
'''

MCP_SERVERS = {
    "docs-search": {"command": "npx", "args": ["-y", "docs-search-mcp"]},
    "browser": {"command": "npx", "args": ["-y", "browser-mcp", "--headless"]},
    "tide-data": {"command": "python3", "args": ["-m", "tide_data_mcp"]},
    "issue-tracker": {"url": "https://mcp.example.com/issues", "type": "http"},
}

# number, title, branch, author index (-1 is the owner), checks, review, draft, body
PULLS = {
    "tidepool-api": [
        (212, "Return an empty list for a station with no readings", "fix/empty-station", -1, "SUCCESS", "APPROVED", False,
         "A new station has no readings until its first sync, and `/v1/tides` answered 500 for it.\n\n- Return `readings: []` and `last_seen: null`\n- Test for a station with no rows"),
        (209, "Batch the nightly import", "perf/batch-import", -1, "PENDING", "REVIEW_REQUIRED", False,
         "One transaction per 1,000 rows instead of one per row. 500 stations go from 41 s to 1.9 s."),
        (205, "Rate limit the public endpoints", "feat/rate-limit", 0, "FAILURE", "CHANGES_REQUESTED", False,
         "A token bucket per API key. Over the limit answers 429 with `Retry-After`."),
    ],
    "paper-lantern": [
        (148, "Keyboard shortcuts for the reading list", "feat/list-keys", -1, "SUCCESS", "REVIEW_REQUIRED", False,
         "`j` and `k` move, `o` opens, `e` archives. `?` lists them."),
        (146, "Set the theme before the first paint", "fix/theme-flash", 1, "SUCCESS", "APPROVED", False,
         "Reads the saved theme in the page head, so dark mode no longer flashes white."),
        (143, "Try a smaller icon set", "chore/icons", -1, "SUCCESS", "", True, "Draft. Measuring the bundle before and after."),
    ],
    "field-notes": [
        (97, "Keep a note's id when it is written offline", "fix/offline-ids", -1, "SUCCESS", "APPROVED", False,
         "A retry sent the same note with a new id, so it appeared twice after sync."),
        (95, "Species list for 2026", "data/species-2026", 0, "SUCCESS", "REVIEW_REQUIRED", False,
         "41 renamed species. Old names stay as aliases."),
    ],
}

ISSUES = {
    "tidepool-api": [
        (214, "Forecasts show the wrong day near midnight", ["bug"], 0,
         "Stations east of UTC get yesterday's forecast between midnight and the UTC offset."),
        (207, "Document the sensor payload", ["docs"], -1, "New sensors are added by copying an old one. Write down the fields."),
    ],
    "paper-lantern": [
        (150, "Undo after archiving an article", ["feature"], -1, "A short message with Undo, for five seconds."),
        (139, "Saved articles from paywalled sites are blank", ["bug"], 1, "Show the summary and a link when the text cannot be read."),
    ],
    "field-notes": [
        (99, "Export a month of sightings as CSV", ["feature"], 0, "One row per sighting: date, species, count, place."),
    ],
}
