import XCTest
@testable import SWERemote

/// A hub that has just started, or whose parser for a harness fails, lists
/// without that harness's sessions and names it in `loading_harnesses`
/// (`*`: nothing read yet). The poll keeps the rows it held of those.
final class LoadingHarnessesTests: XCTestCase {
    private func row(_ key: String) -> SessionRow {
        SessionRow(key: key, harness: "claude", agent: nil, cwd: "/w", title: key, lastActiveAt: 1,
                   status: "done", machineId: "m1", ownership: "observed", attachable: true)
    }

    private func response(_ keys: [String], loading: [String]?) throws -> SessionsResponse {
        var body: [String: Any] = ["sessions": keys.map { ["key": $0] }]
        if let loading { body["loading_harnesses"] = loading }
        let data = try JSONSerialization.data(withJSONObject: body)
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return try d.decode(SessionsResponse.self, from: data)
    }

    func testALoadingHarnessKeepsItsRows() throws {
        let previous = [row("claude:a"), row("codex:b"), row("claude:r@sat1")]
        XCTAssertEqual(try response(["codex:c"], loading: ["claude"]).keeping(previous).map(\.key),
                       ["codex:c", "claude:a"])
        XCTAssertEqual(try response([], loading: ["*"]).keeping(previous).map(\.key),
                       ["claude:a", "codex:b"])
        // Everything read, or an older hub that names nothing: the list
        // is the whole truth.
        XCTAssertEqual(try response(["codex:c"], loading: []).keeping(previous).map(\.key), ["codex:c"])
        XCTAssertEqual(try response(["codex:c"], loading: nil).keeping(previous).map(\.key), ["codex:c"])
        // A row the list carries wins over the one held.
        XCTAssertEqual(try response(["claude:a"], loading: ["claude"]).keeping(previous).map(\.key),
                       ["claude:a"])
    }

    func testTheInboxKeepsItsItemsOfALoadingHarness() throws {
        func item(_ key: String) -> InboxItem {
            InboxItem(key: key, machineId: "m1", harness: nil, agent: nil, title: key, cwd: nil,
                      status: "approval", lastActiveAt: 1, requestId: nil)
        }
        let held = [item("claude:a"), item("codex:b"), item("claude:r@sat1")]
        XCTAssertEqual(try response([], loading: ["claude"]).keeping([item("codex:c")], held: held).map(\.key),
                       ["codex:c", "claude:a"])
        XCTAssertEqual(try response([], loading: ["*"]).keeping([], held: held).map(\.key),
                       ["claude:a", "codex:b"])
        XCTAssertEqual(try response([], loading: []).keeping([item("codex:c")], held: held).map(\.key),
                       ["codex:c"])
    }

    func testOnlyTheHubsOwnKeysAreJudged() throws {
        let list = try response([], loading: ["claude"])
        XCTAssertTrue(list.isLoading("claude:a"))
        XCTAssertFalse(list.isLoading("codex:a"))
        XCTAssertFalse(list.isLoading("claude:a@sat1"))
        XCTAssertTrue(try response([], loading: ["*"]).isLoading("anything:x"))
    }

    /// Task detail joins its linked keys to the poll's rows itself: a key
    /// missing while its harness loads, or before any list answered,
    /// isn't gone.
    @MainActor func testTaskDetailReadsAnUnreadKeyAsLoading() {
        let app = AppModel(hub: PairedHub(baseURL: URL(string: "http://hub.test:8477")!,
                                          credential: Credential(deviceId: "d", credential: "c", name: nil)))
        XCTAssertTrue(app.sessionIsLoading("claude:a"), "no list has answered yet")
        XCTAssertTrue(app.sessionIsLoading("claude:a@sat1"))
        app.noteLoading(["claude"])
        XCTAssertTrue(app.sessionIsLoading("claude:a"))
        XCTAssertFalse(app.sessionIsLoading("codex:a"))
        XCTAssertFalse(app.sessionIsLoading("claude:a@sat1"))
        // Everything read, or an older hub that names nothing: gone.
        app.noteLoading([])
        XCTAssertFalse(app.sessionIsLoading("claude:a"))
        app.noteLoading(nil)
        XCTAssertFalse(app.sessionIsLoading("claude:a"))
    }

    /// A hub that restarts answers 503 catalog_loading until it has read
    /// something. What the last process said it had read no longer
    /// holds: a key linked meanwhile reads loading, not gone.
    @MainActor func testARestartedHubForgetsWhatTheLastOneHadRead() async {
        let app = AppModel(hub: PairedHub(baseURL: URL(string: "http://127.0.0.1:8477")!,
                                          credential: Credential(deviceId: "d", credential: "c", name: nil)))
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [RestartedHubStub.self]
        app.clientSession = URLSession(configuration: config)
        app.noteLoading([])
        XCTAssertFalse(app.sessionIsLoading("claude:new"))
        await app.refresh()
        XCTAssertTrue(app.sessionIsLoading("claude:new"))
    }
}

/// Every route answers as a hub that has just started.
final class RestartedHubStub: URLProtocol {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func stopLoading() {}
    override func startLoading() {
        let response = HTTPURLResponse(url: request.url!, statusCode: 503, httpVersion: nil,
                                       headerFields: ["Content-Type": "application/json"])!
        let body = #"{"error":{"code":"catalog_loading","message":"the hub is still reading its sessions; try again shortly"}}"#
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(body.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }
}
