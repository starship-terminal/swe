import Foundation
import Testing
@testable import SWECore

/// Turning one entry per harness on or off: the `--gateway-only` report,
/// the dialog's words derived from it (the web app derives the same), and
/// the commands the model sends.
@Suite @MainActor struct WarpGateModePlanTests {
    private typealias Target = McpSyncReport.Target
    private typealias Row = McpSyncReport.CatchUp.Row

    private func reply(_ fixtureName: String) throws -> CommandResult {
        CommandResult(status: 0, stdout: try fixture(fixtureName), stderr: "")
    }

    private func envelope(_ data: String) -> CommandResult {
        CommandResult(status: 0, stdout: Data(#"{"schema": 1, "data": \#(data)}"#.utf8), stderr: "")
    }

    private func report(_ targets: [Target], services: [String] = ["a", "b"],
                        catchUp: McpSyncReport.CatchUp? = nil) -> McpSyncReport {
        McpSyncReport(source: "swe", dryRun: true, selected: services, targets: targets,
                      gatewayOnly: true, gatewayServices: services, catchUp: catchUp)
    }

    private func plan(_ direction: WarpGateModePlan.Direction, _ report: McpSyncReport?) -> WarpGateModePlan {
        WarpGateModePlan(direction: direction, report: report, harnessName: { $0.capitalized })
    }

    private func row(_ target: Target) -> WarpGateModePlan.Row { WarpGateModePlan.row(target) }

    // MARK: The report

    @Test func theGatewayOnlyReportDecodes() async throws {
        let runner = FakeRunner(try reply("swe-mcp-sync-gateway-only"))
        let report = try await SweClient(runner: runner).gatewayOnlySync(dryRun: true,
                                                                        assuming: ["--assume-mode=single"])
        #expect(runner.calls == [["mcp", "sync", "swe", "--all", "--gateway-only", "--dry-run",
                                  "--assume-mode=single", "--no-interactive", "--json"]])
        #expect(report.gatewayOnly)
        #expect(report.gatewayServices == ["api", "notes"])
        #expect(report.targets.map(\.localOnly) == [false, true, false, false, false, false, false])
        let catchUp = try #require(report.catchUp)
        #expect(catchUp.error == nil)
        #expect(catchUp.targets.count == 6)
        #expect(catchUp.targets[0] == Row(name: "claude", added: ["dv__playwright", "remote"]))
    }

    @Test func aFullReportHasNoCatchUpAndOlderOnesStillDecode() throws {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let full = try decoder.decode(McpSyncReport.self, from: Data(#"""
            {"source": "swe", "dry_run": true, "selected": [], "adopted": [],
             "targets": [{"name": "cursor", "added": [], "updated": [], "skipped": [], "pruned": [],
                          "local_only": true}]}
            """#.utf8))
        #expect(!full.gatewayOnly)
        #expect(full.gatewayServices.isEmpty)
        #expect(full.catchUp == nil)
        #expect(full.targets[0].localOnly)
        let old = try decoder.decode(McpSyncReport.self, from: Data(#"""
            {"source": "swe", "dry_run": false, "selected": ["a"],
             "targets": [{"name": "cursor", "added": ["a"], "updated": [], "skipped": [], "pruned": []}]}
            """#.utf8))
        #expect(old == McpSyncReport(source: "swe", dryRun: false, selected: ["a"],
                                     targets: [Target(name: "cursor", added: ["a"])]))
        // a catch-up that stops carries its reason and no rows
        let stopped = try decoder.decode(McpSyncReport.CatchUp.self, from: Data(
            #"{"targets": [], "error": "Not syncing: no value for MCP_API_KEY (used by api)."}"#.utf8))
        #expect(stopped == .init(error: "Not syncing: no value for MCP_API_KEY (used by api)."))
    }

    // MARK: Title and lead

    @Test func theTitleCountsTheHarnessesWhoseEntryTheRunTouches() {
        let on = report([
            Target(name: "claude", gatewayEntry: "added", gatewayRemoved: ["a"]),
            Target(name: "codex", gatewayEntry: "kept"),
            Target(name: "cursor", gatewayEntry: "updated"),
            Target(name: "droid", gatewayEntry: "off"),
            Target(name: "claude-desktop", gatewayEntry: "unsupported", localOnly: true),
            Target(name: "copilot", gatewayEntry: "conflict"),
        ])
        #expect(plan(.on, on).count == 3)
        #expect(plan(.on, on).title == "Turn on Warp-Gate for 3 harnesses")
        // turning off counts only the entries taken out
        #expect(plan(.off, on).count == 0)
        #expect(plan(.off, on).title == "Turn off Warp-Gate")

        let one = report([Target(name: "claude", added: ["a", "b"], gatewayEntry: "removed"),
                          Target(name: "cursor")])
        #expect(plan(.off, one).title == "Turn off Warp-Gate for 1 harness")
        #expect(plan(.on, one).title == "Turn on Warp-Gate")

        // before the report: the verb alone, no rows, no count
        let loading = plan(.on, nil)
        #expect(loading.title == "Turn on Warp-Gate")
        #expect(loading.count == nil && loading.rows.isEmpty && loading.catchUp == nil)
        #expect(plan(.off, nil).title == "Turn off Warp-Gate")
        #expect(plan(.on, nil).confirm == "Turn on")
        #expect(plan(.off, nil).confirm == "Turn off")
    }

    @Test func theLeadNamesHowManySharedServicesTheEntryReaches() {
        #expect(plan(.on, report([], services: ["a", "b", "c"])).lead
                == "Each gets one entry, `warp-gate`, which reaches the 3 shared services. Nothing else in their configs changes.")
        #expect(plan(.on, report([], services: ["a"])).lead
                == "Each gets one entry, `warp-gate`, which reaches the 1 shared service. Nothing else in their configs changes.")
        #expect(plan(.off, report([], services: ["a", "b"])).lead
                == "Each loses its `warp-gate` entry and gets its own entry back for each of the 2 shared services. Nothing else in their configs changes.")
        #expect(plan(.off, report([], services: ["a"])).lead
                == "Each loses its `warp-gate` entry and gets its own entry back for each of the 1 shared service. Nothing else in their configs changes.")
        // while the preview is out, or when the report names none
        #expect(plan(.on, nil).lead
                == "Each gets one entry, `warp-gate`, which reaches the shared services. Nothing else in their configs changes.")
        #expect(plan(.off, report([], services: [])).lead
                == "Each loses its `warp-gate` entry and gets its own entry back for each shared service. Nothing else in their configs changes.")
    }

    // MARK: Rows

    @Test func everyRowKindReadsAsTheSpecSays() {
        func text(_ target: Target) -> String { row(target).text }
        // turning on
        #expect(text(Target(name: "c", gatewayEntry: "added")) == "Adds `warp-gate`")
        #expect(text(Target(name: "c", gatewayEntry: "added", gatewayRemoved: ["a", "b", "c", "d", "e"]))
                == "Adds `warp-gate`, removes 5 per-server entries")
        #expect(text(Target(name: "c", gatewayEntry: "added", gatewayRemoved: ["a"]))
                == "Adds `warp-gate`, removes 1 per-server entry")
        #expect(text(Target(name: "c", gatewayEntry: "kept")) == "Already has `warp-gate`")
        #expect(text(Target(name: "c", gatewayEntry: "updated")) == "Moves `warp-gate` to the new port")
        #expect(text(Target(name: "c", skipped: ["node_repl"], gatewayEntry: "added", gatewayRemoved: ["a"]))
                == "Adds `warp-gate`, removes 1 per-server entry, keeps its own node_repl")
        #expect(text(Target(name: "c", skipped: ["a", "b"])) == "Keeps its own a and b")
        // turning off
        #expect(text(Target(name: "c", gatewayEntry: "removed")) == "Removes `warp-gate`")
        #expect(text(Target(name: "c", added: ["a", "b", "c"], gatewayEntry: "removed"))
                == "Removes `warp-gate`, puts back 3 per-server entries")
        #expect(text(Target(name: "c", added: ["a"], gatewayEntry: "removed"))
                == "Removes `warp-gate`, puts back 1 per-server entry")
        // disconnected
        #expect(text(Target(name: "c", updated: ["a", "b"], gatewayEntry: "off"))
                == "Disconnected: 2 entries become their own copies")
        #expect(text(Target(name: "c", updated: ["a"], gatewayEntry: "off"))
                == "Disconnected: 1 entry becomes its own copy")
        #expect(text(Target(name: "c", gatewayEntry: "off")) == "Skipped: disconnected")
        // any other harness that has entries rewritten
        #expect(text(Target(name: "c", updated: ["a", "b"], gatewayEntry: "kept"))
                == "Already has `warp-gate`, rewrites 2 per-server entries")
        #expect(text(Target(name: "c", updated: ["a"])) == "Rewrites 1 per-server entry")
        // skipped
        #expect(text(Target(name: "c", gatewayEntry: "unsupported", localOnly: true))
                == "Skipped: takes local servers only")
        #expect(text(Target(name: "c", localOnly: true)) == "Skipped: takes local servers only")
        #expect(text(Target(name: "c", gatewayEntry: "conflict")) == "Skipped: has its own server named warp-gate")
        // A harness with its own warp-gate still has its shared servers' entries settled.
        #expect(text(Target(name: "c", updated: ["a", "b"], gatewayEntry: "conflict"))
                == "Keeps its own server named `warp-gate`, rewrites 2 per-server entries")
        // nothing
        #expect(text(Target(name: "c")) == "No change")
    }

    /// The same rows as `test_a_mode_row_says_what_happens_to_the_allow_rules`
    /// checks on the web page.
    @Test func aRowSaysWhatHappensToTheAllowRules() {
        typealias Rules = McpSyncReport.Target.Permissions
        let both = row(Target(name: "c", gatewayEntry: "added", gatewayRemoved: ["a"],
                              permissions: Rules(added: ["x", "y"], removed: ["z"])))
        #expect(both.text == "Adds `warp-gate`, removes 1 per-server entry, adds 2 allow rules, removes 1 allow rule")
        #expect(both.changes && !both.skipped)
        // the rules alone change: not a row that stays the same
        let rulesOnly = row(Target(name: "c", gatewayEntry: "kept", permissions: Rules(removed: ["z"])))
        #expect(rulesOnly.text == "Already has `warp-gate`, removes 1 allow rule")
        #expect(rulesOnly.changes && !rulesOnly.muted)
        #expect(row(Target(name: "c", permissions: Rules(added: ["x"]))).text == "Adds 1 allow rule")
        let off = row(Target(name: "c", gatewayEntry: "off", permissions: Rules(removed: ["z"])))
        #expect(off.text == "Skipped: disconnected; removes 1 allow rule")
        #expect(off.changes && !off.skipped)
        let stuck = row(Target(name: "c", gatewayEntry: "off",
                               permissions: Rules(removed: ["mcp__api__*"], unwritable: "~/.claude/settings.json")))
        #expect(stuck.text == "Skipped: disconnected; cannot write its allow rules in ~/.claude/settings.json "
                + "(mcp__api__* would still be allowed without a prompt)")
        #expect(!stuck.changes && !stuck.skipped && stuck.stuck && !stuck.muted)
        let kept = row(Target(name: "c", gatewayEntry: "kept",
                              permissions: Rules(removed: ["mcp__api__*"], unwritable: "~/.claude/settings.json")))
        #expect(kept.text == "Already has `warp-gate`, cannot write its allow rules in ~/.claude/settings.json "
                + "(mcp__api__* would still be allowed without a prompt)")
        #expect(!kept.changes && kept.stuck && !kept.muted)
        // a rule that could only not be added is no warning
        let unadded = row(Target(name: "c", gatewayEntry: "kept",
                                 permissions: Rules(added: ["x"], unwritable: "~/.claude/settings.json")))
        #expect(!unadded.stuck && unadded.muted)
        for rules in [Rules(), nil] {
            #expect(row(Target(name: "c", gatewayEntry: "kept", permissions: rules)).text == "Already has `warp-gate`")
        }
    }

    @Test func skippedAndUnchangedRowsAreMuted() {
        let changing = row(Target(name: "c", gatewayEntry: "added"))
        #expect(changing.changes && !changing.skipped && !changing.muted)
        for target in [Target(name: "c", localOnly: true), Target(name: "c", gatewayEntry: "conflict"),
                       Target(name: "c", gatewayEntry: "off")] {
            let skipped = row(target)
            #expect(skipped.skipped && skipped.muted && !skipped.changes, "\(target)")
        }
        let disconnected = row(Target(name: "c", updated: ["a"], gatewayEntry: "off"))
        #expect(disconnected.changes && !disconnected.muted)
        for target in [Target(name: "c"), Target(name: "c", gatewayEntry: "kept"), Target(name: "c", skipped: ["a"])] {
            let still = row(target)
            #expect(!still.changes && !still.skipped && still.muted, "\(target)")
        }
        let plan = plan(.on, report([Target(name: "b", gatewayEntry: "added"), Target(name: "a")]))
        #expect(plan.rows.map(\.harness) == ["b", "a"])
    }

    // MARK: Also out of sync

    @Test func theCatchUpSumsWhatTheFullSyncWouldAlsoDo() throws {
        let catchUp = McpSyncReport.CatchUp(targets: [
            Row(name: "claude", added: ["dv__sentry", "dv__vercel", "node_repl"]),
            Row(name: "claude-desktop", added: ["dv__sentry", "dv__vercel", "node_repl", "sr__context7", "sr__exa",
                                                "sr__firecrawl", "sr__github", "sr__linear", "sr__memory",
                                                "sr__notion", "sr__slack"]),
            Row(name: "cursor", added: ["dv__playwright", "dv__sentry", "dv__vercel", "node_repl"]),
            Row(name: "opencode", added: ["dv__playwright", "dv__sentry", "dv__vercel", "node_repl"]),
            Row(name: "codex", added: ["dv__playwright", "dv__sentry", "dv__vercel"], updated: ["node_repl"]),
        ])
        let section = try #require(plan(.on, report([], catchUp: catchUp)).catchUp)
        #expect(section == .init(lines: ["Add 12 hub servers missing from 5 harnesses",
                                         "dv__playwright, dv__sentry, dv__vercel and 9 more",
                                         "Rewrite node_repl in Codex"],
                                 disabled: false))
        #expect(WarpGateModePlan.catchUpHeading == "Also out of sync (not changed unless ticked)")
    }

    @Test func theCatchUpNamesUpToThreeAndGroupsPerHarness() throws {
        func lines(_ rows: [Row]) -> [String]? {
            plan(.off, report([], catchUp: .init(targets: rows))).catchUp?.lines
        }
        #expect(lines([Row(name: "cursor", added: ["b"])]) == ["Add 1 hub server missing from 1 harness", "b"])
        #expect(lines([Row(name: "cursor", added: ["b", "a"]), Row(name: "codex", added: ["a"])])
                == ["Add 2 hub servers missing from 2 harnesses", "a and b"])
        #expect(lines([Row(name: "cursor", added: ["c", "b", "a"])])
                == ["Add 3 hub servers missing from 1 harness", "a, b and c"])
        #expect(lines([Row(name: "cursor", added: ["d", "c", "b", "a"])])
                == ["Add 4 hub servers missing from 1 harness", "a, b, c and 1 more"])
        // rewrites and removals, grouped per harness, in the report's order
        #expect(lines([Row(name: "codex", updated: ["node_repl", "exa"]),
                       Row(name: "cursor", updated: ["x"], removed: ["old"]),
                       Row(name: "droid", removed: ["p", "q", "r"])])
                == ["Rewrite node_repl and exa in Codex", "Rewrite x in Cursor",
                    "Remove old from Cursor", "Remove p, q and r from Droid"])
        // no rows: no section
        #expect(lines([]) == nil)
        #expect(plan(.on, report([])).catchUp == nil)
    }

    @Test func aFullSyncThatWouldStopDisablesTheBox() throws {
        let error = "Not syncing: no value for MCP_LINEAR_API_KEY (used by dv__linear)."
        let section = try #require(plan(.on, report([], catchUp: .init(error: error))).catchUp)
        #expect(section.disabled)
        #expect(section.lines == ["The full sync would stop: \(error)"])
    }

    @Test func theDefaultHarnessNamesAreTheAppsOwn() throws {
        let section = try #require(WarpGateModePlan(
            direction: .on, report: report([], catchUp: .init(targets: [Row(name: "codex", updated: ["a"])]))).catchUp)
        #expect(section.lines == ["Rewrite a in \(HarnessMark("codex").name)"])
    }

    // MARK: The model

    private static let statusOn = #"""
        {"enabled": true, "port": 8478, "mode": "per_server", "endpoint": "http://127.0.0.1:8478/mcp",
         "binary": "/usr/local/bin/warp-gate", "installed": true, "reachable": true, "error": null, "servers": []}
        """#
    private static let gateOnly = #"""
        {"source": "swe", "dry_run": true, "selected": [], "adopted": [], "gateway_only": true,
         "gateway_services": ["api"],
         "targets": [{"name": "cursor", "added": [], "updated": [], "skipped": [], "pruned": [],
                      "gateway_entry": "added", "gateway_services": ["api"], "gateway_removed": ["api"],
                      "local_only": false}],
         "catch_up": {"targets": [{"name": "cursor", "added": ["remote"], "updated": [], "removed": []}],
                      "error": null}}
        """#

    private func loadedModel(_ runner: ScriptedRunner) async -> WarpGateModel {
        let model = WarpGateModel()
        await model.load(swe: SweClient(runner: runner))
        return model
    }

    private func script(mode: String) throws -> ScriptedRunner {
        ScriptedRunner([
            (["mcp", "gateway", "status"], envelope(Self.statusOn)),
            (["mcp", "gateway", "services"], try reply("swe-mcp-gateway-services")),
            (["mcp", "gateway", "mode"],
             envelope(#"{"mode": "\#(mode)", "changed": true, "sync": "swe mcp sync swe --all --gateway-only"}"#)),
            (["mcp", "sync"], envelope(Self.gateOnly)),
        ])
    }

    private static func writes(_ runner: ScriptedRunner) -> [[String]] {
        runner.calls.filter { !$0.contains("--dry-run") && !$0.starts(with: ["mcp", "gateway", "status"])
            && !$0.starts(with: ["mcp", "gateway", "services"]) }
    }

    @Test func turningOnPreviewsAndRunsTheGatewayOnlySync() async throws {
        let runner = try script(mode: WarpGate.single)
        let model = await loadedModel(runner)
        let swe = SweClient(runner: runner)
        let shown = try await model.preview(.useSingleEntry, swe: swe)
        let dryRun = ["mcp", "sync", "swe", "--all", "--gateway-only", "--dry-run", "--assume-mode=single",
                      "--no-interactive", "--json"]
        #expect(runner.calls.last == dryRun)
        #expect(shown.catchUp?.targets.first?.added == ["remote"])

        try await model.apply(.useSingleEntry, approved: shown, swe: swe)
        #expect(runner.calls.filter { $0.contains("--dry-run") } == [dryRun, dryRun])
        #expect(Self.writes(runner) == [
            ["mcp", "gateway", "mode", "single", "--json"],
            ["mcp", "sync", "swe", "--all", "--gateway-only", "--no-interactive", "--json"],
        ])
        #expect(!model.syncOwed)
    }

    @Test func turningOffWithTheBoxTickedRunsTheFullSync() async throws {
        let runner = try script(mode: WarpGate.perServer)
        let model = await loadedModel(runner)
        let swe = SweClient(runner: runner)
        let shown = try await model.preview(.usePerServer, swe: swe)
        #expect(runner.calls.last == ["mcp", "sync", "swe", "--all", "--gateway-only", "--dry-run",
                                      "--assume-mode=per_server", "--no-interactive", "--json"])
        try await model.apply(.usePerServer, approved: shown, catchUp: true, swe: swe)
        #expect(Self.writes(runner) == [
            ["mcp", "gateway", "mode", "per_server", "--json"],
            ["mcp", "sync", "swe", "--all", "--force", "--no-adopt", "--no-interactive", "--json"],
        ])
    }

    @Test func theCatchUpIsComparedOnlyWhenTicked() async throws {
        let runner = try script(mode: WarpGate.single)
        let model = await loadedModel(runner)
        let swe = SweClient(runner: runner)
        let shown = try await model.preview(.useSingleEntry, swe: swe)
        // the gateway's own entries plan the same; the rest moved
        runner.set(["mcp", "sync"], envelope(Self.gateOnly.replacing(#"["remote"]"#, with: #"["remote", "other"]"#)))
        do {
            try await model.apply(.useSingleEntry, approved: shown, catchUp: true, swe: swe)
            Issue.record("a stale catch-up was taken")
        } catch let changed as WarpGatePlanChanged {
            #expect(changed.report.catchUp?.targets.first?.added == ["remote", "other"])
        }
        #expect(Self.writes(runner).isEmpty)
        // unticked, what it does not run is not compared
        try await model.apply(.useSingleEntry, approved: shown, swe: swe)
        #expect(Self.writes(runner).last == ["mcp", "sync", "swe", "--all", "--gateway-only", "--no-interactive",
                                             "--json"])
    }

    @Test func aModeChangeLeftOwedIsFinishedByTheGatewayOnlySync() async throws {
        let runner = try script(mode: WarpGate.single)
        let model = await loadedModel(runner)
        let swe = SweClient(runner: runner)
        let shown = try await model.preview(.useSingleEntry, swe: swe)
        runner.set(["mcp", "sync", "swe", "--all", "--force"],
                   CommandResult(status: 1, stdout: Data(), stderr: "Not syncing: no value for MCP_API_KEY (used by api)."))
        await #expect(throws: SweError.self) {
            try await model.apply(.useSingleEntry, approved: shown, catchUp: true, swe: swe)
        }
        #expect(model.owed == .useSingleEntry)
        let finish = try await model.preview(.finishSync, swe: swe)
        #expect(runner.calls.last == ["mcp", "sync", "swe", "--all", "--gateway-only", "--dry-run",
                                      "--no-interactive", "--json"])
        try await model.apply(.finishSync, approved: finish, swe: swe)
        #expect(Self.writes(runner).last == ["mcp", "sync", "swe", "--all", "--gateway-only", "--no-interactive",
                                             "--json"])
        #expect(!model.syncOwed)
    }

    @Test func theModeChangesNameTheirAssumptionAndPreviewOnlyWithTheGatewayOn() {
        #expect(WarpGateChange.usePerServer.assumption == "--assume-mode=per_server")
        #expect(WarpGateChange.usePerServer.id == "per_server")
        #expect(WarpGateChange.usePerServer.service == nil)
        #expect(WarpGateChange.useSingleEntry.modeDirection == .on)
        #expect(WarpGateChange.usePerServer.modeDirection == .off)
        #expect(WarpGateChange.turnOn.modeDirection == nil)
        #expect(WarpGateChange.usePerServer.isModeChange && !WarpGateChange.finishSync.isModeChange)
        for enabled in [false, true] {
            #expect(WarpGateChange.usePerServer.needsPreview(gatewayEnabled: enabled) == enabled)
        }
        #expect(WarpGateChange.usePerServer.needsPreview(gatewayEnabled: false, syncOwed: true))
    }
}
