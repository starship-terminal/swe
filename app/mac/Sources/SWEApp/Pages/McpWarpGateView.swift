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

    /// The view the page opens on: the last one used, and Per harness
    /// the first time or for a value this build does not know.
    static func stored(in defaults: UserDefaults = .standard) -> McpPageView {
        defaults.string(forKey: defaultsKey).flatMap(McpPageView.init) ?? .perHarness
    }

    func store(in defaults: UserDefaults = .standard) {
        defaults.set(rawValue, forKey: Self.defaultsKey)
    }
}

/// The gateway pane of the MCP servers page: the strip (the switch, the
/// endpoint and one button per harness), the tools row, the services that
/// run on this machine (Local), the ones reached at a URL (Remote), and the
/// servers that stay as each harness's own copy. It reads
/// `swe mcp gateway status` and `services`, and changes things only
/// through swe (docs/specs/G38-mcp-two-panes.md, docs/specs/G25-warp-gate-page.md).
struct McpWarpGateView: View {
    @Environment(AppModel.self) private var app
    var model: WarpGateModel
    /// Goes to the Per harness view.
    var showPerHarness: () -> Void
    /// Opens a server's sheet from an Own copies row, by hub id. Without
    /// it the row goes to the Per harness view.
    var openServer: ((String) -> Void)? = nil

    @State private var query = ""
    @State private var category: WarpGateCategory?
    @State private var signIn: WarpGateSignInFilter = .any
    @State private var choosingMode = false
    @State private var change: WarpGateChange?
    @State private var selected: WarpGateService?
    @State private var addingCustom = false
    /// Why a catalogue entry could not be added, by id: warp-gate's words,
    /// which name the step that failed and the log file.
    @State private var addErrors: [String: String] = [:]
    /// What an On switch could not do, or has to say, by service id.
    @State private var rowErrors: [String: String] = [:]
    @State private var rowNotes: [String: String] = [:]
    /// What a harness button's connect or disconnect could not do, and what
    /// it left out for a key with no value.
    @State private var harnessFailure: String?
    @State private var harnessNotice: String?
    /// The catalogue entries being added now, by id.
    @State private var adding: Set<String> = []

    /// Adds a catalogue entry (a clone and a build, which can take
    /// minutes), then shows the preview of the sync that hands it to the
    /// harnesses.
    ///
    /// An entry warp-gate signs in to ("Sign in") is added without the
    /// sign-in, then its sheet opens and runs it, so its steps show there;
    /// the sync that hands it out is previewed once it is signed in.
    private func addBuiltin(_ entry: WarpGateCatalogueEntry) async {
        addErrors[entry.id] = nil
        adding.insert(entry.id)
        defer { adding.remove(entry.id) }
        let signsIn = WarpGateCatalogueLine.of(entry).signsIn
        do {
            let result = try await model.add(entry.id, title: entry.title, noSignIn: signsIn, swe: app.swe)
            await app.mcp.load(swe: app.swe, for: app.swePath)
            if signsIn {
                // The new row, or one standing in for it when the list
                // could not be read again: the sign-in runs either way.
                let row = model.services?.services.first { $0.id == entry.id }
                    ?? WarpGateService(id: entry.id, title: entry.title, category: entry.category,
                                       source: "builtin", signedIn: false, kind: entry.kind, auth: entry.auth,
                                       developer: entry.developer, homepage: entry.homepage)
                open(row, signingIn: true)
            } else if result.sync != nil {
                change = .syncService(service: entry.id, title: entry.title)
            }
        } catch {
            addErrors[entry.id] = error.localizedDescription
        }
    }

    /// A service's On switch on its row. Where harness files have to swap
    /// an entry the sync preview comes first and nothing changes until it
    /// is confirmed; elsewhere only the hub flag changes. The same rule as
    /// the switch in the service's sheet.
    private func setOn(_ service: WarpGateService, _ on: Bool) async {
        rowErrors[service.id] = nil
        rowNotes[service.id] = nil
        guard let enabled = model.status?.enabled else {
            rowErrors[service.id] = "Warp-Gate's state could not be read. Refresh and try again."
            return
        }
        let missing = service.missingKeys
        switch WarpGateShareStep.of(enabled: enabled, turningOn: on, missingKeys: missing) {
        case .preview:
            previewIfFree(on ? .share(service: service.id, title: service.title)
                             : .unshare(service: service.id, title: service.title))
        case .direct:
            do {
                try await model.setShared(service.id, on: on, swe: app.swe)
                await app.mcp.load(swe: app.swe, for: app.swePath)
                // Turned off with a key missing: say where it is now.
                if enabled && !on && !missing.isEmpty {
                    rowNotes[service.id] = WarpGateShareStep.offNote(missingKeys: missing)
                }
            } catch {
                rowErrors[service.id] = error.localizedDescription
            }
        }
    }

    /// A harness button's click: connect it to the one entry, or take the
    /// entry away. Only in `single` mode, which is the only time the file
    /// holds it.
    private func setConnected(_ harness: String, _ on: Bool) async {
        harnessFailure = nil
        harnessNotice = nil
        do {
            harnessNotice = try await model.connect(harness, on: on, swe: app.swe)
        } catch {
            harnessFailure = error.localizedDescription
        }
        await app.mcp.load(swe: app.swe, for: app.swePath)
    }

    /// Opens a service's sheet; with `signingIn`, also runs its sign-in,
    /// which the sheet follows. The run is the model's, so it goes on if
    /// the sheet closes. A service just added owes the sync that hands it
    /// out: its preview opens once it is signed in.
    /// A preview the app opens by itself waits for one already open, and
    /// never replaces it: the strip still offers it afterwards.
    private func previewIfFree(_ owed: WarpGateChange) {
        if change == nil { change = owed }
    }

    private func open(_ service: WarpGateService, signingIn start: Bool = false) {
        selected = service
        // One sign-in at a time; the row's button waits too, so this is
        // only a guard: the sheet opens with nothing started or refused.
        guard start, model.signingIn == nil else { return }
        let id = service.id
        Task {
            // The model holds the request, not this view: the view showing
            // when the sign-in ends opens the preview.
            if await model.signIn(id, swe: app.swe) == .signedIn { model.previewAfterSignIn = id }
        }
        WarpGateDebug.signInStarted(id, model: model)
    }

    /// The owed sync's preview for a service just signed in, if its debt
    /// is still there and no other preview is open.
    private func takePreviewAfterSignIn() {
        guard let id = model.previewAfterSignIn else { return }
        model.previewAfterSignIn = nil
        if let owed = model.owed, owed.service == id { previewIfFree(owed) }
    }

    /// Whether each hub entry is a URL, by name, from the server list the
    /// page already loads.
    private var hubRemote: [String: Bool] {
        guard case .loaded(let inventory) = app.mcp.state else { return [:] }
        return Dictionary(inventory.servers.map { ($0.name, $0.isRemote(from: McpServer.hubSource)) }, uniquingKeysWith: { first, _ in first })
    }

    var body: some View {
        WarpGateBoardView(
            phase: model.phase, status: model.status, services: model.services,
            loading: model.loading, servicesError: model.servicesError,
            applying: model.isWriting, connecting: model.connecting, syncOwed: model.syncOwed, signingIn: model.signingIn != nil, owedNote: model.owed?.owedNote,
            adding: adding, addErrors: addErrors, rowErrors: rowErrors, rowNotes: rowNotes,
            harnessFailure: harnessFailure, harnessNotice: harnessNotice,
            hubRemote: hubRemote, query: $query, category: $category,
            signIn: $signIn, unfolded: WarpGateDebug.unfolds, ownCopiesUnfolded: WarpGateDebug.unfoldsOwnCopies,
            actions: WarpGateBoardView.Actions(
                setOn: { change = $0 ? .turnOn : .turnOff },
                finishSync: { change = .finishSync },
                retry: { Task { await model.load(swe: app.swe) } },
                chooseMode: { choosingMode = true },
                addCustom: { addingCustom = true },
                showPerHarness: showPerHarness,
                open: { open($0) },
                add: { await addBuiltin($0) },
                signIn: { open($0, signingIn: true) },
                setServiceOn: { service, on in Task { await setOn(service, on) } },
                setConnected: { harness, on in Task { await setConnected(harness, on) } },
                openServer: openServer))
        // The page reads the model when it appears, for both views.
        .cardSheet(isPresented: $choosingMode) {
            WarpGateConnectSheet(model: model) { change = $0 }
        }
        .cardSheet(item: $selected) { service in
            WarpGateServiceSheet(initial: service, model: model) { change = $0 }
        }
        .cardSheet(isPresented: $addingCustom) {
            WarpGateAddCustomSheet(model: model) { name in
                change = .syncService(service: name, title: name)
            }
        }
        // Modal: once confirm is pressed the sheet stays until the change
        // and its sync are over, so their result is never lost.
        .cardSheet(item: $change, modal: true) { WarpGateChangeSheet(change: $0, model: model) }
        .onChange(of: model.previewAfterSignIn, initial: true) { takePreviewAfterSignIn() }
        .background { if WarpGateDebug.scrollsToBottom && WarpGateDebug.sheet == nil { WarpGateDebugScroll() } }
        .task { await openDebugState() }
    }

    /// Debug builds only: the state `SWE_WG_STATE` names (`WarpGateDebug`).
    private func openDebugState() async {
        if let filter = WarpGateDebug.filter { signIn = filter }
        if let text = WarpGateDebug.query { query = text }
        if WarpGateDebug.opensModeSheet { choosingMode = true }
        for id in WarpGateDebug.adds {
            Task {
                for _ in 0..<300 {
                    if let entry = model.services?.catalogue.first(where: { $0.id == id }) {
                        await addBuiltin(entry)
                        return
                    }
                    try? await Task.sleep(for: .milliseconds(100))
                }
            }
        }
        guard let (id, start) = WarpGateDebug.sheet else { return }
        for _ in 0..<300 {
            if let row = model.services?.services.first(where: { $0.id == id }) {
                open(row, signingIn: start)
                return
            }
            try? await Task.sleep(for: .milliseconds(100))
        }
    }
}

/// The view's regions, drawn from values alone so each state can be laid
/// out without an swe to ask.
struct WarpGateBoardView: View {
    /// What the view's controls do.
    struct Actions {
        /// The strip's switch was flipped to this.
        var setOn: (Bool) -> Void = { _ in }
        /// Opens the preview of the sync an earlier change still owes.
        var finishSync: () -> Void = {}
        var retry: () -> Void = {}
        /// Opens the sheet with the mode control.
        var chooseMode: () -> Void = {}
        var addCustom: () -> Void = {}
        var showPerHarness: () -> Void = {}
        /// Opens a service's sheet; nil leaves the rows plain.
        var open: ((WarpGateService) -> Void)? = nil
        /// Adds a catalogue entry and returns what went wrong, if anything;
        /// nil leaves every entry reading "Set up by hand".
        var add: ((WarpGateCatalogueEntry) async -> Void)? = nil
        /// Opens a service's sheet and runs its sign-in: a row's
        /// "Sign in". nil leaves the row without the button.
        var signIn: ((WarpGateService) -> Void)? = nil
        /// A row's On switch was flipped to this; nil leaves the switch
        /// disabled.
        var setServiceOn: ((WarpGateService, Bool) -> Void)? = nil
        /// A harness button was clicked: connect it (true) or disconnect
        /// it (false); nil leaves the buttons as pictures.
        var setConnected: ((String, Bool) -> Void)? = nil
        /// Opens an Own copies row's server sheet by hub id; nil goes to
        /// the Per harness view instead.
        var openServer: ((String) -> Void)? = nil
    }

    var phase: WarpGatePhase
    var status: WarpGateStatus?
    var services: WarpGateServices?
    var loading: Bool
    var servicesError: String?
    /// A change is being made: the switches wait for it.
    var applying = false
    /// The harness whose connect or disconnect is running.
    var connecting: String?
    /// A change's sync did not finish: the strip offers to finish it.
    var syncOwed = false
    /// A sign-in runs: a catalogue entry that signs in waits for it.
    var signingIn = false
    /// The strip's line for the sync owed; nil for the usual one.
    var owedNote: String?
    /// Catalogue entries being added now, by id.
    var adding: Set<String> = []
    /// Catalogue entries whose add failed, with warp-gate's reason.
    var addErrors: [String: String] = [:]
    /// What a row's On switch could not do, and what it says, by service id.
    var rowErrors: [String: String] = [:]
    var rowNotes: [String: String] = [:]
    /// What a harness button's click could not do, and what it left out.
    var harnessFailure: String?
    var harnessNotice: String?
    /// Whether each hub entry is a URL, by name.
    var hubRemote: [String: Bool] = [:]
    @Binding var query: String
    @Binding var category: WarpGateCategory?
    /// The "Sign-in" dropdown beside the search field.
    var signIn: Binding<WarpGateSignInFilter> = .constant(.any)
    var actions: Actions
    /// Sections already unfolded, for a layout test or a screenshot.
    @State private var unfolded: Set<WarpGateSide>
    /// Own copies, unfolded.
    @State private var ownUnfolded: Bool

    init(phase: WarpGatePhase, status: WarpGateStatus?, services: WarpGateServices?, loading: Bool,
         servicesError: String?, applying: Bool = false, connecting: String? = nil, syncOwed: Bool = false,
         signingIn: Bool = false,
         owedNote: String? = nil, adding: Set<String> = [], addErrors: [String: String] = [:], rowErrors: [String: String] = [:],
         rowNotes: [String: String] = [:], harnessFailure: String? = nil, harnessNotice: String? = nil,
         hubRemote: [String: Bool] = [:], query: Binding<String>, category: Binding<WarpGateCategory?>,
         signIn: Binding<WarpGateSignInFilter> = .constant(.any), unfolded: Set<WarpGateSide> = [], ownCopiesUnfolded: Bool = false,
         actions: Actions) {
        self.phase = phase
        self.status = status
        self.services = services
        self.loading = loading
        self.servicesError = servicesError
        self.applying = applying
        self.connecting = connecting
        self.syncOwed = syncOwed
        self.signingIn = signingIn
        self.owedNote = owedNote
        self.adding = adding
        self.addErrors = addErrors
        self.rowErrors = rowErrors
        self.rowNotes = rowNotes
        self.harnessFailure = harnessFailure
        self.harnessNotice = harnessNotice
        self.hubRemote = hubRemote
        self._query = query
        self._category = category
        self.signIn = signIn
        self._unfolded = State(initialValue: unfolded)
        self._ownUnfolded = State(initialValue: ownCopiesUnfolded)
        self.actions = actions
    }

    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    private static let placeholderRows = 6

    private var motion: Animation? { reduceMotion ? nil : .easeOut(duration: Theme.fadeDuration) }

    private var board: WarpGateBoard? {
        services.map { WarpGateBoard.make($0, category: category, query: query, signIn: signIn.wrappedValue) }
    }

    private var filtering: Bool {
        category != nil || signIn.wrappedValue != .any || !query.trimmingCharacters(in: .whitespaces).isEmpty
    }

    /// With the switch off nothing runs through the gate, so the rows
    /// read as what would be there.
    private var dimmed: Bool { phase == .off }

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            WarpGateStrip(phase: phase, status: status, connections: services?.connected,
                          connectionsMode: services?.mode, connectionsFresh: servicesError == nil,
                          connectedSummary: services.map { $0.connectedSummary(enabled: status?.enabled ?? false) },
                          applying: applying, connecting: connecting, syncOwed: syncOwed, owedNote: owedNote,
                          harnessFailure: harnessFailure, harnessNotice: harnessNotice, actions: actions)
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
        .animation(motion, value: servicesError)
        .animation(motion, value: addErrors)
        .animation(motion, value: adding)
        .animation(motion, value: rowErrors)
        .animation(motion, value: rowNotes)
        .animation(motion, value: unfolded)
        .animation(motion, value: ownUnfolded)
    }

    @ViewBuilder private var listing: some View {
        toolsRow
        if let servicesError {
            ErrorCard(message: servicesError, actionTitle: "Retry", action: actions.retry)
        }
        if let board {
            if board.isEmpty {
                noMatch(board)
            } else {
                let sections = board.sections(hubRemote: hubRemote)
                Group {
                    if board.on.isEmpty && !filtering { invitation }
                    ForEach(WarpGateSide.allCases) { side in
                        if !sections.rows(side).isEmpty { section(side, sections.rows(side)) }
                    }
                }
                .opacity(dimmed ? 0.5 : 1)
                .disabled(dimmed)
                if !sections.ownCopies.isEmpty { ownCopies(sections.ownCopies) }
            }
            Text("\(board.shown) of \(board.total)")
                .font(Theme.caption).foregroundStyle(Theme.textMuted).monospacedDigit()
        } else if loading {
            placeholders
        }
    }

    /// Search, the sign-in filter and Add custom service, then the
    /// category tabs.
    @ViewBuilder private var toolsRow: some View {
        HStack(spacing: 10) {
            SearchField(prompt: "Search services", text: $query)
            SelectMenu(options: WarpGateSignInFilter.allCases.map { ($0, $0.title) }, selection: signIn, width: 168)
                .accessibilityLabel("Sign-in")
                .help("Show services by how they sign in")
            Button { actions.addCustom() } label: {
                HStack(spacing: 6) {
                    Image(systemName: "plus")
                    Text("Add custom service")
                    Badge("Beta")
                }
            }
            .secondaryButton()
            .fixedSize()
            .help("Add a server of your own to the hub")
            .accessibilityLabel("Add custom service, beta")
        }
        Tabs(options: [(WarpGateCategory?.none, "All")] + WarpGateCategory.allCases.map { (.some($0), $0.title) },
             selection: $category, style: .segmented, onPanel: true)
    }

    /// "No services match" under a filter; an empty hub and catalogue
    /// otherwise.
    @ViewBuilder private func noMatch(_ board: WarpGateBoard) -> some View {
        if filtering {
            EmptyCard(text: "No services match", icon: "magnifyingglass", actionTitle: "Clear") {
                query = ""
                category = nil
                signIn.wrappedValue = .any
            }
        } else {
            EmptyCard(text: "No services in the hub or the catalogue yet.", icon: "square.grid.2x2")
        }
    }

    private var invitation: some View {
        Card {
            Label(actions.open == nil
                  ? "No services are on yet. The lists below show what can be."
                  : "No services are on yet. Turn one on from the lists below.",
                  systemImage: "square.grid.2x2")
                .font(Theme.bodySmall).foregroundStyle(Theme.textSecondary)
        }
    }

    private func sectionTitle(_ title: String, count: Int, note: String) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 6) {
            Text(title).font(Theme.cardTitle).foregroundStyle(Theme.textPrimary)
            Text("\(count)").font(Theme.caption).foregroundStyle(Theme.textMuted).monospacedDigit()
            Spacer(minLength: 8)
            Text(note).font(Theme.caption).foregroundStyle(Theme.textMuted).lineLimit(1)
        }
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(.isHeader)
    }

    /// One section: its title, then ruled rows (a hairline between each,
    /// no cards), folding after ten.
    @ViewBuilder private func section(_ side: WarpGateSide, _ rows: [WarpGateRow]) -> some View {
        let open = unfolded.contains(side)
        let (shown, hidden) = WarpGateSections.fold(rows, expanded: open, filtering: filtering)
        VStack(alignment: .leading, spacing: 6) {
            sectionTitle(side.title, count: rows.count,
                         note: side == .local ? "Started on this Mac" : "Reached at a URL")
            VStack(alignment: .leading, spacing: 0) {
                Divider().overlay(Theme.rowDivider)
                ForEach(shown) { row in
                    rowView(row, side)
                        .transition(.opacity)
                    Divider().overlay(Theme.rowDivider)
                }
            }
            if hidden > 0 {
                foldButton("Show \(hidden) more", icon: "chevron.down") { unfolded.insert(side) }
            } else if open && !filtering && rows.count > WarpGateSections.foldAfter {
                foldButton("Show fewer", icon: "chevron.up") { unfolded.remove(side) }
            }
        }
    }

    private func foldButton(_ title: String, icon: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Label(title, systemImage: icon)
                .font(Theme.caption).foregroundStyle(Theme.link)
        }
        .buttonStyle(.plain)
        .focusRing(cornerRadius: Theme.controlRadius)
        .padding(.top, 2)
        .accessibilityLabel(title)
    }

    @ViewBuilder private func rowView(_ row: WarpGateRow, _ side: WarpGateSide) -> some View {
        switch row.kind {
        case .service(let service):
            VStack(alignment: .leading, spacing: 4) {
                WarpGateServiceRow(service: service, open: actions.open.map { open in { open(service) } },
                                   signIn: actions.signIn.map { signIn in { signIn(service) } },
                                   signInWaits: signingIn,
                                   setOn: actions.setServiceOn.map { set in { set(service, $0) } },
                                   switchWaits: applying)
                if let note = rowNotes[service.id],
                   WarpGateShareStep.offNoteApplies(on: service.on, missingKeys: service.missingKeys) {
                    Text(note).font(Theme.caption).foregroundStyle(Theme.warningText)
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(.leading, WarpGateServiceRow.textInset).padding(.bottom, 6)
                        .transition(.opacity)
                }
                if let error = rowErrors[service.id] {
                    Text("\(service.title) could not be changed. \(error)")
                        .font(Theme.caption).foregroundStyle(Theme.dangerText)
                        .fixedSize(horizontal: false, vertical: true)
                        .textSelection(.enabled)
                        .padding(.leading, WarpGateServiceRow.textInset).padding(.bottom, 6)
                        .transition(.opacity)
                }
            }
        case .entry(let entry):
            VStack(alignment: .leading, spacing: 4) {
                catalogueRow(entry, side)
                if let error = addErrors[entry.id] {
                    Text("\(entry.title) could not be added. \(error)")
                        .font(Theme.caption).foregroundStyle(Theme.dangerText)
                        .fixedSize(horizontal: false, vertical: true)
                        .textSelection(.enabled)
                        .padding(.leading, WarpGateServiceRow.textInset).padding(.bottom, 6)
                        .transition(.opacity)
                }
            }
        }
    }

    /// A catalogue entry not in the hub: an Install icon button under Local
    /// or a Connect one under Remote when swe can pull and build it (or, for
    /// one warp-gate signs in to, add it and sign in), else the reason it
    /// cannot be added. A hosted entry's line names its developer and how it
    /// signs in.
    private func catalogueRow(_ entry: WarpGateCatalogueEntry, _ side: WarpGateSide) -> some View {
        let add = entry.addable ? actions.add : nil
        let line = WarpGateCatalogueLine.of(entry)
        // Adding one that signs in while another sign-in runs would leave
        // it in the hub with no sign-in: it waits instead.
        let signInWaits = add != nil && line.signsIn && signingIn
        // One change at a time: another entry's add, or any change running.
        let otherRuns = applying && !adding.contains(entry.id)
        let word = side.addWord
        return HStack(spacing: 12) {
            WarpGateIcon(id: entry.id, title: entry.title, icon: entry.icon)
            VStack(alignment: .leading, spacing: 2) {
                Text(entry.title).font(Theme.rowTitle).foregroundStyle(Theme.textPrimary).lineLimit(1)
                Text(line.detail).font(Theme.caption).foregroundStyle(Theme.textMuted).lineLimit(1)
            }
            Spacer(minLength: 8)
            if let add {
                RowIconButton(systemImage: side == .local ? "arrow.down.to.line" : "powerplug",
                              label: "\(word) \(entry.title)",
                              help: side == .local
                                  ? "Install \(entry.title): pull and build it, then put it behind Warp-Gate"
                                  : (line.signsIn ? "Connect \(entry.title) and sign in"
                                                  : "Connect \(entry.title) and put it behind Warp-Gate"),
                              working: "Adding",
                              waits: signInWaits ? "Another sign-in is running. Try again when it is done."
                                  : otherRuns ? "Another change is running. Try again when it is done." : nil,
                              busy: adding.contains(entry.id)) {
                    await add(entry)
                }
            } else {
                Text(WarpGate.reason(entry.addable ? "manual" : entry.whyNot ?? "manual"))
                    .font(Theme.caption).foregroundStyle(Theme.textMuted).lineLimit(1)
            }
        }
        .padding(.horizontal, WarpGateServiceRow.padding)
        .frame(height: WarpGateServiceRow.height)
        .accessibilityElement(children: add == nil ? .ignore : .contain)
        .accessibilityLabel(add == nil
            ? "\(entry.title), \(WarpGate.reason(entry.addable ? "manual" : entry.whyNot ?? "manual"))"
            : "\(entry.title), \(line.detail)")
    }

    /// Servers that cannot go behind the gate, each with its reason. A row
    /// opens the server's sheet.
    private func ownCopies(_ services: [WarpGateService]) -> some View {
        let rows = services.map { WarpGateRow(kind: .service($0)) }
        let (shown, hidden) = WarpGateSections.fold(rows, expanded: ownUnfolded, filtering: filtering)
        return VStack(alignment: .leading, spacing: 6) {
            sectionTitle("Own copies", count: services.count, note: "Not behind the gate")
            VStack(alignment: .leading, spacing: 0) {
                Divider().overlay(Theme.rowDivider)
                ForEach(shown) { row in
                    if case .service(let service) = row.kind {
                        WarpGateOwnCopyRow(service: service) {
                            if let open = actions.openServer { open(service.id) } else { actions.showPerHarness() }
                        }
                        .transition(.opacity)
                        Divider().overlay(Theme.rowDivider)
                    }
                }
            }
            if hidden > 0 {
                foldButton("Show \(hidden) more", icon: "chevron.down") { ownUnfolded = true }
            } else if ownUnfolded && !filtering && services.count > WarpGateSections.foldAfter {
                foldButton("Show fewer", icon: "chevron.up") { ownUnfolded = false }
            }
        }
    }

    /// Ruled rows laid out like the real ones while the first read is out.
    private var placeholders: some View {
        VStack(alignment: .leading, spacing: 10) {
            SkeletonBlock(width: 60, height: 14)
            VStack(alignment: .leading, spacing: 0) {
                Divider().overlay(Theme.rowDivider)
                ForEach(0..<Self.placeholderRows, id: \.self) { _ in
                    HStack(spacing: 12) {
                        SkeletonBlock(width: WarpGateServiceRow.iconSize, height: WarpGateServiceRow.iconSize)
                        VStack(alignment: .leading, spacing: 6) {
                            SkeletonBlock(width: 120, height: 12)
                            SkeletonBlock(width: 180, height: 10)
                        }
                        Spacer(minLength: 8)
                        SkeletonBlock(width: 56, height: 10)
                    }
                    .padding(.horizontal, WarpGateServiceRow.padding)
                    .frame(height: WarpGateServiceRow.height)
                    Divider().overlay(Theme.rowDivider)
                }
            }
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Reading the services")
    }
}

/// The strip: the switch, the endpoint and the mode control, one button per
/// harness, and under them one line for a state that needs saying.
struct WarpGateStrip: View {
    var phase: WarpGatePhase
    var status: WarpGateStatus?
    /// One row per harness a hub sync writes to; nil until the services
    /// are read.
    var connections: [WarpGateConnection]?
    /// The mode the services read reported, which the rows belong to.
    var connectionsMode: String?
    /// The rows are from a services read that went through. After a failed
    /// read the model keeps the last rows, which may be from another mode,
    /// so the buttons only show them and click nothing until Retry reads.
    var connectionsFresh = true
    /// "2 connected"; nil until the services are read.
    var connectedSummary: String?
    /// A change is being made and synced.
    var applying = false
    /// The harness whose connect or disconnect is running.
    var connecting: String?
    /// A change's sync did not finish.
    var syncOwed = false
    /// What is owed, in the strip's words; nil for a sync that stopped.
    var owedNote: String?
    /// What a harness button's click could not do, and what it left out.
    var harnessFailure: String?
    var harnessNotice: String?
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

    /// Whether harness files hold the one entry. The connection rows come
    /// from the services read, so its mode decides, as it does for the
    /// summary beside them; the status read's mode stands in before it.
    private var single: Bool {
        let enabled = status?.enabled ?? false
        if connections != nil { return enabled && connectionsMode == WarpGate.single }
        return enabled && status?.mode == WarpGate.single
    }

    var body: some View {
        Strip {
            HStack(spacing: 12) {
                Toggle("Warp-Gate", isOn: Binding(get: { phase.switchOn }, set: { actions.setOn($0) }))
                    .labelsHidden()
                    .toggleStyle(AccentSwitchStyle())
                    .disabled(!switchable || applying)
                Text("Warp-Gate").font(Theme.rowTitle).foregroundStyle(Theme.textPrimary)
                WarpGateCode(endpoint)
                    .accessibilityLabel("Endpoint \(endpoint)")
                Spacer(minLength: 8)
                if let connectedSummary, switchable {
                    Text(connectedSummary).font(Theme.caption).foregroundStyle(Theme.textMuted).monospacedDigit()
                }
                Button("Mode", systemImage: "slider.horizontal.3") { actions.chooseMode() }
                    .secondaryButton()
                    .disabled(!switchable || connectedSummary == nil)
                    .help("Choose one entry per service or one entry per harness")
                    .accessibilityHint("Choose one entry per service or one entry per harness")
            }
            if switchable, let connections, !connections.isEmpty {
                harnessButtons(connections)
            }
            note
            if let harnessNotice {
                Text(harnessNotice).font(Theme.caption).foregroundStyle(Theme.warningText)
                    .fixedSize(horizontal: false, vertical: true)
                    .transition(.opacity)
            }
            if let harnessFailure {
                Text(harnessFailure).font(Theme.caption).foregroundStyle(Theme.dangerText)
                    .fixedSize(horizontal: false, vertical: true)
                    .textSelection(.enabled)
                    .transition(.opacity)
            }
            if syncOwed {
                HStack(spacing: 8) {
                    StateArrow(kind: .yellow)
                    Text(owedNote ?? WarpGateChange.finishSync.owedNote)
                        .font(Theme.caption).foregroundStyle(Theme.textSecondary)
                    Button("Finish the sync") { actions.finishSync() }
                        .buttonStyle(.plain)
                        .font(Theme.caption).foregroundStyle(Theme.link)
                        .disabled(applying)
                }
                .transition(.opacity)
            }
        }
    }

    /// One small button per harness, in swe's order: its logo, with a ring
    /// and a green arrow when it goes through the gate.
    private func harnessButtons(_ connections: [WarpGateConnection]) -> some View {
        HStack(spacing: 6) {
            Text("Harnesses").font(Theme.caption).foregroundStyle(Theme.textMuted)
                .padding(.trailing, 4)
            ForEach(connections) { row in
                WarpGateHarnessButtonView(
                    button: .of(row, single: single),
                    click: connectionsFresh ? actions.setConnected : nil,
                    write: !connectionsFresh ? .unavailable
                        : connecting == row.harness ? .inFlight : (applying ? .waiting : .idle))
            }
            Spacer(minLength: 0)
        }
        .accessibilityElement(children: .contain)
        .accessibilityLabel("Harnesses and whether they go through Warp-Gate")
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

/// One harness in the strip: a 28pt square with its logo. It rings in the
/// text colour with a green arrow when it goes through the gate, reads
/// muted when it does not, and is dimmed when it cannot. The hover tip
/// names the harness and its state; VoiceOver reads the same.
struct WarpGateHarnessButtonView: View {
    static let size: CGFloat = 28

    var button: WarpGateHarnessButton
    /// Called with the harness and the state a click asks for; nil makes
    /// the button a picture.
    var click: ((String, Bool) -> Void)?
    /// Another change runs (the button is disabled and says so), or this
    /// harness's own connect or disconnect does (a spinner).
    var write: WarpGateHarnessButton.Write = .idle

    @State private var hovering = false
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    private var clickable: Bool { button.click != nil && click != nil }
    private var waiting: Bool { write == .waiting || write == .inFlight }

    var body: some View {
        Group {
            if clickable, let target = button.click {
                Button { click?(button.harness, target) } label: { face }
                    .buttonStyle(.plain)
                    .focusRing(cornerRadius: Theme.controlRadius)
                    .disabled(waiting)
                    .accessibilityHint(button.accessibilityHint(while: write) ?? "")
            } else {
                face.accessibilityElement(children: .ignore)
            }
        }
        .accessibilityLabel(button.accessibilityLabel(while: write))
        .help(button.tip(while: write))
        .onHover { hovering = $0 }
        .animation(reduceMotion ? nil : .easeOut(duration: Theme.fadeDuration), value: hovering)
        .animation(reduceMotion ? nil : .easeOut(duration: Theme.fadeDuration), value: button)
        .animation(reduceMotion ? nil : .easeOut(duration: Theme.fadeDuration), value: write)
    }

    private var face: some View {
        ZStack(alignment: .bottomTrailing) {
            HarnessIcon(harness: button.harness, size: 16)
                .frame(width: Self.size, height: Self.size)
                .background(hovering && clickable && !waiting ? Theme.cardHover : Theme.subtle,
                            in: .rect(cornerRadius: Theme.controlRadius))
                .overlay(RoundedRectangle(cornerRadius: Theme.controlRadius)
                    .strokeBorder(button.goesThrough ? Theme.textSecondary : Theme.border, lineWidth: 1))
                .opacity(write == .inFlight ? 0.35 : 1)
            if write == .inFlight {
                ProgressView().controlSize(.small).frame(width: Self.size, height: Self.size)
            } else if button.goesThrough {
                StateArrow(kind: .green, size: 10).offset(x: 3, y: 3)
            } else if button.state == .wouldConnect {
                StateArrow(kind: .grey, size: 10).offset(x: 3, y: 3)
            }
        }
        .opacity(button.dimmed ? 0.35 : (button.goesThrough ? 1 : 0.7) * (write == .waiting ? 0.6 : 1))
        .contentShape(.rect(cornerRadius: Theme.controlRadius))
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
    var size: CGFloat = WarpGateServiceRow.iconSize
    /// warp-gate's logo id for the service, when it names one.
    var icon: String?

    /// The letter for a service with no logo: the title's first, or for a
    /// title that is the id ("dv__playwright") the first after its prefix.
    static func letter(for title: String) -> String {
        var name = title
        if let range = name.range(of: "__", options: .backwards) { name = String(name[range.upperBound...]) }
        return String(name.first { $0.isLetter || $0.isNumber } ?? "?").uppercased()
    }

    var body: some View {
        Group {
            if let logo = WarpGate.logoID(for: id, icon: icon) {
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

/// One service as a ruled row: its icon or first letter, its title (with
/// "One per session" when warp-gate runs a copy for each session), a line
/// with the tool count and the key state, its state arrow, and its On
/// switch. With `open` the row is a button that opens the service's sheet;
/// the switch and a Sign in button sit beside that button, so each takes
/// its own clicks.
struct WarpGateServiceRow: View {
    static let iconSize: CGFloat = 28
    static let padding: CGFloat = 4
    static let height: CGFloat = 52
    /// Where the title's text starts: under it, a row's notes align.
    static let textInset: CGFloat = padding + iconSize + 12
    /// What the trailing controls take: the state, then the switch.
    private static let controlsWidth: CGFloat = 148
    private static let stateWidth: CGFloat = 78

    var service: WarpGateService
    var open: (() -> Void)?
    /// A service marked for warp-gate's sign-in and not signed in offers
    /// "Sign in" in place of its state.
    var signIn: (() -> Void)? = nil
    /// Another sign-in is running: Sign in waits for it.
    var signInWaits = false
    /// The On switch was flipped to this; nil leaves the switch disabled.
    var setOn: ((Bool) -> Void)? = nil
    /// A change is running: the switch waits for it.
    var switchWaits = false

    @State private var hovering = false
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    private var line: WarpGateCardLine { .of(service) }
    private var mark: WarpGateStateMark { .of(service.state) }

    private var offersSignIn: Bool { service.needsSignIn && signIn != nil }

    var body: some View {
        Group {
            if let open {
                Button(action: open) { face }
                    .buttonStyle(.plain)
                    .focusRing(cornerRadius: Theme.controlRadius)
                    .accessibilityLabel("\(service.title), \(line.plain), \(mark.word)"
                                        + (service.runsPerSession ? ", one per session" : ""))
                    .accessibilityHint("Opens the service")
            } else {
                face
                    .accessibilityElement(children: .ignore)
                    .accessibilityLabel("\(service.title), \(line.plain), \(mark.word)"
                                        + (service.runsPerSession ? ", one per session" : ""))
            }
        }
        .overlay(alignment: .trailing) { controls }
    }

    /// Beside the row's own button, not inside it.
    private var controls: some View {
        HStack(spacing: 12) {
            if offersSignIn, let signIn {
                Button("Sign in", action: signIn)
                    .secondaryButton()
                    .disabled(signInWaits)
                    .help(signInWaits ? "Another sign-in is running. Try again when it is done."
                                      : "Sign in to \(service.title)")
                    .accessibilityLabel("Sign in to \(service.title)")
                    .transition(.opacity)
            } else {
                HStack(spacing: 6) {
                    StateArrow(kind: mark.arrow)
                    Text(mark.word).font(Theme.caption).foregroundStyle(Theme.textSecondary).lineLimit(1)
                }
                .frame(width: Self.stateWidth, alignment: .leading)
                .accessibilityHidden(true)
            }
            Toggle("\(service.title) through Warp-Gate", isOn: Binding(get: { service.on }, set: { setOn?($0) }))
                .labelsHidden()
                .toggleStyle(AccentSwitchStyle())
                .disabled(setOn == nil || switchWaits)
                .help(service.on ? "On: \(service.title) runs behind Warp-Gate" : "Off: \(service.title) is not behind Warp-Gate")
        }
        .padding(.trailing, Self.padding + 4)
    }

    private var face: some View {
        HStack(spacing: 12) {
            WarpGateIcon(id: service.id, title: service.title, icon: service.icon)
            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 8) {
                    Text(service.title).font(Theme.rowTitle).foregroundStyle(Theme.textPrimary).lineLimit(1)
                    if service.runsPerSession {
                        Badge("One per session")
                            .help("warp-gate starts one copy of \(service.title) for each session that calls it")
                    }
                }
                detail.lineLimit(1).truncationMode(.tail)
            }
            Spacer(minLength: 8)
            // The state, the Sign in button and the switch sit here, over
            // the row.
            Color.clear.frame(width: Self.controlsWidth, height: 1)
        }
        .padding(.horizontal, Self.padding)
        .frame(height: Self.height)
        .background(hovering && open != nil ? Theme.cardHover : .clear,
                    in: .rect(cornerRadius: Theme.controlRadius))
        .contentShape(.rect)
        .animation(reduceMotion ? nil : .easeOut(duration: Theme.fadeDuration), value: hovering)
        .onHover { hovering = $0 }
        .help(service.error ?? service.description)
    }

    /// "24 tools · key saved", or "Needs" and the key names in the code
    /// font, or "Not signed in" in the warning style.
    private var detail: Text {
        let words = Text(line.text).font(Theme.caption)
        guard !line.keyNames.isEmpty else {
            return words.foregroundStyle(line.warning ? Theme.warningText : Theme.textMuted)
        }
        let names = Text(line.keyNames.joined(separator: ", "))
            .font(Theme.font(size: 12, design: .monospaced))
        return Text("\(words) \(names)").foregroundStyle(Theme.warningText)
    }
}

/// One server that cannot go behind the gate: its id in the code font and
/// the reason. The row opens the server's sheet.
struct WarpGateOwnCopyRow: View {
    var service: WarpGateService
    var open: () -> Void

    @State private var hovering = false
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        Button(action: open) {
            HStack(spacing: 10) {
                // The title when the hub entry or the catalogue has one, as
                // the other sections show it; the id, in the code font, when
                // it has none.
                if service.title == service.id {
                    Text(service.id)
                        .font(Theme.font(size: 12, design: .monospaced))
                        .foregroundStyle(Theme.textPrimary).lineLimit(1)
                } else {
                    Text(service.title).font(Theme.rowTitle).foregroundStyle(Theme.textPrimary).lineLimit(1)
                }
                Text(WarpGate.reason(service.whyNot))
                    .font(Theme.caption).foregroundStyle(Theme.textSecondary).lineLimit(1)
                Spacer(minLength: 8)
                Image(systemName: "chevron.right")
                    .font(Theme.font(size: 11, weight: .medium)).foregroundStyle(Theme.textMuted)
            }
            .padding(.horizontal, WarpGateServiceRow.padding)
            .frame(height: 40)
            .background(hovering ? Theme.cardHover : .clear, in: .rect(cornerRadius: Theme.controlRadius))
            .contentShape(.rect)
        }
        .buttonStyle(.plain)
        .focusRing(cornerRadius: Theme.controlRadius)
        .onHover { hovering = $0 }
        .animation(reduceMotion ? nil : .easeOut(duration: Theme.fadeDuration), value: hovering)
        .accessibilityLabel("\(service.title), \(WarpGate.reason(service.whyNot))")
        .accessibilityHint("Opens the server")
        .help("Open \(service.title)")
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
    /// "Also out of sync" is ticked: the full sync runs in place of the
    /// gateway-only one. Never ticked by default.
    @State private var catchUp = false

    var body: some View {
        content
            .task {
                do {
                    report = try await model.preview(change, swe: app.swe)
                } catch {
                    previewError = error.localizedDescription
                }
            }
    }

    @ViewBuilder private var content: some View {
        if let direction = change.modeDirection {
            let plan = WarpGateModePlan(direction: direction, report: report)
            WarpGateModeBody(plan: plan, loaded: report != nil, previewError: previewError,
                             running: running, failure: failure, catchUp: $catchUp,
                             cancel: { dismiss() }, confirm: { Task { await run() } })
                .onChange(of: plan.catchUp) { _, now in
                    // A new preview with nothing more to run, or a full
                    // sync that would stop, cannot stay ticked.
                    if now == nil || now?.disabled == true { catchUp = false }
                }
        } else {
            let section = offeredCatchUp
            WarpGateChangeBody(change: change, lines: report.map(WarpGateSyncLine.lines),
                               previewError: previewError, running: running, failure: failure,
                               catchUpSection: section, catchUp: $catchUp,
                               cancel: { dismiss() }, confirm: { Task { await run() } })
                .onChange(of: section) { _, now in
                    if now == nil || now?.disabled == true { catchUp = false }
                }
        }
    }

    /// The box under "Also out of sync", from the preview's `catch_up`.
    private var offeredCatchUp: WarpGateModePlan.CatchUp? {
        report?.catchUp.flatMap { WarpGateModePlan.catchUp($0) }
    }

    private func run() async {
        running = true
        failure = nil
        defer { running = false }
        do {
            let ticked = catchUp && offeredCatchUp.map { !$0.disabled } == true
            try await model.apply(change, approved: report, catchUp: ticked, swe: app.swe)
            // The Per harness grid reads the same files.
            await app.mcp.load(swe: app.swe, for: app.swePath)
            dismiss()
        } catch let changed as WarpGatePlanChanged {
            // Show what would happen now; confirm takes this one next.
            report = changed.report
            failure = changed.localizedDescription
        } catch {
            failure = error.localizedDescription
            await app.mcp.load(swe: app.swe, for: app.swePath)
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
    /// What the full sync would also change; nil when nothing more.
    var catchUpSection: WarpGateModePlan.CatchUp? = nil
    var catchUp: Binding<Bool> = .constant(false)
    var cancel: () -> Void
    var confirm: () -> Void

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    private var motion: Animation? { reduceMotion ? nil : .easeOut(duration: Theme.fadeDuration) }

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
                if let catchUpSection {
                    WarpGateCatchUpSection(section: catchUpSection, catchUp: catchUp, running: running)
                        .transition(.opacity)
                }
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
        .animation(motion, value: lines)
        .animation(motion, value: previewError)
        .animation(motion, value: failure)
        .animation(motion, value: catchUpSection)
        .animation(motion, value: catchUp.wrappedValue)
    }
}

/// "Also out of sync (not changed unless ticked)": the one unticked box
/// under every change whose sync is the gateway's entries alone.
struct WarpGateCatchUpSection: View {
    var section: WarpGateModePlan.CatchUp
    @Binding var catchUp: Bool
    var running: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Divider().overlay(Theme.border)
            Text(WarpGateModePlan.catchUpHeading).font(Theme.cardTitle).foregroundStyle(Theme.textPrimary)
            Toggle(isOn: $catchUp) {
                VStack(alignment: .leading, spacing: 3) {
                    Text(section.lines.first ?? "")
                        .font(Theme.bodySmall)
                        .foregroundStyle(section.disabled ? Theme.textSecondary : Theme.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)
                    ForEach(Array(section.lines.dropFirst().enumerated()), id: \.offset) { _, line in
                        Text(line)
                            .font(Theme.caption)
                            .foregroundStyle(Theme.textSecondary)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                .padding(.leading, 2)
            }
            .toggleStyle(.checkbox)
            .disabled(section.disabled || running)
        }
    }
}

/// A string with ids between backticks, the ids in the code font.
enum WarpGateInlineCode {
    @MainActor static func text(_ string: String, size: CGFloat) -> Text {
        var result = AttributedString()
        for (index, part) in string.split(separator: "`", omittingEmptySubsequences: false).enumerated() {
            var piece = AttributedString(String(part))
            if index % 2 == 1 { piece.font = Theme.font(size: size - 1, design: .monospaced) }
            result += piece
        }
        return Text(result)
    }
}

/// The dialog for turning one entry per harness on or off, from values
/// alone: the title with its count, what the gateway-only sync does to
/// each harness, and what else is out of sync, changed only when ticked.
struct WarpGateModeBody: View {
    var plan: WarpGateModePlan
    /// The preview has been read.
    var loaded: Bool
    var previewError: String?
    var running: Bool
    var failure: String?
    @Binding var catchUp: Bool
    var cancel: () -> Void
    var confirm: () -> Void

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    private var motion: Animation? { reduceMotion ? nil : .easeOut(duration: Theme.fadeDuration) }

    private static let nameWidth: CGFloat = 132

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(plan.title).font(Theme.sectionTitle).tracking(-0.5).foregroundStyle(Theme.textPrimary)
                .contentTransition(reduceMotion ? .identity : .numericText())
            WarpGateInlineCode.text(plan.lead, size: 14)
                .font(Theme.bodySmall).foregroundStyle(Theme.textSecondary)
                .fixedSize(horizontal: false, vertical: true)
            Divider().overlay(Theme.border)
            if loaded {
                rows
            } else if let previewError {
                Text("The preview could not be read, so nothing was changed. \(previewError)")
                    .font(Theme.caption).foregroundStyle(Theme.dangerText)
                    .fixedSize(horizontal: false, vertical: true)
            } else {
                VStack(alignment: .leading, spacing: 10) {
                    ForEach(0..<4, id: \.self) { _ in
                        HStack(spacing: 10) {
                            SkeletonBlock(width: Self.nameWidth - 20, height: 12)
                            SkeletonBlock(width: nil, height: 12)
                        }
                    }
                }
                .accessibilityLabel("Reading the preview")
            }
            if let section = plan.catchUp {
                WarpGateCatchUpSection(section: section, catchUp: $catchUp, running: running)
                    .transition(.opacity)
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
                Button(plan.confirm, action: confirm)
                    .primaryButton()
                    .disabled(running || !loaded)
            }
        }
        .sheetScaffold()
        .animation(motion, value: plan)
        .animation(motion, value: loaded)
        .animation(motion, value: previewError)
        .animation(motion, value: failure)
        .animation(motion, value: catchUp)
    }

    private var rows: some View {
        VStack(alignment: .leading, spacing: 8) {
            if plan.rows.isEmpty {
                Text("No harness reads MCP servers here.")
                    .font(Theme.bodySmall).foregroundStyle(Theme.textSecondary)
            }
            ForEach(plan.rows) { row in
                HStack(alignment: .firstTextBaseline, spacing: 10) {
                    HStack(spacing: 6) {
                        HarnessIcon(harness: row.harness, size: 14)
                            .opacity(row.skipped ? 0.5 : 1)
                        Text(HarnessMark(row.harness).name)
                            .font(Theme.bodySmall)
                            .foregroundStyle(row.skipped ? Theme.textMuted : Theme.textPrimary)
                            .lineLimit(1)
                    }
                    .frame(width: Self.nameWidth, alignment: .leading)
                    WarpGateInlineCode.text(row.text, size: 12)
                        .font(Theme.caption)
                        .foregroundStyle(row.muted ? Theme.textMuted : Theme.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .transition(.opacity)
                .accessibilityElement(children: .combine)
            }
        }
    }
}

// MARK: - How harnesses connect

/// The mode sheet: the endpoint and the one control that switches between
/// one entry per service and one entry per harness. The harnesses
/// themselves are the buttons in the strip.
struct WarpGateConnectSheet: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismissSheet) private var dismiss
    var model: WarpGateModel
    /// Opens the preview for "Use one entry per harness" or "Use one
    /// entry per service".
    var openChange: (WarpGateChange) -> Void

    @State private var failure: String?

    private var enabled: Bool { model.status?.enabled ?? false }

    /// With the gateway on, the mode change rewrites harness files, so
    /// its preview comes first. With it off only the setting changes: no
    /// sync follows, so there is nothing to preview and none is promised.
    private func chooseMode(_ change: WarpGateChange) {
        guard !change.needsPreview(gatewayEnabled: enabled, syncOwed: model.syncOwed) else {
            openChange(change)
            return
        }
        Task {
            failure = nil
            do {
                try await model.apply(change, approved: nil, swe: app.swe)
            } catch {
                failure = error.localizedDescription
            }
        }
    }

    var body: some View {
        // What is running comes from the model, so a sheet closed and
        // opened again mid-write still shows it and still waits.
        WarpGateConnectBody(
            endpoint: model.services?.endpoint ?? model.status?.endpoint ?? WarpGate.endpoint(port: WarpGate.defaultPort),
            enabled: enabled,
            mode: model.mode,
            busy: model.connecting, switching: model.applying, failure: failure,
            useSingleEntry: { chooseMode(.useSingleEntry) },
            usePerServer: { chooseMode(.usePerServer) },
            done: { dismiss() })
    }
}

/// The mode sheet's content, from values alone.
struct WarpGateConnectBody: View {
    var endpoint: String
    var enabled: Bool
    var mode: String
    /// The harness a connect or disconnect is running for.
    var busy: String?
    /// The mode is being set.
    var switching = false
    var failure: String?
    var useSingleEntry: () -> Void
    var usePerServer: () -> Void = {}
    var done: () -> Void

    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    private var single: Bool { enabled && mode == WarpGate.single }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("How harnesses connect").font(Theme.sectionTitle).tracking(-0.5).foregroundStyle(Theme.textPrimary)
            VStack(alignment: .leading, spacing: 6) {
                WarpGateCode(endpoint).accessibilityLabel("Endpoint \(endpoint)")
                Text(single
                     ? "A connected harness holds one entry named warp-gate at this address and reaches every service through it. Connect or disconnect each harness with its button in the strip."
                     : "A connected harness would hold one entry named warp-gate at this address.")
                    .font(Theme.caption).foregroundStyle(Theme.textSecondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            modeControl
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
        .animation(reduceMotion ? nil : .easeOut(duration: Theme.fadeDuration), value: busy)
        .animation(reduceMotion ? nil : .easeOut(duration: Theme.fadeDuration), value: failure)
        .animation(reduceMotion ? nil : .easeOut(duration: Theme.fadeDuration), value: mode)
    }

    /// Before single mode there is no entry to connect: one control that
    /// switches to it. In single mode the same place switches back. With
    /// the gateway on either rewrites harness files, so its preview comes
    /// first; with it off only the setting changes.
    private var modeWords: (title: String, note: String) {
        if mode == WarpGate.single {
            if enabled {
                return ("One entry per harness today",
                        "Switching back to an entry per shared service shows what changes first.")
            }
            return ("Warp-Gate is off",
                    "Turn Warp-Gate on and these harnesses connect on the sync that follows.")
        }
        if enabled {
            return ("One entry per shared server today",
                    "Each harness holds an entry for every shared server. Switching shows what changes first.")
        }
        return ("One entry per shared server is the setting",
                "Warp-Gate is off, so switching changes only the setting. Harness files change when you turn Warp-Gate on, after its preview.")
    }

    private var modeControl: some View {
        let (title, note) = modeWords
        return Strip {
            HStack(spacing: 10) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(title).font(Theme.rowTitle).foregroundStyle(Theme.textPrimary)
                    Text(note).font(Theme.caption).foregroundStyle(Theme.textSecondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                Spacer(minLength: 8)
                if switching { ProgressView().controlSize(.small) }
                if mode == WarpGate.single {
                    Button("Use one entry per service", action: usePerServer)
                        .secondaryButton()
                        .disabled(switching || busy != nil)
                } else {
                    Button("Use one entry per harness", action: useSingleEntry)
                        .primaryButton()
                        .disabled(switching || busy != nil)
                }
            }
        }
    }
}
