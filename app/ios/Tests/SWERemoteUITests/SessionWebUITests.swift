import XCTest

/// G18: the new session view behind its flag, in the real app. The app
/// gets a hub in memory from debug launch arguments (`SessionWebLaunch`),
/// so nothing here pairs or touches the Keychain, and it writes what the
/// screen shows to a JSON file (`-sessionWebStateFile`) that the tests
/// read. They never poll the accessibility tree while a page loads: in G2
/// that stalled the page.
///
/// The first two tests need nothing running: their hub is a closed port.
/// The others need a live hub with a session, which
/// `python3 app/ios/script/session_web_check.py --device <simulator udid>`
/// starts on a throwaway HOME and
/// passes in as `SWE_UITEST_HUB`, `SWE_UITEST_CREDENTIAL` and
/// `SWE_UITEST_SESSION` (prefixed `TEST_RUNNER_` for xcodebuild); without
/// them they skip. Screenshots go to `SWE_SHOT_DIR` when it is set, named
/// with `SWE_SHOT_APPEARANCE` (light or dark), and are attached to the
/// result either way.
final class SessionWebUITests: XCTestCase {
    /// Nothing listens on the discard port: a refused connection at once.
    let closedHub = "http://127.0.0.1:9"
    let env = ProcessInfo.processInfo.environment
    var shotDir: URL? { env["SWE_SHOT_DIR"].map { URL(fileURLWithPath: $0) } }
    var appearance: String { env["SWE_SHOT_APPEARANCE"] ?? "light" }

    /// The app writes its state here (the simulator shares the Mac's file
    /// system).
    var stateFile: URL {
        (shotDir ?? FileManager.default.temporaryDirectory).appendingPathComponent("session-web-state.json")
    }

    struct LiveHub {
        var url: String
        var credential: String
        var session: String
    }

    var live: LiveHub? {
        guard let url = env["SWE_UITEST_HUB"], let credential = env["SWE_UITEST_CREDENTIAL"],
              let session = env["SWE_UITEST_SESSION"], !url.isEmpty, !session.isEmpty else { return nil }
        return LiveHub(url: url, credential: credential, session: session)
    }

    override func setUpWithError() throws {
        continueAfterFailure = false
        if let shotDir { try FileManager.default.createDirectory(at: shotDir, withIntermediateDirectories: true) }
    }

    // MARK: No hub needed

    func testWithTheFlagOffASessionOpensTheClassicChat() throws {
        let hub = live
        let app = launch(flag: false, hub: hub?.url ?? closedHub, credential: hub?.credential ?? "sk-test",
                         session: hub?.session ?? "claude:ui-test")
        let state = try waitForState(timeout: 30) { $0["route"] as? String == "classic" }
        XCTAssertEqual(state["key"] as? String, hub?.session ?? "claude:ui-test")
        // Give the chat a moment to load its transcript for the screenshot.
        Thread.sleep(forTimeInterval: hub == nil ? 1 : 4)
        XCTAssertFalse(app.webViews.firstMatch.exists)
        shot(app, "flag-off-classic-chat")
    }

    /// Kai's decision of 2026-12-07: a first launch with nothing cached and
    /// no hub is a native screen with the app's own words, a Try again, a
    /// retry by itself, and a link back to the classic chat.
    func testAFirstLaunchWithNothingCachedShowsTheNativeErrorScreen() throws {
        let app = launch(flag: true, hub: closedHub, session: "claude:ui-test", reset: true)
        let state = try waitForPhase("unreachable", timeout: 30)
        XCTAssertEqual(state["route"] as? String, "web")
        XCTAssertEqual(state["title"] as? String, "Can't reach the hub")
        XCTAssertEqual(state["detail"] as? String, "Check that Tailscale is on, then try again.")
        // The page settled: the screen is read once, not polled.
        XCTAssertTrue(app.staticTexts["Can't reach the hub"].exists)
        XCTAssertTrue(app.buttons["Try again"].exists)
        shot(app, "first-launch-error")
        // Still that screen after a few retries (5 s apart), never a blank page.
        let later = try waitForState(timeout: 15) {
            ($0["at"] as? Double ?? 0) > (state["at"] as? Double ?? 0) + 11
        }
        XCTAssertEqual(later["phase"] as? String, "unreachable")
        app.buttons["Open the classic chat"].tap()
        _ = try waitForState(timeout: 15) { $0["route"] as? String == "classic" }
    }

    // MARK: A live hub

    func testTheComposerSitsOnTheKeyboardWithNoFormBar() throws {
        let hub = try liveHub()
        let app = launch(flag: true, hub: hub.url, credential: hub.credential, session: hub.session)
        try waitForPhase("ready", timeout: 60)
        let state = try focusComposer(app)
        XCTAssertEqual(state["formBar"] as? String, "removed")
        XCTAssertFalse(formBarShows(app), "WebKit's form bar is on screen")
        if state["hardwareKeyboard"] as? Bool == true {
            // Only the bar would show, and it is gone: nothing covers the
            // composer, which keeps its place over the bottom safe area.
            XCTAssertEqual(state["keyboardInset"] as? Double, 0)
            shot(app, "hardware-keyboard")
        } else {
            let inset = try XCTUnwrap(state["keyboardInset"] as? Double)
            XCTAssertGreaterThan(inset, 200, "the keys' height, with no form bar on them")
            assertComposerClears(inset, state)
            shot(app, "keyboard-up")
        }
        assertFitsTheWidth(state)
        XCTAssertLessThanOrEqual(state["outerResets"] as? Int ?? 0, 2)
    }

    /// The fallback when the runtime workaround is gone: the bar stays and
    /// its height is counted (on the keys) or reserved (a hardware keyboard).
    func testAKeptFormBarIsCountedInTheLayout() throws {
        let hub = try liveHub()
        let app = launch(flag: true, hub: hub.url, credential: hub.credential, session: hub.session,
                         extra: ["-sessionWebKeepFormBar", "YES"])
        try waitForPhase("ready", timeout: 60)
        let state = try focusComposer(app)
        XCTAssertEqual(state["formBar"] as? String, "kept")
        // The same check sees the bar when it is there.
        XCTAssertTrue(formBarShows(app), "the kept form bar is not on screen")
        let inset = try XCTUnwrap(state["keyboardInset"] as? Double)
        let safe = state["safeBottom"] as? Double ?? 0
        if state["hardwareKeyboard"] as? Bool == true {
            XCTAssertGreaterThan(inset, safe, "the bar's height over the safe area")
            shot(app, "form-bar-kept-hardware-keyboard")
        } else {
            XCTAssertGreaterThan(inset, 200)
            shot(app, "form-bar-kept-keyboard-up")
        }
        assertComposerClears(inset, state)
        assertFitsTheWidth(state)
    }

    /// The page saved on one launch shows on the next when the hub can't be
    /// reached, under the native banner.
    func testAnOfflineRelaunchShowsTheSavedCopy() throws {
        let hub = try liveHub()
        var app = launch(flag: true, hub: hub.url, credential: hub.credential, session: hub.session)
        try waitForPhase("ready", timeout: 60)
        // Give the shell's cache writer a moment to put the files on disk.
        Thread.sleep(forTimeInterval: 3)
        app.terminate()
        app = launch(flag: true, hub: hub.url, credential: hub.credential, session: hub.session,
                     extra: ["-sessionWebOrigin", closedHub])
        let state = try waitForPhase("savedCopy", timeout: 60)
        XCTAssertEqual(state["route"] as? String, "web")
        XCTAssertTrue(app.buttons["Try again"].waitForExistence(timeout: 5))
        shot(app, "offline-relaunch-saved-copy")
    }

    // MARK: Helpers

    func liveHub() throws -> LiveHub {
        guard let live else {
            throw XCTSkip("no live hub: `python3 app/ios/script/session_web_check.py --device <simulator udid>` starts one and passes it in")
        }
        return live
    }

    func launch(flag: Bool, hub: String, credential: String = "sk-test", session: String,
                reset: Bool = false, extra: [String] = []) -> XCUIApplication {
        try? FileManager.default.removeItem(at: stateFile)
        let app = XCUIApplication()
        app.launchArguments = [
            "-sessionWebView", flag ? "YES" : "NO",
            "-sessionWebReset", reset ? "YES" : "NO",
            "-sessionWebStateFile", stateFile.path,
            "-uiTestHubURL", hub,
            "-uiTestCredential", credential,
            "-uiTestOpenSession", session,
        ] + extra
        app.launch()
        return app
    }

    func state() -> [String: Any]? {
        guard let data = try? Data(contentsOf: stateFile) else { return nil }
        return try? JSONSerialization.jsonObject(with: data) as? [String: Any]
    }

    /// Reads the state file until `condition` holds; fails the test with
    /// the last state read when the deadline passes first.
    @discardableResult
    func waitForState(timeout: TimeInterval, file: StaticString = #filePath, line: UInt = #line,
                      until condition: ([String: Any]) -> Bool) throws -> [String: Any] {
        let deadline = Date().addingTimeInterval(timeout)
        var last: [String: Any]?
        repeat {
            if let s = state() {
                last = s
                if condition(s) { return s }
            }
            Thread.sleep(forTimeInterval: 0.25)
        } while Date() < deadline
        guard let last else {
            XCTFail("the app wrote no state to \(stateFile.path) in \(Int(timeout)) s", file: file, line: line)
            return [:]
        }
        XCTFail("the condition never held in \(Int(timeout)) s; last state: \(last)", file: file, line: line)
        return last
    }

    @discardableResult
    func waitForPhase(_ phase: String, timeout: TimeInterval, file: StaticString = #filePath,
                      line: UInt = #line) throws -> [String: Any] {
        try waitForState(timeout: timeout, file: file, line: line) { $0["phase"] as? String == phase }
    }

    /// WebKit's form bar on screen: its Done button. Read once the layout
    /// settled, so it checks the bar itself, not the shell's own report.
    func formBarShows(_ app: XCUIApplication) -> Bool {
        app.buttons["Done"].exists
    }

    /// Taps the composer once the page is ready, and waits for the shell to
    /// settle on a layout: the keys' inset, or the hardware keyboard's.
    func focusComposer(_ app: XCUIApplication) throws -> [String: Any] {
        let composer = app.textViews["Message"]
        XCTAssertTrue(composer.waitForExistence(timeout: 20), "no composer in the page")
        composer.tap()
        // A fresh simulator's keyboard first shows a swipe-typing tip.
        let tip = app.buttons["Continue"]
        if tip.waitForExistence(timeout: 2) { tip.tap() }
        let state = try waitForState(timeout: 10) {
            ($0["keyboardInset"] as? Double ?? 0) > 0 || $0["hardwareKeyboard"] as? Bool == true
        }
        // Let the keys finish their animation before a screenshot.
        Thread.sleep(forTimeInterval: 1)
        return self.state() ?? state
    }

    /// The page's own numbers (`page` in the state): the composer ends
    /// above what the keyboard (or the kept bar) covers.
    func assertComposerClears(_ inset: Double, _ state: [String: Any]) {
        guard let page = state["page"] as? [String: Any],
              let bottom = page["composerBottom"] as? Double,
              let height = page["innerHeight"] as? Double else {
            return XCTFail("no page metrics in \(state)")
        }
        XCTAssertLessThanOrEqual(bottom, height - inset + 1, "the composer is under the keys: \(page)")
    }

    /// The page lays out at the screen's width: nothing pushes the document
    /// wider, which would cut its right edge off (the outer view never scrolls).
    func assertFitsTheWidth(_ state: [String: Any]) {
        guard let page = state["page"] as? [String: Any],
              let scroll = page["scrollWidth"] as? Double, let client = page["clientWidth"] as? Double else {
            return XCTFail("no page metrics in \(state)")
        }
        XCTAssertLessThanOrEqual(scroll, client + 1, "the page is wider than the screen: \(page)")
        XCTAssertEqual(page["viewportScale"] as? Double ?? 1, 1, accuracy: 0.01)
    }

    func shot(_ app: XCUIApplication, _ name: String) {
        let shot = XCUIScreen.main.screenshot()
        let attachment = XCTAttachment(screenshot: shot)
        attachment.name = "\(name)-\(appearance)"
        attachment.lifetime = .keepAlways
        add(attachment)
        if let shotDir {
            try? shot.pngRepresentation.write(to: shotDir.appendingPathComponent("\(name)-\(appearance).png"))
        }
    }
}
