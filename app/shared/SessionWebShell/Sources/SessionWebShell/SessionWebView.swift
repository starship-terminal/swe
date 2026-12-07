import Foundation
import WebKit
#if canImport(UIKit)
import UIKit
#elseif canImport(AppKit)
import AppKit
#endif

/// The app's light or dark choice, handed to the page as `data-theme` on
/// `<html>` (the web app's own Settings switch uses the same attribute)
/// and as the view's appearance, so `prefers-color-scheme` agrees.
public enum ShellAppearance: String, Sendable {
    case light
    case dark
}

/// What the app does with the shell's outward requests.
@MainActor
public protocol SessionWebDelegate: AnyObject {
    /// A link the user clicked to another origin (http, https, mailto).
    func sessionWeb(_ controller: SessionWebController, openExternally url: URL)
    /// A `sweNative` call from the page, decoded (or why it was refused).
    func sessionWeb(_ controller: SessionWebController, bridge message: Result<BridgeMessage, BridgeError>)
}

/// The JavaScript the shell runs to pass native state into the page. Pure
/// strings, so tests can check them.
public enum ShellScript {
    /// Sets `--keyboard-inset` (CSS px; one CSS px is one point at the
    /// shell's fixed zoom) and `--keyboard-duration` on `<html>`.
    public static func keyboard(inset: Double, duration: Double) -> String {
        let px = max(0, (inset * 100).rounded() / 100)
        let ms = max(0, Int((duration * 1000).rounded()))
        return "document.documentElement.style.setProperty('--keyboard-inset','\(px)px');"
            + "document.documentElement.style.setProperty('--keyboard-duration','\(ms)ms');"
    }

    /// Sets the view's own safe area (CSS px, from UIKit) on `<html>`, under
    /// two names: `--safe-top` and `--safe-bottom`, the ones the session
    /// view lays itself out by (`tokens.css` defines them from
    /// `env(safe-area-inset-*)`, and an inline value on `<html>` wins), and
    /// `--safe-area-top` and `--safe-area-bottom`, the G2 proof's names.
    /// WebKit fills in `env(safe-area-inset-*)` itself, but on the proof's
    /// first loads it sometimes read 0 at first paint, which would leave the
    /// composer under the home indicator.
    public static func safeArea(top: Double, bottom: Double) -> String {
        let t = max(0, (top * 100).rounded() / 100)
        let b = max(0, (bottom * 100).rounded() / 100)
        return "document.documentElement.style.setProperty('--safe-area-top','\(t)px');"
            + "document.documentElement.style.setProperty('--safe-area-bottom','\(b)px');"
            + "document.documentElement.style.setProperty('--safe-top','\(t)px');"
            + "document.documentElement.style.setProperty('--safe-bottom','\(b)px');"
    }

    /// Sets `data-theme` and `color-scheme` on `<html>`.
    public static func appearance(_ appearance: ShellAppearance) -> String {
        "document.documentElement.dataset.theme='\(appearance.rawValue)';"
            + "document.documentElement.style.colorScheme='\(appearance.rawValue)';"
    }

    /// The name the focus script posts to (`FocusReceiver`).
    static let focusHandlerName = "sweShellFocus"

    /// Runs at document start in the shell's own content world, where the
    /// page's scripts cannot see it: tells native code when a text field
    /// takes or loses focus, so a hardware keyboard (which sends no keyboard
    /// frame) still gets a layout (`SessionWebController.keyboardFocus`).
    public static let focusWatch = """
    (function(){
    function typing(t){if(!t)return false;if(t.isContentEditable)return true;
    if(t.tagName==='TEXTAREA')return true;if(t.tagName!=='INPUT')return false;
    var k=(t.getAttribute('type')||'text').toLowerCase();
    return ['text','search','url','email','tel','password','number'].indexOf(k)>=0;}
    function post(v){try{window.webkit.messageHandlers.\(focusHandlerName).postMessage(v);}catch(e){}}
    document.addEventListener('focusin',function(e){if(e.isTrusted&&typing(e.target))post(true);},true);
    document.addEventListener('focusout',function(e){if(e.isTrusted&&typing(e.target))post(false);},true);
    window.addEventListener('pagehide',function(){post(false);},true);
    })();
    """

    /// Runs at document start in the shell's own content world: adds
    /// `maximum-scale=1` to the page's viewport once the document has
    /// parsed. Without it WebKit zooms the page in (to 1.14 on an iPhone 18
    /// Pro) when the composer, whose text is under 16 px, takes focus, which
    /// cuts the page's right edge off and puts the composer under the keys:
    /// the outer view never scrolls, so the zoom has nowhere to go. The
    /// shell keeps `ignoresViewportScaleLimits` off, so WebKit honours it.
    public static let fixedZoom = """
    (function(){
    function fix(){var m=document.querySelector('meta[name="viewport"]');
    if(!m){m=document.createElement('meta');m.name='viewport';
    m.content='width=device-width, initial-scale=1, viewport-fit=cover';
    (document.head||document.documentElement).appendChild(m);}
    var c=m.getAttribute('content')||'';
    if(!/maximum-scale/i.test(c))m.setAttribute('content',c+(c?', ':'')+'maximum-scale=1');}
    if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',fix);else fix();
    })();
    """

    /// Runs at document start on every load: the bridge, then the current
    /// appearance and keyboard inset, so the first paint is already right.
    static func documentStart(appearance: ShellAppearance, inset: Double,
                              safeTop: Double = 0, safeBottom: Double = 0) -> String {
        NativeBridge.userScript + "\n" + Self.appearance(appearance) + Self.keyboard(inset: inset, duration: 0)
            + Self.safeArea(top: safeTop, bottom: safeBottom)
    }
}

/// Builds the session web view with the settings the session view needs.
public enum SessionWebViewFactory {
    /// The configuration: the `swe-hub` handler, the hub's own persistent
    /// data store (IndexedDB for the outbox survives a relaunch), the
    /// bridge, and no pop-up windows.
    @MainActor
    public static func configuration(handler: HubSchemeHandler, bridge: BridgeReceiver,
                                     dataStore: WKWebsiteDataStore) -> WKWebViewConfiguration {
        let config = WKWebViewConfiguration()
        config.setURLSchemeHandler(handler, forURLScheme: HubEndpoint.scheme)
        config.websiteDataStore = dataStore
        config.preferences.javaScriptCanOpenWindowsAutomatically = false
        config.userContentController.add(bridge, contentWorld: .page, name: NativeBridge.handlerName)
        #if canImport(UIKit)
        config.allowsInlineMediaPlayback = true
        // Text stays at the page's size; the page follows Dynamic Type itself.
        config.ignoresViewportScaleLimits = false
        #endif
        return config
    }

    /// The view. On iPhone only the page's own timeline scrolls: the outer
    /// scroll view is off, never bounces and ignores the safe area (the
    /// page lays itself out with `env(safe-area-inset-*)` and
    /// `--keyboard-inset`). No back/forward swipes, no link previews.
    @MainActor
    public static func makeWebView(configuration: WKWebViewConfiguration) -> WKWebView {
        let view = ShellWebView(frame: .zero, configuration: configuration)
        view.allowsBackForwardNavigationGestures = false
        view.allowsLinkPreview = false
        #if canImport(UIKit)
        let scroll = view.scrollView
        scroll.isScrollEnabled = false
        scroll.bounces = false
        scroll.alwaysBounceVertical = false
        scroll.alwaysBounceHorizontal = false
        scroll.bouncesZoom = false
        scroll.contentInsetAdjustmentBehavior = .never
        scroll.automaticallyAdjustsScrollIndicatorInsets = false
        scroll.showsVerticalScrollIndicator = false
        scroll.showsHorizontalScrollIndicator = false
        scroll.scrollsToTop = false
        view.isOpaque = false
        #else
        view.allowsMagnification = false
        #endif
        return view
    }
}

/// The web view, reporting safe-area changes so the shell can pass them on.
final class ShellWebView: WKWebView {
    var onSafeAreaChange: (() -> Void)?
    #if canImport(UIKit)
    override func safeAreaInsetsDidChange() {
        super.safeAreaInsetsDidChange()
        onSafeAreaChange?()
    }
    #endif
}

/// One hub's session web view: the handler, the bridge, the navigation
/// rule, the keyboard inset and the appearance, around one `WKWebView`.
@MainActor
public final class SessionWebController: NSObject {
    public let endpoint: HubEndpoint
    public let handler: HubSchemeHandler
    public let webView: WKWebView
    public weak var delegate: SessionWebDelegate?
    public private(set) var appearance: ShellAppearance
    public private(set) var keyboardInset: Double = 0
    /// Whether WebKit's form bar was taken away (`FormBar`); always kept on
    /// the Mac, which has none.
    public private(set) var formBar: FormBar = .kept(.notTouch)
    /// A text field in the page has focus and no keyboard frame came: a
    /// hardware keyboard (`KeyboardInset.reserved` gives the layout).
    public private(set) var hardwareKeyboard = false
    /// How long after a field takes focus the shell waits for a keyboard
    /// frame before it takes the keyboard for a hardware one.
    public var hardwareKeyboardGrace: Duration = .milliseconds(600)
    /// Called whenever WebKit moved the outer scroll view and the shell put
    /// it back (the offset WebKit asked for); the proof counts these.
    public var onOuterScrollReset: ((CGPoint) -> Void)?
    /// What happened to the page and its requests, for the host's
    /// `SessionWebLoad` (`SessionWebModel` wires it).
    public var onEvent: ((ShellEvent) -> Void)?

    private let bridge: BridgeReceiver
    /// The keyboard observers; removed from `NotificationCenter` when the
    /// controller (and so this bag) is released.
    let observers = ObserverTokens()
    #if canImport(UIKit)
    private var offsetWatch: NSKeyValueObservation?
    private var resetting = false
    /// A field in the page has focus (the focus script says so).
    private var editing = false
    /// The last keyboard frame covered part of the view.
    private var keysShown = false
    private var hardwareCheck: Task<Void, Never>?
    private let focus = FocusReceiver()
    #endif

    /// - Parameter keepsFormBar: leave WebKit's form bar in place (iPhone);
    ///   the layout then counts its height. Off by default: the shell takes
    ///   it away when the runtime lets it (`FormBarRemover`).
    public init(endpoint: HubEndpoint, cache: ShellCache?, appearance: ShellAppearance = .light,
                dataStore: WKWebsiteDataStore? = nil, keepsFormBar: Bool = false,
                credential: @escaping @MainActor () -> String?) {
        self.endpoint = endpoint
        self.appearance = appearance
        handler = HubSchemeHandler(endpoint: endpoint, cache: cache, credential: credential)
        var forward: ((Result<BridgeMessage, BridgeError>) -> Void)?
        bridge = BridgeReceiver(endpoint: endpoint) { forward?($0) }
        let config = SessionWebViewFactory.configuration(
            handler: handler, bridge: bridge,
            dataStore: dataStore ?? WKWebsiteDataStore(forIdentifier: endpoint.dataStoreID))
        webView = SessionWebViewFactory.makeWebView(configuration: config)
        super.init()
        forward = { [weak self] result in
            guard let self else { return }
            self.delegate?.sessionWeb(self, bridge: result)
        }
        webView.navigationDelegate = self
        webView.uiDelegate = self
        handler.onResponse = { [weak self] answer in
            if answer.isMainDocument {
                self?.onEvent?(.mainDocument(status: answer.status, source: answer.source, savedAt: answer.savedAt))
            }
            self?.onEvent?(.response(status: answer.status, source: answer.source))
        }
        handler.onFailure = { [weak self] failure in self?.onEvent?(.requestFailed(failure)) }
        #if canImport(UIKit)
        focus.onFocus = { [weak self] focused in self?.keyboardFocus(focused) }
        config.userContentController.add(focus, contentWorld: .defaultClient, name: ShellScript.focusHandlerName)
        formBar = FormBarRemover.apply(to: webView, keep: keepsFormBar)
        #endif
        installStartScript()
        applyNativeAppearance()
        #if canImport(UIKit)
        pinOuterScroll()
        trackKeyboard()
        (webView as? ShellWebView)?.onSafeAreaChange = { [weak self] in self?.safeAreaChanged() }
        #endif
    }

    /// Loads `path` on the hub through the shell.
    public func load(path: String, query: String? = nil) {
        guard let url = endpoint.pageURL(path, query: query) else { return }
        webView.load(URLRequest(url: url))
    }

    /// Loads the session view for `key` (`/session/?key=<key>`, the page G10
    /// serves and G14 frames).
    public func loadSession(key: String) {
        var query = URLComponents()
        query.queryItems = [URLQueryItem(name: "key", value: key)]
        load(path: "/session/", query: query.percentEncodedQuery)
    }

    public func setAppearance(_ appearance: ShellAppearance) {
        self.appearance = appearance
        installStartScript()
        applyNativeAppearance()
        webView.evaluateJavaScript(ShellScript.appearance(appearance))
    }

    /// Hands the page the height (points) the keyboard covers at the bottom
    /// of the view. iOS calls this itself from the keyboard notifications;
    /// it is public for tests and for a host with its own keyboard logic.
    public func setKeyboardInset(_ inset: Double, duration: Double = 0) {
        let inset = max(0, inset)
        if inset != keyboardInset {
            keyboardInset = inset
            // The next load's start script carries the inset too, so a
            // reload after the keyboard went away doesn't bring its gap back.
            installStartScript()
        }
        webView.evaluateJavaScript(ShellScript.keyboard(inset: keyboardInset, duration: duration))
    }

    /// The script WebKit runs at the start of the next load; tests read it.
    var startScriptSource: String? {
        webView.configuration.userContentController.userScripts.first?.source
    }

    private func installStartScript() {
        let content = webView.configuration.userContentController
        content.removeAllUserScripts()
        #if canImport(UIKit)
        let safe = webView.safeAreaInsets
        let (safeTop, safeBottom) = (Double(safe.top), Double(safe.bottom))
        #else
        let (safeTop, safeBottom) = (0.0, 0.0)
        #endif
        content.addUserScript(WKUserScript(
            source: ShellScript.documentStart(appearance: appearance, inset: keyboardInset,
                                              safeTop: safeTop, safeBottom: safeBottom),
            injectionTime: .atDocumentStart, forMainFrameOnly: true, in: .page))
        #if canImport(UIKit)
        content.addUserScript(WKUserScript(source: ShellScript.focusWatch + ShellScript.fixedZoom,
                                           injectionTime: .atDocumentStart, forMainFrameOnly: true,
                                           in: .defaultClient))
        #endif
    }

    private func applyNativeAppearance() {
        #if canImport(UIKit)
        webView.overrideUserInterfaceStyle = appearance == .dark ? .dark : .light
        #else
        webView.appearance = NSAppearance(named: appearance == .dark ? .darkAqua : .aqua)
        #endif
    }

    #if canImport(UIKit)
    /// The view's safe area moved (it joined a window, rotated): tell the
    /// page now and on every later load.
    private func safeAreaChanged() {
        let safe = webView.safeAreaInsets
        installStartScript()
        webView.evaluateJavaScript(ShellScript.safeArea(top: Double(safe.top), bottom: Double(safe.bottom)))
    }

    /// WebKit still moves the outer scroll view on its own when an input
    /// takes focus (to "reveal" it above the keyboard), even with scrolling
    /// off. The page already sits above the keyboard by `--keyboard-inset`,
    /// so that move would push it up twice: put the offset back at once.
    private func pinOuterScroll() {
        offsetWatch = webView.scrollView.observe(\.contentOffset, options: [.new]) { [weak self] scroll, _ in
            MainActor.assumeIsolated {
                guard let self, !self.resetting, scroll.contentOffset != .zero else { return }
                let asked = scroll.contentOffset
                self.resetting = true
                scroll.contentOffset = .zero
                self.resetting = false
                self.onOuterScrollReset?(asked)
            }
        }
    }

    private func trackKeyboard() {
        let center = NotificationCenter.default
        // Read the plain values out of the notification here, so only
        // Sendable values cross onto the main actor.
        let change: @Sendable (Notification) -> Void = { [weak self] note in
            let info = note.userInfo ?? [:]
            let duration = (info[UIResponder.keyboardAnimationDurationUserInfoKey] as? NSNumber)?.doubleValue ?? 0
            let end = note.name == UIResponder.keyboardWillHideNotification
                ? nil : (info[UIResponder.keyboardFrameEndUserInfoKey] as? NSValue)?.cgRectValue
            MainActor.assumeIsolated { self?.keyboardChanged(end: end, duration: duration) }
        }
        observers.observe(UIResponder.keyboardWillChangeFrameNotification, in: center, using: change)
        observers.observe(UIResponder.keyboardWillHideNotification, in: center, using: change)
    }

    /// `end` is the keyboard's final frame in screen coordinates, nil when
    /// it is going away.
    private func keyboardChanged(end: CGRect?, duration: Double) {
        var covered = 0.0
        if let end, let window = webView.window {
            let frame = webView.convert(end, from: window.screen.coordinateSpace)
            covered = KeyboardInset.overlap(viewHeight: webView.bounds.height, keyboardTop: frame.minY,
                                            keyboardHeight: frame.height)
        }
        keysShown = covered > 0
        if keysShown {
            hardwareCheck?.cancel()
            hardwareKeyboard = false
            setKeyboardInset(covered, duration: duration)
            return
        }
        // The keys went away. With a field still focused a hardware keyboard
        // may have been connected: follow the keys down to what that layout
        // reserves, and call it a hardware keyboard once the grace is up.
        setKeyboardInset(editing ? reservedInset() : 0, duration: duration)
        if editing { waitForKeys() }
    }

    /// The focus script's report: a text field took (`true`) or lost focus.
    /// Public for tests and for a host that tracks focus itself.
    public func keyboardFocus(_ focused: Bool) {
        editing = focused
        if focused {
            if !keysShown { waitForKeys() }
            return
        }
        hardwareCheck?.cancel()
        let wasHardware = hardwareKeyboard
        hardwareKeyboard = false
        // With keys up, their own hide notification brings the inset down
        // (and focus moving between two fields keeps them up).
        if !keysShown, wasHardware || keyboardInset > 0 { setKeyboardInset(0, duration: 0.25) }
    }

    /// A field has focus and no keys are up: if none come within the grace,
    /// the keyboard is a hardware one, and the layout reserves what the form
    /// bar covers (nothing once it is gone).
    private func waitForKeys() {
        hardwareCheck?.cancel()
        let grace = hardwareKeyboardGrace
        hardwareCheck = Task { [weak self] in
            try? await Task.sleep(for: grace)
            guard !Task.isCancelled, let self, self.editing, !self.keysShown else { return }
            self.hardwareKeyboard = true
            self.setKeyboardInset(self.reservedInset(), duration: 0.25)
        }
    }

    /// A new load or a WebContent process that died: the field that had
    /// focus is gone with no focusout, so nothing is being edited any more.
    func pageWentAway() {
        hardwareCheck?.cancel()
        editing = false
        hardwareKeyboard = false
        if !keysShown, keyboardInset > 0 { setKeyboardInset(0) }
    }

    /// What a hardware keyboard's layout reserves at the bottom.
    private func reservedInset() -> Double {
        KeyboardInset.reserved(formBar: formBar, barHeight: FormBarRemover.barHeight(of: webView),
                               safeBottom: Double(webView.safeAreaInsets.bottom))
    }
    #endif
}

/// Receives the focus script's posts, from the main frame only.
@MainActor
final class FocusReceiver: NSObject, WKScriptMessageHandler {
    var onFocus: ((Bool) -> Void)?

    func userContentController(_ userContentController: WKUserContentController,
                               didReceive message: WKScriptMessage) {
        guard message.frameInfo.isMainFrame, let focused = message.body as? Bool else { return }
        onFocus?(focused)
    }
}

/// Block-based `NotificationCenter` observers, removed when the bag is
/// released. The center keeps a block observer until it is removed by hand;
/// a weak capture alone leaves the registration behind.
public final class ObserverTokens: @unchecked Sendable {
    private let lock = NSLock()
    private var tokens: [(NotificationCenter, NSObjectProtocol)] = []

    public init() {}

    public func observe(_ name: Notification.Name, in center: NotificationCenter = .default,
                        queue: OperationQueue? = .main,
                        using block: @escaping @Sendable (Notification) -> Void) {
        let token = center.addObserver(forName: name, object: nil, queue: queue, using: block)
        lock.withLock { tokens.append((center, token)) }
    }

    /// How many observers are registered; tests use it.
    public var count: Int { lock.withLock { tokens.count } }

    public func removeAll() {
        let gone = lock.withLock { () -> [(NotificationCenter, NSObjectProtocol)] in
            defer { tokens.removeAll() }
            return tokens
        }
        for (center, token) in gone { center.removeObserver(token) }
    }

    deinit { removeAll() }
}

/// The keyboard arithmetic, kept pure.
public enum KeyboardInset {
    /// WebKit's form bar's height when the shell can't measure it: the
    /// height of the up, down and Done row on iOS 17 to 27.
    public static let assumedBarHeight = 44.0

    /// The inset while a field has focus and no keyboard frame came (a
    /// hardware keyboard). With the form bar gone nothing covers the page,
    /// so the composer keeps its place over the bottom safe area. With the
    /// bar kept it docks at the bottom over the safe area, so the page
    /// reserves the bar and the safe area under it.
    public static func reserved(formBar: FormBar, barHeight: Double?, safeBottom: Double) -> Double {
        guard formBar.isKept else { return 0 }
        let bar = (barHeight ?? 0) > 0 ? barHeight! : assumedBarHeight
        return bar + max(0, safeBottom)
    }

    /// How much of a view of `viewHeight` the keyboard covers, given the
    /// keyboard's top edge in the view's coordinates. A floating or
    /// undocked keyboard (zero height, or off the bottom) covers nothing.
    public static func overlap(viewHeight: Double, keyboardTop: Double, keyboardHeight: Double) -> Double {
        guard keyboardHeight > 0 else { return 0 }
        return min(viewHeight, max(0, viewHeight - keyboardTop))
    }
}

extension SessionWebController: WKNavigationDelegate, WKUIDelegate {
    public func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                        decisionHandler: @escaping @MainActor (WKNavigationActionPolicy) -> Void) {
        let newWindow = action.targetFrame == nil
        let clicked = newWindow || action.navigationType == .linkActivated
        switch ShellNavigation.decide(action.request.url, endpoint: endpoint, userInitiated: clicked) {
        case .allow where newWindow:
            decisionHandler(.cancel)
            webView.load(action.request)
        case .allow:
            decisionHandler(.allow)
        case .openExternally:
            decisionHandler(.cancel)
            if let url = action.request.url { delegate?.sessionWeb(self, openExternally: url) }
        case .cancel:
            decisionHandler(.cancel)
        }
    }

    public func webView(_ webView: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
        #if canImport(UIKit)
        pageWentAway()
        #endif
        onEvent?(.loadStarted)
    }

    public func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        onEvent?(.loadFinished)
    }

    public func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!,
                        withError error: Error) {
        onEvent?(.loadFailed(ShellFailure(error)))
    }

    public func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        onEvent?(.loadFailed(ShellFailure(error)))
    }

    public func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        #if canImport(UIKit)
        pageWentAway()
        #endif
        webView.reload()
    }

    #if os(macOS)
    /// The composer's attach button: files the person picks in an open panel.
    public func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                        initiatedByFrame frame: WKFrameInfo,
                        completionHandler: @escaping @MainActor ([URL]?) -> Void) {
        let panel = NSOpenPanel()
        panel.canChooseFiles = true
        panel.canChooseDirectories = parameters.allowsDirectories
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.begin { response in
            completionHandler(response == .OK ? panel.urls : nil)
        }
    }
    #endif

    public func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                        for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        nil
    }
}
