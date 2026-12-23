import Foundation
import Testing
@testable import SWECore

/// The control pane's rules (docs/specs/G38-mcp-two-panes.md): which
/// servers a harness is given, how each reaches it, and what the Add
/// servers sheet offers. Each rule holds for both shapes of the list: the
/// one before G39, which has no `given_to`, and the one with it.
@Suite struct McpHarnessBoardTests {
    private func service(_ id: String, title: String? = nil, on: Bool = true, tools: Int? = 8,
                         category: String = "dev") -> WarpGateService {
        WarpGateService(id: id, title: title, category: category, source: "builtin", on: on, tools: tools)
    }

    /// A gateway that is on, with `shared` running behind it.
    private func gateway(single: Bool = false, shared: [WarpGateService] = [],
                         connected: Set<String> = [], phase: WarpGatePhase = .on) -> McpGatewayFacts {
        McpGatewayFacts(phase: phase, endpoint: "http://127.0.0.1:8478/mcp", single: single,
                        services: Dictionary(uniqueKeysWithValues: shared.map { ($0.id, $0) }),
                        connected: connected)
    }

    private func server(_ name: String, in harnesses: [String] = [], off: [String] = [],
                        givenTo: [String]? = nil, url: String? = nil, inHub: Bool = true,
                        variants: [[String]]? = nil, type: String? = nil) -> McpServer {
        McpServer(name: name, transport: url == nil ? "stdio" : "http", command: url == nil ? "run-\(name)" : nil,
                  url: url, harnesses: harnesses, conflict: (variants?.count ?? 1) > 1, variants: variants,
                  inHub: inHub, remoteIn: url == nil ? [] : harnesses + ["swe", "quiver"],
                  disabledIn: off, type: type, givenTo: givenTo)
    }

    // MARK: The three states

    @Test func withoutGivenToAServerIsGivenWhenTheHarnessHoldsIt() {
        let one = server("a", in: ["claude"], off: ["codex"])
        #expect(McpHarnessBoard.state(of: one, in: "claude", gateway: .none) == .given)
        #expect(McpHarnessBoard.state(of: one, in: "codex", gateway: .none) == .turnedOff)
        #expect(McpHarnessBoard.state(of: one, in: "cursor", gateway: .none) == .notGiven)
    }

    @Test func givenToDecidesWhenTheListHasIt() {
        // claude reaches it through its warp-gate entry, so it holds none.
        let one = server("a", in: [], off: ["codex"], givenTo: ["claude"])
        let facts = gateway(single: true, shared: [service("a")], connected: ["claude", "cursor"])
        #expect(McpHarnessBoard.state(of: one, in: "claude", gateway: facts) == .given)
        // Connected, but the list says it is not given: the list wins.
        #expect(McpHarnessBoard.state(of: one, in: "cursor", gateway: facts) == .notGiven)
        #expect(McpHarnessBoard.state(of: one, in: "codex", gateway: facts) == .turnedOff)
    }

    @Test func inSingleModeASharedServerIsGivenToEveryConnectedHarnessUntilG39() {
        let shared = server("a", in: [], off: ["codex"])
        let facts = gateway(single: true, shared: [service("a")], connected: ["claude", "codex"])
        #expect(McpHarnessBoard.state(of: shared, in: "claude", gateway: facts) == .given)
        // Nothing filters by harness yet: the off list does not keep it out.
        #expect(McpHarnessBoard.state(of: shared, in: "codex", gateway: facts) == .given)
        // A harness that holds no warp-gate entry is not reached.
        #expect(McpHarnessBoard.state(of: shared, in: "cursor", gateway: facts) == .notGiven)
        // Nor in `per_server` mode, where each harness holds its own entry.
        let perServer = gateway(single: false, shared: [service("a")], connected: ["claude"])
        #expect(McpHarnessBoard.state(of: shared, in: "claude", gateway: perServer) == .notGiven)
    }

    @Test func aGatewayThatIsOffReachesNothing() {
        let shared = server("a", in: [])
        let off = gateway(single: true, shared: [service("a")], connected: ["claude"], phase: .off)
        #expect(McpHarnessBoard.state(of: shared, in: "claude", gateway: off) == .notGiven)
    }

    @Test func theSwitchOfASharedServerIsLockedOnlyBeforeG39() {
        let facts = gateway(single: true, shared: [service("a")], connected: ["claude"])
        let before = McpHarnessBoard.make(servers: [server("a", in: [])], harness: "claude", gateway: facts)
        #expect(before.given.map(\.lock) == [McpHarnessBoard.singleLock])
        #expect(McpHarnessBoard.singleLock == "Every connected harness reaches it until warp-gate filters by harness.")
        let after = McpHarnessBoard.make(servers: [server("a", in: [], givenTo: ["claude"])], harness: "claude",
                                         gateway: facts)
        #expect(after.given.map(\.lock) == [nil])
        // A copy the harness holds itself switches off as usual.
        let own = McpHarnessBoard.make(servers: [server("b", in: ["claude"])], harness: "claude", gateway: facts)
        #expect(own.given.map(\.lock) == [nil])
        // A harness that is not connected switches its own copy of a shared server.
        let other = McpHarnessBoard.make(servers: [server("a", in: ["cursor"])], harness: "cursor", gateway: facts)
        #expect(other.given.map(\.lock) == [nil])
        // A connected one that kept a copy of its own still reaches it through the entry.
        let both = McpHarnessBoard.make(servers: [server("a", in: ["claude"])], harness: "claude", gateway: facts)
        #expect(both.given.map(\.lock) == [McpHarnessBoard.singleLock])
    }

    /// The invariant the page leans on: every server a harness is shown for
    /// is in exactly one place, and the counts add up, whatever the shape.
    @Test func everyServerIsInExactlyOnePlaceForEveryHarness() {
        let harnesses = ["claude", "claude-desktop", "codex", "cursor"]
        let shared = service("shared")
        let servers = [
            server("a", in: ["claude", "codex"]),
            server("b", in: ["claude"], off: ["codex"]),
            server("shared", in: [], off: ["codex"]),
            server("remote", in: ["claude"], url: "https://x.example/mcp"),
            server("hub-only", in: []),
            server("loose", in: ["cursor"], inHub: false),
        ]
        for withGivenTo in [false, true] {
            for single in [false, true] {
                let facts = gateway(single: single, shared: [shared], connected: ["claude", "cursor"])
                let listed = servers.map { server -> McpServer in
                    guard withGivenTo else { return server }
                    let given = harnesses.filter {
                        McpHarnessBoard.state(of: server, in: $0, gateway: facts) == .given
                    }
                    return self.server(server.name, in: server.harnesses, off: server.disabledIn,
                                       givenTo: given, url: server.url, inHub: server.inHub)
                }
                for harness in harnesses {
                    let board = McpHarnessBoard.make(servers: listed, harness: harness, gateway: facts)
                    let places = board.given.map(\.id) + board.turnedOff.map(\.id)
                    #expect(Set(places).count == places.count)
                    // Every hub server the harness does not have is offered.
                    let hubMissing = listed.filter { $0.inHub && !places.contains($0.name) }.count
                    let turnedOffInHub = board.turnedOff.filter(\.server.inHub).count
                    #expect(board.candidates.count == hubMissing + turnedOffInHub)
                    #expect(board.given.allSatisfy { $0.state == .given })
                    #expect(board.turnedOff.allSatisfy { $0.state == .turnedOff })
                }
            }
        }
    }

    // MARK: Rows

    @Test func aRowsDetailNamesHowTheServerReachesTheHarness() {
        let shared = service("gh", tools: 41)
        let facts = gateway(shared: [shared])
        let board = McpHarnessBoard.make(
            servers: [server("gh", in: ["claude"], url: "http://127.0.0.1:8478/mcp/gh"),
                      server("local", in: ["claude"]),
                      server("remote", in: ["claude"], url: "https://x.example/mcp")],
            harness: "claude", gateway: facts)
        let details = Dictionary(uniqueKeysWithValues: board.given.map { ($0.id, $0.route.detail) })
        #expect(details["gh"] == "Through Warp-Gate · 41 tools")
        #expect(details["local"] == "Own copy · local")
        #expect(details["remote"] == "Own copy · remote")
        #expect(McpRoute.gateway(tools: 1).detail == "Through Warp-Gate · 1 tool")
        #expect(McpRoute.gateway(tools: nil).detail == "Through Warp-Gate")
    }

    @Test func aHarnessThatTakesCommandsOnlyKeepsItsOwnCopyOfAGatewayService() {
        let facts = gateway(shared: [service("gh")])
        let desktop = McpHarnessBoard.make(servers: [server("gh", in: ["claude-desktop"])],
                                           harness: "claude-desktop", gateway: facts)
        #expect(desktop.given.map(\.route) == [.ownLocal])
        // In `single` mode only a connected harness goes through the gate.
        let single = gateway(single: true, shared: [service("gh")], connected: ["claude"])
        let codex = McpHarnessBoard.make(servers: [server("gh", in: ["codex"])], harness: "codex", gateway: single)
        #expect(codex.given.map(\.route) == [.ownLocal])
    }

    @Test func aCommandKeptInPlaceOfTheGatewayUrlIsAnOwnCopy() {
        let facts = gateway(shared: [service("gh", tools: 41)])
        // The harness holds the server's command, not the gateway's URL.
        let kept = McpServer(name: "gh", command: "run-gh", harnesses: ["claude"], inHub: true, remoteIn: [])
        let board = McpHarnessBoard.make(servers: [kept], harness: "claude", gateway: facts)
        #expect(board.given.map(\.route) == [.ownLocal])
        // One that holds the URL goes through the gate.
        let url = server("gh", in: ["claude"], url: "http://127.0.0.1:8478/mcp/gh")
        #expect(McpHarnessBoard.make(servers: [url], harness: "claude", gateway: facts).given.map(\.route)
            == [.gateway(tools: 41)])
        // An older swe that does not say where the entry points keeps the gateway answer.
        let unknown = McpServer(name: "gh", command: "run-gh", harnesses: ["claude"], inHub: true)
        #expect(McpHarnessBoard.make(servers: [unknown], harness: "claude", gateway: facts).given.map(\.route)
            == [.gateway(tools: 41)])
    }

    @Test func withNoWarpGateEveryServerIsAnOwnCopy() {
        let board = McpHarnessBoard.make(
            servers: [server("a", in: ["claude"]), server("b", in: ["claude"], url: "https://x.example/mcp")],
            harness: "claude", gateway: .none)
        #expect(board.given.map(\.route) == [.ownLocal, .ownRemote])
        #expect(McpGatewayLine.of(.none).title == "Warp-Gate is not installed")
    }

    @Test func titlesComeFromTheHubAndFallBackToTheId() {
        let facts = gateway(shared: [service("dv__github", title: "GitHub")])
        let board = McpHarnessBoard.make(
            servers: [server("dv__github", in: ["claude"]), server("zeta", in: ["claude"]),
                      server("alpha", in: ["claude"])],
            harness: "claude", gateway: facts)
        // Sorted by the title shown, case aside.
        #expect(board.given.map(\.title) == ["alpha", "GitHub", "zeta"])
    }

    @Test func differsFromTheHubMarksTheHarnessesOutsideTheMajority() {
        let split = server("docs", in: ["claude", "codex", "cursor"],
                           variants: [["claude"], ["codex", "cursor"]])
        #expect(McpHarnessBoard.tag(of: split, in: "claude") == .differsFromHub)
        #expect(McpHarnessBoard.tag(of: split, in: "codex") == nil)
        #expect(McpHarnessBoard.tag(of: split, in: "cursor") == nil)
        // A tie keeps definition A, the first one, as the reference.
        let tie = server("docs", in: ["claude", "codex"], variants: [["claude"], ["codex"]])
        #expect(McpHarnessBoard.tag(of: tie, in: "claude") == nil)
        #expect(McpHarnessBoard.tag(of: tie, in: "codex") == .differsFromHub)
        // A harness that holds nothing has nothing to differ.
        #expect(McpHarnessBoard.tag(of: split, in: "opencode") == nil)
    }

    @Test func aServerFoundInAHarnessOnlyIsNotInTheHubYet() {
        let loose = server("loose", in: ["cursor"], inHub: false)
        let board = McpHarnessBoard.make(servers: [loose], harness: "cursor")
        #expect(board.given.first?.tag == .notInHub)
        #expect(McpRowTag.notInHub.title == "Not in the hub yet")
        #expect(McpRowTag.differsFromHub.title == "Differs from the hub")
        // It is nobody else's to add: no hub definition to write.
        #expect(McpHarnessBoard.make(servers: [loose], harness: "codex").candidates.isEmpty)
    }

    @Test func aTurnedOffRowNamesNoRoute() {
        let facts = gateway(shared: [service("gh", tools: 41)])
        let off = server("gh", in: ["claude"], off: ["codex"], url: "http://127.0.0.1:8478/mcp/gh")
        let local = server("local", in: ["claude"], off: ["codex"])
        let board = McpHarnessBoard.make(servers: [off, local], harness: "codex", gateway: facts)
        #expect(board.turnedOff.map(\.detail) == ["Remote", "Local"])
        // A given row keeps its route.
        #expect(McpHarnessBoard.make(servers: [off], harness: "claude", gateway: facts).given.map(\.detail)
            == ["Through Warp-Gate · 41 tools"])
    }

    @Test func theSwitchOfATurnedOffServerAtAUrlIsLockedForAHarnessThatTakesCommandsOnly() {
        let off = server("remote", in: [], off: ["claude-desktop"], url: "https://x.example/mcp")
        let board = McpHarnessBoard.make(servers: [off, server("local", in: [], off: ["claude-desktop"])],
                                         harness: "claude-desktop")
        #expect(board.turnedOff.map(\.lock) == [nil, "Takes local servers only"])
        // Any other harness switches it back on.
        #expect(McpHarnessBoard.make(servers: [server("remote", in: [], off: ["codex"], url: "https://x.example/mcp")],
                                     harness: "codex").turnedOff.map(\.lock) == [nil])
    }

    @Test func aHarnessGivenAServerAndTurnedOffForItIsGivenWithALockedSwitch() {
        // Behind a `warp-gate` entry that cannot filter by harness it still reaches the server.
        let both = server("a", in: [], off: ["codex"], givenTo: ["codex"])
        let facts = gateway(single: true, shared: [service("a")], connected: ["codex"])
        let board = McpHarnessBoard.make(servers: [both], harness: "codex", gateway: facts)
        #expect(board.given.map(\.id) == ["a"])
        #expect(board.turnedOff.isEmpty)
        #expect(board.given.map(\.lock) == [McpHarnessBoard.singleLock])
        #expect(board.candidates.isEmpty)
        // Turned off and not given stays turned off.
        let off = server("a", in: [], off: ["codex"], givenTo: ["claude"])
        #expect(McpHarnessBoard.make(servers: [off], harness: "codex").turnedOff.map(\.id) == ["a"])
    }

    /// A harness on the off list that holds its own copy again (put back by
    /// hand) is given it, and `disable` takes that copy out: the switch works.
    @Test func anOwnCopyOnTheOffListSwitchesOffInPerServerMode() {
        let own = server("a", in: ["codex"], off: ["codex"], givenTo: ["codex"])
        for facts in [gateway(shared: [service("a")], connected: []), .none,
                      // `single`, but codex holds no `warp-gate` entry.
                      gateway(single: true, shared: [service("a")], connected: ["claude"])] {
            let board = McpHarnessBoard.make(servers: [own], harness: "codex", gateway: facts)
            #expect(board.given.map(\.id) == ["a"])
            #expect(board.given.map(\.lock) == [nil])
        }
    }

    /// Before G39 a harness that put an entry back by hand after it was
    /// turned off holds the entry and keeps the off mark: it is given, and
    /// `disable` takes the entry out again.
    @Test func anEntryPutBackUnderAnOldOffMarkIsGiven() {
        let back = server("a", in: ["codex"], off: ["codex"])
        let board = McpHarnessBoard.make(servers: [back], harness: "codex", gateway: gateway(shared: [service("a")]))
        #expect(board.given.map(\.id) == ["a"])
        #expect(board.given.map(\.lock) == [nil])
        #expect(board.turnedOff.isEmpty)
        #expect(board.candidates.isEmpty)
        // Connected in `single` mode it still reaches the server through the one entry: locked.
        let single = gateway(single: true, shared: [service("a")], connected: ["codex"])
        #expect(McpHarnessBoard.make(servers: [back], harness: "codex", gateway: single).given.map(\.lock)
            == [McpHarnessBoard.singleLock])
        // With no entry held, the mark keeps it turned off.
        #expect(McpHarnessBoard.make(servers: [server("a", in: [], off: ["codex"])], harness: "codex")
            .turnedOff.map(\.id) == ["a"])
        // A failed gateway read does not unsettle an entry the harness holds.
        let failed = McpGatewayFacts(phase: .failed("x"), services: ["a": service("a")], list: .failed)
        #expect(failed.unsettled(back, in: "codex") == nil)
    }

    // MARK: A gateway not read yet, or not readable (the table on McpGatewayFacts)

    /// A shared server and a plain one, neither with `given_to`, that claude
    /// does not hold; and one that claude holds.
    private var unplaced: [McpServer] {
        [server("shared", in: [], off: ["claude"]), server("plain", in: []), server("held", in: ["claude"])]
    }

    @Test func rowStatusStillOutWaitsForEveryServerWithoutGivenTo() {
        let plain = server("a", in: ["claude"])
        let listed = server("b", in: ["claude"], givenTo: ["claude"])
        #expect(McpGatewayFacts.loading.waits(for: [plain, listed]))
        // The list's own answer needs no gateway.
        #expect(!McpGatewayFacts.loading.waits(for: [listed]))
        #expect(!McpGatewayFacts.none.waits(for: [plain]))
        #expect(!gateway(shared: []).waits(for: [plain]))
    }

    @Test func rowSingleModeWaitsForTheServiceListNotOnlyTheStatus() {
        // The model has published the status (on, `single`) and not the list:
        // no service and no connected harness is known yet.
        let reading = gateway(single: true, shared: [], connected: []).with(list: .reading)
        #expect(reading.waits(for: unplaced))
        #expect(McpHarnessBoard.make(servers: unplaced, harness: "claude", gateway: reading)
            .candidates.allSatisfy { $0.unavailable == McpHarnessBoard.gatewayReadingReason })
        // Once the list is in, the shared server is placed: claude reaches it.
        let read = gateway(single: true, shared: [service("shared")], connected: ["claude"])
        #expect(!read.waits(for: unplaced))
        #expect(McpHarnessBoard.state(of: unplaced[0], in: "claude", gateway: read) == .given)
        // A list with `given_to` never waits.
        #expect(!reading.waits(for: [server("shared", in: [], givenTo: ["claude"])]))
    }

    @Test func rowPerServerModePlacesEveryServerWhileTheListIsOut() {
        for list in [McpGatewayRead.reading, .failed] {
            let facts = gateway(shared: [], connected: []).with(list: list)
            #expect(!facts.waits(for: unplaced))
            let board = McpHarnessBoard.make(servers: unplaced, harness: "claude", gateway: facts)
            #expect(board.given.map(\.id) == ["held"])
            #expect(board.turnedOff.map(\.lock) == [nil])
            #expect(board.candidates.allSatisfy { $0.unavailable == nil })
            #expect(board.gatewayNote == nil)
        }
    }

    @Test func rowAServerClaudeHoldsIsGivenWhateverTheGatewaySays() {
        for facts in [McpGatewayFacts.loading, McpGatewayFacts(phase: .failed("x"), services: ["held": service("held")]),
                      gateway(single: true).with(list: .failed)] {
            #expect(facts.unsettled(unplaced[2], in: "claude") == nil)
            #expect(McpHarnessBoard.state(of: unplaced[2], in: "claude", gateway: facts) == .given)
        }
    }

    @Test func rowStatusFailedLocksOnlyTheServersMarkedShared() {
        // The last list read (kept through the failed one) runs `shared`.
        let facts = McpGatewayFacts(phase: .failed("no answer"), services: ["shared": service("shared")],
                                    list: .failed)
        #expect(!facts.waits(for: unplaced))
        let board = McpHarnessBoard.make(servers: unplaced + [server("listed", in: [], givenTo: [])],
                                         harness: "claude", gateway: facts)
        // Turned off, and maybe reached through the entry: the switch waits.
        #expect(board.turnedOff.map { "\($0.id):\($0.lock ?? "-")" } == ["shared:Warp-Gate could not be read"])
        let reasons = Dictionary(uniqueKeysWithValues: board.candidates.map { ($0.id, $0.unavailable) })
        #expect(reasons["shared"] == .some("Warp-Gate could not be read"))
        // A server the gateway never ran stays addable, and so does one the
        // list places by `given_to`.
        #expect(reasons["plain"] == .some(nil))
        #expect(reasons["listed"] == .some(nil))
        #expect(board.gatewayNote?.hasPrefix("Warp-Gate could not be read") == true)
        let listed = McpHarnessBoard.make(servers: [server("shared", in: [], givenTo: [])], harness: "claude",
                                          gateway: facts)
        #expect(listed.gatewayNote == nil)
    }

    @Test func rowStatusFailedWithNoListEverReadMarksSharedByTheGatewayURL() {
        // swe too old for `gateway status`, or it failed before any list was
        // read: only the list's own entries can mark a server shared.
        let facts = McpGatewayFacts(phase: .failed("no answer"), list: .failed)
        let viaGate = server("gh", in: ["codex"], url: "http://127.0.0.1:8478/mcp/gh")
        let board = McpHarnessBoard.make(servers: [viaGate, server("plain", in: [])], harness: "claude",
                                         gateway: facts)
        let reasons = Dictionary(uniqueKeysWithValues: board.candidates.map { ($0.id, $0.unavailable) })
        #expect(reasons["gh"] == .some("Warp-Gate could not be read"))
        #expect(reasons["plain"] == .some(nil))
        // Another server's URL, or one at another host, marks nothing.
        #expect(!McpHarnessBoard.isGatewayURL(server("gh", in: ["codex"], url: "http://127.0.0.1:8478/mcp/other")))
        #expect(!McpHarnessBoard.isGatewayURL(server("gh", in: ["codex"], url: "https://x.example/mcp/gh")))
        #expect(!McpHarnessBoard.isGatewayURL(server("gh", in: ["codex"], url: "http://127.0.0.1:/mcp/gh")))
    }

    @Test func rowSingleModeListFailedLocksTheServersMarkedShared() {
        let facts = gateway(single: true, shared: [service("shared")], connected: ["claude"]).with(list: .failed)
        let board = McpHarnessBoard.make(servers: unplaced, harness: "claude", gateway: facts)
        // The stale list is not trusted to place it: turned off, locked.
        #expect(board.given.map(\.id) == ["held"])
        #expect(board.turnedOff.map(\.lock) == [McpHarnessBoard.gatewayUnreadReason])
        let reasons = Dictionary(uniqueKeysWithValues: board.candidates.map { ($0.id, $0.unavailable) })
        #expect(reasons.count == 2)
        #expect(reasons["shared"] == .some(McpHarnessBoard.gatewayUnreadReason))
        #expect(reasons["plain"] == .some(nil))
        #expect(board.gatewayNote != nil)
    }

    @Test func rowAFirstReadThatFailsInSingleModeMarksNothingAndStillShowsTheNote() {
        // No list was ever read and no harness holds a `/mcp/<name>` URL:
        // nothing is marked shared, so nothing is locked, but claude, which
        // is connected, may reach servers placed as not given.
        let first = gateway(single: true, shared: [], connected: []).with(list: .failed)
        let board = McpHarnessBoard.make(servers: unplaced, harness: "claude", gateway: first)
        #expect(board.candidates.allSatisfy { $0.unavailable == nil })
        #expect(board.gatewayNote?.hasPrefix("Warp-Gate could not be read") == true)
        // The same with the status failed.
        let status = McpGatewayFacts(phase: .failed("x"), list: .failed)
        #expect(McpHarnessBoard.make(servers: unplaced, harness: "claude", gateway: status).gatewayNote != nil)
        // Not when every server carries `given_to`, nor in `per_server` mode.
        let listed = [server("a", in: [], givenTo: [])]
        #expect(McpHarnessBoard.make(servers: listed, harness: "claude", gateway: first).gatewayNote == nil)
        #expect(McpHarnessBoard.make(servers: unplaced, harness: "claude",
                                     gateway: gateway(shared: []).with(list: .failed)).gatewayNote == nil)
    }

    // MARK: The read after the pane's own write

    /// A stamp that moves when `moves` says, and counts the reads.
    private final class Clock {
        var time = Date(timeIntervalSince1970: 0)
        var reads = 0
        var recorded: [Date?] = []
    }

    @Test func aWriteIsReadOnceWhenNothingElseChangesTheFile() async {
        let clock = Clock()
        await McpRereadAfterWrite.run(stamp: { clock.time }, record: { clock.recorded.append($0) }) {
            clock.reads += 1
        }
        #expect(clock.reads == 1)
        #expect(clock.recorded == [Date(timeIntervalSince1970: 0)])
    }

    @Test func aChangeOnlyDuringTheFirstReadLeavesNothingToFollow() async {
        let clock = Clock()
        let moved = await McpRereadAfterWrite.run(stamp: { clock.time }, record: { clock.recorded.append($0) }) {
            clock.reads += 1
            if clock.reads == 1 { clock.time += 1 }
        }
        #expect(clock.reads == 2)
        #expect(!moved)
    }

    @Test func aChangeDuringTheReadIsReadOnceMoreAndNoMore() async {
        let clock = Clock()
        // A terminal writes mcp.json during every read.
        let moved = await McpRereadAfterWrite.run(stamp: { clock.time }, record: { clock.recorded.append($0) }) {
            clock.reads += 1
            clock.time += 1
        }
        #expect(clock.reads == 2)
        // The change during the second read is left for the watcher's path.
        #expect(moved)
        // The second read started after the time it recorded.
        #expect(clock.recorded == [Date(timeIntervalSince1970: 0), Date(timeIntervalSince1970: 1)])
    }

    @Test func rowAGatewayNotInstalledOrOffPlacesEverything() {
        for phase in [WarpGatePhase.notInstalled, .off] {
            let facts = McpGatewayFacts(phase: phase, single: true, services: ["shared": service("shared")],
                                        list: .failed)
            #expect(!facts.waits(for: unplaced))
            #expect(unplaced.allSatisfy { facts.unsettled($0, in: "claude") == nil })
        }
    }

    @Test func theModelsReadsMapToTheFacts() async throws {
        let status = try await SweClient(runner: FakeRunner(
            .init(status: 0, stdout: try fixture("swe-mcp-gateway-status"), stderr: ""))).gatewayStatus()
        let services = try await SweClient(runner: FakeRunner(
            .init(status: 0, stdout: try fixture("swe-mcp-gateway-services"), stderr: ""))).gatewayServices()
        await MainActor.run {
            #expect(McpGatewayFacts(WarpGateModel()) == .loading)
            // The status is in, the list asked for.
            #expect(McpGatewayFacts(WarpGateModel(status: status, services: nil, loading: true)).list == .reading)
            #expect(McpGatewayFacts(WarpGateModel(status: status, services: services)).list == .read)
            // A failed read keeps the last list for titles; it is not current.
            let failed = McpGatewayFacts(WarpGateModel(status: status, services: services, servicesError: "x"))
            #expect(failed.list == .failed)
            #expect(!failed.services.isEmpty)
            #expect(failed.services.keys.allSatisfy { !failed.serves($0) })
            // A read cut short with nothing to show and nothing reading.
            #expect(McpGatewayFacts(WarpGateModel(status: status, services: nil)).list == .failed)
        }
    }

    @Test func theGatewayLineCountsOnlyAListThatIsIn() {
        let shared = [service("a"), service("b")]
        #expect(McpGatewayLine.of(gateway(shared: shared).with(list: .reading)).state == "On")
        let failed = McpGatewayLine.of(gateway(shared: shared).with(list: .failed))
        #expect(failed.state == "On · services could not be read")
        #expect(failed.arrow == .yellow)
    }

    // MARK: The route while the gateway is unread

    @Test func aHarnessHoldingTheGatewaysEntryGoesThroughItWhetherOrNotTheGatewayAnswered() {
        // claude and codex hold swe's `/mcp/gh` URL; the desktop app its own command.
        let gh = McpServer(name: "gh", transport: "http", url: "http://127.0.0.1:8478/mcp/gh",
                           harnesses: ["claude", "codex", "claude-desktop"], variants: [["claude", "codex", "claude-desktop"]],
                           inHub: true, remoteIn: ["claude", "codex"])
        for facts in [McpGatewayFacts.loading, McpGatewayFacts(phase: .failed("x"), list: .failed),
                      gateway(shared: [service("gh", tools: 41)]).with(list: .failed),
                      gateway(shared: []).with(list: .reading)] {
            #expect(McpHarnessBoard.route(of: gh, in: "claude", gateway: facts) == .gateway(tools: nil))
            #expect(McpHarnessBoard.route(of: gh, in: "codex", gateway: facts) == .gateway(tools: nil))
            #expect(McpHarnessBoard.route(of: gh, in: "claude-desktop", gateway: facts) == .ownLocal)
        }
        // With the list in, the count shows.
        #expect(McpHarnessBoard.route(of: gh, in: "claude", gateway: gateway(shared: [service("gh", tools: 41)]))
            == .gateway(tools: 41))
        // A harness whose definition differs from the first holder's is not known to hold it.
        let split = McpServer(name: "gh", transport: "http", url: "http://127.0.0.1:8478/mcp/gh",
                              harnesses: ["claude", "cursor"], conflict: true, variants: [["claude"], ["cursor"]],
                              inHub: true, remoteIn: ["claude", "cursor"])
        #expect(McpHarnessBoard.route(of: split, in: "cursor", gateway: .loading) == .ownRemote)
        // With the gateway off or missing, an own copy is all there is.
        #expect(McpHarnessBoard.route(of: gh, in: "claude", gateway: .none) == .ownRemote)
    }

    @MainActor @Test func aReloadKeepsTheLastHealthResultsAndNeverProbes() async throws {
        let runner = ScriptedRunner([
            (["mcp", "list", "--json"], .init(status: 0, stdout: try fixture("swe-mcp-list"), stderr: "")),
            (["mcp", "status", "--json"], .init(status: 0, stdout: try fixture("swe-mcp-status"), stderr: ""))])
        let model = McpModel()
        await model.load(swe: SweClient(runner: runner), health: true)
        await model.reload(swe: SweClient(runner: runner))
        guard case .loaded(let inventory) = model.state else { Issue.record("not loaded"); return }
        // Only the one `status` run probed; the reload asked for the plain list.
        #expect(runner.calls.map { Array($0.prefix(2)) } == [["mcp", "status"], ["mcp", "list"]])
        #expect(inventory.servers.contains { $0.health != nil })
    }

    @Test func aTurnedOffRowCarriesNoTag() {
        let docs = server("docs", in: ["claude"], off: ["codex"], variants: [["claude"]])
        let board = McpHarnessBoard.make(servers: [docs], harness: "codex")
        #expect(board.turnedOff.map(\.tag) == [nil])
    }

    // MARK: Header, footer, rail

    @Test func theHeaderCountsWhatIsOnAndTurnedOff() {
        let servers = [server("a", in: ["claude"]), server("b", in: ["claude"]),
                       server("c", in: [], off: ["claude"]), server("d", in: [])]
        let board = McpHarnessBoard.make(servers: servers, harness: "claude")
        #expect(board.summary == "2 on · 1 turned off")
        #expect(McpHarnessBoard.make(servers: [server("a", in: ["claude"])], harness: "claude").summary == "1 on")
        #expect(McpHarnessBoard.make(servers: [], harness: "claude").summary == "0 on")
        // The footer counts what the sheet lists: turned off ones too.
        #expect(board.footer(name: "Claude Code") == "2 more servers are not in Claude Code.")
        #expect(McpHarnessBoard.make(servers: [server("a", in: [])], harness: "claude")
            .footer(name: "Codex") == "1 more server is not in Codex.")
        #expect(McpHarnessBoard.make(servers: [server("a", in: ["claude"])], harness: "claude")
            .footer(name: "Codex") == "Every server in the hub is in Codex.")
        #expect(McpHarnessBoard.make(servers: [], harness: "claude")
            .footer(name: "Codex") == "The hub holds no servers yet.")
    }

    @Test func theRailKeepsTheUsersOrderAndCountsWhatIsGiven() {
        let servers = [server("a", in: ["claude", "codex"]), server("b", in: ["codex"], off: ["claude"])]
        let rail = McpHarnessBoard.rail(harnesses: ["claude", "claude-desktop", "codex", "cursor"], servers: servers,
                                        order: ["codex", "cursor", "claude"])
        #expect(rail.map(\.harness) == ["codex", "cursor", "claude", "claude-desktop"])
        #expect(rail.map(\.given) == [2, 0, 1, 0])
        #expect(rail.map(\.turnedOff) == [0, 0, 1, 0])
    }

    @Test func orderingIgnoresNamesTheListLacksAndKeepsTheRest() {
        #expect(McpHarnessBoard.ordered(["b", "c", "a"], by: ["z", "a"]) == ["a", "b", "c"])
        #expect(McpHarnessBoard.ordered(["b", "a"], by: []) == ["b", "a"])
    }

    @Test func aHarnessThatTakesCommandsOnlySaysSo() {
        #expect(McpHarnessBoard.make(servers: [], harness: "claude-desktop").takesLocalOnly)
        #expect(!McpHarnessBoard.make(servers: [], harness: "claude").takesLocalOnly)
    }

    // MARK: The gateway line

    @Test func theGatewayLineReadsEachPhase() {
        let shared = [service("a"), service("b")]
        #expect(McpGatewayLine.of(gateway(shared: shared)).state == "On · 2 services")
        #expect(McpGatewayLine.of(gateway(shared: shared)).arrow == .green)
        #expect(McpGatewayLine.of(gateway(shared: [service("a")])).state == "On · 1 service")
        #expect(McpGatewayLine.of(gateway(shared: shared)).endpoint == "http://127.0.0.1:8478/mcp")
        #expect(McpGatewayLine.of(gateway(shared: shared, phase: .notAnswering(port: 8478))).arrow == .yellow)
        #expect(McpGatewayLine.of(gateway(shared: shared, phase: .off)).state == "Off")
        #expect(McpGatewayLine.of(.none).arrow == .grey)
        #expect(McpGatewayLine.of(.loading).state == nil)
        #expect(McpGatewayLine.of(McpGatewayFacts(phase: .failed("x"))).state == "Status unknown")
    }

    // MARK: The Add servers sheet

    @Test func theSheetOffersWhatTheHarnessDoesNotHold() {
        let facts = gateway(shared: [service("gate", title: "Gate", category: "dev")])
        let servers = [
            server("held", in: ["claude"]),
            server("gate", in: [], type: "dev"),
            server("off", in: [], off: ["claude"], type: "research"),
            server("never", in: [], type: "social"),
            server("loose", in: ["codex"], inHub: false),
        ]
        let board = McpHarnessBoard.make(servers: servers, harness: "claude", gateway: facts)
        let list = McpAddList.make(board.candidates)
        #expect(list.running.map(\.id) == ["gate"])
        #expect(list.hub.map(\.id) == ["never", "off"])
        #expect(list.total == 3)
        #expect(list.hub.first { $0.id == "off" }?.wasTurnedOff == true)
        #expect(list.hub.first { $0.id == "off" }?.detail == "Turned off · Research · Local")
        #expect(list.hub.first { $0.id == "never" }?.detail == "Social · Local")
    }

    @Test func searchAndCategoryNarrowTheSheet() {
        let servers = [server("dv__github", in: [], type: "dev"), server("so__hn", in: [], type: "social"),
                       server("notes", in: [])]
        let facts = gateway(shared: [service("dv__github", title: "GitHub"), service("so__hn", title: "Hacker News",
                                                                                      category: "social")])
        let all = McpHarnessBoard.make(servers: servers, harness: "claude", gateway: facts).candidates
        #expect(McpAddList.make(all, query: "hack").hub.isEmpty)
        #expect(McpAddList.make(all, query: "hack").running.map(\.id) == ["so__hn"])
        #expect(McpAddList.make(all, category: .dev).running.map(\.id) == ["dv__github"])
        // A category title matches too, and every word has to.
        #expect(McpAddList.make(all, query: "social hacker").shown == 1)
        #expect(McpAddList.make(all, category: .other).hub.map(\.id) == ["notes"])
        let none = McpAddList.make(all, query: "zzz")
        #expect(none.isEmpty && !none.nothingLeft && none.total == 3)
        #expect(McpAddList.make([]).nothingLeft)
    }

    @Test func addIsDisabledForAServerAtAUrlInAHarnessThatTakesCommandsOnly() {
        let servers = [server("remote", in: [], url: "https://x.example/mcp"), server("local", in: [])]
        let board = McpHarnessBoard.make(servers: servers, harness: "claude-desktop")
        let reasons = Dictionary(uniqueKeysWithValues: board.candidates.map { ($0.id, $0.unavailable) })
        #expect(reasons["remote"] == "Takes local servers only")
        #expect(reasons["local"] == .some(nil))
        // Any other harness takes both.
        #expect(McpHarnessBoard.make(servers: servers, harness: "claude").candidates.allSatisfy { $0.unavailable == nil })
    }

    @Test func aTurnedOffServerAtAUrlStaysOutOfReachOfAHarnessThatTakesCommandsOnly() {
        // Sync would skip the entry, so the sheet never runs the enable.
        let off = server("remote", in: [], off: ["claude-desktop"], url: "https://x.example/mcp")
        let board = McpHarnessBoard.make(servers: [off], harness: "claude-desktop")
        #expect(board.candidates.map(\.unavailable) == ["Takes local servers only"])
        let local = McpHarnessBoard.make(servers: [server("l", in: [], off: ["claude-desktop"])],
                                         harness: "claude-desktop")
        #expect(local.candidates.map(\.unavailable) == [nil])
    }

    // MARK: Categories, as a real machine has them

    /// `swe mcp list` carries no `type` for most hub servers while
    /// `swe mcp gateway services` knows a category for the services that are
    /// on: the sheet's tabs follow the second when the first is missing.
    @Test func theSheetFilesUnderTheGatewaysCategoryWhenTheHubHasNoType() async throws {
        let inventory = try await SweClient(runner: FakeRunner(
            .init(status: 0, stdout: try fixture("swe-mcp-list-untyped"), stderr: ""))).mcpServers(health: false)
        #expect(inventory.servers.allSatisfy { $0.type == nil })
        let services = try await SweClient(runner: FakeRunner(
            .init(status: 0, stdout: try fixture("swe-mcp-gateway-services"), stderr: ""))).gatewayServices()
        let facts = McpGatewayFacts(status: nil, services: services, phase: .on, single: false)
        let board = McpHarnessBoard.make(servers: inventory.servers, harness: "claude-desktop", gateway: facts)
        let categories = Dictionary(uniqueKeysWithValues: board.candidates.map { ($0.id, $0.category) })
        #expect(categories == ["dv__linear": .dev, "pd__notion": .productivity, "fixture__notes": .research,
                               "lonely": .other])
        #expect(McpAddList.make(board.candidates, category: .dev).shown == 1)
        #expect(McpAddList.make(board.candidates, category: .productivity).shown == 1)
        #expect(McpAddList.make(board.candidates, category: .other).shown == 1)
        // The hub's own type still comes first.
        let typed = McpServer(name: "dv__linear", harnesses: [], inHub: true, type: "social")
        #expect(McpHarnessBoard.category(of: typed, gateway: facts) == .social)
        #expect(McpHarnessBoard.category(of: McpServer(name: "x", harnesses: [], inHub: true), gateway: .none) == .other)
    }

    // MARK: The switch and Add

    /// A row's switch and the sheet's Add run `enable` or `disable` for the
    /// one harness and the one server, never a bare one that would touch
    /// every harness.
    @Test func aSwitchRunsEnableOrDisableForThatOneHarnessAndServer() async throws {
        let runner = FakeRunner(.init(status: 0, stdout: try fixture("swe-mcp-disable"), stderr: ""))
        let swe = SweClient(runner: runner)
        _ = try await swe.mcpSetEnabled(false, server: "dv__github", in: ["codex"])
        _ = try await swe.mcpSetEnabled(true, server: "dv__github", in: ["claude-desktop"])
        #expect(runner.calls == [["mcp", "disable", "dv__github", "--json", "--for=codex"],
                                 ["mcp", "enable", "dv__github", "--json", "--for=claude-desktop"]])
    }

    // MARK: Decoding both shapes

    @Test func theListBeforeG39HasNoGivenTo() async throws {
        let inventory = try await SweClient(runner: FakeRunner(
            .init(status: 0, stdout: try fixture("swe-mcp-list"), stderr: ""))).mcpServers(health: false)
        #expect(inventory.servers.allSatisfy { $0.givenTo == nil })
        let board = McpHarnessBoard.make(servers: inventory.servers, harness: "claude")
        #expect(board.given.map(\.id) == ["fixture-http", "fixture-stdio"])
        #expect(board.turnedOff.map(\.id) == ["fixture-hub-only"])
        let codex = McpHarnessBoard.make(servers: inventory.servers, harness: "codex")
        #expect(codex.given.map(\.id) == ["fixture-stdio"])
        #expect(codex.candidates.map(\.id) == ["fixture-http", "fixture-hub-only"])
    }

    @Test func theListWithGivenToDecidesFromIt() async throws {
        let inventory = try await SweClient(runner: FakeRunner(
            .init(status: 0, stdout: try fixture("swe-mcp-list-given-to"), stderr: ""))).mcpServers(health: false)
        let shared = try #require(inventory.servers.first { $0.name == "fixture-shared" })
        #expect(shared.givenTo == ["claude", "claude-desktop"])
        #expect(try #require(inventory.servers.first { $0.name == "fixture-hub-only" }).givenTo == [])
        // claude holds nothing for it and still has it: it reaches it.
        let claude = McpHarnessBoard.make(servers: inventory.servers, harness: "claude")
        #expect(claude.given.map(\.id) == ["fixture-http", "fixture-shared"])
        #expect(claude.turnedOff.isEmpty)
        let codex = McpHarnessBoard.make(servers: inventory.servers, harness: "codex")
        #expect(codex.given.isEmpty)
        #expect(codex.turnedOff.map(\.id) == ["fixture-shared"])
        // The desktop app cannot take the one at a URL.
        let desktop = McpHarnessBoard.make(servers: inventory.servers, harness: "claude-desktop")
        #expect(desktop.given.map(\.id) == ["fixture-shared"])
        #expect(desktop.candidates.map { "\($0.id):\($0.unavailable ?? "-")" }
            == ["fixture-http:Takes local servers only", "fixture-hub-only:-"])
    }

    @Test func aSavedListKeepsGivenTo() throws {
        let data = try fixture("swe-mcp-list-given-to")
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        struct Envelope: Decodable { let data: McpInventory }
        let inventory = try decoder.decode(Envelope.self, from: data).data
        #expect(inventory.saved.servers.map(\.givenTo) == inventory.servers.map(\.givenTo))
    }
}

private extension McpGatewayFacts {
    /// The same facts with the service list read, still out, or failed.
    func with(list: McpGatewayRead) -> McpGatewayFacts {
        var copy = self
        copy.list = list
        return copy
    }
}
