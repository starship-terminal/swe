import Foundation
import Testing
@testable import SessionWebShell

/// `SessionWebLoad`: every phase meets every event. The invariants hold for
/// the whole matrix; the table pins the transitions the native layer
/// depends on.
@Suite struct SessionWebPhaseTests {
    static let saved = Date(timeIntervalSince1970: 1_800_000_000)

    /// A load in each phase, reached the way the shell reaches it.
    static func load(in phase: SessionWebPhase) -> SessionWebLoad {
        var load = SessionWebLoad()
        let events: [ShellEvent]
        switch phase {
        case .loading: events = [.loadStarted]
        case .ready: events = [.loadStarted, .mainDocument(status: 200, source: .network, savedAt: nil), .loadFinished]
        case .savedCopy: events = [.loadStarted, .mainDocument(status: 200, source: .cache, savedAt: saved), .loadFinished]
        case .reconnecting:
            load = Self.load(in: .ready)
            events = [.requestFailed(.unreachable)]
        case .unreachable: events = [.loadStarted, .loadFailed(.unreachable)]
        case .refused:
            load = Self.load(in: .ready)
            events = [.response(status: 401, source: .network)]
        case .notBuilt: events = [.loadStarted, .mainDocument(status: 503, source: .network, savedAt: nil)]
        case .broken: events = [.loadStarted, .loadFailed(.other("boom"))]
        case .unavailable(let reason):
            load.markUnavailable(reason)
            return load
        }
        for event in events { load.apply(event) }
        #expect(load.phase.kind == phase.kind, "setup for \(phase) reached \(load.phase)")
        return load
    }

    static let phases: [SessionWebPhase] = [
        .unavailable(.notStarted), .loading, .ready, .savedCopy(savedAt: saved), .reconnecting,
        .unreachable, .refused, .notBuilt, .broken("boom"),
    ]

    static let events: [ShellEvent] = [
        .loadStarted,
        .mainDocument(status: 200, source: .network, savedAt: nil),
        .mainDocument(status: 200, source: .cache, savedAt: saved),
        .mainDocument(status: 304, source: .network, savedAt: nil),
        .mainDocument(status: 401, source: .network, savedAt: nil),
        .mainDocument(status: 403, source: .network, savedAt: nil),
        .mainDocument(status: 404, source: .network, savedAt: nil),
        .mainDocument(status: 500, source: .network, savedAt: nil),
        .mainDocument(status: 502, source: .network, savedAt: nil),
        .mainDocument(status: 503, source: .network, savedAt: nil),
        .loadFinished,
        .drew(true), .drew(false),
        .loadFailed(.unreachable), .loadFailed(.refused), .loadFailed(.cancelled), .loadFailed(.other("x")),
        .response(status: 200, source: .network), .response(status: 200, source: .cache),
        .response(status: 401, source: .network), .response(status: 403, source: .network),
        .response(status: 401, source: .cache), .response(status: 404, source: .network),
        .response(status: 500, source: .network),
        .requestFailed(.unreachable), .requestFailed(.refused), .requestFailed(.cancelled),
        .requestFailed(.other("x")),
    ]

    static func after(_ phase: SessionWebPhase, _ event: ShellEvent) -> SessionWebPhase {
        var load = load(in: phase)
        load.apply(event)
        return load.phase
    }

    // MARK: Invariants over the whole matrix

    @Test func aNewLoadAlwaysShowsTheSpinner() {
        for phase in Self.phases {
            #expect(Self.after(phase, .loadStarted) == .loading, "\(phase)")
        }
    }

    @Test func aNativeScreenOnlyGivesWayToANewLoad() {
        for phase in Self.phases where phase.coversPage && phase != .loading {
            for event in Self.events where event != .loadStarted {
                #expect(Self.after(phase, event).coversPage, "\(phase) + \(event)")
            }
        }
    }

    @Test func cancelsAndCachedAnswersChangeNothing() {
        let quiet: [ShellEvent] = [
            .loadFailed(.cancelled), .requestFailed(.cancelled),
            .response(status: 200, source: .cache), .response(status: 401, source: .cache),
            .drew(true),
        ]
        for phase in Self.phases {
            for event in quiet {
                #expect(Self.after(phase, event) == phase, "\(phase) + \(event)")
            }
        }
    }

    @Test func aFailedRequestOnlyEverTakesALivePageToReconnecting() {
        for phase in Self.phases {
            for failure in [ShellFailure.unreachable, .refused, .other("x")] {
                let next = Self.after(phase, .requestFailed(failure))
                if phase == .ready, failure == .unreachable {
                    #expect(next == .reconnecting)
                } else {
                    #expect(next == phase, "\(phase) + \(failure)")
                }
            }
        }
    }

    @Test func noEventLeavesThePhaseLoadingOnceTheDocumentFailed() {
        // A main document that can't arrive always ends somewhere with words.
        for failure in [ShellFailure.unreachable, .refused, .other("x")] {
            let phase = Self.after(.loading, .loadFailed(failure))
            #expect(phase != .loading && phase.coversPage, "\(failure)")
        }
    }

    // MARK: The transitions the app shows

    @Test func theMainDocumentDecidesWhatTheLoadBecomes() {
        func finished(_ events: [ShellEvent]) -> SessionWebPhase {
            var load = SessionWebLoad()
            for event in [.loadStarted] + events + [.loadFinished] { load.apply(event) }
            return load.phase
        }
        #expect(finished([.mainDocument(status: 200, source: .network, savedAt: nil)]) == .ready)
        #expect(finished([.mainDocument(status: 200, source: .cache, savedAt: Self.saved)])
                == .savedCopy(savedAt: Self.saved))
        #expect(finished([.mainDocument(status: 401, source: .network, savedAt: nil)]) == .refused)
        #expect(finished([.mainDocument(status: 403, source: .network, savedAt: nil)]) == .refused)
        #expect(finished([.mainDocument(status: 503, source: .network, savedAt: nil)]) == .notBuilt)
        #expect(finished([.mainDocument(status: 502, source: .network, savedAt: nil)]) == .unreachable)
        #expect(finished([.mainDocument(status: 504, source: .network, savedAt: nil)]) == .unreachable)
        #expect(finished([.mainDocument(status: 404, source: .network, savedAt: nil)])
                == .broken("The hub answered 404 for the session view."))
        // No main-document event (about:blank): the load is the page's own.
        #expect(finished([]) == .ready)
    }

    @Test func theHubComingBackLiftsTheBanner() {
        #expect(Self.after(.reconnecting, .response(status: 200, source: .network)) == .ready)
        #expect(Self.after(.savedCopy(savedAt: Self.saved), .response(status: 200, source: .network)) == .ready)
        #expect(Self.after(.reconnecting, .response(status: 404, source: .network)) == .ready)
        // A hub that answers 5xx is not back yet.
        #expect(Self.after(.reconnecting, .response(status: 500, source: .network)) == .reconnecting)
    }

    @Test func aRefusedCredentialCoversTheLivePage() {
        for phase in [SessionWebPhase.ready, .savedCopy(savedAt: Self.saved), .reconnecting] {
            #expect(Self.after(phase, .response(status: 401, source: .network)) == .refused)
            #expect(Self.after(phase, .response(status: 403, source: .network)) == .refused)
        }
        // While loading the spinner stays, but the load ends refused: the
        // page's first API call was refused and its client will not retry.
        #expect(Self.after(.loading, .response(status: 401, source: .network)) == .loading)
        var load = SessionWebLoad()
        for event: ShellEvent in [.loadStarted, .mainDocument(status: 200, source: .network, savedAt: nil),
                                  .response(status: 200, source: .network), .response(status: 403, source: .network),
                                  .loadFinished] {
            load.apply(event)
        }
        #expect(load.phase == .refused)
        // A new load forgets it.
        for event: ShellEvent in [.loadStarted, .mainDocument(status: 200, source: .network, savedAt: nil),
                                  .loadFinished] {
            load.apply(event)
        }
        #expect(load.phase == .ready)
        // A refusal answered from the cache is no refusal by the hub.
        var cached = SessionWebLoad()
        for event: ShellEvent in [.loadStarted, .response(status: 401, source: .cache), .loadFinished] {
            cached.apply(event)
        }
        #expect(cached.phase == .ready)
    }

    @Test func aPageThatNeverDrewIsBroken() {
        for phase in [SessionWebPhase.ready, .savedCopy(savedAt: Self.saved), .reconnecting] {
            #expect(Self.after(phase, .drew(false)) == .broken("The session view did not load."))
        }
        #expect(Self.after(.loading, .drew(false)) == .loading)
    }

    @Test func failuresGetTheirOwnWords() {
        #expect(Self.after(.loading, .loadFailed(.unreachable)) == .unreachable)
        #expect(Self.after(.loading, .loadFailed(.other("The page went away."))) == .broken("The page went away."))
        #expect(Self.after(.loading, .loadFailed(.refused))
                == .broken("The shell refused to load the session view."))
    }

    @Test func whichPhasesCoverThePageAndWhichRetry() {
        let covering = Self.phases.filter(\.coversPage).map(\.kind)
        #expect(covering == ["unavailable", "loading", "unreachable", "refused", "notBuilt", "broken"])
        let retrying = Self.phases.filter(\.retriesByItself).map(\.kind)
        #expect(retrying == ["unavailable", "savedCopy", "reconnecting", "unreachable"])
    }

    @Test func failuresAreSortedByWhatTheHostDoes() {
        #expect(ShellFailure(URLError(.cannotConnectToHost)) == .unreachable)
        #expect(ShellFailure(URLError(.timedOut)) == .unreachable)
        #expect(ShellFailure(URLError(.networkConnectionLost)) == .unreachable)
        #expect(ShellFailure(URLError(.cancelled)) == .cancelled)
        #expect(ShellFailure(NSError(domain: "WebKitErrorDomain", code: 102)) == .cancelled)
        #expect(ShellFailure(NSError(domain: HubSchemeHandler.errorDomain, code: 1)) == .refused)
        if case .other = ShellFailure(URLError(.badServerResponse)) {} else { Issue.record("bad server response") }
    }
}

extension SessionWebPhase {
    /// The case name alone, for comparing lists.
    var kind: String {
        switch self {
        case .unavailable: return "unavailable"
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
