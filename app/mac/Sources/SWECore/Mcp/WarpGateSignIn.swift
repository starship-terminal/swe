import Foundation

// Sign-in for hosted services behind warp-gate (G37): the board's sign-in
// filter and card lines, the service sheet's Account, Tools and
// Information sections, and the run of `swe mcp gateway login|logout
// --events`, read one JSON line at a time. warp-gate's sign-in logic is
// not ported: swe passes its event stream through and the app reads it.
// See docs/specs/G37-warp-gate-sign-in.md.

// MARK: - The board

/// How a service signs in, as the board's "Sign-in" dropdown sorts it.
public enum WarpGateSignInKind: String, Equatable, Sendable {
    /// warp-gate signs in to it in the browser (`auth: oauth`).
    case browser
    /// It needs a key value.
    case key
    /// It needs neither.
    case none

    /// A service in the hub. A row with `signed_in` is one warp-gate runs
    /// a sign-in for, whatever else it says; else `auth` when warp-gate
    /// sends it, else its key names.
    public static func of(_ service: WarpGateService) -> WarpGateSignInKind {
        if service.signedIn != nil || service.auth == "oauth" { return .browser }
        if !service.keys.isEmpty || service.auth == "key" { return .key }
        return .none
    }

    /// A catalogue entry: hosted entries say (`auth`); a built or manual
    /// one does not, and nil means not known until it is added.
    public static func of(_ entry: WarpGateCatalogueEntry) -> WarpGateSignInKind? {
        switch entry.auth {
        case "oauth": .browser
        case "key": .key
        case "none": WarpGateSignInKind.none
        default: nil
        }
    }
}

/// The board's "Sign-in" dropdown, beside the search field.
public enum WarpGateSignInFilter: String, CaseIterable, Equatable, Sendable, Identifiable {
    case any, browser, key, none

    public var id: String { rawValue }

    public var title: String {
        switch self {
        case .any: "Any sign-in"
        case .browser: "Browser sign-in"
        case .key: "Key"
        case .none: "None"
        }
    }

    /// Whether a row of this kind shows. A kind that is not known (a
    /// catalogue entry warp-gate builds) shows under "Any sign-in" only.
    public func matches(_ kind: WarpGateSignInKind?) -> Bool {
        switch self {
        case .any: true
        case .browser: kind == .browser
        case .key: kind == .key
        case .none: kind == WarpGateSignInKind.none
        }
    }
}

/// A catalogue card's second line and its button.
public struct WarpGateCatalogueLine: Equatable, Sendable {
    public let detail: String
    /// "Sign in" for an entry warp-gate signs in to: the button adds it
    /// and runs the sign-in. "Add" otherwise.
    public let action: String
    /// The button adds the entry and then signs in.
    public var signsIn: Bool { action == "Sign in" }

    /// "Hosted by Wispr · browser sign-in" for a hosted entry, else the
    /// category, as before.
    public static func of(_ entry: WarpGateCatalogueEntry) -> WarpGateCatalogueLine {
        let action = entry.auth == "oauth" ? "Sign in" : "Add"
        guard entry.kind == "hosted" else {
            return WarpGateCatalogueLine(detail: WarpGateCategory.of(entry.category).title, action: action)
        }
        let sign: String = switch entry.auth {
        case "oauth": "browser sign-in"
        case "key": "needs a key"
        default: "no sign-in"
        }
        let by = entry.developer.flatMap { $0.isEmpty ? nil : $0 } ?? "the vendor"
        return WarpGateCatalogueLine(detail: "Hosted by \(by) · \(sign)", action: action)
    }
}

// MARK: - The event stream

/// `swe mcp gateway login` or `logout`.
public enum WarpGateSignInAction: String, Equatable, Sendable {
    case login, logout
}

/// One step of a sign-in or sign-out, as the Account box lists it.
public struct WarpGateSignInStep: Equatable, Sendable, Identifiable {
    public enum Status: Equatable, Sendable {
        /// Listed by `start`, no word on it yet.
        case pending
        case waiting, done, failed, skipped
        /// The run was stopped on it.
        case stopped
        /// A word this app does not know yet, shown as it is.
        case other(String)

        init(_ raw: String) {
            switch raw {
            case "waiting": self = .waiting
            case "done": self = .done
            case "failed": self = .failed
            case "skipped": self = .skipped
            case "stopped": self = .stopped
            default: self = .other(raw)
            }
        }

        /// The word the Account box shows beside the step.
        public var word: String {
            switch self {
            case .pending: ""
            case .waiting: "Waiting"
            case .done: "Done"
            case .failed: "Failed"
            case .skipped: "Skipped"
            case .stopped: "Stopped"
            case .other(let raw): WarpGate.reason(raw)
            }
        }

        /// The state arrow for it; nil for a step not reached yet.
        public var arrow: StateArrows.Kind? {
            switch self {
            case .pending: nil
            case .done: .green
            case .failed: .red
            case .waiting: .yellow
            case .skipped, .stopped, .other: .grey
            }
        }
    }

    public let id: String
    public let n: Int
    public let title: String
    public var status: Status
    public var detail: String?

    public init(id: String, n: Int, title: String, status: Status = .pending, detail: String? = nil) {
        self.id = id
        self.n = n
        self.title = title
        self.status = status
        self.detail = detail
    }
}

/// The declared end of a run: warp-gate's `--json` data, also the last
/// event's. Only what the app reads.
public struct WarpGateSignInResult: Decodable, Equatable, Sendable {
    public struct Step: Decodable, Equatable, Sendable {
        public let id: String
        public let title: String
        public let status: String
        public let detail: String?

        public init(id: String, title: String, status: String, detail: String? = nil) {
            self.id = id
            self.title = title
            self.status = status
            self.detail = detail
        }
    }

    public let state: String
    public let service: String
    public let steps: [Step]
    public let lines: [String]
    public let retry: String?
    /// Epoch seconds of the first sign-in, from a warp-gate that says.
    public let signedInAt: Int?

    public static let signedIn = "signed in"
    public static let notSignedIn = "not signed in"
    public static let stopped = "stopped"
    public static let noSignInNeeded = "no sign-in needed"
    public static let signedOut = "signed out"
    public static let signOutIncomplete = "sign-out incomplete"

    private enum CodingKeys: String, CodingKey { case state, service, steps, lines, retry, signedInAt }

    public init(state: String, service: String, steps: [Step] = [], lines: [String] = [],
                retry: String? = nil, signedInAt: Int? = nil) {
        self.state = state
        self.service = service
        self.steps = steps
        self.lines = lines
        self.retry = retry
        self.signedInAt = signedInAt
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let rows: [LossyRow<Step>]? = (try? c.decodeIfPresent([LossyRow<Step>].self, forKey: .steps)) ?? nil
        self.init(state: try c.decode(String.self, forKey: .state),
                  service: ((try? c.decodeIfPresent(String.self, forKey: .service)) ?? nil) ?? "",
                  steps: rows?.compactMap(\.value) ?? [],
                  lines: (try? c.decodeIfPresent([String].self, forKey: .lines)) ?? [],
                  retry: try? c.decodeIfPresent(String.self, forKey: .retry),
                  signedInAt: try? c.decodeIfPresent(Int.self, forKey: .signedInAt))
    }
}

/// One line of `--events`.
public enum WarpGateSignInEvent: Equatable, Sendable {
    case start(action: String, service: String, steps: [WarpGateSignInStep])
    case step(id: String, n: Int, status: WarpGateSignInStep.Status, detail: String?)
    /// The browser step's address, to open again; never shown.
    case url(URL, timeoutSeconds: Int?)
    case state(WarpGateSignInResult)

    /// Each field read on its own: one in a shape this app does not
    /// expect (a later warp-gate's) costs that field, not the event.
    private struct Raw: Decodable {
        struct StepRow: Decodable {
            let id: String
            let n: Int?
            let title: String?

            init(from decoder: Decoder) throws {
                let c = try decoder.container(keyedBy: CodingKeys.self)
                id = try c.decode(String.self, forKey: .id)
                n = (try? c.decodeIfPresent(Int.self, forKey: .n)) ?? nil
                title = (try? c.decodeIfPresent(String.self, forKey: .title)) ?? nil
            }

            private enum CodingKeys: String, CodingKey { case id, n, title }
        }

        let event: String
        let action: String?
        let service: String?
        let steps: [StepRow]?
        let id: String?
        let n: Int?
        let status: String?
        let detail: String?
        let url: String?
        let timeoutS: Int?
        let data: WarpGateSignInResult?

        private enum CodingKeys: String, CodingKey {
            case event, action, service, steps, id, n, status, detail, url, timeoutS, data
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            func field<T: Decodable>(_ key: CodingKeys) -> T? { (try? c.decodeIfPresent(T.self, forKey: key)) ?? nil }
            event = try c.decode(String.self, forKey: .event)
            action = field(.action)
            service = field(.service)
            steps = (field(.steps) as [LossyRow<StepRow>]?)?.compactMap(\.value)
            id = field(.id)
            n = field(.n)
            status = field(.status)
            detail = field(.detail)
            url = field(.url)
            // 299.5 reads as 299; a number no Int holds, as none.
            timeoutS = field(.timeoutS) ?? (field(.timeoutS) as Double?).flatMap { Int(exactly: $0.rounded(.towardZero)) }
            data = field(.data)
        }
    }

    /// The event a line holds, or nil for a line that is not one this app
    /// reads (an `added` event, whose `signed_in` is from before the
    /// sign-in; an event or step status a later warp-gate adds; a blank
    /// or broken line): the run goes on.
    public static func parse(_ line: String) -> WarpGateSignInEvent? {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        guard let raw = try? decoder.decode(Raw.self, from: Data(line.utf8)) else { return nil }
        switch raw.event {
        case "start":
            let steps = (raw.steps ?? []).enumerated().map { index, row in
                WarpGateSignInStep(id: row.id, n: row.n ?? index + 1, title: row.title ?? row.id)
            }
            return .start(action: raw.action ?? "", service: raw.service ?? "", steps: steps)
        case "step":
            // A status a later warp-gate adds is passed over; the state
            // line still says how the run ended. "" is no detail.
            guard let id = raw.id, let word = raw.status else { return nil }
            let status = WarpGateSignInStep.Status(word)
            if case .other = status { return nil }
            return .step(id: id, n: raw.n ?? 0, status: status,
                         detail: raw.detail.flatMap { $0.isEmpty ? nil : $0 })
        case "url":
            // Only a web address is ever opened.
            guard let text = raw.url, let url = URL(string: text),
                  ["https", "http"].contains(url.scheme?.lowercased() ?? "") else { return nil }
            return .url(url, timeoutSeconds: raw.timeoutS)
        case "state":
            return raw.data.map { .state($0) }
        default:
            return nil
        }
    }
}

// MARK: - A run

/// One sign-in or sign-out as the Account box follows it: the steps as
/// they change, the browser step's address and its clock, and how it
/// ended.
public struct WarpGateSignInRun: Equatable, Sendable {
    /// How a run stands, in the order the box reads it.
    public enum Outcome: Equatable, Sendable {
        case running
        case signedIn
        case signedOut
        case noSignInNeeded
        case stopped
        /// Not signed in, sign-out incomplete, or the run ended without
        /// saying how: the reason, when there is one.
        case failed(String?)
    }

    public let action: WarpGateSignInAction
    public let service: String
    public private(set) var steps: [WarpGateSignInStep] = []
    /// The address the browser step opened.
    public private(set) var url: URL?
    /// When the browser step began waiting, for its clock: seconds of
    /// system uptime, which a change of the wall clock does not move.
    public private(set) var urlSince: TimeInterval?
    public private(set) var timeoutSeconds: Int?
    /// The declared end, once the last event is in.
    public private(set) var result: WarpGateSignInResult?
    /// Cancel was pressed: swe was signalled and the run is ending.
    public var cancelling = false
    /// Why a run ended with no declared state: swe or warp-gate refused,
    /// or stopped without saying.
    public private(set) var failure: String?

    public init(action: WarpGateSignInAction, service: String) {
        self.action = action
        self.service = service
    }

    /// warp-gate's (and swe's) exit status for a stopped run.
    public static let stoppedStatus: Int32 = 130

    /// A run that ended with no state line.
    public static func noResult(_ action: WarpGateSignInAction) -> String {
        "The \(action == .login ? "sign-in" : "sign-out") ended without a result."
    }

    /// swe's own refusal of a sign-in, from the last line of its stderr:
    /// warp-gate missing or too old, a usage line. nil for anything else.
    static func sweRefusal(_ stderr: String) -> String? {
        let last = SweClient.plain(stderr).split(separator: "\n").last.map(String.init) ?? ""
        let known = ["warp-gate is not on PATH", "the warp-gate on PATH ", "Usage: swe mcp gateway "]
        return known.contains { last.hasPrefix($0) } ? last : nil
    }

    public var ended: Bool { result != nil || failure != nil }

    public var outcome: Outcome {
        if let result {
            switch result.state {
            case WarpGateSignInResult.signedIn: return .signedIn
            case WarpGateSignInResult.signedOut: return .signedOut
            case WarpGateSignInResult.noSignInNeeded: return .noSignInNeeded
            case WarpGateSignInResult.stopped: return .stopped
            default: return .failed(reason)
            }
        }
        if let failure { return .failed(failure) }
        return .running
    }

    /// The failed step's reason, else the first line warp-gate gave.
    var reason: String? {
        if let step = steps.first(where: { $0.status == .failed }), let detail = step.detail, !detail.isEmpty {
            return detail
        }
        return result?.lines.first { !$0.isEmpty }
    }

    /// Whether the service is signed in, as this run declared it; nil for
    /// a run that settled nothing (stopped, failed, still running).
    public var confirmedSignIn: Bool? {
        switch outcome {
        case .signedIn: true
        case .signedOut: false
        default: nil
        }
    }

    /// The browser step is waiting for the answer: the box shows its
    /// clock, "Open the page again" and "Cancel".
    public var browserWaiting: Bool {
        !ended && url != nil && steps.contains { $0.id == "browser" && $0.status == .waiting }
    }

    /// Whole seconds before warp-gate gives up on the browser, or nil
    /// when nothing is waiting or no limit was given.
    public func secondsLeft(uptime: TimeInterval = ProcessInfo.processInfo.systemUptime) -> Int? {
        guard browserWaiting, let urlSince, let timeoutSeconds, timeoutSeconds > 0 else { return nil }
        let elapsed = max(0, uptime - urlSince)
        guard elapsed < Double(timeoutSeconds) else { return 0 }
        return timeoutSeconds - Int(elapsed.rounded(.down))
    }

    /// "4:59 left".
    public static func clock(_ seconds: Int) -> String {
        String(format: "%d:%02d left", seconds / 60, seconds % 60)
    }

    public mutating func apply(_ event: WarpGateSignInEvent,
                               uptime: TimeInterval = ProcessInfo.processInfo.systemUptime) {
        guard !ended else { return }
        switch event {
        case .start(_, _, let listed):
            // A step reported before `start` keeps its word.
            steps = listed.map { step in steps.first { $0.id == step.id } ?? step }
        case .step(let id, let n, let status, let detail):
            if let index = steps.firstIndex(where: { $0.id == id }) {
                steps[index].status = status
                steps[index].detail = detail
            } else {
                steps.append(WarpGateSignInStep(id: id, n: n, title: id, status: status, detail: detail))
            }
        case .url(let address, let timeout):
            url = address
            urlSince = uptime
            // A limit that is not a positive number of seconds is none.
            timeoutSeconds = timeout.flatMap { $0 > 0 ? $0 : nil }
        case .state(let declared):
            result = declared
            // The declared steps are the last word on each.
            for row in declared.steps {
                if let index = steps.firstIndex(where: { $0.id == row.id }) {
                    steps[index].status = .init(row.status)
                    steps[index].detail = row.detail.flatMap { $0.isEmpty ? nil : $0 }
                } else {
                    steps.append(WarpGateSignInStep(id: row.id, n: steps.count + 1, title: row.title,
                                                    status: .init(row.status), detail: row.detail))
                }
            }
        }
    }

    /// The process is over. A run with no declared state failed, with
    /// what swe said, or a plain sentence when it said nothing.
    public mutating func end(status: Int32, stderr: String) {
        guard result == nil, failure == nil else { return }
        // No state line. After Cancel, or with the stopped status, the run
        // was stopped (before warp-gate could say so): nothing of stderr is
        // shown, which may hold a traceback.
        if cancelling || status == Self.stoppedStatus {
            result = WarpGateSignInResult(state: WarpGateSignInResult.stopped, service: service)
            return
        }
        // Otherwise it ended with no result. Only swe's own refusals are
        // shown in its words (warp-gate missing or too old); anything else
        // on stderr can hold warp-gate's text, the sign-in address among
        // it, so the plain sentence stands in. The service list read after
        // it says where the sign-in stands.
        if status == 127, let missing = SweClient.envNotFoundName(stderr) {
            failure = SweError.notInstalled(missing).localizedDescription
        } else if let refusal = Self.sweRefusal(stderr) {
            failure = refusal
        } else {
            failure = Self.noResult(action)
        }
    }

    /// The run could not start, or was lost: `message` says why.
    public mutating func fail(_ message: String) {
        guard result == nil, failure == nil else { return }
        failure = message
    }
}

extension WarpGateServices {
    /// The same list with one service's `signed_in` set, and its sign-in
    /// date: the declared one (or the one it had) once signed in, none once
    /// signed out.
    func withSignedIn(_ signedIn: Bool, signedInAt: Int? = nil, for id: String) -> WarpGateServices {
        replacing(id) { $0.withSignedIn(signedIn, at: signedInAt) }
    }

    /// The same list with one service's reads or writes set.
    func withPermission(_ kind: WarpGateToolKind, _ value: WarpGatePermission, for id: String) -> WarpGateServices {
        replacing(id) { $0.copy(reads: kind == .reads ? value.rawValue : $0.reads,
                                writes: kind == .writes ? value.rawValue : $0.writes) }
    }

    private func replacing(_ id: String, _ change: (WarpGateService) -> WarpGateService) -> WarpGateServices {
        WarpGateServices(endpoint: endpoint, mode: mode, reachable: reachable,
                         services: services.map { $0.id == id ? change($0) : $0 },
                         catalogue: catalogue, connected: connected)
    }
}

extension WarpGateService {
    func withSignedIn(_ signedIn: Bool, at declared: Int? = nil) -> WarpGateService {
        // warp-gate's "not signed in" error is answered by a sign-in; any
        // other error stays until the list says otherwise.
        let stale = signedIn && error?.lowercased().hasPrefix("not signed in") == true
        return copy(state: stale ? "idle" : state, error: stale ? nil : error, signedIn: signedIn,
                    signedInAt: signedIn ? declared ?? signedInAt : nil)
    }

    func copy(state: String? = nil, error: String?? = nil, reads: String?? = nil, writes: String?? = nil,
              signedIn: Bool?? = nil, signedInAt: Int?? = nil) -> WarpGateService {
        WarpGateService(id: id, title: title, description: description, category: category, source: source,
                        on: on, gateable: gateable, whyNot: whyNot, state: state ?? self.state,
                        error: error ?? self.error, tools: tools,
                        toolsUnlisted: toolsUnlisted, indexedAt: indexedAt, expose: expose, keys: keys,
                        calls: calls, callErrors: callErrors, lastCall: lastCall, dir: dir, icon: icon,
                        reads: reads ?? self.reads, writes: writes ?? self.writes,
                        signedIn: signedIn ?? self.signedIn, signedInAt: signedInAt ?? self.signedInAt, kind: kind,
                        auth: auth, developer: developer, homepage: homepage, host: host)
    }
}

// MARK: - The Account section

/// What the service sheet's Account section shows: the service's sign-in
/// from the last list read, or the run going on or just over.
public enum WarpGateAccount: Equatable, Sendable {
    case signedIn(since: Date?)
    case notSignedIn
    /// The service answered without a sign-in.
    case notNeeded
    case running(WarpGateSignInRun)
    /// Stopped or failed, on a service that is not signed in: the declared
    /// state stays up, with its reason.
    case ended(WarpGateSignInRun)
    /// Stopped or failed while the service stays signed in (a "Sign in
    /// again" or a sign-out that did not go through): the earlier sign-in
    /// stands, and the run gives the reason and its steps.
    case kept(WarpGateSignInRun, since: Date?)

    /// A button the section offers.
    public enum Button: Hashable, Sendable {
        case signIn, signInAgain, signOut, openPage, cancel, tryAgain

        public var title: String {
            switch self {
            case .signIn: "Sign in"
            case .signInAgain: "Sign in again"
            case .signOut: "Sign out"
            case .openPage: "Open the page again"
            case .cancel: "Cancel"
            case .tryAgain: "Try again"
            }
        }
    }

    /// The headline's look.
    public enum Tone: Equatable, Sendable { case success, warning, danger, neutral }

    /// nil for a service warp-gate runs no sign-in for and no run: the
    /// sheet shows its Keys instead.
    ///
    /// Once a run has ended, a state it declared that changes the sign-in
    /// (`signed in`, `signed out`) is the news; otherwise the row (the
    /// service list's `signed_in`) decides whether the service is signed
    /// in, and the run gives the reason and its steps. A failed or stopped
    /// "Sign in again" therefore reads "Still signed in", never "Not
    /// signed in". docs/specs/G37-warp-gate-sign-in.md has the table.
    public static func of(signedIn: Bool?, signedInAt: Int?, run: WarpGateSignInRun?) -> WarpGateAccount? {
        let rowSince = signedInAt.map { Date(timeIntervalSince1970: TimeInterval($0)) }
        if let run {
            switch run.outcome {
            case .running: return .running(run)
            case .signedIn:
                let at = run.result?.signedInAt ?? signedInAt
                return .signedIn(since: at.map { Date(timeIntervalSince1970: TimeInterval($0)) })
            case .signedOut: return .notSignedIn
            case .noSignInNeeded: return .notNeeded
            case .stopped, .failed:
                return signedIn == true ? .kept(run, since: rowSince) : .ended(run)
            }
        }
        switch signedIn {
        case true?: return .signedIn(since: signedInAt.map { Date(timeIntervalSince1970: TimeInterval($0)) })
        case false?: return .notSignedIn
        case nil: return nil
        }
    }

    public var headline: String {
        switch self {
        case .signedIn: "Signed in"
        case .notSignedIn: "Not signed in"
        case .notNeeded: "No sign-in needed"
        case .running(let run): run.action == .login ? "Signing in" : "Signing out"
        case .kept: "Still signed in"
        case .ended(let run):
            switch run.outcome {
            case .stopped: "Stopped"
            case .failed: run.result?.state == WarpGateSignInResult.signOutIncomplete
                ? "Sign-out incomplete"
                : run.action == .login ? "Not signed in" : "Not signed out"
            default: ""
            }
        }
    }

    public var tone: Tone {
        switch self {
        case .signedIn, .kept: .success
        case .notSignedIn: .warning
        case .notNeeded, .running: .neutral
        case .ended(let run): run.outcome == .stopped ? .neutral : .danger
        }
    }

    /// The line under the headline.
    public func detail(locale: Locale = .current, timeZone: TimeZone = .current) -> String? {
        switch self {
        case .signedIn(let since):
            guard let since else { return "Refreshes on its own" }
            var style = Date.FormatStyle(date: .abbreviated, time: .omitted, locale: locale)
            style.timeZone = timeZone
            return "since \(since.formatted(style)) · refreshes on its own"
        case .notSignedIn, .notNeeded, .running: return nil
        case .kept(let run, _):
            if case .failed(let reason) = run.outcome {
                return reason ?? (run.action == .login ? "The new sign-in did not go through."
                                  : "The sign-out did not go through.")
            }
            return run.action == .login ? "The new sign-in was stopped." : "The sign-out was stopped."
        case .ended(let run):
            if case .failed(let reason) = run.outcome { return reason }
            return run.action == .login ? "The sign-in was stopped. No sign-in was saved." : "The sign-out was stopped."
        }
    }

    public var buttons: [Button] {
        switch self {
        case .signedIn: [.signInAgain, .signOut]
        case .notSignedIn: [.signIn]
        case .notNeeded: []
        case .running(let run): run.browserWaiting ? [.openPage, .cancel] : [.cancel]
        case .ended(let run):
            run.outcome == .stopped ? (run.action == .login ? [.signIn] : [.signOut]) : [.tryAgain]
        case .kept(let run, _):
            // Try again repeats what was tried; the sign-in that stands
            // can still be signed out of.
            run.action == .login ? [.tryAgain, .signOut] : [.tryAgain]
        }
    }

    /// The steps the box lists: a run's, none otherwise.
    public var steps: [WarpGateSignInStep] {
        switch self {
        case .running(let run), .ended(let run), .kept(let run, _): run.steps
        default: []
        }
    }

    /// The caption under the section.
    public static let caption = "warp-gate keeps the sign-in in ~/.warp-gate/oauth and never shows it here. "
        + "To switch accounts, sign in again in a private window."
}

// MARK: - Tools and Information

/// A service's `reads` or `writes`, as the Tools rows' dropdowns offer it.
public enum WarpGatePermission: String, CaseIterable, Equatable, Sendable, Identifiable {
    case allow, ask, off

    public var id: String { rawValue }

    public var title: String {
        switch self {
        case .allow: "Always allow"
        case .ask: "Ask first"
        case .off: "Off"
        }
    }

    /// A word warp-gate does not use reads as its default for that kind.
    public static func of(_ raw: String?, default fallback: WarpGatePermission) -> WarpGatePermission {
        raw.flatMap(WarpGatePermission.init(rawValue:)) ?? fallback
    }
}

/// Which of a service's settings `swe mcp gateway set` changes.
public enum WarpGateToolKind: String, Equatable, Sendable, CaseIterable {
    case reads, writes

    public var title: String { self == .reads ? "Reads" : "Writes" }

    /// warp-gate's default: reads run unasked, writes ask.
    public var fallback: WarpGatePermission { self == .reads ? .allow : .ask }

    /// The tools of this kind, by name.
    public func tools(_ listed: [WarpGateTools.Tool]) -> [WarpGateTools.Tool] {
        listed.filter { $0.readOnly == (self == .reads) }
    }
}

/// The service sheet's Information section.
public struct WarpGateInformation: Equatable, Sendable {
    public let developer: String?
    /// The developer's site; only a web address.
    public let homepage: URL?
    /// The host of the URL the service is reached at; never the path or
    /// the query.
    public let reachedAt: String?
    public let runs: String

    public static let hosted = "Hosted by the vendor, through warp-gate"

    public static func of(_ service: WarpGateService) -> WarpGateInformation {
        let homepage = service.homepage.flatMap(URL.init(string:)).flatMap {
            ["https", "http"].contains($0.scheme?.lowercased() ?? "") ? $0 : nil
        }
        let isHosted = service.kind == "hosted" || (service.kind == nil && service.host != nil)
        let runs = isHosted ? hosted : service.isBuiltIn ? "Built in" : "Custom"
        return WarpGateInformation(developer: service.developer.flatMap { $0.isEmpty ? nil : $0 },
                                   homepage: homepage, reachedAt: service.host, runs: runs)
    }

    /// The homepage as the link reads: its host, without "www.".
    public var homepageText: String? {
        guard let host = homepage?.host() else { return nil }
        return host.hasPrefix("www.") ? String(host.dropFirst(4)) : host
    }
}

// MARK: - Running swe with its stdout read line by line

/// A run that can be asked to stop: swe passes the signal to warp-gate,
/// which ends the run `stopped` and still says so.
public protocol WarpGateInterruptible: Sendable {
    func interrupt()
}

/// Runs `swe` and hands each stdout line on as it arrives. The seam the
/// sign-in's tests replace.
public protocol StreamingCommandRunning: Sendable {
    /// `started` gets the handle Cancel signals; `line` gets each stdout
    /// line, in order, without its newline. The result's `stdout` is
    /// empty: every line went to `line`.
    func stream(_ arguments: [String], started: @escaping @Sendable (any WarpGateInterruptible) -> Void,
                line: @escaping @Sendable (String) -> Void) async throws -> CommandResult
}

/// SIGINT to the swe process, once it runs; a request made before then
/// is kept and sent when it starts.
final class ProcessInterrupter: WarpGateInterruptible, @unchecked Sendable {
    private let lock = NSLock()
    private var process: Process?
    private var asked = false

    func attach(_ process: Process) {
        let now = lock.withLock { () -> Bool in
            self.process = process
            return asked
        }
        if now { interrupt() }
    }

    /// Cancel came before the process started.
    var wasAsked: Bool { lock.withLock { asked } }

    func interrupt() {
        let target = lock.withLock { () -> Process? in
            asked = true
            return process
        }
        // SIGINT, not the tree stop a cancelled `run` uses: warp-gate must
        // live to print how the run ended.
        if let target, target.isRunning { kill(target.processIdentifier, SIGINT) }
    }
}

/// Splits bytes into lines as they come.
final class LineSplitter: @unchecked Sendable {
    private var buffer = Data()

    func feed(_ data: Data, _ emit: (String) -> Void) {
        buffer.append(data)
        while let newline = buffer.firstIndex(of: 0x0A) {
            let line = buffer[buffer.startIndex..<newline]
            buffer = Data(buffer[buffer.index(after: newline)...])
            emit(String(decoding: line, as: UTF8.self))
        }
    }

    func finish(_ emit: (String) -> Void) {
        if !buffer.isEmpty { emit(String(decoding: buffer, as: UTF8.self)) }
        buffer = Data()
    }
}

private final class StderrBox: @unchecked Sendable {
    var data = Data()
}

extension ProcessRunner: StreamingCommandRunning {
    /// No deadline: a sign-in waits on the user in the browser, and
    /// warp-gate gives up on its own after its timeout. A cancelled
    /// caller interrupts it as Cancel does.
    public func stream(_ arguments: [String], started: @escaping @Sendable (any WarpGateInterruptible) -> Void,
                       line: @escaping @Sendable (String) -> Void) async throws -> CommandResult {
        let env: [String: String]
        if let environment {
            env = environment
        } else {
            env = await LoginShell.cachedEnvironment()
        }
        let activity = ProcessInfo.processInfo.beginActivity(options: .userInitiated, reason: "Signing in")
        defer { ProcessInfo.processInfo.endActivity(activity) }
        let process = Process()
        let launch = interpreter.map { (url: URL(fileURLWithPath: $0), arguments: [executable] + arguments,
                                        isDirect: false) }
            ?? Self.launchPlan(executable: executable, arguments: arguments)
        process.executableURL = launch.url
        process.arguments = launch.arguments
        process.environment = env
        process.standardInput = FileHandle.nullDevice
        let out = Pipe()
        let err = Pipe()
        process.standardOutput = out
        process.standardError = err
        let interrupter = ProcessInterrupter()
        return try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<CommandResult, Error>) in
                let group = DispatchGroup()
                let stderr = StderrBox()
                // Handed over first, so a Cancel already pressed reaches
                // it: then nothing starts and the run ends stopped.
                started(interrupter)
                if interrupter.wasAsked {
                    try? out.fileHandleForWriting.close()
                    try? err.fileHandleForWriting.close()
                    continuation.resume(returning: CommandResult(
                        status: WarpGateSignInRun.stoppedStatus, stdout: Data(), stderr: ""))
                    return
                }
                group.enter()
                process.terminationHandler = { _ in group.leave() }
                do {
                    try process.run()
                } catch {
                    try? out.fileHandleForWriting.close()
                    try? err.fileHandleForWriting.close()
                    if launch.isDirect, Self.isMissingFile(error as NSError) {
                        continuation.resume(returning: CommandResult(
                            status: 127, stdout: Data(), stderr: "env: \(executable): No such file or directory\n"))
                    } else {
                        continuation.resume(throwing: SweError.commandFailed(
                            status: 1, message: "Couldn't start \(executable): \(error.localizedDescription)"))
                    }
                    return
                }
                interrupter.attach(process)
                group.enter()
                DispatchQueue.global(qos: .userInitiated).async {
                    let splitter = LineSplitter()
                    let handle = out.fileHandleForReading
                    while true {
                        let chunk = handle.availableData
                        if chunk.isEmpty { break }
                        splitter.feed(chunk, line)
                    }
                    splitter.finish(line)
                    group.leave()
                }
                group.enter()
                DispatchQueue.global(qos: .userInitiated).async {
                    stderr.data = err.fileHandleForReading.readDataToEndOfFile()
                    group.leave()
                }
                group.notify(queue: .global()) {
                    continuation.resume(returning: CommandResult(
                        status: process.terminationStatus, stdout: Data(),
                        stderr: String(decoding: stderr.data, as: UTF8.self)))
                }
            }
        } onCancel: {
            interrupter.interrupt()
        }
    }
}

extension SweClient {
    /// `swe mcp gateway login|logout ID --events`: each event as it comes,
    /// then the exit status and what swe said on stderr. warp-gate's
    /// steps never carry a token; the `url` event's address is handed to
    /// the browser only.
    public func gatewaySignIn(_ action: WarpGateSignInAction, service: String,
                              started: @escaping @Sendable (any WarpGateInterruptible) -> Void,
                              event: @escaping @Sendable (WarpGateSignInEvent) -> Void) async throws -> CommandResult {
        guard let streaming = runner as? StreamingCommandRunning else {
            throw SweError.commandFailed(status: 1, message: "This build cannot follow a sign-in as it runs.")
        }
        return try await streaming.stream(["mcp", "gateway", action.rawValue, service, "--events"],
                                          started: started) { line in
            if let parsed = WarpGateSignInEvent.parse(line) { event(parsed) }
        }
    }

    /// `swe mcp gateway set ID --reads=… --writes=…`.
    public func gatewaySet(service: String, kind: WarpGateToolKind,
                           to value: WarpGatePermission) async throws -> WarpGateSetResult {
        try await call(["mcp", "gateway", "set", service, "--\(kind.rawValue)=\(value.rawValue)", "--json"])
    }
}
