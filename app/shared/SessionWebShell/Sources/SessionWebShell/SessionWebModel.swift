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
    /// How many draw checks in a row may go unanswered before the page
    /// counts as broken (each bounded by `drawGrace`).
    @ObservationIgnored public var drawAttempts = 4
    /// How long a load may stay unsettled before the timer retries anyway:
    /// a load WebKit cancelled with nothing after it never finishes.
    @ObservationIgnored public var loadPatience: Duration = .seconds(15)
    /// Leave WebKit's form bar in place on the iPhone (the fallback layout,
    /// `FormBar`); read when a controller is made.
    @ObservationIgnored public var keepsFormBar = false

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
    /// When the load in flight started.
    @ObservationIgnored private var loadingSince: ContinuousClock.Instant?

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

    /// The page left the screen: no more retries, no loads in flight, and
    /// the host's callbacks dropped, so a closure that captured the host's
    /// view (which holds this model) cannot keep the model, its web view and
    /// its WebContent process alive. `open` again starts it all afresh.
    public func stop() {
        timer?.cancel()
        timer = nil
        drawCheck?.cancel()
        drawCheck = nil
        onBridge = nil
        onOpenExternally = nil
        controller?.webView.stopLoading()
    }

    /// The screen came back after `stop` with the page still up for the
    /// same session: retry on the timer again without reloading the page (a
    /// reload would lose what the person was doing, an attachment the
    /// camera just took). Nothing up, or another session: `open`.
    public func resume(key: String) {
        guard key == self.key, controller != nil, !load.phase.coversPage else {
            open(key: key)
            return
        }
        startTimer()
    }

    /// The host shows something else in its place for good (the iPhone's
    /// classic chat): `stop`, then drop the controller, so its web view,
    /// WebContent process, keyboard observers and the page's own streams go
    /// with it. `open` afterwards makes a new one.
    public func release() {
        stop()
        if let old = controller { detach(old) }
        controller = nil
        load = SessionWebLoad()
        phase = .loading
    }

    /// A controller this model no longer uses: no events, no delegate, its
    /// load stopped, and its gate shut so nothing more reaches the hub.
    private func detach(_ old: SessionWebController) {
        old.onEvent = nil
        old.delegate = nil
        old.handler.reachable = { false }
        old.webView.stopLoading()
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
        loadingSince = .now
        controller.loadSession(key: key)
    }

    /// The controller for `origin`: the current one, or a new one when the
    /// hub moved (its handler is pinned to one origin).
    private func controller(for origin: URL) -> SessionWebController? {
        if let controller, controller.endpoint.origin == origin { return controller }
        guard let endpoint = try? HubEndpoint(id: endpointID, origin: origin) else { return nil }
        if let old = controller { detach(old) }
        let made = SessionWebController(endpoint: endpoint, cache: cache, appearance: appearance,
                                        dataStore: makeDataStore(dataStoreID),
                                        keepsFormBar: keepsFormBar) { [weak self] in
            self?.credential(for: origin)
        }
        made.delegate = self
        made.onEvent = { [weak self] event in self?.handle(event) }
        // Nothing goes to the port once the record stops naming it (swe
        // stopped, or moved): not the token, not the page's requests.
        made.handler.reachable = { [weak self] in self?.source().origin == origin }
        controller = made
        return made
    }

    /// The credential for a request to `origin`, read now; none once the hub
    /// has moved elsewhere, so it never follows the old address.
    func credential(for origin: URL) -> String? {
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
            loadingSince = .now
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
        if phase != load.phase {
            phase = load.phase
            shellLog.debug("phase \(String(describing: self.phase), privacy: .public)")
        }
    }

    /// Once the page loaded, its view should have drawn; give it
    /// `SessionWebLoad.drawGrace` before calling it broken.
    private func checkDrawn() {
        drawCheck?.cancel()
        guard let web = controller?.webView, !load.phase.coversPage else { return }
        let grace = drawGrace
        let attempts = max(1, drawAttempts)
        drawCheck = Task { [weak self] in
            // No answer is not "not drawn": a page busy for a while after
            // its load (a long session on a loaded Mac) answers late. It is
            // asked again, each time bounded by `grace`, and only a page
            // that stays silent `attempts` times, or says twice that it has
            // not drawn, becomes `broken`.
            var silent = 0
            var notDrawn = 0
            while !Task.isCancelled {
                let answer = await Self.drew(web, within: grace)
                guard !Task.isCancelled else { return }
                shellLog.debug("draw check \(answer.map { $0 ? "drawn" : "not drawn" } ?? "no answer", privacy: .public)")
                switch answer {
                case true?:
                    return
                case false?:
                    notDrawn += 1
                    if notDrawn >= 2 { self?.handle(.drew(false)); return }
                    try? await Task.sleep(for: grace)
                case nil:
                    silent += 1
                    if silent >= attempts { self?.handle(.drew(false)); return }
                }
            }
        }
    }

    /// The draw check's answer, or nil when the page gave none within
    /// `limit`.
    static func drew(_ web: WKWebView, within limit: Duration) async -> Bool? {
        let answer = Once<Bool?>()
        return await withCheckedContinuation { done in
            answer.resume = { done.resume(returning: $0) }
            web.evaluateJavaScript(SessionWebLoad.drewCheck) { value, _ in
                answer.give((value as? Bool) ?? false)
            }
            Task { @MainActor in
                try? await Task.sleep(for: limit)
                answer.give(nil)
            }
        }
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
        // another load every tick. A load that never settles (WebKit
        // cancelled it and started nothing) is retried after `loadPatience`.
        if load.phase == .loading {
            if let since = loadingSince, ContinuousClock.now - since < loadPatience { return }
            // Never settled: load again, quietly unless the spinner is up.
            start(quiet: phase != .loading)
            return
        }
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

/// Hands the first value given to `resume`, and ignores the rest.
@MainActor
final class Once<Value> {
    var resume: ((Value) -> Void)?

    func give(_ value: Value) {
        guard let resume else { return }
        self.resume = nil
        resume(value)
    }
}
