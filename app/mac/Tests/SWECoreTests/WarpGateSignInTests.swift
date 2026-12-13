import Foundation
import Testing
@testable import SWECore

/// Sign-in for hosted services (G37): the event stream `swe mcp gateway
/// login|logout --events` prints (the fixtures swe's own tests hold byte
/// for byte), a run's steps and outcome, the Account section's state
/// machine, the board's sign-in filter, the card lines and the
/// Information section.
@Suite @MainActor struct WarpGateSignInTests {
    static func lines(_ name: String) throws -> [String] {
        let url = try #require(Bundle.module.url(forResource: name, withExtension: "jsonl",
                                                 subdirectory: "Fixtures"))
        return try String(contentsOf: url, encoding: .utf8).split(separator: "\n").map(String.init)
    }

    static func replay(_ name: String, action: WarpGateSignInAction = .login,
                       uptime: TimeInterval = 0) throws -> WarpGateSignInRun {
        var run = WarpGateSignInRun(action: action, service: "pd__wispr")
        for line in try lines(name) {
            if let event = WarpGateSignInEvent.parse(line) { run.apply(event, uptime: uptime) }
        }
        return run
    }

    // MARK: The event stream

    @Test func theSignedInStreamParsesEveryLine() throws {
        let lines = try Self.lines("swe-mcp-gateway-login-events")
        let events = lines.compactMap(WarpGateSignInEvent.parse)
        #expect(events.count == lines.count)
        guard case .start(let action, let service, let steps) = events.first else {
            Issue.record("the first event is not start")
            return
        }
        #expect(action == "login" && service == "pd__wispr")
        #expect(steps.map(\.id) == ["discover", "register", "browser", "save", "revoke_previous", "reload", "check"])
        #expect(steps.map(\.n) == Array(1...7))
        #expect(steps.allSatisfy { $0.status == .pending })
        #expect(events.contains(.url(URL(string: "https://auth.example.test/authorize?response_type=code&client_id=fake-client")!,
                                     timeoutSeconds: 300)))
        guard case .state(let result) = events.last else {
            Issue.record("the last event is not state")
            return
        }
        #expect(result.state == WarpGateSignInResult.signedIn)
        #expect(result.signedInAt == 1765584000)
    }

    @Test func linesThisAppDoesNotReadArePassedOver() {
        for line in ["", "not json", "{}", #"{"event": "added", "data": {"signed_in": false}}"#,
                     #"{"event": "progress", "pct": 40}"#,
                     #"{"event": "step", "id": "browser", "n": 3, "status": "paused", "detail": ""}"#,
                     #"{"event": "step", "n": 3, "status": "done"}"#,
                     #"{"event": "url", "url": "file:///etc/passwd", "timeout_s": 300}"#,
                     #"{"event": "url", "url": "javascript:alert(1)"}"#,
                     #"{"event": "state"}"#] {
            #expect(WarpGateSignInEvent.parse(line) == nil, "\(line)")
        }
    }

    @Test func aFieldOfAnUnexpectedShapeCostsOnlyThatField() {
        #expect(WarpGateSignInEvent.parse(#"{"event": "url", "url": "https://a.example.test/x", "timeout_s": 299.5}"#)
                == .url(URL(string: "https://a.example.test/x")!, timeoutSeconds: 299))
        #expect(WarpGateSignInEvent.parse(#"{"event": "url", "url": "https://a.example.test/x", "timeout_s": "soon"}"#)
                == .url(URL(string: "https://a.example.test/x")!, timeoutSeconds: nil))
        // A step row with no id is dropped, the rest stay; a string n reads as its place.
        #expect(WarpGateSignInEvent.parse(
            #"{"event": "start", "action": "login", "service": "s", "steps": [{"n": 1}, {"id": "b", "n": "2", "title": "B"}]}"#)
                == .start(action: "login", service: "s", steps: [.init(id: "b", n: 1, title: "B")]))
        // A later warp-gate's field of another type on a state line keeps the state.
        guard case .state(let result)? = WarpGateSignInEvent.parse(
            #"{"event": "state", "id": 7, "status": {"x": 1}, "url": 3, "data": {"state": "signed in", "service": "s"}}"#)
        else {
            Issue.record("the state line was dropped")
            return
        }
        #expect(result.state == WarpGateSignInResult.signedIn)
    }

    @Test func oddNumbersAndAnOddServiceDoNotCostTheEvent() {
        #expect(WarpGateSignInEvent.parse(#"{"event": "url", "url": "https://a.example.test/x", "timeout_s": 1e20}"#)
                == .url(URL(string: "https://a.example.test/x")!, timeoutSeconds: nil))
        guard case .state(let result)? = WarpGateSignInEvent.parse(
            #"{"event": "state", "data": {"state": "signed in", "service": 7, "steps": [{"id": "a", "title": "A", "status": "done"}, 3]}}"#)
        else {
            Issue.record("the state line was dropped")
            return
        }
        #expect(result.state == WarpGateSignInResult.signedIn && result.service == "")
        #expect(result.steps.map(\.id) == ["a"])
    }

    @Test func aRunStoppedBeforeWarpGateStartedReadsStoppedAndNoStateLineIsNoResult() {
        // swe's word for Cancel before warp-gate started: 130, nothing said.
        var early = WarpGateSignInRun(action: .login, service: "s")
        early.end(status: 130, stderr: "")
        #expect(early.outcome == .stopped)
        #expect(WarpGateAccount.of(signedIn: false, signedInAt: nil, run: early)?.headline == "Stopped")
        // After Cancel with no state line: stopped, and none of stderr shown.
        var cancelled = WarpGateSignInRun(action: .login, service: "s")
        cancelled.cancelling = true
        cancelled.end(status: 2, stderr: "Traceback (most recent call last):\nKeyboardInterrupt\n")
        #expect(cancelled.outcome == .stopped)
        var beatHandler = WarpGateSignInRun(action: .login, service: "s")
        beatHandler.end(status: 130, stderr: "Traceback (most recent call last):\nKeyboardInterrupt\n")
        #expect(beatHandler.outcome == .stopped)
        // Killed with no state line and no Cancel: no result, and Try again.
        var killed = WarpGateSignInRun(action: .login, service: "s")
        killed.end(status: 143, stderr: "")
        #expect(killed.outcome == .failed("The sign-in ended without a result."))
        #expect(WarpGateAccount.of(signedIn: false, signedInAt: nil, run: killed)?.buttons == [.tryAgain])
        // warp-gate's own text on stderr (it can hold the sign-in address)
        // is never shown: only the sentence.
        var leaky = WarpGateSignInRun(action: .login, service: "s")
        leaky.end(status: 1, stderr: "     https://auth.example.test/authorize?client_id=fake-client\nboom\n")
        #expect(leaky.outcome == .failed("The sign-in ended without a result."))
        // A failure already reported when Cancel came wins: the state line says so.
        var failedFirst = WarpGateSignInRun(action: .login, service: "s")
        failedFirst.cancelling = true
        failedFirst.apply(.state(WarpGateSignInResult(state: WarpGateSignInResult.notSignedIn, service: "s")))
        failedFirst.end(status: 1, stderr: "")
        #expect(failedFirst.outcome == .failed(nil))
        // swe's own refusals keep their words.
        var usage = WarpGateSignInRun(action: .login, service: "s")
        usage.end(status: 1, stderr: "Usage: swe mcp gateway login <id> [--no-browser] [--json|--events]\n")
        #expect(usage.outcome == .failed("Usage: swe mcp gateway login <id> [--no-browser] [--json|--events]"))
    }

    /// The review's proofs (G37 final review): a failed or stopped "Sign
    /// in again" on a signed-in service, and odd splitter input.
    @Test func aFailedSignInAgainSaysStillSignedInAndKeepsSignOut() throws {
        let failed = try Self.replay("swe-mcp-gateway-login-events-failed")
        let account = try #require(WarpGateAccount.of(signedIn: true, signedInAt: 1765000000, run: failed))
        #expect(account.headline == "Still signed in" && account.tone == .success)
        #expect(account.detail() == "the sign-in server answered 400: invalid_client")
        #expect(account.buttons == [.tryAgain, .signOut])
        #expect(account.steps == failed.steps)
        var stopped = WarpGateSignInRun(action: .login, service: "pd__wispr")
        stopped.apply(.state(WarpGateSignInResult(state: WarpGateSignInResult.stopped, service: "pd__wispr")))
        let kept = try #require(WarpGateAccount.of(signedIn: true, signedInAt: nil, run: stopped))
        #expect(kept.headline == "Still signed in")
        #expect(kept.detail() == "The new sign-in was stopped.")
        #expect(kept.buttons.contains(.signOut))
    }

    /// A declared sign-in or sign-out written onto the row before the
    /// list is read again carries its date (or drops it).
    @Test func aDeclaredChangeOnTheRowCarriesItsDate() {
        let out = WarpGateService(id: "s", title: "S", category: "productivity", source: "builtin", signedIn: false)
        #expect(out.withSignedIn(true, at: 1765000000).signedInAt == 1765000000)
        let since = out.withSignedIn(true, at: 1700000000)
        #expect(since.withSignedIn(true).signedInAt == 1700000000)
        #expect(since.withSignedIn(false, at: 1765000000).signedInAt == nil)
        #expect(since.withSignedIn(false).signedIn == false)
        // warp-gate's "not signed in" error goes with a confirmed sign-in;
        // another error stays.
        let stuck = WarpGateService(id: "s", title: "S", category: "productivity", source: "builtin",
                                    state: "error", error: "not signed in: run warp-gate login s", signedIn: false)
        #expect(stuck.withSignedIn(true).error == nil && stuck.withSignedIn(true).state == "idle")
        let broken = WarpGateService(id: "s", title: "S", category: "productivity", source: "builtin",
                                     state: "error", error: "exited with status 1", signedIn: false)
        #expect(broken.withSignedIn(true).error == "exited with status 1")
    }

    @Test func aTimeoutThatIsNotPositiveIsNone() throws {
        var run = WarpGateSignInRun(action: .login, service: "s")
        run.apply(.start(action: "login", service: "s",
                         steps: [WarpGateSignInStep(id: "browser", n: 1, title: "Sign in in your browser")]))
        run.apply(.step(id: "browser", n: 1, status: .waiting, detail: nil), uptime: 0)
        run.apply(.url(try #require(URL(string: "https://a.test/x")), timeoutSeconds: Int.min), uptime: 0)
        #expect(run.browserWaiting)
        #expect(run.timeoutSeconds == nil && run.secondsLeft(uptime: 5) == nil)
        var huge = run
        huge.apply(.url(try #require(URL(string: "https://a.test/x")), timeoutSeconds: Int.max), uptime: 0)
        #expect(huge.secondsLeft(uptime: 1e300) == 0)
    }

    @Test func theSplitterAndParserTakeOddInput() {
        let text = #"{"event": "step", "id": "save", "n": 4, "status": "done", "detail": ""}"# + "\r\n"
            + #"{"event": "url", "url": "https://a.test/x", "timeout_s": 300}"#
        let splitter = LineSplitter()
        var lines: [String] = []
        for byte in Data(text.utf8) { splitter.feed(Data([byte])) { lines.append($0) } }
        splitter.finish { lines.append($0) }
        #expect(lines.count == 2)
        #expect(lines.compactMap(WarpGateSignInEvent.parse).count == 2)
        var bad = Data(#"{"event": "step", "id": "save", "n": 4, "status": "failed", "detail": "x"#.utf8)
        bad.append(contentsOf: [0xFF, 0xFE])
        bad.append(contentsOf: Array(#""}"#.utf8))
        if case .step(_, _, _, let detail)? = WarpGateSignInEvent.parse(String(decoding: bad, as: UTF8.self)) {
            #expect(detail?.hasPrefix("x") == true)
        } else {
            Issue.record("invalid UTF-8 cost the event")
        }
    }

    @Test func aStepLinesEmptyDetailIsNoDetailAndStoppedIsAStatus() {
        #expect(WarpGateSignInEvent.parse(#"{"event": "step", "id": "save", "n": 4, "status": "done", "detail": ""}"#)
                == .step(id: "save", n: 4, status: .done, detail: nil))
        #expect(WarpGateSignInEvent.parse(
            #"{"event": "step", "id": "browser", "n": 3, "status": "stopped", "detail": "stopped by SIGINT"}"#)
                == .step(id: "browser", n: 3, status: .stopped, detail: "stopped by SIGINT"))
    }

    // MARK: A run

    @Test func aReplayedSignInEndsSignedInWithEveryStepDone() throws {
        let run = try Self.replay("swe-mcp-gateway-login-events")
        #expect(run.outcome == .signedIn)
        #expect(run.ended && !run.browserWaiting)
        #expect(run.steps.map(\.status) == [.done, .done, .done, .done, .done, .done, .done])
        try #require(run.steps.count == 7)
        #expect(run.steps[0].detail == "auth.example.test")
        #expect(run.secondsLeft() == nil)
    }

    @Test func aFailedStepIsTheReason() throws {
        let run = try Self.replay("swe-mcp-gateway-login-events-failed")
        #expect(run.outcome == .failed("the sign-in server answered 400: invalid_client"))
        #expect(run.steps.map(\.status) == [.done, .done, .failed, .skipped, .skipped, .skipped, .skipped])
        // A skipped step after a failure has no detail.
        try #require(run.steps.count == 7)
        #expect(run.steps[3].detail == nil)
    }

    @Test func aSignOutReplays() throws {
        let run = try Self.replay("swe-mcp-gateway-logout-events", action: .logout)
        #expect(run.outcome == .signedOut)
        #expect(run.steps.map(\.id) == ["revoke", "delete", "reload"])
    }

    @Test func theBrowserClockCountsDownFromTheURL() throws {
        var run = WarpGateSignInRun(action: .login, service: "pd__wispr")
        let lines = try Self.lines("swe-mcp-gateway-login-events")
        let start: TimeInterval = 1000
        // Up to the url event: the browser step waits.
        for line in lines.prefix(5) { run.apply(try #require(WarpGateSignInEvent.parse(line)), uptime: start) }
        #expect(run.browserWaiting)
        #expect(run.secondsLeft(uptime: start) == 300)
        #expect(run.secondsLeft(uptime: start + 61.5) == 239)
        #expect(run.secondsLeft(uptime: start + 400) == 0)
        #expect(WarpGateSignInRun.clock(238) == "3:58 left")
        #expect(WarpGateSignInRun.clock(5) == "0:05 left")
        #expect(run.outcome == .running)
        // The browser step done: nothing waits.
        run.apply(.step(id: "browser", n: 3, status: .done, detail: nil), uptime: start)
        #expect(!run.browserWaiting && run.secondsLeft(uptime: start) == nil)
    }

    @Test func aRunWithNoDeclaredStateSaysWhy() throws {
        var silent = WarpGateSignInRun(action: .login, service: "pd__wispr")
        silent.end(status: 1, stderr: "")
        #expect(silent.outcome == .failed("The sign-in ended without a result."))

        var refused = WarpGateSignInRun(action: .logout, service: "pd__wispr")
        refused.end(status: 1, stderr: "\u{1B}[31mthe warp-gate on PATH does not take --events for `logout`: update warp-gate\u{1B}[0m\n")
        #expect(refused.outcome == .failed("the warp-gate on PATH does not take --events for `logout`: update warp-gate"))

        var missing = WarpGateSignInRun(action: .login, service: "pd__wispr")
        missing.end(status: 127, stderr: "env: swe: No such file or directory\n")
        #expect(missing.outcome == .failed(SweError.notInstalled("swe").localizedDescription))

        // A declared state wins over whatever came after.
        var declared = try Self.replay("swe-mcp-gateway-login-events")
        declared.end(status: 1, stderr: "late")
        declared.fail("later")
        #expect(declared.outcome == .signedIn)
        // Nothing changes a run that is over.
        declared.apply(.step(id: "check", n: 7, status: .failed, detail: "x"))
        #expect(declared.steps.last?.status == .done)
    }

    // MARK: The Account section: every row state against every run state

    /// Each kind of run the section can be handed.
    static func runs() throws -> [(String, WarpGateSignInRun?)] {
        var waiting = WarpGateSignInRun(action: .login, service: "pd__wispr")
        for line in try lines("swe-mcp-gateway-login-events").prefix(5) {
            waiting.apply(try #require(WarpGateSignInEvent.parse(line)))
        }
        let firstIn = try #require(lines("swe-mcp-gateway-login-events").first)
        let firstOut = try #require(lines("swe-mcp-gateway-logout-events").first)
        var starting = WarpGateSignInRun(action: .login, service: "pd__wispr")
        starting.apply(try #require(WarpGateSignInEvent.parse(firstIn)))
        var signingOut = WarpGateSignInRun(action: .logout, service: "pd__wispr")
        signingOut.apply(try #require(WarpGateSignInEvent.parse(firstOut)))
        func declared(_ action: WarpGateSignInAction, _ state: String, signedInAt: Int? = nil) -> WarpGateSignInRun {
            var run = WarpGateSignInRun(action: action, service: "pd__wispr")
            run.apply(.state(WarpGateSignInResult(state: state, service: "pd__wispr",
                                                  lines: ["No sign-in was saved."], signedInAt: signedInAt)))
            return run
        }
        var broken = WarpGateSignInRun(action: .login, service: "pd__wispr")
        broken.end(status: 1, stderr: "warp-gate is not on PATH")
        return [
            ("none", nil),
            ("starting", starting),
            ("waiting", waiting),
            ("signing-out", signingOut),
            ("signed-in", declared(.login, WarpGateSignInResult.signedIn, signedInAt: 1765000000)),
            ("signed-in-no-date", declared(.login, WarpGateSignInResult.signedIn)),
            ("signed-out", declared(.logout, WarpGateSignInResult.signedOut)),
            ("not-needed", declared(.login, WarpGateSignInResult.noSignInNeeded)),
            ("stopped-login", declared(.login, WarpGateSignInResult.stopped)),
            ("stopped-logout", declared(.logout, WarpGateSignInResult.stopped)),
            ("failed", try replay("swe-mcp-gateway-login-events-failed")),
            ("incomplete", declared(.logout, WarpGateSignInResult.signOutIncomplete)),
            ("broken", broken),
        ]
    }

    @Test func theAccountStateMatrix() throws {
        let rows: [Bool?] = [nil, false, true]
        let dates: [Int?] = [nil, 1764000000]
        var seen = 0
        for (name, run) in try Self.runs() {
            for signedIn in rows {
                for at in dates {
                    let account = WarpGateAccount.of(signedIn: signedIn, signedInAt: at, run: run)
                    let label = "\(name) row=\(String(describing: signedIn)) at=\(String(describing: at))"
                    seen += 1
                    guard let run else {
                        // No run: the row decides, and a row with no
                        // sign-in has no Account section at all.
                        switch signedIn {
                        case nil: #expect(account == nil, "\(label)")
                        case false?:
                            #expect(account == .notSignedIn, "\(label)")
                            #expect(account?.buttons == [.signIn] && account?.tone == .warning, "\(label)")
                        case true?:
                            #expect(account == .signedIn(since: at.map { Date(timeIntervalSince1970: TimeInterval($0)) }),
                                    "\(label)")
                            #expect(account?.buttons == [.signInAgain, .signOut] && account?.tone == .success, "\(label)")
                        }
                        continue
                    }
                    // A run always wins over the row.
                    let shown = try #require(account, "\(label)")
                    switch run.outcome {
                    case .running:
                        #expect(shown == .running(run), "\(label)")
                        #expect(shown.buttons.last == .cancel, "\(label)")
                        #expect(shown.buttons.contains(.openPage) == run.browserWaiting, "\(label)")
                        #expect(shown.headline == (run.action == .login ? "Signing in" : "Signing out"), "\(label)")
                        #expect(shown.steps == run.steps, "\(label)")
                    case .signedIn:
                        let since = (run.result?.signedInAt ?? at).map { Date(timeIntervalSince1970: TimeInterval($0)) }
                        #expect(shown == .signedIn(since: since), "\(label)")
                        #expect(shown.buttons == [.signInAgain, .signOut], "\(label)")
                    case .signedOut:
                        #expect(shown == .notSignedIn, "\(label)")
                    case .noSignInNeeded:
                        #expect(shown == .notNeeded && shown.buttons.isEmpty, "\(label)")
                    case .stopped where signedIn == true, .failed where signedIn == true:
                        // The row decides: the earlier sign-in stands, and
                        // the run gives the reason and its steps.
                        #expect(shown == .kept(run, since: at.map { Date(timeIntervalSince1970: TimeInterval($0)) }),
                                "\(label)")
                        #expect(shown.headline == "Still signed in" && shown.tone == .success, "\(label)")
                        #expect(shown.buttons == (run.action == .login ? [.tryAgain, .signOut] : [.tryAgain]),
                                "\(label)")
                        #expect(shown.detail() != nil && shown.steps == run.steps, "\(label)")
                    case .stopped:
                        #expect(shown == .ended(run), "\(label)")
                        #expect(shown.headline == "Stopped" && shown.tone == .neutral, "\(label)")
                        #expect(shown.buttons == (run.action == .login ? [.signIn] : [.signOut]), "\(label)")
                    case .failed(let reason):
                        #expect(shown == .ended(run), "\(label)")
                        #expect(shown.tone == .danger && shown.buttons == [.tryAgain], "\(label)")
                        #expect(shown.detail() == reason && reason != nil, "\(label)")
                    }
                }
            }
        }
        #expect(seen == 13 * 3 * 2)
    }

    @Test func theAccountWords() throws {
        let runs = Dictionary(uniqueKeysWithValues: try Self.runs().compactMap { name, run in run.map { (name, $0) } })
        let posix = Locale(identifier: "en_US_POSIX")
        let utc = TimeZone(identifier: "UTC")!
        #expect(WarpGateAccount.signedIn(since: Date(timeIntervalSince1970: 1765584000))
            .detail(locale: posix, timeZone: utc) == "since Dec 13, 2025 · refreshes on its own")
        #expect(WarpGateAccount.signedIn(since: nil).detail() == "Refreshes on its own")
        #expect(WarpGateAccount.notSignedIn.headline == "Not signed in")
        #expect(WarpGateAccount.ended(runs["failed"]!).headline == "Not signed in")
        #expect(WarpGateAccount.ended(runs["incomplete"]!).headline == "Sign-out incomplete")
        #expect(WarpGateAccount.ended(runs["broken"]!).detail() == "warp-gate is not on PATH")
        #expect(WarpGateAccount.ended(runs["stopped-login"]!).detail() == "The sign-in was stopped. No sign-in was saved.")
        #expect(WarpGateAccount.Button.openPage.title == "Open the page again")
        #expect(WarpGateAccount.caption.contains("~/.warp-gate/oauth"))
    }

    // MARK: The board's sign-in filter

    static let oauth = WarpGateService(id: "pd__wispr", title: "Wispr Flow", signedIn: true, kind: "hosted",
                                       auth: "oauth", developer: "Wispr", host: "api.wisprflow.ai")
    static let unsigned = WarpGateService(id: "pd__linear", title: "Linear", signedIn: false)
    static let keyed = WarpGateService(id: "dv__github", title: "GitHub",
                                       keys: [.init(name: "MCP_GITHUB_TOKEN", saved: true)])
    static let plain = WarpGateService(id: "so__hn", title: "Hacker News")
    static let keyAuth = WarpGateService(id: "pd__exa", title: "Exa", kind: "hosted", auth: "key")
    static let offOauth = WarpGateService(id: "pd__notion", title: "Notion", on: false, signedIn: false)
    static let perHarness = WarpGateService(id: "dv__playwright", on: false, gateable: false, whyNot: "stateful")

    static let entries = [
        WarpGateCatalogueEntry(id: "pd__granola", title: "Granola", addable: true, whyNot: nil,
                               kind: "hosted", auth: "oauth", developer: "Granola"),
        WarpGateCatalogueEntry(id: "pd__context7", title: "Context7", addable: true, whyNot: nil,
                               kind: "hosted", auth: "none", developer: "Upstash"),
        WarpGateCatalogueEntry(id: "pd__brave", title: "Brave Search", addable: true, whyNot: nil,
                               kind: "hosted", auth: "key"),
        WarpGateCatalogueEntry(id: "so__reddit", title: "Reddit", addable: true, whyNot: nil, kind: "built"),
    ]

    @Test func everyServiceAndEntryHasOneKind() {
        #expect(WarpGateSignInKind.of(Self.oauth) == .browser)
        #expect(WarpGateSignInKind.of(Self.unsigned) == .browser)
        #expect(WarpGateSignInKind.of(Self.keyed) == .key)
        #expect(WarpGateSignInKind.of(Self.keyAuth) == .key)
        #expect(WarpGateSignInKind.of(Self.plain) == WarpGateSignInKind.none)
        #expect(Self.entries.map(WarpGateSignInKind.of) == [.browser, WarpGateSignInKind.none, .key, nil])
    }

    @Test func theFilterMatrix() {
        let kinds: [WarpGateSignInKind?] = [.browser, .key, WarpGateSignInKind.none, nil]
        for filter in WarpGateSignInFilter.allCases {
            for kind in kinds {
                let expected = filter == .any || (kind.map { $0.rawValue == filter.rawValue } ?? false)
                #expect(filter.matches(kind) == expected, "\(filter) \(String(describing: kind))")
            }
        }
        #expect(WarpGateSignInFilter.allCases.map(\.title) == ["Any sign-in", "Browser sign-in", "Key", "None"])
    }

    @Test func theFilterNarrowsEveryRegionAndKeepsTheTotal() {
        let services = WarpGateServices(services: [Self.oauth, Self.unsigned, Self.keyed, Self.plain, Self.keyAuth,
                                                   Self.offOauth, Self.perHarness],
                                        catalogue: Self.entries)
        let any = WarpGateBoard.make(services)
        #expect(any.shown == any.total && any.total == 11)
        for filter in WarpGateSignInFilter.allCases {
            let board = WarpGateBoard.make(services, signIn: filter)
            #expect(board.total == 11, "\(filter)")
            #expect(board.on.allSatisfy { filter.matches(WarpGateSignInKind.of($0)) }, "\(filter)")
            #expect(board.available.allSatisfy { filter.matches(WarpGateSignInKind.of($0)) }, "\(filter)")
            #expect(board.perHarness.allSatisfy { filter.matches(WarpGateSignInKind.of($0)) }, "\(filter)")
            #expect(board.catalogue.allSatisfy { filter.matches(WarpGateSignInKind.of($0)) }, "\(filter)")
        }
        let browser = WarpGateBoard.make(services, signIn: .browser)
        #expect(browser.on.map(\.id) == ["pd__linear", "pd__wispr"])
        #expect(browser.available.map(\.id) == ["pd__notion"])
        #expect(browser.catalogue.map(\.id) == ["pd__granola"])
        #expect(browser.perHarness.isEmpty)
        let none = WarpGateBoard.make(services, signIn: .none)
        #expect(none.on.map(\.id) == ["so__hn"])
        #expect(none.perHarness.map(\.id) == ["dv__playwright"])
        #expect(none.catalogue.map(\.id) == ["pd__context7"])
        // With the category and the search: all three apply.
        #expect(WarpGateBoard.make(services, query: "granola", signIn: .key).isEmpty)
        // The developer is searchable on a catalogue entry.
        #expect(WarpGateBoard.make(services, query: "upstash").catalogue.map(\.id) == ["pd__context7"])
    }

    // MARK: Card lines

    @Test func catalogueLines() {
        let lines = Self.entries.map(WarpGateCatalogueLine.of)
        #expect(lines.map(\.detail) == ["Hosted by Granola · browser sign-in", "Hosted by Upstash · no sign-in",
                                        "Hosted by the vendor · needs a key", "Other"])
        #expect(lines.map(\.action) == ["Sign in", "Add", "Add", "Add"])
        #expect(lines.map(\.signsIn) == [true, false, false, false])
    }

    @Test func serviceCardLines() {
        #expect(WarpGateCardLine.of(Self.oauth) == WarpGateCardLine(text: "Tools not listed yet · signed in", keyNames: []))
        let counted = WarpGateService(id: "pd__wispr", tools: 25, signedIn: true)
        #expect(WarpGateCardLine.of(counted).text == "25 tools · signed in")
        let line = WarpGateCardLine.of(Self.unsigned)
        #expect(line.text == "Not signed in" && line.warning && line.keyNames.isEmpty)
        #expect(Self.unsigned.needsSignIn && !Self.oauth.needsSignIn && !Self.plain.needsSignIn)
        // A service warp-gate signs no one in to reads as before.
        #expect(WarpGateCardLine.of(Self.plain) == WarpGateCardLine(text: "Tools not listed yet · no key needed", keyNames: []))
        #expect(!WarpGateCardLine.of(Self.plain).warning)
        #expect(WarpGateCardLine.of(WarpGateService(id: "x", keys: [.init(name: "K", saved: false)])).warning)
    }

    // MARK: Tools and Information

    @Test func permissionsReadWarpGatesDefaults() {
        #expect(Self.plain.permission(.reads) == .allow)
        #expect(Self.plain.permission(.writes) == .ask)
        let set = WarpGateService(id: "x", reads: "off", writes: "allow")
        #expect(set.permission(.reads) == .off && set.permission(.writes) == .allow)
        #expect(WarpGateService(id: "x", reads: "sometimes").permission(.reads) == .allow)
        #expect(WarpGatePermission.allCases.map(\.title) == ["Always allow", "Ask first", "Off"])
        let tools = [WarpGateTools.Tool(name: "list", readOnly: true), WarpGateTools.Tool(name: "post"),
                     WarpGateTools.Tool(name: "get", readOnly: true)]
        #expect(WarpGateToolKind.reads.tools(tools).map(\.name) == ["list", "get"])
        #expect(WarpGateToolKind.writes.tools(tools).map(\.name) == ["post"])
    }

    @Test func information() {
        let hosted = WarpGateInformation.of(WarpGateService(id: "pd__wispr", source: "builtin", kind: "hosted",
                                                            developer: "Wispr", homepage: "https://www.wisprflow.ai",
                                                            host: "api.wisprflow.ai"))
        #expect(hosted == WarpGateInformation(developer: "Wispr", homepage: URL(string: "https://www.wisprflow.ai"),
                                              reachedAt: "api.wisprflow.ai", runs: WarpGateInformation.hosted))
        #expect(hosted.homepageText == "wisprflow.ai")
        // An older warp-gate sends no kind: a URL entry reads as hosted.
        #expect(WarpGateInformation.of(WarpGateService(id: "web", host: "mcp.example.com")).runs
                == "Hosted by the vendor, through warp-gate")
        #expect(WarpGateInformation.of(WarpGateService(id: "so__hn", source: "builtin")).runs == "Built in")
        #expect(WarpGateInformation.of(Self.plain).runs == "Custom")
        // Only a web address is a link.
        #expect(WarpGateInformation.of(WarpGateService(id: "x", homepage: "file:///etc")).homepage == nil)
        #expect(WarpGateInformation.of(WarpGateService(id: "x", developer: "")).developer == nil)
    }

    @Test func newRowFieldsDecodeAndAnOldRowStillDoes() throws {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let new = try decoder.decode(WarpGateService.self, from: Data(#"""
            {"id": "pd__wispr", "on": true, "reads": "ask", "writes": "off", "signed_in": true,
             "signed_in_at": 1765584000, "kind": "hosted", "auth": "oauth", "developer": "Wispr",
             "homepage": "https://wisprflow.ai", "host": "api.wisprflow.ai"}
            """#.utf8))
        #expect(new.reads == "ask" && new.writes == "off" && new.signedIn == true && new.signedInAt == 1765584000)
        #expect(new.kind == "hosted" && new.auth == "oauth" && new.developer == "Wispr" && new.host == "api.wisprflow.ai")
        // A field in a shape this app does not expect reads as absent.
        let odd = try decoder.decode(WarpGateService.self, from: Data(#"""
            {"id": "x", "signed_in": "yes", "signed_in_at": "today", "developer": 3}
            """#.utf8))
        #expect(odd.signedIn == nil && odd.signedInAt == nil && odd.developer == nil)
        let entry = try decoder.decode(WarpGateCatalogueEntry.self, from: Data(#"""
            {"id": "pd__granola", "kind": "hosted", "auth": "oauth", "developer": "Granola", "homepage": null}
            """#.utf8))
        #expect(entry.kind == "hosted" && entry.auth == "oauth" && entry.developer == "Granola" && entry.homepage == nil)
        // A row kept out of the gate keeps its sign-in.
        #expect(Self.unsigned.stayingPerHarness(because: "url").signedIn == false)
    }

    @Test func theServicesFixtureStillDecodes() async throws {
        let runner = FakeRunner(.init(status: 0, stdout: try fixture("swe-mcp-gateway-services"), stderr: ""))
        let services = try await SweClient(runner: runner).gatewayServices()
        #expect(!services.services.isEmpty)
        #expect(services.services.allSatisfy { $0.signedIn == nil })
    }
}

// MARK: - The model, with a stand-in for the streaming swe

/// Replays event lines for `login`/`logout` and answers every other call
/// from rules. With `hold`, it stops after the url event until Cancel,
/// then answers the way warp-gate does: the step stopped, state stopped,
/// exit 130.
final class SignInRunner: CommandRunning, StreamingCommandRunning, @unchecked Sendable {
    private let lock = NSLock()
    private let scripted: ScriptedRunner
    private let lines: [String]
    private let status: Int32
    private let stderr: String
    private let hold: Bool
    /// Holds after the last line, before the process "exits", until
    /// `release()`: a run whose state line is in and whose process is not.
    var holdEnd = false
    private var ending: CheckedContinuation<Void, Never>?
    private var released = false

    func release() {
        let resume = lock.withLock { () -> CheckedContinuation<Void, Never>? in
            released = true
            defer { ending = nil }
            return ending
        }
        resume?.resume()
    }

    private func waitForRelease() async {
        guard holdEnd else { return }
        await withCheckedContinuation { continuation in
            let now = lock.withLock { () -> Bool in
                if released { return true }
                ending = continuation
                return false
            }
            if now { continuation.resume() }
        }
    }
    private var interrupted = false
    private var gaveUp = false

    private func giveUp() {
        let resume = lock.withLock { () -> CheckedContinuation<Void, Never>? in
            gaveUp = true
            defer { waiter = nil }
            return waiter
        }
        resume?.resume()
    }
    private var waiter: CheckedContinuation<Void, Never>?
    private(set) var streamed: [[String]] = []

    init(rules: [([String], CommandResult)], lines: [String], status: Int32 = 0, stderr: String = "",
         hold: Bool = false) {
        scripted = ScriptedRunner(rules)
        self.lines = lines
        self.status = status
        self.stderr = stderr
        self.hold = hold
    }

    var calls: [[String]] { scripted.calls }

    func run(_ arguments: [String]) async throws -> CommandResult {
        try await scripted.run(arguments)
    }

    private final class Handle: WarpGateInterruptible, @unchecked Sendable {
        let owner: SignInRunner
        init(_ owner: SignInRunner) { self.owner = owner }
        func interrupt() { owner.interrupt() }
    }

    func interrupt() {
        let resume = lock.withLock { () -> CheckedContinuation<Void, Never>? in
            interrupted = true
            defer { waiter = nil }
            return waiter
        }
        resume?.resume()
    }

    func stream(_ arguments: [String], started: @escaping @Sendable (any WarpGateInterruptible) -> Void,
                line: @escaping @Sendable (String) -> Void) async throws -> CommandResult {
        lock.withLock { streamed.append(arguments) }
        started(Handle(self))
        for text in lines {
            line(text)
            if hold, text.contains(#""event": "url""#) {
                // Its own way out: a Cancel that never arrives ends the
                // stream as a failure after 10 s, not a hung suite.
                DispatchQueue.global().asyncAfter(deadline: .now() + 60) { self.giveUp() }
                await withCheckedContinuation { continuation in
                    let now = lock.withLock { () -> Bool in
                        if interrupted || gaveUp { return true }
                        waiter = continuation
                        return false
                    }
                    if now { continuation.resume() }
                }
                if lock.withLock({ gaveUp && !interrupted }) {
                    return CommandResult(status: 99, stdout: Data(), stderr: "no Cancel arrived")
                }
                line(#"{"event": "step", "id": "browser", "n": 3, "status": "stopped", "detail": "stopped by SIGINT"}"#)
                line(#"{"event": "state", "data": {"state": "stopped", "service": "pd__wispr", "steps": [], "lines": ["No sign-in was saved."]}}"#)
                await waitForRelease()
                return CommandResult(status: 130, stdout: Data(), stderr: "")
            }
        }
        return CommandResult(status: status, stdout: Data(), stderr: stderr)
    }
}

@Suite @MainActor struct WarpGateSignInModelTests {
    private static let status = #"""
        {"schema": 1, "data": {"enabled": true, "port": 8478, "mode": "single", "endpoint": "http://127.0.0.1:8478/mcp",
         "binary": "/usr/local/bin/warp-gate", "installed": true, "reachable": true, "error": null, "servers": []}}
        """#
    private static func services(signedIn: Bool) -> String {
        #"""
        {"schema": 1, "data": {"endpoint": "http://127.0.0.1:8478/mcp", "mode": "single", "reachable": true,
         "services": [{"id": "pd__wispr", "title": "Wispr Flow", "on": true, "signed_in": \#(signedIn),
                       "host": "api.wisprflow.ai", "reads": "allow", "writes": "ask"}],
         "catalogue": [], "connected": []}}
        """#
    }
    private static func ok(_ text: String) -> CommandResult { CommandResult(status: 0, stdout: Data(text.utf8), stderr: "") }

    private func rules(signedIn: Bool) -> [([String], CommandResult)] {
        [(["mcp", "gateway", "status"], Self.ok(Self.status)),
         (["mcp", "gateway", "services"], Self.ok(Self.services(signedIn: signedIn)))]
    }

    @Test func aSignInFollowsTheStreamThenReadsTheServicesAgain() async throws {
        let runner = SignInRunner(rules: rules(signedIn: true),
                                  lines: try WarpGateSignInTests.lines("swe-mcp-gateway-login-events"))
        let model = WarpGateModel()
        await model.signIn("pd__wispr", swe: SweClient(runner: runner))
        #expect(runner.streamed == [["mcp", "gateway", "login", "pd__wispr", "--events"]])
        let run = try #require(model.signIns["pd__wispr"])
        #expect(run.outcome == .signedIn)
        #expect(model.signingIn == nil)
        #expect(runner.calls == [["mcp", "gateway", "status", "--json"], ["mcp", "gateway", "services", "--json"]])
        #expect(model.services?.services.first?.signedIn == true)
        let row = try #require(model.services?.services.first)
        #expect(WarpGateAccount.of(signedIn: row.signedIn, signedInAt: row.signedInAt, run: run)
                == .signedIn(since: Date(timeIntervalSince1970: 1765584000)))
        model.clearSignIn("pd__wispr")
        #expect(model.signIns.isEmpty)
    }

    @Test func cancelEndsTheRunStoppedAndSaysSo() async throws {
        let runner = SignInRunner(rules: rules(signedIn: false),
                                  lines: try WarpGateSignInTests.lines("swe-mcp-gateway-login-events"), hold: true)
        let model = WarpGateModel()
        let swe = SweClient(runner: runner)
        let running = Task { await model.signIn("pd__wispr", swe: swe) }
        // A Cancel that never comes (a failed check) still ends the fake.
        defer { runner.interrupt() }
        try #require(await observe { model.signIns["pd__wispr"]?.browserWaiting == true })
        #expect(model.signingIn == "pd__wispr")
        let waiting = try #require(model.signIns["pd__wispr"])
        #expect(WarpGateAccount.of(signedIn: false, signedInAt: nil, run: waiting)?.buttons == [.openPage, .cancel])
        // A second sign-in while one runs is refused, for another service in words.
        await model.signIn("pd__other", swe: swe)
        #expect(model.signIns["pd__other"]?.outcome == .failed("A sign-in for pd__wispr is still running. Try again when it is done."))
        model.cancelSignIn("pd__wispr")
        #expect(model.signIns["pd__wispr"]?.cancelling == true)
        await running.value
        let run = try #require(model.signIns["pd__wispr"])
        #expect(run.outcome == .stopped && !run.cancelling)
        #expect(run.steps.first { $0.id == "browser" }?.status == .stopped)
        #expect(WarpGateAccount.of(signedIn: false, signedInAt: nil, run: run)?.headline == "Stopped")
        #expect(runner.streamed.count == 1)
    }

    @Test func aRunnerThatCannotStreamSaysSo() async {
        let model = WarpGateModel()
        await model.signIn("pd__wispr", swe: SweClient(runner: ScriptedRunner([])))
        #expect(model.signIns["pd__wispr"]?.outcome == .failed("This build cannot follow a sign-in as it runs."))
    }

    @Test func aPermissionChangeOwesTheAllowRulesSyncWhileTheGatewayIsOn() async throws {
        let set = #"""
            {"schema": 1, "data": {"service": "pd__wispr", "expose": "on_demand", "reads": "ask", "writes": "ask",
             "changed": ["reads"], "sync": "swe mcp sync swe --all --gateway-only"}}
            """#
        let runner = ScriptedRunner(rules(signedIn: true) + [(["mcp", "gateway", "set"], Self.ok(set))])
        let model = WarpGateModel()
        let swe = SweClient(runner: runner)
        await model.load(swe: swe)
        let owed = try await model.setPermission("pd__wispr", kind: .reads, to: .ask, swe: swe)
        #expect(owed == .syncRules)
        #expect(model.owed == .syncRules)
        #expect(runner.calls.contains(["mcp", "gateway", "set", "pd__wispr", "--reads=ask", "--json"]))
        // Unchanged: nothing owed.
        runner.set(["mcp", "gateway", "set"], Self.ok(#"""
            {"schema": 1, "data": {"service": "pd__wispr", "expose": "on_demand", "reads": "ask", "writes": "off",
             "changed": [], "sync": null}}
            """#))
        let model2 = WarpGateModel()
        await model2.load(swe: swe)
        #expect(try await model2.setPermission("pd__wispr", kind: .writes, to: .off, swe: swe) == nil)
        #expect(model2.owed == nil)
    }

    @Test func aRunTheSheetLetGoOfIsNotShownAgain() async throws {
        let runner = SignInRunner(rules: rules(signedIn: false),
                                  lines: try WarpGateSignInTests.lines("swe-mcp-gateway-login-events"), hold: true)
        runner.holdEnd = true
        let model = WarpGateModel()
        let swe = SweClient(runner: runner)
        let running = Task { await model.signIn("pd__wispr", swe: swe) }
        // Every way out lets the fake go: a failed check must not leave
        // it parked.
        defer {
            runner.interrupt()
            runner.release()
        }
        try #require(await observe { model.signIns["pd__wispr"]?.browserWaiting == true })
        // Running: clearing it does nothing.
        model.clearSignIn("pd__wispr")
        #expect(model.signIns["pd__wispr"] != nil)
        model.cancelSignIn("pd__wispr")
        // The state line is in, the process not over yet.
        try #require(await observe { model.signIns["pd__wispr"]?.ended == true })
        #expect(model.signingIn == "pd__wispr")
        model.clearSignIn("pd__wispr")
        #expect(model.signIns["pd__wispr"] == nil)
        runner.release()
        let outcome = await running.value
        // The outcome comes back, and the record the sheet let go of stays gone.
        #expect(outcome == .stopped)
        #expect(model.signIns["pd__wispr"] == nil)
        #expect(model.signingIn == nil)
    }

    @Test func allowRuleChangesShowInThePreviewAndAnUnwritableFileKeepsTheDebt() async throws {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let target = try decoder.decode(McpSyncReport.Target.self, from: Data(#"""
            {"name": "claude", "added": [], "updated": [], "skipped": [], "pruned": [],
             "permissions": {"added": ["mcp__warp-gate__call_read_tool"], "removed": ["a", "b"],
                             "unwritable": "/Users/me/.claude/settings.json", "unindexed": []}}
            """#.utf8))
        #expect(target.permissions == .init(added: ["mcp__warp-gate__call_read_tool"], removed: ["a", "b"],
                                            unwritable: "/Users/me/.claude/settings.json"))
        let line = WarpGateSyncLine.of(target, dryRun: true)
        #expect(line.text == "Adds 1 allow rule; removes 2 allow rules; cannot write its allow rules in /Users/me/.claude/settings.json")
        #expect(line.changes)
        // A rules-only change is a change, and part of what confirm compares.
        #expect(target != McpSyncReport.Target(name: "claude"))
        // A service with no tool index still asks: the line says how to fix it.
        let unindexed = try decoder.decode(McpSyncReport.Target.self, from: Data(#"""
            {"name": "claude", "added": [], "updated": [], "skipped": [], "pruned": [],
             "permissions": {"added": [], "removed": [], "unwritable": null, "unindexed": ["pd__wispr"]}}
            """#.utf8))
        #expect(WarpGateSyncLine.of(unindexed, dryRun: true).text
                == "Still asks about pd__wispr's tools until they are listed (List again in the service, then sync again)")

        let set = #"""
            {"schema": 1, "data": {"service": "pd__wispr", "expose": "on_demand", "reads": "ask", "writes": "ask",
             "changed": ["reads"], "sync": "swe mcp sync swe --all --gateway-only"}}
            """#
        let report = #"""
            {"schema": 1, "data": {"source": "swe", "dry_run": DRY, "selected": [], "gateway_only": true,
             "targets": [{"name": "claude", "added": [], "updated": [], "skipped": [], "pruned": [],
                          "permissions": {"added": [], "removed": ["a"], "unwritable": "/Users/me/.claude/settings.json"}}]}}
            """#
        let runner = ScriptedRunner(rules(signedIn: true) + [
            (["mcp", "gateway", "set"], Self.ok(set)),
            (["mcp", "sync", "swe", "--all", "--gateway-only", "--dry-run"], Self.ok(report.replacingOccurrences(of: "DRY", with: "true"))),
            (["mcp", "sync", "swe", "--all", "--gateway-only"], Self.ok(report.replacingOccurrences(of: "DRY", with: "false"))),
        ])
        let model = WarpGateModel()
        let swe = SweClient(runner: runner)
        await model.load(swe: swe)
        #expect(try await model.setPermission("pd__wispr", kind: .reads, to: .ask, swe: swe) == .syncRules)
        let preview = try await model.preview(.syncRules, swe: swe)
        await #expect(throws: WarpGateFailure.self) {
            try await model.apply(.syncRules, approved: preview, swe: swe)
        }
        #expect(model.owed == .syncRules)
    }

    @Test func aLostSetReplyOwesTheRulesSyncWhateverTheLastRead() async throws {
        // The last read says the gateway is off; the set's reply is lost.
        let off = #"""
            {"schema": 1, "data": {"enabled": false, "port": 8478, "mode": "per_server", "endpoint": "http://127.0.0.1:8478/mcp",
             "binary": "/usr/local/bin/warp-gate", "installed": true, "reachable": false, "error": null, "servers": []}}
            """#
        let runner = ScriptedRunner([(["mcp", "gateway", "status"], Self.ok(off)),
                                     (["mcp", "gateway", "services"], Self.ok(Self.services(signedIn: true))),
                                     (["mcp", "gateway", "set"], CommandResult(status: 1, stdout: Data(), stderr: "timed out"))])
        let model = WarpGateModel()
        let swe = SweClient(runner: runner)
        await model.load(swe: swe)
        await #expect(throws: (any Error).self) {
            try await model.setPermission("pd__wispr", kind: .writes, to: .off, swe: swe)
        }
        #expect(model.owed == .syncRules)
    }

    @Test func aSignOutTheListCannotConfirmStillShows() async throws {
        let lines = try WarpGateSignInTests.lines("swe-mcp-gateway-logout-events")
        let runner = SignInRunner(rules: rules(signedIn: true), lines: lines)
        let model = WarpGateModel()
        let swe = SweClient(runner: runner)
        await model.load(swe: swe)
        #expect(model.services?.services.first?.signedIn == true)
        // The list read after the sign-out fails.
        let failing = SignInRunner(rules: [(["mcp", "gateway", "status"], Self.ok(Self.status)),
                                           (["mcp", "gateway", "services"], CommandResult(status: 1, stdout: Data(), stderr: "down"))],
                                   lines: lines)
        let outcome = await model.signIn("pd__wispr", action: .logout, swe: SweClient(runner: failing))
        #expect(outcome == .signedOut)
        #expect(model.servicesError != nil)
        #expect(model.services?.services.first?.signedIn == false)
    }

    @Test func aSignOutStillShowsWhenEvenTheStatusCannotBeRead() async throws {
        let lines = try WarpGateSignInTests.lines("swe-mcp-gateway-logout-events")
        let model = WarpGateModel()
        await model.load(swe: SweClient(runner: SignInRunner(rules: rules(signedIn: true), lines: lines)))
        let failing = SignInRunner(rules: [(["mcp", "gateway", "status"], CommandResult(status: 1, stdout: Data(), stderr: "down"))],
                                   lines: lines)
        #expect(await model.signIn("pd__wispr", action: .logout, swe: SweClient(runner: failing)) == .signedOut)
        #expect(model.statusError != nil)
        #expect(model.services?.services.first?.signedIn == false)
    }

    @Test func aSetThatNeverRanOwesNothingNew() async throws {
        let runner = ScriptedRunner(rules(signedIn: true) + [
            (["mcp", "gateway", "set"], CommandResult(status: 127, stdout: Data(), stderr: "env: swe: No such file or directory\n"))])
        let model = WarpGateModel()
        let swe = SweClient(runner: runner)
        await model.load(swe: swe)
        await #expect(throws: SweError.notInstalled("swe")) {
            try await model.setPermission("pd__wispr", kind: .reads, to: .off, swe: swe)
        }
        #expect(model.owed == nil)
    }

    @Test func addingASignInServiceSkipsTheSignInForTheSheetToRun() async throws {
        let added = #"""
            {"schema": 1, "data": {"id": "pd__granola", "source": "builtin", "on": true, "keys": [], "dir": null,
             "signed_in": false, "sync": "swe mcp sync swe --all --only=pd__granola --force"}}
            """#
        let runner = ScriptedRunner(rules(signedIn: false) + [(["mcp", "gateway", "add"], Self.ok(added))])
        let model = WarpGateModel()
        let swe = SweClient(runner: runner)
        _ = try await model.add("pd__granola", title: "Granola", noSignIn: true, swe: swe)
        #expect(runner.calls.first == ["mcp", "gateway", "add", "pd__granola", "--no-sign-in", "--json"])
        #expect(model.owed == .syncService(service: "pd__granola", title: "Granola"))
    }
}

/// The real runner against a stand-in swe: lines arrive while it runs,
/// and Cancel is a SIGINT to it that it answers before exiting.
@Suite struct WarpGateSignInProcessTests {
    @Test func streamsLinesAndInterruptsWithSIGINT() async throws {
        let folder = FileManager.default.temporaryDirectory.appending(path: "warp-gate-sign-in-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: folder) }
        let script = folder.appending(path: "swe")
        try #"""
            #!/bin/sh
            trap 'echo "{\"event\": \"state\", \"data\": {\"state\": \"stopped\", \"service\": \"pd__wispr\"}}"; exit 130' INT
            echo '{"event": "start", "action": "login", "service": "pd__wispr", "steps": [{"id": "browser", "n": 1, "title": "Sign in in your browser"}]}'
            printf '{"event": "url", "url": "https://auth.example.test/a", '
            echo '"timeout_s": 300}'
            i=0
            while [ $i -lt 400 ]; do sleep 0.05; i=$((i + 1)); done
            exit 3
            """#.write(to: script, atomically: true, encoding: .utf8)
        // Run as /bin/sh's argument, never executed itself; it ends on its
        // own after 20 s, which bounds the run if no SIGINT reaches it.
        var viaShell = ProcessRunner(executable: script.path, environment: ["PATH": "/usr/bin:/bin"])
        viaShell.interpreter = "/bin/sh"
        let runner = viaShell
        let seen = LineLog()
        let arrived = CountGate()
        let handle = HandleBox()
        let result = try await withThrowingTaskGroup(of: CommandResult?.self) { group in
            group.addTask {
                try await runner.stream(["mcp", "gateway", "login", "pd__wispr", "--events"],
                                        started: { handle.set($0) },
                                        line: { seen.add($0); Task { await arrived.bump() } })
            }
            group.addTask {
                // Two lines in: the url line is whole. A wait that times
                // out interrupts anyway, and the line count fails below.
                _ = await arrived.reach(2)
                handle.interrupt()
                return nil
            }
            var answer: CommandResult?
            for try await value in group { if let value { answer = value } }
            return answer
        }
        let lines = seen.all
        try #require(lines.count == 3)
        // The url line was written in two parts and arrives as one.
        #expect(WarpGateSignInEvent.parse(lines[1]) == .url(URL(string: "https://auth.example.test/a")!, timeoutSeconds: 300))
        #expect(lines.last.flatMap(WarpGateSignInEvent.parse).map { if case .state(let r) = $0 { r.state } else { "" } } == "stopped")
        #expect(result?.status == 130)
    }
}

extension WarpGateSignInProcessTests {
    /// Cancel pressed before swe starts: it never starts, and the run
    /// reads as stopped.
    @Test func cancelBeforeTheStartLaunchesNothing() async throws {
        let folder = FileManager.default.temporaryDirectory.appending(path: "warp-gate-early-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: folder) }
        let marker = folder.appending(path: "ran")
        let script = folder.appending(path: "swe")
        try "#!/bin/sh\ntouch '\(marker.path)'\n".write(to: script, atomically: true, encoding: .utf8)
        var viaShell = ProcessRunner(executable: script.path, environment: ["PATH": "/usr/bin:/bin"])
        viaShell.interpreter = "/bin/sh"
        let runner = viaShell
        let result = try await runner.stream(["mcp"], started: { $0.interrupt() }, line: { _ in })
        #expect(result.status == WarpGateSignInRun.stoppedStatus)
        #expect(!FileManager.default.fileExists(atPath: marker.path))
    }
}

private final class LineLog: @unchecked Sendable {
    private let lock = NSLock()
    private var lines: [String] = []
    func add(_ line: String) { lock.withLock { lines.append(line) } }
    var all: [String] { lock.withLock { lines } }
    var count: Int { lock.withLock { lines.count } }
}

private final class HandleBox: @unchecked Sendable {
    private let lock = NSLock()
    private var handle: (any WarpGateInterruptible)?
    func set(_ handle: any WarpGateInterruptible) { lock.withLock { self.handle = handle } }
    func interrupt() { lock.withLock { handle }?.interrupt() }
}
