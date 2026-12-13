import Foundation
import Synchronization
import Testing
@testable import SWECore

/// A hub that has just started answers 503 `catalog_loading` until it has
/// read its sessions. That is never proof a session is gone: the chat
/// waits it out instead of closing, and the Sessions page keeps what the
/// hub listed before.
extension HubStubbed {
@MainActor
@Suite struct CatalogLoadingTests {
    let scratch: TempDir
    init() throws { scratch = try TempDir() }
    var dir: URL { scratch.url }

    nonisolated static let loading = (503, Data(#"{"error": {"code": "catalog_loading", "message": "the hub is still reading its sessions; try again shortly"}}"#.utf8))

    func local() throws -> LocalHub {
        let store = HubDeviceStore(url: dir.appending(path: "app-device.json"))
        try store.save(HubCredential(deviceId: "d1", credential: "secret"), for: "127.0.0.1:8477")
        return LocalHub(locator: FakeLocator(address: "127.0.0.1:8477"), store: store) {
            HubClient(baseURL: $0, credential: $1, session: HubStub.session(), streamSession: HubStub.session())
        }
    }

    /// Answers the chat's other reads; `row` answers `GET /v1/sessions`.
    func answer(row: @escaping @Sendable (URLRequest) -> (Int, Data)) {
        HubStub.requests = []
        HubStub.handler = { req in
            switch req.url?.path {
            case "/v1/sessions": return row(req)
            case "/v1/inbox": return (200, Data(#"{"items": []}"#.utf8))
            case "/v1/sessions/claude:s1/messages":
                return (200, Data(#"{"messages": [{"type": "message.appended", "seq": 1, "data": {"kind": "user", "text": "go"}}], "has_more": false}"#.utf8))
            default: return (404, Data())
            }
        }
    }

    func open(_ chat: SessionChatModel) async {
        await chat.start()
        chat.stop()
        await chat.settleReads()
    }

    func rowAsks() -> [URLRequest] {
        HubStub.requests.filter { $0.url?.path == "/v1/sessions" }
    }

    @Test func theChatReadsOnlyItsOwnRow() async throws {
        answer { _ in (200, Data(#"{"sessions": [{"key": "claude:s1"}]}"#.utf8)) }
        let chat = SessionChatModel(key: "claude:s1", hub: try local())
        await open(chat)
        #expect(!chat.missing)
        #expect(chat.row?.key == "claude:s1")
        #expect(rowAsks().map { HubStub.query($0)["key"] } == ["claude:s1"])
    }

    @Test func theChatWaitsOutAHubStillReadingItsSessions() async throws {
        let asks = Mutex(0)
        answer { _ in
            asks.withLock { $0 += 1 }
            return asks.withLock { $0 } <= 2 ? Self.loading
                : (200, Data(#"{"sessions": [{"key": "claude:s1"}]}"#.utf8))
        }
        let chat = SessionChatModel(key: "claude:s1", hub: try local())
        let waits = Mutex<[Duration]>([])
        chat.catalogSleep = { delay in waits.withLock { $0.append(delay) } }
        await open(chat)
        #expect(!chat.missing)
        #expect(chat.loadError == nil)
        #expect(chat.items.map(\.id) == ["m1"])
        #expect(waits.withLock { $0 } == [.seconds(1), .seconds(2)])
    }

    /// A hub keeps a harness whose parser fails loading for 10 minutes,
    /// and a Tasks row opens such a key: past the listed waits the chat
    /// keeps asking every 30 s until the hub answers otherwise.
    @Test func theChatKeepsAskingForAsLongAsTheHubKeepsAHarnessLoading() async throws {
        let asks = Mutex(0)
        answer { _ in
            asks.withLock { $0 += 1 }
            return asks.withLock { $0 } <= 30 ? Self.loading
                : (200, Data(#"{"sessions": [{"key": "claude:s1"}]}"#.utf8))
        }
        let chat = SessionChatModel(key: "claude:s1", hub: try local())
        let waits = Mutex<[Duration]>([])
        chat.catalogSleep = { delay in waits.withLock { $0.append(delay) } }
        await open(chat)
        #expect(chat.loadError == nil)
        #expect(chat.items.map(\.id) == ["m1"])
        let all = waits.withLock { $0 }
        #expect(all.count == 30)
        #expect(Array(all.prefix(5)) == [.seconds(1), .seconds(2), .seconds(4), .seconds(8), .seconds(15)])
        #expect(all.dropFirst(5).allSatisfy { $0 == .seconds(30) })
    }

    /// A chat closed while the hub was still reading it showed no
    /// history: it posts no read, so the hub's cursor stays where it was.
    @Test func aChatClosedBeforeItsHistoryShowedPostsNoRead() async throws {
        answer { _ in Self.loading }
        let chat = SessionChatModel(key: "claude:s1", hub: try local())
        chat.catalogSleep = { _ in await chat.stop() }
        await chat.start()
        await chat.settleReads()
        #expect(!HubStub.requests.contains { $0.httpMethod == "POST" })
    }

    @Test func aHubStillReadingAfterEveryWaitIsAnErrorNotAMissingSession() async throws {
        answer { _ in Self.loading }
        let chat = SessionChatModel(key: "claude:s1", hub: try local())
        chat.catalogRetryDelays = [.zero, .zero]
        chat.catalogRetryFloor = nil
        chat.catalogSleep = { _ in }
        await open(chat)
        #expect(!chat.missing)
        #expect(chat.loadError == "The hub is still reading its sessions. Try again shortly.")
        #expect(rowAsks().count == 3)
    }

    @Test func aChatStoppedWhileWaitingAsksNoMore() async throws {
        answer { _ in Self.loading }
        let chat = SessionChatModel(key: "claude:s1", hub: try local())
        chat.catalogSleep = { _ in await chat.stop() }
        await chat.start()
        #expect(rowAsks().count == 1)
        #expect(!chat.missing)
        #expect(chat.loadError == nil)
    }

    @Test func aRowTheHubDoesntHoldIsMissing() async throws {
        answer { _ in (404, Data(#"{"error": {"code": "unknown_session", "message": "no such session"}}"#.utf8)) }
        let chat = SessionChatModel(key: "claude:s1", hub: try local())
        await open(chat)
        #expect(chat.missing)
        #expect(chat.loadError == "The hub doesn't list this session.")
    }

    @Test func theSessionsPageKeepsWhatTheHubListedWhileItReads() async throws {
        let hub = try local()
        let answers = Mutex<[(Int, Data)]>([
            (200, Data(#"{"sessions": [{"key": "claude:a", "model": "claude-opus-4-5", "pinned": true, "pinned_at": 1}]}"#.utf8)),
            Self.loading,
            (200, Data(#"{"sessions": [{"key": "claude:a"}, {"key": "codex:b"}]}"#.utf8)),
        ])
        HubStub.requests = []
        HubStub.handler = { _ in answers.withLock { $0.count > 1 ? $0.removeFirst() : $0[0] } }
        let waits = Mutex<[Duration]>([])
        hub.catalogSleep = { delay in waits.withLock { $0.append(delay) } }
        await hub.refreshKeys()
        #expect(hub.keys == .known(["claude:a"]))
        // The hub restarted: rows, model and pin stay; the list is asked
        // for again.
        await hub.refreshKeys()
        #expect(hub.keys == .known(["claude:a"]))
        #expect(hub.hubRows.map(\.key) == ["claude:a"])
        #expect(hub.model(for: "claude:a") == "claude-opus-4-5")
        #expect(hub.overlay["claude:a"]?.pinned == true)
        let retry = try #require(hub.catalogRetry)
        await retry.value
        #expect(hub.keys == .known(["claude:a", "codex:b"]))
        #expect(waits.withLock { $0 } == [.seconds(1)])
        #expect(hub.catalogRetry == nil)
    }

    @Test func anyOtherAnswerStartsTheWaitsAfresh() async throws {
        let hub = try local()
        let answers = Mutex<[(Int, Data)]>([Self.loading, (500, Data()), Self.loading])
        HubStub.requests = []
        HubStub.handler = { _ in answers.withLock { $0.count > 1 ? $0.removeFirst() : $0[0] } }
        let waits = Mutex<[Duration]>([])
        // Each wait records itself; the ask after it is the test's.
        hub.catalogSleep = { delay in waits.withLock { $0.append(delay) } }
        await hub.refreshKeys()             // 503: waits 1 s, then asks
        await hub.catalogRetry?.value       // 500: the run of 503s ends
        await hub.refreshKeys()             // 503 again: from 1 s
        await hub.catalogRetry?.value
        #expect(Array(waits.withLock { $0 }.prefix(2)) == [.seconds(1), .seconds(1)])
    }

    @Test func aHarnessStillLoadingKeepsItsRowsAndOpensItsChats() async throws {
        let hub = try local()
        let answers = Mutex<[(Int, Data)]>([
            (200, Data(#"{"sessions": [{"key": "claude:a", "pinned": true, "pinned_at": 1}, {"key": "codex:b"}, {"key": "claude:r@sat1"}]}"#.utf8)),
            // The hub restarted and its claude parser fails: no claude rows.
            (200, Data(#"{"sessions": [{"key": "codex:c"}], "loading_harnesses": ["claude"]}"#.utf8)),
            (200, Data(#"{"sessions": [{"key": "codex:c"}], "loading_harnesses": []}"#.utf8)),
        ])
        HubStub.requests = []
        HubStub.handler = { _ in answers.withLock { $0.count > 1 ? $0.removeFirst() : $0[0] } }
        let waits = Mutex<[Duration]>([])
        hub.catalogSleep = { delay in waits.withLock { $0.append(delay) } }
        await hub.refreshKeys()
        await hub.refreshKeys()
        #expect(HubStub.requests.allSatisfy { HubStub.query($0)["partial"] == "1" })
        // Its claude row stays with its pin; codex:b is gone (codex was
        // read); the satellite row is the hub's to keep, not ours.
        #expect(hub.keys == .known(["claude:a", "codex:c"]))
        #expect(hub.overlay["claude:a"]?.pinned == true)
        #expect(hub.loadingHarnesses == ["claude"])
        #expect(hub.opensChat("claude:new"))
        #expect(!hub.opensChat("codex:b"))
        #expect(!hub.opensChat("claude:gone@sat1"))
        // It asks again, and once claude is read the list is the truth.
        await hub.catalogRetry?.value
        #expect(hub.keys == .known(["codex:c"]))
        #expect(!hub.opensChat("claude:new"))
        #expect(waits.withLock { $0 } == [.seconds(1)])
    }

    @Test func aKeptRowKeepsThePinAndNameConfirmedSince() async throws {
        let hub = try local()
        let answers = Mutex<[(Int, Data)]>([
            (200, Data(#"{"sessions": [{"key": "claude:a", "title": "old", "harness_title": "old"}]}"#.utf8)),
            (200, Data(#"{"sessions": [], "loading_harnesses": ["claude"]}"#.utf8)),
        ])
        HubStub.requests = []
        HubStub.handler = { _ in answers.withLock { $0.count > 1 ? $0.removeFirst() : $0[0] } }
        hub.catalogRetryDelays = []
        await hub.refreshKeys()
        // Pinned and renamed here, and the hub answered.
        hub.noteMeta("claude:a", HubMetaReply(title: "Mine", harnessTitle: "old", pinned: true, pinnedAt: 9))
        await hub.refreshKeys()
        #expect(hub.keys == .known(["claude:a"]))
        #expect(hub.overlay["claude:a"]?.pinned == true)
        #expect(hub.overlay["claude:a"]?.title == "Mine")
    }

    @Test func aKeptRowKeepsItsReadMark() async throws {
        let hub = try local()
        let answers = Mutex<[(Int, Data)]>([
            (200, Data(#"{"sessions": [{"key": "claude:a", "unread": true, "last_active_at": 5}]}"#.utf8)),
            (200, Data(#"{"sessions": [], "loading_harnesses": ["claude"]}"#.utf8)),
        ])
        HubStub.requests = []
        HubStub.handler = { _ in answers.withLock { $0.count > 1 ? $0.removeFirst() : $0[0] } }
        hub.catalogRetryDelays = []
        await hub.refreshKeys()
        // Read here: a mark covers the activity the hub still calls unread.
        hub.unread.mark("claude:a", activity: 5, now: 10)
        await hub.refreshKeys()
        #expect(hub.unread.marks["claude:a"] == 10)
        #expect(!hub.unread.isUnread("claude:a", serverUnread: true, lastActiveAt: 5))
    }

    @Test func itKeepsAskingUntilTheHubHasReadEverything() async throws {
        let hub = try local()
        let asks = Mutex(0)
        HubStub.requests = []
        HubStub.handler = { _ in
            asks.withLock { $0 += 1 }
            return asks.withLock { $0 } < 5
                ? (200, Data(#"{"sessions": [], "loading_harnesses": ["claude"]}"#.utf8))
                : (200, Data(#"{"sessions": [], "loading_harnesses": []}"#.utf8))
        }
        // Fewer waits than asks: past the last, it asks at the last delay.
        hub.catalogRetryDelays = [.zero, .seconds(15)]
        let waits = Mutex<[Duration]>([])
        hub.catalogSleep = { delay in waits.withLock { $0.append(delay) } }
        await hub.refreshKeys()
        var turns = 0
        while let retry = hub.catalogRetry, turns < 10 {
            await retry.value
            turns += 1
        }
        #expect(asks.withLock { $0 } == 5)
        #expect(waits.withLock { $0 } == [.zero, .seconds(15), .seconds(15), .seconds(15)])
        #expect(hub.loadingHarnesses.isEmpty)
        #expect(hub.catalogRetry == nil)
    }

    @Test func nothingReadYetOpensEveryLocalChat() async throws {
        let hub = try local()
        HubStub.requests = []
        HubStub.handler = { _ in
            (200, Data(#"{"sessions": [{"key": "claude:r@sat1"}], "loading_harnesses": ["*"]}"#.utf8))
        }
        hub.catalogRetryDelays = []
        await hub.refreshKeys()
        #expect(hub.keys == .known(["claude:r@sat1"]))
        #expect(hub.opensChat("claude:a"))
        #expect(hub.opensChat("codex:b"))
        #expect(!hub.opensChat("claude:x@sat1"))
    }

    @Test func keepingFollowsTheHarnessesNamed() {
        let previous = [HubSessionRow(key: "claude:a"), HubSessionRow(key: "codex:b"), HubSessionRow(key: "claude:r@m2")]
        let fresh = [HubSessionRow(key: "codex:c")]
        func keys(_ loading: [String]) -> [String] {
            HubSessionList(sessions: fresh, loadingHarnesses: loading).keeping(previous).map(\.key)
        }
        #expect(keys([]) == ["codex:c"])
        #expect(keys(["claude"]) == ["codex:c", "claude:a"])
        #expect(keys(["*"]) == ["codex:c", "claude:a", "codex:b"])
        #expect(HubSessionList(sessions: [HubSessionRow(key: "claude:a")], loadingHarnesses: ["claude"])
            .keeping(previous).map(\.key) == ["claude:a"])
    }

    @Test func theSessionsPageStopsAskingAfterEveryWait() async throws {
        let hub = try local()
        HubStub.requests = []
        HubStub.handler = { _ in Self.loading }
        hub.catalogRetryDelays = [.zero]
        hub.catalogSleep = { _ in }
        await hub.refreshKeys()
        await hub.catalogRetry?.value
        // One ask, one more after the only wait, then no more.
        #expect(HubStub.requests.count == 2)
        #expect(hub.catalogRetry == nil)
        #expect(hub.keys == .unknown)
    }
}
}
