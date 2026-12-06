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
        /// A token but no address: swe is not serving it (stopped, or it
        /// could not bind its port).
        case notBound
        /// An address whose process is gone, belongs to another user, or no
        /// longer listens there: swe stopped without clearing the record,
        /// and the port may be anyone's now. The token is never sent there.
        case stopped
        /// Unreadable, not JSON, or not the shape swe writes.
        case invalid

        /// Where the session view loads from, for `SessionWebModel`.
        public var target: SessionWebTarget {
            switch self {
            case .ready(let api): return .hub(origin: api.origin, credential: api.token)
            case .missing: return .unavailable(.notStarted)
            case .notBound: return .unavailable(.notBound)
            case .stopped: return .unavailable(.stopped)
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

    /// `http://` on 127.0.0.1 or localhost, with an explicit port and no
    /// path, query or user: the token is only ever sent to this Mac. (swe
    /// binds 127.0.0.1; `[::1]` is not accepted, since `HubEndpoint` cannot
    /// pin an IPv6 literal.)
    static func loopbackOrigin(_ text: String) -> URL? {
        guard let parts = URLComponents(string: text), parts.scheme?.lowercased() == "http",
              let host = parts.host?.lowercased(), ["127.0.0.1", "localhost"].contains(host),
              let port = parts.port, (1...65535).contains(port),
              parts.user == nil, parts.password == nil, parts.query == nil, parts.fragment == nil,
              parts.path.isEmpty || parts.path == "/"
        else { return nil }
        var clean = URLComponents()
        clean.scheme = "http"
        clean.host = host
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

    /// The file as it is, with a recorded address that is no longer swe's
    /// reported as `.stopped`. The file is parsed again only when it
    /// changed; the process behind it is checked on every read, since it
    /// can stop while the file stays.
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
        guard case .ready(let api) = last else { return last }
        guard let pid = api.pid, let port = api.origin.port, serving(pid: pid, port: port) else { return .stopped }
        return last
    }

    /// The last process found serving the port, by pid, port and start time
    /// (a reused pid has another start time), and when: the socket scan runs
    /// again after `scanTTL`, since a live swe can close its API.
    private var served: (pid: Int32, port: Int, started: Int, at: ContinuousClock.Instant)?
    /// How long a socket scan holds. The liveness and owner check runs on
    /// every read regardless.
    public var scanTTL: Duration = .seconds(2)
    /// Swapped in tests.
    var check: (Int32, Int) -> LocalAPIProcess.Verdict = { LocalAPIProcess.check(pid: $0, port: $1, scanSockets: true) }

    private func serving(pid: Int32, port: Int) -> Bool {
        let quick = LocalAPIProcess.check(pid: pid, port: port, scanSockets: false)
        guard case .ours(let started) = quick else { return false }
        if let served, served.pid == pid, served.port == port, served.started == started,
           ContinuousClock.now - served.at < scanTTL { return true }
        guard case .serving = check(pid, port) else {
            served = nil
            return false
        }
        served = (pid, port, started, .now)
        return true
    }
}

/// Whether the process a `local.json` names is still the swe that wrote it:
/// alive, run by this user, and (on macOS) holding a listening TCP socket
/// on the recorded port.
public enum LocalAPIProcess {
    public enum Verdict: Equatable, Sendable {
        /// Alive, this user's; `started` is its start time (seconds).
        case ours(started: Int)
        /// Alive, this user's, and listening on the port.
        case serving
        case gone
        case notOurs
        case notListening
    }

    public static func check(pid: Int32, port: Int, scanSockets: Bool) -> Verdict {
        guard pid > 0 else { return .gone }
        if kill(pid, 0) != 0 { return errno == EPERM ? .notOurs : .gone }
        var info = kinfo_proc()
        var size = MemoryLayout<kinfo_proc>.stride
        var name: [Int32] = [CTL_KERN, KERN_PROC, KERN_PROC_PID, pid]
        guard sysctl(&name, 4, &info, &size, nil, 0) == 0, size > 0 else { return .gone }
        guard info.kp_eproc.e_ucred.cr_uid == getuid() else { return .notOurs }
        let started = Int(info.kp_proc.p_un.__p_starttime.tv_sec)
        guard scanSockets else { return .ours(started: started) }
        #if os(macOS)
        return listens(pid: pid, port: port) ? .serving : .notListening
        #else
        return .serving
        #endif
    }

    #if os(macOS)
    /// One `proc_pidinfo` for the descriptor list, then one per socket.
    static func listens(pid: Int32, port: Int) -> Bool {
        let bytes = proc_pidinfo(pid, PROC_PIDLISTFDS, 0, nil, 0)
        guard bytes > 0 else { return false }
        let stride = MemoryLayout<proc_fdinfo>.stride
        var fds = [proc_fdinfo](repeating: proc_fdinfo(), count: Int(bytes) / stride + 16)
        let got = fds.withUnsafeMutableBytes {
            proc_pidinfo(pid, PROC_PIDLISTFDS, 0, $0.baseAddress, Int32($0.count))
        }
        guard got > 0 else { return false }
        for fd in fds.prefix(Int(got) / stride) where fd.proc_fdtype == UInt32(PROX_FDTYPE_SOCKET) {
            var socket = socket_fdinfo()
            let size = Int32(MemoryLayout<socket_fdinfo>.stride)
            guard proc_pidfdinfo(pid, fd.proc_fd, PROC_PIDFDSOCKETINFO, &socket, size) == size,
                  socket.psi.soi_kind == SOCKINFO_TCP else { continue }
            let tcp = socket.psi.soi_proto.pri_tcp
            let local = Int(UInt16(bigEndian: UInt16(truncatingIfNeeded: tcp.tcpsi_ini.insi_lport)))
            if tcp.tcpsi_state == TSI_S_LISTEN, local == port { return true }
        }
        return false
    }
    #endif
}
