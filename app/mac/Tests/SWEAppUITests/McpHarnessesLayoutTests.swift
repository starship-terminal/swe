import AppKit
import SwiftUI
import SWECore
import Testing
@testable import SWEApp

/// Values the control pane's layout tests draw: an inventory like the
/// owner's, with servers behind the gateway, own copies, a definition that
/// differs and one the hub does not have yet.
enum McpHarnessesSample {
    static let harnesses = ["claude", "claude-desktop", "codex", "cursor", "opencode"]

    private static func service(_ id: String, _ title: String, tools: Int? = nil, category: String = "dev",
                                icon: String? = nil) -> WarpGateService {
        WarpGateService(id: id, title: title, category: category, source: "builtin", state: "running",
                        tools: tools, icon: icon)
    }

    static let services = [
        service("dv__github", "GitHub", tools: 41),
        service("dv__linear", "Linear", tools: 23),
        service("pd__notion", "Notion", tools: 24, category: "productivity"),
        service("so__hn", "Hacker News", tools: 6, category: "social"),
        service("sr__context7", "Context7", tools: 2, category: "search"),
    ]

    static func gateway(phase: WarpGatePhase = .on, single: Bool = false) -> McpGatewayFacts {
        McpGatewayFacts(phase: phase, endpoint: "http://127.0.0.1:8478/mcp", single: single,
                        services: Dictionary(uniqueKeysWithValues: services.map { ($0.id, $0) }),
                        connected: single ? ["claude", "codex"] : [])
    }

    /// `gateway status` failed and no service list was ever read.
    static let unreadable = McpGatewayFacts(phase: .failed("swe: warp-gate status failed"), list: .failed)

    private static func server(_ name: String, in harnesses: [String], off: [String] = [], url: String? = nil,
                               inHub: Bool = true, variants: [[String]]? = nil, type: String? = nil,
                               health: String? = nil) -> McpServer {
        McpServer(name: name, transport: url == nil ? "stdio" : "http", command: url == nil ? "run-\(name)" : nil,
                  url: url, harnesses: harnesses, conflict: (variants?.count ?? 1) > 1, variants: variants,
                  health: health, inHub: inHub, remoteIn: url == nil ? [] : harnesses + ["swe", "quiver"],
                  disabledIn: off, type: type)
    }

    static let servers: [McpServer] = [
        server("dv__github", in: ["claude", "codex", "cursor"], url: "http://127.0.0.1:8478/mcp/dv__github", type: "dev"),
        server("dv__linear", in: ["claude", "codex"], off: ["cursor"], url: "http://127.0.0.1:8478/mcp/dv__linear", type: "dev"),
        server("pd__notion", in: ["claude", "codex", "cursor"], url: "http://127.0.0.1:8478/mcp/pd__notion",
               type: "productivity"),
        server("so__hn", in: [], off: ["claude"], url: "http://127.0.0.1:8478/mcp/so__hn", type: "social"),
        server("sr__context7", in: ["claude"], url: "http://127.0.0.1:8478/mcp/sr__context7", type: "search"),
        server("node_repl", in: ["claude", "codex", "cursor"], variants: [["claude"], ["codex", "cursor"]], type: "dev"),
        server("dv__playwright", in: ["claude", "claude-desktop", "codex"], off: ["cursor"], type: "dev"),
        server("fathom", in: ["claude", "claude-desktop"], url: "https://api.fathom.ai/mcp", type: "productivity"),
        server("sources", in: ["claude", "claude-desktop", "cursor"], type: "research"),
        server("oracle", in: ["claude"], off: ["codex"], type: "research"),
        server("constellations", in: ["claude", "cursor"], type: "dev"),
        server("lazyweb", in: [], type: "dev"),
        server("paper", in: ["cursor"], inHub: false),
        server("trigger-dev", in: [], type: "dev"),
    ]

    static var rail: [McpRailItem] {
        McpHarnessBoard.rail(harnesses: harnesses, servers: servers, order: ["claude", "codex", "claude-desktop"],
                             gateway: gateway())
    }

    static func board(_ harness: String, gateway: McpGatewayFacts = gateway(),
                      servers: [McpServer] = servers) -> McpHarnessBoard {
        McpHarnessBoard.make(servers: servers, harness: harness, gateway: gateway)
    }
}

/// The control pane laid out offscreen in every state the spec lists, at a
/// large window and at the 900pt minimum. With `SWE_MCP_SNAPSHOT_DIR` set,
/// each state is also written there as a PNG; without it only the states an
/// assertion reads are rendered.
@Suite @MainActor struct McpHarnessesLayoutTests {
    static let sizes = [("1328", CGSize(width: 1328, height: 900)), ("900", CGSize(width: 900, height: 900))]

    static var snapshots: String? { ProcessInfo.processInfo.environment["SWE_MCP_SNAPSHOT_DIR"] }

    struct State {
        var name: String
        var load: McpHarnessesPaneView.Load = .loaded
        var gateway: McpGatewayFacts = McpHarnessesSample.gateway()
        var harness = "claude"
        var turnedOffOpen = false
        var error: String?
        var busy: Set<String> = []
        var servers = McpHarnessesSample.servers
    }

    static let states: [State] = [
        State(name: "servers-on-and-off", turnedOffOpen: true),
        State(name: "servers-on-and-off-folded"),
        State(name: "no-servers", harness: "opencode"),
        State(name: "empty-hub", harness: "codex", servers: []),
        State(name: "local-servers-only", harness: "claude-desktop", turnedOffOpen: true),
        State(name: "differs-from-the-hub", harness: "codex"),
        State(name: "switch-failed", error: "Claude Code: so__hn stayed off", busy: ["dv__github"]),
        State(name: "loading", load: .loading, gateway: .loading),
        State(name: "failed", load: .failed("swe mcp list failed: no swe on PATH"), gateway: .none),
        State(name: "warp-gate-not-installed", gateway: .none),
        State(name: "warp-gate-off", gateway: McpHarnessesSample.gateway(phase: .off)),
        State(name: "warp-gate-single-before-g39", gateway: McpHarnessesSample.gateway(single: true)),
        // `gateway status` failed: so__hn is marked shared by its `/mcp/<name>`
        // URL, so its switch waits; the rest are placed by the list.
        State(name: "warp-gate-unreadable", gateway: McpHarnessesSample.unreadable, turnedOffOpen: true),
        // More turned off than the fold shows: the opened group folds too.
        State(name: "turned-off-folds", turnedOffOpen: true,
              servers: McpHarnessesSample.servers + (1...24).map {
                  McpServer(name: String(format: "extra-%02d", $0), command: "run-extra", harnesses: [], inHub: true,
                            disabledIn: ["claude"])
              }),
    ]

    private func pane(_ state: State, panel: CGSize) -> some View {
        let gateway = state.gateway
        let servers = state.servers
        let rail = McpHarnessBoard.rail(harnesses: McpHarnessesSample.harnesses, servers: servers,
                                        order: ["claude", "codex", "claude-desktop"], gateway: gateway)
        let board = McpHarnessBoard.make(servers: servers, harness: state.harness, gateway: gateway)
        return Page(title: "MCP servers", subtitle: "Which servers each harness is given.") {
            Tabs(options: McpPane.allCases.map { ($0, $0.title) },
                 selection: .constant(McpPane.harnesses), style: .segmented, onPanel: true)
            Button("Check health", systemImage: "waveform.path.ecg") {}.iconButton()
            Button("New server", systemImage: "plus") {}.iconButton()
            Button("Refresh", systemImage: "arrow.clockwise") {}.iconButton()
        } content: {
            McpHarnessesPaneView(
                load: state.load, line: McpGatewayLine.of(gateway), rail: state.load == .loaded ? rail : [],
                board: state.load == .loaded ? board : nil,
                selected: .constant(state.harness), turnedOffOpen: .constant(state.turnedOffOpen),
                busy: state.busy, error: state.error, actions: .init())
        }
        .frame(width: panel.width, height: panel.height)
    }

    private func render(_ state: State, _ sizeName: String, _ window: CGSize,
                        dark: Bool = false) async throws -> OffscreenRender.Result {
        let panel = CGSize(width: window.width - CGFloat(SidebarWidth.standard), height: window.height)
        return try await OffscreenRender.run("\(state.name)-\(sizeName)\(dark ? "-dark" : "")", size: panel,
                                             dark: dark, snapshots: Self.snapshots) {
            pane(state, panel: panel)
        }
    }

    /// Nothing in any state asks for more width than the page has, at the
    /// widest window and at the narrowest.
    @Test func everyStateFitsThePageAtBothWidths() async throws {
        let states = Self.snapshots == nil
            ? Self.states.filter { ["servers-on-and-off", "no-servers", "loading", "warp-gate-not-installed"]
                .contains($0.name) }
            : Self.states
        for state in states {
            for (name, window) in Self.sizes {
                let panel = window.width - CGFloat(SidebarWidth.standard)
                let result = try await render(state, name, window)
                #expect(result.fitting.width <= panel + 1, "\(state.name) at \(name): \(result.fitting)")
            }
        }
        if Self.snapshots != nil {
            for name in ["servers-on-and-off", "no-servers", "warp-gate-not-installed", "loading"] {
                let state = try #require(Self.states.first { $0.name == name })
                _ = try await render(state, "1328", Self.sizes[0].1, dark: true)
            }
        }
    }

    // MARK: The Add servers sheet

    struct SheetState {
        var name: String
        var harness = "codex"
        var query = ""
        var category: WarpGateCategory?
        var servers = McpHarnessesSample.servers
        var catalogue = 14
        var errors: [String: String] = [:]
        var busy: Set<String> = []
        var load: McpHarnessesPaneView.Load = .loaded
        var gateway = McpHarnessesSample.gateway()
    }

    static let sheetStates: [SheetState] = [
        SheetState(name: "add-sheet-results"),
        // Both are Add candidates for Codex, so the row shows its error and its progress.
        SheetState(name: "add-sheet-adding", errors: ["so__hn": "Hacker News stayed out of Codex."],
                   busy: ["lazyweb"]),
        SheetState(name: "add-sheet-no-match", query: "zzz"),
        SheetState(name: "add-sheet-read-failed", load: .failed("swe mcp list failed: no swe on PATH")),
        SheetState(name: "add-sheet-reading", load: .loading),
        SheetState(name: "add-sheet-category", category: .research),
        SheetState(name: "add-sheet-local-only", harness: "claude-desktop"),
        SheetState(name: "add-sheet-gateway-unreadable", gateway: McpHarnessesSample.unreadable),
        // The hub's servers are all in Codex already.
        SheetState(name: "add-sheet-nothing-left",
                   servers: McpHarnessesSample.servers.map { McpServer(name: $0.name, harnesses: ["codex"], inHub: true) },
                   catalogue: 0),
    ]

    private func renderSheet(_ state: SheetState, dark: Bool = false) async throws -> OffscreenRender.Result {
        let board = McpHarnessesSample.board(state.harness, gateway: state.gateway, servers: state.servers)
        var query = state.query
        var category = state.category
        let size = CGSize(width: McpAddToHarnessBody.width, height: 640)
        return try await OffscreenRender.run("\(state.name)\(dark ? "-dark" : "")", size: size, dark: dark,
                                             snapshots: Self.snapshots) {
            McpAddToHarnessBody(
                harness: state.harness, load: state.load, candidates: board.candidates, catalogueCount: state.catalogue,
                query: Binding(get: { query }, set: { query = $0 }),
                category: Binding(get: { category }, set: { category = $0 }),
                busy: state.busy, errors: state.errors)
        }
    }

    /// The sheet keeps its fixed width whatever the rows say.
    @Test func theAddSheetKeepsItsWidthInEveryState() async throws {
        let states = Self.snapshots == nil
            ? Self.sheetStates.filter { ["add-sheet-results", "add-sheet-no-match", "add-sheet-nothing-left"]
                .contains($0.name) }
            : Self.sheetStates
        for state in states {
            let result = try await renderSheet(state)
            #expect(result.fitting.width <= McpAddToHarnessBody.width + 1, "\(state.name): \(result.fitting)")
        }
        if Self.snapshots != nil {
            _ = try await renderSheet(Self.sheetStates[0], dark: true)
        }
    }

    @Test func thePaneChoiceIsRememberedAndTheControlPaneIsTheFirstOne() throws {
        let defaults = try #require(UserDefaults(suiteName: "McpHarnessesLayoutTests-\(UUID().uuidString)"))
        #expect(McpPane.allCases.map(\.title) == ["Harnesses", "Warp-Gate"])
        #expect(McpPane.stored(in: defaults) == .harnesses)
        McpPane.warpGate.store(in: defaults)
        #expect(McpPane.stored(in: defaults) == .warpGate)
        McpPane.harnesses.store(in: defaults)
        #expect(McpPane.stored(in: defaults) == .harnesses)
        // What the page's earlier switch stored opens on the control pane.
        defaults.set("perHarness", forKey: McpPane.defaultsKey)
        #expect(McpPane.stored(in: defaults) == .harnesses)
        defaults.set("something else", forKey: McpPane.defaultsKey)
        #expect(McpPane.stored(in: defaults) == .harnesses)
    }
}
