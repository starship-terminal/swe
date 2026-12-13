import Foundation

/// An Open in session held for the user's word: the PR's checkout is
/// one swe doesn't trust (`checkout_trusted` not true), so nothing is
/// checked out and no terminal opens until "Open anyway".
public struct PrSessionAsk: Identifiable, Equatable, Sendable {
    public var id: String { "\(repo)#\(number)" }
    public let repo: String
    public let number: Int
    public let harness: Harness
    /// The PR as `swe gh pr view` read it; nil when the read failed.
    public let pr: GhPrDetail?

    public init(repo: String, number: Int, harness: Harness, pr: GhPrDetail?) {
        self.repo = repo
        self.number = number
        self.harness = harness
        self.pr = pr
    }
}

/// The Open-in-session confirm for a PR whose checkout isn't trusted: a
/// fork's branch, unless a trusted author's own fork holds it. The rule
/// is swe's (`github/pulls.checkout_trusted`); this only reads its
/// answer and words the question. The words are the web app's and the
/// phone's (`GhUI.trustText` in `pages/github.js`, `PullTrust` on iOS):
/// where the branch lives, then what a harness runs as it starts.
public enum PrTrust {
    /// What the confirm reads off a PR, from `swe gh pr view --json`
    /// (the Repositories page) or the hub's `GET /v1/pulls/<o>/<r>/<n>`
    /// (the Tasks page).
    public struct Source: Decodable, Equatable, Sendable {
        public let author: String?
        public let headOwner: String?
        public let crossRepository: Bool?
        public let checkoutTrusted: Bool?

        public init(author: String?, headOwner: String?, crossRepository: Bool?, checkoutTrusted: Bool?) {
            self.author = author
            self.headOwner = headOwner
            self.crossRepository = crossRepository
            self.checkoutTrusted = checkoutTrusted
        }

        public init(_ pr: GhPrDetail) {
            self.init(author: pr.author, headOwner: pr.headOwner,
                      crossRepository: pr.crossRepository, checkoutTrusted: pr.checkoutTrusted)
        }
    }

    /// Where the harness would start.
    public enum Place: Equatable, Sendable {
        /// The Repositories page types the command into the user's own
        /// terminal on this Mac.
        case terminal
        /// The Tasks page asks the hub, which runs it under tmux there.
        case hub(String?)

        var words: String {
            switch self {
            case .terminal: "in your terminal on this Mac"
            case .hub(let machine): "on \(machine ?? "the hub")"
            }
        }
    }

    public static let confirmButton = "Open anyway"

    /// Only an explicit true skips the confirm: false, a swe or hub too
    /// old to say, and a PR that could not be read (nil) all ask.
    public static func asks(_ source: Source?) -> Bool { source?.checkoutTrusted != true }
    public static func asks(_ pr: GhPrDetail?) -> Bool { asks(pr.map(Source.init)) }

    /// The confirm's title: a fork's PR, or one whose source swe
    /// couldn't tell (unread, or `gh` didn't say where the head lives).
    public static func title(_ source: Source?) -> String {
        source?.crossRepository == true ? "Open a pull request from a fork?"
            : "Open a pull request SWE couldn't check?"
    }
    public static func title(_ pr: GhPrDetail?) -> String { title(pr.map(Source.init)) }

    /// The confirm's body: the source line, what `harness` runs as it
    /// starts and where, then the advice.
    public static func message(repo: String, number: Int, source: Source?, harness: String, place: Place) -> String {
        "\(self.source(repo: repo, number: number, source))"
            + " \(harness) runs a checkout's hooks and MCP servers as it starts, \(place.words)."
            + " Open it only if you trust what's in the branch."
    }

    /// The Repositories page's confirm.
    public static func message(_ ask: PrSessionAsk) -> String {
        message(repo: ask.repo, number: ask.number, source: ask.pr.map(Source.init),
                harness: ask.harness.title, place: .terminal)
    }

    /// Who wrote the PR and whose fork holds its branch; nil is a PR
    /// that couldn't be read at all.
    public static func source(repo: String, number: Int, _ source: Source?) -> String {
        guard let source else {
            return "SWE couldn't read \(repo)#\(number) to check where its code comes from, so its branch may live in a fork \(repo) doesn't control."
        }
        let lead = login(source.author).map { "#\(number) is by \($0), and its branch" } ?? "#\(number)'s branch"
        let lives = source.crossRepository == true ? "lives" : "may live"
        let fork = login(source.headOwner).map { "\($0)'s fork" } ?? "a fork whose owner SWE can't tell"
        return "\(lead) \(lives) in \(fork), which \(repo) doesn't control."
    }

    /// A GitHub login worth naming: not blank, not the "-" swe writes
    /// for none.
    private static func login(_ value: String?) -> String? {
        guard let value, !value.isEmpty, value != "-" else { return nil }
        return value
    }
}

/// `GET /v1/pulls/<o>/<r>/<n>`, read only for the confirm: `pr` is null
/// when `gh` couldn't read the PR.
struct HubPullTrustReply: Decodable {
    let pr: PrTrust.Source?
}
