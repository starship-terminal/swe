import Foundation

// The MCP page's control pane (docs/specs/G38-mcp-two-panes.md): which
// servers each harness is given. The view draws values from here and runs
// nothing itself; `McpHarnessBoardTests` pins every rule.

/// Where a read stands: still out, in, or failed.
public enum McpGatewayRead: Sendable, Equatable {
    case reading
    case read
    case failed
}

/// What the control pane needs to know about Warp-Gate, from the gateway
/// model's last read. With no warp-gate installed it is `.none`: every
/// server is an own copy.
///
/// Before G39 the list has no `given_to`, and where a server stands with a
/// harness can rest on the gateway: in `single` mode a connected harness
/// reaches every shared server through its one entry, and only the
/// gateway's service list says which servers are shared and which
/// harnesses are connected. A list not read yet is not an empty list.
/// For a server with no `given_to` that the harness does not hold itself:
///
/// | Gateway read                            | Server              | Where it stands                                      |
/// |-----------------------------------------|---------------------|------------------------------------------------------|
/// | not installed, or off                   | any                 | from `harnesses` and `disabled_in`                   |
/// | status still out                        | any                 | unknown: the pane and the sheet show loading         |
/// | on, `single`, service list still out    | any                 | unknown: the pane and the sheet show loading         |
/// | on, `per_server`, list out or failed    | any                 | from `harnesses` and `disabled_in`                   |
/// | on, `single`, list read                 | any                 | decided: a connected harness reaches a shared server |
/// | status failed (mode unknown)            | marked shared       | unknown: switch locked, Add disabled, note shown     |
/// | on, `single`, list failed               | marked shared       | unknown: switch locked, Add disabled, note shown     |
/// | status or list failed                   | not marked shared   | from `harnesses` and `disabled_in`, Add enabled      |
/// | status or list failed, nothing marked   | any                 | as above, and the note still shows                   |
///
/// The note ("Warp-Gate could not be read") shows whenever the read the
/// placement needs failed and some server has no `given_to`: a first read
/// that fails in `single` mode marks nothing shared, yet a connected
/// harness may reach servers the list places as not given.
///
/// A server is marked shared when the last service list read (a stale one
/// included) runs it, or when the list's `url` for it is swe's own
/// `/mcp/<name>` entry. A server with `given_to`, or one the harness holds
/// an entry for (an old off mark or not), never waits for the gateway.
public struct McpGatewayFacts: Equatable, Sendable {
    public var phase: WarpGatePhase
    public var endpoint: String?
    /// The gateway is on in `single` mode: a connected harness holds the
    /// one `warp-gate` entry.
    public var single: Bool
    /// Every hub service the last list read names, by id. `on` says which
    /// run behind it. After a failed read it is the list before, kept for
    /// titles and logos; `list` says whether it is current.
    public var services: [String: WarpGateService]
    /// Harnesses whose config holds the one `warp-gate` entry.
    public var connected: Set<String>
    /// Where the read of the service list stands.
    public var list: McpGatewayRead

    public init(phase: WarpGatePhase, endpoint: String? = nil, single: Bool = false,
                services: [String: WarpGateService] = [:], connected: Set<String> = [],
                list: McpGatewayRead = .read) {
        self.phase = phase
        self.endpoint = endpoint
        self.single = single
        self.services = services
        self.connected = connected
        self.list = list
    }

    /// No warp-gate on this Mac.
    public static let none = McpGatewayFacts(phase: .notInstalled)

    /// Nothing read yet: no server without `given_to` can be placed.
    public static let loading = McpGatewayFacts(phase: .loading, list: .reading)

    public init(status: WarpGateStatus?, services list: WarpGateServices?, phase: WarpGatePhase,
                single: Bool, read: McpGatewayRead = .read) {
        self.init(phase: phase,
                  endpoint: list?.endpoint ?? status?.endpoint,
                  single: single,
                  services: Dictionary((list?.services ?? []).map { ($0.id, $0) },
                                       uniquingKeysWith: { first, _ in first }),
                  connected: Set((list?.connected ?? []).filter { $0.connected && $0.supported }.map(\.harness)),
                  list: read)
    }

    /// The facts as the gateway model holds them now. The model publishes
    /// the status before it asks for the service list, and keeps the last
    /// list through a failed read: `list` tells the three apart.
    @MainActor public init(_ warp: WarpGateModel) {
        guard warp.phase != .loading else {
            self = .loading
            return
        }
        let read: McpGatewayRead =
            if warp.servicesError != nil { .failed }
            else if warp.services != nil { .read }
            // Asked for and not back yet; a read that ended with neither a
            // list nor an error was cut short, and nothing reads it again
            // until Refresh.
            else if warp.loading { .reading }
            else { .failed }
        self.init(status: warp.status, services: warp.services, phase: warp.phase, single: warp.isSingle,
                  read: read)
    }

    /// The gateway is switched on, answering or not.
    public var active: Bool { phase.switchOn }

    /// Whether what the gateway says about who reaches what is in: the
    /// status, and in `single` mode the service list too. In `per_server`
    /// mode every harness holds its own entries, so the list places nothing.
    public var placement: McpGatewayRead {
        switch phase {
        case .loading: .reading
        case .failed: .failed
        case .notInstalled, .off: .read
        case .on, .notAnswering: single ? list : .read
        }
    }

    /// The pane and the sheet show loading: the gateway's answer is still
    /// out and some server has no `given_to` to place it by.
    public func waits(for servers: [McpServer]) -> Bool {
        placement == .reading && servers.contains { $0.givenTo == nil }
    }

    /// Services that run behind the gateway, by the last list read.
    public var onCount: Int { services.values.count { $0.on } }

    /// The hub server `name` runs behind the gateway, which is on, by a
    /// list read that is current.
    public func serves(_ name: String) -> Bool {
        active && list == .read && services[name]?.on == true
    }

    /// The server may run behind the gateway, by what is known without a
    /// current read: the last list read, or the list's own entries.
    public func markedShared(_ server: McpServer) -> Bool {
        services[server.name]?.on == true || McpHarnessBoard.isGatewayURL(server)
    }

    /// Whether where `server` stands with `harness` is still unknown, and
    /// why: the read is out, or it failed. Nil when it is known. See the
    /// table above.
    public func unsettled(_ server: McpServer, in harness: String) -> McpGatewayRead? {
        guard server.givenTo == nil else { return nil }
        if server.harnesses.contains(harness) { return nil }
        switch placement {
        case .read: return nil
        case .reading: return .reading
        case .failed: return markedShared(server) ? .failed : nil
        }
    }
}

/// The one line above the rail: "Warp-Gate", its state and service count,
/// the endpoint. It opens the gateway pane.
public struct McpGatewayLine: Equatable, Sendable {
    public let arrow: StateArrows.Kind
    /// "Warp-Gate", or the sentence when it is not installed.
    public let title: String
    /// "On · 8 services"; nil while the first read is out.
    public let state: String?
    public let endpoint: String?
    /// What VoiceOver reads for the whole line.
    public let accessibility: String

    public static func of(_ gateway: McpGatewayFacts) -> McpGatewayLine {
        // No count until the list is in, and none from a list that failed.
        let services: String? = switch gateway.list {
        case .read: gateway.onCount == 1 ? "1 service" : "\(gateway.onCount) services"
        case .reading: nil
        case .failed: "services could not be read"
        }
        let endpoint = gateway.endpoint
        func joined(_ state: String) -> String { services.map { "\(state) · \($0)" } ?? state }
        func line(_ arrow: StateArrows.Kind, _ state: String?, endpoint: String? = nil) -> McpGatewayLine {
            McpGatewayLine(arrow: arrow, title: "Warp-Gate", state: state, endpoint: endpoint,
                           accessibility: "Warp-Gate" + (state.map { ", \($0)" } ?? ""))
        }
        switch gateway.phase {
        case .loading:
            return line(.grey, nil)
        case .failed:
            return line(.grey, "Status unknown")
        case .notInstalled:
            return McpGatewayLine(arrow: .grey, title: "Warp-Gate is not installed", state: nil, endpoint: nil,
                                  accessibility: "Warp-Gate is not installed")
        case .off:
            return line(.grey, "Off")
        case .notAnswering:
            return line(.yellow, joined("Not answering"), endpoint: endpoint)
        case .on:
            return line(gateway.list == .failed ? .yellow : .green, joined("On"), endpoint: endpoint)
        }
    }
}

/// How a harness stands with a server.
public enum McpGiven: Sendable, Equatable {
    /// Its sessions can use it now.
    case given
    /// On the harness's off list; swe keeps the copy it had.
    case turnedOff
    /// Neither.
    case notGiven
}

/// How a server reaches a harness, in the row's detail words.
public enum McpRoute: Sendable, Equatable {
    case gateway(tools: Int?)
    case ownLocal
    case ownRemote

    public var detail: String {
        switch self {
        case .gateway(let tools?): "Through Warp-Gate · \(tools == 1 ? "1 tool" : "\(tools) tools")"
        case .gateway(nil): "Through Warp-Gate"
        case .ownLocal: "Own copy · local"
        case .ownRemote: "Own copy · remote"
        }
    }
}

/// A warning tag on a row.
public enum McpRowTag: Sendable, Equatable {
    case differsFromHub
    case notInHub

    public var title: String {
        switch self {
        case .differsFromHub: "Differs from the hub"
        case .notInHub: "Not in the hub yet"
        }
    }

    public var hint: String {
        switch self {
        case .differsFromHub: "This harness holds another definition than the other harnesses do. Open the server to see which."
        case .notInHub: "Found in a harness only. The next swe mcp sync adopts it into the hub."
        }
    }
}

/// One server in one harness's Given or Turned off group.
public struct McpHarnessRow: Identifiable, Equatable, Sendable {
    public var id: String { server.name }
    public let server: McpServer
    /// The hub's title, the hub id when it has none.
    public let title: String
    /// warp-gate's logo id for the service, when it names one.
    public let icon: String?
    public let state: McpGiven
    public let route: McpRoute
    public let tag: McpRowTag?
    /// Why the switch cannot be flipped, nil when it can.
    public let lock: String?

    public var isOn: Bool { state == .given }

    /// The row's second line. A server turned off does not reach the
    /// harness, so it says only where the hub's definition runs.
    public var detail: String {
        guard state == .turnedOff else { return route.detail }
        return server.isRemote(from: McpServer.hubSource) ? "Remote" : "Local"
    }
}

/// A server the Add servers sheet offers a harness.
public struct McpAddCandidate: Identifiable, Equatable, Sendable {
    public var id: String { server.name }
    public let server: McpServer
    public let title: String
    public let icon: String?
    public let category: WarpGateCategory
    /// It is on this harness's off list, so Add restores its kept copy.
    public let wasTurnedOff: Bool
    /// It runs behind the gateway, which is on.
    public let onGate: Bool
    /// Why Add is disabled, nil when it works.
    public let unavailable: String?

    /// The row's second line: "Dev · Local", with where it stands first
    /// for one turned off.
    public var detail: String {
        let host = server.isRemote(from: McpServer.hubSource) ? "Remote" : "Local"
        return (wasTurnedOff ? "Turned off · " : "") + "\(category.title) · \(host)"
    }
}

/// The sheet's rows for a search and a category.
public struct McpAddList: Equatable, Sendable {
    public let running: [McpAddCandidate]
    public let hub: [McpAddCandidate]
    /// Every candidate before the filter: "Search N servers".
    public let total: Int

    public var shown: Int { running.count + hub.count }
    public var isEmpty: Bool { shown == 0 }
    /// The harness is given every hub server: nothing to add.
    public var nothingLeft: Bool { total == 0 }

    public static func make(_ candidates: [McpAddCandidate], category: WarpGateCategory? = nil,
                            query: String = "") -> McpAddList {
        let words = query.lowercased().split(whereSeparator: \.isWhitespace).map(String.init)
        let kept = candidates.filter { candidate in
            if let category, candidate.category != category { return false }
            let text = [candidate.title, candidate.server.name, candidate.category.title]
                .joined(separator: " ").lowercased()
            return words.allSatisfy(text.contains)
        }
        return McpAddList(running: kept.filter(\.onGate), hub: kept.filter { !$0.onGate },
                          total: candidates.count)
    }
}

/// One harness in the rail.
public struct McpRailItem: Identifiable, Equatable, Sendable {
    public var id: String { harness }
    public let harness: String
    public let given: Int
    public let turnedOff: Int
}

/// One harness's side of the page.
public struct McpHarnessBoard: Equatable, Sendable {
    public let harness: String
    /// Servers the harness is given.
    public let given: [McpHarnessRow]
    /// Servers on its off list.
    public let turnedOff: [McpHarnessRow]
    /// Every hub server it holds nothing for: what the Add servers sheet
    /// offers, turned off ones included.
    public let candidates: [McpAddCandidate]
    /// Its config takes servers started with a command only.
    public let takesLocalOnly: Bool
    /// Said above the list when the gateway could not be read and some
    /// server's place therefore rests on a guess.
    public let gatewayNote: String?

    /// The harness header's "3 on · 2 turned off".
    public var summary: String {
        turnedOff.isEmpty ? "\(given.count) on" : "\(given.count) on · \(turnedOff.count) turned off"
    }

    /// The footer's sentence; the same action sits beside it.
    public func footer(name: String) -> String {
        if given.isEmpty, turnedOff.isEmpty, candidates.isEmpty { return "The hub holds no servers yet." }
        return switch candidates.count {
        case 0: "Every server in the hub is in \(name)."
        case 1: "1 more server is not in \(name)."
        case let count: "\(count) more servers are not in \(name)."
        }
    }

    public static let singleLock = "Every connected harness reaches it until warp-gate filters by harness."
    public static let localOnlyReason = "Takes local servers only"
    public static let gatewayUnreadReason = "Warp-Gate could not be read"
    public static let gatewayReadingReason = "Reading Warp-Gate"

    /// The list's `url` for the server is swe's own `/mcp/<name>` entry at
    /// the gateway's loopback address: the entry sync writes for a shared
    /// server in `per_server` mode.
    public static func isGatewayURL(_ server: McpServer) -> Bool {
        guard let url = server.url else { return false }
        let prefix = "http://127.0.0.1:", suffix = "/mcp/" + server.name
        guard url.count > prefix.count + suffix.count, url.hasPrefix(prefix), url.hasSuffix(suffix) else {
            return false
        }
        return url.dropFirst(prefix.count).dropLast(suffix.count).allSatisfy { $0.isASCII && $0.isNumber }
    }

    /// The list says `harness` holds swe's `/mcp/<name>` entry for the
    /// server. `url` is the first holder's definition, and the list files
    /// the gateway's URL in the same group as the hub's own definition, so
    /// a harness agrees with the first holder and holds a URL.
    static func holdsGatewayURL(_ server: McpServer, _ harness: String) -> Bool {
        guard server.harnesses.contains(harness), isGatewayURL(server), let first = server.harnesses.first,
              server.group(of: harness) == server.group(of: first) else { return false }
        return server.remoteIn?.contains(harness) ?? true
    }

    // MARK: Rules

    /// Where `server` stands with `harness`. With `given_to` (G39) that
    /// list decides; without it a server is given when the harness holds
    /// an entry, and in `single` mode every connected harness reaches a
    /// shared server the off list does not name.
    public static func state(of server: McpServer, in harness: String,
                             gateway: McpGatewayFacts) -> McpGiven {
        if let givenTo = server.givenTo {
            // `given_to` is what the harness reaches now, an off-list mark
            // or not: behind a gateway that cannot filter by harness it
            // still reaches a server it is turned off for.
            if givenTo.contains(harness) { return .given }
            return server.disabledIn.contains(harness) ? .turnedOff : .notGiven
        }
        // Before G39 nothing filters by harness: a connected harness
        // reaches a shared server through its one entry whatever its off
        // list says.
        if reachesAlone(server, harness, gateway) { return .given }
        // An entry the harness holds is given even under an old off mark
        // (put back by hand): `disable` takes it out again.
        if server.harnesses.contains(harness) { return .given }
        if server.disabledIn.contains(harness) { return .turnedOff }
        return .notGiven
    }

    /// Before G39: a connected harness reaches a shared server through
    /// the one entry, and nothing filters it.
    private static func reachesAlone(_ server: McpServer, _ harness: String,
                                     _ gateway: McpGatewayFacts) -> Bool {
        gateway.single && gateway.serves(server.name) && gateway.connected.contains(harness)
    }

    /// How `server` reaches `harness`, or would, if it were given.
    public static func route(of server: McpServer, in harness: String,
                             gateway: McpGatewayFacts) -> McpRoute {
        let tools = gateway.serves(server.name) ? gateway.services[server.name]?.tools : nil
        // The harness holds the gateway's own entry: it goes through the
        // gate whether or not the gateway has answered yet. The tool count
        // comes only from a current list.
        if gateway.phase != .notInstalled, gateway.phase != .off, holdsGatewayURL(server, harness) {
            return .gateway(tools: tools)
        }
        if gateway.serves(server.name) {
            let through: Bool
            if gateway.single {
                through = gateway.connected.contains(harness)
            } else if McpServer.localOnly.contains(harness) {
                through = false
            } else if server.harnesses.contains(harness), let remoteIn = server.remoteIn {
                // The entry the harness holds: a command it kept in place
                // of the gateway's URL is its own copy.
                through = remoteIn.contains(harness)
            } else {
                through = true
            }
            if through { return .gateway(tools: tools) }
        }
        let remote = server.harnesses.contains(harness)
            ? server.isRemote(from: harness)
            : server.isRemote(from: McpServer.hubSource)
        return remote ? .ownRemote : .ownLocal
    }

    /// The definition most harnesses agree on: the largest group, the
    /// first on a tie (definition A, as the server sheet letters them).
    static func referenceGroup(of server: McpServer) -> Int {
        let groups = server.groups
        return groups.indices.max { a, b in
            groups[a].count == groups[b].count ? a > b : groups[a].count < groups[b].count
        } ?? 0
    }

    /// The warning tag: another definition than the rest hold, or a server
    /// the hub does not have yet. The list says which harnesses agree,
    /// not what the hub holds, so the hub's definition stands for the one
    /// most harnesses hold.
    public static func tag(of server: McpServer, in harness: String) -> McpRowTag? {
        guard server.harnesses.contains(harness) else { return nil }
        if !server.inHub { return .notInHub }
        if server.groups.count > 1, let group = server.group(of: harness),
           group != referenceGroup(of: server) {
            return .differsFromHub
        }
        return nil
    }

    /// Why a row's switch is locked, nil when it can be flipped.
    static func lock(of server: McpServer, in harness: String, state: McpGiven,
                     gateway: McpGatewayFacts) -> String? {
        switch state {
        case .given:
            // Reached through the one `warp-gate` entry, which does not
            // leave it out for this harness: turning it off would change
            // nothing. Before G39 nothing filters by harness; with
            // `given_to`, a harness still on the list and on its off list
            // is behind an entry that cannot filter. A copy the harness
            // holds itself, off list or not, switches off as usual.
            guard reachesAlone(server, harness, gateway) else { return nil }
            return server.givenTo == nil || server.disabledIn.contains(harness) ? singleLock : nil
        case .turnedOff:
            // Sync would skip the entry the switch asks for. The list does
            // not say what the kept copy is, so this goes by the hub's.
            if !server.canBeOn(in: harness) { return localOnlyReason }
            return reason(gateway.unsettled(server, in: harness))
        case .notGiven:
            return nil
        }
    }

    /// Why a control waits on a server whose place is still unknown.
    private static func reason(_ unsettled: McpGatewayRead?) -> String? {
        switch unsettled {
        case .failed: gatewayUnreadReason
        case .reading: gatewayReadingReason
        case .read, nil: nil
        }
    }

    /// The category a server files under in the Add servers sheet: the
    /// hub's own type, else the one warp-gate gives the service (the hub
    /// entry usually carries none), else Other.
    public static func category(of server: McpServer, gateway: McpGatewayFacts) -> WarpGateCategory {
        if let type = server.type?.lowercased(), let known = WarpGateCategory(rawValue: type) { return known }
        if let raw = gateway.services[server.name]?.category { return WarpGateCategory.of(raw) }
        return .other
    }

    // MARK: Building

    private static func byTitle<T>(_ rows: [T], _ title: KeyPath<T, String>, _ id: (T) -> String) -> [T] {
        rows.sorted {
            let (a, b) = ($0[keyPath: title].lowercased(), $1[keyPath: title].lowercased())
            return a == b ? id($0) < id($1) : a < b
        }
    }

    /// The title the hub gives a server, its id when it gives none.
    public static func title(of server: McpServer, gateway: McpGatewayFacts) -> String {
        let title = gateway.services[server.name]?.title ?? ""
        return title.isEmpty ? server.name : title
    }

    /// Why Add is disabled for a hub server this harness does not hold.
    static func unavailable(_ server: McpServer, in harness: String, gateway: McpGatewayFacts) -> String? {
        if !server.canBeOn(in: harness) { return localOnlyReason }
        // A shared server this harness may already reach through its
        // `warp-gate` entry, while the gateway has not said: not offered.
        return reason(gateway.unsettled(server, in: harness))
    }

    /// `servers` is the list without the gateway's own entry.
    public static func make(servers: [McpServer], harness: String,
                            gateway: McpGatewayFacts = .none) -> McpHarnessBoard {
        var given: [McpHarnessRow] = []
        var off: [McpHarnessRow] = []
        var candidates: [McpAddCandidate] = []
        for server in servers {
            let state = state(of: server, in: harness, gateway: gateway)
            let title = title(of: server, gateway: gateway)
            if state != .notGiven {
                let row = McpHarnessRow(
                    server: server, title: title, icon: gateway.services[server.name]?.icon, state: state,
                    route: route(of: server, in: harness, gateway: gateway),
                    tag: state == .given ? tag(of: server, in: harness) : nil,
                    lock: lock(of: server, in: harness, state: state, gateway: gateway))
                if state == .given { given.append(row) } else { off.append(row) }
            }
            if state != .given, server.inHub {
                candidates.append(McpAddCandidate(
                    server: server, title: title, icon: gateway.services[server.name]?.icon,
                    category: category(of: server, gateway: gateway),
                    wasTurnedOff: state == .turnedOff,
                    onGate: gateway.serves(server.name),
                    unavailable: unavailable(server, in: harness, gateway: gateway)))
            }
        }
        return McpHarnessBoard(
            harness: harness,
            given: byTitle(given, \.title, \.id),
            turnedOff: byTitle(off, \.title, \.id),
            candidates: byTitle(candidates, \.title, \.id),
            takesLocalOnly: McpServer.localOnly.contains(harness),
            gatewayNote: gateway.placement == .failed && servers.contains { $0.givenTo == nil }
                ? "Warp-Gate could not be read, so servers it runs for \(HarnessMark(harness).name) may be missing here."
                : nil)
    }

    /// The rail: every harness in the user's order, then any the order
    /// does not name in swe's own.
    public static func rail(harnesses: [String], servers: [McpServer], order: [String],
                            gateway: McpGatewayFacts = .none) -> [McpRailItem] {
        ordered(harnesses, by: order).map { harness in
            let states = servers.map { state(of: $0, in: harness, gateway: gateway) }
            return McpRailItem(harness: harness, given: states.count { $0 == .given },
                               turnedOff: states.count { $0 == .turnedOff })
        }
    }

    /// `ids` in `order`'s order; ids it does not name keep their own
    /// order after them.
    public static func ordered(_ ids: [String], by order: [String]) -> [String] {
        let rank = Dictionary(order.enumerated().map { ($1, $0) }, uniquingKeysWith: { first, _ in first })
        return ids.enumerated().sorted {
            switch (rank[$0.element], rank[$1.element]) {
            case let (a?, b?): a < b
            case (_?, nil): true
            case (nil, _?): false
            case (nil, nil): $0.offset < $1.offset
            }
        }.map(\.element)
    }
}

/// The read that follows one of the control pane's own writes. It takes
/// `mcp.json`'s time and records it, so the watcher skips the events the
/// write raised, then reads. A change from outside that lands during the
/// read moves the time: the read runs once more, and no more than that.
/// Returns whether the time moved again during that second read, which
/// the caller then follows as the watcher would.
public enum McpRereadAfterWrite {
    @discardableResult
    public static func run(stamp: () -> Date?, record: (Date?) -> Void, reread: () async -> Void,
                           isolation: isolated (any Actor)? = #isolation) async -> Bool {
        let before = stamp()
        record(before)
        await reread()
        let after = stamp()
        guard after != before else { return false }
        record(after)
        await reread()
        return stamp() != after
    }
}
