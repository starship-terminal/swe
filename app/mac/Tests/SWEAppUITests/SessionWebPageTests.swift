import AppKit
import Observation
import SessionWebShell
import SwiftUI
import Testing
import WebKit
@testable import SWEApp
import SWECore

/// `SessionWebPage` in a real window: closing it must release its model, web
/// view and WebContent process. A bridge closure that held the page (whose
/// state holds the model) kept them alive and streaming with the token
/// (found in review of PR 2023). The model here points at a closed port, so
/// nothing real is read or reached.
@Suite @MainActor struct SessionWebPageTests {
    @Observable final class Box { var show = true }

    struct Host: View {
        var box: Box
        var makeModel: @MainActor () -> SessionWebModel

        var body: some View {
            if box.show {
                SessionWebPage(
                    row: SessionsModel.Row(session: SessionInfo(id: "abc", harness: "claude", agent: "claude", cwd: nil,
                                                                title: "t", titleSource: nil, lastActiveAt: .now,
                                                                status: nil, resume: nil), usage: nil),
                    title: "t", onBack: {}, onDetails: {}, onOldChat: {}, onOpenSession: { _ in },
                    makeModel: makeModel)
            } else {
                Text("gone")
            }
        }
    }

    static func webViews(in view: NSView) -> [WKWebView] {
        (view as? WKWebView).map { [$0] } ?? view.subviews.flatMap { webViews(in: $0) }
    }

    func settle(_ seconds: Double) {
        RunLoop.current.run(until: Date().addingTimeInterval(seconds))
    }

    @Test func closingThePageReleasesItsWebViewAndModel() {
        _ = NSApplication.shared
        let box = Box()
        weak var made: SessionWebModel?
        let host = Host(box: box) {
            // Port 9 on loopback: nothing listens, the load fails at once.
            let model = SessionWebModel(endpointID: "local", dataStoreID: UUID(), cache: nil,
                                        dataStore: { _ in .nonPersistent() }) {
                .hub(origin: URL(string: "http://127.0.0.1:9")!, credential: "test-only")
            }
            made = model
            return model
        }
        let window = OffscreenWindow(size: CGSize(width: 900, height: 700), styleMask: [.titled])
        window.isReleasedWhenClosed = false
        window.contentView = NSHostingView(rootView: host)
        window.orderFront(nil)
        defer { window.orderOut(nil) }
        settle(1.5)
        weak var web: WKWebView?
        autoreleasepool { web = Self.webViews(in: window.contentView!).first }
        #expect(web != nil, "the page never showed its web view")
        #expect(made != nil)

        box.show = false
        settle(2.0)
        autoreleasepool { settle(0.5) }
        #expect(web == nil, "the closed page's web view is still alive")
        #expect(made == nil, "the closed page's model is still alive")
    }
}
