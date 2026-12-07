import SessionWebShell
import SwiftUI
import UIKit
import WebKit

/// G18: the web app's session view (`app/web-session`) in place of the
/// native chat, while the Sessions menu's Experimental › New session view
/// is on (`SessionWebFlag`, off by default; G23 flips it). The page loads
/// from the paired hub through `SessionWebShell`'s `swe-hub://hub/`
/// scheme: the handler sends each request to the hub's real address with
/// this phone's credential, so the page never holds it. The Mac's version
/// of this screen is `app/mac/Sources/SWEApp/Pages/SessionWebPage.swift`
/// (G17); `docs/specs/G18-iphone-embed.md` has the whole design.
///
/// Every phase where the page can't show has native words
/// (`PhoneSessionWebWords`), never a blank view; a first launch that
/// can't reach the hub shows "Can't reach the hub", retries by itself and
/// links back to the classic chat.
struct SessionRoute: View {
    @Environment(AppModel.self) private var app
    @AppStorage(SessionWebFlag.defaultsKey) private var newView = false
    let key: String

    var body: some View {
        // A mirrored copy (a session swe restored from its transcript
        // mirror) stays in the classic chat, as on the Mac and the web.
        if newView, let hub = app.hub, app.session(key)?.isMirrored != true {
            // A new screen (and model) per hub: nothing of one hub's page
            // carries over to another's.
            SessionWebScreen(key: key, hubID: hub.id, app: app)
                .id(hub.id)
        } else {
            ChatView(key: key)
                .task { SessionWebProbe.shared?.showClassic(key: key) }
        }
    }
}

/// The screen: a slim native bar (back, "New session view", a menu with
/// the classic chat), the page, and a native screen over it whenever the
/// page has nothing to show.
struct SessionWebScreen: View {
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.dismiss) private var dismiss
    let key: String
    let hubID: String
    private let app: AppModel
    /// Holds the model, made on first use: the parent's body runs again on
    /// every list refresh, and a model per run would be made and dropped.
    @State private var box = ModelBox()
    /// The person picked the classic chat for this open.
    @State private var classic = false
    /// The page showed the session, so the phone counts it as read
    /// (`AppModel.chatOpened`), as the classic chat does.
    @State private var readOpen = false

    init(key: String, hubID: String, app: AppModel) {
        self.key = key
        self.hubID = hubID
        self.app = app
    }

    @MainActor final class ModelBox {
        var model: SessionWebModel?
    }

    private var model: SessionWebModel {
        if let model = box.model { return model }
        // The hub is looked up on every request: a re-pair (a new
        // credential) or an unpair reaches the page at once.
        let hubID = hubID
        let made = PhoneSessionWeb.makeModel(hubID: hubID) { [weak app] in
            app?.hubs.hubs.first { $0.id == hubID }
        }
        box.model = made
        return made
    }

    var body: some View {
        if classic {
            ChatView(key: key)
                .task { SessionWebProbe.shared?.showClassic(key: key) }
        } else {
            page
        }
    }

    /// Read tracking, the classic chat's way: open once the page shows
    /// the session, a message while it is up, closed when it goes.
    private func readStarted() {
        guard !readOpen else { return }
        readOpen = true
        app.chatOpened(key, newest: nil)
    }

    private func readEnded() {
        guard readOpen else { return }
        readOpen = false
        app.chatClosed(key, newest: nil)
    }

    private var page: some View {
        VStack(spacing: 0) {
            if let banner = PhoneSessionWebWords.banner(model.phase) {
                SessionWebBanner(text: banner) { model.retry() }
            }
            ZStack {
                if let controller = model.controller {
                    SessionWebHost(controller: controller)
                        // The page pads itself by the safe area and the
                        // keyboard (`--safe-bottom`, `--keyboard-inset`),
                        // so the view runs under the home indicator and
                        // SwiftUI never resizes it for the keys.
                        .ignoresSafeArea(.container, edges: .bottom)
                        .accessibilityIdentifier("session-web")
                }
                if model.phase.coversPage {
                    SessionWebCover(phase: model.phase, retry: { model.retry() },
                                    classic: { showClassic() })
                        .transition(.opacity)
                }
            }
            .animation(.easeOut(duration: 0.15), value: model.phase.coversPage)
        }
        .ignoresSafeArea(.keyboard)
        .background(Theme.wash)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar(.hidden, for: .tabBar)
        .toolbar {
            // No title: the page's own header names the session and its
            // connection right under the bar.
            ToolbarItem(placement: .principal) {
                Text("New session view").font(Theme.small).foregroundStyle(Theme.textSecondary)
            }
            ToolbarItem(placement: .topBarTrailing) {
                Menu {
                    Button { showClassic() } label: {
                        Label("Classic chat", systemImage: "bubble.left.and.bubble.right")
                    }
                    Button { UIPasteboard.general.string = key } label: {
                        Label("Copy session id", systemImage: "doc.on.doc")
                    }
                } label: { Image(systemName: "ellipsis.circle") }
                .accessibilityLabel("More")
            }
        }
        .task(id: key) {
            await PhoneSessionWeb.resetOnceIfAsked(hubID)
            model.retryInterval = PhoneSessionWeb.retryInterval
            model.keepsFormBar = SessionWebFlag.keepsFormBar
            model.onOpenExternally = { UIApplication.shared.open($0) }
            // Nothing that holds this view: its state holds the model, so a
            // closure holding the view would keep the model, its web view
            // and its WebContent process alive after the screen closed.
            let back = dismiss
            model.onBridge = { message in
                switch message {
                case .back: back()
                // Opening another session from the page is not wired on the
                // iPhone yet (the page does not ask for it either, G17 Limit 4).
                case .open: break
                // The model's timer already retries while the hub is gone.
                case .wake: break
                }
            }
            model.setAppearance(colorScheme == .dark ? .dark : .light)
            // Back from something shown over the screen (the camera for an
            // attachment): keep the page that is up rather than reload it.
            model.resume(key: key)
            if model.phase == .ready { readStarted() }
            await SessionWebProbe.shared?.follow(model, key: key)
        }
        .onChange(of: colorScheme) { _, scheme in model.setAppearance(scheme == .dark ? .dark : .light) }
        .onChange(of: model.phase) { _, phase in if phase == .ready { readStarted() } }
        // Activity while the page is up: the hub hears the read again.
        .onChange(of: app.session(key)?.lastActiveAt) { _, _ in if readOpen { app.chatGotMessage(key) } }
        // `stop` also drops the bridge and link callbacks.
        .onDisappear {
            model.stop()
            readEnded()
        }
    }

    /// The classic chat for this open: the page and its web view go, so
    /// nothing of it runs beside the chat.
    private func showClassic() {
        readEnded()
        model.release()
        classic = true
    }
}

/// The flag and the launch arguments that steer the screen for checks.
enum SessionWebFlag {
    /// `@AppStorage` key; also set at launch with `-sessionWebView YES`.
    static let defaultsKey = "sessionWebView"

    private static var arguments: [String: Any] {
        UserDefaults.standard.volatileDomain(forName: UserDefaults.argumentDomain)
    }

    private static func flag(_ name: String) -> Bool {
        (arguments[name] as? String).map { ["yes", "true", "1"].contains($0.lowercased()) } ?? false
    }

    static func argument(_ name: String) -> String? {
        (arguments[name] as? String).flatMap { $0.isEmpty ? nil : $0 }
    }

    /// `-sessionWebKeepFormBar YES`: keep WebKit's form bar, to check the
    /// fallback layout the shell uses when the runtime workaround is gone.
    static var keepsFormBar: Bool { flag("sessionWebKeepFormBar") }
    /// `-sessionWebReset YES` (debug builds): clear the saved page and the
    /// page's web data for the hub before the first load (a first launch,
    /// nothing cached).
    static var reset: Bool {
        #if DEBUG
        flag("sessionWebReset")
        #else
        false
        #endif
    }
}

/// The iPhone's side of the shell: which hub, where the saved copies go,
/// and which web data store the page keeps its outbox in.
@MainActor
enum PhoneSessionWeb {
    /// The page-facing host: `swe-hub://hub/`. One name for every hub: the
    /// data store and the saved copies are per hub, not the page's origin.
    static let endpointID = "hub"
    /// How often the model checks again while the hub is down. Over the
    /// tailnet a gone hub is a timeout (up to 6 s per try), not a refusal.
    static let retryInterval: Duration = .seconds(5)

    /// Fixed by the hub's id (its paired address), so a re-pair keeps the
    /// page's IndexedDB (outbox, drafts) and no two hubs share one.
    static func dataStoreID(hubID: String) -> UUID {
        HubEndpoint.dataStoreID(named: "ios-hub:\(hubID)")
    }

    /// `Caches/session-web/<store id>`: the shell's saved page and files.
    static func cacheDirectory(hubID: String) -> URL {
        FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0]
            .appending(path: "session-web/\(dataStoreID(hubID: hubID).uuidString)", directoryHint: .isDirectory)
    }

    /// The hub's origin (scheme, host, port) from its paired address; nil
    /// when the address has no host. A path on the address is dropped, as
    /// `HubClient` drops it.
    static func origin(of baseURL: URL) -> URL? {
        guard let scheme = baseURL.scheme?.lowercased(), scheme == "http" || scheme == "https",
              let host = baseURL.host(percentEncoded: false), !host.isEmpty else { return nil }
        var parts = URLComponents()
        parts.scheme = scheme
        parts.host = host
        parts.port = baseURL.port
        return parts.url
    }

    /// Where the page loads from: the paired hub and its credential, or
    /// why there is none (unpaired while the screen was open).
    static func target(for hub: PairedHub?, originOverride: URL? = nil) -> SessionWebTarget {
        guard let hub else { return .unavailable(.notStarted) }
        guard let origin = originOverride ?? origin(of: hub.baseURL) else { return .unavailable(.unreadable) }
        return .hub(origin: origin, credential: hub.credential.credential)
    }

    /// The hubs whose page made a web data store on this phone, so
    /// `forget` clears only those. Kept here rather than asked of WebKit:
    /// `WKWebsiteDataStore.allDataStoreIdentifiers` as the first WebKit call
    /// in a process crashed inside WebKit (iOS 27.0 simulator), as
    /// `remove(forIdentifier:)` did in G2.
    static let storesKey = "sessionWebStores"

    static func makeModel(hubID: String, lookup: @escaping @MainActor () -> PairedHub?) -> SessionWebModel {
        var stores = Set(UserDefaults.standard.stringArray(forKey: storesKey) ?? [])
        if stores.insert(hubID).inserted { UserDefaults.standard.set(Array(stores).sorted(), forKey: storesKey) }
        let cache = DiskShellCache(directory: cacheDirectory(hubID: hubID))
        let override = originOverride
        return SessionWebModel(endpointID: endpointID, dataStoreID: dataStoreID(hubID: hubID), cache: cache) {
            target(for: lookup(), originOverride: override)
        }
    }

    /// `-sessionWebOrigin <url>` (debug builds): load from this origin in
    /// place of the hub's, keeping the hub's saved copies and data store. A
    /// check of the offline launch points it at a closed port.
    static var originOverride: URL? {
        #if DEBUG
        SessionWebFlag.argument("sessionWebOrigin").flatMap(URL.init(string:))
        #else
        nil
        #endif
    }

    private static var resetDone = false

    /// Clears the hub's saved page and web data once per process when the
    /// launch asked for it (`-sessionWebReset YES`).
    static func resetOnceIfAsked(_ hubID: String) async {
        guard SessionWebFlag.reset, !resetDone else { return }
        resetDone = true
        await forget(hubID: hubID)
    }

    /// Drops what the page kept for a hub: its saved copies and its web
    /// data (outbox, drafts). The store's data is cleared with `removeData`,
    /// never `WKWebsiteDataStore.remove(forIdentifier:)`, which crashed
    /// inside WebKit as the first WebKit call in a process (G2).
    static func forget(hubID: String) async {
        // On the cache's own writer, after any answer still being saved.
        await DiskShellCache.erase(directory: cacheDirectory(hubID: hubID))
        // Only a store the page made: a hub never opened in the new view
        // starts no WebKit work here.
        var stores = Set(UserDefaults.standard.stringArray(forKey: storesKey) ?? [])
        guard stores.remove(hubID) != nil else { return }
        // Saved before the await: a hub whose page opens meanwhile adds
        // itself to the list, and this write must not drop it.
        UserDefaults.standard.set(Array(stores).sorted(), forKey: storesKey)
        await WKWebsiteDataStore(forIdentifier: dataStoreID(hubID: hubID))
            .removeData(ofTypes: WKWebsiteDataStore.allWebsiteDataTypes(), modifiedSince: .distantPast)
    }
}

/// What the native layer says for each phase.
enum PhoneSessionWebWords {
    struct Screen: Equatable {
        var icon: String
        var title: String
        var detail: String
    }

    static func screen(_ phase: SessionWebPhase) -> Screen? {
        switch phase {
        case .ready, .savedCopy, .reconnecting, .loading:
            return nil
        case .unreachable:
            // The app's own words for a hub it can't reach (`StateCard.unreachable`).
            return Screen(icon: "wifi.exclamationmark", title: "Can't reach the hub",
                          detail: HubError.detail(underUnreachableTitle: HubError.networkMessage))
        case .unavailable(.notStarted), .unavailable(.notBound), .unavailable(.stopped):
            return Screen(icon: "link", title: "This phone isn't paired with the hub any more",
                          detail: "Pair it again from the Sessions menu, or open the classic chat.")
        case .unavailable(.unreadable):
            return Screen(icon: "exclamationmark.triangle", title: "The hub's address isn't one the session view can use",
                          detail: "It needs an http or https address with a host. Pair the hub again, or open the classic chat.")
        case .refused:
            return Screen(icon: "lock", title: "The hub refused this phone",
                          detail: "It didn't accept this phone's pairing. Pair this phone again from the Sessions menu, then try again.")
        case .notBuilt:
            return Screen(icon: "shippingbox", title: "This hub has no new session view",
                          detail: "The swe running the hub was built without it. Update swe on the hub and restart it, or open the classic chat.")
        case .broken(let words):
            return Screen(icon: "exclamationmark.triangle", title: "The session view didn't load", detail: words)
        }
    }

    /// The line over a page that still shows, or nil. Only the saved copy
    /// gets one: the page can't tell it is showing a copy, and its own
    /// offline banner covers the rest.
    static func banner(_ phase: SessionWebPhase) -> String? {
        guard case .savedCopy(let savedAt) = phase else { return nil }
        let when = savedAt.map { " saved \($0.formatted(date: .abbreviated, time: .shortened))" } ?? ""
        return "Showing the copy of this view\(when): the hub didn't send a live one. It goes live when the hub answers."
    }

    /// A short name for the phase, for the checks' state file.
    static func name(_ phase: SessionWebPhase) -> String {
        switch phase {
        case .unavailable(let reason): return "unavailable.\(reason)"
        case .loading: return "loading"
        case .ready: return "ready"
        case .savedCopy: return "savedCopy"
        case .reconnecting: return "reconnecting"
        case .unreachable: return "unreachable"
        case .refused: return "refused"
        case .notBuilt: return "notBuilt"
        case .broken: return "broken"
        }
    }
}

private struct SessionWebBanner: View {
    var text: String
    var retry: () -> Void

    var body: some View {
        VStack(spacing: 0) {
            HStack(alignment: .top, spacing: 8) {
                Image(systemName: "exclamationmark.triangle.fill")
                    .foregroundStyle(Theme.warningText)
                Text(text)
                    .font(Theme.caption)
                    .foregroundStyle(Theme.textSecondary)
                    .fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 4)
                Button("Try again", action: retry).secondaryButton(compact: true)
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 8)
            Theme.border.frame(height: 1)
        }
        .accessibilityElement(children: .combine)
    }
}

/// The native screen for a phase that leaves nothing to show.
private struct SessionWebCover: View {
    var phase: SessionWebPhase
    var retry: () -> Void
    var classic: () -> Void

    var body: some View {
        Group {
            if let screen = PhoneSessionWebWords.screen(phase) {
                VStack(alignment: .leading, spacing: 12) {
                    StateCard(icon: screen.icon, title: screen.title, message: screen.detail, tone: .error,
                              actionTitle: "Try again", action: retry)
                    // G23 takes this link away with the classic chat.
                    Button("Open the classic chat", action: classic)
                        .font(Theme.control)
                        .foregroundStyle(Theme.textSecondary)
                        .underline()
                        .padding(.horizontal, 4)
                    if phase.retriesByItself {
                        Text("Trying again every few seconds.")
                            .font(Theme.small)
                            .foregroundStyle(Theme.textSecondary)
                            .padding(.horizontal, 4)
                    }
                }
                .padding(16)
                .frame(maxHeight: .infinity, alignment: .top)
            } else {
                LoadingRow(text: "Opening the session…")
                    .frame(maxHeight: .infinity)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(Theme.wash)
    }
}

/// Hosts the controller's web view. A container, so a new controller (the
/// hub moved) swaps its view in and SwiftUI never moves one view between
/// two parents.
private struct SessionWebHost: UIViewRepresentable {
    var controller: SessionWebController

    func makeUIView(context: Context) -> UIView {
        let container = UIView()
        attach(to: container)
        return container
    }

    func updateUIView(_ container: UIView, context: Context) {
        if controller.webView.superview !== container { attach(to: container) }
    }

    static func dismantleUIView(_ container: UIView, coordinator: ()) {
        container.subviews.forEach { $0.removeFromSuperview() }
    }

    private func attach(to container: UIView) {
        container.subviews.forEach { $0.removeFromSuperview() }
        let view = controller.webView
        view.removeFromSuperview()
        view.backgroundColor = UIColor(Theme.wash)
        view.scrollView.backgroundColor = UIColor(Theme.wash)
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

// MARK: - Checks

/// `-sessionWebStateFile <path>`: writes what the screen shows to a JSON
/// file every quarter second, for the UI tests. A file, never the
/// accessibility tree: XCUITest polling the app's tree while the page
/// loaded stalled the page in G2.
@MainActor
final class SessionWebProbe {
    static let shared: SessionWebProbe? = {
        #if DEBUG
        SessionWebFlag.argument("sessionWebStateFile").map { SessionWebProbe(file: URL(fileURLWithPath: $0)) }
        #else
        nil
        #endif
    }()

    let file: URL
    private var outerResets = 0

    init(file: URL) { self.file = file }

    func showClassic(key: String) {
        write(["route": "classic", "key": key])
    }

    /// Writes the model's state until the task is cancelled (the screen left).
    func follow(_ model: SessionWebModel, key: String) async {
        var hooked: ObjectIdentifier?
        while !Task.isCancelled {
            if let controller = model.controller, hooked != ObjectIdentifier(controller) {
                hooked = ObjectIdentifier(controller)
                controller.onOuterScrollReset = { [weak self] _ in self?.outerResets += 1 }
            }
            var state: [String: Any] = ["route": "web", "key": key,
                                        "phase": PhoneSessionWebWords.name(model.phase),
                                        "outerResets": outerResets]
            if let controller = model.controller {
                state["keyboardInset"] = controller.keyboardInset
                state["hardwareKeyboard"] = controller.hardwareKeyboard
                state["formBar"] = controller.formBar == .removed ? "removed" : "kept"
                state["safeBottom"] = Double(controller.webView.safeAreaInsets.bottom)
            }
            if let screen = PhoneSessionWebWords.screen(model.phase) {
                state["title"] = screen.title
                state["detail"] = screen.detail
            }
            if let web = model.controller?.webView, !model.phase.coversPage,
               let page = await Self.pageMetrics(web) {
                state["page"] = page
            }
            write(state)
            try? await Task.sleep(for: .milliseconds(250))
        }
    }

    /// The page's own measure of its layout: the viewport against the
    /// document's width, the keyboard inset it applied, and where the
    /// composer is (CSS px, which are points at the shell's fixed zoom).
    static let metricsScript = """
    (function(){var d=document.documentElement,c=document.querySelector('textarea[aria-label="Message"]');
    var r=c?c.getBoundingClientRect():null,v=window.visualViewport;
    return JSON.stringify({innerWidth:innerWidth,innerHeight:innerHeight,clientWidth:d.clientWidth,
    scrollWidth:d.scrollWidth,viewportScale:v?v.scale:1,viewportTop:v?v.offsetTop:0,
    keyboardInset:getComputedStyle(d).getPropertyValue('--keyboard-inset').trim(),
    safeBottom:getComputedStyle(d).getPropertyValue('--safe-bottom').trim(),
    composerTop:r?r.top:null,composerBottom:r?r.bottom:null,focused:c?document.activeElement===c:false});})()
    """

    static func pageMetrics(_ web: WKWebView) async -> [String: Any]? {
        guard let text = try? await web.evaluateJavaScript(metricsScript) as? String,
              let data = text.data(using: .utf8) else { return nil }
        return try? JSONSerialization.jsonObject(with: data) as? [String: Any]
    }

    private func write(_ state: [String: Any]) {
        var state = state
        state["at"] = Date().timeIntervalSince1970
        guard let data = try? JSONSerialization.data(withJSONObject: state, options: [.sortedKeys]) else { return }
        try? data.write(to: file, options: .atomic)
    }
}

/// Debug launch arguments that put a hub in memory, so the UI tests and
/// screenshots run without pairing and never touch the Keychain:
/// `-uiTestHubURL <url> -uiTestCredential <credential>`, and
/// `-uiTestOpenSession <key>` to open a session at launch.
enum SessionWebLaunch {
    @MainActor static func makeAppModel() -> AppModel {
        #if DEBUG
        if let url = SessionWebFlag.argument("uiTestHubURL").flatMap(URL.init(string:)) {
            let credential = Credential(deviceId: "ui-test", credential: SessionWebFlag.argument("uiTestCredential") ?? "",
                                        name: "UI test")
            let model = AppModel(hub: PairedHub(baseURL: url, credential: credential))
            model.pendingSession = SessionWebFlag.argument("uiTestOpenSession")
            return model
        }
        #endif
        return AppModel(widgets: .live)
    }
}
