import Foundation
import Testing
@testable import SWECore

/// Parks every call until `release()`, so a test can act while one is in
/// flight; `started()` returns once the first call has arrived.
final class ParkedRunner: CommandRunning, @unchecked Sendable {
    private let lock = NSLock()
    private var log: [[String]] = []
    private var parked: [CheckedContinuation<Void, Never>] = []
    private var watchers: [CheckedContinuation<Void, Never>] = []
    private var open = false

    var calls: [[String]] { lock.withLock { log } }

    func run(_ arguments: [String]) async throws -> CommandResult {
        let watching = lock.withLock { () -> [CheckedContinuation<Void, Never>] in
            log.append(arguments)
            defer { watchers = [] }
            return watchers
        }
        watching.forEach { $0.resume() }
        await withCheckedContinuation { continuation in
            let through = lock.withLock { () -> Bool in
                if open { return true }
                parked.append(continuation)
                return false
            }
            if through { continuation.resume() }
        }
        return CommandResult(status: 1, stdout: Data(), stderr: "released")
    }

    func started() async {
        await withCheckedContinuation { continuation in
            let already = lock.withLock { () -> Bool in
                if !log.isEmpty { return true }
                watchers.append(continuation)
                return false
            }
            if already { continuation.resume() }
        }
    }

    func release() {
        let waiting = lock.withLock { () -> [CheckedContinuation<Void, Never>] in
            open = true
            defer { parked = [] }
            return parked
        }
        waiting.forEach { $0.resume() }
    }
}

/// The Warp-Gate view's model: the `swe mcp gateway … --json` documents it
/// decodes (the fixtures swe's own tests hold byte for byte) and the rules
/// that turn them into the view's regions and states.
@Suite @MainActor struct WarpGateTests {
    private func reply(_ fixtureName: String, status: Int32 = 0) throws -> CommandResult {
        CommandResult(status: status, stdout: try fixture(fixtureName), stderr: "")
    }

    private func envelope(_ data: String) -> CommandResult {
        CommandResult(status: 0, stdout: Data(#"{"schema": 1, "data": \#(data)}"#.utf8), stderr: "")
    }

    private func refusal(_ message: String) -> CommandResult {
        CommandResult(status: 1, stdout: Data(), stderr: message)
    }

    private func services() async throws -> WarpGateServices {
        try await SweClient(runner: FakeRunner(try reply("swe-mcp-gateway-services"))).gatewayServices()
    }

    // MARK: Contracts

    @Test func statusDecodesWhatTheStripReads() async throws {
        let runner = FakeRunner(try reply("swe-mcp-gateway-status"))
        let status = try await SweClient(runner: runner).gatewayStatus()
        #expect(runner.calls == [["mcp", "gateway", "status", "--json"]])
        #expect(status.enabled)
        #expect(status.port == 58478)
        #expect(status.mode == WarpGate.single)
        #expect(status.endpoint == "http://127.0.0.1:58478/mcp")
        #expect(status.binary == "/usr/local/bin/warp-gate")
        #expect(!status.reachable)
    }

    /// An swe from before `mode`, `endpoint` and `binary` still decodes:
    /// it reads as per_server with no warp-gate found.
    @Test func statusFromAnOlderSweReadsAsNotInstalled() throws {
        let old = Data(#"{"enabled": true, "port": 8478, "installed": true, "reachable": true, "servers": []}"#.utf8)
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let status = try decoder.decode(WarpGateStatus.self, from: old)
        #expect(status.mode == WarpGate.perServer)
        #expect(status.endpoint == "http://127.0.0.1:8478/mcp")
        #expect(status.binary == nil)
        #expect(WarpGatePhase.of(status: status, services: nil, error: nil) == .notInstalled)
    }

    @Test func servicesDecodeEveryRowKind() async throws {
        let list = try await services()
        #expect(list.endpoint == "http://127.0.0.1:58478/mcp")
        #expect(list.mode == WarpGate.single)
        #expect(list.reachable)
        #expect(list.services.map(\.id) == ["dv__linear", "dv__playwright", "fixture__notes", "pd__notion", "web"])

        let linear = try #require(list.services.first)
        #expect(linear.title == "Linear")
        #expect(linear.isBuiltIn)
        #expect(linear.on && linear.gateable)
        #expect(linear.state == "error")
        #expect(linear.error == "no value for MCP_LINEAR_API_KEY")
        #expect(linear.tools == nil)
        #expect(linear.keys == [.init(name: "MCP_LINEAR_API_KEY", saved: false)])
        #expect(linear.missingKeys == ["MCP_LINEAR_API_KEY"])
        #expect(linear.expose == WarpGate.onDemand)

        let notion = try #require(list.services.first { $0.id == "pd__notion" })
        #expect(notion.tools == 3)
        #expect(notion.state == "running")
        #expect(notion.missingKeys.isEmpty)

        let playwright = try #require(list.services.first { $0.id == "dv__playwright" })
        #expect(!playwright.gateable)
        #expect(playwright.whyNot == "stateful")
        #expect(!playwright.isBuiltIn)

        #expect(list.catalogue.count == 13)
        #expect(list.catalogue.first == WarpGateCatalogueEntry(
            id: "dv__supabase", title: "Supabase", category: "dev", addable: false, whyNot: "manual"))

        #expect(list.connected == [
            WarpGateConnection(harness: "claude", connected: true),
            WarpGateConnection(harness: "claude-desktop", supported: false, whyNot: "local servers only"),
            WarpGateConnection(harness: "cursor", off: true),
            WarpGateConnection(harness: "codex"),
        ])
    }

    /// warp-gate only ever adds fields, and a row in a shape this app does
    /// not know must not take the page down with it.
    @Test func aRowThisAppCannotReadIsDroppedAndTheRestShow() async throws {
        let list: WarpGateServices = try await SweClient(runner: FakeRunner(envelope(#"""
            {"endpoint": "http://127.0.0.1:8478/mcp", "mode": "per_server", "reachable": true,
             "services": [{"title": "no id"}, {"id": "a", "on": true, "dir": "/srv/a", "later": 1}],
             "catalogue": [{"id": "c", "addable": true, "why_not": null}, 7],
             "connected": [{"harness": "codex"}, {}]}
            """#))).gatewayServices()
        #expect(list.services.map(\.id) == ["a"])
        #expect(list.services[0].title == "a")
        #expect(list.services[0].dir == "/srv/a")
        #expect(list.services[0].state == "idle")
        #expect(list.catalogue == [WarpGateCatalogueEntry(id: "c", addable: true, whyNot: nil)])
        #expect(list.connected == [WarpGateConnection(harness: "codex")])
    }

    @Test func connectDecodesTheHarnessRowAndItsSync() async throws {
        let runner = FakeRunner(try reply("swe-mcp-gateway-connect"))
        let result = try await SweClient(runner: runner).gatewayConnect(true, harnesses: ["cursor"])
        #expect(runner.calls == [["mcp", "gateway", "connect", "cursor", "--json"]])
        #expect(result.action == "connect")
        #expect(result.harnesses == [WarpGateConnection(harness: "cursor", connected: true)])
        #expect(result.synced == ["cursor"])
        #expect(result.failure == nil)
        let target = try #require(result.targets.first)
        #expect(target.gatewayEntry == "added")
        #expect(target.gatewayServices == ["api", "notes"])
        #expect(target.gatewayRemoved == ["api", "notes"])
    }

    /// swe exits 1 with the document when a harness failed; the reason
    /// must reach the sheet, not a bare "swe exited with an error".
    @Test func aFailedConnectStillDecodesAndNamesTheHarness() async throws {
        var failed = envelope(#"""
            {"action": "disconnect", "enabled": true, "mode": "single",
             "harnesses": [{"harness": "cursor", "connected": true, "supported": true, "why_not": null, "off": false}],
             "synced": [], "failed": [{"harness": "cursor", "error": "its config could not be written"}],
             "targets": []}
            """#)
        failed.status = 1
        let runner = FakeRunner(failed)
        let result = try await SweClient(runner: runner).gatewayConnect(false, harnesses: ["cursor"])
        #expect(runner.calls == [["mcp", "gateway", "disconnect", "cursor", "--json"]])
        #expect(result.failure == "Cursor: its config could not be written")
    }

    @Test func installAndModeDecodeTheSyncThatHasToFollow() async throws {
        let install = FakeRunner(try reply("swe-mcp-gateway-install"))
        let settings = try await SweClient(runner: install).gatewayInstall(true)
        #expect(install.calls == [["mcp", "gateway", "install", "--json"]])
        #expect(settings == WarpGateSettingsResult(enabled: true, port: 58478, mode: "single",
                                                   sync: "swe mcp sync swe --all --gateway-only"))

        let uninstall = FakeRunner(envelope(#"{"enabled": false, "port": 8478, "mode": "single", "sync": null}"#))
        #expect(try await SweClient(runner: uninstall).gatewayInstall(false).sync == nil)
        #expect(uninstall.calls == [["mcp", "gateway", "uninstall", "--json"]])

        let mode = FakeRunner(try reply("swe-mcp-gateway-mode"))
        let changed = try await SweClient(runner: mode).gatewayMode(WarpGate.perServer)
        #expect(mode.calls == [["mcp", "gateway", "mode", "per_server", "--json"]])
        #expect(changed == WarpGateModeResult(mode: "per_server", changed: true,
                                              sync: "swe mcp sync swe --all --gateway-only"))
    }

    @Test func theSyncReportCarriesTheGatewayFields() async throws {
        let runner = FakeRunner(try reply("swe-mcp-sync-single"))
        let report = try await SweClient(runner: runner).gatewaySync(dryRun: true,
                                                                    assuming: ["--assume-gateway=on"])
        #expect(runner.calls == [["mcp", "sync", "swe", "--all", "--force", "--no-adopt", "--dry-run",
                                  "--assume-gateway=on", "--no-interactive", "--json"]])
        #expect(report.dryRun)
        #expect(report.targets.contains { $0.gatewayEntry != nil })
        let real = FakeRunner(try reply("swe-mcp-sync"))
        let done = try await SweClient(runner: real).gatewaySync(dryRun: false,
                                                                assuming: ["--assume-gateway=on"])
        // The assumption is a dry run's only: a real sync never takes it.
        // Neither run adopts: the preview does not show adoption, so
        // confirm must not do it.
        #expect(real.calls == [["mcp", "sync", "swe", "--all", "--force", "--no-adopt",
                                "--no-interactive", "--json"]])
        #expect(done.targets.allSatisfy { $0.gatewayRemoved.isEmpty || $0.gatewayEntry != nil })
    }

    /// A report from an swe before the single-entry sync has no gateway
    /// fields; it reads as "nothing to say", not as a decode failure.
    @Test func anOlderSyncReportStillDecodes() throws {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let target = try decoder.decode(McpSyncReport.Target.self, from: Data(
            #"{"name": "cursor", "added": ["a"], "updated": [], "skipped": [], "pruned": []}"#.utf8))
        #expect(target == McpSyncReport.Target(name: "cursor", added: ["a"]))
    }

    // MARK: States

    /// Every combination of what the two documents can say, against the
    /// spec's state table.
    @Test func thePhaseFollowsTheSpecTable() {
        for binary in [String?.none, "/usr/local/bin/warp-gate"] {
            for enabled in [false, true] {
                for statusAnswers in [false, true] {
                    for servicesAnswer in [Bool?.none, false, true] {
                        let status = WarpGateStatus(enabled: enabled, port: 8478, binary: binary,
                                                    reachable: statusAnswers)
                        let list = servicesAnswer.map { WarpGateServices(reachable: $0) }
                        let phase = WarpGatePhase.of(status: status, services: list, error: nil)
                        let expected: WarpGatePhase
                        if binary == nil {
                            expected = .notInstalled
                        } else if !enabled {
                            expected = .off
                        } else if servicesAnswer ?? statusAnswers {
                            expected = .on
                        } else {
                            expected = .notAnswering(port: 8478)
                        }
                        #expect(phase == expected,
                                "binary=\(binary ?? "nil") enabled=\(enabled) status=\(statusAnswers) services=\(String(describing: servicesAnswer))")
                        #expect(phase.switchOn == (binary != nil && enabled))
                    }
                }
            }
        }
        #expect(WarpGatePhase.of(status: nil, services: nil, error: nil) == .loading)
        #expect(WarpGatePhase.of(status: nil, services: nil, error: "no gateway") == .failed("no gateway"))
        #expect(!WarpGatePhase.loading.switchOn)
    }

    @Test func aCardLineSaysToolsAndKeysOrWhatIsMissing() {
        func line(tools: Int?, keys: [(String, Bool)]) -> String {
            WarpGateCardLine.of(WarpGateService(
                id: "s", tools: tools, keys: keys.map { .init(name: $0.0, saved: $0.1) })).plain
        }
        // the spec's three
        #expect(line(tools: 24, keys: [("MCP_NOTION_TOKEN", true)]) == "24 tools · key saved")
        #expect(line(tools: 8, keys: []) == "8 tools · no key needed")
        #expect(line(tools: 24, keys: [("MCP_NOTION_TOKEN", false)]) == "Needs MCP_NOTION_TOKEN")
        #expect(line(tools: 1, keys: []) == "1 tool · no key needed")
        #expect(line(tools: nil, keys: [("A", true), ("B", true)]) == "Tools not listed yet · keys saved")
        #expect(line(tools: 3, keys: [("A", true), ("B", false), ("C", false)]) == "Needs B, C")
        let needs = WarpGateCardLine.of(WarpGateService(id: "s", keys: [.init(name: "K", saved: false)]))
        #expect(needs.text == "Needs" && needs.keyNames == ["K"])
    }

    @Test func aStateGetsItsArrowAndWord() {
        #expect(WarpGateStateMark.of("running") == WarpGateStateMark(arrow: .green, word: "Running"))
        #expect(WarpGateStateMark.of("idle") == WarpGateStateMark(arrow: .grey, word: "Idle"))
        #expect(WarpGateStateMark.of("error") == WarpGateStateMark(arrow: .red, word: "Error"))
        #expect(WarpGateStateMark.of("off") == WarpGateStateMark(arrow: .grey, word: "Off"))
        #expect(WarpGateStateMark.of("warming_up") == WarpGateStateMark(arrow: .grey, word: "Warming up"))
    }

    @Test func reasonsReadInThePagesWords() {
        #expect(WarpGate.reason("stateful") == "Keeps state per session")
        #expect(WarpGate.reason("url") == "Reached at a URL")
        #expect(WarpGate.reason("oauth") == "Needs a sign-in")
        #expect(WarpGate.reason("sse") == "Uses the older SSE transport")
        #expect(WarpGate.reason("manual") == "Set up by hand")
        #expect(WarpGate.reason("local servers only") == "Local servers only")
        #expect(WarpGate.reason("needs_review") == "Needs review")
        #expect(WarpGate.reason(nil).isEmpty)
        for reason in ["stateful", "url", "oauth", "sse", "invalid", "manual", "needs_review"] {
            let words = WarpGate.reason(reason)
            #expect(words != words.uppercased(), "\(reason) reads in all caps")
        }
    }

    @Test func aServiceFindsItsLogoByIdOrByTheNameAfterItsPrefix() {
        #expect(WarpGate.logoID(for: "pd__notion") == "notion")
        #expect(WarpGate.logoID(for: "dv__linear") == "linear")
        #expect(WarpGate.logoID(for: "github") == "github")
        #expect(WarpGate.logoID(for: "fixture__notes") == nil)
        #expect(WarpGate.logoID(for: "") == nil)
    }

    /// The web app's `_mcp_gate.icon_file` picks in the same order:
    /// warp-gate's icon, swe's own map, the id, the id after its prefix.
    @Test func warpGatesIconWinsThenSwesMapThenTheId() {
        #expect(WarpGate.logoID(for: "pd__notion", icon: "github") == "github")
        #expect(WarpGate.logoID(for: "rf__youtube", icon: "no-such-logo") == "youtube")
        #expect(WarpGate.logoID(for: "custom", icon: "../../etc/passwd") == nil)
        #expect(WarpGate.logoID(for: "custom", icon: "github.svg") == nil)
        #expect(WarpGate.logoID(for: "so__hn") == "hackernews")
        #expect(WarpGate.logoID(for: "openaiDeveloperDocs") == "openai")
        #expect(WarpGate.logoID(for: "codex-computer-use") == "codex")
        for (server, logo) in WarpGate.serverLogos {
            #expect(server == server.lowercased())
            #expect(HarnessIcons.icon(for: logo) != nil, "\(logo) is not bundled")
        }
    }

    /// Every hub server that belongs to a real service draws its logo; the
    /// rest, and the brands Simple Icons has no logo for, keep the letter.
    @Test func everyHubServerOfARealServiceHasItsLogo() {
        let expected = [
            "so__hn": "hackernews", "so__reddit": "reddit", "so__rss": "rss", "so__telegram": "telegram",
            "so__whatsapp": "whatsapp", "so__x": "x", "rf__youtube": "youtube", "rf__phunt": "producthunt",
            "pd__gcalendar": "googlecalendar", "pd__gdocs": "googledocs", "pd__gdrive": "googledrive",
            "pd__gslides": "googleslides", "node_repl": "nodejs", "codex-computer-use": "codex",
            "openaiDeveloperDocs": "openai", "dv__github": "github", "dv__linear": "linear", "pd__notion": "notion",
            "sr__brave": "brave", "dv__supabase": "supabase", "dv__sentry": "sentry", "dv__vercel": "vercel",
            "sr__exa": "exa", "tinyfish": "tinyfish", "pd__fathom": "fathom", "dv__playwright": "playwright",
            "sr__context7": "context7",
        ]
        for (server, logo) in expected {
            #expect(WarpGate.logoID(for: server) == logo, "\(server)")
        }
        for server in ["sources", "constellations", "lazyweb", "rf__lazyweb", "openpencil", "paper-design",
                       "trigger"] {
            #expect(WarpGate.logoID(for: server) == nil, "\(server)")
        }
    }

    @Test func servicesAndCatalogueEntriesDecodeWarpGatesIcon() throws {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let list = try decoder.decode(WarpGateServices.self, from: Data(#"""
            {"services": [{"id": "so__reddit", "icon": "reddit"}, {"id": "mine"}, {"id": "odd", "icon": 7}],
             "catalogue": [{"id": "rf__phunt", "icon": "producthunt"}]}
            """#.utf8))
        #expect(list.services.map(\.icon) == ["reddit", nil, nil])
        #expect(list.catalogue.map(\.icon) == ["producthunt"])
    }

    // MARK: Regions

    @Test func theBoardSortsEveryRowIntoOneRegion() async throws {
        let list = try await services()
        let board = WarpGateBoard.make(list)
        #expect(board.on.map(\.id) == ["dv__linear", "pd__notion"])
        #expect(board.available.map(\.id) == ["fixture__notes"])
        #expect(board.perHarness.map(\.id) == ["dv__playwright", "web"])
        #expect(board.catalogue.count == 13)
        #expect(board.catalogue.map(\.title) == board.catalogue.map(\.title).sorted {
            $0.lowercased() < $1.lowercased() })
        #expect(board.total == 18)
        #expect(board.shown == 18)
        #expect(board.catalogueCount == 14)
        #expect(!board.isEmpty)
    }

    @Test func theTabsAndTheSearchNarrowEveryRegion() async throws {
        let list = try await services()
        let social = WarpGateBoard.make(list, category: .social)
        #expect(social.on.isEmpty && social.available.isEmpty && social.perHarness.isEmpty)
        #expect(social.catalogue.count == 6)
        #expect(social.shown == 6 && social.total == 18)

        let other = WarpGateBoard.make(list, category: .other)
        #expect(other.perHarness.map(\.id) == ["dv__playwright", "web"])
        #expect(other.shown == 2)

        // by title, by id, by description, by category word; every word must match
        #expect(WarpGateBoard.make(list, query: "notion").on.map(\.id) == ["pd__notion"])
        #expect(WarpGateBoard.make(list, query: "DV__").shown == 3)
        #expect(WarpGateBoard.make(list, query: "issues workspace").on.map(\.id) == ["dv__linear"])
        #expect(WarpGateBoard.make(list, query: "google docs").catalogue.map(\.id) == ["pd__gdocs"])
        #expect(WarpGateBoard.make(list, query: "research").shown == 3)
        #expect(WarpGateBoard.make(list, category: .dev, query: "google").isEmpty)

        let none = WarpGateBoard.make(list, query: "zzz")
        #expect(none.isEmpty && none.shown == 0 && none.total == 18)
    }

    /// A service the user turned on stays under On even when warp-gate
    /// would now flag it, and a category outside the six files under Other.
    @Test func anOnServiceStaysOnAndAnUnknownCategoryIsOther() {
        let list = WarpGateServices(services: [
            WarpGateService(id: "repl", category: "Tools", on: true, gateable: false, whyNot: "stateful"),
            WarpGateService(id: "b", title: "beta", on: false),
            WarpGateService(id: "a", title: "Beta", on: false),
        ])
        let board = WarpGateBoard.make(list)
        #expect(board.on.map(\.id) == ["repl"])
        #expect(board.perHarness.isEmpty)
        #expect(board.available.map(\.id) == ["a", "b"])
        #expect(WarpGateBoard.make(list, category: .other).on.map(\.id) == ["repl"])
        #expect(WarpGateCategory.of("Tools") == .other)
        #expect(WarpGateCategory.of("Dev") == .dev)
        #expect(WarpGateCategory.allCases.map(\.title)
                == ["Dev", "Productivity", "Research", "Social", "Search", "Other"])
    }

    /// A hosted service reached at a URL lands where swe's verdict puts
    /// it (`swe mcp gateway services --json`): one warp-gate serves is
    /// available like a stdio server, one `share` refuses stays per
    /// harness with the reason, and one already on is still on.
    @Test func aHostedServiceFollowsSwesVerdict() {
        let list = WarpGateServices(services: [
            WarpGateService(id: "web", on: false, gateable: true, state: "off"),
            WarpGateService(id: "docs", on: true, gateable: true, state: "running"),
            WarpGateService(id: "old", on: false, gateable: false, whyNot: "sse", state: "off"),
            WarpGateService(id: "signin", on: false, gateable: false, whyNot: "oauth", state: "off"),
        ])
        let board = WarpGateBoard.make(list)
        #expect(board.on.map(\.id) == ["docs"])
        #expect(board.available.map(\.id) == ["web"])
        #expect(board.perHarness.map(\.id) == ["old", "signin"])
        #expect(board.perHarness.map { WarpGate.reason($0.whyNot) }
                == ["Uses the older SSE transport", "Needs a sign-in"])
        #expect(board.shown == 4 && board.total == 4)
    }

    // MARK: Connect harnesses

    @Test func aConnectRowFollowsTheModeTheSwitchAndTheFile() {
        for supported in [false, true] {
            for connected in [false, true] {
                for off in [false, true] {
                    for single in [false, true] {
                        let row = WarpGateConnection(harness: "h", connected: connected, supported: supported,
                                                     whyNot: supported ? nil : "local servers only", off: off)
                        let state = WarpGateConnectRow.of(row, single: single)
                        let expected: WarpGateConnectRow
                        if !supported {
                            expected = .unsupported("Local servers only")
                        } else if !single {
                            expected = off ? .wouldNotConnect : .wouldConnect
                        } else {
                            expected = connected ? .connected : .canConnect
                        }
                        #expect(state == expected,
                                "supported=\(supported) connected=\(connected) off=\(off) single=\(single)")
                    }
                }
            }
        }
    }

    @Test func theStripCountsWhoIsConnected() async throws {
        let list = try await services()
        #expect(list.isSingle(enabled: true))
        #expect(!list.isSingle(enabled: false))
        #expect(list.connectedSummary(enabled: true) == "1 connected")
        // the gateway off: no file holds the entry, so it says who would
        #expect(list.connectedSummary(enabled: false) == "2 would connect")
        #expect(WarpGateServices(mode: WarpGate.single).connectedSummary(enabled: true) == "None connected")
        #expect(WarpGateServices().connectedSummary(enabled: true) == "None would connect")
    }

    // MARK: Sync preview

    @Test func aSyncLineSaysWhatHappensToOneHarnessFile() {
        func line(_ target: McpSyncReport.Target, dryRun: Bool = true) -> WarpGateSyncLine {
            WarpGateSyncLine.of(target, dryRun: dryRun)
        }
        let added = line(.init(name: "cursor", gatewayEntry: "added", gatewayRemoved: ["api", "notes"]))
        #expect(added.text == "Adds the warp-gate entry; removes 2 entries it now reaches through the gate (api, notes)")
        #expect(added.changes)
        #expect(line(.init(name: "cursor", gatewayEntry: "added", gatewayRemoved: ["api"]), dryRun: false).text
                == "Added the warp-gate entry; removed 1 entry it now reaches through the gate (api)")
        #expect(line(.init(name: "c", added: ["api"], gatewayEntry: "removed")).text
                == "Removes the warp-gate entry; adds api")
        #expect(line(.init(name: "c", gatewayEntry: "updated")).text
                == "Moves the warp-gate entry to the new port")
        #expect(line(.init(name: "c", updated: ["a", "b", "c", "d", "e", "f"])).text
                == "Rewrites a, b, c, d and 2 more")
        #expect(line(.init(name: "c", pruned: ["old"])).text == "Deletes old")

        // nothing written: these say why, and count as no change
        let desktop = line(.init(name: "claude-desktop", gatewayEntry: "unsupported"))
        #expect(desktop.text == "Takes local servers only" && !desktop.changes)
        #expect(line(.init(name: "c", gatewayEntry: "off")).text == "Is disconnected")
        #expect(line(.init(name: "c", gatewayEntry: "conflict")).text == "Keeps its own server named warp-gate")
        #expect(line(.init(name: "c", skipped: ["api"])).text == "Keeps its own api")
        let kept = line(.init(name: "c", gatewayEntry: "kept"))
        #expect(kept.text == "No change" && !kept.changes)

        let report = McpSyncReport(source: "swe", dryRun: true, selected: [],
                                   targets: [.init(name: "a", gatewayEntry: "added"), .init(name: "b")])
        #expect(WarpGateSyncLine.lines(report).map(\.harness) == ["a", "b"])
    }

    @Test func eachChangeNamesItsAssumption() {
        #expect(WarpGateChange.turnOn.assumption == "--assume-gateway=on")
        #expect(WarpGateChange.turnOff.assumption == "--assume-gateway=off")
        #expect(WarpGateChange.useSingleEntry.assumption == "--assume-mode=single")
        #expect(WarpGateChange.finishSync.assumption == nil)
        #expect(Set([WarpGateChange.turnOn, .turnOff, .useSingleEntry, .finishSync].map(\.id)).count == 4)
    }

    // MARK: The model

    private static let statusOn = #"""
        {"enabled": true, "port": 8478, "mode": "single", "endpoint": "http://127.0.0.1:8478/mcp",
         "binary": "/usr/local/bin/warp-gate", "installed": true, "reachable": true, "error": null, "servers": []}
        """#
    private static let statusMissing = #"""
        {"enabled": false, "port": 8478, "mode": "per_server", "endpoint": "http://127.0.0.1:8478/mcp",
         "binary": null, "installed": false, "reachable": false, "error": null, "servers": []}
        """#
    private static let syncReport = #"""
        {"source": "swe", "dry_run": false, "selected": [], "adopted": [],
         "targets": [{"name": "cursor", "added": [], "updated": [], "skipped": [], "pruned": [],
                      "gateway_entry": "added", "gateway_services": ["api"], "gateway_removed": ["api"]}]}
        """#

    @Test func aMissingWarpGateIsNotAskedForItsServices() async throws {
        let runner = ScriptedRunner([(["mcp", "gateway", "status"], envelope(Self.statusMissing))])
        let model = WarpGateModel()
        #expect(model.phase == .loading)
        await model.load(swe: SweClient(runner: runner))
        #expect(model.phase == .notInstalled)
        #expect(model.services == nil)
        #expect(runner.calls == [["mcp", "gateway", "status", "--json"]])
        #expect(!model.loading)
    }

    @Test func aFailedServiceReadKeepsTheLastListUp() async throws {
        let runner = ScriptedRunner([
            (["mcp", "gateway", "status"], envelope(Self.statusOn)),
            (["mcp", "gateway", "services"], try reply("swe-mcp-gateway-services")),
        ])
        let model = WarpGateModel()
        let swe = SweClient(runner: runner)
        await model.load(swe: swe)
        #expect(model.phase == .on)
        #expect(model.isSingle)
        #expect(model.services?.services.count == 5)
        #expect(model.servicesError == nil)

        runner.set(["mcp", "gateway", "services"],
                   refusal("the warp-gate on PATH has no `services` command: update warp-gate"))
        await model.load(swe: swe)
        #expect(model.services?.services.count == 5)
        #expect(model.servicesError == "the warp-gate on PATH has no `services` command: update warp-gate")
        #expect(model.phase == .on)
    }

    @Test func aStatusThatCannotBeReadIsAFailureNotALoad() async throws {
        let runner = ScriptedRunner([(["mcp", "gateway", "status"], refusal("Unknown gateway command"))])
        let model = WarpGateModel()
        await model.load(swe: SweClient(runner: runner))
        #expect(model.phase == .failed("Unknown gateway command"))
        #expect(!model.phase.switchOn)
    }

    @Test func turningOnPreviewsThenInstallsThenRunsTheFullSync() async throws {
        let runner = ScriptedRunner([
            (["mcp", "gateway", "status"], envelope(Self.statusOn)),
            (["mcp", "gateway", "services"], try reply("swe-mcp-gateway-services")),
            (["mcp", "gateway", "install"], try reply("swe-mcp-gateway-install")),
            (["mcp", "sync"], envelope(Self.syncReport)),
        ])
        let model = WarpGateModel()
        let swe = SweClient(runner: runner)

        let shown = try await model.preview(.turnOn, swe: swe)
        // a preview changes nothing: one dry run, with the assumption
        let dryRun = ["mcp", "sync", "swe", "--all", "--gateway-only", "--dry-run",
                      "--assume-gateway=on", "--no-interactive", "--json"]
        #expect(runner.calls == [dryRun])
        #expect(!model.applying)

        let report = try await model.apply(.turnOn, approved: shown, swe: swe)
        #expect(report?.targets.first?.gatewayEntry == "added")
        // the preview is read again before anything changes
        #expect(Array(runner.calls.dropFirst()) == [
            dryRun,
            ["mcp", "gateway", "install", "--json"],
            ["mcp", "sync", "swe", "--all", "--gateway-only", "--no-interactive", "--json"],
            ["mcp", "gateway", "status", "--json"],
            ["mcp", "gateway", "services", "--json"],
        ])
        #expect(model.phase == .on)
        #expect(!model.applying)
    }

    @Test func aChangeWithNoSyncDueRunsNone() async throws {
        let runner = ScriptedRunner([
            (["mcp", "gateway", "status"], envelope(Self.statusMissing)),
            (["mcp", "gateway", "uninstall"],
             envelope(#"{"enabled": false, "port": 8478, "mode": "single", "sync": null}"#)),
            (["mcp", "gateway", "mode"], envelope(#"{"mode": "single", "changed": true, "sync": null}"#)),
        ])
        let model = WarpGateModel()
        let swe = SweClient(runner: runner)
        let none = McpSyncReport(source: "swe", dryRun: true, selected: [], targets: [])
        runner.set(["mcp", "sync"], envelope(#"{"source": "swe", "dry_run": true, "selected": [], "targets": []}"#))
        #expect(try await model.apply(.turnOff, approved: none, swe: swe) == nil)
        // with the gateway off the mode is a setting: no preview, no sync
        #expect(try await model.apply(.useSingleEntry, approved: nil, swe: swe) == nil)
        #expect(!runner.calls.contains { $0.starts(with: ["mcp", "sync"]) && !$0.contains("--dry-run") })
        #expect(runner.calls.contains(["mcp", "gateway", "mode", "single", "--json"]))
    }

    /// The setting changed and the sync failed: the error reaches the
    /// sheet and the strip shows what the hub says now.
    @Test func aFailedSyncAfterAChangeStillReadsTheStateAgain() async throws {
        let runner = ScriptedRunner([
            (["mcp", "gateway", "status"], envelope(Self.statusOn)),
            (["mcp", "gateway", "services"], try reply("swe-mcp-gateway-services")),
            (["mcp", "gateway", "install"], try reply("swe-mcp-gateway-install")),
            (["mcp", "sync"], refusal("Not syncing: no value for MCP_API_KEY (used by api).")),
        ])
        runner.set(["mcp", "sync", "swe", "--all", "--gateway-only", "--dry-run"], envelope(Self.syncReport))
        let model = WarpGateModel()
        let swe = SweClient(runner: runner)
        let shown = try await model.preview(.turnOn, swe: swe)
        await #expect(throws: SweError.self) {
            try await model.apply(.turnOn, approved: shown, swe: swe)
        }
        #expect(model.phase == .on)
        #expect(runner.calls.last == ["mcp", "gateway", "services", "--json"])
    }

    /// The gateway was turned off and the sync after it failed. A second
    /// "Turn off" finds it already off, and swe names no sync; the app
    /// still owes the first one and must run it before saying it worked.
    @Test func aRetryAfterAFailedSyncStillRunsTheSyncItOwes() async throws {
        let off = Self.statusOn.replacing(#""enabled": true"#, with: #""enabled": false"#)
        let runner = ScriptedRunner([
            (["mcp", "gateway", "status"], envelope(off)),
            (["mcp", "gateway", "services"], try reply("swe-mcp-gateway-services")),
            (["mcp", "gateway", "uninstall"],
             envelope(#"{"enabled": false, "port": 8478, "mode": "single", "sync": "swe mcp sync swe --all --gateway-only"}"#)),
            (["mcp", "sync"], refusal("Not syncing: no value for MCP_API_KEY (used by api).")),
        ])
        runner.set(["mcp", "sync", "swe", "--all", "--gateway-only", "--dry-run"], envelope(Self.syncReport))
        let model = WarpGateModel()
        let swe = SweClient(runner: runner)
        let shown = try await model.preview(.turnOff, swe: swe)
        func realSyncs() -> Int {
            runner.calls.filter { $0.starts(with: ["mcp", "sync"]) && !$0.contains("--dry-run") }.count
        }
        await #expect(throws: SweError.self) { try await model.apply(.turnOff, approved: shown, swe: swe) }
        #expect(model.syncOwed)

        // the second try: uninstall has nothing left to do and says so
        runner.set(["mcp", "gateway", "uninstall"],
                   envelope(#"{"enabled": false, "port": 8478, "mode": "single", "sync": null}"#))
        await #expect(throws: SweError.self) { try await model.apply(.turnOff, approved: shown, swe: swe) }
        #expect(model.syncOwed)
        #expect(realSyncs() == 2)
        // while a sync is owed every change needs its preview, the mode
        // switch with the gateway off included
        #expect(WarpGateChange.useSingleEntry.needsPreview(gatewayEnabled: false, syncOwed: true))
        await #expect(throws: WarpGateFailure.self) {
            try await model.apply(.useSingleEntry, approved: nil, swe: swe)
        }
        // and no other change is taken until it is finished
        await #expect(throws: WarpGateFailure.self) {
            try await model.apply(.turnOn, approved: shown, swe: swe)
        }
        #expect(model.owed == .turnOff)
        #expect(realSyncs() == 2)

        // once the sync goes through nothing is owed, by either road
        runner.set(["mcp", "sync"], envelope(Self.syncReport))
        let finish = try await model.preview(.finishSync, swe: swe)
        let report = try await model.apply(.finishSync, approved: finish, swe: swe)
        #expect(report?.targets.first?.name == "cursor")
        #expect(!model.syncOwed)
        #expect(runner.calls.filter { $0.starts(with: ["mcp", "sync"]) }.last
                == ["mcp", "sync", "swe", "--all", "--gateway-only", "--no-interactive", "--json"])
        // and a later change with no sync named runs none
        let before = realSyncs()
        #expect(try await model.apply(.turnOff, approved: shown, swe: swe) == nil)
        #expect(realSyncs() == before)
    }

    /// Confirm reads the preview again first. When the files changed
    /// since the one shown, nothing changes and the new one comes back.
    @Test func aConfirmOnAPreviewThatNoLongerHoldsChangesNothing() async throws {
        let runner = ScriptedRunner([
            (["mcp", "gateway", "status"], envelope(Self.statusOn)),
            (["mcp", "gateway", "services"], try reply("swe-mcp-gateway-services")),
            (["mcp", "gateway", "install"], try reply("swe-mcp-gateway-install")),
            (["mcp", "sync"], envelope(Self.syncReport)),
        ])
        let model = WarpGateModel()
        let swe = SweClient(runner: runner)
        let shown = try await model.preview(.turnOn, swe: swe)
        // a harness file changed meanwhile: the plan now rewrites "api"
        let moved = Self.syncReport.replacing(#""updated": []"#, with: #""updated": ["api"]"#)
        runner.set(["mcp", "sync"], envelope(moved))
        do {
            try await model.apply(.turnOn, approved: shown, swe: swe)
            Issue.record("a stale preview was taken")
        } catch let changed as WarpGatePlanChanged {
            #expect(changed.report.targets.first?.updated == ["api"])
        }
        #expect(!runner.calls.contains(["mcp", "gateway", "install", "--json"]))
        #expect(!runner.calls.contains { $0.starts(with: ["mcp", "sync"]) && !$0.contains("--dry-run") })
        // with no preview at all it refuses too
        await #expect(throws: WarpGateFailure.self) { try await model.apply(.turnOn, approved: nil, swe: swe) }
        #expect(!model.applying)
    }

    /// One write at a time, whatever sheet asks: a second change or a
    /// connect while one runs is refused and runs nothing.
    @Test func aSecondWriteWaitsForTheFirst() async throws {
        let held = ParkedRunner()
        let model = WarpGateModel()
        let swe = SweClient(runner: held)
        let first = Task { try await model.connect("cursor", on: true, swe: swe) }
        await held.started()
        #expect(model.connecting == "cursor")
        #expect(model.isWriting)
        await #expect(throws: WarpGateFailure.self) { try await model.apply(.turnOn, approved: nil, swe: swe) }
        await #expect(throws: WarpGateFailure.self) { try await model.connect("codex", on: true, swe: swe) }
        #expect(held.calls == [["mcp", "gateway", "connect", "cursor", "--json"]])
        held.release()
        _ = try? await first.value
        #expect(!model.isWriting)
        #expect(model.connecting == nil)
    }

    /// A refused install runs no sync. The state is still read again: an
    /// install that failed halfway may have changed the settings.
    @Test func aRefusedInstallRunsNoSyncAndReadsTheStateAgain() async throws {
        let runner = ScriptedRunner([
            (["mcp", "gateway", "install"], refusal("warp-gate is not on PATH.")),
            (["mcp", "gateway", "status"], envelope(Self.statusMissing)),
        ])
        runner.set(["mcp", "sync", "swe", "--all", "--gateway-only", "--dry-run"], envelope(Self.syncReport))
        let model = WarpGateModel()
        let swe = SweClient(runner: runner)
        let shown = try await model.preview(.turnOn, swe: swe)
        await #expect(throws: SweError.self) {
            try await model.apply(.turnOn, approved: shown, swe: swe)
        }
        #expect(runner.calls.filter { !$0.contains("--dry-run") }
                == [["mcp", "gateway", "install", "--json"], ["mcp", "gateway", "status", "--json"]])
        #expect(model.phase == .notInstalled)
        #expect(!model.applying)
    }

    /// With the gateway off the mode is only a setting, so there is no
    /// sync to preview and none may be promised.
    @Test func onlyAChangeThatSyncsHasAPreview() {
        for enabled in [false, true] {
            #expect(WarpGateChange.turnOn.needsPreview(gatewayEnabled: enabled))
            #expect(WarpGateChange.turnOff.needsPreview(gatewayEnabled: enabled))
            #expect(WarpGateChange.finishSync.needsPreview(gatewayEnabled: enabled))
            #expect(WarpGateChange.useSingleEntry.needsPreview(gatewayEnabled: enabled) == enabled)
        }
    }

    @Test func aDisconnectSaysWhichCopiesItLeftOut() async throws {
        var result = envelope(#"""
            {"action": "disconnect", "enabled": true, "mode": "single",
             "harnesses": [{"harness": "cursor", "connected": false, "supported": true, "why_not": null, "off": true}],
             "synced": ["cursor"], "failed": [],
             "targets": [{"name": "cursor", "added": ["pd__notion"], "updated": [], "skipped": [], "pruned": [],
                          "gateway_entry": "off", "gateway_services": [], "gateway_removed": [],
                          "missing": {"dv__linear": ["MCP_LINEAR_API_KEY"]}}]}
            """#)
        let runner = ScriptedRunner([
            (["mcp", "gateway", "disconnect"], result),
            (["mcp", "gateway", "status"], envelope(Self.statusOn)),
            (["mcp", "gateway", "services"], try reply("swe-mcp-gateway-services")),
        ])
        let model = WarpGateModel()
        let note = try await model.connect("cursor", on: false, swe: SweClient(runner: runner))
        #expect(note == "Cursor has no copy of dv__linear (no value for MCP_LINEAR_API_KEY) yet. "
                + "Set the key in the service's sheet, then sync.")
        // nothing left out: nothing to say
        result = try reply("swe-mcp-gateway-connect")
        runner.set(["mcp", "gateway", "connect"], result)
        #expect(try await model.connect("cursor", on: true, swe: SweClient(runner: runner)) == nil)
    }

    /// The last list keeps its cards up after a failed read, but it no
    /// longer says whether the port answers: the fresh status does.
    @Test func aStaleListDoesNotOutvoteAFreshStatus() async throws {
        let down = Self.statusOn.replacing(#""reachable": true"#, with: #""reachable": false"#)
        let runner = ScriptedRunner([
            (["mcp", "gateway", "status"], envelope(Self.statusOn)),
            (["mcp", "gateway", "services"], try reply("swe-mcp-gateway-services")),
        ])
        let model = WarpGateModel()
        let swe = SweClient(runner: runner)
        await model.load(swe: swe)
        #expect(model.phase == .on)
        runner.set(["mcp", "gateway", "status"], envelope(down))
        runner.set(["mcp", "gateway", "services"], refusal("warp-gate services did not finish in 60s"))
        await model.load(swe: swe)
        #expect(model.services?.reachable == true)
        #expect(model.phase == .notAnswering(port: 8478))
        // and the mode is the status's too: the old list said single
        runner.set(["mcp", "gateway", "status"],
                   envelope(down.replacing(#""mode": "single""#, with: #""mode": "per_server""#)))
        await model.load(swe: swe)
        #expect(model.services?.mode == WarpGate.single)
        #expect(model.mode == WarpGate.perServer)
        #expect(!model.isSingle)
    }

    @Test func aReadUnderAMinuteOldIsKeptAndAFailedOneIsNot() async throws {
        let runner = ScriptedRunner([
            (["mcp", "gateway", "status"], envelope(Self.statusOn)),
            (["mcp", "gateway", "services"], try reply("swe-mcp-gateway-services")),
        ])
        let model = WarpGateModel()
        let swe = SweClient(runner: runner)
        await model.loadIfStale(swe: swe)
        #expect(runner.calls.count == 2)
        await model.loadIfStale(swe: swe)
        #expect(runner.calls.count == 2)
        await model.loadIfStale(swe: swe, now: Date().addingTimeInterval(61))
        #expect(runner.calls.count == 4)
        // a read that failed is tried again at once
        runner.set(["mcp", "gateway", "services"], refusal("no"))
        await model.load(swe: swe)
        let before = runner.calls.count
        await model.loadIfStale(swe: swe)
        #expect(runner.calls.count == before + 2)
    }

    @Test func connectingReadsTheStateAgainAndThrowsWhatFailed() async throws {
        var failed = envelope(#"""
            {"action": "connect", "enabled": true, "mode": "single", "harnesses": [], "synced": [],
             "failed": [{"harness": "codex", "error": "its own server sits under the name warp-gate"}],
             "targets": []}
            """#)
        failed.status = 1
        let runner = ScriptedRunner([
            (["mcp", "gateway", "status"], envelope(Self.statusOn)),
            (["mcp", "gateway", "services"], try reply("swe-mcp-gateway-services")),
            (["mcp", "gateway", "connect", "cursor"], try reply("swe-mcp-gateway-connect")),
            (["mcp", "gateway", "connect", "codex"], failed),
        ])
        let model = WarpGateModel()
        let swe = SweClient(runner: runner)
        try await model.connect("cursor", on: true, swe: swe)
        #expect(runner.calls == [
            ["mcp", "gateway", "connect", "cursor", "--json"],
            ["mcp", "gateway", "status", "--json"],
            ["mcp", "gateway", "services", "--json"],
        ])
        await #expect(throws: WarpGateFailure(message: "Codex: its own server sits under the name warp-gate")) {
            try await model.connect("codex", on: true, swe: swe)
        }
        // the rows on show are the ones swe reports after the attempt
        #expect(runner.calls.last == ["mcp", "gateway", "services", "--json"])
    }

    // MARK: The Per harness grid

    @Test func theGridLeavesTheGatewaysOwnEntryToTheWarpGateView() throws {
        func server(_ name: String, inHub: Bool, harnesses: [String] = ["cursor"],
                    definition: String = #""transport": "http", "url": "http://127.0.0.1:8478/mcp""#) throws -> McpServer {
            let decoder = JSONDecoder()
            decoder.keyDecodingStrategy = .convertFromSnakeCase
            return try decoder.decode(McpServer.self, from: Data(#"""
                {"name": "\#(name)", \#(definition), "harnesses": \#(harnesses), "in_hub": \#(inHub)}
                """#.utf8))
        }
        let entry = try server("warp-gate", inHub: false)
        let api = try server("api", inHub: true)
        #expect(entry.isGatewayEntry)
        #expect(McpInventory(harnesses: ["cursor"], servers: [entry, api]).withoutGatewayEntry.servers == [api])
        // The entry sync writes once warp-gate filters by harness (G39),
        // including malformed or repeated `for`-only queries sync repairs.
        let named = try server("warp-gate", inHub: false,
                               definition: #""transport": "http", "url": "http://127.0.0.1:8478/mcp?for=cursor""#)
        let emptyFor = try server("warp-gate", inHub: false,
                                  definition: #""transport": "http", "url": "http://127.0.0.1:8478/mcp?for=""#)
        let repeatedFor = try server("warp-gate", inHub: false,
                                     definition: #""transport": "http", "url": "http://127.0.0.1:8478/mcp?for=a&for=b""#)
        let maskedRepeatedFor = try server("warp-gate", inHub: false,
                                           definition: #""transport": "http", "url": "http://127.0.0.1:8478/mcp?for=***&for=***""#)
        let malformedFor = try server("warp-gate", inHub: false,
                                      definition: #""transport": "http", "url": "http://127.0.0.1:8478/mcp?for=-x""#)
        for managed in [named, emptyFor, repeatedFor, maskedRepeatedFor, malformedFor] {
            #expect(managed.isGatewayEntry)
            #expect(McpInventory(harnesses: ["cursor"], servers: [managed, api]).withoutGatewayEntry.servers == [api])
        }
        // A server that merely has the name is a server like any other:
        // the hub's, or a harness's own under another definition, which
        // sync reports as a conflict and the grid must still show.
        let hubs = try server("warp-gate", inHub: true)
        let own = try server("warp-gate", inHub: false,
                             definition: #""transport": "stdio", "command": "node", "args": ["/srv/my-gate.js"]"#)
        let elsewhere = try server("warp-gate", inHub: false,
                                   definition: #""transport": "http", "url": "https://gate.example.com/mcp""#)
        let perServer = try server("warp-gate", inHub: false,
                                   definition: #""transport": "http", "url": "http://127.0.0.1:8478/mcp/api""#)
        let otherQuery = try server("warp-gate", inHub: false,
                                    definition: #""transport": "http", "url": "http://127.0.0.1:8478/mcp?team=a""#)
        let mixedQuery = try server("warp-gate", inHub: false,
                                    definition: #""transport": "http", "url": "http://127.0.0.1:8478/mcp?for=cursor&team=a""#)
        for kept in [hubs, own, elsewhere, perServer, otherQuery, mixedQuery] {
            #expect(!kept.isGatewayEntry)
            #expect(McpInventory(harnesses: ["cursor"], servers: [kept, api]).withoutGatewayEntry.servers == [kept, api])
        }
        // A harness that holds only the entry still counts as using MCP:
        // the page works its columns out from the whole list.
        let hubOnly = try server("api", inHub: true, harnesses: [])
        let whole = McpInventory(harnesses: ["cursor", "codex"], servers: [entry, hubOnly])
        #expect(whole.activeHarnesses == ["cursor"])
        #expect(whole.withoutGatewayEntry.activeHarnesses.isEmpty)
    }
}


// MARK: - The gateway pane (G42)

/// The gateway pane's Local, Remote and Own copies sections, the harness
/// strip, and the per-session field, from values alone.
@Suite struct WarpGatePaneTests {
    private func services(_ json: String) throws -> WarpGateServices {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(WarpGateServices.self, from: Data(json.utf8))
    }

    @Test func aServiceRowCarriesTheRunsFieldWhenWarpGateSendsIt() throws {
        let list = try services(#"""
        {"endpoint": "http://127.0.0.1:8478/mcp", "mode": "single", "reachable": true,
         "services": [
           {"id": "dv__playwright", "on": true, "runs": "per_session", "instances": 2},
           {"id": "pd__notion", "on": true, "runs": "once"},
           {"id": "dv__linear", "on": true},
           {"id": "odd", "on": true, "runs": 7}],
         "catalogue": [], "connected": []}
        """#)
        let byId = Dictionary(uniqueKeysWithValues: list.services.map { ($0.id, $0) })
        #expect(byId["dv__playwright"]?.runs == "per_session")
        #expect(byId["dv__playwright"]?.runsPerSession == true)
        #expect(byId["pd__notion"]?.runsPerSession == false)
        // a warp-gate from before G23, and a value of an unknown shape: no tag
        #expect(byId["dv__linear"]?.runs == nil)
        #expect(byId["dv__linear"]?.runsPerSession == false)
        #expect(byId["odd"]?.runs == nil)
    }

    @Test func aHubServiceIsOnTheSideItsHubEntryNames() {
        let notion = WarpGateService(id: "pd__notion")
        let hosted = WarpGateService(id: "pd__wispr", kind: "hosted", host: "api.wisprflow.ai")
        // the hub's entry decides, whatever the row says
        #expect(WarpGateSide.of(notion, hubRemote: false) == .local)
        #expect(WarpGateSide.of(notion, hubRemote: true) == .remote)
        #expect(WarpGateSide.of(hosted, hubRemote: false) == .local)
        // not in the server list: the row's own host or kind
        #expect(WarpGateSide.of(notion, hubRemote: nil) == .local)
        #expect(WarpGateSide.of(hosted, hubRemote: nil) == .remote)
        #expect(WarpGateSide.of(WarpGateService(id: "x", host: "example.com"), hubRemote: nil) == .remote)
        #expect(WarpGateSide.of(WarpGateService(id: "y", kind: "hosted"), hubRemote: nil) == .remote)
    }

    @Test func aCatalogueEntryIsOnTheSideOfItsKind() {
        #expect(WarpGateSide.of(WarpGateCatalogueEntry(id: "a", kind: "hosted")) == .remote)
        #expect(WarpGateSide.of(WarpGateCatalogueEntry(id: "b", kind: "built")) == .local)
        #expect(WarpGateSide.of(WarpGateCatalogueEntry(id: "c", kind: "manual")) == .local)
        #expect(WarpGateSide.of(WarpGateCatalogueEntry(id: "d")) == .local)
        #expect(WarpGateSide.local.addWord == "Install")
        #expect(WarpGateSide.remote.addWord == "Connect")
        #expect(WarpGateSide.allCases.map(\.title) == ["Local", "Remote"])
    }

    private func sample() -> WarpGateServices {
        WarpGateServices(
            services: [
                WarpGateService(id: "a_notes", title: "Notes", on: false, state: "off"),
                WarpGateService(id: "b_linear", title: "Linear", on: true),
                WarpGateService(id: "c_asana", title: "Asana", on: true, kind: "hosted", host: "mcp.asana.com"),
                WarpGateService(id: "d_atlas", title: "Atlas", on: false, state: "off", kind: "hosted"),
                WarpGateService(id: "e_repl", title: "REPL", on: false, gateable: false, whyNot: "stateful", state: "off"),
                WarpGateService(id: "f_exa", title: "Exa", on: true),
            ],
            catalogue: [
                WarpGateCatalogueEntry(id: "dv__supabase", title: "Supabase", addable: true, whyNot: nil, kind: "built"),
                WarpGateCatalogueEntry(id: "pd__granola", title: "Granola", addable: true, whyNot: nil, kind: "hosted"),
                WarpGateCatalogueEntry(id: "so__x", title: "X"),
            ])
    }

    @Test func sectionsListServicesOnFirstThenOffThenTheCatalogue() {
        let sections = WarpGateBoard.make(sample()).sections()
        func names(_ rows: [WarpGateRow]) -> [String] {
            rows.map {
                switch $0.kind {
                case .service(let service): "\(service.title)\(service.on ? "" : " (off)")"
                case .entry(let entry): "+\(entry.title)"
                }
            }
        }
        #expect(names(sections.local) == ["Exa", "Linear", "Notes (off)", "+Supabase", "+X"])
        // Asana is on, Atlas is off in the hub, Granola is not in the hub
        #expect(names(sections.remote) == ["Asana", "Atlas (off)", "+Granola"])
        #expect(sections.ownCopies.map(\.id) == ["e_repl"])
        #expect(sections.count(.local) == 5 && sections.count(.remote) == 3)
    }

    @Test func theHubEntryMovesAServiceBetweenSections() {
        let board = WarpGateBoard.make(sample())
        // Linear's hub entry is a URL; Asana's is a command
        let sections = board.sections(hubRemote: ["b_linear": true, "c_asana": false])
        let local = sections.local.compactMap { row -> String? in
            if case .service(let service) = row.kind { service.id } else { nil }
        }
        let remote = sections.remote.compactMap { row -> String? in
            if case .service(let service) = row.kind { service.id } else { nil }
        }
        #expect(!local.contains("b_linear") && remote.contains("b_linear"))
        #expect(local.contains("c_asana") && !remote.contains("c_asana"))
    }

    @Test func aFilterNarrowsEverySection() {
        let sections = WarpGateBoard.make(sample(), query: "gran").sections()
        #expect(sections.local.isEmpty && sections.ownCopies.isEmpty)
        #expect(sections.remote.map(\.id) == ["entry:pd__granola"])
    }

    @Test func aSectionFoldsAfterTenRowsUnlessFilteredOrUnfolded() {
        let rows = (1...14).map { WarpGateRow(kind: .service(WarpGateService(id: "s\($0)"))) }
        let folded = WarpGateSections.fold(rows, expanded: false, filtering: false)
        #expect(folded.shown.count == 10 && folded.hidden == 4)
        #expect(folded.shown.map(\.id) == rows.prefix(10).map(\.id))
        let open = WarpGateSections.fold(rows, expanded: true, filtering: false)
        #expect(open.shown.count == 14 && open.hidden == 0)
        let searching = WarpGateSections.fold(rows, expanded: false, filtering: true)
        #expect(searching.shown.count == 14 && searching.hidden == 0)
        let ten = WarpGateSections.fold(Array(rows.prefix(10)), expanded: false, filtering: false)
        #expect(ten.shown.count == 10 && ten.hidden == 0)
    }

    @Test func aHarnessButtonSaysWhereItStandsInWords() {
        func button(_ row: WarpGateConnection, single: Bool = true) -> WarpGateHarnessButton {
            .of(row, single: single)
        }
        let through = button(WarpGateConnection(harness: "claude", connected: true))
        #expect(through.state == .through && through.goesThrough)
        #expect(through.tip == "Claude Code: through Warp-Gate. Click to disconnect.")
        #expect(through.accessibilityLabel == "Claude Code, through Warp-Gate")
        #expect(through.accessibilityHint == "Disconnects it from Warp-Gate")
        #expect(through.click == false)

        let not = button(WarpGateConnection(harness: "codex"))
        #expect(not.state == .canConnect && !not.goesThrough && !not.dimmed)
        #expect(not.tip == "Codex: not through Warp-Gate. Click to connect.")
        #expect(not.click == true)

        let cannot = button(WarpGateConnection(harness: "claude-desktop", supported: false, whyNot: "local servers only"))
        #expect(cannot.state == .cannot("Local servers only") && cannot.dimmed)
        #expect(cannot.tip == "Claude Desktop: cannot connect: local servers only.")
        #expect(cannot.accessibilityHint == nil && cannot.click == nil)

        // before one entry per harness is in use nothing is clickable
        let would = button(WarpGateConnection(harness: "codex"), single: false)
        #expect(would.state == .wouldConnect && would.click == nil)
        #expect(would.tip == "Codex: would connect with one entry per harness.")
        let off = button(WarpGateConnection(harness: "cursor", off: true), single: false)
        #expect(off.state == .switchedOff && off.tip == "Cursor: switched off for Warp-Gate.")
    }

    @Test func aButtonSaysSoWhileAnotherChangeRunsOrItsOwnDoes() {
        let through = WarpGateHarnessButton.of(WarpGateConnection(harness: "claude", connected: true), single: true)
        #expect(through.tip(while: .idle) == through.tip)
        #expect(through.tip(while: .waiting)
                == "Claude Code: through Warp-Gate. Another change is running. Try again when it is done.")
        #expect(through.accessibilityHint(while: .waiting) == "Waits for the change that is running")
        #expect(through.tip(while: .inFlight).hasPrefix("Claude Code: disconnecting"))
        #expect(through.accessibilityLabel(while: .inFlight) == "Claude Code, disconnecting")
        let not = WarpGateHarnessButton.of(WarpGateConnection(harness: "codex"), single: true)
        #expect(not.accessibilityLabel(while: .inFlight) == "Codex, connecting")
        // after a failed read the state may be stale: it says so and promises no click
        #expect(through.tip(while: .unavailable) == "Claude Code: through Warp-Gate, as last read. Retry reading Warp-Gate to change it.")
        #expect(through.accessibilityHint(while: .unavailable) == nil)
        // a button that does nothing has nothing to wait for
        let cannot = WarpGateHarnessButton.of(WarpGateConnection(harness: "claude-desktop", supported: false,
                                                                 whyNot: "local servers only"), single: true)
        #expect(cannot.tip(while: .waiting) == cannot.tip)
        #expect(cannot.accessibilityHint(while: .waiting) == nil)
    }

    @Test func eleventhRowOfAnySectionFolds() {
        let rows = (1...11).map { WarpGateRow(kind: .service(WarpGateService(id: "own\($0)", gateable: false))) }
        let folded = WarpGateSections.fold(rows, expanded: false, filtering: false)
        #expect(folded.shown.count == 10 && folded.hidden == 1)
        #expect(WarpGateSections.fold(Array(rows.prefix(10)), expanded: false, filtering: false).hidden == 0)
    }

    @Test func everyHarnessGetsAButtonInSwesOrder() {
        let rows = [WarpGateConnection(harness: "claude", connected: true), WarpGateConnection(harness: "codex")]
        #expect(rows.map { WarpGateHarnessButton.of($0, single: true).harness } == ["claude", "codex"])
    }

    @Test func theMissingKeyNoteEndsWhenTheServiceRecovers() {
        #expect(WarpGateShareStep.offNoteApplies(on: false, missingKeys: ["MCP_X_KEY"]))
        // turned on from the sheet, or the key saved: the note no longer shows
        #expect(!WarpGateShareStep.offNoteApplies(on: true, missingKeys: ["MCP_X_KEY"]))
        #expect(!WarpGateShareStep.offNoteApplies(on: false, missingKeys: []))
    }
}
