import SessionWebShell
import WebKit
import XCTest
@testable import SWERemote

/// G18: the new session view behind its flag. The phases themselves are
/// the shared package's (`SessionWebPhaseTests`); these are the iPhone's
/// choices: where the page loads from, its words, its data, and WebKit's
/// form bar on a real web view.
@MainActor
final class SessionWebTests: XCTestCase {
    private func hub(_ address: String, credential: String = "sk-test") -> PairedHub {
        PairedHub(baseURL: URL(string: address)!,
                  credential: Credential(deviceId: "d1", credential: credential, name: nil))
    }

    func testTheFlagIsOffByDefault() {
        let defaults = UserDefaults(suiteName: "session-web-flag-test")!
        defaults.removePersistentDomain(forName: "session-web-flag-test")
        XCTAssertFalse(defaults.bool(forKey: SessionWebFlag.defaultsKey))
        XCTAssertEqual(SessionWebFlag.defaultsKey, "sessionWebView")
    }

    func testThePageLoadsFromTheHubsOriginWithItsCredential() {
        XCTAssertEqual(PhoneSessionWeb.target(for: hub("http://mac.tail1234.ts.net:8477")),
                       .hub(origin: URL(string: "http://mac.tail1234.ts.net:8477")!, credential: "sk-test"))
        // A trailing slash or a path is dropped, as HubClient drops it.
        XCTAssertEqual(PhoneSessionWeb.target(for: hub("https://mac.tail1234.ts.net:8477/some/path/")),
                       .hub(origin: URL(string: "https://mac.tail1234.ts.net:8477")!, credential: "sk-test"))
        XCTAssertEqual(PhoneSessionWeb.target(for: hub("http://100.64.0.7")),
                       .hub(origin: URL(string: "http://100.64.0.7")!, credential: "sk-test"))
        // An origin the endpoint accepts: the model builds one from it.
        XCTAssertNoThrow(try HubEndpoint(id: PhoneSessionWeb.endpointID,
                                         origin: PhoneSessionWeb.origin(of: URL(string: "http://mac:8477/")!)!))
    }

    func testNoHubOrABadAddressGivesNoTarget() {
        XCTAssertEqual(PhoneSessionWeb.target(for: nil), .unavailable(.notStarted))
        XCTAssertEqual(PhoneSessionWeb.target(for: hub("ftp://mac:8477")), .unavailable(.unreadable))
        XCTAssertEqual(PhoneSessionWeb.target(for: hub("mac:8477")), .unavailable(.unreadable))
    }

    func testTheOriginOverrideKeepsTheCredential() {
        let closed = URL(string: "http://127.0.0.1:9")!
        XCTAssertEqual(PhoneSessionWeb.target(for: hub("http://mac:8477"), originOverride: closed),
                       .hub(origin: closed, credential: "sk-test"))
    }

    func testEachHubHasItsOwnStoreAndCache() {
        let a = PhoneSessionWeb.dataStoreID(hubID: "http://a:8477")
        XCTAssertEqual(a, PhoneSessionWeb.dataStoreID(hubID: "http://a:8477"))
        XCTAssertNotEqual(a, PhoneSessionWeb.dataStoreID(hubID: "http://b:8477"))
        // Not the Mac's loopback store.
        XCTAssertNotEqual(a, HubEndpoint.dataStoreID(named: "mac-local:http://a:8477"))
        XCTAssertNotEqual(PhoneSessionWeb.cacheDirectory(hubID: "http://a:8477"),
                          PhoneSessionWeb.cacheDirectory(hubID: "http://b:8477"))
        XCTAssertTrue(PhoneSessionWeb.cacheDirectory(hubID: "http://a:8477").path.contains("/Caches/session-web/"))
    }

    /// Kai's words for a first launch with nothing cached (2026-12-07).
    func testAFirstLaunchThatCantReachTheHubSaysSo() {
        let screen = PhoneSessionWebWords.screen(.unreachable)
        XCTAssertEqual(screen?.title, "Can't reach the hub")
        XCTAssertEqual(screen?.detail, "Check that Tailscale is on, then try again.")
        XCTAssertEqual(screen?.detail, StateCard.unreachable(HubError.networkMessage) {}.message)
        XCTAssertTrue(SessionWebPhase.unreachable.retriesByItself)
        XCTAssertTrue(SessionWebPhase.unreachable.coversPage)
    }

    func testEveryCoveringPhaseHasWordsAndNoOtherDoes() {
        let phases: [SessionWebPhase] = [
            .unavailable(.notStarted), .unavailable(.notBound), .unavailable(.stopped), .unavailable(.unreadable),
            .loading, .ready, .savedCopy(savedAt: nil), .reconnecting, .unreachable, .refused, .notBuilt,
            .broken("The hub answered 500 for the session view."),
        ]
        for phase in phases {
            let words = PhoneSessionWebWords.screen(phase)
            if phase.coversPage, phase != .loading {
                XCTAssertNotNil(words, "\(phase) has no words")
                XCTAssertFalse(words!.title.isEmpty)
                XCTAssertFalse(words!.detail.isEmpty)
            } else {
                XCTAssertNil(words, "\(phase) covers nothing, so it needs no screen")
            }
        }
        XCTAssertEqual(PhoneSessionWebWords.screen(.broken("words"))?.detail, "words")
    }

    func testOnlyTheSavedCopyHasABanner() {
        XCTAssertNotNil(PhoneSessionWebWords.banner(.savedCopy(savedAt: Date(timeIntervalSince1970: 1_800_000_000))))
        XCTAssertNotNil(PhoneSessionWebWords.banner(.savedCopy(savedAt: nil)))
        XCTAssertNil(PhoneSessionWebWords.banner(.reconnecting))
        XCTAssertNil(PhoneSessionWebWords.banner(.ready))
        XCTAssertNil(PhoneSessionWebWords.banner(.unreachable))
    }

    func testForgettingAHubDropsItsSavedCopies() async throws {
        let id = "http://forget-test:8477"
        let folder = PhoneSessionWeb.cacheDirectory(hubID: id)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        try Data("page".utf8).write(to: folder.appending(path: "entry"))
        // A model for the hub records that its page has a store to clear.
        _ = PhoneSessionWeb.makeModel(hubID: id) { nil }
        XCTAssertTrue(UserDefaults.standard.stringArray(forKey: PhoneSessionWeb.storesKey)?.contains(id) == true)
        await PhoneSessionWeb.forget(hubID: id)
        XCTAssertFalse(FileManager.default.fileExists(atPath: folder.path))
        XCTAssertFalse(UserDefaults.standard.stringArray(forKey: PhoneSessionWeb.storesKey)?.contains(id) == true)
        // A second forget, with nothing left, is fine.
        await PhoneSessionWeb.forget(hubID: id)
    }

    // MARK: WebKit's form bar, on a real web view

    private func webView() -> WKWebView {
        SessionWebViewFactory.makeWebView(configuration: WKWebViewConfiguration())
    }

    private func contentView(_ web: WKWebView) -> UIView? {
        web.scrollView.subviews.first { NSStringFromClass(type(of: $0)).contains("ContentView") }
    }

    /// The runtime workaround works on this iOS: the content view is
    /// swapped and has no accessory view any more.
    func testTheFormBarIsRemovedOnThisIOS() throws {
        let web = webView()
        let content = try XCTUnwrap(contentView(web), "no WebKit content view")
        XCTAssertEqual(FormBarRemover.apply(to: web), .removed)
        XCTAssertTrue(NSStringFromClass(type(of: content)).hasPrefix(FormBarPlan.subclassPrefix))
        XCTAssertNil(content.inputAccessoryView)
        // Again on the same view: still removed, no second subclass.
        XCTAssertEqual(FormBarRemover.apply(to: web), .removed)
        XCTAssertFalse(NSStringFromClass(type(of: content)).contains(FormBarPlan.subclassPrefix + FormBarPlan.subclassPrefix))
        // A second web view shares the one subclass.
        let other = webView()
        XCTAssertEqual(FormBarRemover.apply(to: other), .removed)
        XCTAssertTrue(type(of: try XCTUnwrap(contentView(other))) == type(of: content))
    }

    /// Asked to keep it, the shell leaves the view alone.
    func testKeepingTheFormBarLeavesTheContentViewAlone() throws {
        let web = webView()
        let content = try XCTUnwrap(contentView(web))
        let before = NSStringFromClass(type(of: content))
        XCTAssertEqual(FormBarRemover.apply(to: web, keep: true), .kept(.asked))
        XCTAssertEqual(NSStringFromClass(type(of: content)), before)
    }

    /// The fallback choice: anything missing keeps the bar, and a kept
    /// bar's height (and the safe area under it) is reserved for a
    /// hardware keyboard; a removed bar reserves nothing.
    func testTheFallbackKeepsTheBarAndReservesItsHeight() {
        XCTAssertEqual(FormBarPlan.decide(keep: false, contentViewClass: nil, answersAccessoryView: false,
                                          madeSubclass: false), .kept(.noContentView))
        XCTAssertEqual(FormBarPlan.decide(keep: false, contentViewClass: "WKContentView", answersAccessoryView: false,
                                          madeSubclass: false), .kept(.noAccessoryView))
        XCTAssertEqual(FormBarPlan.decide(keep: false, contentViewClass: "WKContentView", answersAccessoryView: true,
                                          madeSubclass: false), .kept(.noSubclass))
        XCTAssertEqual(KeyboardInset.reserved(formBar: .kept(.noSubclass), barHeight: nil, safeBottom: 34),
                       KeyboardInset.assumedBarHeight + 34)
        XCTAssertEqual(KeyboardInset.reserved(formBar: .removed, barHeight: 44, safeBottom: 34), 0)
    }

    /// A controller made by the model removes the bar unless told not to.
    func testTheControllerRemovesTheBarUnlessTheHostKeepsIt() throws {
        let endpoint = try HubEndpoint(id: "hub", origin: URL(string: "http://127.0.0.1:9")!)
        let removed = SessionWebController(endpoint: endpoint, cache: nil, dataStore: .nonPersistent(),
                                           credential: { nil })
        XCTAssertEqual(removed.formBar, .removed)
        let kept = SessionWebController(endpoint: endpoint, cache: nil, dataStore: .nonPersistent(),
                                        keepsFormBar: true, credential: { nil })
        XCTAssertEqual(kept.formBar, .kept(.asked))
        XCTAssertFalse(kept.hardwareKeyboard)
    }

    /// A field takes focus and no keyboard frame comes (a hardware
    /// keyboard): with the bar gone the composer keeps its place; with the
    /// bar kept its height is reserved. Losing focus gives the space back.
    func testAHardwareKeyboardGetsTheReservedLayout() async throws {
        let endpoint = try HubEndpoint(id: "hub", origin: URL(string: "http://127.0.0.1:9")!)
        for keep in [false, true] {
            let controller = SessionWebController(endpoint: endpoint, cache: nil, dataStore: .nonPersistent(),
                                                  keepsFormBar: keep, credential: { nil })
            controller.hardwareKeyboardGrace = .milliseconds(20)
            controller.keyboardFocus(true)
            XCTAssertFalse(controller.hardwareKeyboard, "decided before the grace was up")
            for _ in 0..<100 where !controller.hardwareKeyboard {
                try await Task.sleep(for: .milliseconds(10))
            }
            XCTAssertTrue(controller.hardwareKeyboard)
            // No window, so no safe area: the bar alone (WebKit's own
            // height once it made the bar, else the usual one).
            if keep {
                XCTAssertGreaterThan(controller.keyboardInset, 0)
            } else {
                XCTAssertEqual(controller.keyboardInset, 0)
            }
            controller.keyboardFocus(false)
            XCTAssertFalse(controller.hardwareKeyboard)
            XCTAssertEqual(controller.keyboardInset, 0)
        }
    }
}
