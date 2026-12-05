import Foundation
import Testing
@testable import SWECore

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
                                                   sync: "swe mcp sync swe --all --force"))

        let uninstall = FakeRunner(envelope(#"{"enabled": false, "port": 8478, "mode": "single", "sync": null}"#))
        #expect(try await SweClient(runner: uninstall).gatewayInstall(false).sync == nil)
        #expect(uninstall.calls == [["mcp", "gateway", "uninstall", "--json"]])

        let mode = FakeRunner(try reply("swe-mcp-gateway-mode"))
        let changed = try await SweClient(runner: mode).gatewayMode(WarpGate.perServer)
        #expect(mode.calls == [["mcp", "gateway", "mode", "per_server", "--json"]])
        #expect(changed == WarpGateModeResult(mode: "per_server", changed: true,
                                              sync: "swe mcp sync swe --all --force"))
    }

    @Test func theSyncReportCarriesTheGatewayFields() async throws {
        let runner = FakeRunner(try reply("swe-mcp-sync-single"))
        let report = try await SweClient(runner: runner).gatewaySync(dryRun: true,
                                                                    assuming: ["--assume-gateway=on"])
        #expect(runner.calls == [["mcp", "sync", "swe", "--all", "--force", "--dry-run",
                                  "--assume-gateway=on", "--no-interactive", "--json"]])
        #expect(report.dryRun)
        #expect(report.targets.contains { $0.gatewayEntry != nil })
        let real = FakeRunner(try reply("swe-mcp-sync"))
        let done = try await SweClient(runner: real).gatewaySync(dryRun: false,
                                                                assuming: ["--assume-gateway=on"])
        // The assumption is a dry run's only: a real sync never takes it.
        #expect(real.calls == [["mcp", "sync", "swe", "--all", "--force", "--no-interactive", "--json"]])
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

    /// warp-gate can serve a server reached at a URL, but swe cannot share
    /// or sync one yet: off, it stays per harness and says why. One that
    /// is on already (shared with warp-gate's own CLI) is still on.
    @Test func aServerReachedAtAURLStaysPerHarnessUntilSweCanShareIt() {
        let list = WarpGateServices(services: [
            WarpGateService(id: "web", on: false, gateable: true, state: "off"),
            WarpGateService(id: "docs", on: true, gateable: true, state: "running"),
            WarpGateService(id: "notes", on: false, gateable: true, state: "off"),
        ])
        let board = WarpGateBoard.make(list, reachedAtURL: ["web", "docs"])
        #expect(board.on.map(\.id) == ["docs"])
        #expect(board.available.map(\.id) == ["notes"])
        #expect(board.perHarness.map(\.id) == ["web"])
        #expect(WarpGate.reason(board.perHarness[0].whyNot) == "Reached at a URL")
        #expect(board.shown == 3 && board.total == 3)
        #expect(WarpGateBoard.make(list).available.map(\.id) == ["notes", "web"])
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
        #expect(Set([WarpGateChange.turnOn, .turnOff, .useSingleEntry].map(\.id)).count == 3)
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

        _ = try await model.preview(.turnOn, swe: swe)
        // a preview changes nothing: one dry run, with the assumption
        #expect(runner.calls == [["mcp", "sync", "swe", "--all", "--force", "--dry-run",
                                  "--assume-gateway=on", "--no-interactive", "--json"]])

        let report = try await model.apply(.turnOn, swe: swe)
        #expect(report?.targets.first?.gatewayEntry == "added")
        #expect(Array(runner.calls.dropFirst()) == [
            ["mcp", "gateway", "install", "--json"],
            ["mcp", "sync", "swe", "--all", "--force", "--no-interactive", "--json"],
            ["mcp", "gateway", "status", "--json"],
            ["mcp", "gateway", "services", "--json"],
        ])
        #expect(model.phase == .on)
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
        #expect(try await model.apply(.turnOff, swe: swe) == nil)
        #expect(try await model.apply(.useSingleEntry, swe: swe) == nil)
        #expect(!runner.calls.contains { $0.starts(with: ["mcp", "sync"]) })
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
        let model = WarpGateModel()
        await #expect(throws: SweError.self) {
            try await model.apply(.turnOn, swe: SweClient(runner: runner))
        }
        #expect(model.phase == .on)
        #expect(runner.calls.last == ["mcp", "gateway", "services", "--json"])
    }

    /// A refused install leaves everything as it was: no sync follows.
    @Test func aRefusedInstallRunsNoSync() async throws {
        let runner = ScriptedRunner([(["mcp", "gateway", "install"], refusal("warp-gate is not on PATH."))])
        let model = WarpGateModel()
        await #expect(throws: SweError.self) {
            try await model.apply(.turnOn, swe: SweClient(runner: runner))
        }
        #expect(runner.calls == [["mcp", "gateway", "install", "--json"]])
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
        func server(_ name: String, inHub: Bool) throws -> McpServer {
            let decoder = JSONDecoder()
            decoder.keyDecodingStrategy = .convertFromSnakeCase
            return try decoder.decode(McpServer.self, from: Data(#"""
                {"name": "\#(name)", "transport": "http", "harnesses": ["cursor"], "in_hub": \#(inHub)}
                """#.utf8))
        }
        let entry = try server("warp-gate", inHub: false)
        let own = try server("warp-gate", inHub: true)
        let api = try server("api", inHub: true)
        #expect(McpInventory(harnesses: ["cursor"], servers: [entry, api]).withoutGatewayEntry.servers == [api])
        // a hub server that merely has the name is a server like any other
        #expect(McpInventory(harnesses: ["cursor"], servers: [own, api]).withoutGatewayEntry.servers == [own, api])
    }
}
