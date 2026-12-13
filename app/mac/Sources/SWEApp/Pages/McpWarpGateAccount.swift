import AppKit
import SWECore
import SwiftUI

// The service sheet's Account section, for a service warp-gate signs in
// to (G37): the sign-in as the last list read says, or the run going on,
// step by step, with the browser's clock. Drawn from `WarpGateAccount`
// alone, so each state can be laid out without an swe.

struct WarpGateAccountSection: View {
    var account: WarpGateAccount
    /// A sign-in's process is still running (another service's, or this
    /// one's, ending after its state line): Sign in and Try again wait.
    var waiting = false
    var action: (WarpGateAccount.Button) -> Void

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    private var motion: Animation? { reduceMotion ? nil : .easeOut(duration: Theme.fadeDuration) }

    private var running: WarpGateSignInRun? {
        if case .running(let run) = account { return run }
        return nil
    }

    private var headlineColor: Color {
        switch account.tone {
        case .success: Theme.success
        case .warning: Theme.warningText
        case .danger: Theme.dangerText
        case .neutral: Theme.textPrimary
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Account").font(Theme.cardTitle).foregroundStyle(Theme.textPrimary)
            VStack(alignment: .leading, spacing: 10) {
                HStack(alignment: .center, spacing: 10) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(account.headline)
                            .font(Theme.rowTitle).foregroundStyle(headlineColor)
                            .contentTransition(reduceMotion ? .identity : .opacity)
                        if let detail = account.detail() {
                            Text(detail)
                                .font(Theme.caption)
                                .foregroundStyle(account.tone == .danger ? Theme.dangerText : Theme.textSecondary)
                                .fixedSize(horizontal: false, vertical: true)
                                .textSelection(.enabled)
                        }
                    }
                    Spacer(minLength: 8)
                    if running != nil { ProgressView().controlSize(.small) }
                    ForEach(account.buttons, id: \.self) { button in
                        Button(title(button)) { action(button) }
                            .secondaryButton()
                            .disabled(disabled(button))
                    }
                }
                if !account.steps.isEmpty {
                    Divider().overlay(Theme.rowDivider)
                    steps
                }
            }
            .padding(12)
            .background(Theme.subtle, in: .rect(cornerRadius: Theme.blockRadius))
            .overlay(RoundedRectangle(cornerRadius: Theme.blockRadius).strokeBorder(Theme.border, lineWidth: 1))
            Text(WarpGateAccount.caption)
                .font(Theme.caption).foregroundStyle(Theme.textMuted)
                .fixedSize(horizontal: false, vertical: true)
        }
        .animation(motion, value: account)
    }

    private func title(_ button: WarpGateAccount.Button) -> String {
        button == .cancel && running?.cancelling == true ? "Stopping…" : button.title
    }

    private func disabled(_ button: WarpGateAccount.Button) -> Bool {
        switch button {
        case .cancel: running?.cancelling == true
        // The attempt is ending: its page is no use any more.
        case .openPage: running?.url == nil || running?.cancelling == true
        case .signIn, .signInAgain, .signOut, .tryAgain: waiting
        }
    }

    private var steps: some View {
        VStack(alignment: .leading, spacing: 6) {
            ForEach(account.steps) { step in
                VStack(alignment: .leading, spacing: 2) {
                    HStack(alignment: .firstTextBaseline, spacing: 8) {
                        Text("\(step.n).").font(Theme.caption).foregroundStyle(Theme.textMuted).monospacedDigit()
                            .frame(width: 18, alignment: .trailing)
                        Text(step.title).font(Theme.bodySmall)
                            .foregroundStyle(step.status == .pending ? Theme.textMuted : Theme.textPrimary)
                        Spacer(minLength: 8)
                        if step.id == "browser", let run = running, run.browserWaiting {
                            TimelineView(.periodic(from: .now, by: 1)) { context in
                                if let left = run.secondsLeft() {
                                    Text(WarpGateSignInRun.clock(left))
                                        .font(Theme.caption).foregroundStyle(Theme.textSecondary).monospacedDigit()
                                }
                            }
                        }
                        if let arrow = step.status.arrow {
                            HStack(spacing: 6) {
                                StateArrow(kind: arrow)
                                Text(step.status.word).font(Theme.caption).foregroundStyle(Theme.textSecondary)
                            }
                            .transition(.opacity)
                        }
                    }
                    if let detail = step.detail, !detail.isEmpty {
                        Text(detail)
                            .font(Theme.caption)
                            .foregroundStyle(step.status == .failed ? Theme.dangerText : Theme.textMuted)
                            .fixedSize(horizontal: false, vertical: true)
                            .padding(.leading, 26)
                            .textSelection(.enabled)
                    }
                }
                .accessibilityElement(children: .combine)
            }
        }
    }
}

/// Debug builds only: `SWE_WG_STATE` opens the Warp-Gate view already in
/// a state, so each can be captured from a debug build without clicking.
/// A comma-separated list of:
///
/// - `filter:<any|browser|key|none>`: the Sign-in dropdown's pick;
/// - `sheet:<id>`: that service's sheet;
/// - `signin:<id>`: that service's sheet, running its sign-in;
/// - `cancel`: with `signin`, Cancel once the browser step waits;
/// - `tools`: the sheet's Reads and Writes rows open;
/// - `bottom`: the sheet scrolled to its end;
/// - `query:<text>`: the search field's text;
/// - `mode`: the mode sheet;
/// - `unfold:local|remote|own`: those sections unfolded (own is Own copies);
/// - `add:<id>|<id>`: Install or Connect pressed on those catalogue
///   entries, so an add can be captured while it runs and after it failed.
///
/// A release build ignores it.
enum WarpGateDebug {
    static var parts: [String: String] {
        #if DEBUG
        let raw = ProcessInfo.processInfo.environment["SWE_WG_STATE"] ?? ""
        var parts: [String: String] = [:]
        for piece in raw.split(separator: ",") {
            let pair = piece.split(separator: ":", maxSplits: 1, omittingEmptySubsequences: false).map(String.init)
            guard let key = pair.first, !key.isEmpty else { continue }
            parts[key] = pair.count > 1 ? pair[1] : ""
        }
        return parts
        #else
        return [:]
        #endif
    }

    static var filter: WarpGateSignInFilter? { parts["filter"].flatMap(WarpGateSignInFilter.init(rawValue:)) }

    /// The service whose sheet opens, and whether its sign-in runs.
    static var sheet: (id: String, signIn: Bool)? {
        if let id = parts["signin"] { return (id, true) }
        return parts["sheet"].map { ($0, false) }
    }

    static var openToolKinds: Set<WarpGateToolKind> {
        parts["tools"] == nil ? [] : [.reads, .writes]
    }

    static var scrollsToBottom: Bool { parts["bottom"] != nil }

    static var query: String? { parts["query"] }

    static var unfolds: Set<WarpGateSide> {
        Set((parts["unfold"] ?? "").split(separator: "|").compactMap { WarpGateSide(rawValue: String($0)) })
    }

    static var unfoldsOwnCopies: Bool { (parts["unfold"] ?? "").split(separator: "|").contains("own") }

    static var opensModeSheet: Bool { parts["mode"] != nil }

    /// The catalogue entries whose add starts by itself.
    static var adds: [String] {
        parts["add"].map { $0.split(separator: "|").map(String.init) } ?? []
    }

    /// With `cancel`, presses Cancel once the browser step waits.
    @MainActor static func signInStarted(_ id: String, model: WarpGateModel) {
        guard parts["cancel"] != nil, sheet?.id == id else { return }
        Task { @MainActor in
            for _ in 0..<600 {
                if model.signIns[id]?.browserWaiting == true {
                    try? await Task.sleep(for: .seconds(1))
                    model.cancelSignIn(id)
                    return
                }
                try? await Task.sleep(for: .milliseconds(50))
            }
        }
    }
}

/// Debug builds only: scrolls the sheet card's scroll view to its end
/// once it is laid out (`SWE_WG_STATE=bottom`).
struct WarpGateDebugScroll: NSViewRepresentable {
    func makeNSView(context: Context) -> NSView {
        let view = NSView()
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) {
            guard let scroll = view.enclosingScrollView, let document = scroll.documentView else { return }
            document.scroll(NSPoint(x: 0, y: document.isFlipped ? document.bounds.height : 0))
        }
        return view
    }

    func updateNSView(_ nsView: NSView, context: Context) {}
}
