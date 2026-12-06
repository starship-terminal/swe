import Foundation
import Observation
import WebKit

/// Where the session view loads from, as the host knows it right now. The
/// Mac reads its loopback API's `local.json` (`LocalAPI.Reading.target`);
/// the iPhone will give its paired hub (G18).
public enum SessionWebTarget: Equatable, Sendable {
    /// The hub's real origin and the credential the handler sends to it.
    case hub(origin: URL, credential: String?)
    case unavailable(SessionWebUnavailable)

    var origin: URL? {
        if case .hub(let origin, _) = self { return origin }
        return nil
    }

    var credential: String? {
        if case .hub(_, let credential) = self { return credential }
        return nil
    }
}

/// One session view inside an app: the `SessionWebController`, the phase
/// the native layer shows (`SessionWebLoad`), and what the host does on its
/// own: re-read where the hub is, retry while it is down, reload once when
/// the hub refuses a credential that has since changed, and check that the
/// view drew. Shared by the Mac app (G17) and the iPhone app (G18); the
/// host gives it `source` and draws `phase`.
@MainActor
@Observable
public final class SessionWebModel {
    /// What the native layer shows.
    public private(set) var phase: SessionWebPhase = .loading
    /// The web view's owner; replaced when the hub's origin changes.
    public private(set) var controller: SessionWebController?
    /// The session shown.
    public private(set) var key: String?

    /// A `sweNative` call from the page (decoded and from the pinned main
    /// frame only).
    @ObservationIgnored public var onBridge: ((BridgeMessage) -> Void)?
    /// A link the person clicked to another site.
    @ObservationIgnored public var onOpenExternally: ((URL) -> Void)?

    /// How often the host checks again while the hub is down, unknown, or
    /// refusing: a refused connection on loopback costs almost nothing.
    @ObservationIgnored public var retryInterval: Duration = .seconds(3)
    /// How long a loaded page may take to draw before it counts as broken.
    @ObservationIgnored public var drawGrace: Duration = SessionWebLoad.drawGrace

    @ObservationIgnored private let source: @MainActor () -> SessionWebTarget
    @ObservationIgnored private let endpointID: String
    @ObservationIgnored private let dataStoreID: UUID
    @ObservationIgnored private let cache: ShellCache?
    @ObservationIgnored private let makeDataStore: @MainActor (UUID) -> WKWebsiteDataStore
    @ObservationIgnored private var appearance: ShellAppearance
    @ObservationIgnored private var load = SessionWebLoad()
    /// A retry started by the timer: its `loading` is not shown, so a hub
    /// that stays down does not flash a spinner every few seconds.
    @ObservationIgnored private var quiet = false
    /// The credential in force when the hub last refused, after the one
    /// silent reload a refusal gets. A different one is worth a reload.
    @ObservationIgnored private var refused: (once: Bool, credential: String?) = (false, nil)
    @ObservationIgnored private var timer: Task<Void, Never>?
    @ObservationIgnored private var drawCheck: Task<Void, Never>?

    /// - Parameters:
    ///   - endpointID: the page-facing host, `swe-hub://<id>/`.
    ///   - dataStoreID: the web data store the page keeps its outbox and
    ///     drafts in. Fixed per hub, not per origin, so a hub that moves
    ///     port keeps its page's IndexedDB.
    ///   - source: read on every request and every retry; cheap.
    public init(endpointID: String, dataStoreID: UUID, cache: ShellCache?,
                appearance: ShellAppearance = .light,
                dataStore: @escaping @MainActor (UUID) -> WKWebsiteDataStore = { WKWebsiteDataStore(forIdentifier: $0) },
                source: @escaping @MainActor () -> SessionWebTarget) {
        self.endpointID = endpointID
        self.dataStoreID = dataStoreID
        self.cache = cache
        self.appearance = appearance
        self.makeDataStore = dataStore
        self.source = source
    }

    /// Shows `key`'s session, in the web view already up when there is one.
    public func open(key: String) {
        self.key = key
        refused = (false, nil)
        start(quiet: false)
        startTimer()
    }

    /// The person's Try again: where the hub is is read again and the page
    /// loads afresh, spinner and all.
    public func retry() {
        refused = (false, nil)
        start(quiet: false)
        startTimer()
    }

    /// The page left the screen: no more retries, no loads in flight.
    public func stop() {
        timer?.cancel()
        timer = nil
        drawCheck?.cancel()
        drawCheck = nil
        controller?.webView.stopLoading()
    }

    public func setAppearance(_ appearance: ShellAppearance) {
        guard appearance != self.appearance else { return }
        self.appearance = appearance
        controller?.setAppearance(appearance)
    }

    // MARK: Loading

    private func start(quiet: Bool) {
        guard let key else { return }
        drawCheck?.cancel()
        let target = source()
        guard let origin = target.origin else {
            if case .unavailable(let reason) = target { load.markUnavailable(reason) }
            publish()
            return
        }
        guard let controller = controller(for: origin) else {
            load.markUnavailable(.unreadable)
            publish()
            return
        }
        self.quiet = quiet
        controller.loadSession(key: key)
    }

    /// The controller for `origin`: the current one, or a new one when the
    /// hub moved (its handler is pinned to one origin).
    private func controller(for origin: URL) -> SessionWebController? {
        if let controller, controller.endpoint.origin == origin { return controller }
        guard let endpoint = try? HubEndpoint(id: endpointID, origin: origin) else { return nil }
        if let old = controller {
            old.onEvent = nil
            old.delegate = nil
            old.webView.stopLoading()
        }
        let made = SessionWebController(endpoint: endpoint, cache: cache, appearance: appearance,
                                        dataStore: makeDataStore(dataStoreID)) { [weak self] in
            self?.credential(for: origin)
        }
        made.delegate = self
        made.onEvent = { [weak self] event in self?.handle(event) }
        controller = made
        return made
    }

    /// The credential for a request to `origin`, read now; none once the hub
    /// has moved elsewhere, so it never follows the old address.
    private func credential(for origin: URL) -> String? {
        let target = source()
        return target.origin == origin ? target.credential : nil
    }

    // MARK: Events

    /// Feeds one event through `SessionWebLoad` and acts on the result.
    func handle(_ event: ShellEvent) {
        load.apply(event)
        switch event {
        case .loadFinished:
            checkDrawn()
        case .loadStarted:
            drawCheck?.cancel()
        case .loadFailed(.unreachable), .requestFailed(.unreachable):
            // The hub may have moved port: a page on the old one never
            // comes back by itself.
            if movedOrigin() { start(quiet: true) }
        default:
            break
        }
        if load.phase == .refused, refusedOnceMore() {
            start(quiet: false)
            return
        }
        publish()
    }

    /// A refusal gets one silent reload, and another each time the
    /// credential changes: a hub that started again with a new token takes
    /// the page back without anyone pressing anything. Only `open` and
    /// `retry` start the count again: the page's own files load without a
    /// credential, so a page that drew is no proof the credential works,
    /// and resetting there would reload forever.
    private func refusedOnceMore() -> Bool {
        let now = source().credential
        if refused.once, refused.credential == now { return false }
        refused = (true, now)
        return true
    }

    private func movedOrigin() -> Bool {
        guard let current = controller?.endpoint.origin, let now = source().origin else { return false }
        return now != current
    }

    private func publish() {
        if quiet, load.phase == .loading { return }
        if load.phase != .loading { quiet = false }
        if phase != load.phase { phase = load.phase }
    }

    /// Once the page loaded, its view should have drawn; give it
    /// `SessionWebLoad.drawGrace` before calling it broken.
    private func checkDrawn() {
        drawCheck?.cancel()
        guard let web = controller?.webView, !load.phase.coversPage else { return }
        let grace = drawGrace
        drawCheck = Task { [weak self] in
            if await Self.drew(web) { return }
            try? await Task.sleep(for: grace)
            guard !Task.isCancelled else { return }
            let drew = await Self.drew(web)
            guard !Task.isCancelled else { return }
            self?.handle(.drew(drew))
        }
    }

    private static func drew(_ web: WKWebView) async -> Bool {
        (try? await web.evaluateJavaScript(SessionWebLoad.drewCheck) as? Bool) ?? false
    }

    // MARK: Retrying

    private func startTimer() {
        guard timer == nil else { return }
        timer = Task { [weak self] in
            while !Task.isCancelled {
                guard let interval = self?.retryInterval else { return }
                try? await Task.sleep(for: interval)
                guard !Task.isCancelled else { return }
                self?.tick()
            }
        }
    }

    /// One retry tick: try again while there is nothing to show, follow a
    /// hub that moved, and reload once a refused credential has changed.
    func tick() {
        // A quiet retry still loading keeps the published phase: let it
        // finish (the handler gives it 6 s) rather than cancel it with
        // another load every tick.
        if load.phase == .loading { return }
        switch phase {
        case .unavailable, .unreachable:
            start(quiet: true)
        case .refused:
            if source().credential != refused.credential { start(quiet: true) }
        case .reconnecting, .savedCopy:
            if movedOrigin() { start(quiet: true) }
        case .loading, .ready, .notBuilt, .broken:
            break
        }
    }
}

extension SessionWebModel: SessionWebDelegate {
    public func sessionWeb(_ controller: SessionWebController, openExternally url: URL) {
        onOpenExternally?(url)
    }

    public func sessionWeb(_ controller: SessionWebController, bridge message: Result<BridgeMessage, BridgeError>) {
        if case .success(let message) = message { onBridge?(message) }
    }
}
