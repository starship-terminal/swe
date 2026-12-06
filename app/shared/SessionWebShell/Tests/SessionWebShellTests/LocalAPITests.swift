import Foundation
import Testing
@testable import SessionWebShell

/// `local.json` as `swe/remote/agent.py` writes it (`LocalApi.start`,
/// `local_token`), and every way it can be wrong.
@Suite struct LocalAPITests {
    static let token = String(repeating: "ab", count: 32)

    func parse(_ json: String) -> LocalAPI.Reading { LocalAPI.parse(Data(json.utf8)) }

    @Test func readsWhatSweWrites() {
        let reading = parse(#"{"token": "\#(Self.token)", "url": "http://127.0.0.1:8476", "port": 8476, "pid": 4242}"#)
        guard case .ready(let api) = reading else { Issue.record("\(reading)"); return }
        #expect(api.origin.absoluteString == "http://127.0.0.1:8476")
        #expect(api.token == Self.token)
        #expect(api.pid == 4242)
        #expect(reading.target == .hub(origin: URL(string: "http://127.0.0.1:8476")!, credential: Self.token))
    }

    @Test func thePortComesFromTheFileNeverAGuess() {
        // remote.local_port moved it (8478 is taken on Kai's Mac): the url wins.
        guard case .ready(let api) = parse(#"{"token": "\#(Self.token)", "url": "http://127.0.0.1:9123", "port": 8476}"#)
        else { Issue.record("not ready"); return }
        #expect(api.origin.port == 9123)
    }

    @Test func aTokenWithNoAddressMeansThePortWasTaken() {
        #expect(parse(#"{"token": "\#(Self.token)"}"#) == .notBound)
        #expect(parse(#"{"token": "\#(Self.token)", "pid": 12}"#).target == .unavailable(.notBound))
    }

    @Test func onlyLoopbackHTTPWithAPortIsAccepted() {
        for url in ["http://localhost:8476", "http://[::1]:8476", "http://127.0.0.1:8476/"] {
            if case .ready = parse(#"{"token": "\#(Self.token)", "url": "\#(url)"}"#) {} else {
                Issue.record("refused \(url)")
            }
        }
        for url in ["https://127.0.0.1:8476", "http://10.0.0.2:8476", "http://example.com:8476",
                    "http://127.0.0.1", "http://127.0.0.1:0", "http://u:p@127.0.0.1:8476",
                    "http://127.0.0.1:8476/v1", "http://127.0.0.1:8476?x=1", "http://127.0.0.2:8476",
                    "http://127.0.0.1.evil.example:8476", "file:///tmp/x", ""] {
            #expect(parse(#"{"token": "\#(Self.token)", "url": "\#(url)"}"#) == .invalid, "\(url)")
        }
        #expect(parse(#"{"token": "\#(Self.token)", "url": 8476}"#) == .invalid)
    }

    @Test func aTokenThatCouldSplitAHeaderIsRefused() {
        for token in ["", "has space", "line\\r\\nX-Evil: 1", "tab\\tin", "caf\\u00e9",
                      String(repeating: "a", count: 513)] {
            #expect(parse(#"{"token": "\#(token)", "url": "http://127.0.0.1:8476"}"#) == .invalid, "\(token)")
        }
        #expect(parse(#"{"url": "http://127.0.0.1:8476"}"#) == .invalid)
        #expect(parse(#"{"token": 12, "url": "http://127.0.0.1:8476"}"#) == .invalid)
        #expect(parse("not json") == .invalid)
        #expect(parse("[]") == .invalid)
    }

    @Test func theFileLivesUnderTheHome() {
        let home = URL(fileURLWithPath: "/Users/someone")
        #expect(LocalAPI.file(home: home).path == "/Users/someone/.swe/data/remote/local.json")
    }

    @MainActor @Test func theReaderFollowsTheFileAsItChanges() throws {
        let dir = FileManager.default.temporaryDirectory.appending(path: "local-api-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: dir) }
        let home = dir
        let file = LocalAPI.file(home: home)
        let reader = LocalAPIFile(home: home)
        #expect(reader.read() == .missing)
        #expect(LocalAPI.read(file) == .missing)

        try FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
        try Data(#"{"token": "\#(Self.token)"}"#.utf8).write(to: file, options: .atomic)
        #expect(reader.read() == .notBound)

        // swe rewrites it atomically once the port is bound: a new inode.
        try Data(#"{"token": "\#(Self.token)", "url": "http://127.0.0.1:8476"}"#.utf8).write(to: file, options: .atomic)
        guard case .ready(let first) = reader.read() else { Issue.record("not ready"); return }

        // A new token (the file was removed and the hub made another).
        let other = String(repeating: "cd", count: 32)
        try Data(#"{"token": "\#(other)", "url": "http://127.0.0.1:8476"}"#.utf8).write(to: file, options: .atomic)
        guard case .ready(let second) = reader.read() else { Issue.record("not ready"); return }
        #expect(first.token == Self.token)
        #expect(second.token == other)

        try Data("{".utf8).write(to: file, options: .atomic)
        #expect(reader.read() == .invalid)
        try FileManager.default.removeItem(at: file)
        #expect(reader.read() == .missing)
    }
}
