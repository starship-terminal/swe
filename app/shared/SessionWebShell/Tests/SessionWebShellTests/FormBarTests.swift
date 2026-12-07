import Testing
@testable import SessionWebShell

/// The form bar choice and the hardware keyboard layout (G18). The swap
/// itself needs UIKit; the iPhone app's `SessionWebTests` runs it on a
/// real web view in the simulator.
@Suite struct FormBarTests {
    @Test func theBarGoesWhenTheRuntimeOffersEverything() {
        #expect(FormBarPlan.decide(keep: false, contentViewClass: "WKContentView", answersAccessoryView: true,
                                   madeSubclass: true) == .removed)
        // WebKit has shipped subclasses of its content view before.
        #expect(FormBarPlan.decide(keep: false, contentViewClass: "WKContentViewSomething",
                                   answersAccessoryView: true, madeSubclass: true) == .removed)
        // Already swapped (a second controller on the same view).
        #expect(FormBarPlan.decide(keep: false, contentViewClass: "SWEShellNoFormBar_WKContentView",
                                   answersAccessoryView: true, madeSubclass: true) == .removed)
    }

    @Test func everyMissingPieceKeepsTheBar() {
        #expect(FormBarPlan.decide(keep: true, contentViewClass: "WKContentView", answersAccessoryView: true,
                                   madeSubclass: true) == .kept(.asked))
        #expect(FormBarPlan.decide(keep: false, contentViewClass: nil, answersAccessoryView: true,
                                   madeSubclass: true) == .kept(.noContentView))
        // A content view WebKit renamed is not swapped, even if it answers.
        #expect(FormBarPlan.decide(keep: false, contentViewClass: "WKCompositingView", answersAccessoryView: true,
                                   madeSubclass: true) == .kept(.noContentView))
        #expect(FormBarPlan.decide(keep: false, contentViewClass: "WKContentView", answersAccessoryView: false,
                                   madeSubclass: true) == .kept(.noAccessoryView))
        #expect(FormBarPlan.decide(keep: false, contentViewClass: "WKContentView", answersAccessoryView: true,
                                   madeSubclass: false) == .kept(.noSubclass))
    }

    @Test func aHardwareKeyboardReservesTheBarOnlyWhenItStays() {
        // Gone: nothing covers the page, the composer keeps the safe area.
        #expect(KeyboardInset.reserved(formBar: .removed, barHeight: 44, safeBottom: 34) == 0)
        // Kept: the bar and the safe area under it.
        #expect(KeyboardInset.reserved(formBar: .kept(.noSubclass), barHeight: 50, safeBottom: 34) == 84)
        // Kept but not measured yet: the usual bar height.
        #expect(KeyboardInset.reserved(formBar: .kept(.asked), barHeight: nil, safeBottom: 34)
            == KeyboardInset.assumedBarHeight + 34)
        #expect(KeyboardInset.reserved(formBar: .kept(.asked), barHeight: 0, safeBottom: -3)
            == KeyboardInset.assumedBarHeight)
    }

    @Test func theFocusScriptPostsOnlyForTextFields() {
        let script = ShellScript.focusWatch
        #expect(script.contains("window.webkit.messageHandlers.\(ShellScript.focusHandlerName).postMessage"))
        #expect(script.contains("'focusin'") && script.contains("'focusout'"))
        #expect(script.contains("TEXTAREA") && script.contains("isContentEditable"))
    }

    @Test func theZoomScriptCapsTheScaleAtOne() {
        #expect(ShellScript.fixedZoom.contains("maximum-scale=1"))
        #expect(ShellScript.fixedZoom.contains("DOMContentLoaded"))
    }
}
