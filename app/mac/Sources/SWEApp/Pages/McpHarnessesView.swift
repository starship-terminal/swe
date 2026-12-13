import SWECore
import SwiftUI

/// Which pane of the MCP servers page shows. The choice is remembered on
/// this Mac: the page opens on the control pane the first time, then on
/// the last pane used (docs/specs/G38-mcp-two-panes.md, Q6).
enum McpPane: String, CaseIterable {
    case harnesses, warpGate

    /// The key the page's earlier switch used, so a Mac that last showed
    /// Warp-Gate still opens there.
    static let defaultsKey = "mcpServersView"

    var title: String {
        switch self {
        case .harnesses: "Harnesses"
        case .warpGate: "Warp-Gate"
        }
    }

    /// The pane the page opens on: the last one used, and the control pane
    /// the first time, for the earlier "Per harness" choice or for a value
    /// this build does not know.
    static func stored(in defaults: UserDefaults = .standard) -> McpPane {
        defaults.string(forKey: defaultsKey) == McpPane.warpGate.rawValue ? .warpGate : .harnesses
    }

    func store(in defaults: UserDefaults = .standard) {
        defaults.set(rawValue, forKey: Self.defaultsKey)
    }
}

/// The control pane: which servers each harness is given. It draws values
/// alone, so every state can be laid out without an swe to ask
/// (`McpHarnessesLayoutTests`); `McpHarnessesView` feeds it and runs what
/// its switches ask for.
struct McpHarnessesPaneView: View {
    enum Load: Equatable {
        case loading
        case failed(String)
        case loaded
    }

    /// What the pane's controls do.
    struct Actions {
        /// A row's switch was flipped to this.
        var setOn: (McpHarnessRow, Bool) -> Void = { _, _ in }
        /// Opens the server sheet.
        var open: (McpServer) -> Void = { _ in }
        /// Opens the Add servers sheet for the selected harness.
        var add: () -> Void = {}
        /// The gateway line: goes to the gateway pane.
        var showGateway: () -> Void = {}
        var retry: () -> Void = {}
    }

    var load: Load
    var line: McpGatewayLine
    var rail: [McpRailItem]
    var board: McpHarnessBoard?
    @Binding var selected: String?
    /// The "Turned off, copy kept" group is open.
    @Binding var turnedOffOpen: Bool
    /// Servers whose switch is mid-flight.
    var busy: Set<String> = []
    /// A switch's failure, named under the list.
    var error: String?
    /// The folders in the servers folder each server runs from, by name.
    var folders: [String: [McpRepoServer]] = [:]
    var editor: CodeEditor?
    var actions: Actions

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    /// The page is too narrow for the rail beside the list.
    @State private var stacked = false
    @State private var showAllGiven = false
    /// The opened "Turned off" group shows every row, apart from Given's.
    @State private var showAllOff = false

    static let railWidth: CGFloat = 232
    /// Below this the rail sits over the list as wrapping buttons.
    static let sideBySideMin: CGFloat = 640
    private static let foldLimit = 20

    private var motion: Animation? { reduceMotion ? nil : .easeOut(duration: Theme.fadeDuration) }

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            McpGatewayLineView(line: line, loading: load == .loading, action: actions.showGateway)
            switch load {
            case .loading:
                McpHarnessesSkeleton(stacked: stacked)
            case .failed(let message):
                ErrorCard(message: message, actionTitle: "Retry", action: actions.retry)
            case .loaded:
                if rail.isEmpty {
                    EmptyCard(text: "swe reads no harness configs on this Mac yet.", icon: "powerplug")
                } else if stacked {
                    VStack(alignment: .leading, spacing: 16) {
                        railChips
                        detail
                    }
                } else {
                    HStack(alignment: .top, spacing: 16) {
                        railList.frame(width: Self.railWidth)
                        detail.frame(maxWidth: .infinity, alignment: .leading)
                    }
                }
            }
        }
        .onGeometryChange(for: Bool.self) { $0.size.width < Self.sideBySideMin } action: { stacked = $0 }
        .animation(motion, value: board)
        .animation(motion, value: selected)
        .animation(motion, value: turnedOffOpen)
        .animation(motion, value: busy)
    }

    // MARK: Rail

    private func select(_ harness: String) {
        selected = harness
        showAllGiven = false
        showAllOff = false
    }

    private var railList: some View {
        Strip(padded: false) {
            VStack(spacing: 2) {
                ForEach(rail) { item in
                    RailRow(selected: item.harness == selected, select: { select(item.harness) }) {
                        HarnessIcon(harness: item.harness, size: 16)
                        Text(HarnessMark(item.harness).name)
                            .font(Theme.bodySmall).lineLimit(1)
                        Spacer(minLength: 4)
                        Text("\(item.given)")
                            .font(Theme.caption).foregroundStyle(Theme.textMuted).monospacedDigit()
                            .accessibilityLabel("\(item.given) given")
                    }
                }
            }
            .padding(8)
        }
    }

    /// The rail in a narrow page: one button per harness, wrapping.
    private var railChips: some View {
        FlowLayout(spacing: 6, lineSpacing: 6) {
            ForEach(rail) { item in
                let on = item.harness == selected
                Button { select(item.harness) } label: {
                    HStack(spacing: 6) {
                        HarnessIcon(harness: item.harness, size: 14)
                        Text(HarnessMark(item.harness).name).lineLimit(1)
                        Text("\(item.given)").foregroundStyle(Theme.textMuted).monospacedDigit()
                    }
                    .font(Theme.control)
                    .foregroundStyle(on ? Theme.textPrimary : Theme.textSecondary)
                    .padding(.horizontal, 10)
                    .frame(height: Theme.controlHeight)
                    .background(on ? Theme.selected : .clear, in: .capsule)
                    .overlay(Capsule().strokeBorder(on ? Theme.borderStrong : Theme.border, lineWidth: 1))
                    .contentShape(.capsule)
                }
                .plainButton(cornerRadius: Theme.controlHeight / 2)
                .accessibilityAddTraits(on ? .isSelected : [])
                .accessibilityLabel("\(HarnessMark(item.harness).name), \(item.given) given")
            }
        }
    }

    // MARK: The selected harness

    @ViewBuilder private var detail: some View {
        if let board {
            VStack(alignment: .leading, spacing: 16) {
                header(board)
                if let note = board.gatewayNote {
                    Label(note, systemImage: "exclamationmark.triangle")
                        .font(Theme.caption).foregroundStyle(Theme.warningText)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if board.given.isEmpty {
                    EmptyCard(text: "No servers are given to \(HarnessMark(board.harness).name) yet.",
                              icon: "powerplug", actionTitle: "Add servers", action: actions.add)
                        .transition(.opacity)
                } else {
                    givenCard(board)
                }
                if !board.turnedOff.isEmpty { turnedOffGroup(board) }
                if let error {
                    Text(error).font(Theme.caption).foregroundStyle(Theme.dangerText)
                        .fixedSize(horizontal: false, vertical: true)
                        .transition(.opacity)
                }
                footer(board)
            }
            .id(board.harness)
            .transition(.opacity)
        }
    }

    private func header(_ board: McpHarnessBoard) -> some View {
        let name = HarnessMark(board.harness).name
        return HStack(alignment: .center, spacing: 12) {
            HarnessIcon(harness: board.harness, size: 24)
            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 8) {
                    Text(name).font(Theme.sectionTitle).tracking(-0.5)
                        .foregroundStyle(Theme.textPrimary).lineLimit(1)
                    if board.takesLocalOnly {
                        Badge(McpHarnessBoard.localOnlyReason)
                            .help("\(name) takes servers it launches with a command. A server at a URL cannot go in its config.")
                    }
                }
                Text(board.summary).font(Theme.caption).foregroundStyle(Theme.textSecondary)
            }
            Spacer(minLength: 8)
            Button("Add servers", systemImage: "plus", action: actions.add)
                .primaryButton()
                .fixedSize()
        }
    }

    /// The rows past `foldLimit` fold under an Expand row; `expanded` is the
    /// list's own state.
    private func rowList(_ rows: [McpHarnessRow], harness: String, expanded: Binding<Bool>) -> some View {
        let shown = RowFold.visible(rows, limit: Self.foldLimit, expanded: expanded.wrappedValue)
        return VStack(spacing: 0) {
            ForEach(Array(shown.enumerated()), id: \.element.id) { index, row in
                if index > 0 { Divider().overlay(Theme.rowDivider) }
                McpHarnessRowView(row: row, harness: harness, busy: busy.contains(row.id),
                                  folders: folders[row.server.name] ?? [], editor: editor,
                                  open: { actions.open(row.server) },
                                  setOn: { actions.setOn(row, $0) })
                    .transition(.opacity)
            }
            if RowFold.hiddenCount(total: rows.count, limit: Self.foldLimit) > 0 {
                Divider().overlay(Theme.rowDivider)
                ExpandRow(isExpanded: expanded.wrappedValue,
                          hidden: RowFold.hiddenCount(total: rows.count, limit: Self.foldLimit),
                          help: (expand: "Show every server", collapse: "Show only the first \(Self.foldLimit)"),
                          edge: .cardBottom) {
                    withAnimation(motion) { expanded.wrappedValue.toggle() }
                }
            }
        }
        .background(Theme.card, in: .rect(cornerRadius: Theme.cardRadius))
        .overlay(RoundedRectangle(cornerRadius: Theme.cardRadius).strokeBorder(Theme.border, lineWidth: 1))
        .clipShape(.rect(cornerRadius: Theme.cardRadius))
    }

    private func givenCard(_ board: McpHarnessBoard) -> some View {
        rowList(board.given, harness: board.harness, expanded: $showAllGiven)
    }

    private func turnedOffGroup(_ board: McpHarnessBoard) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Button {
                turnedOffOpen.toggle()
            } label: {
                HStack(spacing: 6) {
                    Image(systemName: "chevron.right")
                        .font(Theme.font(size: 10, weight: .semibold))
                        .rotationEffect(.degrees(turnedOffOpen ? 90 : 0))
                        .frame(width: 12)
                    Text("Turned off, copy kept · \(board.turnedOff.count)")
                        .font(Theme.control)
                }
                .foregroundStyle(Theme.textSecondary)
                .frame(minHeight: 28, alignment: .leading)
                .contentShape(.rect)
            }
            .plainButton(cornerRadius: Theme.smallRadius)
            .accessibilityValue(turnedOffOpen ? "shown" : "folded")
            .accessibilityHint(turnedOffOpen ? "Folds the list" : "Shows the list")
            if turnedOffOpen {
                rowList(board.turnedOff, harness: board.harness, expanded: $showAllOff)
                    .transition(.opacity)
            }
        }
    }

    private func footer(_ board: McpHarnessBoard) -> some View {
        HStack(spacing: 8) {
            Text(board.footer(name: HarnessMark(board.harness).name))
                .font(Theme.caption).foregroundStyle(Theme.textMuted)
            if !board.candidates.isEmpty {
                Button("Add servers", action: actions.add)
                    .buttonStyle(.plain)
                    .font(Theme.caption).foregroundStyle(Theme.link)
            }
        }
    }
}

/// One server in one harness's list: its logo, title, how it reaches the
/// harness, and the switch. The row opens the server sheet; the switch
/// gives the server to this harness alone or takes it away.
struct McpHarnessRowView: View {
    var row: McpHarnessRow
    var harness: String
    var busy: Bool
    var folders: [McpRepoServer] = []
    var editor: CodeEditor?
    var open: () -> Void
    var setOn: (Bool) -> Void

    @State private var hovering = false

    private var harnessName: String { HarnessMark(harness).name }

    private var switchTip: String {
        if let lock = row.lock { return lock }
        return row.isOn
            ? "Given to \(harnessName). Turn it off to take it out of its config; swe keeps the copy."
            : "Turned off for \(harnessName). Turn it on to give it back."
    }

    var body: some View {
        HStack(spacing: 10) {
            Button(action: open) {
                HStack(spacing: 12) {
                    WarpGateIcon(id: row.server.name, title: row.title, size: 28, icon: row.icon)
                    VStack(alignment: .leading, spacing: 2) {
                        HStack(spacing: 6) {
                            Text(row.title).font(Theme.rowTitle).foregroundStyle(Theme.textPrimary).lineLimit(1)
                            healthMark
                            if !row.server.secretsMissing.isEmpty {
                                Image(systemName: "exclamationmark.triangle")
                                    .font(Theme.font(size: 10))
                                    .foregroundStyle(Theme.warningText)
                                    .help("Needs a value for \(row.server.secretsMissing.joined(separator: ", "))")
                            }
                            if let tag = row.tag { tagChip(tag) }
                        }
                        Text(row.detail)
                            .font(Theme.caption).foregroundStyle(Theme.textMuted).lineLimit(1)
                    }
                    Spacer(minLength: 8)
                }
                .contentShape(.rect)
            }
            .plainButton(cornerRadius: Theme.smallRadius)
            .accessibilityLabel(accessibilityTitle)
            .accessibilityHint("Opens the server")
            if !folders.isEmpty {
                FolderActions(folders: folders, editor: editor)
            }
            Group {
                if busy {
                    ProgressView().controlSize(.mini).frame(width: 36, height: 20)
                } else {
                    Toggle(row.title, isOn: Binding(get: { row.isOn }, set: setOn))
                        .labelsHidden()
                        .toggleStyle(AccentSwitchStyle())
                        .disabled(row.lock != nil)
                }
            }
            .help(switchTip)
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 10)
        .background(hovering ? Theme.rowHover : .clear)
        .onHover { hovering = $0 }
    }

    private var accessibilityTitle: String {
        [row.title, row.detail, row.tag?.title].compactMap { $0 }.joined(separator: ", ")
    }

    /// What `Check health` found, once it has run.
    @ViewBuilder private var healthMark: some View {
        switch row.server.health {
        case "ok": StateArrow(kind: .green, label: "Healthy")
        case "error": StateArrow(kind: .red, label: "Failing").help(row.server.detail ?? "The probe is failing.")
        case nil: EmptyView()
        default: StateArrow(kind: .grey, label: "Not probed")
        }
    }

    private func tagChip(_ tag: McpRowTag) -> some View {
        HStack(spacing: 4) {
            Image(systemName: "exclamationmark.triangle").font(Theme.font(size: 9, weight: .bold))
            Text(tag.title).font(Theme.font(size: 11, weight: .medium)).lineLimit(1)
        }
        .foregroundStyle(Theme.warningText)
        .fixedSize()
        .padding(.horizontal, 7).padding(.vertical, 2)
        .background(Theme.warningText.opacity(0.12), in: .rect(cornerRadius: 5))
        .overlay(RoundedRectangle(cornerRadius: 5).strokeBorder(Theme.warningText.opacity(0.4), lineWidth: 1))
        .help(tag.hint)
    }
}

/// The one line above the rail: the gateway's state, how many services run
/// behind it, and its endpoint. It opens the gateway pane.
struct McpGatewayLineView: View {
    var line: McpGatewayLine
    var loading: Bool
    var action: () -> Void
    @State private var hovering = false

    var body: some View {
        Button(action: action) {
            HStack(spacing: 8) {
                if loading {
                    SkeletonBlock(width: 160, height: 12)
                } else {
                    StateArrow(kind: line.arrow)
                    Text(line.title).font(Theme.rowTitle).foregroundStyle(Theme.textPrimary).lineLimit(1)
                    if let state = line.state {
                        Text(state).font(Theme.caption).foregroundStyle(Theme.textSecondary).lineLimit(1)
                    }
                }
                Spacer(minLength: 8)
                if let endpoint = line.endpoint, !loading {
                    Text(endpoint)
                        .font(Theme.font(size: 12, design: .monospaced))
                        .foregroundStyle(Theme.textMuted).lineLimit(1).truncationMode(.middle)
                }
                Image(systemName: "chevron.right")
                    .font(Theme.font(size: 10, weight: .semibold))
                    .foregroundStyle(Theme.textMuted)
            }
            .padding(.horizontal, 12)
            .frame(height: 40)
            .background(hovering ? Theme.cardHover : Theme.card, in: .rect(cornerRadius: Theme.blockRadius))
            .overlay(RoundedRectangle(cornerRadius: Theme.blockRadius).strokeBorder(Theme.border, lineWidth: 1))
            .contentShape(.rect(cornerRadius: Theme.blockRadius))
        }
        .plainButton(cornerRadius: Theme.blockRadius)
        .onHover { hovering = $0 }
        .accessibilityLabel(loading ? "Warp-Gate, reading" : line.accessibility)
        .accessibilityHint("Opens the Warp-Gate view")
        .help("Open the Warp-Gate view")
    }
}

/// The pane's loading shape: the rail's rows and a list of server rows.
struct McpHarnessesSkeleton: View {
    var stacked = false

    var body: some View {
        let rows = VStack(spacing: 0) {
            ForEach(0..<6, id: \.self) { row in
                if row > 0 { Divider().overlay(Theme.rowDivider) }
                HStack(spacing: 12) {
                    SkeletonBlock(width: 28, height: 28, radius: Theme.controlRadius)
                    VStack(alignment: .leading, spacing: 4) {
                        SkeletonBlock(width: 130 - CGFloat(row % 3) * 22, height: 13)
                        SkeletonBlock(width: 160 - CGFloat(row % 2) * 40, height: 10)
                    }
                    Spacer(minLength: 8)
                    SkeletonBlock(width: 36, height: 20, radius: 10)
                }
                .padding(.horizontal, 12).padding(.vertical, 10)
            }
        }
        .background(Theme.card, in: .rect(cornerRadius: Theme.cardRadius))
        .overlay(RoundedRectangle(cornerRadius: Theme.cardRadius).strokeBorder(Theme.border, lineWidth: 1))
        let rail = Strip(padded: false) {
            VStack(spacing: 2) {
                ForEach(0..<6, id: \.self) { _ in
                    HStack(spacing: 8) {
                        SkeletonBlock(width: 16, height: 16, radius: 4)
                        SkeletonBlock(width: 96, height: 11)
                        Spacer(minLength: 4)
                        SkeletonBlock(width: 14, height: 10)
                    }
                    .padding(.horizontal, 8).frame(height: Theme.navRowHeight)
                }
            }
            .padding(8)
        }
        Group {
            if stacked {
                VStack(alignment: .leading, spacing: 16) { rail; rows }
            } else {
                HStack(alignment: .top, spacing: 16) {
                    rail.frame(width: McpHarnessesPaneView.railWidth)
                    rows
                }
            }
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(Text("Reading the configs"))
    }
}

// MARK: - The live pane

/// The control pane on the page: reads the inventory and the gateway from
/// the app's models and runs the switches through `swe mcp enable` and
/// `disable --for` for one harness and one server.
struct McpHarnessesView: View {
    @Environment(AppModel.self) private var app
    /// Opens the server sheet, which the page owns.
    var open: (McpServer) -> Void
    var showGateway: () -> Void

    @AppStorage("mcpControlHarness") private var storedHarness = ""
    @State private var turnedOffOpen = McpPaneDebug.turnedOffOpen
    @State private var busy: Set<String> = []
    @State private var error: String?
    @State private var addingTo: McpAddTarget?
    /// mcp.json's modification time that both the inventory and the
    /// gateway have been read after: the watcher skips a change at it.
    @State private var seenStamp: Date?
    /// The pane's own writes still running. The watcher leaves the changes
    /// they make to `ownWrite`, which reads once they are done.
    @State private var writing = 0

    private var model: McpModel { app.mcp }

    private var gateway: McpGatewayFacts { McpGatewayFacts(app.warpGate) }

    /// Runs one of the pane's writes (a switch, or Add in the sheet), then
    /// takes mcp.json's time and reads the inventory and the gateway after
    /// it. Both reads start after the time is taken, so they see every
    /// write up to it, a terminal's included, and the watcher skips the
    /// events the write raised instead of reading everything a second
    /// time. A change from outside that lands during the reads is read
    /// once more (`McpRereadAfterWrite`). A write that fails is read after
    /// too: it may have changed a file before it stopped. Neither read
    /// probes a server's health.
    private func ownWrite<T>(_ write: () async throws -> T) async throws -> T {
        writing += 1
        defer { writing -= 1 }
        let result: Result<T, any Error>
        do { result = .success(try await write()) } catch { result = .failure(error) }
        let moved = await McpRereadAfterWrite.run(stamp: Self.hubStamp, record: { seenStamp = $0 }) {
            await model.reload(swe: app.swe, for: app.swePath)
            await app.warpGate.load(swe: app.swe)
        }
        // A change from outside landed during the last read and its event
        // was skipped while the write ran: follow it as the watcher would.
        if moved { Task { await CommandActivity.background { await followChange() } } }
        return try result.get()
    }

    /// The watcher's read: the inventory and the gateway, when mcp.json's
    /// time is not the one last read after.
    private func followChange() async {
        let stamp = Self.hubStamp()
        guard stamp != seenStamp else { return }
        seenStamp = stamp
        await model.reload(swe: app.swe, for: app.swePath)
        await app.warpGate.load(swe: app.swe)
    }

    /// The folders in the servers folder, by the hub server that runs from one.
    private var folders: [String: [McpRepoServer]] {
        var byServer: [String: [McpRepoServer]] = [:]
        let inventory: [McpServer]
        if case .loaded(let loaded) = model.state { inventory = loaded.servers } else { inventory = [] }
        for case .server(let server, let found) in McpServerRepo.grouped(
            servers: inventory, folders: app.mcpRepo.servers, usageFrom: inventory).local where !found.isEmpty {
            byServer[server.name] = found
        }
        return byServer
    }

    /// `swe mcp enable` or `disable` for this one harness and server, then
    /// a reload so the row moves to where it now stands.
    private func setOn(_ row: McpHarnessRow, harness: String, on: Bool) async {
        error = nil
        busy.insert(row.id)
        defer { busy.remove(row.id) }
        do {
            let result = try await ownWrite {
                try await app.swe.mcpSetEnabled(on, server: row.server.name, in: [harness])
            }
            if !result.failedIn.isEmpty {
                error = "\(HarnessMark(harness).name): \(row.title) stayed \(on ? "off" : "on")"
            }
        } catch {
            self.error = "\(HarnessMark(harness).name): \(error.localizedDescription)"
        }
    }

    var body: some View {
        let facts = gateway
        let state = loaded(facts)
        McpHarnessesPaneView(
            load: state.load, line: McpGatewayLine.of(facts), rail: state.rail, board: state.board,
            selected: Binding(get: { state.selected }, set: { storedHarness = $0 ?? "" }),
            turnedOffOpen: $turnedOffOpen, busy: busy, error: error,
            folders: folders, editor: app.editor,
            actions: .init(
                setOn: { row, on in
                    guard let harness = state.selected else { return }
                    Task { await setOn(row, harness: harness, on: on) }
                },
                open: open,
                add: { addingTo = state.selected.map { McpAddTarget(harness: $0) } },
                showGateway: showGateway,
                retry: { Task { await model.reload(swe: app.swe, for: app.swePath) } }))
            .onChange(of: state.selected) { old, _ in
                // Not while the first read picks the harness.
                guard old != nil else { return }
                turnedOffOpen = false
                error = nil
            }
            .task { await openDebugSheet() }
            // A `swe mcp enable`, `disable` or `sync` in a terminal moves the
            // hub's mcp.json (the off lists live there) while the pane shows.
            // Nothing else under ~/.swe decides what it draws, and the
            // app's own reads write data/ and cache/, so only this follows.
            // A watcher: its reads hold no activity that keeps the Mac awake.
            .task {
                await CommandActivity.background {
                    let swe = AppHome.url().appending(path: ".swe")
                    seenStamp = Self.hubStamp()
                    for await _ in FolderChanges.stream(root: swe, matches: { $0 == "mcp.json" }) {
                        // A change the pane's own write made is read by
                        // `ownWrite`; any later one has a newer time.
                        guard writing == 0 else { continue }
                        await followChange()
                    }
                }
            }
            .cardSheet(item: $addingTo) { target in
                McpAddToHarnessSheet(harness: target.harness, showCatalogue: {
                    addingTo = nil
                    showGateway()
                }, openServer: { server in
                    addingTo = nil
                    open(server)
                }, enable: { server in
                    try await ownWrite { try await app.swe.mcpSetEnabled(true, server: server.name, in: [target.harness]) }
                })
            }
    }

    /// mcp.json's modification time, nil when there is none.
    private static func hubStamp() -> Date? {
        let url = AppHome.url().appending(path: ".swe/mcp.json")
        return (try? FileManager.default.attributesOfItem(atPath: url.path))?[.modificationDate] as? Date
    }

    /// Debug builds only: opens the Add servers sheet (`SWE_MCP_STATE=add`)
    /// once the list is read.
    private func openDebugSheet() async {
        guard McpPaneDebug.opensAdd else { return }
        for _ in 0..<300 {
            if let harness = loaded(gateway).selected {
                addingTo = McpAddTarget(harness: harness)
                return
            }
            try? await Task.sleep(for: .milliseconds(100))
        }
    }

    /// What the pane shows now, from the inventory and the gateway.
    private func loaded(_ facts: McpGatewayFacts) -> (load: McpHarnessesPaneView.Load, rail: [McpRailItem],
                                                     board: McpHarnessBoard?, selected: String?) {
        switch model.state {
        case .idle, .loading:
            return (.loading, [], nil, nil)
        case .failed(let message):
            return (.failed(message), [], nil, nil)
        case .loaded(let everything):
            // The gateway's own entry is the Warp-Gate view's to show.
            let servers = everything.withoutGatewayEntry.servers
            // A server with no `given_to` cannot be placed before the
            // gateway has answered: show the loading state, not a guess.
            if facts.waits(for: servers) { return (.loading, [], nil, nil) }
            let rail = McpHarnessBoard.rail(harnesses: everything.harnesses, servers: servers,
                                            order: app.providers.rows.map(\.provider.id), gateway: facts)
            let selected = rail.contains { $0.harness == storedHarness } ? storedHarness : rail.first?.harness
            let board = selected.map { McpHarnessBoard.make(servers: servers, harness: $0, gateway: facts) }
            return (.loaded, rail, board, selected)
        }
    }
}

/// The harness the Add servers sheet is open for.
struct McpAddTarget: Identifiable, Equatable {
    var harness: String
    var id: String { harness }
}

/// Debug builds only: the state `SWE_MCP_STATE` names, comma separated, so a
/// screenshot can reach a state that needs a click. The harness comes from
/// the `-mcpControlHarness` default.
/// - `off`: the "Turned off, copy kept" group is open.
/// - `add`: the Add servers sheet is open for the selected harness.
/// - `query:text` and `category:dev`: the sheet's search and tab.
///
/// A release build ignores it.
enum McpPaneDebug {
    static var parts: [String: String] {
        #if DEBUG
        let raw = ProcessInfo.processInfo.environment["SWE_MCP_STATE"] ?? ""
        var parts: [String: String] = [:]
        for piece in raw.split(separator: ",") {
            let pair = piece.split(separator: ":", maxSplits: 1, omittingEmptySubsequences: false).map(String.init)
            guard let key = pair.first, !key.isEmpty else { continue }
            parts[key] = pair.count > 1 ? pair[1] : ""
        }
        return parts
        #else
        return [:]
        #endif
    }

    static var turnedOffOpen: Bool { parts["off"] != nil }
    static var opensAdd: Bool { parts["add"] != nil }
    static var query: String { parts["query"] ?? "" }
    static var category: WarpGateCategory? { parts["category"].flatMap(WarpGateCategory.init(rawValue:)) }
}
