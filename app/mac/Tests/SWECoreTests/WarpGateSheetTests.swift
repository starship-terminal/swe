import Foundation
import Testing
@testable import SWECore

/// The service sheet's and the add custom service sheet's model: the
/// `tools`, `set`, `share`, `add` and `update` documents (the fixtures
/// swe's own tests hold byte for byte), the On switch's rule, and the
/// custom service form.
@Suite @MainActor struct WarpGateSheetTests {
    private func reply(_ fixtureName: String, status: Int32 = 0) throws -> CommandResult {
        CommandResult(status: status, stdout: try fixture(fixtureName), stderr: "")
    }

    private func envelope(_ data: String, status: Int32 = 0) -> CommandResult {
        CommandResult(status: status, stdout: Data(#"{"schema": 1, "data": \#(data)}"#.utf8), stderr: "")
    }

    private func refusal(_ message: String) -> CommandResult {
        CommandResult(status: 1, stdout: Data(), stderr: message)
    }

    private static let statusOn = #"""
        {"enabled": true, "port": 8478, "mode": "per_server", "endpoint": "http://127.0.0.1:8478/mcp",
         "binary": "/usr/local/bin/warp-gate", "installed": true, "reachable": true, "error": null, "servers": []}
        """#
    private static let syncReport = #"""
        {"source": "swe", "dry_run": true, "selected": ["pd__notion"], "adopted": [],
         "targets": [{"name": "cursor", "added": [], "updated": ["pd__notion"], "skipped": [], "pruned": [],
                      "gateway_entry": null, "gateway_services": [], "gateway_removed": []}]}
        """#

    // MARK: Contracts

    @Test func toolsDecodeWithTheReadOnlyChip() async throws {
        let runner = FakeRunner(try reply("swe-mcp-gateway-tools"))
        let tools = try await SweClient(runner: runner).gatewayTools("pd__notion")
        #expect(runner.calls == [["mcp", "gateway", "tools", "pd__notion", "--json"]])
        #expect(tools.service == "pd__notion")
        #expect(tools.tools?.map(\.name) == ["API-get-self", "API-post-search", "API-patch-page"])
        #expect(tools.tools?.map(\.readOnly) == [true, true, false])
        #expect(!tools.stale && tools.error == nil)
        // search by name and description, every word
        #expect(tools.matching("search").map(\.name) == ["API-post-search"])
        #expect(tools.matching("page update").map(\.name) == ["API-patch-page"])
        #expect(tools.matching("").count == 3)
        #expect(tools.matching("nothing here").isEmpty)
    }

    /// A refresh that fails exits 1 with the document: the reason reaches
    /// the sheet beside the list warp-gate still has.
    @Test func aFailedRefreshStillDecodes() async throws {
        let runner = FakeRunner(envelope(#"""
            {"service": "dv__linear", "indexed_at": null, "tools": null, "stale": false,
             "error": "no value for MCP_LINEAR_API_KEY"}
            """#, status: 1))
        let tools = try await SweClient(runner: runner).gatewayTools("dv__linear", refresh: true)
        #expect(runner.calls == [["mcp", "gateway", "tools", "dv__linear", "--refresh", "--json"]])
        #expect(tools.tools == nil)
        #expect(tools.error == "no value for MCP_LINEAR_API_KEY")
        #expect(tools.matching("x").isEmpty)
    }

    @Test func setShareAddAndUpdateDecode() async throws {
        let set = FakeRunner(try reply("swe-mcp-gateway-set"))
        #expect(try await SweClient(runner: set).gatewaySet(service: "pd__notion", expose: WarpGate.onDemand)
                == WarpGateSetResult(service: "pd__notion", expose: "on_demand", changed: ["expose", "reads"],
                                     sync: "swe mcp sync swe --all --gateway-only"))
        // an swe from before `changed` and `sync` names no sync
        let old = FakeRunner(envelope(#"{"service": "pd__notion", "expose": "listed"}"#))
        #expect(try await SweClient(runner: old).gatewaySet(service: "pd__notion", expose: WarpGate.listed)
                == WarpGateSetResult(service: "pd__notion", expose: "listed"))
        #expect(set.calls == [["mcp", "gateway", "set", "pd__notion", "--expose=on_demand", "--json"]])

        let share = FakeRunner(try reply("swe-mcp-gateway-share"))
        let shared = try await SweClient(runner: share).gatewayShare(false, server: "pd__notion")
        #expect(share.calls == [["mcp", "gateway", "unshare", "pd__notion", "--json"]])
        #expect(shared == WarpGateShareResult(action: "unshare", changed: ["pd__notion"],
                                              sync: "swe mcp sync swe --all --only=pd__notion --gateway-only"))

        let add = FakeRunner(try reply("swe-mcp-gateway-add"))
        let added = try await SweClient(runner: add).gatewayAdd("so__hn")
        #expect(add.calls == [["mcp", "gateway", "add", "so__hn", "--json"]])
        #expect(added.id == "so__hn" && added.on && added.dir == "/srv/checkouts/mcp-hn")
        #expect(added.missingKeys == ["MCP_HN_TOKEN"])
        #expect(added.sync == "swe mcp sync swe --all --only=so__hn --force")

        let update = FakeRunner(try reply("swe-mcp-gateway-update"))
        let updated = try await SweClient(runner: update).gatewayUpdate("so__hn")
        #expect(update.calls == [["mcp", "gateway", "update", "so__hn", "--json"]])
        #expect(updated.sentence == "Updated to 0a1b2c3d4e5f and restarted, 3 tools.")
    }

    @Test func anUpdateSaysWhatHappened() {
        func result(changed: Bool, restarted: Bool, tools: Int?, error: String? = nil) -> WarpGateUpdateResult {
            WarpGateUpdateResult(id: "a", commit: "0a1b2c3d4e5f", previous: nil, changed: changed,
                                 restarted: restarted, tools: tools, error: error)
        }
        #expect(result(changed: false, restarted: false, tools: nil).sentence == "Already up to date.")
        #expect(result(changed: true, restarted: true, tools: 1).sentence
                == "Updated to 0a1b2c3d4e5f and restarted, 1 tool.")
        #expect(result(changed: true, restarted: true, tools: nil, error: "timed out").sentence
                == "Updated to 0a1b2c3d4e5f and restarted. Its tools could not be listed: timed out.")
    }

    // MARK: The service sheet's facts

    @Test func factsReadInThePagesWords() {
        let notion = WarpGateService(id: "pd__notion", tools: 24, toolsUnlisted: 2, calls: 312, callErrors: 2,
                                     dir: "/Users/me/.swe/mcp/servers/mcp-notion")
        #expect(notion.toolsFact == "24 tools · 2 not listed by name")
        #expect(notion.callsFact == "312 calls · 2 errors")
        #expect(notion.repo == "mcp-notion")
        let fresh = WarpGateService(id: "x", tools: 1, calls: 1)
        #expect(fresh.toolsFact == "1 tool")
        #expect(fresh.callsFact == "1 call")
        #expect(fresh.repo == nil)
        #expect(WarpGateService(id: "y").toolsFact == "Not listed yet")
        #expect(WarpGateService(id: "y").callsFact == "None yet")
        // listed says how many tools every session gets
        #expect(notion.exposeNote(WarpGate.listed) == "Its 24 tools appear by name in every session.")
        #expect(fresh.exposeNote(WarpGate.listed) == "Its 1 tool appears by name in every session.")
        #expect(WarpGateService(id: "y").exposeNote(WarpGate.listed) == "Its tools appear by name in every session.")
        #expect(notion.exposeNote(WarpGate.onDemand) == "Agents find its tools through search when they need them.")
    }

    @Test func aTimeReadsAsHowLongAgo() throws {
        let now = try #require(WarpGate.date("2026-12-05T18:00:00Z"))
        #expect(WarpGate.date("2026-12-05T17:41:09") != nil)
        #expect(WarpGate.date("2026-12-05T17:41:09.123Z") != nil)
        #expect(WarpGate.date("not a time") == nil)
        #expect(WarpGate.date(nil) == nil)
        #expect(WarpGate.ago("2026-12-05T15:00:00Z", now: now)?.contains("3") == true)
        #expect(WarpGate.ago(nil) == nil)
    }

    // MARK: The On switch

    /// While the gateway is on a service's switch changes what harnesses
    /// must hold for it in either mode, so the preview comes first; with
    /// it off only the hub flag changes.
    @Test func theOnSwitchPreviewsWhileTheGatewayIsOn() {
        #expect(WarpGateShareStep.of(enabled: true) == .preview)
        #expect(WarpGateShareStep.of(enabled: false) == .direct(note: "Warp-Gate is off, so no harness file changes."))
        let share = WarpGateChange.share(service: "pd__notion", title: "Notion")
        let unshare = WarpGateChange.unshare(service: "pd__notion", title: "Notion")
        let added = WarpGateChange.syncService(service: "so__hn", title: "Hacker News")
        #expect(share.assumption == "--assume-shared=pd__notion")
        #expect(unshare.assumption == "--assume-unshared=pd__notion")
        #expect(added.assumption == nil)
        for change in [share, unshare, added] {
            #expect(change.service != nil)
            #expect(change.needsPreview(gatewayEnabled: false))
        }
        #expect(WarpGateChange.turnOn.service == nil)
        #expect(share.title == "Turn Notion on?" && unshare.title == "Turn Notion off?")
        #expect(Set([share, unshare, added].map(\.id)).count == 3)
    }

    /// Turning a service off previews the sync of that one server in
    /// every harness as if it were unshared, then unshares it and runs
    /// that sync. A narrowed run, so the `warp-gate` entry stays.
    @Test func turningAServiceOffPreviewsThenUnsharesThenSyncsThatServer() async throws {
        let runner = ScriptedRunner([
            (["mcp", "gateway", "status"], envelope(Self.statusOn)),
            (["mcp", "gateway", "services"], try reply("swe-mcp-gateway-services")),
            (["mcp", "gateway", "unshare"], try reply("swe-mcp-gateway-share")),
            (["mcp", "sync"], envelope(Self.syncReport)),
        ])
        let model = WarpGateModel()
        let swe = SweClient(runner: runner)
        await model.load(swe: swe)
        let change = WarpGateChange.unshare(service: "pd__notion", title: "Notion")
        let shown = try await model.preview(change, swe: swe)
        let dryRun = ["mcp", "sync", "swe", "--all", "--gateway-only", "--only=pd__notion",
                      "--dry-run", "--assume-unshared=pd__notion", "--no-interactive", "--json"]
        #expect(runner.calls.last == dryRun)
        let before = runner.calls.count
        _ = try await model.apply(change, approved: shown, swe: swe)
        #expect(Array(runner.calls.dropFirst(before).prefix(3)) == [
            dryRun,
            ["mcp", "gateway", "unshare", "pd__notion", "--json"],
            ["mcp", "sync", "swe", "--all", "--gateway-only", "--only=pd__notion",
             "--no-interactive", "--json"],
        ])
        #expect(!model.syncOwed && !model.isWriting)
    }

    /// The strip's switch and a service's switch sync the gateway's own
    /// entries alone; with the box "Also out of sync" ticked, the full
    /// sync runs in their place, narrowed the same way.
    @Test func aTickedCatchUpRunsTheFullSyncInstead() async throws {
        for change in [WarpGateChange.turnOn, .share(service: "pd__notion", title: "Notion")] {
            let runner = ScriptedRunner([
                (["mcp", "gateway", "status"], envelope(Self.statusOn)),
                (["mcp", "gateway", "services"], try reply("swe-mcp-gateway-services")),
                (["mcp", "gateway", "install"], try reply("swe-mcp-gateway-install")),
                (["mcp", "gateway", "share"], try reply("swe-mcp-gateway-share")),
                (["mcp", "sync"], envelope(Self.syncReport)),
            ])
            let model = WarpGateModel()
            let swe = SweClient(runner: runner)
            await model.load(swe: swe)
            let only = change.service.map { ["--only=" + $0] } ?? []
            let shown = try await model.preview(change, swe: swe)
            #expect(runner.calls.last?.prefix(5 + only.count)
                    == ArraySlice(["mcp", "sync", "swe", "--all", "--gateway-only"] + only))
            _ = try await model.apply(change, approved: shown, catchUp: true, swe: swe)
            #expect(runner.calls.last(where: { $0.starts(with: ["mcp", "sync"]) })
                    == ["mcp", "sync", "swe", "--all"] + only + ["--force", "--no-adopt", "--no-interactive", "--json"])
            #expect(!model.syncOwed)
        }
    }

    @Test func eachSwitchSyncsTheGatewayEntriesAloneAndSaysSo() {
        let gatewayOnly: [WarpGateChange] = [.turnOn, .turnOff, .useSingleEntry, .usePerServer,
                                             .share(service: "a", title: "A"), .unshare(service: "a", title: "A")]
        #expect(gatewayOnly.allSatisfy { $0.syncsGatewayOnly })
        #expect(!WarpGateChange.finishSync.syncsGatewayOnly)
        #expect(!WarpGateChange.syncService(service: "a", title: "A").syncsGatewayOnly)
        for change in gatewayOnly where !change.isModeChange {
            #expect(change.explanation.hasSuffix(" " + WarpGateChange.nothingElse), "\(change.id)")
        }
    }

    /// A share whose sync finished everything but one harness's allow
    /// rules: the file was read-only, so a rule swe wrote for the one
    /// entry is still there and reads of the new service run without the
    /// prompt its `reads: ask` wants. swe exits 1 with its report. The
    /// sync stays owed, and the message names the file and the rule.
    @Test func aSyncThatLeftAnAllowRuleInPlaceStaysOwed() async throws {
        let stuck = #"""
            {"source": "swe", "dry_run": false, "selected": ["pd__notion"], "adopted": [],
             "targets": [{"name": "claude", "added": [], "updated": [], "skipped": [], "pruned": [],
                          "gateway_entry": null, "gateway_services": [], "gateway_removed": [],
                          "permissions": {"added": [], "removed": ["mcp__warp-gate__call_read_tool"],
                                          "unwritable": "/Users/k/.claude/settings.json", "unindexed": []}},
                         {"name": "cursor", "added": [], "updated": ["pd__notion"], "skipped": [], "pruned": [],
                          "gateway_entry": null, "gateway_services": [], "gateway_removed": [],
                          "permissions": {"added": [], "removed": [], "unwritable": null, "unindexed": []}}]}
            """#
        for status: Int32 in [1, 0] {  // swe now, and a swe from before it failed such a run
            let runner = ScriptedRunner([
                (["mcp", "gateway", "status"], envelope(Self.statusOn)),
                (["mcp", "gateway", "services"], try reply("swe-mcp-gateway-services")),
                (["mcp", "gateway", "share"],
                 envelope(#"{"action": "share", "changed": ["pd__notion"], "sync": "swe mcp sync swe --all --only=pd__notion --gateway-only"}"#)),
                (["mcp", "sync", "swe", "--all", "--gateway-only", "--only=pd__notion", "--dry-run"],
                 envelope(Self.syncReport)),
                (["mcp", "sync"], envelope(stuck, status: status)),
            ])
            let model = WarpGateModel()
            let swe = SweClient(runner: runner)
            await model.load(swe: swe)
            let change = WarpGateChange.share(service: "pd__notion", title: "Notion")
            let shown = try await model.preview(change, swe: swe)
            let failure = await #expect(throws: WarpGateFailure.self) {
                try await model.apply(change, approved: shown, swe: swe)
            }
            #expect(failure?.message == "Claude Code could not write its allow rules in /Users/k/.claude/settings.json. "
                    + "May still be allowed without a prompt: mcp__warp-gate__call_read_tool. "
                    + "Make the file writable, then finish the sync.")
            #expect(model.owed == change)

            // writable again: "Finish the sync" runs it and nothing is owed
            runner.set(["mcp", "sync", "swe", "--all", "--gateway-only", "--only=pd__notion", "--no-interactive"],
                       envelope(Self.syncReport))
            let finish = try await model.preview(.finishSync, swe: swe)
            _ = try await model.apply(.finishSync, approved: finish, swe: swe)
            #expect(!model.syncOwed)
        }
    }

    /// A share whose sync stopped is owed: the next try reruns that one
    /// server's sync, even though the flag is already set and swe names
    /// no sync for a share that changed nothing.
    @Test func aServiceSyncThatStoppedIsRunAgainOnTheNextTry() async throws {
        let runner = ScriptedRunner([
            (["mcp", "gateway", "status"], envelope(Self.statusOn)),
            (["mcp", "gateway", "services"], try reply("swe-mcp-gateway-services")),
            (["mcp", "gateway", "share"],
             envelope(#"{"action": "share", "changed": ["pd__notion"], "sync": "swe mcp sync swe --all --only=pd__notion --gateway-only"}"#)),
            (["mcp", "sync", "swe", "--all", "--gateway-only", "--only=pd__notion", "--dry-run"],
             envelope(Self.syncReport)),
            (["mcp", "sync"], refusal("cursor: could not write ~/.cursor/mcp.json")),
        ])
        let model = WarpGateModel()
        let swe = SweClient(runner: runner)
        await model.load(swe: swe)
        let change = WarpGateChange.share(service: "pd__notion", title: "Notion")
        let shown = try await model.preview(change, swe: swe)
        await #expect(throws: SweError.self) { try await model.apply(change, approved: shown, swe: swe) }
        #expect(model.syncOwed)

        #expect(model.owed == change)
        // another change waits: its preview would not show this sync
        await #expect(throws: WarpGateFailure.self) {
            try await model.apply(.unshare(service: "dv__linear", title: "Linear"), approved: shown, swe: swe)
        }
        // "Finish the sync" previews that one server's sync as the hub
        // holds it now: no assumption
        runner.set(["mcp", "sync", "swe", "--all", "--gateway-only", "--only=pd__notion", "--no-interactive"],
                   envelope(Self.syncReport))
        let finish = try await model.preview(.finishSync, swe: swe)
        #expect(runner.calls.last == ["mcp", "sync", "swe", "--all", "--gateway-only", "--only=pd__notion",
                                      "--dry-run", "--no-interactive", "--json"])
        _ = try await model.apply(.finishSync, approved: finish, swe: swe)
        #expect(!model.syncOwed)
        #expect(runner.calls.last(where: { $0.starts(with: ["mcp", "sync"]) })
                == ["mcp", "sync", "swe", "--all", "--gateway-only", "--only=pd__notion",
                    "--no-interactive", "--json"])
        // never a full sync, which no preview here showed
        #expect(!runner.calls.contains { $0.starts(with: ["mcp", "sync"]) && $0.contains("--force") })
    }

    /// Kai's call, "Turn off, with a note": turning off a service whose key
    /// is not saved changes the hub flag alone, in either mode, since no
    /// harness could run its own copy. Turning one on, or off with every
    /// key saved, still previews the sync.
    @Test func turningOffAServiceWithAKeyMissingChangesTheHubAlone() async throws {
        let missing = WarpGateShareStep.of(enabled: true, turningOn: false, missingKeys: ["MCP_X_KEY", "MCP_Y_KEY"])
        guard case .direct = missing else { Issue.record("a keyless turn-off previewed a sync"); return }
        #expect(WarpGateShareStep.offNote(missingKeys: ["MCP_X_KEY"])
                == "Off. Not added to your harnesses until you save MCP_X_KEY.")
        #expect(WarpGateShareStep.offNote(missingKeys: ["MCP_X_KEY", "MCP_Y_KEY"])
                == "Off. Not added to your harnesses until you save MCP_X_KEY, MCP_Y_KEY.")
        #expect(WarpGateShareStep.of(enabled: true, turningOn: true, missingKeys: ["MCP_X_KEY"]) == .preview)
        #expect(WarpGateShareStep.of(enabled: true, turningOn: false, missingKeys: []) == .preview)
        #expect(WarpGateShareStep.of(enabled: false, turningOn: false, missingKeys: ["MCP_X_KEY"])
                == .of(enabled: false))

        // The hub flag goes and nothing is synced or owed.
        let runner = ScriptedRunner([
            (["mcp", "gateway", "unshare"], envelope(#"{"action": "unshare", "changed": ["dv__linear"], "sync": "swe mcp sync swe --all --only=dv__linear --force"}"#)),
            (["mcp", "gateway", "status"], envelope(Self.statusOn)),
            (["mcp", "gateway", "services"], try reply("swe-mcp-gateway-services")),
        ])
        let model = WarpGateModel()
        try await model.setShared("dv__linear", on: false, swe: SweClient(runner: runner))
        #expect(runner.calls.first == ["mcp", "gateway", "unshare", "dv__linear", "--json"])
        #expect(!runner.calls.contains { $0.starts(with: ["mcp", "sync"]) })
        #expect(!model.syncOwed)
    }

    /// With the gateway off, the switch changes the hub flag alone.
    @Test func withTheGatewayOffTheSwitchSetsTheFlagAlone() async throws {
        let runner = ScriptedRunner([
            (["mcp", "gateway", "status"], envelope(Self.statusOn.replacing(#""enabled": true"#, with: #""enabled": false"#))),
            (["mcp", "gateway", "services"], try reply("swe-mcp-gateway-services")),
            (["mcp", "gateway", "share"], envelope(#"{"action": "share", "changed": ["fixture__notes"], "sync": null}"#)),
        ])
        let model = WarpGateModel()
        try await model.setShared("fixture__notes", on: true, swe: SweClient(runner: runner))
        #expect(runner.calls.first == ["mcp", "gateway", "share", "fixture__notes", "--json"])
        #expect(!runner.calls.contains { $0.starts(with: ["mcp", "sync"]) })
    }

    @Test func addingAndUpdatingReadTheListAgainAndOneWriteRunsAtATime() async throws {
        let runner = ScriptedRunner([
            (["mcp", "gateway", "status"], envelope(Self.statusOn)),
            (["mcp", "gateway", "services"], try reply("swe-mcp-gateway-services")),
            (["mcp", "gateway", "add"], try reply("swe-mcp-gateway-add")),
            (["mcp", "gateway", "update"], try reply("swe-mcp-gateway-update")),
            (["mcp", "gateway", "set"], try reply("swe-mcp-gateway-set")),
        ])
        let model = WarpGateModel()
        let swe = SweClient(runner: runner)
        let added = try await model.add("so__hn", title: "Hacker News", swe: swe)
        #expect(added.sync != nil)
        // its sync is owed until it runs
        #expect(model.owed == .syncService(service: "so__hn", title: "Hacker News"))
        #expect(runner.calls.prefix(3) == [["mcp", "gateway", "add", "so__hn", "--json"],
                                           ["mcp", "gateway", "status", "--json"],
                                           ["mcp", "gateway", "services", "--json"]])
        #expect(try await model.update("so__hn", swe: swe).changed)
        // in one-entry mode a set may owe the allow rules' sync, which the
        // owed sync of one service does not run: it waits too
        await #expect(throws: WarpGateFailure.self) {
            try await model.setExpose("pd__notion", expose: WarpGate.onDemand, swe: swe)
        }
        #expect(!runner.calls.contains { $0.starts(with: ["mcp", "gateway", "set"]) })
        #expect(!model.isWriting)

        // another add waits for that sync
        await #expect(throws: WarpGateFailure.self) { try await model.add("so__x", title: "X", swe: swe) }

        // a failed add says why, the log path included, and reads again
        runner.set(["mcp", "gateway", "add"],
                   refusal("add so__x: the build failed (npm install, exit 1). Log: ~/.warp-gate/logs/add-so__x.log"))
        let fresh = WarpGateModel()
        do {
            try await fresh.add("so__x", title: "X", swe: swe)
            Issue.record("the failed add was taken")
        } catch {
            #expect(error.localizedDescription.contains("~/.warp-gate/logs/add-so__x.log"))
        }
        #expect(runner.calls.last == ["mcp", "gateway", "services", "--json"])
        #expect(!fresh.syncOwed)
    }

    /// In one-entry mode the harness allow rules follow `expose` (G36):
    /// a set whose reply names their sync owes it, and the view opens its
    /// preview; "Update the allow rules?" runs the gateway-only sync of
    /// every server and pays it.
    @Test func aSetThatNamesASyncOwesTheAllowRules() async throws {
        let runner = ScriptedRunner([
            (["mcp", "gateway", "status"], envelope(Self.statusOn)),
            (["mcp", "gateway", "services"], try reply("swe-mcp-gateway-services")),
            (["mcp", "gateway", "set"], try reply("swe-mcp-gateway-set")),
            (["mcp", "sync"], envelope(Self.syncReport)),
        ])
        let model = WarpGateModel()
        let swe = SweClient(runner: runner)
        await model.load(swe: swe)
        #expect(model.isSingle)
        let owed = try await model.setExpose("pd__notion", expose: WarpGate.onDemand, swe: swe)
        #expect(owed == .syncRules && model.owed == .syncRules)
        #expect(model.owed?.owedNote == "A service's setting changed, so the harness allow rules are out of date.")
        #expect(!runner.calls.contains { $0.starts(with: ["mcp", "sync"]) })
        // another change waits for it, as for any owed sync
        await #expect(throws: WarpGateFailure.self) {
            try await model.apply(.share(service: "dv__linear", title: "Linear"), approved: nil, swe: swe)
        }
        let shown = try await model.preview(.syncRules, swe: swe)
        #expect(runner.calls.last == ["mcp", "sync", "swe", "--all", "--gateway-only", "--dry-run",
                                      "--no-interactive", "--json"])
        _ = try await model.apply(.syncRules, approved: shown, swe: swe)
        #expect(!model.syncOwed)
        #expect(runner.calls.last(where: { $0.starts(with: ["mcp", "sync"]) })
                == ["mcp", "sync", "swe", "--all", "--gateway-only", "--no-interactive", "--json"])
    }

    /// A reply with `sync` null owes nothing, and an unreadable reply
    /// (the setting may have changed) owes the sync all the same.
    @Test func aSetWithNoSyncOwesNothing() async throws {
        let runner = ScriptedRunner([
            (["mcp", "gateway", "status"], envelope(Self.statusOn)),
            (["mcp", "gateway", "services"], try reply("swe-mcp-gateway-services")),
            (["mcp", "gateway", "set"], envelope(#"{"service": "pd__notion", "expose": "listed", "changed": [], "sync": null}"#)),
        ])
        let model = WarpGateModel()
        let swe = SweClient(runner: runner)
        await model.load(swe: swe)
        #expect(try await model.setExpose("pd__notion", expose: WarpGate.listed, swe: swe) == nil)
        #expect(!model.syncOwed)

        runner.set(["mcp", "gateway", "set"], CommandResult(status: 0, stdout: Data("set".utf8), stderr: ""))
        await #expect(throws: (any Error).self) {
            try await model.setExpose("pd__notion", expose: WarpGate.onDemand, swe: swe)
        }
        #expect(model.owed == .syncRules)
    }

    /// A status that reads per_server may be stale: while one service's
    /// sync is owed, an expose change waits all the same, since a reply
    /// that names a sync would leave that narrowed debt standing for both.
    @Test func anOwedServiceSyncHoldsAnExposeChangeInAnyMode() async throws {
        let runner = ScriptedRunner([
            (["mcp", "gateway", "status"], envelope(Self.statusOn)),
            (["mcp", "gateway", "services"], refusal("warp-gate: not answering")),
            (["mcp", "gateway", "add"], try reply("swe-mcp-gateway-add")),
            (["mcp", "gateway", "set"], try reply("swe-mcp-gateway-set")),
        ])
        let model = WarpGateModel()
        let swe = SweClient(runner: runner)
        try await model.add("so__hn", title: "Hacker News", swe: swe)
        #expect(!model.isSingle && model.owed == .syncService(service: "so__hn", title: "Hacker News"))
        await #expect(throws: WarpGateFailure.self) {
            try await model.setExpose("pd__notion", expose: WarpGate.onDemand, swe: swe)
        }
        #expect(!runner.calls.contains { $0.starts(with: ["mcp", "gateway", "set"]) })
    }

    @Test func theAllowRulesSyncIsTheGatewaysEntriesOfEveryServer() {
        let rules = WarpGateChange.syncRules
        #expect(rules.syncsGatewayOnly && rules.service == nil && rules.assumption == nil)
        #expect(rules.needsPreview(gatewayEnabled: false))
        #expect(rules.title == "Update the allow rules?" && rules.confirm == "Sync")
        #expect(rules.explanation.hasPrefix(WarpGateChange.rulesOwed)
                && rules.explanation.hasSuffix(" " + WarpGateChange.nothingElse))
        #expect(WarpGateChange.finishSync.owedNote.hasPrefix("The last sync did not finish"))
    }

    /// An added service whose sync preview is cancelled, or stops on a key
    /// with no value yet, keeps that sync on offer: "Finish the sync" runs
    /// that one server's sync.
    @Test func anAddedServicesSyncStaysOwedUntilItRuns() async throws {
        let runner = ScriptedRunner([
            (["mcp", "gateway", "status"], envelope(Self.statusOn)),
            (["mcp", "gateway", "services"], try reply("swe-mcp-gateway-services")),
            (["mcp", "gateway", "add"], try reply("swe-mcp-gateway-add")),
            (["mcp", "sync"], refusal("so__hn: no value for MCP_HN_TOKEN (swe mcp secret set)")),
        ])
        let model = WarpGateModel()
        let swe = SweClient(runner: runner)
        try await model.add("so__hn", title: "Hacker News", swe: swe)
        let change = WarpGateChange.syncService(service: "so__hn", title: "Hacker News")
        await #expect(throws: SweError.self) { try await model.preview(change, swe: swe) }
        #expect(model.owed == change)
        // the key is saved, then the strip's "Finish the sync"
        runner.set(["mcp", "sync"], envelope(Self.syncReport))
        let shown = try await model.preview(.finishSync, swe: swe)
        _ = try await model.apply(.finishSync, approved: shown, swe: swe)
        #expect(!model.syncOwed)
        #expect(runner.calls.last(where: { $0.starts(with: ["mcp", "sync"]) })
                == ["mcp", "sync", "swe", "--all", "--only=so__hn", "--force", "--no-adopt",
                    "--no-interactive", "--json"])
    }

    /// A share whose reply cannot be read may still have flipped the hub
    /// flag: its sync is owed all the same.
    @Test func aShareWhoseReplyCannotBeReadOwesItsSync() async throws {
        let runner = ScriptedRunner([
            (["mcp", "gateway", "status"], envelope(Self.statusOn)),
            (["mcp", "gateway", "services"], try reply("swe-mcp-gateway-services")),
            (["mcp", "gateway", "share"], CommandResult(status: 0, stdout: Data("shared: pd__notion\n".utf8), stderr: "")),
            (["mcp", "sync"], envelope(Self.syncReport)),
        ])
        let model = WarpGateModel()
        let swe = SweClient(runner: runner)
        await model.load(swe: swe)
        let change = WarpGateChange.share(service: "pd__notion", title: "Notion")
        let shown = try await model.preview(change, swe: swe)
        await #expect(throws: (any Error).self) { try await model.apply(change, approved: shown, swe: swe) }
        #expect(model.owed == change)
        #expect(!runner.calls.contains { $0.starts(with: ["mcp", "sync"]) && !$0.contains("--dry-run") })
    }

    /// The sheet's other writes wait for a change running elsewhere, as
    /// the switch does: they rewrite the same hub.
    @Test func everySheetWriteWaitsForARunningChange() async throws {
        let held = ParkedRunner()
        let model = WarpGateModel()
        let swe = SweClient(runner: held)
        let first = Task { try await model.add("so__hn", title: "Hacker News", swe: swe) }
        await held.started()
        #expect(model.isWriting)
        await #expect(throws: WarpGateFailure.self) {
            try await model.setExpose("pd__notion", expose: WarpGate.onDemand, swe: swe)
        }
        await #expect(throws: WarpGateFailure.self) { try await model.setSecret("K", value: "v", swe: swe) }
        await #expect(throws: WarpGateFailure.self) {
            _ = try await model.remove("notes", from: ["swe"], swe: swe)
        }
        await #expect(throws: WarpGateFailure.self) { _ = try await model.tools("pd__notion", refresh: true, swe: swe) }
        #expect(held.calls == [["mcp", "gateway", "add", "so__hn", "--json"]])
        held.release()
        _ = try? await first.value
        #expect(!model.isWriting)
    }

    /// `--only` and `--assume-*` are comma separated: a name with a comma
    /// cannot be named alone, so no change to it is previewed or made.
    @Test func aNameWithACommaIsNeverSyncedOnItsOwn() async throws {
        let runner = ScriptedRunner([])
        let model = WarpGateModel()
        let swe = SweClient(runner: runner)
        for change in [WarpGateChange.share(service: "a,b", title: "a,b"),
                       .unshare(service: "a,b", title: "a,b"), .syncService(service: "a,b", title: "a,b")] {
            await #expect(throws: WarpGateFailure.self) { try await model.preview(change, swe: swe) }
            await #expect(throws: WarpGateFailure.self) { try await model.apply(change, approved: nil, swe: swe) }
        }
        #expect(runner.calls.isEmpty)
    }

    /// Only `id` is required of an add's document: a success reads as one.
    @Test func anAddResultWithOnlyItsIdDecodes() throws {
        let result = try JSONDecoder().decode(WarpGateAddResult.self, from: Data(#"{"id": "so__hn", "sync": "s"}"#.utf8))
        #expect(result.id == "so__hn" && result.on && result.keys.isEmpty && result.dir == nil && result.sync == "s")
    }

    // MARK: Add custom service

    @Test func theCustomFormSaysWhatIsWrongFieldByField() {
        let taken: Set<String> = ["pd__notion"]
        let empty = WarpGateCustomService().problems(existing: taken)
        #expect(empty.name == "Give it a name.")
        #expect(empty.command == "Give the command that starts it.")
        #expect(empty.keys == nil)
        #expect(!empty.isEmpty)

        func name(_ value: String) -> String? {
            WarpGateCustomService(name: value, commandLine: "node s.js").problems(existing: taken).name
        }
        #expect(name("warp-gate") == "warp-gate is the name of the gateway's own entry.")
        #expect(name("my notes") == "Use letters, digits and _ . @ - with no spaces, starting with a letter or digit.")
        #expect(name("-x") != nil)
        #expect(name("pd__notion") == "A server named pd__notion already exists.")
        #expect(name("  notes  ") == nil)
        #expect(name("my.notes@2") == nil)

        // a command of an empty word is no command
        #expect(WarpGateCustomService(name: "a", commandLine: "\"\"").problems(existing: []).command
                == "Give the command that starts it.")
        #expect(WarpGateCustomService(name: "a", commandLine: "\"\" x").spec == nil)

        let quote = WarpGateCustomService(name: "a", commandLine: "node \"s.js").problems(existing: [])
        #expect(quote.command == "Unclosed quote.")
        let keys = WarpGateCustomService(name: "a", commandLine: "node s.js", keys: "GOOD_KEY, 9bad, bad-key")
        #expect(keys.problems(existing: []).keys
                == "Not a key name: 9bad, bad-key. Use letters, digits and underscores.")
        #expect(WarpGateCustomService(name: "a", commandLine: "node s.js", keys: "A B,A")
            .problems(existing: []).isEmpty)
    }

    /// The hub entry swe is asked to write: the command, and one
    /// `${NAME}` reference per key, so no value passes through the app.
    @Test func theFormBecomesAnAddWithKeyReferencesOnly() throws {
        let form = WarpGateCustomService(name: " notes ", commandLine: "npx -y \"@me/notes server\" --flag",
                                         keys: "NOTES_TOKEN, NOTES_WORKSPACE NOTES_TOKEN")
        #expect(form.keyNames == ["NOTES_TOKEN", "NOTES_WORKSPACE"])
        let spec = try #require(form.spec)
        #expect(spec.name == "notes")
        #expect(spec.flags == ["--env=NOTES_TOKEN=${NOTES_TOKEN}", "--env=NOTES_WORKSPACE=${NOTES_WORKSPACE}"])
        #expect(spec.tail.first == "--")
        #expect(spec.tail.dropFirst().first == "npx")
        #expect(WarpGateCustomService(name: "x").spec == nil)
    }

    @Test func addingACustomServiceWritesTheHubAndSharesItUnlessItKeepsState() async throws {
        let runner = ScriptedRunner([
            (["mcp", "add"], envelope(#"{"name": "notes", "hub": "added", "targets": []}"#)),
            (["mcp", "gateway", "share"], envelope(#"{"action": "share", "changed": ["notes"], "sync": null}"#)),
            (["mcp", "gateway", "status"], envelope(Self.statusOn)),
            (["mcp", "gateway", "services"], try reply("swe-mcp-gateway-services")),
        ])
        let model = WarpGateModel()
        let swe = SweClient(runner: runner)
        try await model.addCustom(WarpGateCustomService(name: "notes", commandLine: "node /srv/notes.js",
                                                        keys: "NOTES_TOKEN"), swe: swe)
        let add = try #require(runner.calls.first)
        #expect(add.prefix(3) == ["mcp", "add", "notes"])
        #expect(add.contains("--env=NOTES_TOKEN=${NOTES_TOKEN}"))
        #expect(!add.contains { $0.hasPrefix("--to=") })
        #expect(runner.calls.contains(["mcp", "gateway", "share", "notes", "--json"]))
        // no harness has it yet: its sync is owed, and the next add waits
        #expect(model.owed == .syncService(service: "notes", title: "notes"))
        await #expect(throws: WarpGateFailure.self) {
            try await model.addCustom(WarpGateCustomService(name: "other", commandLine: "node o.js"), swe: swe)
        }

        // one that keeps state is not shared, and its sync is owed too
        let stateful = WarpGateModel()
        let before = runner.calls.count
        try await stateful.addCustom(WarpGateCustomService(name: "browser", commandLine: "npx playwright-mcp",
                                                           stateful: true), swe: swe)
        #expect(!runner.calls.dropFirst(before).contains { $0.starts(with: ["mcp", "gateway", "share"]) })
        #expect(stateful.owed == .syncService(service: "browser", title: "browser"))

        // added but not shared: says so, and the hub keeps it
        runner.set(["mcp", "gateway", "share"], refusal("looks like it keeps state per session"))
        await #expect(throws: WarpGateFailure.self) {
            try await WarpGateModel().addCustom(WarpGateCustomService(name: "repl", commandLine: "node repl.js"),
                                                swe: swe)
        }
    }
}
