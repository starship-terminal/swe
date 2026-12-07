import Foundation
import Testing
import WebKit
@testable import SessionWebShell

/// G18's review fixes: a model the host is done with lets its web view go,
/// a screen that comes back does not reload a page that is up, and erasing
/// a cache folder waits for the writes already queued for it.
extension MainQueueSuites {
@MainActor
@Suite(.timeLimit(.minutes(1)))
struct ReleaseAndEraseTests {
    /// A hub nobody listens on: the model makes a controller and starts
    /// a load, which is all these tests need.
    func model() -> SessionWebModel {
        SessionWebModel(endpointID: "hub", dataStoreID: UUID(), cache: nil,
                        dataStore: { _ in .nonPersistent() }) {
            .hub(origin: URL(string: "http://127.0.0.1:9")!, credential: "sk-test")
        }
    }

    @Test func releaseDropsTheControllerAndShutsItsGate() {
        let model = model()
        model.open(key: "claude:a")
        let controller = try! #require(model.controller)
        model.release()
        #expect(model.controller == nil)
        #expect(model.phase == .loading)
        #expect(controller.onEvent == nil)
        #expect(controller.handler.reachable?() == false)
        // Open again: a fresh controller.
        model.open(key: "claude:a")
        #expect(model.controller != nil)
        #expect(model.controller !== controller)
        model.stop()
    }

    @Test func resumeOpensWhenNothingIsUpOrTheSessionChanged() {
        let model = model()
        model.resume(key: "claude:a")
        #expect(model.key == "claude:a")
        #expect(model.controller != nil)
        model.stop()
        model.resume(key: "claude:b")
        #expect(model.key == "claude:b")
        model.stop()
    }

    @Test func eraseRunsAfterTheWritesAlreadyQueued() async throws {
        let folder = FileManager.default.temporaryDirectory
            .appendingPathComponent("erase-\(UUID().uuidString)", isDirectory: true)
        let cache = DiskShellCache(directory: folder)
        for n in 0..<20 {
            cache.store(CachedResponse(status: 200, headers: [:], body: Data(repeating: 1, count: 4096)),
                        for: "/session/file\(n).js")
        }
        await DiskShellCache.erase(directory: folder)
        cache.flush()
        #expect(!FileManager.default.fileExists(atPath: folder.path))
    }
}
}
