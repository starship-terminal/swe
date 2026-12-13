import Foundation

/// The dialog for turning one entry per harness on or off, in words, from
/// the `swe mcp sync swe --all --gateway-only --dry-run --assume-mode=…`
/// report (docs/specs/G25-warp-gate-page.md, "Turning one entry per
/// harness on or off"). The web app derives the same strings from the
/// same report; keep the two in step (docs/ported-logic.md).
///
/// A name between backticks is an id the view sets in the code font.
public struct WarpGateModePlan: Equatable, Sendable {
    public enum Direction: Equatable, Sendable {
        /// Mode to `single`: each harness gets the one `warp-gate` entry.
        case on
        /// Mode back to `per_server`: each harness loses it.
        case off
    }

    /// What the gateway-only run does to one harness.
    public struct Row: Equatable, Sendable, Identifiable {
        public let harness: String
        public let text: String
        /// The run writes this harness's file.
        public let changes: Bool
        /// Left out: local servers only, its own `warp-gate`, or
        /// disconnected with nothing to change.
        public let skipped: Bool

        /// It names an allow rule the sync cannot take out, which would
        /// still let tools run without a prompt.
        public let stuck: Bool

        public var id: String { harness }
        /// Drawn in the muted colour: skipped, or nothing changes. A row
        /// that names a rule left in place is never muted.
        public var muted: Bool { !stuck && (skipped || !changes) }

        public init(harness: String, text: String, changes: Bool, skipped: Bool = false,
                    stuck: Bool = false) {
            self.harness = harness
            self.text = text
            self.changes = changes
            self.skipped = skipped
            self.stuck = stuck
        }
    }

    /// What the full sync would also change: the label of the one
    /// checkbox under "Also out of sync". The strip's switch and a
    /// service's switch show the same box (`catchUp(_:harnessName:)`).
    public struct CatchUp: Equatable, Sendable {
        /// The first line is the checkbox's label, the rest its detail.
        public let lines: [String]
        /// The full sync would stop, so the box cannot be ticked.
        public let disabled: Bool
    }

    public static let catchUpHeading = "Also out of sync (not changed unless ticked)"

    public let direction: Direction
    /// The harnesses whose `warp-gate` entry the run adds, keeps or moves
    /// (on) or removes (off); nil before the report.
    public let count: Int?
    public let title: String
    public let lead: String
    /// One per harness, in the report's order; [] before the report.
    public let rows: [Row]
    /// nil when the full sync would change nothing more.
    public let catchUp: CatchUp?

    public var confirm: String { direction == .on ? "Turn on" : "Turn off" }

    public init(direction: Direction, report: McpSyncReport?,
                harnessName: (String) -> String = { HarnessMark($0).name }) {
        self.direction = direction
        let on = direction == .on
        let verb = on ? "Turn on Warp-Gate" : "Turn off Warp-Gate"
        guard let report else {
            count = nil
            title = verb
            lead = Self.lead(on: on, services: nil)
            rows = []
            catchUp = nil
            return
        }
        let counted: Set<String> = on ? ["added", "kept", "updated"] : ["removed"]
        let n = report.targets.count { counted.contains($0.gatewayEntry ?? "") }
        count = n
        title = n == 0 ? verb : "\(verb) for \(Self.count(n, "harness", "harnesses"))"
        lead = Self.lead(on: on, services: report.gatewayServices.count)
        rows = report.targets.map(Self.row)
        catchUp = report.catchUp.flatMap { Self.catchUp($0, harnessName: harnessName) }
    }

    // MARK: Words

    /// "1 harness", "3 harnesses".
    static func count(_ n: Int, _ one: String, _ many: String) -> String {
        "\(n) \(n == 1 ? one : many)"
    }

    /// "a", "a and b", "a, b and c".
    static func join(_ names: [String]) -> String {
        switch names.count {
        case 0: ""
        case 1: names[0]
        default: names.dropLast().joined(separator: ", ") + " and " + names.last!
        }
    }

    /// The first three, then "and N more": "a, b, c and 9 more".
    static func firstThree(_ names: [String]) -> String {
        names.count <= 3 ? join(names) : names.prefix(3).joined(separator: ", ") + " and \(names.count - 3) more"
    }

    /// M is the number of shared services the entry reaches; while the
    /// report is out, or when it names none, the sentence goes without it.
    static func lead(on: Bool, services m: Int?) -> String {
        let tail = " Nothing else in their configs changes."
        guard let m, m > 0 else {
            return on
                ? "Each gets one entry, `warp-gate`, which reaches the shared services." + tail
                : "Each loses its `warp-gate` entry and gets its own entry back for each shared service." + tail
        }
        let services = count(m, "shared service", "shared services")
        return on
            ? "Each gets one entry, `warp-gate`, which reaches the \(services)." + tail
            : "Each loses its `warp-gate` entry and gets its own entry back for each of the \(services)." + tail
    }

    static func entries(_ n: Int) -> String { count(n, "per-server entry", "per-server entries") }

    /// One harness's row: what happens to its entries, then to the allow
    /// rules the sync writes with them (G36), as the web page's
    /// `gateModeRow` words it. A row whose rules alone change is a row
    /// that changes, and one holding a rule the sync cannot take out is
    /// never drawn as skipped.
    static func row(_ target: McpSyncReport.Target) -> Row {
        let base = entryRow(target)
        guard let rules = target.permissions else { return base }
        var words: [String] = []
        if let path = rules.unwritable {
            let left = rules.removed.isEmpty
                ? "" : " (\(join(rules.removed)) would still be allowed without a prompt)"
            words.append("cannot write its allow rules in \(path)\(left)")
        } else {
            if !rules.added.isEmpty { words.append("adds \(count(rules.added.count, "allow rule", "allow rules"))") }
            if !rules.removed.isEmpty { words.append("removes \(count(rules.removed.count, "allow rule", "allow rules"))") }
        }
        guard !words.isEmpty else { return base }
        let changes = base.changes || rules.unwritable == nil
        let stuck = rules.unwritable != nil && !rules.removed.isEmpty
        let said = words.joined(separator: ", ")
        let text = base.text == "No change"
            ? said.prefix(1).uppercased() + said.dropFirst()
            : base.text + (base.skipped ? "; " : ", ") + said
        return Row(harness: base.harness, text: text, changes: changes,
                   skipped: base.skipped && !changes && !stuck, stuck: stuck)
    }

    /// The row for the harness's entries alone. Skipped rows come first
    /// and stand alone; any other row is its parts joined by ", ", the
    /// first capitalised.
    static func entryRow(_ target: McpSyncReport.Target) -> Row {
        let name = target.name
        if target.localOnly {
            return Row(harness: name, text: "Skipped: takes local servers only", changes: false, skipped: true)
        }
        let touched = !target.added.isEmpty || !target.updated.isEmpty || !target.gatewayRemoved.isEmpty
        if target.gatewayEntry == "conflict", !touched {
            // Its shared servers keep an entry each; with none to write
            // or take out, nothing in the file changes.
            return Row(harness: name, text: "Skipped: has its own server named warp-gate", changes: false,
                       skipped: true)
        }
        if target.gatewayEntry == "off" {
            let k = target.updated.count
            guard k > 0 else {
                return Row(harness: name, text: "Skipped: disconnected", changes: false, skipped: true)
            }
            let text = k == 1
                ? "Disconnected: 1 entry becomes its own copy"
                : "Disconnected: \(k) entries become their own copies"
            return Row(harness: name, text: text, changes: true)
        }
        var parts: [String] = []
        var changes = false
        var addedSaid = false
        var removedSaid = false
        switch target.gatewayEntry {
        case "conflict":
            parts.append("keeps its own server named `warp-gate`")
        case "added":
            parts.append("adds `warp-gate`")
            changes = true
            if !target.gatewayRemoved.isEmpty {
                parts.append("removes \(entries(target.gatewayRemoved.count))")
                removedSaid = true
            }
        case "removed":
            parts.append("removes `warp-gate`")
            changes = true
            if !target.added.isEmpty {
                parts.append("puts back \(entries(target.added.count))")
                addedSaid = true
            }
        case "kept":
            parts.append("already has `warp-gate`")
        case "updated":
            parts.append("moves `warp-gate` to the new port")
            changes = true
        default:
            break
        }
        if !addedSaid, !target.added.isEmpty {
            parts.append("adds \(entries(target.added.count))")
            changes = true
        }
        if !removedSaid, !target.gatewayRemoved.isEmpty {
            parts.append("removes \(entries(target.gatewayRemoved.count))")
            changes = true
        }
        if !target.updated.isEmpty {
            parts.append("rewrites \(entries(target.updated.count))")
            changes = true
        }
        if !target.skipped.isEmpty {
            parts.append("keeps its own \(join(target.skipped))")
        }
        let sentence = parts.isEmpty ? "no change" : parts.joined(separator: ", ")
        return Row(harness: name, text: sentence.prefix(1).uppercased() + sentence.dropFirst(), changes: changes)
    }

    /// The checkbox's label, or nil when the full sync would change
    /// nothing more.
    public static func catchUp(_ catchUp: McpSyncReport.CatchUp,
                               harnessName: (String) -> String = { HarnessMark($0).name }) -> CatchUp? {
        if let error = catchUp.error {
            return CatchUp(lines: ["The full sync would stop: \(error)"], disabled: true)
        }
        var lines: [String] = []
        let adding = catchUp.targets.filter { !$0.added.isEmpty }
        let names = Set(adding.flatMap(\.added)).sorted()
        if !names.isEmpty {
            lines.append("Add \(count(names.count, "hub server", "hub servers")) missing from "
                         + count(adding.count, "harness", "harnesses"))
            lines.append(firstThree(names))
        }
        for row in catchUp.targets where !row.updated.isEmpty {
            lines.append("Rewrite \(join(row.updated)) in \(harnessName(row.name))")
        }
        for row in catchUp.targets where !row.removed.isEmpty {
            lines.append("Remove \(join(row.removed)) from \(harnessName(row.name))")
        }
        return lines.isEmpty ? nil : CatchUp(lines: lines, disabled: false)
    }
}
