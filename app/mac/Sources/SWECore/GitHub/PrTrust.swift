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

/// The words of the Open-in-session confirm, the web app's and the
/// phone's (`GhUI.trustText` in `pages/github.js`, `PullTrust` on iOS):
/// where the branch lives, then what a harness runs as it starts.
public enum PrTrust {
    public static let title = "Open a pull request from a fork?"
    public static let confirmButton = "Open anyway"

    /// A PR that could not be read asks too.
    public static func asks(_ pr: GhPrDetail?) -> Bool { pr?.checkoutTrusted != true }

    /// The confirm's body. The Mac app types the harness's command into
    /// the user's own terminal, so that is where its hooks would run.
    public static func message(_ ask: PrSessionAsk) -> String {
        "\(source(repo: ask.repo, number: ask.number, author: ask.pr?.author, headOwner: ask.pr?.headOwner, crossRepository: ask.pr?.crossRepository, read: ask.pr != nil))"
            + " \(ask.harness.title) runs a checkout's hooks and MCP servers as it starts, in your terminal on this Mac."
            + " Open it only if you trust what's in the branch."
    }

    /// Who wrote the PR and whose fork holds its branch. `read` false is
    /// a PR swe couldn't read at all.
    public static func source(repo: String, number: Int, author: String?, headOwner: String?,
                              crossRepository: Bool?, read: Bool) -> String {
        guard read else {
            return "SWE couldn't read \(repo)#\(number) to check where its code comes from, so its branch may live in a fork \(repo) doesn't control."
        }
        let lead = login(author).map { "#\(number) is by \($0), and its branch" } ?? "#\(number)'s branch"
        let lives = crossRepository == true ? "lives" : "may live"
        let fork = login(headOwner).map { "\($0)'s fork" } ?? "a fork whose owner SWE can't tell"
        return "\(lead) \(lives) in \(fork), which \(repo) doesn't control."
    }

    /// A GitHub login worth naming: not blank, not the "-" swe writes
    /// for none.
    private static func login(_ value: String?) -> String? {
        guard let value, !value.isEmpty, value != "-" else { return nil }
        return value
    }
}
