import AppKit
import SwiftUI
import SWECore
import Testing
@testable import SWEApp

/// Values the Warp-Gate layout tests draw: a gateway with services on,
/// off, in the catalogue and kept per harness, with the labels the real
/// catalogue uses.
enum WarpGateSample {
    static let status = WarpGateStatus(enabled: true, port: 8478, mode: WarpGate.single,
                                       binary: "/usr/local/bin/warp-gate", reachable: true)

    static func status(enabled: Bool = true, mode: String = WarpGate.single, binary: String? = "/usr/local/bin/warp-gate",
                       reachable: Bool = true) -> WarpGateStatus {
        WarpGateStatus(enabled: enabled, port: 8478, mode: mode, binary: binary, reachable: reachable)
    }

    static let notion = WarpGateService(
        id: "pd__notion", title: "Notion", description: "Pages, databases and comments in a Notion workspace.",
        category: "productivity", source: "builtin", state: "running", tools: 24, indexedAt: "2026-12-05T10:00:00",
        keys: [.init(name: "MCP_NOTION_TOKEN", saved: true)], calls: 312, callErrors: 2,
        lastCall: "2026-12-05T17:41:09", dir: "/Users/me/.swe/mcp/servers/mcp-notion")
    static let linear = WarpGateService(
        id: "dv__linear", title: "Linear", description: "Issues, projects and comments in a Linear workspace.",
        category: "dev", source: "builtin", state: "error", error: "no value for MCP_LINEAR_API_KEY",
        keys: [.init(name: "MCP_LINEAR_API_KEY", saved: false)])
    static let github = WarpGateService(
        id: "dv__github", title: "GitHub", description: "Repositories, issues and pull requests.",
        category: "dev", source: "builtin", state: "idle", tools: 8, expose: WarpGate.listed)
    static let hackerNews = WarpGateService(
        id: "so__hn", title: "Hacker News", description: "Front page, comments and search.",
        category: "social", source: "builtin", state: "running", tools: 6)
    static let notes = WarpGateService(id: "fixture__notes", category: "research", on: false, state: "off")
    static let playwright = WarpGateService(id: "dv__playwright", on: false, gateable: false,
                                            whyNot: "stateful", state: "off")
    static let figma = WarpGateService(id: "ds__figma", on: false, gateable: false, whyNot: "oauth", state: "off")
    /// Hosted services warp-gate signs in to (G37): one signed in, one not.
    static let wispr = WarpGateService(
        id: "pd__wispr", title: "Wispr Flow", description: "Dictation history and custom words in Wispr Flow.",
        category: "productivity", source: "builtin", state: "running", tools: 4, reads: "allow", writes: "ask",
        signedIn: true, signedInAt: 1765584000, kind: "hosted", auth: "oauth", developer: "Wispr",
        homepage: "https://wisprflow.ai", host: "api.wisprflow.ai")
    static let asana = WarpGateService(
        id: "pd__asana", title: "Asana", description: "Tasks, projects and comments in an Asana workspace.",
        category: "productivity", source: "builtin", state: "error", error: "not signed in: run warp-gate login pd__asana",
        signedIn: false, kind: "hosted", auth: "oauth", developer: "Asana", homepage: "https://asana.com",
        host: "mcp.asana.com")

    /// Playwright once warp-gate runs it per session (its G23): behind the
    /// gate, one copy for each session.
    static let perSession = WarpGateService(
        id: "dv__playwright", title: "Playwright", description: "Drive a browser: pages, clicks and screenshots.",
        category: "dev", source: "builtin", state: "running", tools: 22, expose: WarpGate.listed,
        kind: "built", runs: "per_session")

    /// Fourteen small local services, so a section has to fold.
    static let many = (1...14).map {
        WarpGateService(id: "fixture__svc\($0)", title: "Service \($0)", category: "dev", source: "builtin",
                        state: $0 % 3 == 0 ? "idle" : "running", tools: 3 + $0)
    }

    /// Eleven servers that cannot go behind the gate: some with a title,
    /// some with only an id.
    static let ownCopies = (1...11).map {
        WarpGateService(id: "fixture__own\($0)", title: $0 % 2 == 0 ? "Own copy \($0)" : nil, on: false,
                        gateable: false, whyNot: $0 % 3 == 0 ? "oauth" : "stateful", state: "off")
    }

    static let catalogue = [
        WarpGateCatalogueEntry(id: "dv__supabase", title: "Supabase", category: "dev"),
        WarpGateCatalogueEntry(id: "pd__gcalendar", title: "Google Calendar", category: "productivity",
                               addable: true, whyNot: nil),
        WarpGateCatalogueEntry(id: "rf__youtube", title: "YouTube", category: "research", addable: true, whyNot: nil),
        WarpGateCatalogueEntry(id: "so__reddit", title: "Reddit", category: "social"),
        WarpGateCatalogueEntry(id: "so__x", title: "X", category: "social"),
        WarpGateCatalogueEntry(id: "pd__granola", title: "Granola", category: "productivity", addable: true,
                               whyNot: nil, kind: "hosted", auth: "oauth", developer: "Granola"),
        WarpGateCatalogueEntry(id: "sr__context7", title: "Context7", category: "dev", addable: true, whyNot: nil,
                               kind: "hosted", auth: "none", developer: "Upstash"),
    ]

    /// Every harness that can hold the entry goes through the gate.
    static let allConnected = [
        WarpGateConnection(harness: "claude", connected: true),
        WarpGateConnection(harness: "claude-desktop", supported: false, whyNot: "local servers only"),
        WarpGateConnection(harness: "codex", connected: true),
        WarpGateConnection(harness: "cursor", connected: true),
        WarpGateConnection(harness: "opencode", connected: true),
        WarpGateConnection(harness: "gemini", connected: true),
        WarpGateConnection(harness: "copilot", connected: true),
        WarpGateConnection(harness: "devin", connected: true),
        WarpGateConnection(harness: "droid", connected: true),
    ]

    static func connected(single: Bool = true) -> [WarpGateConnection] {
        [WarpGateConnection(harness: "claude", connected: single),
         WarpGateConnection(harness: "claude-desktop", supported: false, whyNot: "local servers only"),
         WarpGateConnection(harness: "codex", connected: single),
         WarpGateConnection(harness: "cursor", off: true),
         WarpGateConnection(harness: "opencode")]
    }

    static func services(on: [WarpGateService] = [notion, linear, github, hackerNews, wispr, asana],
                         mode: String = WarpGate.single, reachable: Bool = true,
                         off: [WarpGateService]? = nil, connected rows: [WarpGateConnection]? = nil) -> WarpGateServices {
        WarpGateServices(endpoint: WarpGate.endpoint(port: 8478), mode: mode, reachable: reachable,
                         services: on + (off ?? [notes, playwright, figma]), catalogue: catalogue,
                         connected: rows ?? connected(single: mode == WarpGate.single))
    }

    /// A gateway-only dry run like the owner's machine: five harnesses,
    /// eight shared services, Claude Desktop local only, and harnesses
    /// behind on hub servers the full sync would also add.
    static let shared = ["sr__context7", "sr__exa", "sr__firecrawl", "sr__github", "sr__linear", "sr__memory",
                         "sr__notion", "sr__slack"]
    static let catchUp = McpSyncReport.CatchUp(targets: [
        .init(name: "claude", added: ["dv__sentry", "dv__vercel", "node_repl"]),
        .init(name: "claude-desktop", added: ["dv__sentry", "dv__vercel", "node_repl"] + shared),
        .init(name: "cursor", added: ["dv__playwright", "dv__sentry", "dv__vercel", "node_repl"]),
        .init(name: "opencode", added: ["dv__playwright", "dv__sentry", "dv__vercel", "node_repl"]),
        .init(name: "codex", added: ["dv__playwright", "dv__sentry", "dv__vercel"], updated: ["node_repl"]),
    ])

    static func turnOn(catchUp: McpSyncReport.CatchUp? = catchUp) -> McpSyncReport {
        McpSyncReport(source: "swe", dryRun: true, selected: shared, targets: [
            .init(name: "claude", gatewayEntry: "added", gatewayServices: shared, gatewayRemoved: Array(shared.prefix(5))),
            .init(name: "claude-desktop", gatewayEntry: "unsupported", localOnly: true),
            .init(name: "cursor", gatewayEntry: "added", gatewayServices: shared, gatewayRemoved: Array(shared.prefix(3))),
            .init(name: "opencode", gatewayEntry: "added", gatewayServices: shared),
            .init(name: "codex", gatewayEntry: "added", gatewayServices: shared, gatewayRemoved: Array(shared.prefix(4))),
        ], gatewayOnly: true, gatewayServices: shared, catchUp: catchUp)
    }

    static let turnOff = McpSyncReport(source: "swe", dryRun: true, selected: shared, targets: [
        .init(name: "claude", added: shared, gatewayEntry: "removed"),
        .init(name: "claude-desktop", localOnly: true),
        .init(name: "cursor", added: shared, gatewayEntry: "removed"),
        .init(name: "opencode", added: shared, gatewayEntry: "removed"),
        .init(name: "codex", added: shared, gatewayEntry: "removed"),
    ], gatewayOnly: true, gatewayServices: shared, catchUp: catchUp)

    /// The strip's switch turned off, gateway entries alone, as the
    /// owner's machine previews it: per-server URLs become copies.
    static let uninstall = McpSyncReport(source: "swe", dryRun: true, selected: shared, targets: [
        .init(name: "claude", updated: Array(shared.prefix(5))),
        .init(name: "claude-desktop", localOnly: true),
        .init(name: "cursor", updated: Array(shared.prefix(3))),
        .init(name: "opencode"),
        .init(name: "codex", updated: Array(shared.prefix(4))),
    ], gatewayOnly: true, catchUp: catchUp)

    /// GitHub's switch turned off: two harnesses swap its URL for a copy,
    /// three never had it.
    static let unshareGithub = McpSyncReport(source: "swe", dryRun: true, selected: ["sr__github"], targets: [
        .init(name: "claude", updated: ["sr__github"]),
        .init(name: "claude-desktop", localOnly: true),
        .init(name: "cursor"),
        .init(name: "opencode"),
        .init(name: "codex", updated: ["sr__github"]),
    ], gatewayOnly: true, catchUp: McpSyncReport.CatchUp(targets: [
        .init(name: "claude-desktop", added: ["sr__github"]),
        .init(name: "cursor", added: ["sr__github"]),
        .init(name: "opencode", added: ["sr__github"]),
    ]))

    static let preview = McpSyncReport(source: "swe", dryRun: true, selected: [], targets: [
        .init(name: "claude", gatewayEntry: "added", gatewayServices: ["dv__github", "dv__linear", "pd__notion"],
              gatewayRemoved: ["dv__github", "dv__linear", "pd__notion"]),
        .init(name: "claude-desktop", gatewayEntry: "unsupported"),
        .init(name: "codex", gatewayEntry: "added", gatewayRemoved: ["dv__github", "pd__notion"]),
        .init(name: "cursor", gatewayEntry: "off"),
        .init(name: "opencode", skipped: ["dv__linear"], gatewayEntry: "added", gatewayRemoved: ["pd__notion"]),
    ])
}

/// A view laid out offscreen the way the window shows it, and, with a
/// snapshot folder set, written there as a PNG for a person to look at.
@MainActor
enum OffscreenRender {
    struct Result {
        /// The size the content asks for at the offered width.
        var fitting: CGSize
    }

    /// Renders `content` at `size` under `appearance` and returns what it
    /// measured. `name` is the snapshot's file name, without `.png`.
    @discardableResult
    static func run(_ name: String, size: CGSize, dark: Bool = false, snapshots: String?,
                    @ViewBuilder content: () -> some View) async throws -> Result {
        _ = NSApplication.shared
        let appearance = NSAppearance(named: dark ? .darkAqua : .aqua)
        let root = content()
            .frame(width: size.width, height: size.height, alignment: .top)
            .background(Theme.panel)
        let host = NSHostingView(rootView: root)
        host.appearance = appearance
        let offscreen = OffscreenWindow(size: size, styleMask: [.borderless])
        offscreen.appearance = appearance
        offscreen.contentView = host
        offscreen.orderBack(nil)
        defer { offscreen.orderOut(nil) }
        host.layoutSubtreeIfNeeded()
        // `Page` adds its content on the next main-queue turn.
        for _ in 0..<3 {
            await Task.yield()
            try await Task.sleep(for: .milliseconds(20))
            host.layoutSubtreeIfNeeded()
        }
        host.display()
        if let snapshots {
            let rep = try #require(host.bitmapImageRepForCachingDisplay(in: host.bounds))
            host.cacheDisplay(in: host.bounds, to: rep)
            let png = try #require(rep.representation(using: .png, properties: [:]))
            let folder = URL(fileURLWithPath: snapshots)
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
            try png.write(to: folder.appending(path: "\(name).png"))
        }
        return Result(fitting: host.fittingSize)
    }
}

/// The Warp-Gate view laid out offscreen in every state the spec lists,
/// at a large window and at the 900pt minimum. With
/// `SWE_WARP_GATE_SNAPSHOT_DIR` set, each state is also written there as a
/// PNG; without it only the states an assertion reads are rendered.
@Suite @MainActor struct WarpGateViewLayoutTests {
    static let sizes = [("1328", CGSize(width: 1328, height: 900)), ("900", CGSize(width: 900, height: 900))]

    static var snapshots: String? {
        ProcessInfo.processInfo.environment["SWE_WARP_GATE_SNAPSHOT_DIR"]
    }

    struct BoardState {
        var name: String
        var phase: WarpGatePhase
        var status: WarpGateStatus?
        var services: WarpGateServices?
        var loading = false
        var servicesError: String? = nil
        var query = ""
        var category: WarpGateCategory? = nil
        var owed: WarpGateChange? = nil
        var signIn: WarpGateSignInFilter = .any
        var addErrors: [String: String] = [:]
        var adding: Set<String> = []
        var unfolded: Set<WarpGateSide> = []
        var ownCopiesUnfolded = false
        /// The harness whose connect or disconnect runs.
        var connecting: String? = nil
        /// Hub entries that are URLs, by name.
        var hubRemote: [String: Bool] = [:]
    }

    static let states: [BoardState] = [
        BoardState(name: "services-on", phase: .on, status: WarpGateSample.status, services: WarpGateSample.services()),
        BoardState(name: "not-installed", phase: .notInstalled,
                   status: WarpGateSample.status(enabled: false, binary: nil, reachable: false), services: nil),
        BoardState(name: "installed-off", phase: .off,
                   status: WarpGateSample.status(enabled: false, reachable: false),
                   services: WarpGateSample.services(reachable: false)),
        BoardState(name: "not-answering", phase: .notAnswering(port: 8478),
                   status: WarpGateSample.status(reachable: false),
                   services: WarpGateSample.services(reachable: false)),
        BoardState(name: "loading", phase: .loading, status: nil, services: nil, loading: true),
        BoardState(name: "no-services-on", phase: .on, status: WarpGateSample.status,
                   services: WarpGateSample.services(on: [])),
        BoardState(name: "no-match", phase: .on, status: WarpGateSample.status,
                   services: WarpGateSample.services(), query: "zzz"),
        BoardState(name: "services-unreadable", phase: .on, status: WarpGateSample.status,
                   services: WarpGateSample.services(),
                   servicesError: "the warp-gate on PATH has no `services` command: update warp-gate"),
        BoardState(name: "allow-rules-owed", phase: .on, status: WarpGateSample.status,
                   services: WarpGateSample.services(), owed: .syncRules),
        BoardState(name: "sync-owed", phase: .on, status: WarpGateSample.status,
                   services: WarpGateSample.services(), owed: .share(service: "pd__notion", title: "Notion")),
        BoardState(name: "all-through-the-gate", phase: .on, status: WarpGateSample.status,
                   services: WarpGateSample.services(on: [WarpGateSample.notion, WarpGateSample.perSession,
                                                          WarpGateSample.wispr, WarpGateSample.asana],
                                                     off: [WarpGateSample.notes, WarpGateSample.figma],
                                                     connected: WarpGateSample.allConnected)),
        // The status read said per_server, the services read, newer, says single.
        BoardState(name: "modes-differ-between-reads", phase: .on,
                   status: WarpGateSample.status(mode: WarpGate.perServer), services: WarpGateSample.services()),
        // A refresh whose services read failed keeps the last rows: the buttons only show them.
        BoardState(name: "services-unreadable-keeps-buttons", phase: .on,
                   status: WarpGateSample.status(mode: WarpGate.perServer), services: WarpGateSample.services(),
                   servicesError: "the warp-gate on PATH has no `services` command: update warp-gate"),
        BoardState(name: "per-server-mode", phase: .on, status: WarpGateSample.status(mode: WarpGate.perServer),
                   services: WarpGateSample.services(mode: WarpGate.perServer)),
        BoardState(name: "own-copies-folded", phase: .on, status: WarpGateSample.status,
                   services: WarpGateSample.services(off: WarpGateSample.ownCopies)),
        BoardState(name: "own-copies-unfolded", phase: .on, status: WarpGateSample.status,
                   services: WarpGateSample.services(off: WarpGateSample.ownCopies), ownCopiesUnfolded: true),
        BoardState(name: "harness-connecting", phase: .on, status: WarpGateSample.status,
                   services: WarpGateSample.services(), connecting: "codex"),
        BoardState(name: "install-running", phase: .on, status: WarpGateSample.status,
                   services: WarpGateSample.services(), adding: ["dv__supabase"]),
        BoardState(name: "install-failed", phase: .on, status: WarpGateSample.status,
                   services: WarpGateSample.services(),
                   addErrors: ["dv__supabase": "warp-gate add dv__supabase failed at the build step. Log: ~/.warp-gate/logs/dv__supabase.log"]),
        BoardState(name: "sections-folded", phase: .on, status: WarpGateSample.status,
                   services: WarpGateSample.services(on: WarpGateSample.many)),
        BoardState(name: "sections-unfolded", phase: .on, status: WarpGateSample.status,
                   services: WarpGateSample.services(on: WarpGateSample.many), unfolded: [.local]),
        BoardState(name: "hub-urls-are-remote", phase: .on, status: WarpGateSample.status,
                   services: WarpGateSample.services(), hubRemote: ["pd__notion": true, "dv__github": true]),
    ] + WarpGateSignInFilter.allCases.map {
        BoardState(name: "sign-in-filter-\($0.rawValue)", phase: .on, status: WarpGateSample.status,
                   services: WarpGateSample.services(), signIn: $0)
    }

    /// The page the way `McpServersPage` builds it around the view.
    private func page(_ state: BoardState, window: CGSize) -> some View {
        let panel = CGSize(width: window.width - CGFloat(SidebarWidth.standard), height: window.height)
        return Page(title: "MCP servers",
                    subtitle: "One endpoint for every harness: the services behind it, and which harnesses are connected.") {
            Tabs(options: McpPageView.allCases.map { ($0, $0.title) },
                 selection: .constant(McpPageView.warpGate), style: .segmented, onPanel: true)
            Button("Refresh", systemImage: "arrow.clockwise") {}.iconButton()
        } content: {
            WarpGateBoardView(phase: state.phase, status: state.status, services: state.services,
                              loading: state.loading, servicesError: state.servicesError,
                              applying: !state.adding.isEmpty || state.connecting != nil, connecting: state.connecting,
                              syncOwed: state.owed != nil,
                              owedNote: state.owed?.owedNote, adding: state.adding,
                              addErrors: state.addErrors, hubRemote: state.hubRemote,
                              query: .constant(state.query), category: .constant(state.category),
                              signIn: .constant(state.signIn), unfolded: state.unfolded, ownCopiesUnfolded: state.ownCopiesUnfolded,
                              actions: .init(open: { _ in }, add: { _ in }, signIn: { _ in },
                                             setServiceOn: { _, _ in }, setConnected: { _, _ in }))
        }
        .frame(width: panel.width, height: panel.height)
    }

    private func render(_ state: BoardState, _ sizeName: String, _ window: CGSize,
                        dark: Bool = false) async throws -> OffscreenRender.Result {
        let panel = CGSize(width: window.width - CGFloat(SidebarWidth.standard), height: window.height)
        return try await OffscreenRender.run("\(state.name)-\(sizeName)\(dark ? "-dark" : "")", size: panel,
                                             dark: dark, snapshots: Self.snapshots) {
            page(state, window: window)
        }
    }

    /// Nothing in any state asks for more width than the page has, at the
    /// widest window and at the narrowest.
    @Test func everyStateFitsThePageAtBothWidths() async throws {
        let states = Self.snapshots == nil
            ? Self.states.filter { ["services-on", "not-installed", "not-answering", "allow-rules-owed",
                                    "sign-in-filter-browser", "all-through-the-gate", "per-server-mode",
                                    "install-failed", "install-running", "own-copies-folded", "harness-connecting", "sections-folded", "sections-unfolded"].contains($0.name) }
            : Self.states
        for state in states {
            for (name, window) in Self.sizes {
                let panel = window.width - CGFloat(SidebarWidth.standard)
                let result = try await render(state, name, window)
                #expect(result.fitting.width <= panel + 1, "\(state.name) at \(name): \(result.fitting)")
            }
        }
        if Self.snapshots != nil {
            _ = try await render(Self.states[0], "1328", Self.sizes[0].1, dark: true)
            _ = try await render(Self.states[3], "1328", Self.sizes[0].1, dark: true)
            for state in Self.states where state.name.hasPrefix("sign-in-filter") {
                _ = try await render(state, "1328", Self.sizes[0].1, dark: true)
            }
        }
    }

    /// The sheets hold their fixed width whatever the rows say.
    @Test func theSheetsKeepTheirWidth() async throws {
        let size = CGSize(width: Theme.sheetWidth, height: 560)
        let single = WarpGateSample.services()
        let perServer = WarpGateSample.services(mode: WarpGate.perServer)
        let sheets: [(String, AnyView)] = [
            ("connect-sheet-single", AnyView(WarpGateConnectBody(
                endpoint: single.endpoint, enabled: true, mode: single.mode,
                busy: nil, failure: nil, useSingleEntry: {}, done: {}))),
            ("connect-sheet-per-server", AnyView(WarpGateConnectBody(
                endpoint: perServer.endpoint, enabled: true, mode: perServer.mode,
                busy: nil, failure: nil, useSingleEntry: {}, done: {}))),
            ("connect-sheet-gateway-off", AnyView(WarpGateConnectBody(
                endpoint: perServer.endpoint, enabled: false, mode: perServer.mode,
                busy: nil, failure: nil, useSingleEntry: {}, done: {}))),
            ("connect-sheet-gateway-off-single", AnyView(WarpGateConnectBody(
                endpoint: single.endpoint, enabled: false, mode: single.mode,
                busy: nil, failure: nil, useSingleEntry: {}, done: {}))),
            ("connect-sheet-failed", AnyView(WarpGateConnectBody(
                endpoint: single.endpoint, enabled: true, mode: single.mode,
                busy: "opencode", failure: "The mode could not be set: warp-gate is not answering",
                useSingleEntry: {}, done: {}))),
            ("change-sheet-preview", AnyView(WarpGateChangeBody(
                change: .useSingleEntry, lines: WarpGateSyncLine.lines(WarpGateSample.preview),
                previewError: nil, running: false, failure: nil, cancel: {}, confirm: {}))),
            ("change-sheet-reading", AnyView(WarpGateChangeBody(
                change: .turnOn, lines: nil, previewError: nil, running: false, failure: nil,
                cancel: {}, confirm: {}))),
            ("change-sheet-turn-off", AnyView(WarpGateChangeBody(
                change: .turnOff, lines: [], previewError: nil, running: false,
                failure: "Not syncing: no value for MCP_LINEAR_API_KEY (used by dv__linear).",
                cancel: {}, confirm: {}))),
            ("change-sheet-turn-off-catch-up", changeBody(.turnOff, WarpGateSample.uninstall)),
            ("change-sheet-turn-off-ticked", changeBody(.turnOff, WarpGateSample.uninstall, ticked: true)),
            ("change-sheet-service-off-catch-up", changeBody(.unshare(service: "sr__github", title: "GitHub"),
                                                             WarpGateSample.unshareGithub)),
            ("change-sheet-allow-rules", AnyView(WarpGateChangeBody(
                change: .syncRules, lines: WarpGateSyncLine.lines(WarpGateSample.preview),
                previewError: nil, running: false, failure: nil, cancel: {}, confirm: {}))),
        ]
        let checked = Set(["connect-sheet-single", "connect-sheet-per-server", "connect-sheet-gateway-off",
                           "change-sheet-turn-off-catch-up", "change-sheet-allow-rules"])
        for (name, sheet) in Self.snapshots == nil ? sheets.filter({ checked.contains($0.0) }) : sheets {
            let result = try await OffscreenRender.run(name, size: size, snapshots: Self.snapshots) {
                sheet.background(Theme.dialog)
            }
            #expect(abs(result.fitting.width - Theme.sheetWidth) <= 1, "\(name): \(result.fitting)")
            #expect(result.fitting.height <= size.height, "\(name): \(result.fitting)")
        }
    }

    /// A change sheet as `WarpGateChangeSheet` draws it from a preview:
    /// the gateway-only rows, then the box "Also out of sync".
    private func changeBody(_ change: WarpGateChange, _ report: McpSyncReport, ticked: Bool = false) -> AnyView {
        AnyView(WarpGateChangeBody(change: change, lines: WarpGateSyncLine.lines(report), previewError: nil,
                                   running: false, failure: nil,
                                   catchUpSection: report.catchUp.flatMap { WarpGateModePlan.catchUp($0) },
                                   catchUp: .constant(ticked), cancel: {}, confirm: {}))
    }

    /// The dialog for turning one entry per harness on or off, in every
    /// state the spec lists, light and dark, at the sheet's width.
    @Test func theModeDialogKeepsItsWidth() async throws {
        func body(_ direction: WarpGateModePlan.Direction, _ report: McpSyncReport?, ticked: Bool = false,
                  previewError: String? = nil, running: Bool = false) -> AnyView {
            AnyView(WarpGateModeBody(plan: WarpGateModePlan(direction: direction, report: report),
                                     loaded: report != nil, previewError: previewError, running: running,
                                     failure: nil, catchUp: .constant(ticked), cancel: {}, confirm: {}))
        }
        let stopped = McpSyncReport.CatchUp(error: "Not syncing: no value for MCP_LINEAR_API_KEY (used by sr__linear).")
        let sheets: [(String, AnyView)] = [
            ("mode-on-catch-up", body(.on, WarpGateSample.turnOn())),
            ("mode-on-ticked", body(.on, WarpGateSample.turnOn(), ticked: true)),
            ("mode-off", body(.off, WarpGateSample.turnOff)),
            ("mode-catch-up-error", body(.on, WarpGateSample.turnOn(catchUp: stopped))),
            ("mode-in-sync", body(.on, WarpGateSample.turnOn(catchUp: .init()))),
            ("mode-loading", body(.on, nil)),
        ]
        let size = CGSize(width: Theme.sheetWidth, height: 760)
        for (name, sheet) in Self.snapshots == nil ? [sheets[0], sheets[5]] : sheets {
            for dark in Self.snapshots == nil ? [false] : [false, true] {
                let result = try await OffscreenRender.run(name + (dark ? "-dark" : ""), size: size, dark: dark,
                                                           snapshots: Self.snapshots) {
                    sheet.background(Theme.dialog)
                }
                #expect(abs(result.fitting.width - Theme.sheetWidth) <= 1, "\(name): \(result.fitting)")
                #expect(result.fitting.height <= size.height, "\(name): \(result.fitting)")
            }
        }
    }

    /// The service sheet and the add custom service sheet, in the states
    /// the spec lists, hold their width; every state is a snapshot.
    @Test func theServiceAndAddSheetsKeepTheirWidth() async throws {
        let tools = WarpGateTools(service: "pd__notion", indexedAt: "2026-12-05T10:00:00", tools: [
            .init(name: "API-get-self", description: "The bot user this token belongs to", readOnly: true),
            .init(name: "API-post-search", description: "Search pages and databases by title", readOnly: true),
            .init(name: "API-patch-page", description: "Update a page's properties: title, icon, cover and any property the database defines.", readOnly: false),
            .init(name: "API-post-page", description: "Create a page under a parent page or database", readOnly: false),
        ])
        func service(_ s: WarpGateService, tools: WarpGateTools?, open: Set<String> = [], setting: String? = nil,
                     note: String = "Shows which harness files change before it does anything.",
                     run: WarpGateSignInRun? = nil, kinds: Set<WarpGateToolKind> = [],
                     query: String = "") -> AnyView {
            AnyView(WarpGateServiceBody(service: s, switchNote: note,
                                        account: .of(signedIn: s.signedIn, signedInAt: s.signedInAt, run: run),
                                        tools: tools, toolsLoading: false, toolQuery: .constant(query),
                                        openTools: .constant(open), openKinds: .constant(kinds),
                                        settingKey: .constant(setting), keyDraft: .constant(""),
                                        busy: nil, message: nil, failure: nil, actions: .init()))
        }
        let linearTools = WarpGateTools(service: "dv__linear", tools: nil, error: "no value for MCP_LINEAR_API_KEY")
        let invalid = WarpGateCustomService(name: "my notes", commandLine: "node \"notes.js", keys: "TOKEN, 9bad")
        let sheets: [(String, AnyView)] = [
            ("service-key-saved", service(WarpGateSample.notion, tools: tools)),
            ("service-key-missing", service(WarpGateSample.linear, tools: linearTools,
                                            setting: "MCP_LINEAR_API_KEY")),
            ("service-error", service(WarpGateSample.linear, tools: linearTools)),
            ("service-tool-open", service(WarpGateSample.notion, tools: tools, open: ["API-patch-page"], kinds: [.writes])),
            ("service-off-stateful", service(WarpGateSample.playwright, tools: WarpGateTools(service: "dv__playwright", tools: nil))),
            ("service-signed-in", service(WarpGateSample.wispr, tools: tools)),
            ("service-not-signed-in", service(WarpGateSample.asana, tools: WarpGateTools(service: "pd__asana", tools: nil))),
            ("service-signing-in", service(WarpGateSample.asana, tools: nil, run: WarpGateRunSample.waiting)),
            ("service-sign-in-failed", service(WarpGateSample.asana, tools: nil, run: WarpGateRunSample.failed)),
            ("service-sign-in-stopped", service(WarpGateSample.asana, tools: nil, run: WarpGateRunSample.stopped)),
            ("service-tools-open", service(WarpGateSample.wispr, tools: tools, kinds: [.reads, .writes])),
            ("service-tools-search", service(WarpGateSample.wispr, tools: tools, query: "page")),
            ("service-sign-in-again-failed", service(WarpGateSample.wispr, tools: tools, run: WarpGateRunSample.failed)),
            ("add-sheet-empty", AnyView(WarpGateAddCustomBody(
                form: .constant(WarpGateCustomService()), problems: WarpGateCustomService().problems(existing: []),
                tried: false, working: false, failure: nil, cancel: {}, add: {}))),
            ("add-sheet-invalid", AnyView(WarpGateAddCustomBody(
                form: .constant(invalid), problems: invalid.problems(existing: []),
                tried: true, working: false, failure: nil, cancel: {}, add: {}))),
        ]
        let checked = ["service-key-saved", "add-sheet-invalid", "service-signing-in", "service-tools-open"]
        for (name, sheet) in Self.snapshots == nil ? sheets.filter({ checked.contains($0.0) }) : sheets {
            for dark in Self.snapshots == nil ? [false] : [false, true] {
                let result = try await OffscreenRender.run(name + (dark ? "-dark" : ""),
                                                           size: CGSize(width: 600, height: 1400), dark: dark,
                                                           snapshots: Self.snapshots) {
                    sheet.background(Theme.dialog)
                }
                #expect(result.fitting.width <= 600 + 1, "\(name): \(result.fitting)")
            }
        }
    }

    /// The page opens on the last view used, and on Per harness the
    /// first time or for a stored value this build does not know.
    @Test func thePageOpensOnTheLastViewUsed() throws {
        let suite = "swe.tests.mcp-page-view.\(UUID().uuidString)"
        let defaults = try #require(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        #expect(McpPageView.allCases.map(\.title) == ["Per harness", "Warp-Gate"])
        #expect(McpPageView.stored(in: defaults) == .perHarness)
        McpPageView.warpGate.store(in: defaults)
        #expect(defaults.string(forKey: "mcpServersView") == "warpGate")
        #expect(McpPageView.stored(in: defaults) == .warpGate)
        McpPageView.perHarness.store(in: defaults)
        #expect(McpPageView.stored(in: defaults) == .perHarness)
        defaults.set("something else", forKey: McpPageView.defaultsKey)
        #expect(McpPageView.stored(in: defaults) == .perHarness)
    }
}

/// Sign-in runs as the Account section draws them: waiting on the browser,
/// failed on a step, and stopped by Cancel.
enum WarpGateRunSample {
    static func start() -> WarpGateSignInRun {
        var run = WarpGateSignInRun(action: .login, service: "pd__asana")
        run.apply(.start(action: "login", service: "pd__asana", steps: [
            .init(id: "discover", n: 1, title: "Find the sign-in server"),
            .init(id: "register", n: 2, title: "Register warp-gate"),
            .init(id: "browser", n: 3, title: "Sign in in your browser"),
            .init(id: "save", n: 4, title: "Save the sign-in"),
            .init(id: "revoke_previous", n: 5, title: "Revoke the previous sign-in"),
            .init(id: "reload", n: 6, title: "Reload it in the gateway"),
            .init(id: "check", n: 7, title: "Check the connection"),
        ]))
        run.apply(.step(id: "discover", n: 1, status: .done, detail: "mcp.asana.com"))
        run.apply(.step(id: "register", n: 2, status: .done, detail: "new client for this sign-in"))
        run.apply(.step(id: "browser", n: 3, status: .waiting, detail: "opening your browser"))
        run.apply(.url(URL(string: "https://mcp.asana.com/authorize?client_id=fake-client")!, timeoutSeconds: 300),
                  uptime: ProcessInfo.processInfo.systemUptime - 42)
        return run
    }

    static let waiting = start()

    static let failed: WarpGateSignInRun = {
        var run = start()
        run.apply(.step(id: "browser", n: 3, status: .failed, detail: "the sign-in server answered 400: invalid_client"))
        run.apply(.state(WarpGateSignInResult(
            state: WarpGateSignInResult.notSignedIn, service: "pd__asana",
            steps: ["save", "revoke_previous", "reload", "check"].map {
                .init(id: $0, title: $0, status: "skipped", detail: nil)
            }, lines: ["No sign-in was saved."], retry: "warp-gate login pd__asana")))
        return run
    }()

    static let stopped: WarpGateSignInRun = {
        var run = start()
        run.apply(.step(id: "browser", n: 3, status: .stopped, detail: "stopped by SIGINT"))
        run.apply(.state(WarpGateSignInResult(state: WarpGateSignInResult.stopped, service: "pd__asana",
                                              lines: ["No sign-in was saved."])))
        return run
    }()
}
