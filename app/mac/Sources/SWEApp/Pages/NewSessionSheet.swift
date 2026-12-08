import SWECore
import SwiftUI

/// The general new-session sheet: a machine, a folder, a launchable
/// harness and the first prompt, then `POST /v1/sessions` and a poll of
/// the launch until it names the session it became — the same flow the
/// web app's `nsStart()` and the iPhone's NewSessionView run. A started
/// key closes the sheet and opens the chat in Sessions.
struct NewSessionSheet: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismissSheet) private var dismiss

    /// `GET /v1/machines` and `/v1/sessions`, asked once per open.
    @State private var machines: [HubMachine]?
    /// Every row the hub listed, the ones that can launch nothing too:
    /// they say whether an empty `machines` means "update swe".
    @State private var listedMachines: [HubMachine] = []
    @State private var machinesError: String?
    @State private var sessions: [HubSessionRow] = []

    @State private var machineId: String?
    @State private var harness: String?
    /// A harness the user picked stays: the folder default only
    /// improves the *default*.
    @State private var harnessTouched = false
    @State private var folder = ""
    @State private var folderQuery = ""
    @State private var prompt = ""
    /// The launch `model` menu's state; a harness or machine change
    /// refits it (`ModelPick.refit`).
    @State private var modelPick = ModelPick()
    /// The Autonomy checkbox: on until the user turns it off. What the
    /// launch actually takes is gated per harness by `takesYolo`.
    @State private var yolo = true
    /// The Provider menu's pick: a slug from the machine row's
    /// `providers_at_launch`, nil for "Harness default". A harness or
    /// machine change drops a slug no longer offered (`refitProvider`).
    @State private var provider: String?
    /// The folder browser's place; non-nil swaps the form for it.
    @State private var browse: FolderBrowse?
    @State private var flow = IssueLaunchFlow()
    /// The running launch, so Cancel stops it before it can open a chat
    /// behind a sheet that is gone.
    @State private var launchTask: Task<Void, Never>?

    private static let columns = Array(repeating: GridItem(.flexible(), spacing: 8), count: 4)
    /// How many recent folders list under the field, like the web sheet.
    private static let foldersShown = 6

    /// This Mac's hub machine id from machine.json, read once by load():
    /// as a computed property it read and decoded the file on every body
    /// pass and inside each `first(where:)`.
    @State private var localMachineId: String?

    /// The hub's own machine: the one this Mac's hub runs on, else the
    /// listing's first row. Satellite machines can launch but their
    /// folders can't be browsed from the hub.
    private var hubMachineId: String? {
        localMachineId ?? machines?.first?.id
    }

    private var machine: HubMachine? {
        guard let machines else { return nil }
        return machines.first { $0.id == machineId } ?? machines.first
    }

    private var offered: [String] {
        machine.map { NewSessionOptions.harnesses(on: $0) } ?? []
    }

    /// Recent folders on the picked machine, filtered by the query,
    /// capped for the list.
    private var recentFolders: [String] {
        let all = machine.map { NewSessionOptions.folders(on: $0.id, sessions: sessions) } ?? []
        return Array(NewSessionOptions.matching(all, query: folderQuery).prefix(Self.foldersShown))
    }

    /// The harness a typed or picked folder re-defaults to — the one
    /// last used there, when it is on offer.
    private var untracked: Bool {
        guard let machine, let harness else { return false }
        return (machine.untrackedHarnesses ?? []).contains(harness)
    }

    /// Whether a launch on the picked machine honours a `model` for
    /// the picked harness — the Model field's enabled state.
    private var takesModel: Bool {
        LaunchOptions.takesModel(harness, on: machine)
    }

    /// Whether a launch on the picked machine honours `yolo` for the
    /// picked harness — the Autonomy checkbox's enabled state.
    private var takesYolo: Bool {
        LaunchOptions.takesYolo(harness, on: machine)
    }

    private var ready: Bool {
        (harness.map { offered.contains($0) } ?? false) && !machinesPending
            && folder.trimmingCharacters(in: .whitespaces).hasPrefix("/")
            && !prompt.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    private var machinesPending: Bool { machines == nil }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("New session")
                .font(Theme.sectionTitle).foregroundStyle(Theme.textPrimary)
            if let browse {
                browser(browse)
            } else {
                form
            }
            LaunchStatus(flow: flow)
            footer
        }
        .sheetScaffold(width: 700)
        // A click on the scrim or Esc closes it only while nothing runs;
        // Cancel stops a running launch first.
        .onSheetDismissRequest { if !flow.busy { dismiss() } }
        .task { await load() }
        .onChange(of: harness) { refitProvider(); prefillModel() }
        // A machine switch re-fills even when the harness stays: the
        // last-used models are the new machine's own.
        .onChange(of: machineId) { refitProvider(); prefillModel() }
        // A picked provider re-defaults an untouched Model menu (#526).
        .onChange(of: provider) { prefillModel() }
        .onDisappear { launchTask?.cancel() }
    }

    // MARK: - form

    @ViewBuilder private var form: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                machineSection
                harnessSection
                HStack(alignment: .top, spacing: 16) {
                    modelSection
                    providerSection
                }
                yoloSection
                folderSection
                promptSection
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .disabled(flow.busy)
        }
        // No fixed cap: the sheet card already stops at the window less its
        // margin, so a tall window shows the whole folder list instead of
        // cutting the second row in half at 540pt.
        .frame(maxHeight: .infinity)
    }

    private var machineSection: some View {
        group("Machine") {
            if let machinesError {
                Label(machinesError, systemImage: "exclamationmark.triangle")
                    .font(Theme.caption).foregroundStyle(Theme.warningText)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if let machines {
                if machines.isEmpty {
                    Text(NewSessionOptions.noMachineMessage(listedMachines))
                        .font(Theme.bodySmall).foregroundStyle(Theme.textSecondary)
                        .fixedSize(horizontal: false, vertical: true)
                } else {
                    SelectMenu(label: "On", symbol: "desktopcomputer",
                               options: machines.map { ($0.id, machineTitle($0)) },
                               selection: Binding(get: { machine?.id ?? "" },
                                                  set: { pick(machine: $0) }),
                               width: 280)
                }
            } else {
                HStack(spacing: 8) {
                    ProgressView().controlSize(.small)
                    Text("Reading the machines…")
                        .font(Theme.caption).foregroundStyle(Theme.textSecondary)
                }
            }
        }
    }

    private func machineTitle(_ machine: HubMachine) -> String {
        machine.online == false ? "\(machine.displayName) (offline)" : machine.displayName
    }

    private var harnessSection: some View {
        group("Harness") {
            if machines == nil {
                // Placeholder tiles while the machines load: the card keeps
                // its shape instead of a blank gap that jumps when they land.
                LazyVGrid(columns: Self.columns, spacing: 8) {
                    ForEach(0..<8, id: \.self) { _ in
                        RoundedRectangle(cornerRadius: 12).fill(Theme.subtle).frame(height: 44)
                    }
                }
                .accessibilityLabel("Loading harnesses")
            } else if offered.isEmpty {
                Text("This machine can't start any harness. Install one there, or turn it back on in Settings › Providers.")
                    .font(Theme.bodySmall).foregroundStyle(Theme.textSecondary)
                    .fixedSize(horizontal: false, vertical: true)
            } else {
                LazyVGrid(columns: Self.columns, spacing: 8) {
                    ForEach(offered, id: \.self) { id in
                        HarnessTile(harness: id, isOn: harness == id) {
                            harness = id
                            harnessTouched = true
                        }
                    }
                }
                if untracked {
                    Text("SWE can't read \(NewSessionOptions.name(harness ?? "", on: machine, sessions: sessions)) sessions yet: it starts, but no chat opens.")
                        .font(Theme.caption).foregroundStyle(Theme.warningText)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
    }

    /// The launch `model` pick (#914). Only a machine row that reports
    /// `model_at_launch` gets the row: an older build would take the
    /// pick and silently drop it. A harness outside the list keeps the
    /// menu disabled — its launch always runs the default.
    @ViewBuilder private var modelSection: some View {
        if LaunchOptions.showsModel(on: machine) {
            group("Model") {
                ModelMenu(recent: LaunchOptions.recentModels(harness, on: machine),
                          pick: $modelPick, supported: takesModel)
            }
        }
    }

    /// The launch `provider` pick (#526), beside the Model menu. Only a
    /// machine row that reports `providers_at_launch` with a non-empty
    /// list for the picked harness gets it: an older build would drop
    /// the pick, and a harness with no keyed provider has no choice to
    /// make. "Harness default" sends nothing.
    @ViewBuilder private var providerSection: some View {
        if LaunchOptions.showsProvider(harness, on: machine) {
            group("Provider") {
                SelectMenu(options: providerOptions,
                           selection: Binding(
                               get: { LaunchOptions.provider(provider, harness: harness,
                                                             on: machine) ?? "" },
                               set: { provider = $0.isEmpty ? nil : $0 }),
                           width: 220,
                           symbols: ["": "sparkles"])
            }
        }
    }

    /// "Harness default" (value "") and each offered slug under its
    /// `provider_names` label.
    private var providerOptions: [(value: String, title: String)] {
        [("", "Harness default")] + LaunchOptions.providers(harness, on: machine).map {
            ($0, LaunchOptions.providerName($0, on: machine))
        }
    }

    /// The launch `yolo` switch, on by default. Only a machine row that
    /// reports `yolo_at_launch` gets the row: an older build would take
    /// the flag and silently drop it. A harness outside the list shows
    /// the box off and disabled — its launch runs the usual checks.
    @ViewBuilder private var yoloSection: some View {
        if LaunchOptions.showsYolo(on: machine) {
            group("Autonomy") {
                Toggle("YOLO mode: run without approval prompts",
                       isOn: Binding(get: { yolo && takesYolo },
                                     set: { yolo = $0 }))
                    .toggleStyle(.checkbox)
                    .font(Theme.caption)
                    .disabled(!takesYolo)
                if let harness, !takesYolo {
                    Text("\(NewSessionOptions.name(harness, on: machine, sessions: sessions)) can't start with approvals bypassed: it runs its usual checks.")
                        .font(Theme.caption).foregroundStyle(Theme.textSecondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
    }

    private var folderSection: some View {
        group("Folder") {
            TextField("/absolute/path", text: $folder)
                .sweField(monospaced: true)
                .onChange(of: folder) { _, _ in harnessFromFolder() }
            let recent = recentFolders
            if !recent.isEmpty || !folderQuery.isEmpty {
                SearchField(prompt: "Recent folders on this machine — type to filter",
                            text: $folderQuery)
                VStack(spacing: 0) {
                    if recent.isEmpty {
                        Text("No recent folders match.")
                            .font(Theme.caption).foregroundStyle(Theme.textMuted)
                            .padding(.vertical, 6)
                    }
                    ForEach(Array(recent.enumerated()), id: \.element) { index, path in
                        Button { pick(folder: path) } label: {
                            Text(displayPath(path))
                                .font(Theme.font(size: 13, design: .monospaced))
                                .foregroundStyle(path == folder ? Theme.textPrimary : Theme.textSecondary)
                                .lineLimit(1).truncationMode(.middle)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .padding(.horizontal, 10).padding(.vertical, 6)
                                .contentShape(.rect)
                        }
                        .plainButton(cornerRadius: 0)
                        if index < recent.count - 1 { Divider().overlay(Theme.rowDivider) }
                    }
                }
            }
            // Only the hub machine's disk is listable from here — a
            // satellite's Browse asks the hub for a folder it can't see.
            if let m = machine, m.id == hubMachineId {
                Button {
                    browse = FolderBrowse(path: folder.trimmingCharacters(in: .whitespaces))
                } label: {
                    Text("Browse this machine's folders…")
                        .font(Theme.caption).foregroundStyle(Theme.link)
                }
                .plainButton()
            }
        }
    }

    private var promptSection: some View {
        group("First prompt") {
            TextField("What should the agent do?", text: $prompt, axis: .vertical)
                .lineLimit(4...10)
                .sweField(multiline: true)
        }
    }

    // MARK: - folder browser

    /// Subfolders of `browse.path` on the hub machine, one level at a
    /// time; "Use this folder" writes the field and goes back.
    private func browser(_ browse: FolderBrowse) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            group("Choose a folder") {
                Text(displayPath(browse.path.isEmpty ? "/" : browse.path))
                    .font(Theme.font(size: 12, design: .monospaced))
                    .foregroundStyle(Theme.textSecondary)
                    .lineLimit(1).truncationMode(.head)
                if browse.loading {
                    HStack(spacing: 8) {
                        ProgressView().controlSize(.small)
                        Text("Listing folders…").font(Theme.caption).foregroundStyle(Theme.textSecondary)
                    }
                    .frame(minHeight: 120)
                } else {
                    if let error = browse.error {
                        Label(error, systemImage: "exclamationmark.triangle")
                            .font(Theme.caption).foregroundStyle(Theme.warningText)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    ScrollView {
                        VStack(spacing: 0) {
                            if let parent = browse.parent {
                                browseRow(name: "..", path: parent)
                                Divider().overlay(Theme.rowDivider)
                            }
                            ForEach(Array(browse.folders.enumerated()), id: \.element.id) { index, entry in
                                browseRow(name: "\(entry.name)/", path: entry.path)
                                if index < browse.folders.count - 1 { Divider().overlay(Theme.rowDivider) }
                            }
                            if browse.folders.isEmpty, browse.parent == nil {
                                Text("No subfolders here.").font(Theme.caption)
                                    .foregroundStyle(Theme.textMuted)
                                    .padding(.vertical, 8)
                            }
                        }
                    }
                    .frame(minHeight: 120, maxHeight: 300)
                }
            }
        }
        .task(id: browse.asked) { await browseFolders(browse) }
    }

    private func browseRow(name: String, path: String) -> some View {
        Button { descend(to: path) } label: {
            Text(name)
                .font(Theme.font(size: 13, design: .monospaced))
                .foregroundStyle(Theme.textPrimary)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.horizontal, 10).padding(.vertical, 6)
                .contentShape(.rect)
        }
        .plainButton(cornerRadius: 0)
    }

    private func descend(to path: String) {
        browse = FolderBrowse(path: path)
    }

    private func browseFolders(_ place: FolderBrowse) async {
        var place = place
        place.loading = true
        browse = place
        do {
            let listing = try await app.hub.withClient {
                try await $0.folders(path: place.path.isEmpty ? nil : place.path)
            }
            guard browse?.asked == place.asked else { return }
            // The hub's spelling of the folder ("~" expanded); `asked`
            // stays, so the task keyed on it doesn't list it again.
            place.path = listing.path
            place.parent = listing.parent
            place.folders = listing.folders
            place.error = listing.truncated == true
                ? "This folder has too many entries to list fully." : nil
            place.loading = false
            browse = place
        } catch is CancellationError {
        } catch {
            guard browse?.asked == place.asked else { return }
            place.loading = false
            place.error = (error as? HubError)?.message ?? error.localizedDescription
            browse = place
        }
    }

    // MARK: - footer

    private var footer: some View {
        HStack(spacing: 10) {
            Text("Runs under tmux on the machine. The chat opens once the session shows up.")
                .font(Theme.caption).foregroundStyle(Theme.textMuted)
                .lineLimit(2)
            Spacer(minLength: 12)
            if browse != nil {
                Button("Back") { browse = nil }
                    .secondaryButton()
                    .fixedSize()
                Button("Use this folder") { useBrowsed() }
                    .primaryButton()
                    .fixedSize()
                    .disabled(browse?.loading != false)
            } else {
                LaunchFormButtons(flow: flow, ready: ready, startTip: "Start the session",
                              cancel: { launchTask?.cancel(); dismiss() },
                              start: { launchTask = Task { await start() } })
            }
        }
    }

    @ViewBuilder
    private func group<Content: View>(_ title: String,
                                      @ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(title).font(Theme.caption).foregroundStyle(Theme.textMuted)
            content()
        }
    }

    // MARK: - state + actions

    /// The sheet's folder browse state for one path.
    private struct FolderBrowse: Equatable {
        /// The folder shown, as the hub spelled it once it answered.
        var path: String
        /// The folder asked for, which keys the listing task.
        var asked: String
        var parent: String?
        var folders: [HubFolderListing.Entry] = []
        var error: String?
        var loading = false

        init(path: String) {
            self.path = path
            asked = path
        }
    }

    /// One read of machines and sessions: the pickers and the folder
    /// and harness defaults derive from these.
    private func load() async {
        let home = FileManager.default.homeDirectoryForCurrentUser
        localMachineId = await offMain { IssueResolve.localMachineId(home: home) }
        do {
            async let machinesCall = app.hub.withClient { try await $0.machines() }
            // The rows only suggest a folder and harness: a hub still
            // reading its sessions after a start (503 catalog_loading)
            // offers none rather than block the sheet.
            async let sessionsCall = app.hub.withClient { client -> [HubSessionRow] in
                do {
                    return try await client.sessions()
                } catch let error as HubError where error.isCatalogLoading {
                    return []
                }
            }
            let (listed, rows) = try await (machinesCall, sessionsCall)
            listedMachines = listed
            machines = NewSessionOptions.machines(listed)
            sessions = rows
            machinesError = nil
            // The default comes from the filtered list — when the hub
            // can't launch but a satellite can, the satellite is the
            // pick, not the hub id the listing happened to name first.
            if machineId == nil || !(machines ?? []).contains(where: { $0.id == machineId }) {
                machineId = (machines ?? []).first(where: { $0.id == hubMachineId })?.id
                    ?? (machines ?? []).first?.id
            }
            if folder.isEmpty {
                folder = NewSessionOptions.folders(on: machine?.id ?? "", sessions: rows).first ?? ""
            }
            if harness == nil {
                harness = NewSessionOptions.defaultHarness(folder: folder, machineId: machine?.id ?? "",
                                                         offered: offered, sessions: rows)
            }
        } catch is CancellationError {
        } catch {
            machines = []
            listedMachines = []
            machinesError = (error as? HubError)?.message ?? error.localizedDescription
        }
    }

    private func pick(machine id: String) {
        guard !id.isEmpty, id != machineId else { return }
        machineId = id
        let folders = NewSessionOptions.folders(on: id, sessions: sessions)
        folder = folders.first ?? ""
        // A hand-picked harness survives the switch only while the new
        // machine offers it; otherwise re-default — `offered` already
        // reads the machine just selected.
        if let harness, offered.contains(harness) { return }
        harness = NewSessionOptions.defaultHarness(
            folder: folder, machineId: id, offered: offered, sessions: sessions)
        harnessTouched = false
    }

    private func pick(folder path: String) {
        folder = path
        harnessFromFolder()
    }

    /// Refits the Model menu to the picked machine and harness: an
    /// untouched menu takes their newest model; a pick survives as
    /// `ModelPick.refit` says. While a provider is picked the untouched
    /// menu reads Harness default: its recent models ran elsewhere.
    private func prefillModel() {
        modelPick.refit(LaunchOptions.recentModels(harness, on: machine),
                        bare: LaunchOptions.provider(provider, harness: harness, on: machine) != nil)
    }

    /// Back to "Harness default" once the picked provider is off the
    /// new harness's or machine's list.
    private func refitProvider() {
        provider = LaunchOptions.provider(provider, harness: harness, on: machine)
    }

    /// A folder change re-defaults the harness unless the user picked
    /// one by hand — and the hand-pick only holds while it's on offer.
    private func harnessFromFolder() {
        if harnessTouched, let harness, offered.contains(harness) { return }
        harness = NewSessionOptions.defaultHarness(
            folder: folder.trimmingCharacters(in: .whitespaces),
            machineId: machine?.id ?? "", offered: offered, sessions: sessions)
        harnessTouched = false
    }

    private func useBrowsed() {
        guard let place = browse else { return }
        browse = nil
        pick(folder: place.path)
    }

    private func start() async {
        guard let harness, offered.contains(harness), let machine else { return }
        let cwd = folder.trimmingCharacters(in: .whitespaces)
        let text = prompt.trimmingCharacters(in: .whitespacesAndNewlines)
        guard cwd.hasPrefix("/"), !text.isEmpty else { return }
        let hub = app.hub
        // The hub is the default machine; a satellite is named — the
        // resolved machine's id, not whatever the picker stored.
        let target = machine.id == hubMachineId ? nil : machine.id
        // A pick goes only for a harness that can honour it — anything
        // else is a token the hub would refuse or a satellite would drop.
        let model = modelPick.model(supported: takesModel)
        let chosenProvider = LaunchOptions.provider(provider, harness: harness, on: machine)
        let key = await flow.run(
            post: {
                try await hub.withClient {
                    try await $0.startSession(harness: harness, cwd: cwd,
                                              prompt: text, machine: target,
                                              model: model,
                                              yolo: yolo && takesYolo,
                                              provider: chosenProvider)
                }
            },
            fetch: { id in try await hub.withClient { try await $0.launch(id) } })
        guard let key, !Task.isCancelled else { return }
        dismiss()
        app.openSessionChat(key: key)
    }
}
