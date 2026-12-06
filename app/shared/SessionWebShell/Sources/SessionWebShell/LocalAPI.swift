import Foundation

/// A Mac's own loopback API, as `swe` records it in
/// `~/.swe/data/remote/local.json` (`swe/remote/agent.py`, G15): the
/// address it bound and the bearer token that proves a caller runs as this
/// account. Whichever of `swe remote serve` and `swe remote agent` runs
/// binds it, on 8476 unless `remote.local_port` says otherwise, so the
/// port is read from the file and never assumed.
///
/// The iPhone has no such file (it talks to a paired hub); this is the
/// Mac's `SessionWebSource`.
public struct LocalAPI: Equatable, Sendable {
    /// `http://127.0.0.1:<port>`: loopback only.
    public let origin: URL
    public let token: String
    /// The process that wrote the file, when it says.
    public let pid: Int32?

    /// What the file says right now.
    public enum Reading: Equatable, Sendable {
        case ready(LocalAPI)
        /// No file: no swe service has run on this Mac as this account.
        case missing
        /// A token but no address: the API could not bind its port.
        case notBound
        /// Unreadable, not JSON, or not the shape swe writes.
        case invalid

        /// Where the session view loads from, for `SessionWebModel`.
        public var target: SessionWebTarget {
            switch self {
            case .ready(let api): return .hub(origin: api.origin, credential: api.token)
            case .missing: return .unavailable(.notStarted)
            case .notBound: return .unavailable(.notBound)
            case .invalid: return .unavailable(.unreadable)
            }
        }
    }

    /// `<home>/.swe/data/remote/local.json`.
    public static func file(home: URL) -> URL {
        home.appending(path: ".swe/data/remote/local.json")
    }

    public static func read(_ file: URL) -> Reading {
        let data: Data
        do {
            data = try Data(contentsOf: file)
        } catch let error as CocoaError where error.code == .fileReadNoSuchFile {
            return .missing
        } catch let error as NSError where error.domain == NSPOSIXErrorDomain && error.code == Int(ENOENT) {
            return .missing
        } catch {
            return .invalid
        }
        return parse(data)
    }

    /// The file's JSON: `{"token": ..., "url": ..., "port": ..., "pid": ...}`.
    /// `url` is the truth for the address (`port` repeats it).
    public static func parse(_ data: Data) -> Reading {
        guard let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let token = object["token"] as? String, isToken(token)
        else { return .invalid }
        let pid = (object["pid"] as? NSNumber).map { Int32(truncatingIfNeeded: $0.int64Value) }
        guard let raw = object["url"] else { return .notBound }
        guard let text = raw as? String, let origin = loopbackOrigin(text) else { return .invalid }
        return .ready(LocalAPI(origin: origin, token: token, pid: pid))
    }

    /// `http://` on 127.0.0.1, localhost or [::1], with an explicit port and
    /// no path, query or user: the token is only ever sent to this Mac.
    static func loopbackOrigin(_ text: String) -> URL? {
        guard let parts = URLComponents(string: text), parts.scheme?.lowercased() == "http",
              let host = parts.host?.lowercased(), ["127.0.0.1", "localhost", "::1", "[::1]"].contains(host),
              let port = parts.port, (1...65535).contains(port),
              parts.user == nil, parts.password == nil, parts.query == nil, parts.fragment == nil,
              parts.path.isEmpty || parts.path == "/"
        else { return nil }
        var clean = URLComponents()
        clean.scheme = "http"
        clean.host = host == "::1" ? "[::1]" : host
        clean.port = port
        return clean.url
    }

    /// The token goes into a header: printable ASCII with no spaces, so it
    /// can never split the header or smuggle another.
    static func isToken(_ token: String) -> Bool {
        (1...512).contains(token.utf8.count) && token.utf8.allSatisfy { $0 > 0x20 && $0 < 0x7F }
    }
}

/// Reads `local.json` again only when the file changed (its modification
/// time, size or inode), so the handler can ask for the credential on every
/// request without parsing the file each time.
@MainActor
public final class LocalAPIFile {
    public let url: URL
    private var stamp: Stamp?
    private var last: LocalAPI.Reading = .missing

    private struct Stamp: Equatable {
        var modified: timespec
        var size: off_t
        var inode: ino_t

        static func == (a: Stamp, b: Stamp) -> Bool {
            a.modified.tv_sec == b.modified.tv_sec && a.modified.tv_nsec == b.modified.tv_nsec
                && a.size == b.size && a.inode == b.inode
        }
    }

    public init(url: URL) { self.url = url }

    public convenience init(home: URL) { self.init(url: LocalAPI.file(home: home)) }

    public func read() -> LocalAPI.Reading {
        var info = stat()
        guard stat(url.path, &info) == 0 else {
            stamp = nil
            last = errno == ENOENT ? .missing : .invalid
            return last
        }
        let now = Stamp(modified: info.st_mtimespec, size: info.st_size, inode: info.st_ino)
        if now != stamp {
            stamp = now
            last = LocalAPI.read(url)
        }
        return last
    }
}
