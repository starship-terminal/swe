import CryptoKit
import Foundation

/// A saved hub response: what the handler answers with when the hub can't
/// be reached.
public struct CachedResponse: Codable, Equatable, Sendable {
    public var status: Int
    public var headers: [String: String]
    public var body: Data
    public var savedAt: Date

    public init(status: Int, headers: [String: String], body: Data, savedAt: Date = Date()) {
        self.status = status
        self.headers = headers
        self.body = body
        self.savedAt = savedAt
    }
}

/// The handler's offline store. Keys are the page URL's path and query
/// (`/session/index.html`, `/v1/sessions/k/snapshot?x=1`), so one store
/// belongs to one hub. Called on the main actor, so a store keeps its
/// own work small (the disk store writes off the main thread).
@MainActor
public protocol ShellCache: AnyObject {
    func cachedResponse(for key: String) -> CachedResponse?
    func store(_ response: CachedResponse, for key: String)
}

/// When the handler saves a response and when it answers from the cache.
public enum CachePolicy {
    /// The largest body the handler keeps; bigger responses pass through
    /// unsaved.
    public static let maxBodyBytes = 8 << 20

    /// Pages whose document is the same whatever their query says: the
    /// session view is one `index.html` for every `?key=`, so a session
    /// never opened before still finds the saved page while the hub is down.
    public static let queryFreePaths: Set<String> = ["/session/", "/session/index.html"]

    /// The cache key for a page URL: its percent-encoded path and query
    /// (the path alone for `queryFreePaths`).
    public static func key(for pageURL: URL) -> String {
        let parts = URLComponents(url: pageURL, resolvingAgainstBaseURL: false)
        var path = parts?.percentEncodedPath ?? "/"
        if path.isEmpty { path = "/" }
        if queryFreePaths.contains(path) { return path }
        let query = parts?.percentEncodedQuery.map { "?" + $0 } ?? ""
        return path + query
    }

    /// Only plain GETs that are not streams may be saved or answered from
    /// the cache: a POST is a send, and an event stream has no "last copy".
    public static func isCacheable(_ request: URLRequest) -> Bool {
        let method = (request.httpMethod ?? "GET").uppercased()
        guard method == "GET" else { return false }
        let accept = request.value(forHTTPHeaderField: "Accept")?.lowercased() ?? ""
        return !accept.contains("text/event-stream")
    }

    /// Whether to save a response the hub sent for a cacheable request:
    /// a 200 that isn't a stream, isn't marked `no-store`, and fits.
    public static func shouldStore(status: Int, headers: [String: String], bodyBytes: Int) -> Bool {
        guard status == 200, bodyBytes <= maxBodyBytes else { return false }
        let lower = Dictionary(headers.map { ($0.key.lowercased(), $0.value.lowercased()) },
                               uniquingKeysWith: { first, _ in first })
        if lower["content-type"]?.contains("text/event-stream") == true { return false }
        if lower["cache-control"]?.contains("no-store") == true { return false }
        return true
    }

    /// The outcomes `fallback` chooses between.
    public enum Fallback: Equatable, Sendable {
        /// Answer with the saved copy.
        case serveCached
        /// Pass the failure (or the hub's error status) through to the page.
        case passThrough
    }

    /// The hub can't be reached (`error`), or something in front of it
    /// answered that it is down (`status` 502, 503 or 504, which
    /// `tailscale serve` sends while the hub is stopped): answer a cacheable
    /// request from the cache when there is a copy, otherwise pass the
    /// failure through. Any other status is the hub's real answer.
    public static func fallback(for request: URLRequest, error: Error?, status: Int?,
                                hasCopy: Bool) -> Fallback {
        guard hasCopy, isCacheable(request) else { return .passThrough }
        if let status { return [502, 503, 504].contains(status) ? .serveCached : .passThrough }
        guard let error else { return .passThrough }
        return isUnreachable(error) ? .serveCached : .passThrough
    }

    /// Network failures that mean "the hub isn't there", as opposed to a
    /// cancel or a refusal by the shell itself.
    public static func isUnreachable(_ error: Error) -> Bool {
        let error = error as NSError
        guard error.domain == NSURLErrorDomain else { return false }
        return [
            NSURLErrorCannotConnectToHost, NSURLErrorNotConnectedToInternet,
            NSURLErrorTimedOut, NSURLErrorNetworkConnectionLost, NSURLErrorCannotFindHost,
            NSURLErrorDNSLookupFailed, NSURLErrorInternationalRoamingOff,
            NSURLErrorDataNotAllowed, NSURLErrorSecureConnectionFailed,
        ].contains(error.code)
    }
}

/// A `ShellCache` on disk: one JSON file per key under `directory`, named
/// by the key's SHA-256. Reads are synchronous (small files, needed before
/// the handler can answer); writes go to a background queue.
///
/// Both copies have a total budget and drop the least recently used
/// entries past it: the in-memory map by its own use order, the folder by
/// file modification time, which a read bumps.
@MainActor
public final class DiskShellCache: ShellCache {
    /// The in-memory map's total budget (bodies and headers).
    public static let memoryBudgetBytes = 16 << 20
    /// The folder's total size budget.
    public static let diskBudgetBytes = 64 << 20

    public let directory: URL
    public let memoryBudget: Int
    public let diskBudget: Int
    private var memory: [String: CachedResponse] = [:]
    /// Keys in memory, least recently used first.
    private var order: [String] = []
    private var memoryBytes = 0
    /// One writer for every cache in the process, so `erase(directory:)`
    /// runs after any write a live cache queued for the same folder.
    private nonisolated static let sharedWriter = DispatchQueue(label: "swe.session-shell.cache", qos: .utility)
    private var writer: DispatchQueue { Self.sharedWriter }

    public init(directory: URL, memoryBudget: Int = DiskShellCache.memoryBudgetBytes,
                diskBudget: Int = DiskShellCache.diskBudgetBytes) {
        self.directory = directory
        self.memoryBudget = memoryBudget
        self.diskBudget = diskBudget
    }

    public func cachedResponse(for key: String) -> CachedResponse? {
        if let hit = memory[key] {
            touch(key)
            touchFile(key)
            return hit
        }
        guard let data = try? Data(contentsOf: file(for: key)),
              let entry = try? JSONDecoder().decode(CachedResponse.self, from: data)
        else { return nil }
        remember(entry, for: key)
        touchFile(key)
        return entry
    }

    public func store(_ response: CachedResponse, for key: String) {
        remember(response, for: key)
        let file = file(for: key)
        let directory = directory
        let budget = diskBudget
        writer.async {
            guard let data = try? JSONEncoder().encode(response) else { return }
            try? FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
            try? data.write(to: file, options: .atomic)
            Self.trimFolder(directory, to: budget, keeping: file)
        }
    }

    /// The keys held in memory, least recently used first; tests use it.
    var memoryKeys: [String] { order }

    static func size(of entry: CachedResponse) -> Int {
        entry.body.count + entry.headers.reduce(0) { $0 + $1.key.utf8.count + $1.value.utf8.count }
    }

    private func remember(_ entry: CachedResponse, for key: String) {
        if let old = memory[key] { memoryBytes -= Self.size(of: old) }
        memory[key] = entry
        memoryBytes += Self.size(of: entry)
        touch(key)
        // Never drop the entry just remembered, even when it alone is over.
        while memoryBytes > memoryBudget, let oldest = order.first, oldest != key {
            order.removeFirst()
            if let gone = memory.removeValue(forKey: oldest) { memoryBytes -= Self.size(of: gone) }
        }
    }

    private func touch(_ key: String) {
        order.removeAll { $0 == key }
        order.append(key)
    }

    /// A read counts as a use on disk too: bump the file's time.
    private func touchFile(_ key: String) {
        let path = file(for: key).path
        writer.async {
            try? FileManager.default.setAttributes([.modificationDate: Date()], ofItemAtPath: path)
        }
    }

    /// Deletes the least recently used files until the folder fits `budget`,
    /// never `keeping` (the file just written).
    nonisolated static func trimFolder(_ directory: URL, to budget: Int, keeping: URL) {
        let keys: [URLResourceKey] = [.fileSizeKey, .contentModificationDateKey]
        guard let files = try? FileManager.default.contentsOfDirectory(
            at: directory, includingPropertiesForKeys: keys, options: [.skipsHiddenFiles])
        else { return }
        var entries = files.compactMap { url -> (url: URL, size: Int, at: Date)? in
            guard let values = try? url.resourceValues(forKeys: Set(keys)) else { return nil }
            return (url, values.fileSize ?? 0, values.contentModificationDate ?? .distantPast)
        }
        var total = entries.reduce(0) { $0 + $1.size }
        guard total > budget else { return }
        entries.sort { $0.at < $1.at }
        for entry in entries where total > budget {
            if entry.url.standardizedFileURL == keeping.standardizedFileURL { continue }
            try? FileManager.default.removeItem(at: entry.url)
            total -= entry.size
        }
    }

    /// Waits for queued writes; for tests and for an app about to exit.
    public func flush() {
        writer.sync {}
    }

    /// Deletes `directory` on the shared writer, after every write already
    /// queued for it, so a write in flight cannot bring the folder back
    /// (a hub the phone just forgot keeping its saved page).
    public nonisolated static func erase(directory: URL) async {
        await withCheckedContinuation { (done: CheckedContinuation<Void, Never>) in
            sharedWriter.async {
                _ = try? FileManager.default.removeItem(at: directory)
                done.resume()
            }
        }
    }

    /// Drops every saved response.
    public func removeAll() {
        memory.removeAll()
        order.removeAll()
        memoryBytes = 0
        let directory = directory
        writer.sync { _ = try? FileManager.default.removeItem(at: directory) }
    }

    func file(for key: String) -> URL {
        let name = SHA256.hash(data: Data(key.utf8)).map { String(format: "%02x", $0) }.joined()
        return directory.appendingPathComponent(name + ".json")
    }
}
