import AppKit
import SWECore
import SystemConfiguration
import SwiftUI

/// The caption column a server or service sheet aligns its labelled rows on.
let detailLabelWidth: CGFloat = 96


/// The MCP servers page: two panes that answer two questions apart. The
/// control pane (Harnesses) says which servers each harness is given; the
/// gateway pane (Warp-Gate) says how each one runs
/// (docs/specs/G38-mcp-two-panes.md).
struct McpServersPage: View {
    @Environment(AppModel.self) private var app
    @State private var selected: McpServer?
    @State private var adding = false
    /// Harnesses or Warp-Gate, remembered on this Mac.
    @State private var view = McpPane.stored()
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    /// App-wide, so a read outlives a trip to another page and the last
    /// list shows at once.
    private var model: McpModel { app.mcp }

    /// The folder the folder scan reads, from the Paths setting.
    private var repoRoot: URL { AppModel.mcpServersFolder(path: app.mcpServersPath) }

    var body: some View {
        Page(title: "MCP servers",
             subtitle: view == .warpGate
                ? "One endpoint for every harness: the services behind it, and which harnesses are connected."
                : "Which servers each harness is given.") {
            Tabs(options: McpPane.allCases.map { ($0, $0.title) },
                 selection: $view, style: .segmented, onPanel: true)
                .onChange(of: view) { view.store() }
            if view == .harnesses {
                // Icon buttons: the title and the switch leave a narrow
                // window little room for two labelled ones.
                Button("Check health", systemImage: "waveform.path.ecg") {
                    Task { await model.load(swe: app.swe, for: app.swePath, health: true) }
                }
                .iconButton()
                .disabled(model.checkingHealth)
                .help(model.checkingHealth ? "Checking…"
                      : "Check health: run each server's command check and reach each URL")
                Button("New server", systemImage: "plus") { adding = true }
                    .iconButton()
                    .help("New server: define one in the SWE hub, and optionally give it to harnesses")
            }
            Button("Refresh", systemImage: "arrow.clockwise") {
                Task { await model.load(swe: app.swe, for: app.swePath, health: model.hasHealth) }
                Task { await app.mcpRepo.load() }
                Task { await app.warpGate.load(swe: app.swe) }
            }
            .iconButton()
            .keyboardShortcut("r", modifiers: .command)
            .help(view == .warpGate ? "Read the gateway again (⌘R)" : "Read the configs again (⌘R)")
        } content: {
            Group {
                switch view {
                case .warpGate:
                    McpWarpGateView(model: app.warpGate,
                                    showPerHarness: { view = .harnesses },
                                    openServer: { name in
                                        if let server = model.server(named: name) { selected = server } else { view = .harnesses }
                                    })
                        .transition(.opacity)
                case .harnesses:
                    harnesses.transition(.opacity)
                }
            }
            .animation(reduceMotion ? nil : .easeOut(duration: Theme.fadeDuration), value: view)
        }
        .task(id: app.swePath) { await model.loadIfStale(swe: app.swe, for: app.swePath) }
        // For both panes: the control pane names what runs behind the
        // gateway. A read under a minute old is kept.
        .task(id: app.swePath) { await app.warpGate.loadIfStale(swe: app.swe) }
        .task(id: repoRoot) {
            app.mcpRepo.root = repoRoot
            await app.mcpRepo.load()
        }
        .cardSheet(item: $selected) { server in
            if case .loaded(let inventory) = model.state {
                ServerSheet(initial: server, harnesses: inventory.harnesses,
                            model: model) {
                    await model.reload(swe: app.swe, for: app.swePath)
                    // A rename, a removal or a saved key shows on the
                    // Warp-Gate view's cards too.
                    await app.warpGate.load(swe: app.swe)
                }
            }
        }
        .cardSheet(isPresented: $adding) {
            McpAddServerSheet {
                await model.reload(swe: app.swe, for: app.swePath)
                await app.warpGate.load(swe: app.swe)
            }
        }
    }

    /// The control pane, then the Server folders section under it.
    @ViewBuilder private var harnesses: some View {
        VStack(alignment: .leading, spacing: 24) {
            McpHarnessesView(open: { selected = $0 }, showGateway: { view = .warpGate })
            McpRepoSection(model: app.mcpRepo, root: repoRoot, editor: app.editor,
                           hub: { () -> [McpServer]? in
                               if case .loaded(let inventory) = model.state { return inventory.servers }
                               return nil
                           }())
        }
    }
}

/// The small muted type tag in the server sheet: a capsule tinted by the
/// kind the hub recorded, "other" when it recorded none the app knows.
private struct TypeTag: View {
    var tag: String

    /// One muted tint per type. The hue is enough to tell the tags apart;
    /// none of them reads as a status colour.
    private var tint: Color {
        switch tag {
        case "dev": .blue
        case "productivity": .purple
        case "research": .teal
        case "social": .pink
        case "search": .indigo
        default: .secondary
        }
    }

    var body: some View {
        Text(WarpGateCategory.of(tag).title)
            .font(Theme.font(size: 11, weight: .semibold))
            .foregroundStyle(tint)
            .padding(.horizontal, 6).padding(.vertical, 2)
            .background(tint.opacity(0.12), in: .rect(cornerRadius: 5))
    }
}

func variantLetter(_ index: Int) -> String {
    index < 26 ? String(UnicodeScalar(UInt8(65 + index))) : "\(index + 1)"
}

/// The master switch's on-track tint: the health readout, red for a
/// failing probe, amber when unprobed or a secret is missing, green for
/// a healthy one; the off track stays plain. Shared by the table row's
/// and the server sheet's master switches.
func mcpMasterTint(_ server: McpServer, on: Bool) -> Color {
    guard on else { return Theme.interactive }
    if server.health == "error" { return Theme.danger }
    if server.health == "ok", server.secretsMissing.isEmpty { return Theme.success }
    return Theme.warning
}

/// What the master switch explains on hover: where the server is on and
/// what the probe said, or how to bring the stashed set back.
func mcpMasterTip(_ server: McpServer, on: Bool) -> (text: String, title: String?) {
    if !on {
        return server.disabledIn.isEmpty
            ? ("Not in any harness.", nil)
            : ("Off everywhere. Turn the harnesses back on.", nil)
    }
    let health: String
    switch server.health {
    case "error": health = server.detail ?? "The probe is failing."
    case "ok": health = server.secretsMissing.isEmpty ? "Healthy." : "A secret value is missing."
    default: health = server.secretsMissing.isEmpty ? "Not probed yet." : "A secret value is missing."
    }
    return ("On for \(harnessNames(server.harnesses)). Turn off everywhere.", health)
}

/// One server, hub-first: its definition, a switch per known harness,
/// gateway stats, tools and files. The hub (mcp.json) is the source of
/// truth — `swe mcp sync` writes it into harnesses and a harness-only
/// server adopts into it on the next sync, so the sheet holds no copy
/// form: switches, facts, Remove, and an edit form for the hub entry's
/// name and its URL or command.
private struct ServerSheet: View {
    var initial: McpServer
    /// Every harness swe reads; each gets a row and its switch.
    var harnesses: [String]
    var model: McpModel
    var reload: () async -> Void

    @Environment(AppModel.self) private var app
    @Environment(\.dismissSheet) private var dismiss
    @State private var error: String?
    /// Harnesses whose switch is mid-flight on `swe mcp enable/disable`.
    @State private var toggling: Set<String> = []
    /// The header's master switch mid-flight.
    @State private var masterBusy = false
    /// `swe mcp set-type` mid-flight.
    @State private var typeBusy = false
    @State private var removing = false
    /// The pasted value per missing ${NAME}, cleared after it is saved.
    @State private var secretDrafts: [String: String] = [:]
    @State private var savingSecret: String?
    @State private var confirmingRemove = false
    /// The Definition section's edit form: open, its two fields, mid-save.
    @State private var editing = false
    @State private var draftName = ""
    @State private var draftDefinition = ""
    @State private var saving = false
    /// `swe mcp info`: the files behind this server, loaded on open.
    @State private var info: McpServerInfo?
    /// Nil until "Load tools" runs the handshake — spawning a server is
    /// the user's call, not the sheet's.
    @State private var toolsResult: McpToolsResult?
    @State private var toolsLoading = false

    /// What one known harness holds for this server.
    private enum HarnessState {
        /// Defines the server; the switch sits on.
        case on
        /// swe-disabled: the entry left the file, its copy stays stashed.
        case off
        /// In the hub but not written here; on writes it like a sync does.
        case notSynced
        /// Accepts command servers only and the hub definition is a URL.
        case localOnly
        /// Harness-only server: nothing to restore until the hub adopts it.
        case blocked
    }

    /// `swe mcp enable`/`disable` for this one harness, then a reload so
    /// the sheet and the grid behind it show the new state.
    private func setEnabled(_ harness: String, on: Bool) async {
        toggling.insert(harness)
        defer { toggling.remove(harness) }
        error = nil
        do {
            let result = try await app.swe.mcpSetEnabled(on, server: server.name, in: [harness])
            await reload()
            await loadInfo()
            if !result.failedIn.isEmpty {
                error = "\(HarnessMark(harness).name): \(server.name) stayed off"
            }
        } catch {
            self.error = error.localizedDescription
        }
    }

    /// The header's batch switch: a bare `swe mcp disable`/`enable` — no
    /// `--for` — so the CLI's `master_off` record drives the restore set
    /// and a harness the user switched off by hand is never resurrected.
    private func setEverywhere(_ on: Bool) async {
        masterBusy = true
        defer { masterBusy = false }
        error = nil
        do {
            let result = try await app.swe.mcpSetEnabled(
                on, server: server.name, in: [])
            await reload()
            await loadInfo()
            if !result.failedIn.isEmpty {
                error = "\(server.name) stayed off for \(result.failedIn.joined(separator: ", "))"
            }
        } catch {
            self.error = error.localizedDescription
        }
    }

    /// `swe mcp set-type` for the picker's new label, then a reload.
    /// Re-picking the current value runs nothing.
    private func setType(_ type: String) async {
        guard type != currentType else { return }
        typeBusy = true
        defer { typeBusy = false }
        error = nil
        do {
            _ = try await app.swe.mcpSetType(type, server: server.name)
            await reload()
            await loadInfo()
        } catch {
            self.error = error.localizedDescription
        }
    }

    /// The three-position read of one harness row: on, stashed off, or
    /// not written — plus the two states where the switch stays locked
    /// (a URL definition in a command-only harness, or nothing anywhere
    /// to restore until the hub adopts the server).
    private func harnessState(_ harness: String) -> HarnessState {
        if server.harnesses.contains(harness) { return .on }
        if server.disabledIn.contains(harness) { return .off }
        if server.inHub {
            if McpServer.localOnly.contains(harness),
               server.isRemote(from: McpServer.hubSource) {
                return .localOnly
            }
            return .notSynced
        }
        return .blocked
    }

    /// Opens the edit form on the server as it stands. A definition with
    /// a hidden part starts empty: left empty, it is not touched.
    private func startEditing() {
        draftName = server.name
        draftDefinition = McpEditPlan.prefill(for: server)
        error = nil
        editing = true
    }

    /// `swe mcp set` for a changed URL or command, then `swe mcp rename`
    /// for a changed name. The definition goes first: if it is refused,
    /// nothing was renamed and the sheet still shows the server.
    private func saveEdit() async {
        error = nil
        var taken: Set<String> = []
        if case .loaded(let inventory) = model.state {
            taken = Set(inventory.servers.map(\.name)).subtracting([server.name])
        }
        let plan: McpEditPlan
        do {
            plan = try McpEditPlan.make(for: server, name: draftName,
                                        definition: draftDefinition, taken: taken)
        } catch {
            self.error = error.localizedDescription
            return
        }
        guard !plan.isEmpty else { editing = false; return }
        saving = true
        defer { saving = false }
        do {
            if plan.url != nil || plan.command != nil {
                let result = try await app.swe.mcpSet(server: server.name, url: plan.url,
                                                      command: plan.command)
                if !result.failed.isEmpty {
                    // The hub already holds the new definition, so a
                    // second Save would find nothing to change and read
                    // as done. Close the form and say where it stopped.
                    await reload()
                    await loadInfo()
                    editing = false
                    error = "Saved to the hub, but \(harnessNames(result.failed)) kept the old definition. "
                        + "Switch \(server.name) off and on there to rewrite it."
                    return
                }
            }
            if let newName = plan.rename {
                let result = try await app.swe.mcpRename(server.name, to: newName)
                await reload()
                if !result.failedIn.isEmpty {
                    error = "\(harnessNames(result.failedIn)) still call it \(server.name)."
                    return
                }
                // The sheet follows a server by name; this one has a new one.
                dismiss()
                return
            }
            await reload()
            await loadInfo()
            editing = false
        } catch {
            self.error = error.localizedDescription
            await reload()
        }
    }

    /// The selected type tag: a known word normalised, an unknown label
    /// verbatim so it stays displayable, "other" when the hub has none.
    private var currentType: String {
        guard let raw = server.type, !raw.isEmpty else { return "other" }
        let lower = raw.lowercased()
        return McpServer.knownTypes.contains(lower) ? lower : raw
    }

    /// The picker's options: every known word, plus the hub's own label
    /// when it isn't one, so the closed menu still says what it is set to.
    private var typeOptions: [(value: String, title: String)] {
        var options = McpServer.knownTypes.map { (value: $0, title: $0) }
        if !options.contains(where: { $0.value == currentType }) {
            options.append((currentType, currentType))
        }
        return options
    }

    /// `swe mcp info` for the Files section — file reads only, cheap
    /// enough to run when the sheet opens.
    private func loadInfo() async {
        do {
            info = try await app.swe.mcpInfo(server: server.name)
        } catch {
            // An swe from before `mcp info` has nothing to show; the row
            // data in the sheet header still covers the basics.
            info = nil
        }
    }

    /// `swe mcp tools` spawns the server for the handshake, so it runs
    /// only on the button.
    private func loadTools() async {
        toolsLoading = true
        defer { toolsLoading = false }
        do {
            toolsResult = try await app.swe.mcpTools(server: server.name)
        } catch {
            toolsResult = McpToolsResult(name: server.name, transport: server.transport,
                                         error: error.localizedDescription)
        }
    }

    /// Every file that defines the server or holds its off-mark, with
    /// its mtime; the hub file reads as "SWE hub".
    @ViewBuilder private func filesSection(_ info: McpServerInfo) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Files").font(Theme.cardTitle)
            ForEach(info.places, id: \.place) { place in
                HStack(spacing: 10) {
                    if McpServer.isHubSource(place.place) {
                        Image(systemName: "shippingbox")
                            .foregroundStyle(Theme.textSecondary)
                            .frame(width: 16)
                    } else {
                        HarnessMarkView(harness: place.place, size: 16)
                    }
                    Text(place.state == "hub" ? "SWE hub" : HarnessMark(place.place).name)
                        .font(Theme.bodySmall).foregroundStyle(Theme.textPrimary)
                    if place.state == "off" {
                        Badge("off")
                    }
                    Spacer(minLength: 8)
                    Text(displayPath(place.path))
                        .font(Theme.caption).foregroundStyle(Theme.textMuted)
                        .lineLimit(1).truncationMode(.middle)
                    if let stamp = relativeStamp(place.updated) {
                        Text(stamp).font(Theme.caption).foregroundStyle(Theme.textMuted)
                    }
                }
            }
            if let stamp = relativeStamp(info.updated), info.places.count > 1 {
                Facts(label: "Updated", value: stamp)
            }
        }
    }

    /// The server's tool list, from a real handshake on demand.
    @ViewBuilder private var toolsSection: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 8) {
                Text("Tools").font(Theme.cardTitle)
                Spacer()
                if toolsLoading {
                    ProgressView().controlSize(.mini)
                } else {
                    Button(toolsResult == nil ? "Load tools" : "Reload") {
                        Task { await loadTools() }
                    }
                    .secondaryButton()
                }
            }
            if let toolsResult {
                if let failure = toolsResult.error {
                    Text(failure).font(Theme.caption).foregroundStyle(Theme.danger)
                        .fixedSize(horizontal: false, vertical: true)
                } else if toolsResult.tools.isEmpty {
                    Text("The server answered with no tools.")
                        .font(Theme.caption).foregroundStyle(Theme.textMuted)
                } else {
                    ForEach(toolsResult.tools, id: \.name) { tool in
                        VStack(alignment: .leading, spacing: 2) {
                            Text(tool.name)
                                .font(Theme.font(size: 12, design: .monospaced))
                                .foregroundStyle(Theme.textPrimary)
                            if !tool.description.isEmpty {
                                Text(tool.description)
                                    .font(Theme.caption).foregroundStyle(Theme.textSecondary)
                                    .fixedSize(horizontal: false, vertical: true)
                            }
                        }
                    }
                }
            } else {
                Text("Starts the server once to ask what it offers.")
                    .font(Theme.caption).foregroundStyle(Theme.textMuted)
            }
        }
    }

    /// "running · pid 12 · up 300s · starts 2 · error: …", the gateway
    /// row minus its call counters, which get their own Stats lines.
    private func gatewayStateLine(_ gateway: McpServerInfo.GatewayRow) -> String {
        var bits = [gateway.state]
        if let pid = gateway.pid { bits.append("pid \(pid)") }
        if let up = gateway.uptimeS { bits.append("up \(up)s") }
        if let starts = gateway.starts { bits.append("starts \(starts)") }
        if let error = gateway.error, !error.isEmpty { bits.append("error: \(error)") }
        return bits.joined(separator: " · ")
    }

    /// The most-called tools first; at most five get their own line.
    private func topTools(_ gateway: McpServerInfo.GatewayRow) -> [(key: String, value: Int)] {
        Array(gateway.callsByTool.sorted { $0.value > $1.value }.prefix(5))
    }

    /// "3h ago"-style stamp from an ISO mtime; nil when it won't parse.
    /// `swe mcp info` emits local times without a zone ("2026-11-03T11:20:00"),
    /// so the zone-aware formatters are only part of the answer.
    private func relativeStamp(_ iso: String?) -> String? {
        guard let iso else { return nil }
        let parsed = ISO8601DateFormatter().date(from: iso)
            ?? ServerSheet.fractionalISO.date(from: iso)
            ?? ServerSheet.localISO.date(from: iso)
        guard let date = parsed else { return nil }
        let formatter = RelativeDateTimeFormatter()
        formatter.unitsStyle = .abbreviated
        return formatter.localizedString(for: date, relativeTo: Date())
    }

    private static let fractionalISO: ISO8601DateFormatter = {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return formatter
    }()

    /// The zone-naive local time `_mtime_iso` writes.
    private static let localISO: DateFormatter = {
        let formatter = DateFormatter()
        formatter.dateFormat = "yyyy-MM-dd'T'HH:mm:ss"
        formatter.locale = Locale(identifier: "en_US_POSIX")
        return formatter
    }()

    /// The server as the latest load has it, so a finished switch or a
    /// type change shows its effect.
    var server: McpServer { model.server(named: initial.name) ?? initial }

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            header
            Divider().overlay(Theme.border)
            definition
            if !server.secretsMissing.isEmpty {
                Divider().overlay(Theme.border)
                needsValues
            }
            Divider().overlay(Theme.border)
            harnessesSection
            if let gateway = info?.gateway {
                Divider().overlay(Theme.border)
                statsSection(gateway)
            }
            Divider().overlay(Theme.border)
            toolsSection
            if let info, !info.places.isEmpty {
                Divider().overlay(Theme.border)
                filesSection(info)
            }
            Divider().overlay(Theme.border)
            footer
        }
        .sheetScaffold()
        .task { await loadInfo() }
        .confirmationDialog("Remove \(server.name)?", isPresented: $confirmingRemove) {
            Button("Remove", role: .destructive) { Task { await removeServer() } }
        } message: {
            let places = server.harnesses.map { HarnessMark($0).name }
                + (server.inHub ? ["SWE hub"] : [])
            Text(places.isEmpty
                 ? "It only leaves the list."
                 : "It goes from \(places.joined(separator: ", ")).")
        }
    }

    /// Name, editable type, host·transport badge and the master switch,
    /// the same health-tinted control the table row draws.
    @ViewBuilder private var header: some View {
        HStack(spacing: 8) {
            Text(server.name)
                .font(Theme.sectionTitle).tracking(-0.5)
                .foregroundStyle(Theme.textPrimary)
                .lineLimit(1)
                .textSelection(.enabled)
            typeControl
            Badge("\(server.isRemote ? "Remote" : "Local") · \(server.transport)")
            Spacer(minLength: 8)
            master
        }
    }

    /// The hub entry's `type` label as a dropdown once the entry exists;
    /// until the server adopts into the hub the tag is read-only, and an
    /// `sse` entry's tag always is — there `type` is the connection
    /// marker, not a label, so `set-type` leaves it alone.
    @ViewBuilder private var typeControl: some View {
        if server.transport == "sse" {
            TypeTag(tag: server.typeTag)
                .hoverTip("This entry's type field is the sse connection marker, not a label — swe leaves it alone.",
                          pinsOnClick: false)
        } else if server.inHub {
            SelectMenu(options: typeOptions,
                       selection: Binding(
                           get: { currentType },
                           set: { type in Task { await setType(type) } }),
                       width: nil)
                .disabled(typeBusy)
                .hoverTip("What the server is for: the label its hub entry carries.",
                          pinsOnClick: false)
        } else {
            TypeTag(tag: server.typeTag)
                .hoverTip("The type label lives on the hub entry: it can be set once the next swe mcp sync adopts this server.",
                          pinsOnClick: false)
        }
    }

    /// The batch switch: off pulls the entry from every harness, on
    /// restores exactly the harnesses marked off (the hub keeps copies).
    @ViewBuilder private var master: some View {
        let on = !server.harnesses.isEmpty
        let tip = mcpMasterTip(server, on: on)
        Group {
            if masterBusy {
                ProgressView().controlSize(.mini)
                    .frame(width: 36, height: 20)
            } else {
                Toggle(server.name, isOn: Binding(
                    get: { on },
                    set: { value in Task { await setEverywhere(value) } }))
                .labelsHidden()
                .toggleStyle(AccentSwitchStyle(tint: mcpMasterTint(server, on: on)))
                .disabled(!on && server.disabledIn.isEmpty)
            }
        }
        .hoverTip(tip.text, title: tip.title, pinsOnClick: false)
    }

    /// The scrubbed definition: command line or URL, env and header key
    /// names (values never leave swe), the shared-gateway badge and a
    /// chip per secret still missing a value. While the server lives
    /// only in harnesses a hint says the hub adopts it on the next sync.
    @ViewBuilder private var definition: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 8) {
                Text("Definition").font(Theme.cardTitle)
                if info?.shared == true {
                    Badge("Shared · gateway")
                        .hoverTip("Harnesses point at the mcp gateway, which serves this server once.",
                                  pinsOnClick: false)
                }
                Spacer()
                if server.inHub, !editing {
                    Button("Edit", systemImage: "pencil") { startEditing() }
                        .secondaryButton()
                        .hoverTip("Change the name, or the \(McpEditPlan.hubIsRemote(server) ? "URL" : "command").",
                                  pinsOnClick: false)
                }
            }
            if editing {
                editForm
            } else {
                Text(server.summary)
                    .font(Theme.font(size: 12, design: .monospaced))
                    .textSelection(.enabled)
                    .foregroundStyle(Theme.textSecondary)
                    .lineLimit(3)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if server.groups.count > 1 {
                // swe describes a server by the first harness that defines it.
                Text("Command, URL and key names are definition A's.")
                    .font(Theme.caption).foregroundStyle(Theme.textMuted)
            }
            if !server.envKeys.isEmpty {
                Facts(label: "Env vars", value: server.envKeys.joined(separator: ", "))
            }
            if !server.headerKeys.isEmpty {
                Facts(label: "Headers", value: server.headerKeys.joined(separator: ", "))
            }
            if !server.secretsMissing.isEmpty {
                FlowLayout(spacing: 6, lineSpacing: 6) {
                    ForEach(server.secretsMissing, id: \.self) { missingChip($0) }
                }
            }
            if !server.inHub {
                Text("Not in the hub yet: the next swe mcp sync adopts it there, and the switches below can then write it.")
                    .font(Theme.caption).foregroundStyle(Theme.textMuted)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    /// Name and URL (or command line) fields over Cancel and Save. Env
    /// and header values are not editable here: swe never sends them.
    @ViewBuilder private var editForm: some View {
        let remote = McpEditPlan.hubIsRemote(server)
        let hidden = McpEditPlan.prefill(for: server).isEmpty
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 8) {
                Text("Name").font(Theme.caption).foregroundStyle(Theme.textMuted)
                    .frame(width: detailLabelWidth, alignment: .leading)
                TextField(server.name, text: $draftName).sweField()
                    .accessibilityLabel("Name")
            }
            HStack(spacing: 8) {
                Text(remote ? "URL" : "Command").font(Theme.caption).foregroundStyle(Theme.textMuted)
                    .frame(width: detailLabelWidth, alignment: .leading)
                TextField(hidden ? "Leave empty to keep the current one"
                          : McpEditPlan.prefill(for: server),
                          text: $draftDefinition)
                    .sweField(monospaced: true)
                    .accessibilityLabel(remote ? "URL" : "Command")
            }
            Text(hidden
                 ? "The hub's \(remote ? "URL" : "command") is not shown here: part of it is hidden, or the harnesses hold a different copy. Type the whole value to replace it."
                 : server.harnesses.isEmpty
                 ? "Saves to the hub. No harness holds this server yet."
                 : "Saves to the hub, then rewrites \(harnessNames(server.harnesses)).")
                .font(Theme.caption).foregroundStyle(Theme.textMuted)
                .fixedSize(horizontal: false, vertical: true)
            HStack(spacing: 8) {
                Spacer()
                if saving { ProgressView().controlSize(.small) }
                Button("Cancel", role: .cancel) { editing = false; error = nil }
                    .secondaryButton()
                    .disabled(saving)
                Button("Save") { Task { await saveEdit() } }
                    .primaryButton()
                    .disabled(saving || draftName.trimmingCharacters(in: .whitespaces).isEmpty)
            }
        }
    }

    /// One ${NAME} still without a value, as a warning chip.
    private func missingChip(_ name: String) -> some View {
        HStack(spacing: 4) {
            Image(systemName: "exclamationmark.triangle")
                .font(Theme.font(size: 9, weight: .bold))
            Text(name)
                .font(Theme.font(size: 10, design: .monospaced))
        }
        .foregroundStyle(Theme.warningText)
        .padding(.horizontal, 7).padding(.vertical, 3)
        .background(Theme.warningText.opacity(0.12), in: .rect(cornerRadius: 5))
        .overlay(RoundedRectangle(cornerRadius: 5)
            .strokeBorder(Theme.warningText.opacity(0.4), lineWidth: 1))
        .hoverTip("Missing a value: set it below and sync fills it into the harness configs.",
                  pinsOnClick: false)
    }

    /// One row per known harness: logo, name, its state and the switch.
    /// On restores a stashed copy or writes the hub's definition where
    /// the server was never synced; off stashes it.
    @ViewBuilder private var harnessesSection: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Harnesses").font(Theme.cardTitle)
            ForEach(harnesses, id: \.self) { harness in
                let state = harnessState(harness)
                HStack(spacing: 10) {
                    HarnessMarkView(harness: harness, size: 16)
                    Text(HarnessMark(harness).name)
                        .font(Theme.bodySmall).foregroundStyle(Theme.textPrimary)
                    stateCaption(harness, state: state)
                    Spacer(minLength: 8)
                    if toggling.contains(harness) {
                        ProgressView().controlSize(.mini)
                    }
                    Toggle(HarnessMark(harness).name, isOn: Binding(
                        get: { state == .on },
                        set: { on in Task { await setEnabled(harness, on: on) } }))
                        .labelsHidden()
                        .toggleStyle(AccentSwitchStyle())
                        .disabled(toggling.contains(harness)
                                  || state == .blocked || state == .localOnly)
                }
                .hoverTip(stateTip(harness, state: state), pinsOnClick: false)
            }
            if server.inHub {
                Text("Off leaves the harness's file; the hub keeps the definition.")
                    .font(Theme.caption).foregroundStyle(Theme.textMuted)
            } else {
                Text("Once the hub adopts this server, the remaining harnesses above can switch it on.")
                    .font(Theme.caption).foregroundStyle(Theme.textMuted)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    @ViewBuilder private func stateCaption(_ harness: String,
                                           state: HarnessState) -> some View {
        switch state {
        case .on:
            // A definition letter flags the harnesses disagreeing with A.
            if server.groups.count > 1, let group = server.group(of: harness) {
                Text("def \(variantLetter(group))")
                    .font(Theme.caption)
                    .foregroundStyle(group == 0 ? Theme.textMuted : Theme.warningText)
            }
        case .off:
            Text("off, copy kept").font(Theme.caption).foregroundStyle(Theme.textMuted)
        case .notSynced:
            Text("not synced").font(Theme.caption).foregroundStyle(Theme.textMuted)
        case .localOnly:
            Text("commands only").font(Theme.caption).foregroundStyle(Theme.textMuted)
        case .blocked:
            Text("not in hub").font(Theme.caption).foregroundStyle(Theme.textMuted)
        }
    }

    private func stateTip(_ harness: String, state: HarnessState) -> String {
        let name = HarnessMark(harness).name
        switch state {
        case .on:
            return "On for \(name). Turning it off pulls the entry out; the hub keeps the definition."
        case .off:
            return "Off for \(name). Turning it on restores the stashed copy."
        case .notSynced:
            return "Not synced to \(name) yet. Turning it on writes the hub's definition, the same as a swe mcp sync."
        case .localOnly:
            return "\(name) only accepts servers it launches with a command; this one is at a URL."
        case .blocked:
            return "\(name) has nothing to restore: the next swe mcp sync adopts this server into the hub first."
        }
    }

    /// The live gateway's call counters for a shared server.
    @ViewBuilder private func statsSection(_ gateway: McpServerInfo.GatewayRow) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Stats").font(Theme.cardTitle)
            Facts(label: "Gateway", value: gatewayStateLine(gateway))
            Facts(label: "Calls", value: gateway.callErrors > 0
                  ? "\(gateway.calls) · \(gateway.callErrors) errors"
                  : "\(gateway.calls)")
            if let last = relativeStamp(gateway.lastCall) {
                Facts(label: "Last call", value: last)
            }
            ForEach(topTools(gateway), id: \.key) { tool in
                Facts(label: tool.key, value: "\(tool.value) calls")
            }
            if gateway.callsByTool.count > topTools(gateway).count {
                Facts(label: "More tools",
                      value: "\(gateway.callsByTool.count - topTools(gateway).count)")
            }
        }
    }

    /// Remove on the left, Close on the right; action errors land above.
    @ViewBuilder private var footer: some View {
        VStack(alignment: .leading, spacing: 8) {
            if let error {
                Text(error).font(Theme.caption).foregroundStyle(Theme.dangerText)
                    .fixedSize(horizontal: false, vertical: true)
            }
            HStack {
                Button("Remove…", role: .destructive) { confirmingRemove = true }
                    .secondaryButton()
                    .disabled(removing)
                if removing { ProgressView().controlSize(.small) }
                Spacer()
                Button("Close", role: .cancel) { dismiss() }
                    .secondaryButton()
            }
        }
    }

    /// Paste fields for the hub's unresolved ${NAME} references: swe
    /// refuses to write a harness config while one is missing.
    private var needsValues: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Needs values").font(Theme.cardTitle)
            ForEach(server.secretsMissing, id: \.self) { name in
                HStack(spacing: 8) {
                    Text(name)
                        .font(Theme.font(size: 12, design: .monospaced))
                        .foregroundStyle(Theme.textPrimary).lineLimit(1)
                    SecureField("Paste the value",
                                text: Binding(get: { secretDrafts[name] ?? "" },
                                              set: { secretDrafts[name] = $0 }))
                        .sweField(monospaced: true)
                    Button(savingSecret == name ? "Saving…" : "Save") {
                        Task { await saveSecret(name) }
                    }
                    .secondaryButton()
                    .disabled((secretDrafts[name] ?? "").isEmpty || savingSecret != nil)
                }
            }
            Text("Saved to ~/.swe/secrets/mcp/.api_keys, never versioned. "
                 + "Sync fills these in when it writes a harness config.")
                .font(Theme.caption).foregroundStyle(Theme.textMuted)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    private func saveSecret(_ name: String) async {
        let value = secretDrafts[name] ?? ""
        guard !value.isEmpty else { return }
        savingSecret = name
        error = nil
        defer { savingSecret = nil }
        do {
            try await app.swe.mcpSecretSet(name: name, value: value)
            secretDrafts[name] = ""
            await reload()
            await loadInfo()
        } catch {
            self.error = error.localizedDescription
        }
    }

    private func removeServer() async {
        removing = true
        error = nil
        defer { removing = false }
        do {
            let result = try await app.swe.mcpRemove(
                name: server.name,
                from: server.harnesses + (server.inHub ? [McpServer.hubSource] : []))
            await reload()
            if result.failed.isEmpty {
                dismiss()
            } else {
                // A copy left in a file adopts back into the hub on the
                // next sync, so keep the sheet open and say where it is.
                error = "\(server.name) could not be removed from "
                    + result.failed.map { HarnessMark($0).name }.joined(separator: ", ")
            }
        } catch {
            self.error = error.localizedDescription
        }
    }
}

/// One labelled fact in a server or service sheet: the caption column,
/// then the value, with a state arrow before it where the value is a state.
struct Facts: View {
    var label: String
    var value: String
    var arrow: StateArrows.Kind? = nil

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            Text(label).font(Theme.caption).foregroundStyle(Theme.textSecondary).frame(width: detailLabelWidth, alignment: .leading)
            HStack(alignment: .center, spacing: 6) {
                if let arrow { StateArrow(kind: arrow) }
                Text(value).font(Theme.bodySmall).foregroundStyle(Theme.textPrimary).textSelection(.enabled)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .accessibilityElement(children: .combine)
    }
}

// MARK: - Server folders

/// The folders in the servers folder: what the scan could not read, an
/// empty or missing folder, and the folders no hub server runs from yet.
/// A folder a hub server runs from shows on that server's row, with its
/// Finder and editor buttons.
private struct McpRepoSection: View {
    var model: McpServerRepoModel
    var root: URL
    var editor: CodeEditor?
    /// The hub's servers, or nil while they are not read: a folder cannot
    /// claim "Not in the hub" then.
    var hub: [McpServer]?

    var body: some View {
        if let error = model.error {
            ErrorCard(message: error)
        } else if !FileManager.default.fileExists(atPath: root.path) {
            Card {
                Label("\(displayPath(root)) doesn't exist. Set the folder in Settings > Files.",
                      systemImage: "folder.badge.questionmark")
                    .font(Theme.bodySmall).foregroundStyle(Theme.textSecondary)
            }
        } else if model.servers.isEmpty && model.isLoading {
            LoadingCard(text: "Scanning server folders…")
        } else if model.servers.isEmpty {
            Card {
                Text("No server folders in \(displayPath(root)).")
                    .font(Theme.bodySmall).foregroundStyle(Theme.textSecondary)
            }
        } else {
            // Every folder, with the hub servers that run from it: a server
            // no harness holds has no row on the pane to carry its buttons.
            let users = hub.map { McpServerRepo.hubUsage(servers: model.servers, hub: $0) } ?? [:]
            let folders = model.servers.sorted { $0.name.localizedCaseInsensitiveCompare($1.name) == .orderedAscending }
            Card(title: "Server folders", subtitle: displayPath(root)) {
                VStack(alignment: .leading, spacing: 0) {
                    ForEach(Array(folders.enumerated()), id: \.element.id) { index, folder in
                        if index > 0 { Divider().overlay(Theme.rowDivider) }
                        RepoFolderRow(folder: folder,
                                      usedBy: hub == nil ? nil : users[folder.path.standardizedFileURL.path] ?? [],
                                      editor: editor)
                            .padding(.vertical, 8)
                    }
                }
            }
        }
    }
}

/// The Local rows' folder buttons: Show in Finder and Open in the
/// editor. One folder gets plain buttons; a server backed by several
/// gives each button a menu to pick the folder.
struct FolderActions: View {
    var folders: [McpRepoServer]
    var editor: CodeEditor?

    private var single: McpRepoServer? { folders.count == 1 ? folders[0] : nil }

    var body: some View {
        HStack(spacing: 8) {
            if let folder = single {
                Button("Show in Finder", systemImage: "folder") {
                    NSWorkspace.shared.activateFileViewerSelecting([folder.path])
                }
                .iconButton()
                .help("Show \(folder.name) in Finder")
            } else if !folders.isEmpty {
                Menu {
                    ForEach(folders) { folder in
                        Button(Self.menuTitle(folder)) {
                            NSWorkspace.shared.activateFileViewerSelecting([folder.path])
                        }
                    }
                } label: { actionIcon("folder") }
                .menuStyle(.button).menuIndicator(.hidden)
                .plainButton(cornerRadius: Theme.iconButtonRadius).fixedSize()
                .help("Show in Finder")
            }
            if let editor {
                if let folder = single {
                    Button("Open in \(editor.name)", systemImage: "chevron.left.forwardslash.chevron.right") {
                        NSWorkspace.shared.open([folder.path], withApplicationAt: editor.appURL,
                                                configuration: .init())
                    }
                    .iconButton()
                    .help("Open \(folder.name) in \(editor.name)")
                } else if !folders.isEmpty {
                    Menu {
                        ForEach(folders) { folder in
                            Button(Self.menuTitle(folder)) {
                                NSWorkspace.shared.open([folder.path], withApplicationAt: editor.appURL,
                                                        configuration: .init())
                            }
                        }
                    } label: { actionIcon("chevron.left.forwardslash.chevron.right") }
                    .menuStyle(.button).menuIndicator(.hidden)
                    .plainButton(cornerRadius: Theme.iconButtonRadius).fixedSize()
                    .help("Open in \(editor.name)")
                }
            }
        }
    }

    /// "linear-mcp · main ↑1 ↓2 · Local changes" so a folder picker names
    /// its checkout the way the row's caption does, or just the name
    /// while git is still answering.
    private static func menuTitle(_ folder: McpRepoServer) -> String {
        var parts = [folder.name]
        if let git = folder.git {
            if git.isRepo {
                parts.append(git.branch ?? "detached HEAD")
                let counts = [git.ahead > 0 ? "↑\(git.ahead)" : nil,
                              git.behind > 0 ? "↓\(git.behind)" : nil].compactMap { $0 }
                if !counts.isEmpty { parts.append(counts.joined(separator: " ")) }
                if git.hasChanges { parts.append("Local changes") }
            } else {
                parts.append("Not a git repo")
            }
        }
        return parts.joined(separator: " · ")
    }

    /// The icon buttons' chrome, applied by hand since IconButtonStyle is
    /// a ButtonStyle and a Menu cannot take it.
    private func actionIcon(_ name: String) -> some View {
        Image(systemName: name)
            .font(Theme.font(size: 16))
            .foregroundStyle(Theme.textNav)
            .frame(width: Theme.iconButton, height: Theme.iconButton)
            .overlay(RoundedRectangle(cornerRadius: Theme.iconButtonRadius).strokeBorder(Theme.border, lineWidth: 1))
            .contentShape(.rect(cornerRadius: Theme.iconButtonRadius))
    }
}

/// A folder's git state as dot-separated caption pieces: the branch, the
/// ahead/behind counts and a Local changes badge; "Not a git repo" when
/// the folder isn't a repository, or a spinner while git answers.
private struct GitPieces: View {
    var folder: McpRepoServer

    var body: some View {
        if let git = folder.git {
            if git.isRepo {
                Text(git.branch ?? "detached HEAD").foregroundStyle(Theme.textSecondary)
                let counts = [git.ahead > 0 ? "↑\(git.ahead)" : nil,
                              git.behind > 0 ? "↓\(git.behind)" : nil].compactMap { $0 }
                if !counts.isEmpty {
                    Text(counts.joined(separator: " ")).foregroundStyle(Theme.textSecondary).monospacedDigit()
                }
                if git.hasChanges {
                    Text("·")
                    Badge("Local changes")
                }
            } else {
                Text("Not a git repo")
            }
        } else {
            ProgressView().controlSize(.mini)
        }
    }
}

/// A folder in the servers folder that no hub server uses yet: its name
/// as the title, "Not in the hub · main" folded into the secondary line,
/// then Show in Finder and Open in editor.
private struct RepoFolderRow: View {
    var folder: McpRepoServer
    /// nil hides the hub caption (the inventory never loaded); [] shows
    /// "Not in the hub".
    var usedBy: [String]?
    var editor: CodeEditor?

    var body: some View {
        HStack(alignment: .center, spacing: 12) {
            VStack(alignment: .leading, spacing: 2) {
                Text(folder.name)
                    .font(Theme.font(size: 14, weight: .medium, design: .monospaced))
                    .foregroundStyle(Theme.textPrimary).lineLimit(1)
                HStack(alignment: .firstTextBaseline, spacing: 4) {
                    if let usedBy {
                        Text(usedBy.isEmpty ? "Not in the hub" : "Used by \(usedBy.joined(separator: ", "))")
                            .foregroundStyle(usedBy.isEmpty ? Theme.textMuted : Theme.textSecondary)
                            .lineLimit(1)
                        Text("·")
                    }
                    GitPieces(folder: folder)
                }
                .font(Theme.caption).foregroundStyle(Theme.textMuted)
            }
            Spacer(minLength: 8)
            FolderActions(folders: [folder], editor: editor)
        }
    }
}

/// The Add sheet's local-card title: the machine whose harnesses launch a
/// command server. The Mac app manages this Mac's harnesses.
/// Read once: `Host.current()` can stall for seconds on a misconfigured
/// network, and this is read in view bodies on the main thread.
let mcpLocalTitle: String = {
    let name = SCDynamicStoreCopyComputerName(nil, nil) as String?
    return "Local: runs on \(name ?? "this Mac")"
}()
