import Foundation
import Testing
@testable import SessionWebShell

/// What G17 added to the handler, the cache key and the page response: the
/// events the host's phase is built from, and the saved time of a copy.
extension MainQueueSuites {
@MainActor
@Suite(.timeLimit(.minutes(1)))
struct SessionWebHooksTests {
    func handler(port: Int, cache: ShellCache? = nil) -> HubSchemeHandler {
        HubSchemeHandler(endpoint: endpoint("http://127.0.0.1:\(port)"), cache: cache,
                         configuration: StubProtocol.configuration(), credential: { fakeCredential })
    }

    func tempCache() -> DiskShellCache {
        DiskShellCache(directory: FileManager.default.temporaryDirectory
            .appendingPathComponent("shell-hooks-\(UUID())"))
    }

    @Test func everyAnswerReportsItsStatusAndSource() async {
        let port = 20101
        StubProtocol.route(port: port) { request, reply in
            reply.respond(request.url?.path == "/v1/no" ? 401 : 200, ["Content-Type": "application/json"])
            reply.send("{}")
            reply.finish()
        }
        let shell = handler(port: port)
        var seen: [String] = []
        shell.onResponse = { seen.append("\($0.status) \($0.source.rawValue)") }
        var failures: [ShellFailure] = []
        shell.onFailure = { failures.append($0) }
        for path in ["/v1/yes", "/v1/no"] {
            let task = FakeTask("swe-hub://box\(path)")
            shell.start(task, id: task.id)
            await task.waitForEnd()
        }
        #expect(seen == ["200 network", "401 network"])
        #expect(failures.isEmpty)
    }

    @Test func theFramesOwnDocumentIsToldApartFromItsRequests() async {
        let port = 20104
        StubProtocol.route(port: port) { _, reply in
            reply.respond(503, ["Content-Type": "text/html"])
            reply.send("<p>not built</p>")
            reply.finish()
        }
        let shell = handler(port: port)
        var answers: [ShellAnswer] = []
        shell.onResponse = { answers.append($0) }
        let page = "swe-hub://box/session/?key=k"
        for task in [FakeTask(page, mainDocument: page), FakeTask("swe-hub://box/v1/x", mainDocument: page),
                     FakeTask("swe-hub://box/v1/y")] {
            shell.start(task, id: task.id)
            await task.waitForEnd()
        }
        #expect(answers.map(\.isMainDocument) == [true, false, false])
        #expect(answers.map(\.status) == [503, 503, 503])
    }

    @Test func aCopyServedWhileTheHubIsDownCarriesItsSavedTime() async {
        let port = 20102
        StubProtocol.route(port: port) { _, reply in
            reply.respond(200, ["Content-Type": "text/html"])
            reply.send("<div class=swe-sv></div>")
            reply.finish()
        }
        let cache = tempCache()
        let shell = handler(port: port, cache: cache)
        var seen: [String] = []
        shell.onResponse = { seen.append("\($0.status) \($0.source.rawValue)") }
        let live = FakeTask("swe-hub://box/session/?key=claude:a")
        shell.start(live, id: live.id)
        await live.waitForEnd()
        #expect(live.headers[ShellSource.savedAtHeader] == nil, "a live answer has no saved time")

        // The hub goes away; another session's page still finds the copy.
        StubProtocol.route(port: port) { _, reply in reply.fail(URLError(.cannotConnectToHost)) }
        let offline = FakeTask("swe-hub://box/session/?key=codex:b")
        shell.start(offline, id: offline.id)
        await offline.waitForEnd()
        #expect(offline.response?.statusCode == 200)
        #expect(offline.headers[ShellSource.header] == "cache")
        let saved = offline.response.flatMap(ShellSource.savedAt)
        #expect(saved != nil)
        #expect(abs((saved ?? .distantPast).timeIntervalSinceNow) < 60)
        #expect(seen == ["200 network", "200 cache"])
    }

    @Test func aRequestWithNoAnswerIsReportedButACancelIsNot() async {
        let port = 20103
        StubProtocol.route(port: port) { _, reply in reply.fail(URLError(.cannotConnectToHost)) }
        let shell = handler(port: port)
        var failures: [ShellFailure] = []
        shell.onFailure = { failures.append($0) }
        let down = FakeTask("swe-hub://box/v1/sessions/k/send", method: "POST")
        shell.start(down, id: down.id)
        await down.waitForEnd()
        #expect(failures == [.unreachable])

        StubProtocol.route(port: port) { _, reply in
            reply.respond(200, ["Content-Type": "text/event-stream"])
            reply.send("data: 1\n\n")
        }
        let stream = FakeTask("swe-hub://box/v1/events", headers: ["Accept": "text/event-stream"])
        shell.start(stream, id: stream.id)
        await pause(0.2)
        shell.stop(id: stream.id)
        await pause(0.2)
        #expect(failures == [.unreachable], "the page's own stop is not a failure")
    }

    @Test func aShutGateSendsNothingAndAnswersFromTheCopy() async {
        let port = 20105
        StubProtocol.route(port: port) { _, reply in
            reply.respond(200, ["Content-Type": "text/html"])
            reply.send("<div class=swe-sv></div>")
            reply.finish()
        }
        let cache = tempCache()
        let shell = handler(port: port, cache: cache)
        var open = true
        shell.reachable = { open }
        let live = FakeTask("swe-hub://box/session/?key=a")
        shell.start(live, id: live.id)
        await live.waitForEnd()
        let sent = StubProtocol.requests(port: port).count
        open = false
        var failures: [ShellFailure] = []
        shell.onFailure = { failures.append($0) }
        let page = FakeTask("swe-hub://box/session/?key=b", mainDocument: "swe-hub://box/session/?key=b")
        shell.start(page, id: page.id)
        await page.waitForEnd()
        #expect(page.headers[ShellSource.header] == "cache")
        let send = FakeTask("swe-hub://box/v1/sessions/b/message", method: "POST")
        shell.start(send, id: send.id)
        await send.waitForEnd()
        #expect((send.error as? URLError)?.code == .cannotConnectToHost)
        #expect(failures == [.unreachable])
        #expect(StubProtocol.requests(port: port).count == sent, "a shut gate reached the network")
    }

    @Test func onceTheHubFailsSavedCopiesAnswerAtOnce() async {
        // A hung hub: every request would wait out the timeout. After the
        // first failure the rest come from the copy without asking it.
        let port = 20106
        StubProtocol.route(port: port) { _, reply in
            reply.respond(200, ["Content-Type": "text/css"])
            reply.send("a{}")
            reply.finish()
        }
        let shell = handler(port: port, cache: tempCache())
        for name in ["a", "b", "c"] {
            let warm = FakeTask("swe-hub://box/session/assets/\(name).css")
            shell.start(warm, id: warm.id)
            await warm.waitForEnd()
        }
        StubProtocol.route(port: port) { _, reply in reply.fail(URLError(.timedOut)) }
        let first = FakeTask("swe-hub://box/session/assets/a.css")
        shell.start(first, id: first.id)
        await first.waitForEnd()
        #expect(first.headers[ShellSource.header] == "cache")
        let asked = StubProtocol.requests(port: port).count
        for name in ["b", "c"] {
            let task = FakeTask("swe-hub://box/session/assets/\(name).css")
            shell.start(task, id: task.id)
            await task.waitForEnd()
            #expect(task.headers[ShellSource.header] == "cache")
        }
        #expect(StubProtocol.requests(port: port).count == asked, "the window still asked the hub")
        // A send still tries, and a live answer ends the window.
        StubProtocol.route(port: port) { _, reply in
            reply.respond(200, ["Content-Type": "application/json"])
            reply.send("{}")
            reply.finish()
        }
        let send = FakeTask("swe-hub://box/v1/sessions/k/message", method: "POST")
        shell.start(send, id: send.id)
        await send.waitForEnd()
        #expect(send.headers[ShellSource.header] == "network")
        let again = FakeTask("swe-hub://box/session/assets/b.css")
        shell.start(again, id: again.id)
        await again.waitForEnd()
        #expect(again.headers[ShellSource.header] == "network")
    }

    /// A handler whose gate is shut: every answer is local (saved copy or a
    /// refused connection), the path the review's T3 to T5 cover.
    func shutHandler(port: Int) -> HubSchemeHandler {
        let shell = handler(port: port)
        shell.reachable = { false }
        return shell
    }

    @Test func aLocalAnswerWaitsForTheNextTurnOfTheMainQueue() async {
        // T5: answering inside `start` is what URLSession never does; WebKit
        // gets local answers on a later turn too.
        let shell = shutHandler(port: 20107)
        let task = FakeTask("swe-hub://box/v1/sessions/k/message", method: "POST")
        shell.start(task, id: task.id)
        #expect(!task.ended, "answered from inside start")
        #expect(shell.inFlight == 1)
        await task.waitForEnd()
        #expect((task.error as? URLError)?.code == .cannotConnectToHost)
        #expect(shell.inFlight == 0)
    }

    @Test func aStoppedLocalAnswerIsNeverDelivered() async {
        // T3 and T4: WebKit raises on a stopped task, so a local answer
        // still waiting for its turn must be dropped, at once.
        let shell = shutHandler(port: 20108)
        let task = FakeTask("swe-hub://box/v1/sessions/k/message", method: "POST")
        shell.start(task, id: task.id)
        shell.stop(id: task.id)
        #expect(shell.inFlight == 0, "stop left the pending answer behind")
        await pause(0.2)
        #expect(task.response == nil)
        #expect(task.error == nil)
        #expect(!task.ended)
    }

    @Test func theLogKeepsQueriesPrivate() {
        #expect(HubSchemeHandler.logParts("/v1/sessions/k/files?path=/Users/me/secret.txt")
                == ("/v1/sessions/k/files", "?path=/Users/me/secret.txt"))
        #expect(HubSchemeHandler.logParts("/session/") == ("/session/", ""))
    }

    @Test func thePageCannotNameTheDevice() throws {
        var page = URLRequest(url: URL(string: "swe-hub://box/v1/sessions/k/message")!)
        page.httpMethod = "POST"
        page.setValue("someone-elses-phone", forHTTPHeaderField: "X-SWE-Device")
        let out = try RequestRewriter(endpoint: endpoint()).hubRequest(for: page, credential: "tok")
        #expect(out.value(forHTTPHeaderField: "X-SWE-Device") == nil)
        #expect(out.value(forHTTPHeaderField: "Authorization") == "Bearer tok")
    }

    @Test func theSessionPageIsOneCopyForEveryKey() {
        let a = URL(string: "swe-hub://box/session/?key=claude:a")!
        let b = URL(string: "swe-hub://box/session/?key=codex:b")!
        #expect(CachePolicy.key(for: a) == "/session/")
        #expect(CachePolicy.key(for: a) == CachePolicy.key(for: b))
        #expect(CachePolicy.key(for: URL(string: "swe-hub://box/session/index.html?key=x")!) == "/session/index.html")
        // Everything else keeps its query: each session's snapshot is its own.
        #expect(CachePolicy.key(for: URL(string: "swe-hub://box/v1/sessions/k/snapshot?since=4")!)
                == "/v1/sessions/k/snapshot?since=4")
        #expect(CachePolicy.key(for: URL(string: "swe-hub://box/session/assets/a.js?v=1")!)
                == "/session/assets/a.js?v=1")
    }

    @Test func theHubCannotSpeakForTheShell() {
        let rewriter = RequestRewriter(endpoint: endpoint())
        let url = URL(string: "swe-hub://box/session/")!
        let forged = ["x-swe-shell-source": "cache", "X-Swe-Shell-Saved-At": "2001-01-01T00:00:00Z", "ETag": "1"]
        let live = rewriter.pageResponse(for: url, status: 200, headers: forged, credential: nil, source: .network)
        #expect(live.value(forHTTPHeaderField: ShellSource.header) == "network")
        #expect(live.value(forHTTPHeaderField: ShellSource.savedAtHeader) == nil)
        #expect(live.value(forHTTPHeaderField: "ETag") == "1")

        let at = Date(timeIntervalSince1970: 1_800_000_000)
        let copy = rewriter.pageResponse(for: url, status: 200, headers: forged, credential: nil,
                                         source: .cache, savedAt: at)
        #expect(copy.value(forHTTPHeaderField: ShellSource.header) == "cache")
        #expect(ShellSource.savedAt(copy) == at)
    }
}
}
