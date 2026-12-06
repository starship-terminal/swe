import AppKit
import SessionWebShell
import SWECore
import SwiftUI
import WebKit

/// The session view the web app shows (`app/web-session`, G10 to G21),
/// in place of the native chat while Settings › Experimental › New session
/// view is on (`SessionWebFlag`, off by default; G23 flips it). The page
/// loads from this Mac's loopback API through `SessionWebShell`'s
/// `swe-hub://local/` scheme: `local.json` says where the API is and
/// which token it wants, and the scheme handler adds that token to every
/// request, so the page itself never holds it.
///
/// A slim native bar sits over the page: back (⌘[), "Old chat" (the
/// native chat for this open, the way G14's bar has it) and Details. Every state where the page can't show has native words
/// (`SessionWebPhase`), never a blank view.
struct SessionWebPage: View {
    @Environment(\.colorScheme) private var colorScheme
    var row: SessionsModel.Row
    /// The list's title for the row (a hub name wins, as the native chat has it).
    var title: String
    var onBack: () -> Void
    var onDetails: () -> Void
    /// Shows the native chat for this session instead.
    var onOldChat: () -> Void
    /// The page asked to open another session (`sweNative.open`).
    var onOpenSession: (String) -> Void
    @State private var model: SessionWebModel

    init(row: SessionsModel.Row, title: String, onBack: @escaping () -> Void, onDetails: @escaping () -> Void,
         onOldChat: @escaping () -> Void, onOpenSession: @escaping (String) -> Void,
         makeModel: @MainActor () -> SessionWebModel = { MacSessionWeb.makeModel() }) {
        self.row = row
        self.title = title
        self.onBack = onBack
        self.onDetails = onDetails
        self.onOldChat = onOldChat
        self.onOpenSession = onOpenSession
        _model = State(initialValue: makeModel())
    }

    private var key: String { HubSessionRow.key(harness: row.session.harness, id: row.session.id) }

    var body: some View {
        VStack(spacing: 0) {
            bar
            Theme.border.frame(height: 1)
            if let banner = SessionWebWords.banner(model.phase) {
                SessionWebBanner(text: banner, retry: { model.retry() })
                Theme.border.frame(height: 1)
            }
            ZStack {
                if let controller = model.controller {
                    SessionWebHost(controller: controller)
                        .accessibilityLabel("Session \(title)")
                }
                if model.phase.coversPage {
                    SessionWebCover(phase: model.phase, address: model.controller?.endpoint.origin,
                                    retry: { model.retry() }, oldChat: onOldChat)
                        .transition(.opacity)
                }
            }
            .animation(.easeOut(duration: 0.15), value: model.phase.coversPage)
        }
        .background(Theme.panel)
        .task(id: key) {
            model.onOpenExternally = { NSWorkspace.shared.open($0) }
            // Only what the bridge needs, never `self`: this view's state holds
            // the model, so a closure holding the view would keep the model,
            // its web view and WebContent process alive after the page closed.
            let back = onBack
            let open = onOpenSession
            model.onBridge = { message in
                switch message {
                case .back: back()
                case .open(let key): open(key)
                // The page asks the app to nudge its connection. On the Mac
                // the page's own retries and the model's timer already do.
                case .wake: break
                }
            }
            model.setAppearance(colorScheme == .dark ? .dark : .light)
            model.open(key: key)
        }
        .onChange(of: colorScheme) { _, scheme in model.setAppearance(scheme == .dark ? .dark : .light) }
        // `stop` also drops the bridge and link callbacks.
        .onDisappear { model.stop() }
    }

    /// Back, the flag's badge, Old chat and Details. No title: the page's
    /// own header names the session (project / title) right under it. The
    /// bar starts below the window's title bar row, where the sidebar
    /// toggle sits, as the native chat's header does.
    private var bar: some View {
        HStack(spacing: 10) {
            Button(action: onBack) {
                HStack(spacing: 6) {
                    Image(systemName: "chevron.left")
                        .font(Theme.font(size: 13, weight: .medium))
                    Text("Sessions")
                        .font(Theme.bodySmall)
                }
                .foregroundStyle(Theme.textSecondary)
                .padding(.horizontal, 6)
                .frame(height: 28)
                .contentShape(.rect)
            }
            .plainButton(cornerRadius: Theme.smallRadius)
            .keyboardShortcut("[", modifiers: .command)
            .accessibilityLabel("Back to all sessions")
            .hoverTip("Back to all sessions (⌘[)", replacesLabel: false, pinsOnClick: false)
            Badge("New session view")
            Spacer(minLength: 8)
            Button("Old chat", action: onOldChat)
                .secondaryButton()
                .hoverTip("Show this session in the native chat", replacesLabel: false, pinsOnClick: false)
            RailIconButton(symbol: "info.circle", help: "Details: folder, usage and the resume command",
                           action: onDetails)
        }
        .padding(.horizontal, 12)
        .frame(height: 44)
        .padding(.top, Theme.titleBarHeight)
    }
}

/// The Mac's side of the shell: where `local.json` is, where the saved
/// copies go, and which web data store the page keeps its outbox in.
@MainActor
enum MacSessionWeb {
    /// The page-facing host: `swe-hub://local/`.
    static let endpointID = "local"
    /// Fixed by the home, not the port: a loopback API that moved port keeps
    /// the page's IndexedDB (outbox, drafts), and a scratch home
    /// (`SWE_APP_HOME`) never shares the real one's waiting messages.
    static func dataStoreID(home: URL) -> UUID {
        HubEndpoint.dataStoreID(named: "mac-local:\(home.standardizedFileURL.path)")
    }

    static func makeModel(home: URL = AppHome.url()) -> SessionWebModel {
        let file = LocalAPIFile(home: home)
        let cache = DiskShellCache(directory: home.appending(path: ".swe/cache/session-web/local"))
        return SessionWebModel(endpointID: endpointID, dataStoreID: dataStoreID(home: home), cache: cache) {
            file.read().target
        }
    }
}

/// The flag: off keeps every session in the native chat.
enum SessionWebFlag {
    static let defaultsKey = "sessionWebView"

    @MainActor private static var launchKeyTaken = false

    /// A session key to open at launch (`--args -openSessionChat <key>`),
    /// once per process and from the launch arguments only, so it never
    /// sticks: the way screenshots and checks reach a session without
    /// clicking.
    @MainActor static func takeLaunchSessionKey() -> String? {
        guard !launchKeyTaken else { return nil }
        launchKeyTaken = true
        let arguments = UserDefaults.standard.volatileDomain(forName: UserDefaults.argumentDomain)
        guard let key = arguments["openSessionChat"] as? String, !key.isEmpty else { return nil }
        return key
    }
}

/// What the native layer says for each phase.
enum SessionWebWords {
    struct Screen: Equatable {
        var title: String
        var detail: String
    }

    static func screen(_ phase: SessionWebPhase, address: URL?) -> Screen? {
        let at = address.map { "\($0.host(percentEncoded: false) ?? "127.0.0.1"):\($0.port ?? 0)" }
        switch phase {
        case .ready, .savedCopy, .reconnecting, .loading:
            return nil
        case .unavailable(.notStarted):
            return Screen(title: "This Mac's session service hasn't started",
                          detail: "The new session view loads from swe on this Mac, which records its address in ~/.swe/data/remote/local.json when `swe remote serve` or `swe remote agent` starts. Start one of them and this view opens by itself.")
        case .unavailable(.notBound):
            return Screen(title: "swe remote isn't serving sessions on this Mac",
                          detail: "~/.swe/data/remote/local.json names no address: swe remote stopped, or couldn't open its port. Start `swe remote serve` or `swe remote agent`; if it's running, pick a free port with `swe config set remote.local_port <port>` and restart it. This view opens by itself once it's serving.")
        case .unavailable(.stopped):
            return Screen(title: "swe remote isn't running",
                          detail: "~/.swe/data/remote/local.json names an address, but SWE can't reach the swe that wrote it there, so it sends nothing to that port. Start `swe remote serve` or `swe remote agent`; this view opens by itself once it's serving.")
        case .unavailable(.unreadable):
            return Screen(title: "SWE can't read where the session service is",
                          detail: "~/.swe/data/remote/local.json is unreadable or not what swe writes. Restarting swe remote writes it again.")
        case .unreachable:
            return Screen(title: "Can't reach this Mac's session service",
                          detail: "swe remote is running at \(at ?? "its address") but didn't answer, and there's no saved copy of the view to show yet. If it stays stuck, restart `swe remote serve` or `swe remote agent`; this page tries again every few seconds.")
        case .refused:
            return Screen(title: "The session service refused SWE",
                          detail: "It did not accept the token in ~/.swe/data/remote/local.json. swe keeps that token across restarts and makes a new one only when the file is removed; this page reloads by itself when the token in the file changes.")
        case .notBuilt:
            return Screen(title: "This copy of swe has no new session view",
                          detail: "The swe running on this Mac was built without the session view. Update swe and restart swe remote, then try again, or use the old chat.")
        case .broken(let words):
            return Screen(title: "The session view didn't load", detail: words)
        }
    }

    /// The line over a page that still shows, or nil. Only the saved copy
    /// gets one: the page can't tell it is showing a copy, and its own
    /// offline banner covers the rest.
    static func banner(_ phase: SessionWebPhase) -> String? {
        switch phase {
        case .savedCopy(let savedAt):
            let when = savedAt.map { " saved \($0.formatted(date: .abbreviated, time: .shortened))" } ?? ""
            return "Showing the copy of this view\(when): this Mac's session service didn't send a live one. It goes live when the service answers."
        // `.reconnecting` has none: the page's own header and banner already
        // say the hub is not answering and when it tries again.
        default:
            return nil
        }
    }
}

private struct SessionWebBanner: View {
    var text: String
    var retry: () -> Void

    var body: some View {
        HStack(spacing: 8) {
            Image(systemName: "exclamationmark.triangle.fill")
                .foregroundStyle(Theme.warningText)
            Text(text)
                .font(Theme.caption)
                .foregroundStyle(Theme.textSecondary)
                .lineLimit(2)
            Spacer(minLength: 8)
            Button("Try again", action: retry).secondaryButton()
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 8)
        .accessibilityElement(children: .combine)
    }
}

/// The native screen for a phase that leaves nothing to show.
private struct SessionWebCover: View {
    var phase: SessionWebPhase
    var address: URL?
    var retry: () -> Void
    var oldChat: () -> Void

    var body: some View {
        Group {
            if let screen = SessionWebWords.screen(phase, address: address) {
                VStack(spacing: 12) {
                    Text(screen.title)
                        .font(Theme.rowTitle)
                        .foregroundStyle(Theme.textStrong)
                        .multilineTextAlignment(.center)
                    // Markdown, so `swe remote serve` reads as a command.
                    Text((try? AttributedString(markdown: screen.detail)) ?? AttributedString(screen.detail))
                        .font(Theme.caption)
                        .foregroundStyle(Theme.textSecondary)
                        .multilineTextAlignment(.center)
                        .textSelection(.enabled)
                    HStack(spacing: 8) {
                        Button("Try again", action: retry).primaryButton()
                        Button("Use the old chat", action: oldChat).secondaryButton()
                    }
                    .padding(.top, 4)
                }
                .frame(maxWidth: 440)
                .padding(24)
            } else {
                VStack(spacing: 10) {
                    ProgressView().controlSize(.small)
                    Text("Opening the session…")
                        .font(Theme.caption)
                        .foregroundStyle(Theme.textSecondary)
                }
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(Theme.panel)
    }
}

/// Hosts the controller's web view. A container, so a new controller (the
/// API moved port) swaps its view in and SwiftUI never moves one view
/// between two parents.
private struct SessionWebHost: NSViewRepresentable {
    var controller: SessionWebController

    func makeNSView(context: Context) -> NSView {
        let container = NSView()
        attach(to: container)
        return container
    }

    func updateNSView(_ container: NSView, context: Context) {
        if controller.webView.superview !== container { attach(to: container) }
    }

    static func dismantleNSView(_ container: NSView, coordinator: ()) {
        container.subviews.forEach { $0.removeFromSuperview() }
    }

    private func attach(to container: NSView) {
        container.subviews.forEach { $0.removeFromSuperview() }
        let view = controller.webView
        view.removeFromSuperview()
        view.underPageBackgroundColor = NSColor(Theme.panel)
        view.translatesAutoresizingMaskIntoConstraints = false
        container.addSubview(view)
        NSLayoutConstraint.activate([
            view.leadingAnchor.constraint(equalTo: container.leadingAnchor),
            view.trailingAnchor.constraint(equalTo: container.trailingAnchor),
            view.topAnchor.constraint(equalTo: container.topAnchor),
            view.bottomAnchor.constraint(equalTo: container.bottomAnchor),
        ])
    }
}
