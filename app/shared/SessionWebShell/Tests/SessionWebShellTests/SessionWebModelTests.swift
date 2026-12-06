import Foundation
import Testing
import Observation
import WebKit
@testable import SessionWebShell

/// `SessionWebModel` end to end: a real `WKWebView`, the real handler and a
/// real HTTP hub on 127.0.0.1 (`TinyHub`), driven through the states the
/// Mac page must show: live, hub down with and without a saved copy, a
/// first launch, a changed token, a hub that moved port, no bundle, and a
/// page that never drew.
extension MainQueueSuites {
@MainActor
@Suite(.timeLimit(.minutes(1)))
struct SessionWebModelTests {
    nonisolated static let token = "tok-one"

    /// The page: a session view root, and a send to the hub every 150 ms
    /// (a POST, so a hub that is gone is a failure, never a saved answer).
    nonisolated static let page = """
    <!doctype html><title>s</title><div class="swe-sv">view</div>
    <script>setInterval(() => fetch('/v1/ping', {method: 'POST'}).catch(() => {}), 150)</script>
    """

    /// A hub that serves `page` and answers pings only to `want`.
    nonisolated static func hub(want: String = token) -> TinyHub {
        TinyHub { request in
            if request.path.hasPrefix("/session/") { return .html(page) }
            guard request.header("Authorization") == "Bearer \(want)" else { return .json("{}", status: 401) }
            return .json(#"{"ok":true}"#)
        }
    }

    @MainActor final class Source {
        var target: SessionWebTarget
        init(_ target: SessionWebTarget) { self.target = target }
    }

    func model(_ source: Source, cache: ShellCache? = nil) -> SessionWebModel {
        let model = SessionWebModel(endpointID: "local", dataStoreID: UUID(), cache: cache,
                                    dataStore: { _ in .nonPersistent() }) { source.target }
        model.retryInterval = .milliseconds(100)
        model.drawGrace = .milliseconds(300)
        return model
    }

    func until(_ what: String, seconds: Double = 20, _ condition: () -> Bool) async {
        let end = Date().addingTimeInterval(seconds)
        while Date() < end {
            if condition() { return }
            try? await Task.sleep(for: .milliseconds(25))
        }
        Issue.record("timed out waiting for \(what)")
    }

    func tempCache() -> DiskShellCache {
        DiskShellCache(directory: FileManager.default.temporaryDirectory.appending(path: "shell-model-\(UUID())"))
    }

    /// A port nothing listens on: a hub started and stopped again.
    func closedPort() async throws -> UInt16 {
        let probe = TinyHub { _ in .html("") }
        try await probe.start()
        probe.stop()
        return probe.port
    }

    @Test func aLiveSessionLoadsFromTheHubWithTheToken() async throws {
        let hub = Self.hub()
        try await hub.start()
        defer { hub.stop() }
        let model = model(Source(.hub(origin: hub.origin, credential: Self.token)))
        defer { model.stop() }
        model.open(key: "claude:abc-1")
        await until("ready") { model.phase == .ready }
        await until("a ping") { hub.requests.contains { $0.path == "/v1/ping" } }
        let first = try #require(hub.requests.first)
        #expect(first.target == "/session/?key=claude:abc-1")
        #expect(hub.requests.allSatisfy { $0.header("Authorization") == "Bearer \(Self.token)" })
        #expect(hub.requests.allSatisfy { $0.header("Host") == "127.0.0.1:\(hub.port)" })
        #expect(model.controller?.webView.url?.absoluteString == "swe-hub://local/session/?key=claude:abc-1")
        // A second session reuses the same web view.
        let web = model.controller?.webView
        model.open(key: "codex:two")
        await until("the second page") { hub.requests.contains { $0.target == "/session/?key=codex:two" } }
        await until("ready again") { model.phase == .ready }
        #expect(model.controller?.webView === web)
    }

    @Test func aFirstLaunchWithNothingSavedSaysSoAndRecoversByItself() async throws {
        let port = try await closedPort()
        let source = Source(.hub(origin: URL(string: "http://127.0.0.1:\(port)")!, credential: Self.token))
        let model = model(source, cache: tempCache())
        defer { model.stop() }
        model.open(key: "claude:first")
        await until("unreachable") { model.phase == .unreachable }

        // The retries are quiet: no spinner flashes while the hub stays down.
        // Every change of the published phase is recorded, not a sample.
        let changes = PhaseLog(model)
        try? await Task.sleep(for: .milliseconds(800))
        #expect(changes.kinds.isEmpty, "phase changed while the hub stayed down: \(changes.kinds)")

        // The hub starts on its port: the page comes up with no one pressing anything.
        let hub = Self.hub()
        try await hub.start(port: port)
        defer { hub.stop() }
        await until("ready") { model.phase == .ready }
    }

    @Test func aHubThatGoesDownShowsTheSavedCopyThenComesBack() async throws {
        let hub = Self.hub()
        try await hub.start()
        let port = hub.port
        let model = model(Source(.hub(origin: hub.origin, credential: Self.token)), cache: tempCache())
        defer { model.stop() }
        model.open(key: "claude:a")
        await until("ready") { model.phase == .ready }
        // Its pings fail once the hub stops: the live page keeps its place.
        hub.stop()
        await until("reconnecting") { model.phase == .reconnecting }

        // Another session, never opened, while the hub is down: the saved page.
        model.open(key: "claude:never-opened")
        await until("the saved copy") {
            if case .savedCopy(let at) = model.phase { return at != nil }
            return false
        }

        let back = Self.hub()
        try await back.start(port: port)
        defer { back.stop() }
        await until("live again") { model.phase == .ready }
    }

    @Test func aChangedTokenIsPickedUpAndAWrongOneIsShown() async throws {
        let hub = Self.hub(want: "tok-two")
        try await hub.start()
        defer { hub.stop() }
        let source = Source(.hub(origin: hub.origin, credential: Self.token))
        let model = model(source)
        defer { model.stop() }
        model.open(key: "claude:t")
        await until("refused") { model.phase == .refused }
        // One silent reload with the same token, then the screen: no loop.
        let loads = hub.requests.filter { $0.path == "/session/" }.count
        #expect(loads == 2)
        try? await Task.sleep(for: .milliseconds(500))
        #expect(hub.requests.filter { $0.path == "/session/" }.count == loads)
        #expect(model.phase == .refused)

        // The hub's token changed in local.json: the next tick takes it.
        source.target = .hub(origin: hub.origin, credential: "tok-two")
        await until("a ping with the new token") {
            hub.requests.contains { $0.path == "/v1/ping" && $0.header("Authorization") == "Bearer tok-two" }
        }
        await until("ready") { model.phase == .ready }
    }

    @Test func aStaleRecordSendsNothingToWhoeverHoldsThePort() async throws {
        // swe stopped without clearing local.json; something else bound the
        // port. pid 999999 is no process: no request, token or not, goes there.
        let stranger = TinyHub { _ in .html("<p>not swe</p>", status: 404) }
        try await stranger.start()
        defer { stranger.stop() }
        let home = FileManager.default.temporaryDirectory.appending(path: "stale-\(UUID())")
        defer { try? FileManager.default.removeItem(at: home) }
        let file = LocalAPI.file(home: home)
        try FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
        try Data(#"{"token": "secret-token-abc", "url": "\#(stranger.origin.absoluteString)", "pid": 999999}"#.utf8)
            .write(to: file)
        let reader = LocalAPIFile(url: file)
        let model = SessionWebModel(endpointID: "local", dataStoreID: UUID(), cache: nil,
                                    dataStore: { _ in .nonPersistent() }) { reader.read().target }
        model.retryInterval = .milliseconds(100)
        defer { model.stop() }
        model.open(key: "claude:x")
        #expect(model.phase == .unavailable(.stopped))
        try? await Task.sleep(for: .milliseconds(600))
        #expect(stranger.requests.isEmpty)
        #expect(model.controller == nil)
    }

    @Test func theTokenNeverFollowsTheOldAddress() async throws {
        // local.json now names hub B with a new token while the page is still
        // on hub A: A must never see B's token (M5).
        let a = TinyHub { request in
            request.path.hasPrefix("/session/") ? .html(Self.page) : .json("{}", status: 401)
        }
        try await a.start()
        defer { a.stop() }
        let b = Self.hub(want: "tok-two")
        try await b.start()
        defer { b.stop() }
        let source = Source(.hub(origin: a.origin, credential: Self.token))
        let model = model(source)
        defer { model.stop() }
        a.setRoute { request in
            if request.path.hasPrefix("/session/") { return .html(Self.page) }
            return request.header("Authorization") == "Bearer \(Self.token)" ? .json("{}") : .json("{}", status: 401)
        }
        model.open(key: "claude:m5")
        await until("ready on A") { model.phase == .ready }
        let before = a.requests.count
        source.target = .hub(origin: b.origin, credential: "tok-two")
        await until("moved to B") { model.controller?.endpoint.origin == b.origin }
        await until("ready on B") { model.phase == .ready }
        // The handler's gate sends nothing more to A at all, and the
        // credential is only ever handed out for the origin the file names.
        #expect(a.requests.count == before || a.requests.dropFirst(before).allSatisfy {
            $0.header("Authorization") == nil
        })
        #expect(a.requests.allSatisfy { $0.header("Authorization") != "Bearer tok-two" })
        #expect(model.credential(for: a.origin) == nil)
        #expect(model.credential(for: b.origin) == "tok-two")
    }

    @Test func aRecordThatStopsHoldingShutsThePageOff() async throws {
        // swe stops (the reader now says `.stopped`) while the page is live:
        // its own retries must not keep reaching the port.
        let hub = TinyHub { request in
            request.path.hasPrefix("/session/") ? .html(Self.page) : .json(#"{"ok":true}"#)
        }
        try await hub.start()
        defer { hub.stop() }
        let source = Source(.hub(origin: hub.origin, credential: Self.token))
        let model = model(source)
        defer { model.stop() }
        model.open(key: "claude:gate")
        await until("ready") { model.phase == .ready }
        source.target = .unavailable(.stopped)
        try? await Task.sleep(for: .milliseconds(250))   // requests already past the gate land
        let settled = hub.requests.count
        try? await Task.sleep(for: .milliseconds(600))   // four ping intervals
        #expect(hub.requests.count == settled, "the page kept reaching a port swe no longer holds")
    }

    @Test func aControllerLeftBehindIsDetached() async throws {
        // M8: the old controller's events must not reach the model once the
        // hub moved, and its web view stops.
        let first = Self.hub()
        try await first.start()
        let source = Source(.hub(origin: first.origin, credential: Self.token))
        let model = model(source)
        defer { model.stop() }
        model.open(key: "claude:m8")
        await until("ready") { model.phase == .ready }
        let old = try #require(model.controller)
        first.stop()
        let second = Self.hub()
        try await second.start()
        defer { second.stop() }
        source.target = .hub(origin: second.origin, credential: Self.token)
        await until("the new controller") { model.controller !== old }
        #expect(old.onEvent == nil)
        #expect(old.delegate == nil)
        await until("ready") { model.phase == .ready }
        // An event from the old one changes nothing now.
        old.onEvent?(.requestFailed(.unreachable))
        #expect(model.phase == .ready)
    }

    @Test func aLoadThatNeverSettlesIsRetried() async throws {
        let hub = Self.hub()
        try await hub.start()
        defer { hub.stop() }
        let model = model(Source(.hub(origin: hub.origin, credential: Self.token)))
        model.loadPatience = .milliseconds(300)
        defer { model.stop() }
        model.open(key: "claude:c")
        await until("ready") { model.phase == .ready }
        // WebKit cancelled a load and started nothing after it.
        model.handle(.loadStarted)
        model.handle(.loadFailed(.cancelled))
        let loads = hub.requests.filter { $0.path == "/session/" }.count
        await until("another load") { hub.requests.filter { $0.path == "/session/" }.count > loads }
        await until("ready again") { model.phase == .ready }
    }

    @Test func stoppingDropsTheHostsCallbacks() async throws {
        let model = model(Source(.unavailable(.notStarted)))
        model.onBridge = { _ in }
        model.onOpenExternally = { _ in }
        model.open(key: "claude:s")
        model.stop()
        #expect(model.onBridge == nil)
        #expect(model.onOpenExternally == nil)
    }

    @Test func aSlowLoadIsNotCancelledByTheRetryTimer() async throws {
        // The page takes 1 s to answer; the timer ticks every 100 ms. Each
        // tick used to start another load and cancel the one in flight.
        let hub = TinyHub { request in
            if request.path.hasPrefix("/session/") {
                Thread.sleep(forTimeInterval: 1)
                return .html(Self.page)
            }
            return .json(#"{"ok":true}"#)
        }
        try await hub.start()
        defer { hub.stop() }
        let source = Source(.unavailable(.notStarted))
        let model = model(source)
        defer { model.stop() }
        model.open(key: "claude:slow")
        #expect(model.phase == .unavailable(.notStarted))
        source.target = .hub(origin: hub.origin, credential: Self.token)
        await until("ready") { model.phase == .ready }
        #expect(hub.requests.filter { $0.path == "/session/" }.count == 1)
    }

    @Test func aHubThatMovedPortIsFollowed() async throws {
        let first = Self.hub()
        try await first.start()
        let source = Source(.hub(origin: first.origin, credential: Self.token))
        let model = model(source)
        defer { model.stop() }
        model.open(key: "claude:m")
        await until("ready") { model.phase == .ready }
        first.stop()
        await until("reconnecting") { model.phase == .reconnecting }

        let second = Self.hub()
        try await second.start()
        defer { second.stop() }
        source.target = .hub(origin: second.origin, credential: Self.token)
        await until("the new port") { model.controller?.endpoint.origin == second.origin }
        await until("ready") { model.phase == .ready }
        #expect(second.requests.contains { $0.target == "/session/?key=claude:m" })
    }

    @Test func noRecordOfAHubIsANativeScreenUntilOneAppears() async throws {
        let source = Source(.unavailable(.notStarted))
        let model = model(source)
        defer { model.stop() }
        model.open(key: "claude:n")
        #expect(model.phase == .unavailable(.notStarted))
        #expect(model.controller == nil)
        source.target = .unavailable(.notBound)
        await until("not bound") { model.phase == .unavailable(.notBound) }

        let hub = Self.hub()
        try await hub.start()
        defer { hub.stop() }
        source.target = .hub(origin: hub.origin, credential: Self.token)
        await until("ready") { model.phase == .ready }
    }

    @Test func aHubWithoutTheBundleSaysSo() async throws {
        let hub = TinyHub { _ in .html("<p>not built</p>", status: 503) }
        try await hub.start()
        defer { hub.stop() }
        let model = model(Source(.hub(origin: hub.origin, credential: Self.token)))
        defer { model.stop() }
        model.open(key: "claude:b")
        await until("not built") { model.phase == .notBuilt }
    }

    @Test func aPageWhoseScriptNeverAnswersIsCalledBroken() async throws {
        // Seen behind a hung swe: the page loads, then its script never
        // answers, and the draw check used to wait forever under a banner.
        let hub = Self.hub()
        try await hub.start()
        defer { hub.stop() }
        let model = model(Source(.hub(origin: hub.origin, credential: Self.token)))
        defer { model.stop() }
        model.open(key: "claude:spin")
        await until("ready") { model.phase == .ready }
        let web = try #require(model.controller?.webView)
        web.evaluateJavaScript("setTimeout(() => { for (;;) {} }, 0)", completionHandler: nil)
        try? await Task.sleep(for: .milliseconds(200))
        #expect(await SessionWebModel.drew(web, within: .milliseconds(300)) == nil)
        // The check the model runs after a load, against the stuck page.
        model.handle(.loadFinished)
        await until("broken") { model.phase == .broken("The session view did not load.") }
    }

    @Test func aPageBusyForAWhileAfterItsLoadIsNotCalledBroken() async throws {
        // Busy longer than one bounded check, shorter than all of them: the
        // late answer counts, and the page is never covered.
        let hub = Self.hub()
        try await hub.start()
        defer { hub.stop() }
        let model = model(Source(.hub(origin: hub.origin, credential: Self.token)))
        model.drawAttempts = 4   // 4 x 300 ms
        defer { model.stop() }
        model.open(key: "claude:busy")
        await until("ready") { model.phase == .ready }
        let web = try #require(model.controller?.webView)
        web.evaluateJavaScript("setTimeout(() => { const t = Date.now(); while (Date.now() - t < 700) {} }, 0)",
                               completionHandler: nil)
        try? await Task.sleep(for: .milliseconds(100))
        let changes = PhaseLog(model)
        model.handle(.loadFinished)
        try? await Task.sleep(for: .milliseconds(1800))
        #expect(model.phase == .ready)
        #expect(changes.kinds.isEmpty, "the busy page was covered: \(changes.kinds)")
    }

    @Test func aPageThatDrawsByTheSecondCheckIsNotCalledBroken() async throws {
        // X2: one "not drawn" answer is not enough. The view is missing at
        // the first check and back before the second, one grace later.
        let hub = Self.hub()
        try await hub.start()
        defer { hub.stop() }
        let model = model(Source(.hub(origin: hub.origin, credential: Self.token)))
        defer { model.stop() }
        model.open(key: "claude:late")
        await until("ready") { model.phase == .ready }
        let web = try #require(model.controller?.webView)
        _ = try await web.evaluateJavaScript("""
            const v = document.querySelector('.swe-sv'); v.remove();
            setTimeout(() => document.body.appendChild(v), 120); true
            """)
        let changes = PhaseLog(model)
        model.handle(.loadFinished)
        try? await Task.sleep(for: .milliseconds(1200))
        #expect(model.phase == .ready)
        #expect(changes.kinds.isEmpty, "a page drawn by the second check was covered: \(changes.kinds)")
    }

    @Test func aPageThatNeverDrawsIsCalledBroken() async throws {
        let hub = TinyHub { _ in .html("<!doctype html><p>no view here</p>") }
        try await hub.start()
        defer { hub.stop() }
        let model = model(Source(.hub(origin: hub.origin, credential: Self.token)))
        defer { model.stop() }
        model.open(key: "claude:d")
        await until("broken") { model.phase == .broken("The session view did not load.") }
        // Try again loads afresh (and fails the same way, with the same words).
        let before = hub.requests.count
        model.retry()
        await until("another load") { hub.requests.count > before }
        await until("broken again") { model.phase == .broken("The session view did not load.") }
    }
}
}

/// Every change of a model's published phase, by Observation, so a flash
/// shorter than any sampling interval is still caught.
@MainActor
final class PhaseLog {
    private(set) var kinds: [String] = []
    private weak var model: SessionWebModel?

    init(_ model: SessionWebModel) {
        self.model = model
        watch()
    }

    private func watch() {
        guard let model else { return }
        withObservationTracking { _ = model.phase } onChange: { [weak self] in
            Task { @MainActor in
                guard let self, let model = self.model else { return }
                self.kinds.append(model.phase.kind)
                self.watch()
            }
        }
    }
}
