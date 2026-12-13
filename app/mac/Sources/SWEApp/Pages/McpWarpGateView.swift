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

    @State private var query = ""
    @State private var category: WarpGateCategory?
    @State private var signIn: WarpGateSignInFilter = .any
    @State private var connecting = false
    @State private var change: WarpGateChange?
    @State private var selected: WarpGateService?
    @State private var addingCustom = false
    /// Why a catalogue entry could not be added, by id: warp-gate's words,
    /// which name the step that failed and the log file.
    @State private var addErrors: [String: String] = [:]

    /// Adds a catalogue entry (a clone and a build, which can take
    /// minutes), then shows the preview of the sync that hands it to the
    /// harnesses.
    ///
    /// An entry warp-gate signs in to ("Sign in") is added without the
    /// sign-in, then its sheet opens and runs it, so its steps show there;
    /// the sync that hands it out is previewed once it is signed in.
    private func addBuiltin(_ entry: WarpGateCatalogueEntry) async {
        addErrors[entry.id] = nil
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
        // One sign-in at a time; the card's button waits too, so this is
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
            applying: model.isWriting, syncOwed: model.syncOwed, signingIn: model.signingIn != nil, owedNote: model.owed?.owedNote,
            reachedAtURL: reachedAtURL, addErrors: addErrors, query: $query, category: $category,
            signIn: $signIn,
            actions: WarpGateBoardView.Actions(
                setOn: { change = $0 ? .turnOn : .turnOff },
                finishSync: { change = .finishSync },
                retry: { Task { await model.load(swe: app.swe) } },
                connect: { connecting = true },
                addCustom: { addingCustom = true },
                showPerHarness: showPerHarness,
                open: { open($0) },
                add: { await addBuiltin($0) },
                signIn: { open($0, signingIn: true) }))
        // The page reads the model when it appears, for both views.
        .cardSheet(isPresented: $connecting) {
            WarpGateConnectSheet(model: model) { change = $0 }
        }
        .cardSheet(item: $selected) { service in
            WarpGateServiceSheet(initial: service, model: model, previewIfFree: previewIfFree) { change = $0 }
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
        .task { await openDebugState() }
    }

    /// Debug builds only: the state `SWE_WG_STATE` names (`WarpGateDebug`).
    private func openDebugState() async {
        if let filter = WarpGateDebug.filter { signIn = filter }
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
        var connect: () -> Void = {}
        var addCustom: () -> Void = {}
        var showPerHarness: () -> Void = {}
        /// Opens a service's sheet; nil leaves the cards plain.
        var open: ((WarpGateService) -> Void)? = nil
        /// Adds a catalogue entry and returns what went wrong, if anything;
        /// nil leaves every entry reading "Set up by hand".
        var add: ((WarpGateCatalogueEntry) async -> Void)? = nil
        /// Opens a service's sheet and runs its sign-in: an on card's
        /// "Sign in". nil leaves the card without the button.
        var signIn: ((WarpGateService) -> Void)? = nil
    }

    var phase: WarpGatePhase
    var status: WarpGateStatus?
    var services: WarpGateServices?
    var loading: Bool
    var servicesError: String?
    /// A change is being made: the strip's switch waits for it.
    var applying = false
    /// A change's sync did not finish: the strip offers to finish it.
    var syncOwed = false
    /// A sign-in runs: a catalogue entry that signs in waits for it.
    var signingIn = false
    /// The strip's line for the sync owed; nil for the usual one.
    var owedNote: String?
    /// Hub servers reached at a URL: see `WarpGateBoard.make`.
    var reachedAtURL: Set<String> = []
    /// Catalogue entries whose add failed, with warp-gate's reason.
    var addErrors: [String: String] = [:]
    @Binding var query: String
    @Binding var category: WarpGateCategory?
    /// The "Sign-in" dropdown beside the search field.
    var signIn: Binding<WarpGateSignInFilter> = .constant(.any)
    var actions: Actions

    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    private static let columns = [GridItem(.flexible(), spacing: 10), GridItem(.flexible(), spacing: 10)]
    private static let placeholderCards = 6

    private var motion: Animation? { reduceMotion ? nil : .easeOut(duration: Theme.fadeDuration) }

    private var board: WarpGateBoard? {
        services.map { WarpGateBoard.make($0, category: category, query: query, reachedAtURL: reachedAtURL,
                                          signIn: signIn.wrappedValue) }
    }

    private var filtering: Bool {
        category != nil || signIn.wrappedValue != .any || !query.trimmingCharacters(in: .whitespaces).isEmpty
    }

    /// With the switch off nothing runs through the gate, so the cards
    /// read as what would be there.
    private var dimmed: Bool { phase == .off }

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            WarpGateStrip(phase: phase, status: status,
                          connected: services.map { $0.connectedSummary(enabled: status?.enabled ?? false) },
                          applying: applying, syncOwed: syncOwed, owedNote: owedNote, actions: actions)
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
    }

    @ViewBuilder private var listing: some View {
        HStack(spacing: 10) {
            SearchField(prompt: "Search services", text: $query)
            SelectMenu(options: WarpGateSignInFilter.allCases.map { ($0, $0.title) }, selection: signIn, width: 168)
                .accessibilityLabel("Sign-in")
                .help("Show services by how they sign in")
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
                signIn.wrappedValue = .any
            }
        } else {
            EmptyCard(text: "No services in the hub or the catalogue yet.", icon: "square.grid.2x2")
        }
    }

    private var invitation: some View {
        Card {
            Label(actions.open == nil
                  ? "No services are on yet. The catalogue below lists what can be."
                  : "No services are on yet. Turn one on from the catalogue below.",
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
                    WarpGateServiceCard(service: service, open: actions.open.map { open in { open(service) } },
                                        signIn: actions.signIn.map { signIn in { signIn(service) } },
                                        signInWaits: signingIn)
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
                ForEach(board.catalogue.filter { addErrors[$0.id] != nil }) { entry in
                    Text("\(entry.title) could not be added. \(addErrors[entry.id] ?? "")")
                        .font(Theme.caption).foregroundStyle(Theme.dangerText)
                        .fixedSize(horizontal: false, vertical: true)
                        .textSelection(.enabled)
                        .transition(.opacity)
                }
            }
        }
    }

    /// A hub service that is off. Its sheet holds the On switch, so the
    /// row opens it; with no sheet to open it only says "Off".
    private func availableRow(_ service: WarpGateService) -> some View {
        CatalogueRow(logo: WarpGate.logoID(for: service.id, icon: service.icon),
                     letter: WarpGateIcon.letter(for: service.title), name: service.title,
                     detail: "In the hub · \(WarpGateCategory.of(service.category).title)",
                     note: actions.open == nil ? "Off" : nil, actionTitle: "Turn on") {
            actions.open?(service)
        }
    }

    /// A catalogue entry not in the hub: Add when swe can pull and build
    /// it ("Sign in" for one warp-gate signs in to, which adds it and
    /// signs in), else the reason it cannot be added. A hosted entry's
    /// line names its developer and how it signs in.
    private func catalogueRow(_ entry: WarpGateCatalogueEntry) -> some View {
        let add = entry.addable ? actions.add : nil
        let line = WarpGateCatalogueLine.of(entry)
        // Adding one that signs in while another sign-in runs would leave
        // it in the hub with no sign-in: it waits instead.
        let waits = add != nil && line.signsIn && signingIn
        return CatalogueRow(logo: WarpGate.logoID(for: entry.id, icon: entry.icon),
                            letter: WarpGateIcon.letter(for: entry.title), name: entry.title,
                            detail: line.detail,
                            note: waits ? "Another sign-in is running"
                                : add == nil ? WarpGate.reason(entry.addable ? "manual" : entry.whyNot ?? "manual") : nil,
                            working: "Adding", actionTitle: line.action) {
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
    /// A change is being made and synced.
    var applying = false
    /// A change's sync did not finish.
    var syncOwed = false
    /// What is owed, in the strip's words; nil for a sync that stopped.
    var owedNote: String?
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
                    .disabled(!switchable || applying)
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

/// One service: its icon or first letter, its title, a line with the tool
/// count and the key state, and its state on the right. With `open` the
/// whole card is a button that opens the service's sheet.
struct WarpGateServiceCard: View {
    static let iconSize: CGFloat = 32
    static let padding: CGFloat = 12
    static let height: CGFloat = 60

    var service: WarpGateService
    var open: (() -> Void)?
    /// A service marked for warp-gate's sign-in and not signed in offers
    /// "Sign in" in place of its state.
    var signIn: (() -> Void)? = nil
    /// Another sign-in is running: Sign in waits for it.
    var signInWaits = false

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
                    .focusRing(cornerRadius: Theme.blockRadius)
                    .accessibilityLabel("\(service.title), \(line.plain), \(mark.word)")
                    .accessibilityHint("Opens the service")
            } else {
                face
                    .accessibilityElement(children: .ignore)
                    .accessibilityLabel("\(service.title), \(line.plain), \(mark.word)")
            }
        }
        // Beside the card's own button, not inside it, so it takes its
        // own clicks.
        .overlay(alignment: .trailing) {
            if offersSignIn, let signIn {
                Button("Sign in", action: signIn)
                    .secondaryButton()
                    .disabled(signInWaits)
                    .help(signInWaits ? "Another sign-in is running. Try again when it is done." : "")
                    .padding(.trailing, Self.padding)
                    .accessibilityLabel("Sign in to \(service.title)")
                    .transition(.opacity)
            }
        }
    }

    private var face: some View {
        HStack(spacing: 12) {
            WarpGateIcon(id: service.id, title: service.title, icon: service.icon)
            VStack(alignment: .leading, spacing: 2) {
                Text(service.title).font(Theme.rowTitle).foregroundStyle(Theme.textPrimary).lineLimit(1)
                detail.lineLimit(1).truncationMode(.tail)
            }
            Spacer(minLength: 8)
            if offersSignIn {
                // The Sign in button sits here, over the card.
                Color.clear.frame(width: 64, height: 1)
            } else {
                HStack(spacing: 6) {
                    StateArrow(kind: mark.arrow)
                    Text(mark.word).font(Theme.caption).foregroundStyle(Theme.textSecondary)
                }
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

// MARK: - Connect harnesses

/// The Connect harnesses sheet: the endpoint, then a row per harness.
struct WarpGateConnectSheet: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismissSheet) private var dismiss
    var model: WarpGateModel
    /// Opens the preview for "Use one entry per harness" or "Use one
    /// entry per service".
    var openChange: (WarpGateChange) -> Void

    @State private var failure: String?
    /// What a disconnect left out for a key with no value.
    @State private var notice: String?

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
            rows: model.services?.connected ?? [],
            enabled: enabled,
            mode: model.mode,
            busy: model.connecting, switching: model.applying, failure: failure, notice: notice,
            useSingleEntry: { chooseMode(.useSingleEntry) },
            usePerServer: { chooseMode(.usePerServer) },
            setConnected: { harness, on in Task { await set(harness, on) } },
            done: { dismiss() })
    }

    private func set(_ harness: String, _ on: Bool) async {
        failure = nil
        notice = nil
        do {
            notice = try await model.connect(harness, on: on, swe: app.swe)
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
    /// The mode is being set.
    var switching = false
    var failure: String?
    var notice: String? = nil
    var useSingleEntry: () -> Void
    var usePerServer: () -> Void = {}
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
            modeControl
            Divider().overlay(Theme.border)
            VStack(alignment: .leading, spacing: 0) {
                ForEach(Array(rows.enumerated()), id: \.element.id) { index, row in
                    if index > 0 { Divider().overlay(Theme.rowDivider) }
                    harnessRow(row)
                }
            }
            if let notice {
                Text(notice).font(Theme.caption).foregroundStyle(Theme.warningText)
                    .fixedSize(horizontal: false, vertical: true)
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
        .animation(reduceMotion ? nil : .easeOut(duration: Theme.fadeDuration), value: failure)
        .animation(reduceMotion ? nil : .easeOut(duration: Theme.fadeDuration), value: notice)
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
                        .disabled(busy != nil || switching)
                        .accessibilityLabel("Disconnect \(name)")
                case .canConnect:
                    Button("Connect") { setConnected(row.harness, true) }
                        .secondaryButton()
                        .disabled(busy != nil || switching)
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
