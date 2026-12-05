import Foundation
import Observation

// The Warp-Gate view of the MCP servers page: what `swe mcp gateway …
// --json` says, and the rules that turn it into the view's regions.
// warp-gate's own logic is not ported here. swe runs the `warp-gate` on
// PATH and the app reads swe's documents; see
// docs/specs/G25-warp-gate-page.md and docs/json-contracts.md.

/// `swe mcp gateway status --json`, the part the view reads. It runs no
/// warp-gate, so it answers whether or not one is installed.
public struct WarpGateStatus: Decodable, Sendable, Equatable {
    public let enabled: Bool
    public let port: Int
    /// `per_server` or `single`.
    public let mode: String
    /// The one URL `single` mode writes.
    public let endpoint: String
    /// The `warp-gate` found on PATH, or nil: "not installed".
    public let binary: String?
    public let reachable: Bool
    public let error: String?

    private enum CodingKeys: String, CodingKey {
        case enabled, port, mode, endpoint, binary, reachable, error
    }

    public init(enabled: Bool, port: Int, mode: String = WarpGate.perServer, endpoint: String? = nil,
                binary: String?, reachable: Bool, error: String? = nil) {
        self.enabled = enabled
        self.port = port
        self.mode = mode
        self.endpoint = endpoint ?? WarpGate.endpoint(port: port)
        self.binary = binary
        self.reachable = reachable
        self.error = error
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let port = try c.decodeIfPresent(Int.self, forKey: .port) ?? WarpGate.defaultPort
        self.init(enabled: try c.decodeIfPresent(Bool.self, forKey: .enabled) ?? false,
                  port: port,
                  mode: try c.decodeIfPresent(String.self, forKey: .mode) ?? WarpGate.perServer,
                  endpoint: try c.decodeIfPresent(String.self, forKey: .endpoint),
                  binary: try c.decodeIfPresent(String.self, forKey: .binary),
                  reachable: try c.decodeIfPresent(Bool.self, forKey: .reachable) ?? false,
                  error: try c.decodeIfPresent(String.self, forKey: .error))
    }
}

/// `swe mcp gateway services --json`: warp-gate's own document plus swe's
/// `connected` rows.
public struct WarpGateServices: Decodable, Sendable, Equatable {
    public let endpoint: String
    public let mode: String
    public let reachable: Bool
    public let services: [WarpGateService]
    public let catalogue: [WarpGateCatalogueEntry]
    public let connected: [WarpGateConnection]

    private enum CodingKeys: String, CodingKey {
        case endpoint, mode, reachable, services, catalogue, connected
    }

    public init(endpoint: String = WarpGate.endpoint(port: WarpGate.defaultPort),
                mode: String = WarpGate.perServer, reachable: Bool = true,
                services: [WarpGateService] = [], catalogue: [WarpGateCatalogueEntry] = [],
                connected: [WarpGateConnection] = []) {
        self.endpoint = endpoint
        self.mode = mode
        self.reachable = reachable
        self.services = services
        self.catalogue = catalogue
        self.connected = connected
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        endpoint = try c.decodeIfPresent(String.self, forKey: .endpoint)
            ?? WarpGate.endpoint(port: WarpGate.defaultPort)
        mode = try c.decodeIfPresent(String.self, forKey: .mode) ?? WarpGate.perServer
        reachable = try c.decodeIfPresent(Bool.self, forKey: .reachable) ?? false
        // One row warp-gate writes in a shape this app does not know is
        // dropped; the rest of the page still shows.
        services = try c.decodeIfPresent([LossyRow<WarpGateService>].self, forKey: .services)?
            .compactMap(\.value) ?? []
        catalogue = try c.decodeIfPresent([LossyRow<WarpGateCatalogueEntry>].self, forKey: .catalogue)?
            .compactMap(\.value) ?? []
        connected = try c.decodeIfPresent([LossyRow<WarpGateConnection>].self, forKey: .connected)?
            .compactMap(\.value) ?? []
    }
}

/// One MCP server behind the gate, or one that could be.
public struct WarpGateService: Decodable, Sendable, Equatable, Identifiable {
    public struct Key: Decodable, Sendable, Equatable {
        public let name: String
        /// A value is stored. The value itself never leaves swe.
        public let saved: Bool

        public init(name: String, saved: Bool) {
            self.name = name
            self.saved = saved
        }
    }

    public let id: String
    public let title: String
    public let description: String
    public let category: String
    /// `builtin` or `custom`.
    public let source: String
    public let on: Bool
    public let gateable: Bool
    /// Why it cannot go behind the gate, when `gateable` is false.
    public let whyNot: String?
    /// `running`, `idle`, `error` or `off`.
    public let state: String
    public let error: String?
    /// nil until the service is indexed.
    public let tools: Int?
    public let toolsUnlisted: Int
    public let indexedAt: String?
    /// `on_demand` or `listed`.
    public let expose: String
    public let keys: [Key]
    public let calls: Int
    public let callErrors: Int
    public let lastCall: String?
    /// The pulled checkout a built-in service runs from, which
    /// `swe mcp gateway update` works on; nil for anything else.
    public let dir: String?

    private enum CodingKeys: String, CodingKey {
        case id, title, description, category, source, on, gateable, whyNot, state, error, tools
        case toolsUnlisted, indexedAt, expose, keys, calls, callErrors, lastCall, dir
    }

    public init(id: String, title: String? = nil, description: String = "", category: String = "other",
                source: String = "custom", on: Bool = true, gateable: Bool = true, whyNot: String? = nil,
                state: String = "idle", error: String? = nil, tools: Int? = nil, toolsUnlisted: Int = 0,
                indexedAt: String? = nil, expose: String = WarpGate.onDemand, keys: [Key] = [],
                calls: Int = 0, callErrors: Int = 0, lastCall: String? = nil, dir: String? = nil) {
        self.id = id
        self.title = title ?? id
        self.description = description
        self.category = category
        self.source = source
        self.on = on
        self.gateable = gateable
        self.whyNot = whyNot
        self.state = state
        self.error = error
        self.tools = tools
        self.toolsUnlisted = toolsUnlisted
        self.indexedAt = indexedAt
        self.expose = expose
        self.keys = keys
        self.calls = calls
        self.callErrors = callErrors
        self.lastCall = lastCall
        self.dir = dir
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let on = try c.decodeIfPresent(Bool.self, forKey: .on) ?? false
        self.init(id: try c.decode(String.self, forKey: .id),
                  title: try c.decodeIfPresent(String.self, forKey: .title),
                  description: try c.decodeIfPresent(String.self, forKey: .description) ?? "",
                  category: try c.decodeIfPresent(String.self, forKey: .category) ?? "other",
                  source: try c.decodeIfPresent(String.self, forKey: .source) ?? "custom",
                  on: on,
                  gateable: try c.decodeIfPresent(Bool.self, forKey: .gateable) ?? true,
                  whyNot: try c.decodeIfPresent(String.self, forKey: .whyNot),
                  state: try c.decodeIfPresent(String.self, forKey: .state) ?? (on ? "idle" : "off"),
                  error: try c.decodeIfPresent(String.self, forKey: .error),
                  tools: try c.decodeIfPresent(Int.self, forKey: .tools),
                  toolsUnlisted: try c.decodeIfPresent(Int.self, forKey: .toolsUnlisted) ?? 0,
                  indexedAt: try c.decodeIfPresent(String.self, forKey: .indexedAt),
                  expose: try c.decodeIfPresent(String.self, forKey: .expose) ?? WarpGate.onDemand,
                  keys: try c.decodeIfPresent([Key].self, forKey: .keys) ?? [],
                  calls: try c.decodeIfPresent(Int.self, forKey: .calls) ?? 0,
                  callErrors: try c.decodeIfPresent(Int.self, forKey: .callErrors) ?? 0,
                  lastCall: try c.decodeIfPresent(String.self, forKey: .lastCall),
                  dir: try c.decodeIfPresent(String.self, forKey: .dir))
    }

    /// The same service, kept out of the gate for `reason`.
    func stayingPerHarness(because reason: String) -> WarpGateService {
        WarpGateService(id: id, title: title, description: description, category: category, source: source,
                        on: on, gateable: false, whyNot: reason, state: state, error: error, tools: tools,
                        toolsUnlisted: toolsUnlisted, indexedAt: indexedAt, expose: expose, keys: keys,
                        calls: calls, callErrors: callErrors, lastCall: lastCall, dir: dir)
    }

    public var isBuiltIn: Bool { source == "builtin" }
    /// The key names with no value stored.
    public var missingKeys: [String] { keys.filter { !$0.saved }.map(\.name) }
}

/// A service warp-gate ships knowledge of that is not in the hub yet.
public struct WarpGateCatalogueEntry: Decodable, Sendable, Equatable, Identifiable {
    public let id: String
    public let title: String
    public let category: String
    /// `swe mcp gateway add` can pull and build it.
    public let addable: Bool
    public let whyNot: String?

    private enum CodingKeys: String, CodingKey { case id, title, category, addable, whyNot }

    public init(id: String, title: String? = nil, category: String = "other",
                addable: Bool = false, whyNot: String? = "manual") {
        self.id = id
        self.title = title ?? id
        self.category = category
        self.addable = addable
        self.whyNot = whyNot
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        self.init(id: try c.decode(String.self, forKey: .id),
                  title: try c.decodeIfPresent(String.self, forKey: .title),
                  category: try c.decodeIfPresent(String.self, forKey: .category) ?? "other",
                  addable: try c.decodeIfPresent(Bool.self, forKey: .addable) ?? false,
                  whyNot: try c.decodeIfPresent(String.self, forKey: .whyNot))
    }
}

/// One harness a hub sync writes to, and where it stands with the one
/// `warp-gate` entry.
public struct WarpGateConnection: Decodable, Sendable, Equatable, Identifiable {
    public let harness: String
    /// Its config holds the entry now.
    public let connected: Bool
    /// False for a config that takes local servers only.
    public let supported: Bool
    public let whyNot: String?
    /// On the off list under the name `warp-gate`: the switch, as asked.
    public let off: Bool

    public var id: String { harness }

    private enum CodingKeys: String, CodingKey { case harness, connected, supported, whyNot, off }

    public init(harness: String, connected: Bool = false, supported: Bool = true,
                whyNot: String? = nil, off: Bool = false) {
        self.harness = harness
        self.connected = connected
        self.supported = supported
        self.whyNot = whyNot
        self.off = off
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        self.init(harness: try c.decode(String.self, forKey: .harness),
                  connected: try c.decodeIfPresent(Bool.self, forKey: .connected) ?? false,
                  supported: try c.decodeIfPresent(Bool.self, forKey: .supported) ?? true,
                  whyNot: try c.decodeIfPresent(String.self, forKey: .whyNot),
                  off: try c.decodeIfPresent(Bool.self, forKey: .off) ?? false)
    }
}

/// `swe mcp gateway connect|disconnect … --json`. swe exits 1 with this
/// document when a harness failed, so it is read with `allowFailure`.
public struct WarpGateConnectResult: Decodable, Sendable, Equatable {
    public struct Failure: Decodable, Sendable, Equatable {
        public let harness: String
        public let error: String
    }

    public let action: String
    public let enabled: Bool
    public let mode: String
    public let harnesses: [WarpGateConnection]
    public let synced: [String]
    public let failed: [Failure]
    public let targets: [McpSyncReport.Target]

    /// What went wrong, one sentence per harness, or nil when nothing did.
    public var failure: String? {
        guard !failed.isEmpty else { return nil }
        return failed.map { "\(HarnessMark($0.harness).name): \($0.error)" }.joined(separator: " ")
    }

    /// The copies a disconnect left out because a key has no value, one
    /// sentence per harness, or nil when none was.
    public var leftOut: String? {
        let lines = targets.filter { !$0.missing.isEmpty }.map { target in
            let servers = target.missing.keys.sorted().map { server in
                "\(server) (no value for \(target.missing[server, default: []].joined(separator: ", ")))"
            }
            return "\(HarnessMark(target.name).name) has no copy of \(servers.joined(separator: ", ")) yet. "
                + "Set the key in the service's sheet, then sync."
        }
        return lines.isEmpty ? nil : lines.joined(separator: " ")
    }
}

/// `swe mcp gateway install|uninstall --json`: the settings afterwards.
public struct WarpGateSettingsResult: Decodable, Sendable, Equatable {
    public let enabled: Bool
    public let port: Int
    public let mode: String
    /// The sync that has to follow, or nil when no harness file is behind.
    public let sync: String?
}

/// `swe mcp gateway mode [MODE] --json`.
public struct WarpGateModeResult: Decodable, Sendable, Equatable {
    public let mode: String
    public let changed: Bool
    public let sync: String?
}

/// Names and small rules both the model and the view use.
public enum WarpGate {
    public static let perServer = "per_server"
    public static let single = "single"
    public static let onDemand = "on_demand"
    public static let listed = "listed"
    public static let defaultPort = 8478
    /// The entry name swe reserves in every harness config.
    public static let entryName = "warp-gate"
    /// What the "not installed" state shows: warp-gate is its own package.
    public static let installCommand = "pipx install git+https://github.com/starship-terminal/warp-gate"

    public static func endpoint(port: Int) -> String { "http://127.0.0.1:\(port)/mcp" }

    /// The bundled logo for a service id, or nil: the id itself, else the
    /// part after its prefix ("pd__notion" has Notion's).
    public static func logoID(for service: String) -> String? {
        let id = service.lowercased()
        var candidates = [id]
        if let range = id.range(of: "__", options: .backwards) {
            candidates.append(String(id[range.upperBound...]))
        }
        return candidates.first { !$0.isEmpty && HarnessIcons.icon(for: $0) != nil }
    }

    /// Why a server stays per harness, or a catalogue entry cannot be
    /// added, in the page's words. A reason warp-gate adds later reads as
    /// its own word rather than nothing.
    public static func reason(_ whyNot: String?) -> String {
        switch whyNot {
        case nil, "": ""
        case "stateful": "Keeps state per session"
        case "url": "Reached at a URL"
        case "oauth": "Needs a sign-in"
        case "sse": "Uses the older SSE transport"
        case "invalid": "Its hub entry cannot be served"
        case "manual": "Set up by hand"
        case "local servers only": "Local servers only"
        case let other?:
            other.prefix(1).uppercased() + other.dropFirst().replacing("_", with: " ")
        }
    }
}

/// The six type labels the hub already uses, as the view's tabs.
public enum WarpGateCategory: String, CaseIterable, Sendable, Identifiable {
    case dev, productivity, research, social, search, other

    public var id: String { rawValue }

    public var title: String {
        switch self {
        case .dev: "Dev"
        case .productivity: "Productivity"
        case .research: "Research"
        case .social: "Social"
        case .search: "Search"
        case .other: "Other"
        }
    }

    /// A label outside the six files under Other.
    public static func of(_ raw: String) -> WarpGateCategory {
        WarpGateCategory(rawValue: raw.lowercased()) ?? .other
    }
}

/// Which of the spec's states the view is in. The strip follows this;
/// the cards below follow the last service list read.
public enum WarpGatePhase: Equatable, Sendable {
    /// Nothing read yet.
    case loading
    /// swe could not say (too old for `gateway status`, or it failed).
    case failed(String)
    /// No `warp-gate` on PATH.
    case notInstalled
    /// Installed, the switch off.
    case off
    /// The switch is on and nothing answers on the port.
    case notAnswering(port: Int)
    case on

    public static func of(status: WarpGateStatus?, services: WarpGateServices?,
                          error: String?) -> WarpGatePhase {
        guard let status else {
            if let error { return .failed(error) }
            return .loading
        }
        if status.binary == nil { return .notInstalled }
        if !status.enabled { return .off }
        // Both documents probe the port; the newer read wins.
        if !(services?.reachable ?? status.reachable) { return .notAnswering(port: status.port) }
        return .on
    }

    /// The strip's switch is on.
    public var switchOn: Bool {
        switch self {
        case .notAnswering, .on: true
        default: false
        }
    }
}

/// A state arrow and its word. The arrow never stands alone.
public struct WarpGateStateMark: Equatable, Sendable {
    public let arrow: StateArrows.Kind
    public let word: String

    /// Running is green, an error red; idle (not started yet), off and a
    /// state this app does not know are grey.
    public static func of(_ state: String) -> WarpGateStateMark {
        switch state {
        case "running": WarpGateStateMark(arrow: .green, word: "Running")
        case "error": WarpGateStateMark(arrow: .red, word: "Error")
        case "idle": WarpGateStateMark(arrow: .grey, word: "Idle")
        case "off": WarpGateStateMark(arrow: .grey, word: "Off")
        default: WarpGateStateMark(arrow: .grey, word: WarpGate.reason(state))
        }
    }
}

/// A service card's second line: "24 tools · key saved",
/// "8 tools · no key needed" or "Needs MCP_NOTION_TOKEN". The key names
/// are apart so the view can set them in the code font.
public struct WarpGateCardLine: Equatable, Sendable {
    public let text: String
    /// Key names that follow `text`, each in the code font.
    public let keyNames: [String]

    public var plain: String {
        keyNames.isEmpty ? text : text + " " + keyNames.joined(separator: ", ")
    }

    public static func of(_ service: WarpGateService) -> WarpGateCardLine {
        let missing = service.missingKeys
        if !missing.isEmpty { return WarpGateCardLine(text: "Needs", keyNames: missing) }
        let tools: String = switch service.tools {
        case nil: "Tools not listed yet"
        case 1?: "1 tool"
        case let count?: "\(count) tools"
        }
        let keys: String = switch service.keys.count {
        case 0: "no key needed"
        case 1: "key saved"
        default: "keys saved"
        }
        return WarpGateCardLine(text: "\(tools) · \(keys)", keyNames: [])
    }
}

/// The view's regions for one filter: services that are on, what can be
/// added or turned on, and the servers that stay per harness.
public struct WarpGateBoard: Equatable, Sendable {
    /// Services that are on, by title.
    public let on: [WarpGateService]
    /// Hub services that are off and could go behind the gate.
    public let available: [WarpGateService]
    /// Catalogue entries not in the hub yet.
    public let catalogue: [WarpGateCatalogueEntry]
    /// Servers that stay per harness, each with a reason.
    public let perHarness: [WarpGateService]
    /// Everything listed with no filter: the footer's M.
    public let total: Int

    /// What the filter leaves: the footer's N.
    public var shown: Int { on.count + available.count + catalogue.count + perHarness.count }
    public var isEmpty: Bool { shown == 0 }
    /// The Catalogue section's card count.
    public var catalogueCount: Int { available.count + catalogue.count }

    /// - Parameter reachedAtURL: ids of hub servers reached at a URL.
    ///   warp-gate can serve one, but `swe mcp gateway share` and the
    ///   sync cannot write one yet, so while it is off it stays per
    ///   harness with that reason, whatever warp-gate says about it.
    public static func make(_ services: WarpGateServices, category: WarpGateCategory? = nil,
                            query: String = "", reachedAtURL: Set<String> = []) -> WarpGateBoard {
        let words = query.lowercased().split(whereSeparator: \.isWhitespace).map(String.init)
        func matches(_ fields: [String], _ raw: String) -> Bool {
            if let category, WarpGateCategory.of(raw) != category { return false }
            let text = (fields + [WarpGateCategory.of(raw).title]).joined(separator: " ").lowercased()
            return words.allSatisfy(text.contains)
        }
        func byTitle<T>(_ rows: [T], _ title: KeyPath<T, String>, _ id: KeyPath<T, String>) -> [T] {
            rows.sorted {
                let (a, b) = ($0[keyPath: title].lowercased(), $1[keyPath: title].lowercased())
                return a == b ? $0[keyPath: id] < $1[keyPath: id] : a < b
            }
        }
        let shown = services.services.filter { matches([$0.title, $0.id, $0.description], $0.category) }
        // A service already on is listed as on whatever warp-gate now
        // says about gating it: it is running through the gate.
        let on = shown.filter(\.on)
        let off = shown.filter { !$0.on }.map {
            reachedAtURL.contains($0.id) ? $0.stayingPerHarness(because: "url") : $0
        }
        let catalogue = services.catalogue.filter { matches([$0.title, $0.id], $0.category) }
        return WarpGateBoard(on: byTitle(on, \.title, \.id),
                             available: byTitle(off.filter(\.gateable), \.title, \.id),
                             catalogue: byTitle(catalogue, \.title, \.id),
                             perHarness: byTitle(off.filter { !$0.gateable }, \.title, \.id),
                             total: services.services.count + services.catalogue.count)
    }
}

/// One row of the Connect harnesses sheet.
public enum WarpGateConnectRow: Equatable, Sendable {
    /// The harness holds the entry. Offers Disconnect.
    case connected
    /// It can hold the entry and does not. Offers Connect.
    case canConnect
    /// No single entry is in use yet: it would get one.
    case wouldConnect
    /// No single entry is in use yet, and this harness is switched off.
    case wouldNotConnect
    /// It cannot hold the entry: the reason, in the page's words.
    case unsupported(String)

    /// `single` is whether the gateway is on in `single` mode: only then
    /// does a harness file hold the entry and can a row connect.
    public static func of(_ row: WarpGateConnection, single: Bool) -> WarpGateConnectRow {
        if !row.supported { return .unsupported(WarpGate.reason(row.whyNot ?? "local servers only")) }
        guard single else { return row.off ? .wouldNotConnect : .wouldConnect }
        return row.connected ? .connected : .canConnect
    }
}

extension WarpGateServices {
    /// The gateway writes one entry per harness.
    public func isSingle(enabled: Bool) -> Bool { enabled && mode == WarpGate.single }

    /// "2 connected", or what stands in for it before single mode.
    public func connectedSummary(enabled: Bool) -> String {
        guard isSingle(enabled: enabled) else {
            let would = connected.count { $0.supported && !$0.off }
            return would == 0 ? "None would connect" : "\(would) would connect"
        }
        let count = connected.count(where: \.connected)
        return count == 0 ? "None connected" : "\(count) connected"
    }
}

/// A change the view asks to preview and then make.
public enum WarpGateChange: Equatable, Sendable, Identifiable {
    /// The strip's switch: `swe mcp gateway install` / `uninstall`.
    case turnOn, turnOff
    /// "Use one entry per harness": `swe mcp gateway mode single`.
    case useSingleEntry
    /// The sync an earlier change still owes: the hub was changed and
    /// the run that brings the harness files in line did not finish.
    case finishSync

    public var id: String {
        switch self {
        case .turnOn: "on"
        case .turnOff: "off"
        case .useSingleEntry: "single"
        case .finishSync: "finish"
        }
    }

    /// The `--assume-*` flag a dry run takes to plan as if the change
    /// were made (G32); nil when the hub already holds it.
    public var assumption: String? {
        switch self {
        case .turnOn: "--assume-gateway=on"
        case .turnOff: "--assume-gateway=off"
        case .useSingleEntry: "--assume-mode=single"
        case .finishSync: nil
        }
    }

    public var title: String {
        switch self {
        case .turnOn: "Turn Warp-Gate on?"
        case .turnOff: "Turn Warp-Gate off?"
        case .useSingleEntry: "Use one entry per harness?"
        case .finishSync: "Finish the sync?"
        }
    }

    public var confirm: String {
        switch self {
        case .turnOn: "Turn on and sync"
        case .turnOff: "Turn off and sync"
        case .useSingleEntry: "Switch and sync"
        case .finishSync: "Sync"
        }
    }

    /// Whether a sync follows the change, and so whether there is a
    /// preview to show. With the gateway off the mode is only a setting:
    /// sync writes the same as before until the gateway is turned on.
    /// With a sync still owed from an earlier change, any change runs it,
    /// so any change needs its preview.
    public func needsPreview(gatewayEnabled: Bool, syncOwed: Bool = false) -> Bool {
        if syncOwed { return true }
        switch self {
        case .turnOn, .turnOff, .finishSync: return true
        case .useSingleEntry: return gatewayEnabled
        }
    }

    public var explanation: String {
        switch self {
        case .turnOn:
            "warp-gate starts under launchd and serves every shared server once. Then the sync below points each harness at it."
        case .turnOff:
            "warp-gate stops. The sync below puts each shared server back as its own entry in every harness that had it."
        case .useSingleEntry:
            "Each harness gets one entry named warp-gate and reaches every service through it. The sync below removes the entry per shared server."
        case .finishSync:
            "The gateway's settings were changed, but the sync after them did not finish, so some harness files still hold the old entries. The sync below brings them in line."
        }
    }
}

/// What a sync would do, or did, to one harness file, as a sentence.
public struct WarpGateSyncLine: Equatable, Sendable, Identifiable {
    public let harness: String
    public let text: String
    /// False when the file stays as it is.
    public let changes: Bool

    public var id: String { harness }

    public static func lines(_ report: McpSyncReport) -> [WarpGateSyncLine] {
        report.targets.map { of($0, dryRun: report.dryRun) }
    }

    static func of(_ target: McpSyncReport.Target, dryRun: Bool) -> WarpGateSyncLine {
        func list(_ names: [String]) -> String {
            let shown = names.prefix(4).joined(separator: ", ")
            return names.count > 4 ? "\(shown) and \(names.count - 4) more" : shown
        }
        func verb(_ future: String, _ past: String) -> String { dryRun ? future : past }
        var parts: [String] = []
        var notes: [String] = []
        switch target.gatewayEntry {
        case "added": parts.append(verb("adds", "added") + " the warp-gate entry")
        case "updated": parts.append(verb("moves", "moved") + " the warp-gate entry to the new port")
        case "removed": parts.append(verb("removes", "removed") + " the warp-gate entry")
        case "conflict": notes.append("keeps its own server named warp-gate")
        case "unsupported": notes.append("takes local servers only")
        case "off": notes.append("is disconnected")
        default: break
        }
        if !target.gatewayRemoved.isEmpty {
            let count = target.gatewayRemoved.count
            parts.append(verb("removes", "removed") + " \(count) \(count == 1 ? "entry" : "entries") "
                         + "it now reaches through the gate (\(list(target.gatewayRemoved)))")
        }
        if !target.added.isEmpty { parts.append(verb("adds", "added") + " \(list(target.added))") }
        if !target.updated.isEmpty { parts.append(verb("rewrites", "rewrote") + " \(list(target.updated))") }
        if !target.pruned.isEmpty { parts.append(verb("deletes", "deleted") + " \(list(target.pruned))") }
        if !target.skipped.isEmpty {
            notes.append(verb("keeps", "kept") + " its own \(list(target.skipped))")
        }
        let all = parts + notes
        let sentence = all.isEmpty ? "no change" : all.joined(separator: "; ")
        return WarpGateSyncLine(harness: target.name,
                                text: sentence.prefix(1).uppercased() + sentence.dropFirst(),
                                changes: !parts.isEmpty)
    }
}

extension SweClient {
    public func gatewayStatus() async throws -> WarpGateStatus {
        try await call(["mcp", "gateway", "status", "--json"])
    }

    /// Exits 1 with a message and no document when warp-gate is missing,
    /// too old or failing; that surfaces as a thrown `commandFailed`.
    public func gatewayServices() async throws -> WarpGateServices {
        try await call(["mcp", "gateway", "services", "--json"])
    }

    /// `swe mcp gateway connect|disconnect`: turns the one entry on or off
    /// for `harnesses` and syncs them. The document comes back even when a
    /// harness failed; read `failed`.
    public func gatewayConnect(_ on: Bool, harnesses: [String]) async throws -> WarpGateConnectResult {
        try await call(["mcp", "gateway", on ? "connect" : "disconnect"] + harnesses + ["--json"],
                       allowFailure: true)
    }

    /// `swe mcp gateway install` or `uninstall`: the strip's switch. It
    /// changes no harness file; `sync` in the reply says what has to follow.
    public func gatewayInstall(_ on: Bool) async throws -> WarpGateSettingsResult {
        // Longer than the 180 s swe itself gives warp-gate, so swe is
        // never stopped halfway through an install.
        try await call(["mcp", "gateway", on ? "install" : "uninstall", "--json"],
                       timeout: .seconds(240))
    }

    public func gatewayMode(_ mode: String) async throws -> WarpGateModeResult {
        try await call(["mcp", "gateway", "mode", mode, "--json"])
    }

    /// The hub sync that follows a gateway change, across every harness.
    /// As a dry run, `assuming` plans it as if a change not made yet were
    /// in the hub (`--assume-*`); nothing is written then. Both runs skip
    /// adoption: pulling a harness's own servers into the hub is not part
    /// of what the preview shows, so it is not part of what confirm does.
    public func gatewaySync(dryRun: Bool, assuming: [String] = []) async throws -> McpSyncReport {
        var args = ["mcp", "sync", McpServer.hubSource, "--all", "--force", "--no-adopt"]
        if dryRun { args += ["--dry-run"] + assuming }
        return try await call(args + ["--no-interactive", "--json"], timeout: .seconds(120))
    }
}

/// The Warp-Gate view's model: the gateway's status, the last service list
/// read, and the changes the view makes through swe.
@MainActor
@Observable
public final class WarpGateModel {
    public private(set) var status: WarpGateStatus?
    /// The last list read. It stays up through a failed read, so cards
    /// keep their last known data while the gateway is not answering.
    public private(set) var services: WarpGateServices?
    public private(set) var loading = false
    /// Why the status could not be read.
    public private(set) var statusError: String?
    /// Why the service list could not be read (warp-gate too old, or it
    /// failed). The status still shows.
    public private(set) var servicesError: String?
    private var generation = 0

    public init() {}

    /// A model already holding a read, for previews and layout tests.
    public init(status: WarpGateStatus?, services: WarpGateServices?, loading: Bool = false,
                statusError: String? = nil, servicesError: String? = nil) {
        self.status = status
        self.services = services
        self.loading = loading
        self.statusError = statusError
        self.servicesError = servicesError
    }

    /// A change is being made and synced: the strip's switch waits.
    public private(set) var applying = false
    /// The harness a connect or disconnect is running for.
    public private(set) var connecting: String?
    /// A change was made and its sync did not finish: harness files may
    /// still hold the old entries. The next change runs the sync even
    /// when swe names none, and the strip offers to finish it.
    public private(set) var syncOwed = false
    private var lastLoaded: Date?

    /// One write at a time. The guard lives here, not in a sheet, so it
    /// holds after a sheet is closed and opened again: these commands
    /// rewrite the same harness files and the same hub settings.
    public var isWriting: Bool { applying || connecting != nil }

    private func beginWrite() throws {
        if isWriting { throw WarpGateFailure(message: "Another change is still running. Try again when it is done.") }
    }

    /// The last list read tells whether the port answers only while it is
    /// the newer read: once a read of it failed, the status alone does.
    public var phase: WarpGatePhase {
        .of(status: status, services: servicesError == nil ? services : nil, error: statusError)
    }

    /// Reads again unless the last read is under `maxAge` old and went
    /// through, so coming back to the page does not start warp-gate again.
    public func loadIfStale(swe: SweClient, maxAge: TimeInterval = 60, now: Date = Date()) async {
        if let lastLoaded, status != nil, statusError == nil, servicesError == nil,
           now.timeIntervalSince(lastLoaded) < maxAge { return }
        await load(swe: swe)
    }

    /// `per_server` or `single`: from the service list while it is the
    /// newer read, else from the status.
    public var mode: String {
        (servicesError == nil ? services?.mode : nil) ?? status?.mode ?? WarpGate.perServer
    }

    /// The gateway is on in `single` mode: harness files hold one entry.
    public var isSingle: Bool {
        (status?.enabled ?? false) && mode == WarpGate.single
    }

    /// Reads the status, then the services unless warp-gate is missing.
    /// A newer call wins over one still in flight.
    public func load(swe: SweClient) async {
        generation += 1
        let mine = generation
        loading = true
        defer { if mine == generation { loading = false } }
        do {
            let read = try await swe.gatewayStatus()
            guard mine == generation else { return }
            status = read
            statusError = nil
        } catch is CancellationError {
            return
        } catch {
            guard mine == generation else { return }
            status = nil
            statusError = error.localizedDescription
            return
        }
        guard status?.binary != nil else {
            // Nothing to ask: the list would only say warp-gate is missing.
            services = nil
            servicesError = nil
            lastLoaded = Date()
            return
        }
        do {
            let read = try await swe.gatewayServices()
            guard mine == generation else { return }
            services = read
            servicesError = nil
            lastLoaded = Date()
        } catch is CancellationError {
            return
        } catch {
            guard mine == generation else { return }
            servicesError = error.localizedDescription
        }
    }

    /// What the sync after `change` would do to each harness file, before
    /// anything is changed.
    public func preview(_ change: WarpGateChange, swe: SweClient) async throws -> McpSyncReport {
        try await swe.gatewaySync(dryRun: true, assuming: [change.assumption].compactMap { $0 })
    }

    /// Makes `change`, runs the sync that has to follow, and reads the
    /// state again. Returns that sync's report, or nil when none was due.
    ///
    /// - Parameter approved: the preview the user confirmed. Every change
    ///   that syncs needs one, and it is read again first: when the files
    ///   changed since, nothing is changed and `WarpGatePlanChanged`
    ///   carries the new preview to confirm instead.
    @discardableResult
    public func apply(_ change: WarpGateChange, approved: McpSyncReport?,
                      swe: SweClient) async throws -> McpSyncReport? {
        try beginWrite()
        applying = true
        defer { applying = false }
        let enabled = status?.enabled ?? false
        if change.needsPreview(gatewayEnabled: enabled, syncOwed: syncOwed) {
            guard let approved else {
                throw WarpGateFailure(message: "This change rewrites harness files: read its preview first.")
            }
            let now = try await preview(change, swe: swe)
            guard now.targets == approved.targets else { throw WarpGatePlanChanged(report: now) }
        }
        do {
            let named: String?
            switch change {
            case .turnOn: named = try await swe.gatewayInstall(true).sync
            case .turnOff: named = try await swe.gatewayInstall(false).sync
            case .useSingleEntry: named = try await swe.gatewayMode(WarpGate.single).sync
            case .finishSync: named = nil
            }
            // A sync swe names now, or one an earlier change still owes:
            // a second "Turn off" finds the gateway already off and is
            // told no sync is due, while the files still point at it.
            var report: McpSyncReport?
            if named != nil || syncOwed {
                syncOwed = true
                // The full sync, never a narrowed one: only a run that
                // settles every shared server may take the entry out of
                // a harness.
                report = try await swe.gatewaySync(dryRun: false)
                syncOwed = false
            }
            await load(swe: swe)
            return report
        } catch {
            // A command that failed may still have changed something (an
            // install that timed out, a sync that stopped): show what the
            // hub says now.
            await load(swe: swe)
            throw error
        }
    }

    /// Connects or disconnects one harness, which syncs it, and reads the
    /// state again. Throws what failed, in the page's words; returns what a
    /// disconnect left out for a key with no value, or nil.
    @discardableResult
    public func connect(_ harness: String, on: Bool, swe: SweClient) async throws -> String? {
        try beginWrite()
        connecting = harness
        defer { connecting = nil }
        do {
            let result = try await swe.gatewayConnect(on, harnesses: [harness])
            await load(swe: swe)
            if let failure = result.failure {
                throw WarpGateFailure(message: [failure, result.leftOut].compactMap { $0 }.joined(separator: " "))
            }
            return result.leftOut
        } catch let failure as WarpGateFailure {
            throw failure
        } catch {
            await load(swe: swe)
            throw error
        }
    }
}

/// The files changed between the preview the user confirmed and the
/// moment the change was to be made. Nothing was changed; `report` is the
/// preview as it reads now.
public struct WarpGatePlanChanged: LocalizedError, Equatable, Sendable {
    public let report: McpSyncReport
    public var errorDescription: String? {
        "The harness files changed since this preview, so nothing was changed. Read the new preview, then confirm again."
    }
}

/// A failure the view shows as it is.
public struct WarpGateFailure: LocalizedError, Equatable, Sendable {
    public let message: String
    public var errorDescription: String? { message }

    public init(message: String) { self.message = message }
}
