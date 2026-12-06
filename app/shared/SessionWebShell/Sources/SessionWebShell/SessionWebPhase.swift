import Foundation
import WebKit

/// What the shell saw happen, as `SessionWebController.onEvent` reports
/// it. The load's start, finish and failure come from WebKit's navigation
/// delegate; `mainDocument`, `response` and `requestFailed` from the scheme
/// handler, which sees every request the page makes. (WebKit hands its
/// navigation delegate a plain `URLResponse` for a custom scheme, with no
/// status or headers, so the main document's status comes from the handler.)
public enum ShellEvent: Equatable, Sendable {
    /// A load of the main frame started (the host's, a reload, or WebKit's
    /// own after its content process went away).
    case loadStarted
    /// The main document's answer: its status and where it came from.
    /// `savedAt` is when a cached copy was saved.
    case mainDocument(status: Int, source: ShellSource, savedAt: Date?)
    /// The main document and its subresources finished loading.
    case loadFinished
    /// Whether the session view drew itself once the page had loaded
    /// (`SessionWebLoad.drewCheck`).
    case drew(Bool)
    /// The main document never arrived.
    case loadFailed(ShellFailure)
    /// The handler answered a request, from the hub or the cache.
    case response(status: Int, source: ShellSource)
    /// The handler could not answer a request (a stream that broke, a send
    /// with the hub gone, a GET with no saved copy).
    case requestFailed(ShellFailure)
}

/// Why a load or a request failed, sorted by what the host does about it.
public enum ShellFailure: Equatable, Sendable {
    /// The hub isn't there: connection refused, timed out, lost.
    case unreachable
    /// The shell refused the request itself (`ShellRefusal`).
    case refused
    /// Cancelled by the page, the shell or a newer load: not a failure.
    case cancelled
    /// Anything else, with WebKit's or URLSession's words for it.
    case other(String)

    public init(_ error: Error) {
        let error = error as NSError
        if error.domain == NSURLErrorDomain, error.code == NSURLErrorCancelled {
            self = .cancelled
        } else if error.domain == "WebKitErrorDomain", error.code == 102 {
            // "Frame load interrupted": a newer navigation replaced this one.
            self = .cancelled
        } else if error.domain == HubSchemeHandler.errorDomain {
            self = .refused
        } else if CachePolicy.isUnreachable(error) {
            self = .unreachable
        } else {
            self = .other(error.localizedDescription)
        }
    }
}

/// Why the host has no hub to load from at all, before any request.
public enum SessionWebUnavailable: Equatable, Sendable {
    /// Nothing says where the hub is: on the Mac, no `local.json` (neither
    /// `swe remote serve` nor `swe remote agent` has run as this account).
    case notStarted
    /// The hub's record exists but names no address: swe is not serving it
    /// (it stopped, or could not bind its port).
    case notBound
    /// The record names a process that is gone, another user's, or no longer
    /// listening there: swe stopped without clearing it. The credential is
    /// never sent.
    case stopped
    /// The record is unreadable or not the shape swe writes.
    case unreadable
}

/// What the native layer shows over (or instead of) the web view. Every
/// phase but `ready` has native words, so the person never looks at a
/// blank page.
public enum SessionWebPhase: Equatable, Sendable {
    /// No hub to load from (`SessionWebUnavailable`): a native screen.
    case unavailable(SessionWebUnavailable)
    /// The page is on its way: a native spinner covers the view.
    case loading
    /// The page is live from the hub.
    case ready
    /// The hub could not be reached, so the page came from the shell's
    /// saved copy (saved at `savedAt`): the view shows, under a banner.
    case savedCopy(savedAt: Date?)
    /// The page was live and the hub went away: the view stays, under a
    /// banner, and the page retries by itself.
    case reconnecting
    /// The hub could not be reached and nothing was saved to show instead
    /// (a first launch, or a cleared cache): a native screen.
    case unreachable
    /// The hub refused the credential (401 or 403): a native screen.
    case refused
    /// The hub answered 503 for the page: this copy of swe has no session
    /// view bundle. A native screen.
    case notBuilt
    /// Anything else that left no usable page, with words for it.
    case broken(String)

    /// The phases that replace the web view with a native screen.
    public var coversPage: Bool {
        switch self {
        case .unavailable, .loading, .unreachable, .refused, .notBuilt, .broken: return true
        case .ready, .savedCopy, .reconnecting: return false
        }
    }

    /// The phases the host should keep retrying on a timer: the hub may come
    /// back (or start) without anyone touching the app.
    public var retriesByItself: Bool {
        switch self {
        case .unavailable, .unreachable, .reconnecting, .savedCopy: return true
        case .loading, .ready, .refused, .notBuilt, .broken: return false
        }
    }
}

/// The phase as a pure function of the shell's events, so every
/// transition has a unit test. The host feeds it `ShellEvent`s and
/// `markUnavailable`, and shows `phase`.
public struct SessionWebLoad: Equatable, Sendable {
    public private(set) var phase: SessionWebPhase = .loading
    /// The main document's source and saved time, once it answered.
    private var document: (source: ShellSource, savedAt: Date?)?
    /// A request the page made while loading was refused (401 or 403): the
    /// page's client stops there, so the load ends refused, not ready.
    private var refusedWhileLoading = false

    /// The script the host runs once the page has loaded: whether the
    /// session view mounted (its root carries `.swe-sv`, the class G14's
    /// frame checks too).
    public static let drewCheck = "document.querySelector('.swe-sv') !== null"
    /// How long after the load the host checks a second time before calling
    /// the page broken (G14's `READY_MS`).
    public static let drawGrace: Duration = .seconds(6)

    public init() {}

    public static func == (lhs: SessionWebLoad, rhs: SessionWebLoad) -> Bool {
        lhs.phase == rhs.phase && lhs.document?.source == rhs.document?.source
            && lhs.document?.savedAt == rhs.document?.savedAt
            && lhs.refusedWhileLoading == rhs.refusedWhileLoading
    }

    /// The host has no hub to load from.
    public mutating func markUnavailable(_ reason: SessionWebUnavailable) {
        phase = .unavailable(reason)
        document = nil
        refusedWhileLoading = false
    }

    public mutating func apply(_ event: ShellEvent) {
        switch event {
        case .loadStarted:
            phase = .loading
            document = nil
            refusedWhileLoading = false

        case .mainDocument(let status, let source, let savedAt):
            switch status {
            case 200..<400: document = (source, savedAt)
            case 401, 403: phase = .refused
            case 502, 504: phase = .unreachable
            case 503: phase = .notBuilt
            default: phase = .broken("The hub answered \(status) for the session view.")
            }

        case .loadFinished:
            guard phase == .loading else { return }
            if refusedWhileLoading {
                phase = .refused
            } else if let document, document.source == .cache {
                phase = .savedCopy(savedAt: document.savedAt)
            } else {
                phase = .ready
            }

        case .drew(let drew):
            guard !drew else { return }
            switch phase {
            case .ready, .savedCopy, .reconnecting:
                phase = .broken("The session view did not load.")
            default:
                return
            }

        case .loadFailed(let failure):
            switch failure {
            case .cancelled: return
            case .unreachable: phase = .unreachable
            case .refused: phase = .broken("The shell refused to load the session view.")
            case .other(let words): phase = .broken(words)
            }
            document = nil

        case .response(let status, let source):
            guard source == .network else { return }
            switch phase {
            case .loading:
                // The page's own files load without a credential; a refusal
                // here is its first API call, which it will not retry.
                if status == 401 || status == 403 { refusedWhileLoading = true }
            case .ready, .savedCopy, .reconnecting:
                if status == 401 || status == 403 {
                    phase = .refused
                } else if phase != .ready, status < 500 {
                    // The hub answered again: the page's own retries reach it.
                    phase = .ready
                }
            default:
                return
            }

        case .requestFailed(let failure):
            if failure == .unreachable, phase == .ready { phase = .reconnecting }
        }
    }
}
