import SWECore
import SwiftUI

/// The "Add servers to <harness>" sheet: every hub server the harness does
/// not have, turned off or never given, each with Add. Add gives the server
/// to this one harness (`swe mcp enable --for`); installing a catalogue
/// entry is the gateway pane's job, so the sheet never installs
/// (docs/specs/G38-mcp-two-panes.md).
struct McpAddToHarnessSheet: View {
    var harness: String
    /// "N more in the catalogue": closes the sheet and opens the gateway pane.
    var showCatalogue: () -> Void
    /// Closes the sheet and opens the server sheet: a hub server no harness
    /// holds has no row on the pane to open it from.
    var openServer: (McpServer) -> Void

    @Environment(AppModel.self) private var app
    @Environment(\.dismissSheet) private var dismiss
    @State private var query = McpPaneDebug.query
    @State private var category = McpPaneDebug.category
    @State private var busy: Set<String> = []
    @State private var errors: [String: String] = [:]

    /// The inventory and the gateway as they stand now, so a server added
    /// from the sheet leaves its list.
    private var board: McpHarnessBoard? {
        guard case .loaded(let everything) = app.mcp.state else { return nil }
        return McpHarnessBoard.make(servers: everything.withoutGatewayEntry.servers, harness: harness, gateway: gateway)
    }

    private var gateway: McpGatewayFacts {
        let warp = app.warpGate
        return warp.phase == .loading
            ? McpGatewayFacts.loading
            : McpGatewayFacts(status: warp.status, services: warp.services, phase: warp.phase, single: warp.isSingle)
    }

    /// Catalogue entries not in the hub: what the gateway pane can install.
    private var catalogueCount: Int { app.warpGate.services?.catalogue.count ?? 0 }

    /// `swe mcp enable --for` for this harness and server, then a reload.
    private func add(_ candidate: McpAddCandidate) async {
        errors[candidate.id] = nil
        busy.insert(candidate.id)
        defer { busy.remove(candidate.id) }
        do {
            let result = try await app.swe.mcpSetEnabled(true, server: candidate.server.name, in: [harness])
            await app.mcp.reload(swe: app.swe, for: app.swePath)
            if !result.failedIn.isEmpty { errors[candidate.id] = "\(candidate.title) stayed out of \(HarnessMark(harness).name)." }
        } catch {
            errors[candidate.id] = error.localizedDescription
        }
    }

    /// A failed or unfinished read is not an empty hub.
    private var load: McpHarnessesPaneView.Load {
        switch app.mcp.state {
        case .idle, .loading: .loading
        case .failed(let message): .failed(message)
        case .loaded(let everything):
            gateway.waits(for: everything.withoutGatewayEntry.servers) ? .loading : .loaded
        }
    }

    var body: some View {
        McpAddToHarnessBody(
            harness: harness, load: load, candidates: board?.candidates ?? [], catalogueCount: catalogueCount,
            query: $query, category: $category, busy: busy, errors: errors,
            add: { candidate in Task { await add(candidate) } },
            retry: { Task { await app.mcp.reload(swe: app.swe, for: app.swePath) } },
            showCatalogue: showCatalogue,
            openServer: { server in dismiss(); openServer(server) },
            done: { dismiss() })
    }
}

/// The sheet drawn from values alone, so each state can be laid out.
struct McpAddToHarnessBody: View {
    var harness: String
    var load: McpHarnessesPaneView.Load = .loaded
    var candidates: [McpAddCandidate]
    var catalogueCount: Int
    @Binding var query: String
    @Binding var category: WarpGateCategory?
    var busy: Set<String> = []
    var errors: [String: String] = [:]
    var add: (McpAddCandidate) -> Void = { _ in }
    var retry: () -> Void = {}
    var showCatalogue: () -> Void = {}
    var openServer: (McpServer) -> Void = { _ in }
    var done: () -> Void = {}

    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    static let width: CGFloat = 600
    /// The list scrolls inside the sheet past this height.
    static let listHeight: CGFloat = 380

    private var name: String { HarnessMark(harness).name }
    private var list: McpAddList { McpAddList.make(candidates, category: category, query: query) }
    private var motion: Animation? { reduceMotion ? nil : .easeOut(duration: Theme.fadeDuration) }

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text("Add servers to \(name)").font(Theme.sectionTitle).tracking(-0.5)
                .foregroundStyle(Theme.textPrimary)
            SearchField(prompt: candidates.isEmpty ? "Search servers"
                                  : "Search \(candidates.count) \(candidates.count == 1 ? "server" : "servers")",
                        text: $query)
            Tabs(options: [(WarpGateCategory?.none, "All")] + WarpGateCategory.allCases.map { (.some($0), $0.title) },
                 selection: $category, style: .segmented, onPanel: false)
            results
            footer
        }
        .sheetScaffold(width: Self.width)
        .background(Theme.panel)
        .animation(motion, value: candidates)
        .animation(motion, value: errors)
    }

    @ViewBuilder private var results: some View {
        let list = list
        if load == .loading {
            LoadingCard(text: "Reading the configs…")
        } else if case .failed(let message) = load {
            ErrorCard(message: message, actionTitle: "Retry", action: retry)
        } else if list.nothingLeft {
            EmptyCard(text: "Every server in the hub is already in \(name).", icon: "checkmark.circle")
        } else if list.isEmpty {
            EmptyCard(text: "No servers match", icon: "magnifyingglass", actionTitle: "Clear") {
                query = ""
                category = nil
            }
        } else {
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    section("Running on Warp-Gate", list.running)
                    section("In the hub", list.hub)
                }
                .padding(.vertical, 2)
            }
            .scrollIndicators(.automatic)
            .frame(maxHeight: Self.listHeight)
        }
    }

    @ViewBuilder private func section(_ title: String, _ rows: [McpAddCandidate]) -> some View {
        if !rows.isEmpty {
            VStack(alignment: .leading, spacing: 8) {
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    Text(title).font(Theme.cardTitle).foregroundStyle(Theme.textPrimary)
                    Text("\(rows.count)").font(Theme.caption).foregroundStyle(Theme.textMuted).monospacedDigit()
                }
                .accessibilityElement(children: .combine)
                .accessibilityAddTraits(.isHeader)
                VStack(spacing: 6) {
                    ForEach(rows) { candidate in
                        McpAddRow(candidate: candidate, harness: harness, busy: busy.contains(candidate.id),
                                  error: errors[candidate.id], open: { openServer(candidate.server) }) { add(candidate) }
                            .transition(.opacity)
                    }
                }
            }
        }
    }

    private var footer: some View {
        HStack(spacing: 12) {
            if catalogueCount > 0 {
                Button("\(catalogueCount) more in the catalogue", action: showCatalogue)
                    .buttonStyle(.plain)
                    .font(Theme.caption).foregroundStyle(Theme.link)
                    .help("Open the Warp-Gate view, where catalogue entries are installed")
            }
            Spacer()
            Button("Done", action: done)
                .keyboardShortcut(.defaultAction)
                .primaryButton()
        }
    }
}

/// One server in the sheet: logo, title, where it runs, and Add, which is
/// disabled with its reason beside it for a server the harness cannot take.
struct McpAddRow: View {
    var candidate: McpAddCandidate
    var harness: String
    var busy: Bool
    var error: String?
    /// Opens the server sheet, from the logo and title.
    var open: () -> Void = {}
    var add: () -> Void

    private var name: String { HarnessMark(harness).name }

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 10) {
                Button(action: open) {
                    HStack(spacing: 10) {
                        WarpGateIcon(id: candidate.server.name, title: candidate.title, size: 28, icon: candidate.icon)
                        VStack(alignment: .leading, spacing: 1) {
                            Text(candidate.title).font(Theme.rowTitle).foregroundStyle(Theme.textPrimary).lineLimit(1)
                            Text(candidate.detail).font(Theme.caption).foregroundStyle(Theme.textMuted).lineLimit(1)
                        }
                        Spacer(minLength: 8)
                    }
                    .contentShape(.rect)
                }
                .plainButton(cornerRadius: Theme.smallRadius)
                .accessibilityLabel("\(candidate.title), \(candidate.detail)")
                .accessibilityHint("Opens the server")
                .help("Open \(candidate.title) to inspect, edit or remove it")
                if let reason = candidate.unavailable {
                    Text(reason).font(Theme.caption).foregroundStyle(Theme.textMuted).lineLimit(1)
                }
                if busy {
                    HStack(spacing: 6) {
                        ProgressView().controlSize(.small)
                        Text("Adding").font(Theme.caption).foregroundStyle(Theme.textSecondary)
                    }
                } else {
                    Button("Add", action: add)
                        .secondaryButton()
                        .disabled(candidate.unavailable != nil)
                        .accessibilityLabel("Add \(candidate.title) to \(name)")
                        .accessibilityHint(candidate.unavailable ?? "")
                }
            }
            if let error {
                Text(error).font(Theme.caption).foregroundStyle(Theme.dangerText)
                    .fixedSize(horizontal: false, vertical: true)
                    .textSelection(.enabled)
            }
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 8)
        .background(Theme.panel, in: .rect(cornerRadius: Theme.controlRadius))
        .overlay(RoundedRectangle(cornerRadius: Theme.controlRadius).strokeBorder(Theme.border, lineWidth: 1))
        .accessibilityElement(children: .contain)
    }
}
