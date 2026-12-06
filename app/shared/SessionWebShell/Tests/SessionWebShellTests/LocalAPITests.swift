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
        for url in ["http://localhost:8476", "http://127.0.0.1:8476/"] {
            if case .ready = parse(#"{"token": "\#(Self.token)", "url": "\#(url)"}"#) {} else {
                Issue.record("refused \(url)")
            }
        }
        // [::1] too: swe binds 127.0.0.1, and HubEndpoint cannot pin an IPv6
        // literal, so accepting it would only end on "can't read" later.
        for url in ["http://[::1]:8476", "https://127.0.0.1:8476", "http://10.0.0.2:8476", "http://example.com:8476",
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

    func write(_ json: String, to file: URL) throws {
        try FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
        try Data(json.utf8).write(to: file, options: .atomic)
    }

    func tempHome() -> URL {
        FileManager.default.temporaryDirectory.appending(path: "local-api-\(UUID().uuidString)")
    }

    @MainActor @Test func theReaderFollowsTheFileAsItChanges() async throws {
        let hub = TinyHub { _ in .json("{}") }
        try await hub.start()
        defer { hub.stop() }
        let home = tempHome()
        defer { try? FileManager.default.removeItem(at: home) }
        let file = LocalAPI.file(home: home)
        let reader = LocalAPIFile(home: home)
        let me = getpid()
        #expect(reader.read() == .missing)
        #expect(LocalAPI.read(file) == .missing)

        try write(#"{"token": "\#(Self.token)"}"#, to: file)
        #expect(reader.read() == .notBound)

        // swe rewrites it atomically once the port is bound: a new inode.
        // This test process is the "swe": it is alive, ours, and listening.
        try write(#"{"token": "\#(Self.token)", "url": "\#(hub.origin.absoluteString)", "pid": \#(me)}"#, to: file)
        guard case .ready(let first) = reader.read() else { Issue.record("not ready"); return }

        // A new token (the file was removed and the hub made another).
        let other = String(repeating: "cd", count: 32)
        try write(#"{"token": "\#(other)", "url": "\#(hub.origin.absoluteString)", "pid": \#(me)}"#, to: file)
        guard case .ready(let second) = reader.read() else { Issue.record("not ready"); return }
        #expect(first.token == Self.token)
        #expect(second.token == other)

        // The listener goes away while the file stays: stopped, at once.
        hub.stop()
        try? await Task.sleep(for: .milliseconds(100))
        #expect(reader.read() == .stopped)

        try write("{", to: file)
        #expect(reader.read() == .invalid)
        try FileManager.default.removeItem(at: file)
        #expect(reader.read() == .missing)
    }

    @MainActor @Test func aRecordWhoseProcessIsNotSwesSendsNothing() async throws {
        let hub = TinyHub { _ in .json("{}") }
        try await hub.start()
        defer { hub.stop() }
        let home = tempHome()
        defer { try? FileManager.default.removeItem(at: home) }
        let file = LocalAPI.file(home: home)
        let url = hub.origin.absoluteString
        // No such process; root's launchd; no pid at all; this process, but
        // a port nothing here listens on.
        for (pid, port) in [("999999", hub.port), ("1", hub.port), (nil, hub.port), ("\(getpid())", UInt16(9))] {
            let address = port == hub.port ? url : "http://127.0.0.1:\(port)"
            let pidField = pid.map { #", "pid": \#($0)"# } ?? ""
            try write(#"{"token": "\#(Self.token)", "url": "\#(address)"\#(pidField)}"#, to: file)
            let reading = LocalAPIFile(home: home).read()
            #expect(reading == .stopped, "pid \(pid ?? "none") port \(port)")
            #expect(reading.target == .unavailable(.stopped))
        }
        #expect(LocalAPIProcess.check(pid: 999999, port: 1, scanSockets: true) == .gone)
        #expect(LocalAPIProcess.check(pid: 1, port: 1, scanSockets: true) == .notOurs)
        #expect(LocalAPIProcess.check(pid: getpid(), port: Int(hub.port), scanSockets: true) == .serving)
        #expect(LocalAPIProcess.check(pid: getpid(), port: 9, scanSockets: true) == .notListening)
    }

    /// `python3 -m http.server` on `port`, in its own process.
    func pythonListener(port: Int) async throws -> Process {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/env")
        p.arguments = ["python3", "-m", "http.server", "--bind", "127.0.0.1", String(port)]
        p.standardOutput = FileHandle.nullDevice
        p.standardError = FileHandle.nullDevice
        try p.run()
        for _ in 0..<100 {
            if LocalAPIProcess.listens(pid: p.processIdentifier, port: port) { return p }
            try? await Task.sleep(for: .milliseconds(50))
        }
        Issue.record("python never listened")
        return p
    }

    @MainActor @Test func theSocketIsCheckedOnEveryRead() async throws {
        // No verdict is kept between reads: the moment the recorded process
        // stops listening, and another process takes the port, the next
        // read says stopped (found in review: a 2 s cache let the token out).
        let mine = TinyHub { _ in .json("{}") }
        try await mine.start()
        let port = Int(mine.port)
        let home = tempHome()
        defer { try? FileManager.default.removeItem(at: home) }
        try write(#"{"token": "\#(Self.token)", "url": "http://127.0.0.1:\#(port)", "pid": \#(getpid())}"#,
                  to: LocalAPI.file(home: home))
        let reader = LocalAPIFile(home: home)
        var scans = 0
        reader.check = { pid, port in
            scans += 1
            return LocalAPIProcess.check(pid: pid, port: port, scanSockets: true)
        }
        for _ in 0..<5 { if case .ready = reader.read() {} else { Issue.record("not ready") } }
        #expect(scans == 5)
        mine.stop()
        let other = try await pythonListener(port: port)
        defer { other.terminate() }
        #expect(reader.read() == .stopped, "the port is another process's now")
        #expect(LocalAPIProcess.check(pid: other.processIdentifier, port: port, scanSockets: true) == .serving)
    }
}
