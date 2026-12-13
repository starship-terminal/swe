import Foundation

/// The merge strategies the hub's merge route takes, in the Mac and
/// web menus' order and words.
enum MergeMethod: String, CaseIterable, Identifiable {
    case squash, rebase, merge

    var id: String { rawValue }

    var title: String {
        switch self {
        case .squash: "Squash and merge"
        case .rebase: "Rebase and merge"
        case .merge: "Create a merge commit"
        }
    }
}

/// Which write the confirm dialog is asking about.
enum MergeAsk: String, Identifiable {
    case merge, auto
    var id: String { rawValue }
}

/// The PR detail page's write actions, pure so tests can feed them hub
/// rows: when Merge and Auto-merge are on, what the confirm says, and
/// which check rows can re-run their workflow run.
enum PullActions {
    /// Merge and Auto-merge show on an open PR only.
    static func offersMerge(_ pr: PullDetail) -> Bool { pr.state == "open" }

    /// Why Merge is off, in the Mac and web words, or nil when it's on.
    static func mergeBlock(_ pr: PullDetail) -> String? {
        if pr.draft == true { return "Draft PRs can't merge" }
        if pr.mergeable == "conflicting" { return "Resolve the conflicts first" }
        return nil
    }

    /// Why Auto-merge is off, or nil when it's on.
    static func autoBlock(_ pr: PullDetail) -> String? {
        if pr.draft == true { return "Draft PRs can't merge" }
        if pr.autoMerge != nil { return "Auto-merge is already armed" }
        return nil
    }

    static func block(_ ask: MergeAsk, _ pr: PullDetail) -> String? {
        ask == .auto ? autoBlock(pr) : mergeBlock(pr)
    }

    /// The line under the buttons: Merge's reason first, then
    /// Auto-merge's when it differs, so a draft says it once.
    static func blockNote(_ pr: PullDetail) -> String? {
        let reasons = [mergeBlock(pr), autoBlock(pr)].compactMap { $0 }
        let unique = reasons.reduce(into: [String]()) { if !$0.contains($1) { $0.append($1) } }
        return unique.isEmpty ? nil : unique.joined(separator: ". ")
    }

    /// The confirm's body, naming exactly what happens, as the web's.
    static func confirmMessage(_ ask: MergeAsk, _ pr: PullDetail, repo: String,
                               method: MergeMethod) -> String {
        let what = "#\(pr.number) \(pr.title ?? "")".trimmingCharacters(in: .whitespaces)
        let base = pr.base?.isEmpty == false ? pr.base! : "the base branch"
        switch ask {
        case .auto:
            return "Arm auto-merge for \(what) in \(repo) with \(method.title)? GitHub merges it into \(base) once its checks pass."
        case .merge:
            return "Merge \(what) into \(base) of \(repo) with \(method.title)? This happens on GitHub now and can't be undone from here."
        }
    }

    static func confirmButton(_ ask: MergeAsk, _ pr: PullDetail) -> String {
        ask == .auto ? "Arm auto-merge" : "Merge #\(pr.number)"
    }

    /// The GitHub Actions run behind a check row: its `detailsUrl` is
    /// `https://github.com/<o>/<r>/actions/runs/<id>/job/<job>`. Only a
    /// run in `repo` itself counts, since the hub re-runs there; status
    /// contexts and other apps' checks have no run.
    static func runId(_ url: String?, repo: String) -> Int? {
        guard let url, let parsed = URL(string: url),
              parsed.host?.lowercased() == "github.com" else { return nil }
        let parts = parsed.path.split(separator: "/").map(String.init)
        guard parts.count >= 5, parts[2] == "actions", parts[3] == "runs",
              "\(parts[0])/\(parts[1])".lowercased() == repo.lowercased(),
              parts[4].allSatisfy(\.isASCII), let id = Int(parts[4]), id > 0
        else { return nil }
        return id
    }

    /// Whether any check of `run` failed: Re-run failed jobs shows only
    /// then, as on the web's Actions rows.
    static func runFailed(_ run: Int, in checks: [CheckRun], repo: String) -> Bool {
        checks.contains { runId($0.url, repo: repo) == run && $0.state == "failing" }
    }
}

/// The Open-in-session confirm for a PR whose checkout the hub doesn't
/// trust (`checkout_trusted` not true): a fork's branch, unless a
/// trusted author's own fork holds it. The hub starts nothing there
/// without `trust_checkout: true`, which only the confirm's "Open
/// anyway" sends. Pure, so tests can feed it hub rows; the words are
/// the web app's and the Mac's (`GhUI.trustText`, `PrTrust`).
enum PullTrust {
    static let confirmButton = "Open anyway"

    /// The confirm's title: a fork's PR, or one whose source the hub
    /// couldn't tell (unread, or `gh` didn't say where the head lives).
    static func title(_ pr: PullDetail?) -> String {
        pr?.crossRepository == true ? "Open a pull request from a fork?"
            : "Open a pull request SWE couldn't check?"
    }

    /// A PR the hub couldn't read (nil), and a hub too old to say, ask too.
    static func asks(_ pr: PullDetail?) -> Bool { pr?.checkoutTrusted != true }

    /// The confirm's body: where the branch lives, then what `harness`
    /// runs as it starts and on which machine.
    static func message(repo: String, number: Int, pr: PullDetail?, harness: String, machine: String) -> String {
        "\(source(repo: repo, number: number, pr: pr))"
            + " \(harness) runs a checkout's hooks and MCP servers as it starts, on \(machine)."
            + " Open it only if you trust what's in the branch."
    }

    /// Who wrote the PR and whose fork holds its branch; nil is a PR
    /// the hub couldn't read.
    static func source(repo: String, number: Int, pr: PullDetail?) -> String {
        guard let pr else {
            return "SWE couldn't read \(repo)#\(number) to check where its code comes from, so its branch may live in a fork \(repo) doesn't control."
        }
        let lead = login(pr.author).map { "#\(number) is by \($0), and its branch" } ?? "#\(number)'s branch"
        let lives = pr.crossRepository == true ? "lives" : "may live"
        let fork = login(pr.headOwner).map { "\($0)'s fork" } ?? "a fork whose owner SWE can't tell"
        return "\(lead) \(lives) in \(fork), which \(repo) doesn't control."
    }

    /// A GitHub login worth naming: not blank, not the "-" swe writes
    /// for none.
    private static func login(_ value: String?) -> String? {
        guard let value, !value.isEmpty, value != "-" else { return nil }
        return value
    }
}

/// What a launch sheet knows about a pull request's checkout trust, and
/// when it has to read again. Start decides on a read in hand: the
/// detail page's own, or one the sheet fetched as it opened. A launch
/// that fails may be the hub's own check saying no (the open route
/// settles that as a failed launch), so `invalidate` drops the read
/// and the next Start fetches a new one past the hub's cache.
@MainActor @Observable
final class PullTrustRead {
    /// The PR as last read. Nil with `current` set is a PR the hub
    /// couldn't read, which asks.
    private(set) var pr: PullDetail?
    /// Whether `pr` is a read Start may decide on.
    private(set) var current: Bool
    /// Start is waiting on a read.
    private(set) var checking = false
    /// The next read goes past the hub's minute cache.
    private var refresh = false
    /// Bumped by `invalidate`: a read that began before it is not the
    /// fresh one the failure asked for, however late it lands.
    private var epoch = 0

    init(_ known: PullDetail? = nil) {
        pr = known
        current = known != nil
    }

    /// Reads the PR unless a current read is in hand. `fetch` takes
    /// whether to refresh; a read that throws lands as nil. A read
    /// that a failed launch overtook is dropped: the sheet's opening
    /// read can still be in flight when Start's own read has already
    /// led to that failure.
    func load(_ fetch: (Bool) async throws -> PullDetail?) async {
        guard !current else { return }
        let began = epoch
        let read = try? await fetch(refresh)
        guard !Task.isCancelled, began == epoch else { return }
        pr = read
        current = true
    }

    /// A launch failed: nothing read so far, landed or still in
    /// flight, decides the next Start.
    func invalidate() {
        current = false
        refresh = true
        epoch += 1
    }

    /// Whether Start must ask first, reading the PR when nothing
    /// current is in hand. Nil when the wait was cancelled.
    func asks(_ fetch: (Bool) async throws -> PullDetail?) async -> Bool? {
        if !current {
            checking = true
            await load(fetch)
            checking = false
            guard current else { return nil }
        }
        return PullTrust.asks(pr)
    }
}
