import Foundation
import Testing
@testable import SWECore

/// `swe gh pr view --json`'s `pr` for o/a#7, with `extra` fields laid
/// over a fork PR by octocat from octocat's own fork.
private func detail(_ extra: String = "", cross: String = "true") -> String {
    "{\"repo\":\"o/a\",\"number\":7,\"title\":\"Fix\",\"state\":\"open\",\"draft\":false,"
        + "\"author\":\"octocat\",\"head_owner\":\"octocat\",\"branch\":\"fix\",\"base\":\"main\","
        + "\"labels\":[],\"mergeable\":\"mergeable\",\"review_decision\":\"none\",\"checks\":\"passing\","
        + "\"updated_at\":\"2026-10-20T00:00:00Z\",\"url\":\"https://github.com/o/a/pull/7\","
        + "\"cross_repository\":\(cross),\"body\":\"\",\"merge_state\":\"clean\","
        + "\"additions\":1,\"deletions\":0,\"changed_files\":1,\"check_runs\":[],\"reviews\":[],"
        + "\"review_requests\":[],\"auto_merge\":null,\"created_at\":null,\"merged_at\":null"
        + (extra.isEmpty ? "" : ",\(extra)") + "}"
}

private func decodeDetail(_ extra: String = "", cross: String = "true") throws -> GhPrDetail {
    let d = JSONDecoder()
    d.keyDecodingStrategy = .convertFromSnakeCase
    return try d.decode(GhPrDetail.self, from: Data(detail(extra, cross: cross).utf8))
}

private func harness(_ name: String = "claude", display: String = "Claude Code") throws -> Harness {
    let d = JSONDecoder()
    d.keyDecodingStrategy = .convertFromSnakeCase
    return try d.decode(Harness.self, from: Data("""
    {"name": "\(name)", "display_name": "\(display)", "command": "\(name)", "description": "",
     "aliases": [], "tags": [], "state": "active", "installed": true}
    """.utf8))
}

@Suite struct PrTrustTests {
    @Test func onlyAnExplicitTrueSkipsTheConfirm() throws {
        #expect(!PrTrust.asks(try decodeDetail("\"checkout_trusted\":true")))
        #expect(PrTrust.asks(try decodeDetail("\"checkout_trusted\":false")))
        // A swe too old to say, and a PR that could not be read.
        #expect(PrTrust.asks(try decodeDetail()))
        #expect(PrTrust.asks(nil as GhPrDetail?))
        #expect(PrTrust.asks(nil as PrTrust.Source?))
    }

    @Test func theTasksPageNamesTheHubMachine() {
        let fork = PrTrust.Source(author: "octocat", headOwner: "octocat", crossRepository: true, checkoutTrusted: false)
        #expect(PrTrust.message(repo: "o/a", number: 7, source: fork, harness: "Codex", place: .hub("kai-macbook")) ==
            "#7 is by octocat, and its branch lives in octocat's fork, which o/a doesn't control."
            + " Codex runs a checkout's hooks and MCP servers as it starts, on kai-macbook."
            + " Open it only if you trust what's in the branch.")
        #expect(PrTrust.message(repo: "o/a", number: 7, source: nil, harness: "Codex", place: .hub(nil))
            .hasSuffix("Codex runs a checkout's hooks and MCP servers as it starts, on the hub. Open it only if you trust what's in the branch."))
    }

    @Test func theConfirmNamesTheAuthorTheForkAndWhatRuns() throws {
        let ask = PrSessionAsk(repo: "o/a", number: 7, harness: try harness(),
                               pr: try decodeDetail("\"checkout_trusted\":false"))
        #expect(PrTrust.title(ask.pr) == "Open a pull request from a fork?")
        // Unread, or gh didn't say where the head lives.
        #expect(PrTrust.title(nil as GhPrDetail?) == "Open a pull request SWE couldn't check?")
        #expect(PrTrust.title(try decodeDetail(cross: "null")) == "Open a pull request SWE couldn't check?")
        #expect(PrTrust.confirmButton == "Open anyway")
        #expect(PrTrust.message(ask) ==
            "#7 is by octocat, and its branch lives in octocat's fork, which o/a doesn't control."
            + " Claude Code runs a checkout's hooks and MCP servers as it starts, in your terminal on this Mac."
            + " Open it only if you trust what's in the branch.")
    }

    @Test func theSourceLineCoversEveryShapeOfUntrustedPr() {
        func source(author: String? = "alice", owner: String? = "mallory", cross: Bool? = true,
                    read: Bool = true) -> String {
            PrTrust.source(repo: "o/a", number: 7, read
                ? PrTrust.Source(author: author, headOwner: owner, crossRepository: cross, checkoutTrusted: false)
                : nil)
        }
        // A maintainer's PR whose branch sits in someone else's fork.
        #expect(source() == "#7 is by alice, and its branch lives in mallory's fork, which o/a doesn't control.")
        // A deleted fork: gh names no owner.
        #expect(source(owner: "") ==
            "#7 is by alice, and its branch lives in a fork whose owner SWE can't tell, which o/a doesn't control.")
        #expect(source(owner: nil).contains("a fork whose owner SWE can't tell"))
        // gh didn't say whether the head is a fork's.
        #expect(source(cross: nil) ==
            "#7 is by alice, and its branch may live in mallory's fork, which o/a doesn't control.")
        // swe writes "-" for no author.
        #expect(source(author: "-") == "#7's branch lives in mallory's fork, which o/a doesn't control.")
        #expect(source(read: false) ==
            "SWE couldn't read o/a#7 to check where its code comes from, so its branch may live in a fork o/a doesn't control.")
    }
}

@MainActor
@Suite struct PrSessionGateTests {
    private func router(_ replies: [String: String]) -> GitHubModelTests.Router {
        GitHubModelTests.Router(replies.mapValues {
            CommandResult(status: 0, stdout: Data("{\"schema\":1,\"data\":{\($0)}}".utf8), stderr: "")
        })
    }

    private let env = "\"github\":{\"status\":\"ok\",\"login\":\"me\",\"error\":null}"

    private func view(_ extra: String) -> String {
        "\(env),\"repo\":\"o/a\",\"status\":\"ok\",\"pr\":\(detail(extra))"
    }

    @Test func aTrustedPrIsClearedWithNoAsk() async throws {
        let runner = router(["gh pr view 7 --repo=o/a --json": view("\"checkout_trusted\":true")])
        let model = GitHubModel()
        let cleared = await model.prSessionCleared(repo: "o/a", pr: 7, harness: try harness(),
                                                   swe: SweClient(runner: runner))
        #expect(cleared)
        #expect(model.prSessionAsk == nil)
        #expect(model.worktreeBusy.isEmpty)
        // The gate only reads: the checkout is the caller's next step.
        #expect(runner.calls == [["gh", "pr", "view", "7", "--repo=o/a", "--json"]])
    }

    @Test func anUntrustedPrAsksAndMakesNoCheckout() async throws {
        let runner = router(["gh pr view 7 --repo=o/a --json": view("\"checkout_trusted\":false")])
        let model = GitHubModel()
        let codex = try harness("codex", display: "Codex")
        let cleared = await model.prSessionCleared(repo: "o/a", pr: 7, harness: codex,
                                                   swe: SweClient(runner: runner))
        #expect(!cleared)
        let ask = try #require(model.prSessionAsk)
        #expect(ask.repo == "o/a")
        #expect(ask.number == 7)
        #expect(ask.harness == codex)
        #expect(ask.pr?.author == "octocat")
        #expect(ask.pr?.headOwner == "octocat")
        #expect(!runner.calls.contains { $0.contains("worktree") })
        #expect(model.worktreeBusy.isEmpty)
    }

    @Test func aSweTooOldToSayAsks() async throws {
        // No checkout_trusted key at all.
        let runner = router(["gh pr view 7 --repo=o/a --json": view("")])
        let model = GitHubModel()
        let cleared = await model.prSessionCleared(repo: "o/a", pr: 7, harness: try harness(),
                                                   swe: SweClient(runner: runner))
        #expect(!cleared)
        #expect(model.prSessionAsk?.pr != nil)
    }

    @Test func aPrThatCannotBeReadAsks() async throws {
        // gh answered not-found: pr is null. And swe itself failing.
        let missing = router(["gh pr view 7 --repo=o/a --json":
            "\(env),\"repo\":\"o/a\",\"status\":\"not-found\",\"pr\":null,\"error\":\"no pull requests found\""])
        for runner in [missing, router([:])] {
            let model = GitHubModel()
            let cleared = await model.prSessionCleared(repo: "o/a", pr: 7, harness: try harness(),
                                                       swe: SweClient(runner: runner))
            #expect(!cleared)
            let ask = try #require(model.prSessionAsk)
            #expect(ask.pr == nil)
            #expect(PrTrust.message(ask).hasPrefix("SWE couldn't read o/a#7"))
        }
    }
}
