import SWECore
import SwiftUI

/// One row in a catalogue sheet's two-column grid, after the "Connect
/// apps" layout the status and provider catalogues share: the entry's
/// mark, its name with a detail line under it, and a trailing Add pill
/// that turns into a quiet done-label ("Added", "Set") once the entry is
/// in place. The whole row is the button, like the provider catalogue's
/// rows always were: Return and Space fire it from the keyboard, and
/// VoiceOver hears one element ("Add Groq", or "Groq, Added").
struct CatalogueRow: View {
    /// The `HarnessIcons` id, or nil when the bundle has no mark; the
    /// square stays so the rows still line up.
    var logo: String?
    /// Drawn in the mark's square when there is no logo; nil leaves the
    /// square empty, as the status and provider catalogues do.
    var letter: String? = nil
    var name: String
    /// The second line: the page's host for a status page, the variable
    /// or vendor for a key.
    var detail: String? = nil
    /// The quiet label shown once the entry is in place.
    var done: String? = nil
    /// A done row still fires its action. The provider catalogue's Set
    /// rows use it — the pick edits the existing key or adds a sibling
    /// variable; the status catalogue leaves it false so a tracked page
    /// can't be added twice.
    var reusable = false
    /// Why the entry has no action, in place of the pill ("Set up by
    /// hand"): the row is then not a button.
    var note: String? = nil
    /// Shown with a spinner while the action runs ("Adding"), for an
    /// action that takes long enough to watch; nil shows the done-label.
    var working: String? = nil
    var actionTitle = "Add"
    /// Awaited, so the row knows when the add is over.
    var action: () async -> Void
    /// Set while the action runs so a slow add can't be double-fired.
    /// Cleared when it returns: `done` takes over if the entry landed,
    /// and a failed add shows its button again instead of "Added".
    @State private var added = false
    @State private var hovering = false
    @FocusState private var focused: Bool

    private var isDone: Bool { done != nil || added }
    private var isActionable: Bool { note == nil && (!isDone || reusable) }

    var body: some View {
        HStack(spacing: 10) {
            Group {
                if let logo {
                    HarnessIcon(harness: logo, size: 16)
                } else if let letter {
                    Text(letter).font(Theme.font(size: 12, weight: .semibold)).foregroundStyle(Theme.textMuted)
                } else {
                    Color.clear
                }
            }
            .frame(width: 16, height: 16)
            VStack(alignment: .leading, spacing: 1) {
                Text(name).font(Theme.rowTitle).foregroundStyle(Theme.textPrimary).lineLimit(1)
                if let detail {
                    Text(detail).font(Theme.caption).foregroundStyle(Theme.textMuted).lineLimit(1)
                }
            }
            Spacer(minLength: 8)
            if added, done == nil, let working {
                HStack(spacing: 6) {
                    ProgressView().controlSize(.small)
                    Text(working).font(Theme.caption).foregroundStyle(Theme.textSecondary)
                }
                .accessibilityHidden(true)
            } else if isDone {
                Label(done ?? "Added", systemImage: "checkmark")
                    .font(Theme.caption).foregroundStyle(Theme.textSecondary)
                    .accessibilityHidden(true)
            } else if let note {
                Text(note).font(Theme.caption).foregroundStyle(Theme.textMuted).lineLimit(1)
                    .accessibilityHidden(true)
            } else {
                // The secondary-button look; the row itself is the button.
                Text(actionTitle)
                    .font(Theme.control).foregroundStyle(Theme.textPrimary)
                    .padding(.horizontal, 10)
                    .frame(height: 26)
                    .background(Theme.secondaryBackground, in: .rect(cornerRadius: Theme.controlRadius))
                    .overlay(RoundedRectangle(cornerRadius: Theme.controlRadius)
                        .strokeBorder(Theme.borderStrong, lineWidth: 1))
                    .accessibilityHidden(true)
            }
        }
        .padding(.horizontal, 10)
        .frame(height: 46)
        .background(hovering && isActionable ? Theme.cardHover : Theme.panel,
                    in: .rect(cornerRadius: Theme.controlRadius))
        .overlay(RoundedRectangle(cornerRadius: Theme.controlRadius)
            .strokeBorder(hovering && isActionable ? Theme.borderHover : Theme.border, lineWidth: 1))
        .contentShape(.rect)
        .onTapGesture { _ = activate() }
        // A done row is no Tab stop; the rest fire on Return and Space,
        // the same keys a card on the page answers.
        .focusable(isActionable)
        .focusEffectDisabled()
        .focused($focused)
        .focusRing(focused, cornerRadius: Theme.controlRadius)
        .onKeyPress(.return) { activate() }
        .onKeyPress(.space) { activate() }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(isDone ? "\(name), \(done ?? "Added")"
                            : note.map { "\(name), \($0)" } ?? "\(actionTitle) \(name)")
        .accessibilityAddTraits(isActionable ? .isButton : [])
        .accessibilityAction(.default) { _ = activate() }
        // Both lines clamp to one line of width; the tip keeps the full
        // name and detail readable ("Atlas Cloud Coding Plan",
        // "HUGGINGFACE_HUB_TOKEN, HF_TOKEN").
        .hoverTip(detail ?? name, title: detail == nil ? nil : name,
                  replacesLabel: false, pinsOnClick: false)
        .animation(.easeOut(duration: Theme.fadeDuration), value: hovering)
        .onHover { hovering = $0 }
    }

    private func activate() -> KeyPress.Result {
        guard isActionable, !added else { return .ignored }
        added = true
        Task {
            await action()
            added = false
        }
        return .handled
    }
}

/// A small icon-only action at the end of a ruled catalogue row, such as
/// Install (a download arrow) or Connect (a plug) in the gateway pane. It
/// never stands without a name: `help` is the hover tip and `label` is what
/// VoiceOver says. The action is awaited: while it runs the icon gives way
/// to a spinner and `working` ("Adding"), and a second press is ignored.
struct RowIconButton: View {
    var systemImage: String
    /// What VoiceOver says: "Install Notion".
    var label: String
    /// The hover tip: what the button does, in a sentence.
    var help: String
    /// Shown beside the spinner while the action runs.
    var working = "Adding"
    /// Waits, with this as its hover tip, while something else runs.
    var waits: String? = nil
    /// The caller is running the action already, started elsewhere: the
    /// spinner shows as it does for a press.
    var busy = false
    var action: () async -> Void

    @State private var pressed = false
    @State private var hovering = false
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    static let size: CGFloat = 28

    private var running: Bool { pressed || busy }

    var body: some View {
        Group {
            if running {
                HStack(spacing: 6) {
                    ProgressView().controlSize(.small)
                    Text(working).font(Theme.caption).foregroundStyle(Theme.textSecondary)
                }
                .accessibilityElement(children: .ignore)
                .accessibilityLabel("\(working), \(label)")
                .transition(.opacity)
            } else {
                Button {
                    guard !running, waits == nil else { return }
                    pressed = true
                    Task {
                        await action()
                        pressed = false
                    }
                } label: {
                    Image(systemName: systemImage)
                        .font(Theme.font(size: 13, weight: .medium))
                        .foregroundStyle(hovering && waits == nil ? Theme.textStrong : Theme.textPrimary)
                        .frame(width: Self.size, height: Self.size)
                        .background(hovering && waits == nil ? Theme.hover : Theme.secondaryBackground,
                                    in: .rect(cornerRadius: Theme.controlRadius))
                        .overlay(RoundedRectangle(cornerRadius: Theme.controlRadius)
                            .strokeBorder(Theme.borderStrong, lineWidth: 1))
                        .opacity(waits == nil ? 1 : 0.45)
                        .contentShape(.rect(cornerRadius: Theme.controlRadius))
                }
                .buttonStyle(.plain)
                .focusRing(cornerRadius: Theme.controlRadius)
                .onHover { hovering = $0 }
                .help(waits ?? help)
                .accessibilityLabel(label)
                .accessibilityHint(waits ?? help)
                .transition(.opacity)
            }
        }
        .animation(reduceMotion ? nil : .easeOut(duration: Theme.fadeDuration), value: running)
        .animation(reduceMotion ? nil : .easeOut(duration: Theme.fadeDuration), value: hovering)
    }
}
