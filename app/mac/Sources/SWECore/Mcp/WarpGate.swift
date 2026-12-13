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
    /// The logo id warp-gate's catalogue names for a built-in service
    /// ("reddit"); nil for a custom one. `WarpGate.logoID` reads it.
    public let icon: String?
    /// `allow`, `ask` or `off` for its read-only tools, and for the rest;
    /// nil from a warp-gate before G19 (`WarpGateToolKind.fallback`).
    public let reads: String?
    public let writes: String?
    /// Whether warp-gate holds a sign-in for it; nil for a service whose
    /// sign-in warp-gate does not run (G17).
    public let signedIn: Bool?
    /// Epoch seconds of the first sign-in, from a warp-gate that says.
    public let signedInAt: Int?
    /// `hosted`, `built` or `manual`, and `none`, `key` or `oauth`: the
    /// catalogue's words, from a warp-gate that puts them on hub rows.
    public let kind: String?
    public let auth: String?
    public let developer: String?
    public let homepage: String?
    /// The host of the URL the hub entry is reached at, which swe adds;
    /// nil for a command.
    public let host: String?
    /// `once` or `per_session`: how many copies warp-gate runs (its G23).
    /// swe passes the field through; nil from a warp-gate before G23, which
    /// the page reads as no tag.
    public let runs: String?

    private enum CodingKeys: String, CodingKey {
        case id, title, description, category, source, on, gateable, whyNot, state, error, tools
        case toolsUnlisted, indexedAt, expose, keys, calls, callErrors, lastCall, dir, icon
        case reads, writes, signedIn, signedInAt, kind, auth, developer, homepage, host, runs
    }

    public init(id: String, title: String? = nil, description: String = "", category: String = "other",
                source: String = "custom", on: Bool = true, gateable: Bool = true, whyNot: String? = nil,
                state: String = "idle", error: String? = nil, tools: Int? = nil, toolsUnlisted: Int = 0,
                indexedAt: String? = nil, expose: String = WarpGate.onDemand, keys: [Key] = [],
                calls: Int = 0, callErrors: Int = 0, lastCall: String? = nil, dir: String? = nil,
                icon: String? = nil, reads: String? = nil, writes: String? = nil, signedIn: Bool? = nil,
                signedInAt: Int? = nil, kind: String? = nil, auth: String? = nil, developer: String? = nil,
                homepage: String? = nil, host: String? = nil, runs: String? = nil) {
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
        self.icon = icon
        self.reads = reads
        self.writes = writes
        self.signedIn = signedIn
        self.signedInAt = signedInAt
        self.kind = kind
        self.auth = auth
        self.developer = developer
        self.homepage = homepage
        self.host = host
        self.runs = runs
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let on = try c.decodeIfPresent(Bool.self, forKey: .on) ?? false
        // Fields added after G28 read as absent when a warp-gate sends a
        // shape this app does not expect: the row still shows.
        func optional<T: Decodable>(_ type: T.Type, _ key: CodingKeys) -> T? {
            (try? c.decodeIfPresent(type, forKey: key)) ?? nil
        }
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
                  dir: try c.decodeIfPresent(String.self, forKey: .dir),
                  icon: try? c.decodeIfPresent(String.self, forKey: .icon),
                  reads: optional(String.self, .reads), writes: optional(String.self, .writes),
                  signedIn: optional(Bool.self, .signedIn), signedInAt: optional(Int.self, .signedInAt),
                  kind: optional(String.self, .kind), auth: optional(String.self, .auth),
                  developer: optional(String.self, .developer), homepage: optional(String.self, .homepage),
                  host: optional(String.self, .host), runs: optional(String.self, .runs))
    }

    /// warp-gate starts one copy of it for each session that calls it.
    public var runsPerSession: Bool { runs == "per_session" }

    public var isBuiltIn: Bool { source == "builtin" }
    /// The key names with no value stored.
    public var missingKeys: [String] { keys.filter { !$0.saved }.map(\.name) }
    /// Marked for warp-gate's sign-in and not signed in: the card offers
    /// Sign in.
    public var needsSignIn: Bool { signedIn == false }

    /// Its `reads` or `writes`, with warp-gate's default for a word it
    /// does not send.
    public func permission(_ kind: WarpGateToolKind) -> WarpGatePermission {
        WarpGatePermission.of(kind == .reads ? reads : writes, default: kind.fallback)
    }
}

/// A service warp-gate ships knowledge of that is not in the hub yet.
public struct WarpGateCatalogueEntry: Decodable, Sendable, Equatable, Identifiable {
    public let id: String
    public let title: String
    public let category: String
    /// `swe mcp gateway add` can pull and build it.
    public let addable: Bool
    public let whyNot: String?
    /// The logo id warp-gate names for it ("producthunt"), or nil.
    public let icon: String?
    /// `hosted` (reached at the vendor's URL), `built` or `manual`.
    public let kind: String?
    /// A hosted entry's sign-in: `none`, `key` or `oauth`; nil otherwise.
    public let auth: String?
    public let developer: String?
    public let homepage: String?

    private enum CodingKeys: String, CodingKey {
        case id, title, category, addable, whyNot, icon, kind, auth, developer, homepage
    }

    public init(id: String, title: String? = nil, category: String = "other",
                addable: Bool = false, whyNot: String? = "manual", icon: String? = nil,
                kind: String? = nil, auth: String? = nil, developer: String? = nil, homepage: String? = nil) {
        self.id = id
        self.title = title ?? id
        self.category = category
        self.addable = addable
        self.whyNot = whyNot
        self.icon = icon
        self.kind = kind
        self.auth = auth
        self.developer = developer
        self.homepage = homepage
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        func optional(_ key: CodingKeys) -> String? { (try? c.decodeIfPresent(String.self, forKey: key)) ?? nil }
        self.init(id: try c.decode(String.self, forKey: .id),
                  title: try c.decodeIfPresent(String.self, forKey: .title),
                  category: try c.decodeIfPresent(String.self, forKey: .category) ?? "other",
                  addable: try c.decodeIfPresent(Bool.self, forKey: .addable) ?? false,
                  whyNot: try c.decodeIfPresent(String.self, forKey: .whyNot),
                  icon: optional(.icon), kind: optional(.kind), auth: optional(.auth),
                  developer: optional(.developer), homepage: optional(.homepage))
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

/// `swe mcp gateway tools ID --json`.
public struct WarpGateTools: Decodable, Sendable, Equatable {
    public struct Tool: Decodable, Sendable, Equatable, Identifiable {
        public let name: String
        public let description: String
        /// The tool says it only reads, or the catalogue lists it so.
        public let readOnly: Bool

        public var id: String { name }

        private enum CodingKeys: String, CodingKey { case name, description, readOnly }

        public init(name: String, description: String = "", readOnly: Bool = false) {
            self.name = name
            self.description = description
            self.readOnly = readOnly
        }

        public init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            self.init(name: try c.decode(String.self, forKey: .name),
                      description: try c.decodeIfPresent(String.self, forKey: .description) ?? "",
                      readOnly: try c.decodeIfPresent(Bool.self, forKey: .readOnly) ?? false)
        }
    }

    public let service: String
    public let indexedAt: String?
    /// nil until the service is indexed.
    public let tools: [Tool]?
    /// The hub entry changed after the list was made.
    public let stale: Bool
    /// Why there is no list, or why a refresh failed.
    public let error: String?

    private enum CodingKeys: String, CodingKey { case service, indexedAt, tools, stale, error }

    public init(service: String, indexedAt: String? = nil, tools: [Tool]?, stale: Bool = false,
                error: String? = nil) {
        self.service = service
        self.indexedAt = indexedAt
        self.tools = tools
        self.stale = stale
        self.error = error
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        self.init(service: try c.decode(String.self, forKey: .service),
                  indexedAt: try c.decodeIfPresent(String.self, forKey: .indexedAt),
                  tools: try c.decodeIfPresent([Tool].self, forKey: .tools),
                  stale: try c.decodeIfPresent(Bool.self, forKey: .stale) ?? false,
                  error: try c.decodeIfPresent(String.self, forKey: .error))
    }

    /// The tools whose name or description holds every word of `query`.
    public func matching(_ query: String) -> [Tool] {
        let words = query.lowercased().split(whereSeparator: \.isWhitespace).map(String.init)
        guard let tools else { return [] }
        return tools.filter { tool in
            let text = (tool.name + " " + tool.description).lowercased()
            return words.allSatisfy(text.contains)
        }
    }
}

/// `swe mcp gateway set ID --expose=… --json`.
public struct WarpGateSetResult: Decodable, Sendable, Equatable {
    public let service: String
    public let expose: String
    /// The settings this call changed (`expose`, `reads`, `writes`).
    public let changed: [String]
    /// The gateway-only sync that rewrites the harness allow rules (G36),
    /// when the gateway is on and a setting they follow changed; nil
    /// otherwise.
    public let sync: String?

    private enum CodingKeys: String, CodingKey { case service, expose, changed, sync }

    public init(service: String, expose: String, changed: [String] = [], sync: String? = nil) {
        self.service = service
        self.expose = expose
        self.changed = changed
        self.sync = sync
    }

    /// An swe from before `changed` and `sync` reads as one that names
    /// no sync.
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        self.init(service: try c.decode(String.self, forKey: .service),
                  expose: try c.decode(String.self, forKey: .expose),
                  changed: (try? c.decodeIfPresent([String].self, forKey: .changed)) ?? [],
                  sync: (try? c.decodeIfPresent(String.self, forKey: .sync)) ?? nil)
    }
}

/// `swe mcp gateway share|unshare NAME --json`.
public struct WarpGateShareResult: Decodable, Sendable, Equatable {
    public let action: String
    /// The servers whose flag this call flipped.
    public let changed: [String]
    /// The sync that brings harness files in line, while the gateway is on.
    public let sync: String?
}

/// `swe mcp gateway add ID --json`: warp-gate's result plus the sync.
public struct WarpGateAddResult: Decodable, Sendable, Equatable {
    public let id: String
    public let on: Bool
    public let keys: [WarpGateService.Key]
    public let dir: String?
    public let sync: String?

    private enum CodingKeys: String, CodingKey { case id, on, keys, dir, sync }

    /// Only `id` is required: the view acts on `sync`, so a warp-gate whose
    /// row differs in its other fields still reads as a success.
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        on = (try? c.decodeIfPresent(Bool.self, forKey: .on)) ?? true
        keys = (try? c.decodeIfPresent([WarpGateService.Key].self, forKey: .keys)) ?? []
        dir = try? c.decodeIfPresent(String.self, forKey: .dir)
        sync = try? c.decodeIfPresent(String.self, forKey: .sync)
    }

    /// The key names that still need a value.
    public var missingKeys: [String] { keys.filter { !$0.saved }.map(\.name) }
}

/// `swe mcp gateway update ID --json`.
public struct WarpGateUpdateResult: Decodable, Sendable, Equatable {
    public let id: String
    public let commit: String?
    public let previous: String?
    public let changed: Bool
    public let restarted: Bool
    public let tools: Int?
    public let error: String?

    /// "Updated to 0a1b2c3d4e5f and restarted, 3 tools." in the sheet's words.
    public var sentence: String {
        var parts = [changed ? "Updated\(commit.map { " to \($0)" } ?? "")" : "Already up to date"]
        if restarted { parts.append("restarted") }
        var sentence = parts.joined(separator: " and ")
        if let tools { sentence += ", \(tools) \(tools == 1 ? "tool" : "tools")" }
        if let error, !error.isEmpty { sentence += ". Its tools could not be listed: \(error)" }
        return sentence + "."
    }
}

/// The Add custom service sheet's fields, and what is wrong with them.
public struct WarpGateCustomService: Equatable, Sendable {
    public var name = ""
    public var commandLine = ""
    /// Key names, separated by commas or spaces.
    public var keys = ""
    /// "Keeps state per session, so don't share it". Unticked by default,
    /// so the untouched form shares the service. Ticked by default, meaning
    /// behind the gate with one instance per session, waits for
    /// `swe mcp gateway share` to pass warp-gate's `runs` value.
    public var stateful = false

    public init(name: String = "", commandLine: String = "", keys: String = "", stateful: Bool = false) {
        self.name = name
        self.commandLine = commandLine
        self.keys = keys
        self.stateful = stateful
    }

    public struct Problems: Equatable, Sendable {
        public var name: String?
        public var command: String?
        public var keys: String?

        public var isEmpty: Bool { name == nil && command == nil && keys == nil }
    }

    public var trimmedName: String { name.trimmingCharacters(in: .whitespaces) }

    /// The key names as typed, in order, each once.
    public var keyNames: [String] {
        var seen = Set<String>()
        return keys.split { $0 == "," || $0.isWhitespace }.map(String.init).filter { seen.insert($0).inserted }
    }

    /// The command as words, or nil for an unclosed quote.
    public var words: [String]? { mcpCommandWords(commandLine) }

    /// What stops the Add button, field by field. `existing` is every
    /// name the hub or a harness already uses. The rules are swe's own
    /// (`swe mcp add` checks them again): a name of letters, digits and
    /// `_ . @ -` that starts with a letter or digit and is not the
    /// gateway's; a command; key names shaped like a variable.
    public func problems(existing: Set<String>) -> Problems {
        var problems = Problems()
        let name = trimmedName
        if name.isEmpty {
            problems.name = "Give it a name."
        } else if name == WarpGate.entryName {
            problems.name = "warp-gate is the name of the gateway's own entry."
        } else if name.wholeMatch(of: /[A-Za-z0-9][A-Za-z0-9_.@-]*/) == nil {
            problems.name = "Use letters, digits and _ . @ - with no spaces, starting with a letter or digit."
        } else if existing.contains(name) {
            problems.name = "A server named \(name) already exists."
        }
        if let words {
            if words.first?.isEmpty ?? true { problems.command = "Give the command that starts it." }
        } else {
            problems.command = "Unclosed quote."
        }
        let bad = keyNames.filter { $0.wholeMatch(of: /[A-Za-z_][A-Za-z0-9_]*/) == nil }
        if !bad.isEmpty {
            problems.keys = "Not a key name: \(bad.joined(separator: ", ")). Use letters, digits and underscores."
        }
        return problems
    }

    /// What `swe mcp add` is given: the command, and one `${NAME}`
    /// reference per key, so no value passes through the app.
    public var spec: McpServerSpec? {
        guard let words, let command = words.first, !command.isEmpty, !trimmedName.isEmpty else { return nil }
        return McpServerSpec(name: trimmedName, kind: .command(
            command: command, args: Array(words.dropFirst()),
            env: keyNames.map { ($0, "${\($0)}") }))
    }
}

extension WarpGateService {
    /// "24 tools", with what is kept out of the one endpoint's listing.
    public var toolsFact: String {
        guard let tools else { return "Not listed yet" }
        let count = "\(tools) \(tools == 1 ? "tool" : "tools")"
        return toolsUnlisted > 0 ? "\(count) · \(toolsUnlisted) not listed by name" : count
    }

    /// "312 calls · 2 errors".
    public var callsFact: String {
        guard calls > 0 else { return "None yet" }
        let count = "\(calls) \(calls == 1 ? "call" : "calls")"
        return callErrors > 0 ? "\(count) · \(callErrors) \(callErrors == 1 ? "error" : "errors")" : count
    }

    /// The folder name of the pulled checkout: the service's repository.
    public var repo: String? {
        dir.map { URL(fileURLWithPath: $0).lastPathComponent }.flatMap { $0.isEmpty ? nil : $0 }
    }

    /// One line for each way agents can see the service.
    public func exposeNote(_ expose: String) -> String {
        if expose == WarpGate.listed {
            guard let tools else { return "Its tools appear by name in every session." }
            return "Its \(tools) \(tools == 1 ? "tool appears" : "tools appear") by name in every session."
        }
        return "Agents find its tools through search when they need them."
    }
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

    /// A time as swe and warp-gate write it: with a zone, with fractional
    /// seconds, or the zone-naive local "2026-12-05T17:41:09".
    public static func date(_ iso: String?) -> Date? {
        guard let iso, !iso.isEmpty else { return nil }
        if let date = ISO8601DateFormatter().date(from: iso) { return date }
        let fractional = ISO8601DateFormatter()
        fractional.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if let date = fractional.date(from: iso) { return date }
        let local = DateFormatter()
        local.dateFormat = "yyyy-MM-dd'T'HH:mm:ss"
        local.locale = Locale(identifier: "en_US_POSIX")
        return local.date(from: String(iso.prefix(19)))
    }

    /// "3 hr. ago" for a time, or nil when it will not parse.
    public static func ago(_ iso: String?, now: Date = Date()) -> String? {
        guard let date = date(iso) else { return nil }
        let formatter = RelativeDateTimeFormatter()
        formatter.unitsStyle = .abbreviated
        return formatter.localizedString(for: date, relativeTo: now)
    }

    /// Logo ids for hub servers whose id does not name their logo.
    /// warp-gate's catalogue names the logo of each built-in service itself
    /// (`icon`); this covers servers outside it. Keys are lowercase. Keep in
    /// step with `SERVER_LOGOS` in the web app's `_mcp_gate.py`.
    public static let serverLogos = [
        "so__hn": "hackernews", "rf__phunt": "producthunt", "pd__gcalendar": "googlecalendar",
        "pd__gdocs": "googledocs", "pd__gdrive": "googledrive", "pd__gslides": "googleslides",
        "node_repl": "nodejs", "codex-computer-use": "codex", "openaideveloperdocs": "openai",
    ]

    /// The bundled logo for an MCP server, or nil for its first letter: the
    /// first of warp-gate's `icon` for the service, swe's `serverLogos`
    /// entry, the id itself, and the part after its prefix ("pd__notion"
    /// has Notion's) that the bundle has a logo for.
    public static func logoID(for service: String, icon: String? = nil) -> String? {
        let id = service.lowercased()
        var candidates = [icon?.lowercased() ?? "", serverLogos[id] ?? "", id]
        if let range = id.range(of: "__", options: .backwards) {
            candidates.append(String(id[range.upperBound...]))
        }
        return candidates.first { $0.wholeMatch(of: /[a-z0-9-]+/) != nil && HarnessIcons.icon(for: $0) != nil }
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
    /// The line reads in the warning style ("Not signed in").
    public var warning: Bool = false

    public init(text: String, keyNames: [String], warning: Bool = false) {
        self.text = text
        self.keyNames = keyNames
        self.warning = warning || !keyNames.isEmpty
    }

    public var plain: String {
        keyNames.isEmpty ? text : text + " " + keyNames.joined(separator: ", ")
    }

    public static func of(_ service: WarpGateService) -> WarpGateCardLine {
        // A service warp-gate signs in to: whether it holds a sign-in
        // comes first, as nothing runs without one.
        if service.needsSignIn { return WarpGateCardLine(text: "Not signed in", keyNames: [], warning: true) }
        let missing = service.missingKeys
        if !missing.isEmpty { return WarpGateCardLine(text: "Needs", keyNames: missing) }
        let tools: String = switch service.tools {
        case nil: "Tools not listed yet"
        case 1?: "1 tool"
        case let count?: "\(count) tools"
        }
        if service.signedIn == true { return WarpGateCardLine(text: "\(tools) · signed in", keyNames: []) }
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

    /// A service's `gateable` and `whyNot` are swe's verdict as
    /// `swe mcp gateway services --json` prints it: warp-gate's, with an
    /// entry `swe mcp gateway share` refuses (a URL marked `sse`, or one
    /// with its own `oauth` key warp-gate does not sign in to) not
    /// gateable. A hosted service reached at a URL that warp-gate serves
    /// is available like a stdio server.
    /// - Parameter signIn: the "Sign-in" dropdown; every region follows it.
    public static func make(_ services: WarpGateServices, category: WarpGateCategory? = nil,
                            query: String = "", signIn: WarpGateSignInFilter = .any) -> WarpGateBoard {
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
        let shown = services.services.filter {
            matches([$0.title, $0.id, $0.description], $0.category) && signIn.matches(WarpGateSignInKind.of($0))
        }
        // A service already on is listed as on whatever warp-gate now
        // says about gating it: it is running through the gate.
        let on = shown.filter(\.on)
        let off = shown.filter { !$0.on }
        let catalogue = services.catalogue.filter {
            matches([$0.title, $0.id, $0.developer ?? ""], $0.category) && signIn.matches(WarpGateSignInKind.of($0))
        }
        return WarpGateBoard(on: byTitle(on, \.title, \.id),
                             available: byTitle(off.filter(\.gateable), \.title, \.id),
                             catalogue: byTitle(catalogue, \.title, \.id),
                             perHarness: byTitle(off.filter { !$0.gateable }, \.title, \.id),
                             total: services.services.count + services.catalogue.count)
    }
}

// MARK: - The gateway pane's sections

/// Where a service runs: started with a command on this machine, or
/// reached at a URL.
public enum WarpGateSide: String, CaseIterable, Sendable, Identifiable {
    case local, remote

    public var id: String { rawValue }
    public var title: String { self == .local ? "Local" : "Remote" }

    /// The icon button on a catalogue entry that is not in the hub yet:
    /// Install pulls and builds the code, Connect reaches the vendor's URL.
    public var addWord: String { self == .local ? "Install" : "Connect" }

    /// A service in the hub is on the side its hub entry says (a URL is
    /// remote, a command local); `hubRemote` is nil when the server list
    /// does not hold it, and then its own row decides: a host, or the
    /// catalogue's "hosted".
    public static func of(_ service: WarpGateService, hubRemote: Bool?) -> WarpGateSide {
        if let hubRemote { return hubRemote ? .remote : .local }
        return service.host != nil || service.kind == "hosted" ? .remote : .local
    }

    /// A catalogue entry is on the side of its `kind`: hosted ones are
    /// reached at the vendor's URL, built and manual ones start a command.
    public static func of(_ entry: WarpGateCatalogueEntry) -> WarpGateSide {
        entry.kind == "hosted" ? .remote : .local
    }
}

/// One ruled row of a section: a service in the hub, or a catalogue entry
/// that is not in the hub yet.
public struct WarpGateRow: Equatable, Sendable, Identifiable {
    public enum Kind: Equatable, Sendable {
        case service(WarpGateService)
        case entry(WarpGateCatalogueEntry)
    }

    public let kind: Kind

    public init(kind: Kind) { self.kind = kind }

    public var id: String {
        switch kind {
        case .service(let service): "service:\(service.id)"
        case .entry(let entry): "entry:\(entry.id)"
        }
    }
}

/// The gateway pane's Local, Remote and Own copies sections for one
/// filter. In each of the first two the services that are on come first,
/// then hub services that are off, then catalogue entries not added yet.
public struct WarpGateSections: Equatable, Sendable {
    public let local: [WarpGateRow]
    public let remote: [WarpGateRow]
    /// Servers that cannot go behind the gate, each with its reason.
    public let ownCopies: [WarpGateService]

    /// A section shows this many rows before it folds.
    public static let foldAfter = 10

    public func rows(_ side: WarpGateSide) -> [WarpGateRow] {
        side == .local ? local : remote
    }

    /// The rows a section shows and how many its fold hides. Nothing folds
    /// under a filter, so a search never hides its own matches.
    public static func fold(_ rows: [WarpGateRow], expanded: Bool, filtering: Bool)
        -> (shown: [WarpGateRow], hidden: Int) {
        guard !expanded, !filtering, rows.count > foldAfter else { return (rows, 0) }
        return (Array(rows.prefix(foldAfter)), rows.count - foldAfter)
    }

    /// The count a section's title carries: every row it lists.
    public func count(_ side: WarpGateSide) -> Int { rows(side).count }
}

extension WarpGateBoard {
    /// The board's regions as the pane's sections. `hubRemote` says, by
    /// server name, whether the hub entry is a URL, from the server list the
    /// page already loads.
    public func sections(hubRemote: [String: Bool] = [:]) -> WarpGateSections {
        var local: [WarpGateRow] = []
        var remote: [WarpGateRow] = []
        func place(_ row: WarpGateRow, _ side: WarpGateSide) {
            if side == .local { local.append(row) } else { remote.append(row) }
        }
        // Services on first, then the hub's off ones, then the catalogue.
        for service in on + available {
            place(WarpGateRow(kind: .service(service)), .of(service, hubRemote: hubRemote[service.id]))
        }
        for entry in catalogue { place(WarpGateRow(kind: .entry(entry)), .of(entry)) }
        return WarpGateSections(local: local, remote: remote, ownCopies: perHarness)
    }
}

/// One harness's button in the gateway strip: whether it goes through the
/// gate, in words for the hover tip and for VoiceOver.
public struct WarpGateHarnessButton: Equatable, Sendable, Identifiable {
    public enum State: Equatable, Sendable {
        /// Its file holds the `warp-gate` entry.
        case through
        /// One entry per harness is in use and this harness does not hold it.
        case canConnect
        /// No one-entry mode yet: it would get the entry.
        case wouldConnect
        /// Switched off for the gate.
        case switchedOff
        /// It cannot hold the entry: the reason, in the page's words.
        case cannot(String)
    }

    public let harness: String
    public let state: State

    public var id: String { harness }
    public var name: String { HarnessMark(harness).name }
    public var goesThrough: Bool { state == .through }

    /// A harness that cannot is dimmed.
    public var dimmed: Bool {
        if case .cannot = state { return true }
        return false
    }

    /// What a click does: connect (true), disconnect (false), or nothing.
    public var click: Bool? {
        switch state {
        case .through: false
        case .canConnect: true
        default: nil
        }
    }

    /// The state in a few words, after the harness's name.
    public var stateWords: String {
        switch state {
        case .through: "through Warp-Gate"
        case .canConnect: "not through Warp-Gate"
        case .wouldConnect: "would connect with one entry per harness"
        case .switchedOff: "switched off for Warp-Gate"
        case .cannot(let reason): "cannot connect: \(reason.prefix(1).lowercased() + reason.dropFirst())"
        }
    }

    /// What the strip is doing while the button is drawn.
    public enum Write: Equatable, Sendable {
        case idle
        /// Another change runs: a click waits for it.
        case waiting
        /// This harness's connect or disconnect runs.
        case inFlight
        /// The last read of the services failed, so what the button shows
        /// may be out of date and a click does nothing until it is read again.
        case unavailable
    }

    private func inFlightWord() -> String { click == false ? "disconnecting" : "connecting" }

    /// The hover tip: the name and the state, and what a click does.
    public func tip(while write: Write) -> String {
        switch (write, state) {
        case (.inFlight, _): return "\(name): \(inFlightWord()) \u{2026}"
        case (.waiting, .through), (.waiting, .canConnect):
            return "\(name): \(stateWords). Another change is running. Try again when it is done."
        case (.unavailable, .through), (.unavailable, .canConnect):
            return "\(name): \(stateWords), as last read. Retry reading Warp-Gate to change it."
        case (_, .through): return "\(name): \(stateWords). Click to disconnect."
        case (_, .canConnect): return "\(name): \(stateWords). Click to connect."
        default: return "\(name): \(stateWords)."
        }
    }

    public var tip: String { tip(while: .idle) }

    public func accessibilityLabel(while write: Write) -> String {
        write == .inFlight ? "\(name), \(inFlightWord())" : "\(name), \(stateWords)"
    }

    public var accessibilityLabel: String { accessibilityLabel(while: .idle) }

    public func accessibilityHint(while write: Write) -> String? {
        switch (write, click) {
        case (.inFlight, _): return nil
        case (.waiting, _?): return "Waits for the change that is running"
        case (.unavailable, _): return nil
        case (_, false?): return "Disconnects it from Warp-Gate"
        case (_, true?): return "Connects it to Warp-Gate"
        default: return nil
        }
    }

    public var accessibilityHint: String? { accessibilityHint(while: .idle) }

    /// `single` is whether the gateway is on with one entry per harness:
    /// only then does a harness file hold the entry and can a click change it.
    public static func of(_ row: WarpGateConnection, single: Bool) -> WarpGateHarnessButton {
        let state: State = switch WarpGateConnectRow.of(row, single: single) {
        case .connected: .through
        case .canConnect: .canConnect
        case .wouldConnect: .wouldConnect
        case .wouldNotConnect: .switchedOff
        case .unsupported(let reason): .cannot(reason)
        }
        return WarpGateHarnessButton(harness: row.harness, state: state)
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
    /// "Use one entry per service": `swe mcp gateway mode per_server`.
    case usePerServer
    /// The sync an earlier change still owes: the hub was changed and
    /// the run that brings the harness files in line did not finish.
    case finishSync
    /// A service's On switch while the gateway is on: `swe mcp gateway
    /// share` or `unshare`, then the sync of that one server into every
    /// harness, which swaps its entry where the change asks for it.
    case share(service: String, title: String)
    case unshare(service: String, title: String)
    /// A service just added to the hub: the sync that hands it to the
    /// harnesses. The hub already holds it, so nothing is assumed.
    case syncService(service: String, title: String)
    /// A service setting the harness allow rules follow changed through
    /// `swe mcp gateway set` (G36): the gateway-only sync its reply names.
    /// The hub already holds the setting, so nothing is assumed.
    case syncRules

    public var id: String {
        switch self {
        case .turnOn: "on"
        case .turnOff: "off"
        case .useSingleEntry: "single"
        case .usePerServer: "per_server"
        case .finishSync: "finish"
        case .share(let service, _): "share:\(service)"
        case .unshare(let service, _): "unshare:\(service)"
        case .syncService(let service, _): "sync:\(service)"
        case .syncRules: "rules"
        }
    }

    /// The `--assume-*` flag a dry run takes to plan as if the change
    /// were made (G32); nil when the hub already holds it.
    public var assumption: String? {
        switch self {
        case .turnOn: "--assume-gateway=on"
        case .turnOff: "--assume-gateway=off"
        case .useSingleEntry: "--assume-mode=single"
        case .usePerServer: "--assume-mode=per_server"
        case .finishSync, .syncService, .syncRules: nil
        case .share(let service, _): "--assume-shared=\(service)"
        case .unshare(let service, _): "--assume-unshared=\(service)"
        }
    }

    /// The one server the sync is narrowed to, or nil for the full sync.
    /// A narrowed run never takes the `warp-gate` entry out of a harness.
    public var service: String? {
        switch self {
        case .turnOn, .turnOff, .useSingleEntry, .usePerServer, .finishSync, .syncRules: nil
        case .share(let service, _), .unshare(let service, _), .syncService(let service, _): service
        }
    }

    /// The mode switch: its dialog is drawn from a `WarpGateModePlan`.
    public var isModeChange: Bool { self == .useSingleEntry || self == .usePerServer }

    /// Its sync changes the gateway's own entries and nothing else
    /// (`--gateway-only`, narrowed to the service for a service's switch),
    /// and its preview reports the rest of what is out of sync apart:
    /// the full sync runs only when that box is ticked. A service just
    /// added is in no harness yet, so its sync is the full one; "Finish
    /// the sync" runs the owed change's.
    public var syncsGatewayOnly: Bool {
        switch self {
        case .turnOn, .turnOff, .useSingleEntry, .usePerServer, .share, .unshare, .syncRules: true
        case .finishSync, .syncService: false
        }
    }

    /// Which way the mode switch goes; nil for any other change.
    public var modeDirection: WarpGateModePlan.Direction? {
        switch self {
        case .useSingleEntry: .on
        case .usePerServer: .off
        default: nil
        }
    }

    public var title: String {
        switch self {
        case .turnOn: "Turn Warp-Gate on?"
        case .turnOff: "Turn Warp-Gate off?"
        case .useSingleEntry: "Turn on Warp-Gate"
        case .usePerServer: "Turn off Warp-Gate"
        case .finishSync: "Finish the sync?"
        case .share(_, let title): "Turn \(title) on?"
        case .unshare(_, let title): "Turn \(title) off?"
        case .syncService(_, let title): "Sync \(title) to your harnesses?"
        case .syncRules: "Update the allow rules?"
        }
    }

    public var confirm: String {
        switch self {
        case .turnOn: "Turn on and sync"
        case .turnOff: "Turn off and sync"
        case .useSingleEntry: "Turn on"
        case .usePerServer: "Turn off"
        case .finishSync, .syncService, .syncRules: "Sync"
        case .share: "Turn on and sync"
        case .unshare: "Turn off and sync"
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
        case .turnOn, .turnOff, .finishSync, .share, .unshare, .syncService, .syncRules: return true
        case .useSingleEntry, .usePerServer: return gatewayEnabled
        }
    }

    /// The lead's last sentence wherever the sync is the gateway's
    /// entries alone, as in the mode dialog.
    public static let nothingElse = "Nothing else in their configs changes."

    public var explanation: String {
        switch self {
        case .turnOn:
            "warp-gate starts under launchd and serves every shared server once. Then the sync below points each harness at it. "
                + Self.nothingElse
        case .turnOff:
            "warp-gate stops. The sync below puts each shared server back as its own entry in every harness that had it. "
                + Self.nothingElse
        case .useSingleEntry:
            "Each harness gets one entry named warp-gate and reaches every service through it. The sync below removes the entry per shared server."
        case .usePerServer:
            "Each harness loses its warp-gate entry and gets its own entry back for each shared service."
        case .finishSync:
            "The gateway's settings were changed, but the sync after them did not finish, so some harness files still hold the old entries. The sync below brings them in line."
        case .share:
            "warp-gate runs it once for every session. The sync below takes out each harness's own copy where the gateway now serves it. "
                + Self.nothingElse
        case .unshare:
            "Each session starts its own copy again. The sync below gives each harness its own entry in place of the gateway's. "
                + Self.nothingElse
        case .syncService:
            "It is in the hub and on. The sync below gives each harness what it needs to reach it."
        case .syncRules:
            Self.rulesOwed + " The sync below rewrites them with the gateway's entries. " + Self.nothingElse
        }
    }

    public static let rulesOwed = "A service's setting changed, so the harness allow rules are out of date."

    /// The strip's line while this change's sync is owed.
    public var owedNote: String {
        self == .syncRules ? Self.rulesOwed
            : "The last sync did not finish, so some harness files still hold the old entries."
    }
}

/// What a service's On switch has to do.
public enum WarpGateShareStep: Equatable, Sendable {
    /// Only the hub flag changes; the note says why no file does.
    case direct(note: String)
    /// Harness files change: preview, then sync that server everywhere.
    case preview

    /// While the gateway is on, sharing or unsharing a server changes
    /// what a harness has to hold for it in either mode: in `per_server`
    /// its entry swaps between its own command and the gateway's address;
    /// in `single` a connected harness reaches it through the one entry
    /// only while it is shared, so unsharing gives each its own copy and
    /// sharing takes copies out. The preview shows which files change.
    public static func of(enabled: Bool) -> WarpGateShareStep {
        enabled ? .preview : .direct(note: "Warp-Gate is off, so no harness file changes.")
    }

    /// The step for turning a service on or off. Turning off a service
    /// with a key not saved yet would give each harness its own copy,
    /// which cannot start without that key: only the hub flag changes
    /// then, so the gate stops serving it and no harness gets it until
    /// the key is saved and a sync runs (Kai's call, "Turn off, with a
    /// note").
    public static func of(enabled: Bool, turningOn: Bool, missingKeys: [String]) -> WarpGateShareStep {
        if enabled, !turningOn, !missingKeys.isEmpty {
            return .direct(note: "Turning it off changes only the hub: without \(missingKeys.joined(separator: ", ")) "
                           + "no harness can run its own copy.")
        }
        return of(enabled: enabled)
    }

    /// "Off. Not added to your harnesses until you save MCP_X_KEY."
    public static func offNote(missingKeys: [String]) -> String {
        "Off. Not added to your harnesses until you save \(missingKeys.joined(separator: ", "))."
    }

    /// The note above is still true: the service is off and a key it needs
    /// has no value. Saving the key, or turning the service on from its
    /// sheet, ends it without the row having to be told.
    public static func offNoteApplies(on: Bool, missingKeys: [String]) -> Bool {
        !on && !missingKeys.isEmpty
    }

    public var note: String {
        switch self {
        case .direct(let note): note
        case .preview: "Shows which harness files change before it does anything."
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
        // The allow rules for warp-gate's reads and writes (G36).
        if let rules = target.permissions {
            func count(_ n: Int) -> String { "\(n) allow \(n == 1 ? "rule" : "rules")" }
            if !rules.added.isEmpty { parts.append(verb("adds", "added") + " " + count(rules.added.count)) }
            if !rules.removed.isEmpty { parts.append(verb("removes", "removed") + " " + count(rules.removed.count)) }
            if let path = rules.unwritable { notes.append("cannot write its allow rules in \(path)") }
            if !rules.unindexed.isEmpty {
                notes.append("still asks about \(list(rules.unindexed))'s tools until they are listed "
                             + "(List again in the service, then sync again)")
            }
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

    /// `swe mcp gateway tools ID`: the service's tools from warp-gate's
    /// index. `refresh` has warp-gate list them again first, which starts
    /// the service; swe then exits 1 with the document when that fails,
    /// the reason in `error`.
    public func gatewayTools(_ id: String, refresh: Bool = false) async throws -> WarpGateTools {
        try await call(["mcp", "gateway", "tools", id] + (refresh ? ["--refresh"] : []) + ["--json"],
                       allowFailure: true, timeout: refresh ? .seconds(200) : nil)
    }

    public func gatewaySet(service: String, expose: String) async throws -> WarpGateSetResult {
        try await call(["mcp", "gateway", "set", service, "--expose=\(expose)", "--json"])
    }

    /// `swe mcp gateway share` or `unshare`: the hub flag only.
    public func gatewayShare(_ on: Bool, server: String) async throws -> WarpGateShareResult {
        try await call(["mcp", "gateway", on ? "share" : "unshare", server, "--json"])
    }

    /// `swe mcp gateway add ID`: a clone and a build, so it gets the
    /// time warp-gate itself allows them.
    /// `noSignIn`: a service warp-gate signs in to is added marked, and
    /// the sign-in runs apart (`gatewaySignIn`), where its steps show.
    public func gatewayAdd(_ id: String, noSignIn: Bool = false) async throws -> WarpGateAddResult {
        try await call(["mcp", "gateway", "add", id] + (noSignIn ? ["--no-sign-in"] : []) + ["--json"],
                       timeout: .seconds(1860))
    }

    public func gatewayUpdate(_ id: String) async throws -> WarpGateUpdateResult {
        try await call(["mcp", "gateway", "update", id, "--json"], timeout: .seconds(1860))
    }

    /// The sync of one hub server into `harnesses` (every harness when
    /// empty), replacing the entry each holds. See `gatewaySync(dryRun:)`
    /// for `assuming`.
    ///
    /// Each sync here is read with `allowFailure`: a run that finished and
    /// left an allow rule it should have taken out exits 1 with its report,
    /// which names the rule file (`permissions.unwritable`).
    public func gatewaySync(server: String, harnesses: [String], dryRun: Bool,
                            assuming: [String] = []) async throws -> McpSyncReport {
        var args = ["mcp", "sync", McpServer.hubSource] + (harnesses.isEmpty ? ["--all"] : harnesses)
        args += ["--only=" + McpServer.onlyPattern(for: server), "--force", "--no-adopt"]
        if dryRun { args += ["--dry-run"] + assuming }
        return try await call(args + ["--no-interactive", "--json"], allowFailure: true, timeout: .seconds(120))
    }

    /// The hub sync that follows a gateway change, across every harness.
    /// As a dry run, `assuming` plans it as if a change not made yet were
    /// in the hub (`--assume-*`); nothing is written then. Both runs skip
    /// adoption: pulling a harness's own servers into the hub is not part
    /// of what the preview shows, so it is not part of what confirm does.
    public func gatewaySync(dryRun: Bool, assuming: [String] = []) async throws -> McpSyncReport {
        var args = ["mcp", "sync", McpServer.hubSource, "--all", "--force", "--no-adopt"]
        if dryRun { args += ["--dry-run"] + assuming }
        return try await call(args + ["--no-interactive", "--json"], allowFailure: true, timeout: .seconds(120))
    }

    /// The sync a gateway change owes: the gateway's own entries in every
    /// harness and nothing else (`--gateway-only`, which refuses `--force`
    /// and never adopts), for every server or only `server`. Its dry run
    /// also reports `catch_up`, what the full sync above would change on
    /// top. A run narrowed to a server keeps the `warp-gate` entry.
    public func gatewayOnlySync(server: String? = nil, dryRun: Bool,
                                assuming: [String] = []) async throws -> McpSyncReport {
        var args = ["mcp", "sync", McpServer.hubSource, "--all", "--gateway-only"]
        if let server { args += ["--only=" + McpServer.onlyPattern(for: server)] }
        if dryRun { args += ["--dry-run"] + assuming }
        return try await call(args + ["--no-interactive", "--json"], allowFailure: true, timeout: .seconds(120))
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
    /// The change whose sync did not finish: the hub holds it and harness
    /// files may still hold the old entries. Until that sync runs, the
    /// same change (which reruns it even when swe names none) or "Finish
    /// the sync" are the only changes taken, so no other change's preview
    /// can stand for a sync it does not show.
    public private(set) var owed: WarpGateChange?
    public var syncOwed: Bool { owed != nil }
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
        try Self.checkSyncable(change)
        return try await sync(for: change, dryRun: true, swe: swe)
    }

    /// A narrowed sync selects a service by name through `--only` and
    /// `--assume-*`, both comma separated: a name with a comma cannot be
    /// named alone there, so no change to it is previewed or made here.
    private static func checkSyncable(_ change: WarpGateChange) throws {
        guard let service = change.service, !McpServer.canSyncAlone(name: service) else { return }
        throw WarpGateFailure(message: "\(service) has a comma in its name, so it cannot be synced on its own. "
                              + "Rename it in the hub first.")
    }

    private func sync(for change: WarpGateChange, dryRun: Bool, swe: SweClient,
                      catchUp: Bool = false) async throws -> McpSyncReport {
        if change == .finishSync, let owed {
            // The owed change's own sync, as the hub holds it now.
            return try await sync(for: owed, dryRun: dryRun, swe: swe, assuming: false, catchUp: catchUp)
        }
        return try await sync(for: change, dryRun: dryRun, swe: swe, assuming: dryRun, catchUp: catchUp)
    }

    private func sync(for change: WarpGateChange, dryRun: Bool, swe: SweClient,
                      assuming: Bool, catchUp: Bool = false) async throws -> McpSyncReport {
        let assuming = assuming ? [change.assumption].compactMap { $0 } : []
        if change.syncsGatewayOnly, !catchUp {
            // The gateway's own entries alone; the rest of what is out of
            // sync runs only when ticked.
            return try await swe.gatewayOnlySync(server: change.service, dryRun: dryRun, assuming: assuming)
        }
        guard let service = change.service else {
            // The full sync, never a narrowed one: only a run that
            // settles every shared server may take the entry out of a
            // harness.
            return try await swe.gatewaySync(dryRun: dryRun, assuming: assuming)
        }
        return try await swe.gatewaySync(server: service, harnesses: [], dryRun: dryRun, assuming: assuming)
    }

    /// Makes `change`, runs the sync that has to follow, and reads the
    /// state again. Returns that sync's report, or nil when none was due.
    ///
    /// - Parameter approved: the preview the user confirmed. Every change
    ///   that syncs needs one, and it is read again first: when the files
    ///   changed since, nothing is changed and `WarpGatePlanChanged`
    ///   carries the new preview to confirm instead.
    /// - Parameter catchUp: the box "Also out of sync" was ticked: the
    ///   full sync (narrowed the same way) runs in place of the
    ///   gateway-only one, and the catch-up rows confirmed are compared
    ///   too.
    @discardableResult
    public func apply(_ change: WarpGateChange, approved: McpSyncReport?, catchUp: Bool = false,
                      swe: SweClient) async throws -> McpSyncReport? {
        try beginWrite()
        try Self.checkSyncable(change)
        if let owed, change != .finishSync, change != owed {
            throw WarpGateFailure(message: Self.finishFirst)
        }
        applying = true
        defer { applying = false }
        let enabled = status?.enabled ?? false
        if change.needsPreview(gatewayEnabled: enabled, syncOwed: syncOwed) {
            guard let approved else {
                throw WarpGateFailure(message: "This change rewrites harness files: read its preview first.")
            }
            let now = try await preview(change, swe: swe)
            guard now.targets == approved.targets, !catchUp || now.catchUp == approved.catchUp else {
                throw WarpGatePlanChanged(report: now)
            }
        }
        do {
            let named: String?
            switch change {
            case .turnOn: named = try await swe.gatewayInstall(true).sync
            case .turnOff: named = try await swe.gatewayInstall(false).sync
            case .useSingleEntry: named = try await swe.gatewayMode(WarpGate.single).sync
            case .usePerServer: named = try await swe.gatewayMode(WarpGate.perServer).sync
            case .finishSync: named = nil
            // The hub flag can flip and the reply still not be read (a
            // timeout, an older swe): the sync is owed from the start, so
            // a failure here leaves "Finish the sync" on offer. Running it
            // when nothing flipped changes nothing.
            case .share(let service, _):
                if owed == nil { owed = change }
                named = try await swe.gatewayShare(true, server: service).sync
            case .unshare(let service, _):
                if owed == nil { owed = change }
                named = try await swe.gatewayShare(false, server: service).sync
            case .syncService, .syncRules: named = "sync"
            }
            // A sync swe names now, or one an earlier change still owes:
            // a second "Turn off" finds the gateway already off and is
            // told no sync is due, while the files still point at it.
            var report: McpSyncReport?
            if named != nil || owed != nil {
                if owed == nil { owed = change }
                // With the box ticked the full sync runs; one that fails
                // still leaves the change owed, and "Finish the sync" shows
                // its gateway-only preview with the box again.
                report = try await sync(for: change, dryRun: false, swe: swe, catchUp: catchUp)
                // A rule file that could not be written still holds the
                // old rules: the sync stays owed until it can be.
                let stuck = report?.targets.filter { $0.permissions?.unwritable != nil } ?? []
                if !stuck.isEmpty {
                    await load(swe: swe)
                    throw WarpGateFailure(message: stuck.map(Self.stuckRules).joined(separator: " ")
                                          + " Make the file writable, then finish the sync.")
                }
                owed = nil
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

    /// What to say of a harness whose rule file a sync could not write:
    /// the file, and any rule the sync should have taken out, which still
    /// lets its tools run without a prompt.
    static func stuckRules(_ target: McpSyncReport.Target) -> String {
        let name = HarnessMark(target.name).name
        let said = "\(name) could not write its allow rules in \(target.permissions?.unwritable ?? "")."
        guard let left = target.permissions?.removed, !left.isEmpty else { return said }
        // "May": a file that could not be read may no longer hold them.
        return said + " May still be allowed without a prompt: \(left.joined(separator: ", "))."
    }

    /// Shares or unshares a service where no harness file has to change.
    public func setShared(_ service: String, on: Bool, swe: SweClient) async throws {
        try beginWrite()
        applying = true
        defer { applying = false }
        _ = try await swe.gatewayShare(on, server: service)
        await load(swe: swe)
    }

    /// On demand or listed, through `swe mcp gateway set`. In one-entry
    /// mode the harness allow rules follow it (G36): the reply names their
    /// sync, which is owed from then on, as after a change whose sync did
    /// not finish. Returns the change whose sync is owed now, for the view
    /// to open its preview, or nil when none is.
    ///
    /// Only one debt is kept: while another change's sync is owed that
    /// does not also rewrite every allow rule (one narrowed to a service),
    /// the change waits for it, as `add` does. It waits in any mode: the
    /// status read may be stale, and a reply that names a sync after all
    /// would leave the narrowed debt standing for both.
    @discardableResult
    public func setExpose(_ service: String, expose: String, swe: SweClient) async throws -> WarpGateChange? {
        try await set(swe: swe) { try await swe.gatewaySet(service: service, expose: expose) }
    }

    /// A service's reads or writes (allow, ask or off), through `swe mcp
    /// gateway set`. While the gateway is on, in either mode, the harness
    /// allow rules follow it (G36), so its sync is owed as for `setExpose`.
    @discardableResult
    public func setPermission(_ service: String, kind: WarpGateToolKind, to value: WarpGatePermission,
                              swe: SweClient) async throws -> WarpGateChange? {
        try await set(swe: swe) {
            let result = try await swe.gatewaySet(service: service, kind: kind, to: value)
            // Written: the row says so at once, so the menu offers the old
            // value back even if the list cannot be read again; a list
            // read that works replaces it.
            services = services?.withPermission(kind, value, for: service)
            return result
        }
    }

    /// One `swe mcp gateway set`, owing the allow-rules sync its reply
    /// names. The sync is owed from the start, in case the reply is lost
    /// (a timeout): swe decides from the settings it reads after the
    /// write, which this app's last read may not match (the gateway
    /// turned on, or the mode changed, elsewhere), and a retry of the same
    /// value changes nothing, so names no sync. A reply that names none
    /// gives the earlier debt back.
    private func set(swe: SweClient,
                     _ call: () async throws -> WarpGateSetResult) async throws -> WarpGateChange? {
        try beginWrite()
        if let owed, owed.service != nil { throw WarpGateFailure(message: Self.finishFirst) }
        applying = true
        defer { applying = false }
        let before = owed
        if owed == nil { owed = .syncRules }
        do {
            let result = try await call()
            if result.sync == nil { owed = before } else if owed == nil { owed = .syncRules }
            await load(swe: swe)
            // An earlier debt that covers it is finished as itself.
            guard result.sync != nil else { return nil }
            return owed == .syncRules ? .syncRules : .finishSync
        } catch {
            // swe never ran: nothing was written, so nothing new is owed.
            if case SweError.notInstalled? = error as? SweError { owed = before }
            await load(swe: swe)
            throw error
        }
    }

    /// Saves a key's value through `swe mcp secret set`, on stdin.
    public func setSecret(_ name: String, value: String, swe: SweClient) async throws {
        try beginWrite()
        applying = true
        defer { applying = false }
        _ = try await swe.mcpSecretSet(name: name, value: value)
        await load(swe: swe)
    }

    /// Removes a service from the hub and the harnesses that hold it.
    public func remove(_ service: String, from places: [String], swe: SweClient) async throws -> McpRemoveResult {
        try beginWrite()
        applying = true
        defer { applying = false }
        do {
            let result = try await swe.mcpRemove(name: service, from: places)
            await load(swe: swe)
            return result
        } catch {
            await load(swe: swe)
            throw error
        }
    }

    private static let finishFirst = "The last sync did not finish. Finish it first: the strip offers it."

    /// Adds a catalogue entry: warp-gate pulls and builds its code, which
    /// can take minutes. A failure carries swe's words, log path included.
    ///
    /// The sync that hands the new service to the harnesses is owed from
    /// then on: cancelling its preview, or a preview that stops on a key
    /// with no value yet, leaves "Finish the sync" on offer.
    ///
    /// `noSignIn`: a service warp-gate signs in to is added marked and
    /// not signed in; the view then runs `signIn`, whose steps it shows.
    @discardableResult
    public func add(_ id: String, title: String, noSignIn: Bool = false,
                    swe: SweClient) async throws -> WarpGateAddResult {
        try beginWrite()
        if owed != nil { throw WarpGateFailure(message: Self.finishFirst) }
        applying = true
        defer { applying = false }
        do {
            let result = try await swe.gatewayAdd(id, noSignIn: noSignIn)
            if result.sync != nil { owed = .syncService(service: id, title: title) }
            await load(swe: swe)
            return result
        } catch {
            await load(swe: swe)
            throw error
        }
    }

    /// Pulls a built-in service's code again, rebuilds and restarts it.
    @discardableResult
    public func update(_ id: String, swe: SweClient) async throws -> WarpGateUpdateResult {
        try beginWrite()
        applying = true
        defer { applying = false }
        let result = try await swe.gatewayUpdate(id)
        await load(swe: swe)
        return result
    }

    /// Adds a server of the user's own to the hub through `swe mcp add`
    /// and, unless it keeps state per session, shares it. Either way no
    /// harness has it yet: its sync is owed from then on, as for `add`.
    public func addCustom(_ form: WarpGateCustomService, swe: SweClient) async throws {
        guard let spec = form.spec else { throw WarpGateFailure(message: "Fill in the name and the command.") }
        guard McpServer.canSyncAlone(name: spec.name) else {
            throw WarpGateFailure(message: "A name with a comma cannot be synced on its own.")
        }
        try beginWrite()
        if owed != nil { throw WarpGateFailure(message: Self.finishFirst) }
        applying = true
        defer { applying = false }
        _ = try await swe.mcpAdd(spec, to: [], force: false)
        owed = .syncService(service: spec.name, title: spec.name)
        do {
            if !form.stateful { _ = try await swe.gatewayShare(true, server: spec.name) }
            await load(swe: swe)
        } catch {
            await load(swe: swe)
            throw WarpGateFailure(message: "\(spec.name) is in the hub, but it could not be shared: "
                                  + error.localizedDescription)
        }
    }

    /// The service's tools from warp-gate's index, or listed again.
    /// A refresh starts the service and rewrites warp-gate's index, so it
    /// waits for any other change like one.
    public func tools(_ id: String, refresh: Bool, swe: SweClient) async throws -> WarpGateTools {
        guard refresh else { return try await swe.gatewayTools(id, refresh: false) }
        try beginWrite()
        applying = true
        defer { applying = false }
        return try await swe.gatewayTools(id, refresh: true)
    }

    // MARK: Sign-in (G37)

    /// The last sign-in or sign-out of each service, running or just
    /// over, by service id. A run that is over stays until `clearSignIn`,
    /// so its declared state and reason stay up.
    public private(set) var signIns: [String: WarpGateSignInRun] = [:]
    private var interrupters: [String: SignInInterrupter] = [:]
    /// Runs the sheet let go of (`clearSignIn`) while their process was
    /// still ending: not shown again.
    private var dismissed: Set<String> = []
    /// A service just added and signed in, whose owed sync preview the
    /// Warp-Gate view opens when it shows next (it may have been swapped
    /// for the Per harness view while the sign-in ran).
    public var previewAfterSignIn: String?

    /// A sign-in or sign-out is running for some service, until its swe
    /// process is over (a run reads as ended at its state line, a moment
    /// before). One at a time: each may open the browser, and each reloads
    /// warp-gate's service.
    public var signingIn: String? {
        interrupters.keys.first
    }

    /// Runs `swe mcp gateway login|logout ID --events`, following its
    /// steps in `signIns[id]`, then reads the services again. A sign-in
    /// writes only warp-gate's sign-in file, never the hub or a harness
    /// file, so it does not wait for other changes, nor they for it.
    /// Returns how this run ended, whatever the sheet did with its record
    /// meanwhile; nil when it was refused because another one runs.
    @discardableResult
    public func signIn(_ service: String, action: WarpGateSignInAction = .login,
                       swe: SweClient) async -> WarpGateSignInRun.Outcome? {
        if let running = signingIn {
            var refused = WarpGateSignInRun(action: action, service: service)
            refused.fail(running == service
                         ? "A sign-in for it is already running."
                         : "A sign-in for \(running) is still running. Try again when it is done.")
            if running != service { signIns[service] = refused }
            return nil
        }
        dismissed.remove(service)
        var run = WarpGateSignInRun(action: action, service: service)
        signIns[service] = run
        let interrupter = SignInInterrupter()
        interrupters[service] = interrupter
        let (events, continuation) = AsyncStream.makeStream(of: WarpGateSignInEvent.self)
        let process = Task { () -> Result<CommandResult, any Error> in
            defer { continuation.finish() }
            do {
                return .success(try await swe.gatewaySignIn(action, service: service,
                                                             started: { interrupter.attach($0) },
                                                             event: { continuation.yield($0) }))
            } catch {
                return .failure(error)
            }
        }
        for await event in events {
            run.apply(event)
            run.cancelling = signIns[service]?.cancelling ?? false
            if !dismissed.contains(service) { signIns[service] = run }
        }
        let outcome = await process.value
        run.cancelling = signIns[service]?.cancelling ?? false
        switch outcome {
        case .success(let result): run.end(status: result.status, stderr: result.stderr)
        case .failure(let error): run.fail(error.localizedDescription)
        }
        run.cancelling = false
        // A sign-in or sign-out the run declared is the row's word at once,
        // before the slot is let go: another service's run cannot hold it
        // up, and a list read that works replaces it.
        if let confirmed = run.confirmedSignIn {
            services = services?.withSignedIn(confirmed, signedInAt: run.result?.signedInAt, for: service)
        }
        // Only this run's own entries: nothing else can have replaced them
        // while its process ran, but a later change must not be undone.
        if interrupters[service] === interrupter {
            if !dismissed.contains(service) { signIns[service] = run }
            interrupters[service] = nil
            dismissed.remove(service)
        }
        await load(swe: swe)
        return run.outcome
    }

    /// Cancel: swe passes SIGINT to warp-gate, which ends the run
    /// `stopped` and says so; the run's events keep coming until then.
    public func cancelSignIn(_ service: String) {
        guard var run = signIns[service], !run.ended else { return }
        run.cancelling = true
        signIns[service] = run
        interrupters[service]?.interrupt()
    }

    /// Cancels every sign-in still running, for the app quitting: each
    /// swe passes SIGINT to its warp-gate, which stops and does not wait
    /// out its browser timeout with no one to see it.
    public func interruptAll() {
        for service in interrupters.keys { cancelSignIn(service) }
    }

    /// Forgets a run that is over, so the Account section reads the
    /// service list's word again. A running one stays.
    public func clearSignIn(_ service: String) {
        guard signIns[service]?.ended == true else { return }
        signIns[service] = nil
        // Its process may still be ending: what it reports last stays
        // let go of too.
        if interrupters[service] != nil { dismissed.insert(service) }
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

/// Holds Cancel until the run's process has started, then signals it.
final class SignInInterrupter: @unchecked Sendable {
    private let lock = NSLock()
    private var handle: (any WarpGateInterruptible)?
    private var asked = false

    func attach(_ handle: any WarpGateInterruptible) {
        let now = lock.withLock { () -> Bool in
            self.handle = handle
            return asked
        }
        if now { handle.interrupt() }
    }

    func interrupt() {
        let target = lock.withLock { () -> (any WarpGateInterruptible)? in
            asked = true
            return handle
        }
        target?.interrupt()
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
