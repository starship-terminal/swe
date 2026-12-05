import SWECore
import SwiftUI

/// Which view of the MCP servers page shows. The choice is remembered on
/// this Mac: the page opens on the last view used, and on Per harness the
/// first time.
enum McpPageView: String, CaseIterable {
    case perHarness, warpGate

    static let defaultsKey = "mcpServersView"

    var title: String {
        switch self {
        case .perHarness: "Per harness"
        case .warpGate: "Warp-Gate"
        }
    }

    static var stored: McpPageView {
        UserDefaults.standard.string(forKey: defaultsKey).flatMap(McpPageView.init) ?? .perHarness
    }
}

/// The Warp-Gate view of the MCP servers page: the gateway's strip, a
/// search field and category tabs, the services that are on as cards, the
/// catalogue, and the servers that stay per harness. It reads
/// `swe mcp gateway status` and `services`, and changes things only
/// through swe (docs/specs/G25-warp-gate-page.md).
struct McpWarpGateView: View {
    @Environment(AppModel.self) private var app
    var model: WarpGateModel
    /// Goes to the Per harness view.
    var showPerHarness: () -> Void
    /// Opens the sheet that adds a server to the hub.
    var addCustomService: () -> Void

    @State private var query = ""
    @State private var category: WarpGateCategory?
    @State private var connecting = false
    @State private var change: WarpGateChange?

    /// The hub's servers reached at a URL, from the grid's own read: swe
    /// cannot share one yet, so they stay under "Not through the gate".
    private var reachedAtURL: Set<String> {
        guard case .loaded(let inventory) = app.mcp.state else { return [] }
        return Set(inventory.servers.filter { $0.inHub && McpEditPlan.hubIsRemote($0) }.map(\.name))
    }

    var body: some View {
        WarpGateBoardView(
            phase: model.phase, status: model.status, services: model.services,
            loading: model.loading, servicesError: model.servicesError,
            reachedAtURL: reachedAtURL, query: $query, category: $category,
            actions: WarpGateBoardView.Actions(
                setOn: { change = $0 ? .turnOn : .turnOff },
                retry: { Task { await model.load(swe: app.swe) } },
                connect: { connecting = true },
                addCustom: addCustomService,
                showPerHarness: showPerHarness))
        .task(id: app.swePath) { await model.load(swe: app.swe) }
        .cardSheet(isPresented: $connecting) {
            WarpGateConnectSheet(model: model) { change = .useSingleEntry }
        }
        .cardSheet(item: $change) { WarpGateChangeSheet(change: $0, model: model) }
    }
}

/// The view's regions, drawn from values alone so each state can be laid
/// out without an swe to ask.
struct WarpGateBoardView: View {
    /// What the view's controls do.
    struct Actions {
        /// The strip's switch was flipped to this.
        var setOn: (Bool) -> Void = { _ in }
        var retry: () -> Void = {}
        var connect: () -> Void = {}
        var addCustom: () -> Void = {}
        var showPerHarness: () -> Void = {}
        /// Opens a service's sheet; nil leaves the cards plain.
        var open: ((WarpGateService) -> Void)? = nil
        /// Adds a catalogue entry and returns what went wrong, if anything;
        /// nil leaves every entry reading "Set up by hand".
        var add: ((WarpGateCatalogueEntry) async -> Void)? = nil
    }

    var phase: WarpGatePhase
    var status: WarpGateStatus?
    var services: WarpGateServices?
    var loading: Bool
    var servicesError: String?
    /// Hub servers reached at a URL: see `WarpGateBoard.make`.
    var reachedAtURL: Set<String> = []
    @Binding var query: String
    @Binding var category: WarpGateCategory?
    var actions: Actions

    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    private static let columns = [GridItem(.flexible(), spacing: 10), GridItem(.flexible(), spacing: 10)]
    private static let placeholderCards = 6

    private var motion: Animation? { reduceMotion ? nil : .easeOut(duration: Theme.fadeDuration) }

    private var board: WarpGateBoard? {
        services.map { WarpGateBoard.make($0, category: category, query: query, reachedAtURL: reachedAtURL) }
    }

    private var filtering: Bool {
        category != nil || !query.trimmingCharacters(in: .whitespaces).isEmpty
    }

    /// With the switch off nothing runs through the gate, so the cards
    /// read as what would be there.
    private var dimmed: Bool { phase == .off }

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            WarpGateStrip(phase: phase, status: status,
                          connected: services.map { $0.connectedSummary(enabled: status?.enabled ?? false) },
                          actions: actions)
            switch phase {
            case .notInstalled, .failed:
                // Nothing to list: the strip says why.
                EmptyView()
            case .loading:
                placeholders
            case .off, .notAnswering, .on:
                listing
            }
        }
        .animation(motion, value: phase)
        .animation(motion, value: board)
    }

    @ViewBuilder private var listing: some View {
        HStack(spacing: 10) {
            SearchField(prompt: "Search services", text: $query)
            Button("Add custom service", systemImage: "plus") { actions.addCustom() }
                .secondaryButton()
                .fixedSize()
                .hoverTip("Add a server of your own to the hub", replacesLabel: false)
        }
        Tabs(options: [(WarpGateCategory?.none, "All")] + WarpGateCategory.allCases.map { (.some($0), $0.title) },
             selection: $category, style: .segmented, onPanel: true)
        if let servicesError {
            ErrorCard(message: servicesError, actionTitle: "Retry", action: actions.retry)
        }
        if let board {
            if board.isEmpty {
                noMatch(board)
            } else {
                Group {
                    if board.on.isEmpty {
                        if !filtering { invitation }
                        catalogueSection(board)
                    } else {
                        onSection(board)
                        catalogueSection(board)
                    }
                }
                .opacity(dimmed ? 0.5 : 1)
                .disabled(dimmed)
                perHarnessSection(board)
            }
            Text("\(board.shown) of \(board.total)")
                .font(Theme.caption).foregroundStyle(Theme.textMuted).monospacedDigit()
        } else if loading {
            placeholders
        }
    }

    /// "No services match" under a filter; an empty hub and catalogue
    /// otherwise.
    @ViewBuilder private func noMatch(_ board: WarpGateBoard) -> some View {
        if filtering {
            EmptyCard(text: "No services match", icon: "magnifyingglass", actionTitle: "Clear") {
                query = ""
                category = nil
            }
        } else {
            EmptyCard(text: "No services yet. Add a custom service to put one behind the gate.",
                      icon: "square.grid.2x2")
        }
    }

    private var invitation: some View {
        Card {
            Label("No services are on yet. Turn one on from the catalogue below.",
                  systemImage: "square.grid.2x2")
                .font(Theme.bodySmall).foregroundStyle(Theme.textSecondary)
        }
    }

    private func sectionTitle(_ title: String, count: Int) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 6) {
            Text(title).font(Theme.cardTitle).foregroundStyle(Theme.textPrimary)
            Text("\(count)").font(Theme.caption).foregroundStyle(Theme.textMuted).monospacedDigit()
        }
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(.isHeader)
    }

    @ViewBuilder private func onSection(_ board: WarpGateBoard) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            sectionTitle("On", count: board.on.count)
            LazyVGrid(columns: Self.columns, spacing: 10) {
                ForEach(board.on) { service in
                    WarpGateServiceCard(service: service, open: actions.open.map { open in { open(service) } })
                        .transition(.opacity)
                }
            }
        }
    }

    @ViewBuilder private func catalogueSection(_ board: WarpGateBoard) -> some View {
        if board.catalogueCount > 0 {
            VStack(alignment: .leading, spacing: 10) {
                sectionTitle("Catalogue", count: board.catalogueCount)
                LazyVGrid(columns: Self.columns, spacing: 10) {
                    // In the hub already and off: the same row as a
                    // catalogue entry, which opens the sheet that turns
                    // it on.
                    ForEach(board.available) { service in
                        availableRow(service).transition(.opacity)
                    }
                    ForEach(board.catalogue) { entry in
                        catalogueRow(entry).transition(.opacity)
                    }
                }
            }
        }
    }

    /// A hub service that is off. Its sheet holds the On switch, so the
    /// row opens it; with no sheet to open it only says "Off".
    private func availableRow(_ service: WarpGateService) -> some View {
        CatalogueRow(logo: WarpGate.logoID(for: service.id),
                     letter: WarpGateIcon.letter(for: service.title), name: service.title,
                     detail: "In the hub · \(WarpGateCategory.of(service.category).title)",
                     note: actions.open == nil ? "Off" : nil, actionTitle: "Turn on") {
            actions.open?(service)
        }
    }

    /// A catalogue entry not in the hub: Add when swe can pull and build
    /// it, else the reason it cannot be added.
    private func catalogueRow(_ entry: WarpGateCatalogueEntry) -> some View {
        let add = entry.addable ? actions.add : nil
        return CatalogueRow(logo: WarpGate.logoID(for: entry.id),
                            letter: WarpGateIcon.letter(for: entry.title), name: entry.title,
                            detail: WarpGateCategory.of(entry.category).title,
                            note: add == nil ? WarpGate.reason(entry.addable ? "manual" : entry.whyNot ?? "manual") : nil) {
            await add?(entry)
        }
    }

    @ViewBuilder private func perHarnessSection(_ board: WarpGateBoard) -> some View {
        if !board.perHarness.isEmpty {
            VStack(alignment: .leading, spacing: 10) {
                sectionTitle("Not through the gate", count: board.perHarness.count)
                Card {
                    VStack(alignment: .leading, spacing: 0) {
                        ForEach(Array(board.perHarness.enumerated()), id: \.element.id) { index, service in
                            if index > 0 { Divider().overlay(Theme.rowDivider) }
                            HStack(spacing: 10) {
                                Text(service.id)
                                    .font(Theme.font(size: 12, design: .monospaced))
                                    .foregroundStyle(Theme.textPrimary).lineLimit(1)
                                Text(WarpGate.reason(service.whyNot))
                                    .font(Theme.caption).foregroundStyle(Theme.textSecondary).lineLimit(1)
                                Spacer(minLength: 8)
                                Button("Per harness view") { actions.showPerHarness() }
                                    .buttonStyle(.plain)
                                    .font(Theme.caption).foregroundStyle(Theme.link)
                                    .accessibilityLabel("Show \(service.id) in the Per harness view")
                            }
                            .padding(.vertical, 8)
                        }
                    }
                    .padding(.vertical, -8)
                }
            }
        }
    }

    /// Cards laid out like the real ones while the first read is out.
    private var placeholders: some View {
        VStack(alignment: .leading, spacing: 10) {
            SkeletonBlock(width: 60, height: 14)
            LazyVGrid(columns: Self.columns, spacing: 10) {
                ForEach(0..<Self.placeholderCards, id: \.self) { _ in
                    HStack(spacing: 12) {
                        SkeletonBlock(width: WarpGateServiceCard.iconSize, height: WarpGateServiceCard.iconSize)
                        VStack(alignment: .leading, spacing: 6) {
                            SkeletonBlock(width: 120, height: 12)
                            SkeletonBlock(width: 180, height: 10)
                        }
                        Spacer(minLength: 8)
                        SkeletonBlock(width: 56, height: 10)
                    }
                    .padding(WarpGateServiceCard.padding)
                    .frame(height: WarpGateServiceCard.height)
                    .background(Theme.card, in: .rect(cornerRadius: Theme.blockRadius))
                    .overlay(RoundedRectangle(cornerRadius: Theme.blockRadius).strokeBorder(Theme.border, lineWidth: 1))
                }
            }
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Reading the services")
    }
}

/// The strip: the switch, the endpoint and Connect harnesses, and under
/// them one line for a state that needs saying.
struct WarpGateStrip: View {
    var phase: WarpGatePhase
    var status: WarpGateStatus?
    /// "2 connected"; nil until the services are read.
    var connected: String?
    var actions: WarpGateBoardView.Actions

    private var endpoint: String {
        status?.endpoint ?? WarpGate.endpoint(port: WarpGate.defaultPort)
    }

    /// The switch only works once swe has said where things stand and
    /// there is a warp-gate to run.
    private var switchable: Bool {
        switch phase {
        case .off, .notAnswering, .on: true
        case .loading, .failed, .notInstalled: false
        }
    }

    var body: some View {
        Strip {
            HStack(spacing: 12) {
                Toggle("Warp-Gate", isOn: Binding(get: { phase.switchOn }, set: { actions.setOn($0) }))
                    .labelsHidden()
                    .toggleStyle(AccentSwitchStyle())
                    .disabled(!switchable)
                Text("Warp-Gate").font(Theme.rowTitle).foregroundStyle(Theme.textPrimary)
                WarpGateCode(endpoint)
                    .accessibilityLabel("Endpoint \(endpoint)")
                Spacer(minLength: 8)
                if let connected, switchable {
                    Text(connected).font(Theme.caption).foregroundStyle(Theme.textMuted).monospacedDigit()
                }
                Button("Connect harnesses", systemImage: "link") { actions.connect() }
                    .secondaryButton()
                    .disabled(!switchable || connected == nil)
            }
            note
        }
    }

    @ViewBuilder private var note: some View {
        switch phase {
        case .notInstalled:
            HStack(spacing: 8) {
                Text("Warp-Gate is not installed. It is its own package:")
                    .font(Theme.caption).foregroundStyle(Theme.textSecondary)
                WarpGateCode(WarpGate.installCommand)
            }
        case .notAnswering(let port):
            HStack(spacing: 8) {
                StateArrow(kind: .red)
                Text("Not answering on port \(String(port))")
                    .font(Theme.caption).foregroundStyle(Theme.textSecondary)
                Button("Retry") { actions.retry() }
                    .buttonStyle(.plain)
                    .font(Theme.caption).foregroundStyle(Theme.link)
            }
        case .failed(let message):
            HStack(spacing: 8) {
                Text(message).font(Theme.caption).foregroundStyle(Theme.dangerText)
                    .fixedSize(horizontal: false, vertical: true)
                Button("Retry") { actions.retry() }
                    .buttonStyle(.plain)
                    .font(Theme.caption).foregroundStyle(Theme.link)
            }
        case .off:
            Text("Off. Each shared server runs as its own entry in every harness.")
                .font(Theme.caption).foregroundStyle(Theme.textSecondary)
        case .loading, .on:
            EmptyView()
        }
    }
}

/// An id, a key name, a command or the endpoint: the code font on the
/// code fill, selectable.
struct WarpGateCode: View {
    var text: String

    init(_ text: String) { self.text = text }

    var body: some View {
        Text(text)
            .font(Theme.font(size: 12, design: .monospaced))
            .foregroundStyle(Theme.textPrimary)
            .lineLimit(1).truncationMode(.middle)
            .textSelection(.enabled)
            .padding(.horizontal, 6).padding(.vertical, 2)
            .background(Theme.code, in: .rect(cornerRadius: Theme.smallRadius))
    }
}

/// The service's bundled logo, or its first letter on the subtle fill.
struct WarpGateIcon: View {
    var id: String
    var title: String
    var size: CGFloat = WarpGateServiceCard.iconSize

    /// The letter for a service with no logo: the title's first, or for a
    /// title that is the id ("dv__playwright") the first after its prefix.
    static func letter(for title: String) -> String {
        var name = title
        if let range = name.range(of: "__", options: .backwards) { name = String(name[range.upperBound...]) }
        return String(name.first { $0.isLetter || $0.isNumber } ?? "?").uppercased()
    }

    var body: some View {
        Group {
            if let logo = WarpGate.logoID(for: id) {
                HarnessIcon(harness: logo, size: size * 0.6)
            } else {
                Text(Self.letter(for: title))
                    .font(Theme.font(size: size * 0.45, weight: .semibold))
                    .foregroundStyle(Theme.textSecondary)
            }
        }
        .frame(width: size, height: size)
        .background(Theme.subtle, in: .rect(cornerRadius: Theme.controlRadius))
        .accessibilityHidden(true)
    }
}

/// One service: its icon or first letter, its title, a line with the tool
/// count and the key state, and its state on the right. With `open` the
/// whole card is a button that opens the service's sheet.
struct WarpGateServiceCard: View {
    static let iconSize: CGFloat = 32
    static let padding: CGFloat = 12
    static let height: CGFloat = 60

    var service: WarpGateService
    var open: (() -> Void)?

    @State private var hovering = false
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    private var line: WarpGateCardLine { .of(service) }
    private var mark: WarpGateStateMark { .of(service.state) }

    var body: some View {
        if let open {
            Button(action: open) { face }
                .buttonStyle(.plain)
                .focusRing(cornerRadius: Theme.blockRadius)
                .accessibilityLabel("\(service.title), \(line.plain), \(mark.word)")
                .accessibilityHint("Opens the service")
        } else {
            face
                .accessibilityElement(children: .ignore)
                .accessibilityLabel("\(service.title), \(line.plain), \(mark.word)")
        }
    }

    private var face: some View {
        HStack(spacing: 12) {
            WarpGateIcon(id: service.id, title: service.title)
            VStack(alignment: .leading, spacing: 2) {
                Text(service.title).font(Theme.rowTitle).foregroundStyle(Theme.textPrimary).lineLimit(1)
                detail.lineLimit(1).truncationMode(.tail)
            }
            Spacer(minLength: 8)
            HStack(spacing: 6) {
                StateArrow(kind: mark.arrow)
                Text(mark.word).font(Theme.caption).foregroundStyle(Theme.textSecondary)
            }
        }
        .padding(.horizontal, Self.padding)
        .frame(height: Self.height)
        .background(hovering && open != nil ? Theme.cardHover : Theme.card,
                    in: .rect(cornerRadius: Theme.blockRadius))
        .overlay(RoundedRectangle(cornerRadius: Theme.blockRadius)
            .strokeBorder(hovering && open != nil ? Theme.borderHover : Theme.border, lineWidth: 1))
        .contentShape(.rect)
        .animation(reduceMotion ? nil : .easeOut(duration: Theme.fadeDuration), value: hovering)
        .onHover { hovering = $0 }
        .help(service.error ?? service.description)
    }

    /// "24 tools · key saved", or "Needs" and the key names in the code font.
    private var detail: Text {
        let words = Text(line.text).font(Theme.caption)
        guard !line.keyNames.isEmpty else { return words.foregroundStyle(Theme.textMuted) }
        let names = Text(line.keyNames.joined(separator: ", "))
            .font(Theme.font(size: 12, design: .monospaced))
        return Text("\(words) \(names)").foregroundStyle(Theme.warningText)
    }
}

// MARK: - Sync preview

/// What a sync would do to each harness file, one line per harness.
struct WarpGateSyncLines: View {
    var lines: [WarpGateSyncLine]

    private static let nameWidth: CGFloat = 132

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            if lines.isEmpty || !lines.contains(where: \.changes) {
                Text("No harness file changes.")
                    .font(Theme.bodySmall).foregroundStyle(Theme.textSecondary)
            }
            ForEach(lines) { line in
                HStack(alignment: .firstTextBaseline, spacing: 10) {
                    HStack(spacing: 6) {
                        HarnessIcon(harness: line.harness, size: 14)
                        Text(HarnessMark(line.harness).name)
                            .font(Theme.bodySmall).foregroundStyle(Theme.textPrimary).lineLimit(1)
                    }
                    .frame(width: Self.nameWidth, alignment: .leading)
                    Text(line.text)
                        .font(Theme.caption)
                        .foregroundStyle(line.changes ? Theme.textPrimary : Theme.textMuted)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .accessibilityElement(children: .combine)
            }
        }
    }
}

/// The confirmation before the strip's switch or the mode control runs:
/// what the change is, then the sync preview, read as if the change were
/// already in the hub. Nothing is changed until the confirm button.
struct WarpGateChangeSheet: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismissSheet) private var dismiss
    var change: WarpGateChange
    var model: WarpGateModel

    @State private var report: McpSyncReport?
    @State private var previewError: String?
    @State private var running = false
    @State private var failure: String?

    var body: some View {
        WarpGateChangeBody(change: change, lines: report.map(WarpGateSyncLine.lines),
                           previewError: previewError, running: running, failure: failure,
                           cancel: { dismiss() }, confirm: { Task { await run() } })
            .task {
                do {
                    report = try await model.preview(change, swe: app.swe)
                } catch {
                    previewError = error.localizedDescription
                }
            }
    }

    private func run() async {
        running = true
        failure = nil
        defer { running = false }
        do {
            try await model.apply(change, swe: app.swe)
            // The Per harness grid reads the same files.
            await app.mcp.load(swe: app.swe, for: app.swePath)
            dismiss()
        } catch {
            failure = error.localizedDescription
        }
    }
}

/// The change sheet's content, from values alone.
struct WarpGateChangeBody: View {
    var change: WarpGateChange
    /// nil while the preview is out.
    var lines: [WarpGateSyncLine]?
    var previewError: String?
    var running: Bool
    var failure: String?
    var cancel: () -> Void
    var confirm: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(change.title).font(Theme.sectionTitle).tracking(-0.5).foregroundStyle(Theme.textPrimary)
            Text(change.explanation)
                .font(Theme.bodySmall).foregroundStyle(Theme.textSecondary)
                .fixedSize(horizontal: false, vertical: true)
            Divider().overlay(Theme.border)
            Text("What the sync changes").font(Theme.cardTitle).foregroundStyle(Theme.textPrimary)
            if let lines {
                WarpGateSyncLines(lines: lines)
            } else if let previewError {
                Text("The preview could not be read, so nothing was changed. \(previewError)")
                    .font(Theme.caption).foregroundStyle(Theme.dangerText)
                    .fixedSize(horizontal: false, vertical: true)
            } else {
                VStack(alignment: .leading, spacing: 8) {
                    ForEach(0..<3, id: \.self) { _ in SkeletonBlock(width: nil, height: 12) }
                }
                .accessibilityLabel("Reading the preview")
            }
            if let failure {
                Text(failure).font(Theme.caption).foregroundStyle(Theme.dangerText)
                    .fixedSize(horizontal: false, vertical: true)
            }
            HStack(spacing: 8) {
                Spacer()
                if running { ProgressView().controlSize(.small) }
                Button("Cancel", role: .cancel, action: cancel)
                    .secondaryButton()
                    .keyboardShortcut(.cancelAction)
                    .disabled(running)
                Button(change.confirm, action: confirm)
                    .primaryButton()
                    .disabled(running || lines == nil)
            }
        }
        .sheetScaffold()
    }
}

// MARK: - Connect harnesses

/// The Connect harnesses sheet: the endpoint, then a row per harness.
struct WarpGateConnectSheet: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismissSheet) private var dismiss
    var model: WarpGateModel
    /// Opens the preview for "Use one entry per harness".
    var useSingleEntry: () -> Void

    @State private var busy: String?
    @State private var failure: String?

    var body: some View {
        WarpGateConnectBody(
            endpoint: model.services?.endpoint ?? model.status?.endpoint ?? WarpGate.endpoint(port: WarpGate.defaultPort),
            rows: model.services?.connected ?? [],
            enabled: model.status?.enabled ?? false,
            mode: model.services?.mode ?? model.status?.mode ?? WarpGate.perServer,
            busy: busy, failure: failure,
            useSingleEntry: useSingleEntry,
            setConnected: { harness, on in Task { await set(harness, on) } },
            done: { dismiss() })
    }

    private func set(_ harness: String, _ on: Bool) async {
        busy = harness
        failure = nil
        defer { busy = nil }
        do {
            try await model.connect(harness, on: on, swe: app.swe)
        } catch {
            failure = error.localizedDescription
        }
        await app.mcp.load(swe: app.swe, for: app.swePath)
    }
}

/// The connect sheet's content, from values alone.
struct WarpGateConnectBody: View {
    var endpoint: String
    var rows: [WarpGateConnection]
    var enabled: Bool
    var mode: String
    /// The harness a connect or disconnect is running for.
    var busy: String?
    var failure: String?
    var useSingleEntry: () -> Void
    var setConnected: (String, Bool) -> Void
    var done: () -> Void

    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    private var single: Bool { enabled && mode == WarpGate.single }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("Connect harnesses").font(Theme.sectionTitle).tracking(-0.5).foregroundStyle(Theme.textPrimary)
            VStack(alignment: .leading, spacing: 6) {
                WarpGateCode(endpoint).accessibilityLabel("Endpoint \(endpoint)")
                Text(single
                     ? "A connected harness holds one entry named warp-gate at this address and reaches every service through it."
                     : "A connected harness would hold one entry named warp-gate at this address.")
                    .font(Theme.caption).foregroundStyle(Theme.textSecondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if !single { modeControl }
            Divider().overlay(Theme.border)
            VStack(alignment: .leading, spacing: 0) {
                ForEach(Array(rows.enumerated()), id: \.element.id) { index, row in
                    if index > 0 { Divider().overlay(Theme.rowDivider) }
                    harnessRow(row)
                }
            }
            if let failure {
                Text(failure).font(Theme.caption).foregroundStyle(Theme.dangerText)
                    .fixedSize(horizontal: false, vertical: true)
            }
            HStack {
                Spacer()
                Button("Done", action: done)
                    .secondaryButton()
                    .keyboardShortcut(.cancelAction)
            }
        }
        .sheetScaffold()
        .animation(reduceMotion ? nil : .easeOut(duration: Theme.fadeDuration), value: rows)
        .animation(reduceMotion ? nil : .easeOut(duration: Theme.fadeDuration), value: busy)
    }

    /// Before single mode there is no entry to connect: one control that
    /// switches to it, after its preview.
    @ViewBuilder private var modeControl: some View {
        Strip {
            HStack(spacing: 10) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(mode == WarpGate.single ? "Warp-Gate is off" : "One entry per shared server today")
                        .font(Theme.rowTitle).foregroundStyle(Theme.textPrimary)
                    Text(mode == WarpGate.single
                         ? "Turn Warp-Gate on and these harnesses connect on the sync that follows."
                         : "Each harness holds an entry for every shared server. Switching shows what changes first.")
                        .font(Theme.caption).foregroundStyle(Theme.textSecondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                Spacer(minLength: 8)
                if mode != WarpGate.single {
                    Button("Use one entry per harness", action: useSingleEntry)
                        .primaryButton()
                }
            }
        }
    }

    private func harnessRow(_ row: WarpGateConnection) -> some View {
        let state = WarpGateConnectRow.of(row, single: single)
        let name = HarnessMark(row.harness).name
        return HStack(spacing: 10) {
            HarnessIcon(harness: row.harness, size: 16)
            Text(name).font(Theme.bodySmall).foregroundStyle(Theme.textPrimary).lineLimit(1)
            Spacer(minLength: 8)
            if busy == row.harness {
                ProgressView().controlSize(.small)
            } else {
                switch state {
                case .connected:
                    HStack(spacing: 6) {
                        StateArrow(kind: .green)
                        Text("Connected").font(Theme.caption).foregroundStyle(Theme.textSecondary)
                    }
                    Button("Disconnect") { setConnected(row.harness, false) }
                        .secondaryButton()
                        .disabled(busy != nil)
                        .accessibilityLabel("Disconnect \(name)")
                case .canConnect:
                    Button("Connect") { setConnected(row.harness, true) }
                        .secondaryButton()
                        .disabled(busy != nil)
                        .accessibilityLabel("Connect \(name)")
                case .wouldConnect:
                    Text("Would connect").font(Theme.caption).foregroundStyle(Theme.textSecondary)
                case .wouldNotConnect:
                    Text("Disconnected").font(Theme.caption).foregroundStyle(Theme.textMuted)
                case .unsupported(let reason):
                    Text(reason).font(Theme.caption).foregroundStyle(Theme.textMuted)
                }
            }
        }
        .frame(minHeight: Theme.fieldHeight + 8)
    }
}
