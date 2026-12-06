import Foundation
import Testing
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
        var phases: Set<String> = []
        for _ in 0..<12 {
            phases.insert(model.phase.kind)
            try? await Task.sleep(for: .milliseconds(50))
        }
        #expect(phases == ["unreachable"])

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
