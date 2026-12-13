import SWECore
import SwiftUI

// The Warp-Gate view's two sheets: one service (facts, keys by name, how
// agents see it, its tools) and Add custom service. Each has a body that
// draws from values alone, so every state can be laid out without an swe.
// See docs/specs/G25-warp-gate-page.md.

// MARK: - Service sheet

/// The service sheet, opened from a card. It reads the service from the
/// model's latest list, so a finished switch or a saved key shows at once.
struct WarpGateServiceSheet: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismissSheet) private var dismiss
    var initial: WarpGateService
    var model: WarpGateModel
    /// Opens the sync preview for a switch that changes harness files.
    var preview: (WarpGateChange) -> Void

    @State private var tools: WarpGateTools?
    @State private var toolsLoading = false
    @State private var toolQuery = ""
    @State private var openTools: Set<String> = []
    @State private var settingKey: String?
    @State private var keyDraft = ""
    @State private var busy: WarpGateServiceBody.Busy?
    @State private var message: String?
    @State private var failure: String?
    @State private var confirmingRemove = false

    private var service: WarpGateService {
        model.services?.services.first { $0.id == initial.id } ?? initial
    }

    /// The harnesses whose config holds this server now, from the grid's
    /// own read: the files a share or unshare has to swap an entry in.
    private var holders: [String] {
        app.mcp.server(named: service.id)?.harnesses ?? []
    }

    /// nil while the gateway's state is not known (its status could not
    /// be read): the switch then waits rather than guess.
    private var step: WarpGateShareStep? {
        model.status.map {
            .of(enabled: $0.enabled, turningOn: !service.on,
                missingKeys: service.keys.filter { !$0.saved }.map(\.name))
        }
    }

    var body: some View {
        WarpGateServiceBody(
            service: service,
            switchNote: step?.note ?? "Warp-Gate's state could not be read, so the switch waits.",
            tools: tools, toolsLoading: toolsLoading, toolQuery: $toolQuery, openTools: $openTools,
            settingKey: $settingKey, keyDraft: $keyDraft,
            busy: busy, locked: busy == nil && (model.isWriting || step == nil),
            message: message, failure: failure,
            actions: .init(
                back: { dismiss() },
                setOn: { on in Task { await setOn(on) } },
                setExpose: { expose in Task { await setExpose(expose) } },
                saveKey: { name in Task { await saveKey(name) } },
                refreshTools: { Task { await loadTools(refresh: true) } },
                update: { Task { await update() } },
                remove: { confirmingRemove = true }))
            .task { await loadTools(refresh: false) }
            .confirmationDialog("Remove \(service.title)?", isPresented: $confirmingRemove) {
                Button("Remove", role: .destructive) { Task { await remove() } }
            } message: {
                let places = holders.map { HarnessMark($0).name } + ["SWE hub"]
                Text("It goes from \(places.joined(separator: ", ")). Saved key values stay.")
            }
    }

    /// One action at a time, with its failure shown in the sheet.
    private func run(_ what: WarpGateServiceBody.Busy, _ work: () async throws -> Void) async {
        guard busy == nil else { return }
        busy = what
        failure = nil
        message = nil
        defer { busy = nil }
        do {
            try await work()
        } catch {
            failure = error.localizedDescription
        }
    }

    /// The On switch. Where harness files have to swap an entry the sync
    /// preview comes first and nothing changes until it is confirmed;
    /// elsewhere only the hub flag changes.
    private func setOn(_ on: Bool) async {
        guard let enabled = model.status?.enabled else {
            failure = "Warp-Gate's state could not be read. Close the sheet and try again."
            return
        }
        let missing = service.keys.filter { !$0.saved }.map(\.name)
        switch WarpGateShareStep.of(enabled: enabled, turningOn: on, missingKeys: missing) {
        case .preview:
            preview(on ? .share(service: service.id, title: service.title)
                       : .unshare(service: service.id, title: service.title))
        case .direct:
            await run(.onSwitch) {
                try await model.setShared(service.id, on: on, swe: app.swe)
                await app.mcp.load(swe: app.swe, for: app.swePath)
                // Turned off with a key missing: say where it is now.
                if enabled && !on && !missing.isEmpty {
                    message = WarpGateShareStep.offNote(missingKeys: missing)
                }
            }
        }
    }

    /// On demand or listed. Where the harness allow rules follow it, their
    /// sync is owed from then on and its preview opens, as a switch's does.
    private func setExpose(_ expose: String) async {
        var owed: WarpGateChange?
        await run(.expose) { owed = try await model.setExpose(service.id, expose: expose, swe: app.swe) }
        if let owed { preview(owed) }
    }

    private func saveKey(_ name: String) async {
        let value = keyDraft
        guard !value.isEmpty else { return }
        await run(.key(name)) {
            // On stdin, never in argv: see `mcpSecretSet`.
            try await model.setSecret(name, value: value, swe: app.swe)
            keyDraft = ""
            settingKey = nil
        }
    }

    private func loadTools(refresh: Bool) async {
        toolsLoading = true
        defer { toolsLoading = false }
        do {
            tools = try await model.tools(service.id, refresh: refresh, swe: app.swe)
            if refresh { await model.load(swe: app.swe) }
        } catch where refresh && tools != nil {
            // The list already read stays up; say why it was not listed again.
            failure = error.localizedDescription
        } catch {
            // No list to show: say why where the list would be.
            tools = WarpGateTools(service: service.id, tools: nil, error: error.localizedDescription)
        }
    }

    private func update() async {
        await run(.update) {
            message = try await model.update(service.id, swe: app.swe).sentence
            await loadTools(refresh: false)
        }
    }

    private func remove() async {
        await run(.remove) {
            let result = try await model.remove(service.id, from: holders + [McpServer.hubSource],
                                                swe: app.swe)
            await app.mcp.load(swe: app.swe, for: app.swePath)
            if result.failed.isEmpty {
                dismiss()
            } else {
                throw WarpGateFailure(message: "\(service.title) could not be removed from "
                                      + result.failed.map { HarnessMark($0).name }.joined(separator: ", "))
            }
        }
    }
}

/// The service sheet's content, from values alone.
struct WarpGateServiceBody: View {
    /// What is running, so its control shows a spinner and the rest wait.
    enum Busy: Equatable {
        case onSwitch, expose, update, remove
        case key(String)
    }

    struct Actions {
        var back: () -> Void = {}
        var setOn: (Bool) -> Void = { _ in }
        var setExpose: (String) -> Void = { _ in }
        var saveKey: (String) -> Void = { _ in }
        var refreshTools: () -> Void = {}
        var update: () -> Void = {}
        var remove: () -> Void = {}
    }

    var service: WarpGateService
    /// What the On switch will do to harness files.
    var switchNote: String
    /// nil until the first read lands.
    var tools: WarpGateTools?
    var toolsLoading: Bool
    @Binding var toolQuery: String
    @Binding var openTools: Set<String>
    /// The key whose paste field is open.
    @Binding var settingKey: String?
    @Binding var keyDraft: String
    var busy: Busy?
    /// Another change is running elsewhere (or the gateway's state is not
    /// known): every control here waits for it.
    var locked = false
    /// A finished action's result ("Updated to … and restarted").
    var message: String?
    var failure: String?
    var actions: Actions

    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    private static let iconSize: CGFloat = 40
    private static let toolsHeight: CGFloat = 260
    /// Up to this many tools sit in the sheet; more scroll in a box.
    private static let unscrolledTools = 6

    private var motion: Animation? { reduceMotion ? nil : .easeOut(duration: Theme.fadeDuration) }
    private var mark: WarpGateStateMark { .of(service.state) }

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            header
            Divider().overlay(Theme.border)
            facts
            Divider().overlay(Theme.border)
            keys
            Divider().overlay(Theme.border)
            exposure
            Divider().overlay(Theme.border)
            toolsSection
            Divider().overlay(Theme.border)
            footer
        }
        .sheetScaffold(width: 560)
        .animation(motion, value: settingKey)
        .animation(motion, value: openTools)
        .animation(motion, value: service)
        .animation(motion, value: tools)
    }

    // Back to Services, then the icon, the title, where it comes from and
    // its id, and the On switch.
    private var header: some View {
        VStack(alignment: .leading, spacing: 12) {
            Button(action: actions.back) {
                Label("Services", systemImage: "chevron.left")
                    .font(Theme.control).foregroundStyle(Theme.textSecondary)
            }
            .buttonStyle(.plain)
            .accessibilityLabel("Back to Services")
            HStack(alignment: .center, spacing: 12) {
                WarpGateIcon(id: service.id, title: service.title, size: Self.iconSize, icon: service.icon)
                VStack(alignment: .leading, spacing: 4) {
                    Text(service.title)
                        .font(Theme.sectionTitle).tracking(-0.5)
                        .foregroundStyle(Theme.textPrimary).lineLimit(1)
                    HStack(spacing: 6) {
                        Text(service.isBuiltIn ? "Built in" : "Custom")
                            .font(Theme.caption).foregroundStyle(Theme.textSecondary)
                        if let repo = service.repo {
                            Text("·").font(Theme.caption).foregroundStyle(Theme.textMuted)
                            WarpGateCode(repo).accessibilityLabel("Repository \(repo)")
                        }
                        Text("·").font(Theme.caption).foregroundStyle(Theme.textMuted)
                        WarpGateCode(service.id).accessibilityLabel("Id \(service.id)")
                    }
                }
                Spacer(minLength: 8)
                if busy == .onSwitch {
                    ProgressView().controlSize(.small).frame(width: 36, height: 20)
                } else {
                    Toggle("On", isOn: Binding(get: { service.on }, set: actions.setOn))
                        .labelsHidden()
                        .toggleStyle(AccentSwitchStyle())
                        .disabled(busy != nil || locked || (!service.on && !service.gateable))
                        .accessibilityLabel("\(service.title) on")
                }
            }
            if !service.description.isEmpty {
                Text(service.description)
                    .font(Theme.bodySmall).foregroundStyle(Theme.textSecondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Text(!service.on && !service.gateable
                 ? "\(WarpGate.reason(service.whyNot)), so it stays per harness."
                 : switchNote)
                .font(Theme.caption).foregroundStyle(Theme.textMuted)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    private var facts: some View {
        VStack(alignment: .leading, spacing: 8) {
            Facts(label: "State", value: mark.word, arrow: mark.arrow)
            if let error = service.error, !error.isEmpty {
                // The message of a service in error, under its state.
                Text(error)
                    .font(Theme.caption).foregroundStyle(Theme.dangerText)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.leading, detailLabelWidth + 10)
                    .textSelection(.enabled)
            }
            Facts(label: "Tools", value: service.toolsFact)
            Facts(label: "Calls", value: service.callsFact)
            Facts(label: "Last call", value: WarpGate.ago(service.lastCall) ?? "Never")
        }
    }

    // One row per key name. Values are never shown or fetched: the row
    // says only whether one is saved, and the field takes a new one.
    private var keys: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Keys").font(Theme.cardTitle).foregroundStyle(Theme.textPrimary)
            if service.keys.isEmpty {
                Text("No key needed.").font(Theme.caption).foregroundStyle(Theme.textMuted)
            }
            ForEach(service.keys, id: \.name) { key in
                VStack(alignment: .leading, spacing: 6) {
                    HStack(spacing: 10) {
                        WarpGateCode(key.name)
                        Text(key.saved ? "Saved" : "Missing")
                            .font(Theme.caption)
                            .foregroundStyle(key.saved ? Theme.textSecondary : Theme.warningText)
                        Spacer(minLength: 8)
                        if settingKey != key.name {
                            Button(key.saved ? "Replace" : "Set") {
                                keyDraft = ""
                                settingKey = key.name
                            }
                            .secondaryButton()
                            .disabled(busy != nil || locked)
                            .accessibilityLabel("\(key.saved ? "Replace" : "Set") \(key.name)")
                        }
                    }
                    if settingKey == key.name {
                        HStack(spacing: 8) {
                            SecureField("Paste the value", text: $keyDraft)
                                .sweField(monospaced: true)
                                .accessibilityLabel("Value for \(key.name)")
                            Button("Cancel") {
                                keyDraft = ""
                                settingKey = nil
                            }
                            .secondaryButton()
                            .disabled(busy == .key(key.name))
                            Button(busy == .key(key.name) ? "Saving…" : "Save") { actions.saveKey(key.name) }
                                .primaryButton()
                                .disabled(keyDraft.isEmpty || busy != nil || locked)
                        }
                        .transition(.opacity)
                    }
                }
            }
            if !service.keys.isEmpty {
                Text("swe stores the values in ~/.swe/secrets and never shows them here.")
                    .font(Theme.caption).foregroundStyle(Theme.textMuted)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    private var exposure: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 8) {
                Text("How agents see it").font(Theme.cardTitle).foregroundStyle(Theme.textPrimary)
                Spacer(minLength: 8)
                if busy == .expose { ProgressView().controlSize(.small) }
                Tabs(options: [(WarpGate.onDemand, "On demand"), (WarpGate.listed, "Listed")],
                     selection: Binding(get: { service.expose }, set: { value in
                         if value != service.expose { actions.setExpose(value) }
                     }), style: .segmented)
                    .disabled(busy != nil || locked)
            }
            VStack(alignment: .leading, spacing: 4) {
                exposeLine("On demand", service.exposeNote(WarpGate.onDemand),
                           chosen: service.expose != WarpGate.listed)
                exposeLine("Listed", service.exposeNote(WarpGate.listed),
                           chosen: service.expose == WarpGate.listed)
            }
        }
    }

    private func exposeLine(_ name: String, _ note: String, chosen: Bool) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            Text(name).font(Theme.caption)
                .foregroundStyle(chosen ? Theme.textPrimary : Theme.textSecondary)
                .frame(width: detailLabelWidth, alignment: .leading)
            Text(note).font(Theme.caption)
                .foregroundStyle(chosen ? Theme.textSecondary : Theme.textMuted)
                .fixedSize(horizontal: false, vertical: true)
        }
        .accessibilityElement(children: .combine)
    }

    private var toolsSection: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 8) {
                Text("Tools").font(Theme.cardTitle).foregroundStyle(Theme.textPrimary)
                if let count = tools?.tools?.count {
                    Text("\(count)").font(Theme.caption).foregroundStyle(Theme.textMuted).monospacedDigit()
                }
                if tools?.stale == true {
                    Badge("Out of date")
                        .help("The hub entry changed after this list was made.")
                }
                Spacer(minLength: 8)
                if toolsLoading {
                    ProgressView().controlSize(.small)
                } else {
                    Button("List again") { actions.refreshTools() }
                        .secondaryButton()
                        .disabled(busy != nil || locked || !service.on)
                        .help(service.on ? "Starts the service once and asks what it offers"
                              : "Turn the service on to list its tools")
                }
            }
            if let listed = tools?.tools {
                SearchField(prompt: "Search tools", text: $toolQuery)
                let shown = tools?.matching(toolQuery) ?? []
                if shown.isEmpty {
                    Text(listed.isEmpty ? "The service answered with no tools." : "No tools match.")
                        .font(Theme.caption).foregroundStyle(Theme.textMuted)
                } else if shown.count <= Self.unscrolledTools {
                    toolRows(shown)
                } else {
                    ScrollView { toolRows(shown) }
                        .frame(height: Self.toolsHeight)
                }
            } else if tools == nil {
                VStack(alignment: .leading, spacing: 8) {
                    ForEach(0..<3, id: \.self) { _ in SkeletonBlock(width: nil, height: 12) }
                }
                .accessibilityLabel("Reading the tools")
            } else {
                Text("Not listed yet. warp-gate lists a service's tools the first time it starts.")
                    .font(Theme.caption).foregroundStyle(Theme.textMuted)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if let error = tools?.error, !error.isEmpty {
                Text(error).font(Theme.caption).foregroundStyle(Theme.dangerText)
                    .fixedSize(horizontal: false, vertical: true)
                    .textSelection(.enabled)
            }
        }
    }

    private func toolRows(_ tools: [WarpGateTools.Tool]) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            ForEach(Array(tools.enumerated()), id: \.element.id) { index, tool in
                if index > 0 { Divider().overlay(Theme.rowDivider) }
                toolRow(tool)
            }
        }
    }

    /// The tool's name and its chip; a click opens its description.
    private func toolRow(_ tool: WarpGateTools.Tool) -> some View {
        let open = openTools.contains(tool.name)
        return VStack(alignment: .leading, spacing: 6) {
            Button {
                if open { openTools.remove(tool.name) } else { openTools.insert(tool.name) }
            } label: {
                HStack(spacing: 8) {
                    Image(systemName: "chevron.right")
                        .font(Theme.font(size: 10, weight: .semibold))
                        .foregroundStyle(Theme.textMuted)
                        .rotationEffect(.degrees(open ? 90 : 0))
                        .frame(width: 12)
                    Text(tool.name)
                        .font(Theme.font(size: 12, design: .monospaced))
                        .foregroundStyle(Theme.textPrimary).lineLimit(1).truncationMode(.middle)
                    Spacer(minLength: 8)
                    Badge(tool.readOnly ? "Read only" : "Can write")
                }
                .contentShape(.rect)
            }
            .buttonStyle(.plain)
            .accessibilityLabel("\(tool.name), \(tool.readOnly ? "read only" : "can write")")
            .accessibilityHint(open ? "Hides the description" : "Shows the description")
            if open {
                Text(tool.description.isEmpty ? "No description." : tool.description)
                    .font(Theme.caption).foregroundStyle(Theme.textSecondary)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.leading, 20)
                    .textSelection(.enabled)
                    .transition(.opacity)
            }
        }
        .padding(.vertical, 7)
    }

    private var footer: some View {
        VStack(alignment: .leading, spacing: 8) {
            if let failure {
                Text(failure).font(Theme.caption).foregroundStyle(Theme.dangerText)
                    .fixedSize(horizontal: false, vertical: true)
                    .textSelection(.enabled)
            }
            if let message {
                Text(message).font(Theme.caption).foregroundStyle(Theme.textSecondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            HStack(spacing: 8) {
                if !service.isBuiltIn {
                    Button("Remove…", role: .destructive, action: actions.remove)
                        .secondaryButton()
                        .disabled(busy != nil || locked)
                }
                if service.dir != nil {
                    Button(busy == .update ? "Updating…" : "Update", action: actions.update)
                        .secondaryButton()
                        .disabled(busy != nil || locked)
                        .help("Pull its code again, rebuild and restart it")
                }
                if busy == .update || busy == .remove { ProgressView().controlSize(.small) }
                Spacer()
                Button("Done", action: actions.back)
                    .secondaryButton()
                    .keyboardShortcut(.cancelAction)
            }
        }
    }
}

// MARK: - Add custom service

/// Adds a server of the user's own to the hub and, unless it keeps state
/// per session, puts it behind the gate.
struct WarpGateAddCustomSheet: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismissSheet) private var dismiss
    var model: WarpGateModel
    /// Called with the new service's name once it is in the hub and on.
    var added: (String) -> Void

    @State private var form = WarpGateCustomService()
    @State private var tried = false
    @State private var working = false
    @State private var failure: String?

    /// Every name the hub or a harness already uses.
    private var existing: Set<String> {
        var names = Set(model.services?.services.map(\.id) ?? [])
        if case .loaded(let inventory) = app.mcp.state { names.formUnion(inventory.servers.map(\.name)) }
        return names
    }

    var body: some View {
        WarpGateAddCustomBody(form: $form, problems: form.problems(existing: existing), tried: tried,
                              working: working, failure: failure,
                              cancel: { dismiss() }, add: { Task { await add() } })
    }

    private func add() async {
        tried = true
        guard form.problems(existing: existing).isEmpty else { return }
        // The form as submitted: the fields wait while it runs, and what
        // follows reads this copy, never the live fields.
        let submitted = form
        working = true
        failure = nil
        defer { working = false }
        do {
            try await model.addCustom(submitted, swe: app.swe)
            await app.mcp.load(swe: app.swe, for: app.swePath)
            dismiss()
            // Shared or not, no harness has it yet: offer its sync.
            added(submitted.trimmedName)
        } catch {
            failure = error.localizedDescription
            await app.mcp.load(swe: app.swe, for: app.swePath)
        }
    }
}

/// The add sheet's content, from values alone. A field's problem shows
/// once Add was tried, or as soon as the field holds something.
struct WarpGateAddCustomBody: View {
    enum Runs: Hashable { case command, url }

    @Binding var form: WarpGateCustomService
    var problems: WarpGateCustomService.Problems
    var tried: Bool
    var working: Bool
    var failure: String?
    var cancel: () -> Void
    var add: () -> Void

    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    private func shown(_ problem: String?, touched: Bool) -> String? {
        (tried || touched) ? problem : nil
    }

    var body: some View {
        let nameProblem = shown(problems.name, touched: !form.name.isEmpty)
        let commandProblem = shown(problems.command, touched: !form.commandLine.isEmpty)
        let keysProblem = shown(problems.keys, touched: !form.keys.isEmpty)
        VStack(alignment: .leading, spacing: 16) {
            Text("Add custom service").font(Theme.sectionTitle).tracking(-0.5).foregroundStyle(Theme.textPrimary)
            FormField("Display name", hint: nameProblem ?? "Also its id in the hub and in every harness.",
                      problem: nameProblem != nil) {
                TextField("notes", text: $form.name).sweField()
                    .accessibilityLabel("Display name")
                    .disabled(working)
            }
            FormField("Runs as", hint: "A service reached at a URL is not supported yet.") {
                Tabs(options: [(Runs.command, "Command"), (Runs.url, "URL")],
                     selection: .constant(Runs.command), style: .segmented, disabled: [.url])
            }
            FormField("Command", hint: commandProblem ?? "What starts it, as you would type it in a terminal.",
                      problem: commandProblem != nil) {
                TextField("npx -y @modelcontextprotocol/server-memory", text: $form.commandLine)
                    .sweField(monospaced: true)
                    .accessibilityLabel("Command")
                    .disabled(working)
            }
            FormField("Keys it needs",
                      hint: keysProblem ?? "Names only, separated by commas. Set each value in the service's sheet afterwards.",
                      problem: keysProblem != nil) {
                TextField("NOTES_TOKEN, NOTES_WORKSPACE", text: $form.keys)
                    .sweField(monospaced: true)
                    .accessibilityLabel("Keys it needs")
                    .disabled(working)
            }
            Toggle(isOn: $form.stateful) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Keeps state per session, so don't share it")
                        .font(Theme.bodySmall).foregroundStyle(Theme.textPrimary)
                    Text("A browser or a REPL: each session needs its own copy, so it stays per harness.")
                        .font(Theme.caption).foregroundStyle(Theme.textMuted)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            .toggleStyle(.checkbox)
            .disabled(working)
            if let failure {
                Text(failure).font(Theme.caption).foregroundStyle(Theme.dangerText)
                    .fixedSize(horizontal: false, vertical: true)
                    .textSelection(.enabled)
            }
            HStack(spacing: 8) {
                Spacer()
                if working { ProgressView().controlSize(.small) }
                Button("Cancel", role: .cancel, action: cancel)
                    .secondaryButton()
                    .keyboardShortcut(.cancelAction)
                    .disabled(working)
                Button(working ? "Adding…" : "Add", action: add)
                    .primaryButton()
                    .keyboardShortcut(.defaultAction)
                    .disabled(working || (tried && !problems.isEmpty))
            }
        }
        .sheetScaffold()
        .animation(reduceMotion ? nil : .easeOut(duration: Theme.fadeDuration), value: problems)
    }
}
