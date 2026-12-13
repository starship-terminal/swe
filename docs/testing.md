# Testing

How to run each suite, the rules that keep tests off real user data, and
how coverage is measured. For what a module is supposed to do, see
[ARCHITECTURE.md](../ARCHITECTURE.md); for the dated coverage audit see
[COVERAGE.md](COVERAGE.md).

## The throwaway-HOME rule

Everything `swe` does is rooted at `~/.swe`, so the suite must never run
against a real home directory. Every test run uses a fresh `HOME`:

```bash
test_home="$(mktemp -d)"
HOME="$test_home" python3 -m unittest discover -s tests -p 'test_*.py'
```

Tests that need a home build one themselves with `tempfile` plus the
`*_for(home)` path helpers in `swe/paths.py`. A test that would read or
write the real `~/.swe`, `~/.claude`, `~/.codex` or any other harness
directory is a bug; do not add one.

## Python

Setup:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[test]"
```

The suite is `unittest` (pytest is not installed):

```bash
python3 -m unittest discover -s tests -p 'test_*.py'   # the whole suite
python3 -m unittest tests.test_table                    # one file
python3 -m unittest tests.test_table -k render          # one test
```

Always run it against the throwaway `HOME` above. Integration tests launch
`swe` as a subprocess, so they write registries and caches into whatever
`HOME` they get.

Conventions that keep the suite working:

- Session parser tests mock `os.path.expanduser` in
  `swe.sessions.parsers` to redirect `~/.tool/` paths into temp dirs.
- Engine tests use `expand_path()`, which expands only `~` prefixes.
- Completion tests mock `load_registry` for tool/tag completion and
  `SHELL_CONFIGS` for script generation.
- Class-level JSON fixtures are shallow-copied by default. A test that
  mutates nested keys must `copy.deepcopy` first.
- A test's temp folder comes from `temp_dir(self)` in `tests/_tempdir.py` (or `self.enterContext(tempfile.TemporaryDirectory())`), never a bare `tempfile.mkdtemp()`, which leaves the folder behind on every run.
- The syntax floor is Python 3.11: no PEP 701 nested f-strings.
  `tests/test_syntax_floor.py` enforces it.
- Width-asserting tests patch `swe.console.terminal_width`; nothing else
  pins terminal size under unittest.
- A test module's `if __name__ == "__main__": unittest.main()` goes at the
  very end of the file. Anything below it is skipped when the file is run
  directly, even though discovery still finds it. `tests/test_agent_rules.py`
  enforces it.
- The suite also runs inside the Nix build sandbox (`nix build`, the
  `Nix flake build and check` job on every PR). There is no `/usr/bin/env`
  and nothing in `/usr/bin` or `/bin` but `/bin/sh`; Python, git, bash and
  coreutils come from the store and are only on the inherited `PATH`. So a
  stub executable a test writes starts with `#!` plus `sys.executable` (or
  `#!/bin/sh` using only shell builtins), a script is run through
  `shutil.which("bash")`, and a test that trims `PATH` keeps the tools it
  needs. A test that reads a file outside `src/` and `tests/` needs that
  file in the source filter in `flake.nix`.

### Interpreter matrix

Python floor is 3.11 and CI runs the endpoints, 3.11 and 3.13. No version-gated code remains in the tree: `tomllib` is stdlib throughout, so the two legs guard against stdlib drift rather than covering a branch of our own. Do not add a 3.10 compatibility shim back: if a user reports a 3.10 failure, the answer is `v0.2.9`, the last release that runs on 3.10, not a new fork in the source. Ubuntu 22.04 LTS is the distro this actually affects.

### End-to-end checks against the installed `swe`

**Every e2e feature must be verified against the installed `swe` binary, not just unit tests.**

The `swe` command is a pip-installed console entry point (declared in `[project.scripts]` in `pyproject.toml`). New Python files added to `src/swe/` are **not** available to the installed `swe` until you reinstall. Unit tests with `PYTHONPATH=src` can pass while the installed binary silently fails because it doesn't see the new module.

Required steps for any feature that adds files or changes `cmd_*` handlers:

1. **Write tests** and run `HOME="$(mktemp -d)" python3 -m unittest discover -s tests -p 'test_*.py'`.
2. **Reinstall the package** with `pip install -e .` (or `pipx install --force git+...` for pipx installs). With an editable install new files are picked up automatically, but a stale non-editable install won't see them until you reinstall.
3. **Verify e2e** by running the actual `swe <command>` against a temp HOME, not just `PYTHONPATH=src python -m swe.cli <command>`. CI does the same on every PR (the editable install on Linux), and `release.yml` repeats it on a tag for a built wheel in a clean venv on Linux and macOS, the Nix derivation's output and the bundled app, each against a `mktemp -d` home. The native-only checks that used to sit on the PR path (the macOS install smoke test and the app unit tests) run nightly, on merge_group and on demand in `native.yml`; the Nix build runs on every PR in `ci.yml`, the app unit tests also run on a PR that changes `app/mac/` (`mac-unit-tests.yml`), and the iPhone app's unit tests and the session web shell's package tests on a PR that changes `app/ios/` or `app/shared/SessionWebShell/` (`ios-unit-tests.yml`). Read `.github/workflows/ci.yml` and `release.yml` for the exact commands rather than assuming; that list gets trimmed from time to time.
4. **Open a PR**, one concern per PR, with a clear description of what changed and why.

Common pitfall: if a feature works with `PYTHONPATH=src python -m swe.cli` but not with the installed `swe` command, the installed copy is stale (likely a non-editable install). Re-run `pip install -e .` to switch to editable mode and sync with the source tree.

### Session keeper tests

`tests/test_remote_keeper.py` runs a `Keeper` on a thread with the
scripted `FakeAdapter` and a `FakeClock`, and talks to it over its real
Unix socket; a test waits on a frame or on `keeper.sync()`, never on a
sleep. Its home comes from `short_home`, because a socket address is
limited to about 100 bytes and macOS's default temp folder is half of
that. `RealProcess` starts `python -m swe.remote.keeper` for real,
driving `tests/fakes/fake_claude.py`. Every test stops its keepers in
cleanup.

Whether a keeper outlives a restart of the hub's service depends on
launchd and systemd themselves, so that has its own check against the
real service manager: `python3 scripts/keeper_survival_check.py
[--control]`. CI runs it on Linux (`keeper-survival` in `ci.yml`); run
it by hand on a Mac after changing `remote/keeper/discovery.py`,
`remote/launchd.py` or `remote/systemd.py`. It installs a throwaway
service of its own and touches neither the real hub nor `~/.swe`.

### Hub on keepers tests

`tests/test_remote_hub_keeper.py` runs the hub's HTTP server (`HubBase`)
with the session runtime on and an injected spawner, so each keeper is
a `Keeper` thread driving the scripted `FakeAdapter`, started from the
`spec.json` the hub wrote. `kill_hub` ends a hub the way a crash does
(connections dropped, nothing tidied) and a second hub is started over
the same home while the keepers run on. A test waits on the runtime's
listener feed (`Feed`: every v2 event taken into a journal), on a
subscriber queue (`Stream`), or on an HTTP event stream; `drain` asks
the keeper a question over the hub's own connection, whose answer
arrives after every event already logged. Nothing sleeps or polls.
`RealProcess` runs the same flow over real `python -m
swe.remote.keeper` processes and `tests/fakes/fake_claude.py`. Every
test stops its keepers in cleanup, and tells its hubs first so they do
not read the stop as a crash.

### Sync v2 tests

`tests/test_remote_sse_v2.py` runs the hub on keepers the same way
(`KeeperHubCase`) and reads a `?v=2` stream over HTTP, as a client does.
Every frame it reads is checked against the committed
`src/swe/remote/schema/session_v2.json` as it arrives, and one test checks
that the file is what `python3 -m swe.remote.schema` would write. `Client`
in that file is a small reference client: the cursor is the highest seq it
has seen, a state frame replaces the live text, and a delta is appended only
at the offset the client holds. A test that has to decide when the stream is
read (a full queue, the ping) drives a `V2Stream` itself. The hub's ping
clock is a `FakeClock` that moves only when a test moves it, so no stream
pings unless the test is about pings. Nothing sleeps or polls.

### Session adapter tests: fixtures, fakes and the recorder

A session adapter (`remote/adapters/`) is tested three ways, and no test runs the
real CLI.

| Layer | Where | What it checks |
|---|---|---|
| Recorded fixtures | `tests/fixtures/protocols/<adapter>/<version>/<scenario>.jsonl` and `<scenario>.events.json` (the ACP folders are `<agent>-<version>/`, and `<agent>-synthetic/` for fixtures written by hand) | each recording replays through the wire module's `replay` to exactly its golden events, and every event is a valid v2 event |
| Wire module | the same test files | the encoders, decoders and state machine, line by line |
| The adapter over a fake | `tests/fakes/fake_claude.py`, `fake_codex.py`, `fake_opencode.py`, `fake_acp.py` | the shared `AdapterContract`, plus faults |

The tests are `tests/test_remote_claude_adapter.py` (Claude),
`tests/test_remote_adapters.py` (Codex and opencode, from its "G16" banner)
and `tests/test_remote_acp.py` (ACP). Each fake is a stdlib script the test
starts as `[sys.executable, <fake>]`. It answers the way the recordings show
the real CLI does, and the `FAKE_<NAME>_MODE` variable picks its behaviour
(approval, slow, crash, no handshake, and so on); each file's docstring lists
the modes. The fixtures hold no secrets: the recorder blanks paths, ids,
user and host names, keys and emails before it writes, and refuses to write
a file that still holds one.

`scripts/record_protocol.py` makes the fixtures. `record_codex.py`,
`record_opencode.py` and `record_acp.py` hold the scenarios of the other
adapters and are run through it with `--adapter=`:

```bash
python3 scripts/record_protocol.py list
python3 scripts/record_protocol.py record --adapter=claude_stream \
    --scenario=hello --scenario=approval --raw-dir=/some/scratch/dir
python3 scripts/record_protocol.py golden   # rebuild every golden file
python3 scripts/record_protocol.py scrub    # re-apply the blanking
```

`record` runs the real CLI in a fresh `mktemp -d` folder with a throwaway
home (a throwaway `CLAUDE_CONFIG_DIR` for Claude, `CODEX_HOME` for Codex, the
`XDG_*` folders for opencode), so the CLI never reads or writes the owner's
`~/.claude` or any other real config. Never point a recording at the real
folder: Claude's plan mode writes plan files there. `--raw-dir` keeps an
unredacted copy outside the repo for the person recording; never commit it.
Codex, opencode and ACP recordings read `OPENAI_API_KEY` from the
environment. A Claude scenario costs about three US cents at most.

To record again for a new CLI version:

1. Run `record` for the scenarios you need. The folder is named for the
   version `<cli> --version` prints (for ACP, `<agent>-<version>`).
2. Read every new fixture.
3. `gitleaks detect --no-git --source tests/fixtures/protocols`.
4. `grep -rn -i "<user name>\|@gmail\|/Users/\|/var/folders/" tests/fixtures/protocols`
   must find nothing (`git grep` misses untracked files).
5. Run the adapter's test file. A golden mismatch on an old version's fixtures
   means the mapping changed; on the new version's it means the wire did. Fix
   the wire module, run `golden`, and read the diff of the `.events.json`
   files.

The adapters' specs ([G7](specs/G7-claude-stream-adapter.md),
[G16](specs/G16-more-adapters.md)) say what each recording proves and what
is still unverified.

### Web app tests

`tests/test_webapp_*.py` cover the web app's page data (`/v1/app/*`)
through a real hub on a free port (`HubBase` in `tests/test_remote_hub.py`).
Give that hub `WebApp(home, download_prices=False)` so no test downloads
the LiteLLM price list.

Behaviour in `src/swe/webapp/static/` is tested by running the page
scripts under `node` with the browser stubbed (`STUB` in
`tests/test_webapp_launch_sheets.py` is the complete prelude). Those tests
skip when `node` is not on PATH, so a machine without it silently runs
fewer tests; CI's runner image ships node.

### Python coverage

The same measurement CI makes (see `.github/workflows/ci.yml`). CI splits
the run across two jobs with `scripts/run_test_shard.py` and combines their
data in its Coverage job; locally one run does it all:

```bash
test_home="$(mktemp -d)"
HOME="$test_home" python3 -m coverage run -m unittest discover -s tests -p 'test_*.py'
python3 -m coverage combine
python3 -m coverage report
```

`.coveragerc` enables branch and subprocess tracking (`parallel` plus
`patch = subprocess`), which is why the run must `combine` before
reporting. The regression floor is `fail_under = 84` in `.coveragerc`,
enforced by the coverage job; the dated audit in [COVERAGE.md](COVERAGE.md)
lists the current risk areas.

## Swift

The iPhone app in `app/ios/` has its own XCTest suite, run on a
simulator; [app/ios/README.md](../app/ios/README.md) has the command.
CI runs its unit target (`SWERemoteTests`) nightly in `native.yml` and on
a pull request that changes `app/ios/` (`ios-unit-tests.yml`). The runner's
Xcode is older than a developer Mac's, and has rejected code that built
locally, so wait for that check before merging an iPhone change. The same
workflow runs the `app/shared/SessionWebShell` package tests (`swift
test` in that folder) on a pull request that changes the package.

An iPhone test that loads a `WKWebView` waits for the load itself and
gives it a minute (`wait(for:until:)` in `PagePreviewTests.swift`). The
first web view of a run waits for WebKit's own processes to launch, which
has taken 15 s on a CI runner; a wait that gives up sooner and carries on
fails on a page that is still loading.

The rest of this section is the macOS app, whose package has three test targets: `SWECoreTests`
(the logic, and almost every test), `SWEAppUITests` (views and AppKit
glue that need a run loop or a window) and `SWEWidgetsUITests`.

From `app/mac/`:

```bash
swift test                      # everything
swift test --filter Limits      # a name filter
```

Tests use Swift Testing (`@Suite` / `@Test` / `#expect`). Conventions:

- Async waits go through continuation-based gates or `TestClock` (see
  `UsageTestSupport.swift`). Never busy-wait or `sleep` in a test.
- Timing tests use tolerances, not exact comparisons; assert a window or
  an ordering, not a wall-clock value.
- Never put a stopwatch on a call that answers through
  `DispatchQueue.global()` (a deadline, `asyncAfter`, `group.notify`).
  The tests run on the cooperative pool at that queue's QoS, one thread
  per core, and while every pool thread is busy the queue gets no thread
  of its own: on the 3-core CI runner a 0.5 s deadline fired 9 to 30
  seconds late while the whole suite was starting. To test a deadline,
  make the child hang until the code under test stops it, so the call
  coming back is the proof, and stop the child yourself at `gateTimeout`
  so a broken deadline fails the test instead of hanging it (`Rescue` in
  `ProcessRunnerTests.swift`).
- Fixtures that feed `SweClient` and the parsers live under
  `Tests/SWECoreTests/Fixtures/`.
- Temporary folders come from `TempDir` (`LedgerTestSupport.swift`), which
  removes itself; keep it alive (`withExtendedLifetime`) past any read that
  opens a file by path. A test that needs a `UserDefaults` suite takes a
  `TestDefaults` (`TestSupport.swift`), whose plist lives in the test
  process's temp folder. Never `UserDefaults(suiteName:)` with a plain
  name: that writes `~/Library/Preferences`, and neither
  `removePersistentDomain(forName:)` nor deleting the file reliably cleans
  it up. A model whose defaults point at the real home (`APIKeysModel`'s
  shell and rc files) gets a temp one too.
- Fixtures and test data hold made-up figures and names: the repository
  is public.
- A new dependency that sleeps or polls takes an injectable clock or a
  gate so the test can drive it deterministically.
- A test gate remembers a release that lands before its caller parks,
  and every wait is bounded by `gateTimeout`. Bound a wait with
  `withinTimeout`, which never awaits the loser, not a task group: a group
  waits for every child, and `await task.value` ignores cancellation.
- Never execute a stub script the test just wrote. macOS checks a new
  executable before its first run, and on a loaded machine that held a
  stub in `_dyld_start` for minutes. Run it as `/bin/sh <stub>` (a small
  internal `interpreter` parameter on the code that launches it, or a test
  runner that puts the script first in `/bin/sh`'s arguments), or link the
  stub name to a system binary. A child that has to be a real executable
  (the signed impostor in `FanTests`) still has its exit bounded: it
  is killed with its tree at `gateTimeout` instead of hanging the suite.
- Never block a thread while a test waits on a child process or on
  other work: no `waitUntilExit`, no semaphore wait, no read to EOF in
  the test body. Every test runs on the cooperative pool, which has one
  thread per core, three on a CI runner. Three tests blocked at once
  stall the whole suite, and they also hold back every default-QoS
  `DispatchQueue.global()` block, so a wait answered through one never
  ends until its timeout: v1.2.3's release run stalled for minutes that
  way while every developer Mac, with more cores, passed. Start a child
  with `runToExit` or `ChildProcess` (`TestGates.swift`), which park on
  its termination handler, and send output a test reads to a file or a
  small pipe read after the exit. `LIBDISPATCH_COOPERATIVE_POOL_STRICT=1
  swift test` runs the suite on a one-thread pool and finds a test that
  blocks the pool on work that needs the pool.

### Capturing swe contract fixtures

The fixtures in `app/mac/Tests/SWECoreTests/Fixtures/` are real `swe`
output, captured once against a throwaway `HOME` seeded with made-up
registry entries (`fixturetool`, `oldtool`), a fixture marketplace and a
fixture session. To refresh or add one:

1. `pip install -e ".[test]"` so the `swe` binary exists.
2. Build a throwaway `HOME` the way the Python tests do (registry entries
   under `$HOME/.swe/config/harness.json`, plus any transcripts or
   plugin folders the command reads).
3. Run `HOME=$test_home swe <command> --json > app/mac/Tests/SWECoreTests/Fixtures/<name>.json`.
4. Where a command needs a live harness CLI or a provider (`--fix`,
   plugin actions, `swe list --usage` rate readings), build the fixture to
   the shape `src/swe` emits instead, and say so in the test file's
   header comment, as `SweContractTests.swift` does.

`SweContractTests` decodes every fixture through the same `SweClient` /
`Decodable` the app uses, so a contract change breaks a test, not the app.

### Swift coverage

```bash
cd app/mac
swift test --enable-code-coverage
xcrun llvm-cov report \
  .build/arm64-apple-macosx/debug/SWEPackageTests.xctest/Contents/MacOS/SWEPackageTests \
  -instr-profile .build/arm64-apple-macosx/debug/codecov/default.profdata
```

Filter the report rows by `Sources/SWECore` or `Sources/SWEWidgetsUI`
for a per-target total. `SWEApp` is mostly views; `SWEAppUITests`
covers the parts with logic worth pinning. There is no Swift coverage
floor in CI, and the native suites run on pull requests only when they
change that suite's folder (`app/mac/`, `app/ios/` or
`app/shared/SessionWebShell/`), so run the suites a change touches before pushing. The report is a guide
for where to add tests.
