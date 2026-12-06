import Foundation
import Network

/// A real HTTP server on 127.0.0.1 for the model's end-to-end tests: the
/// shell's handler reaches it through URLSession like it reaches swe's
/// loopback API. One request per connection; the route closure answers.
final class TinyHub: @unchecked Sendable {
    struct Request: Sendable {
        var method: String
        var target: String
        var headers: [String: String]

        var path: String { String(target.split(separator: "?", maxSplits: 1).first ?? "") }
        func header(_ name: String) -> String? { headers[name.lowercased()] }
    }

    struct Reply: Sendable {
        var status: Int
        var type: String
        var body: String

        static func html(_ body: String, status: Int = 200) -> Reply { Reply(status: status, type: "text/html", body: body) }
        static func json(_ body: String, status: Int = 200) -> Reply { Reply(status: status, type: "application/json", body: body) }
    }

    typealias Route = @Sendable (Request) -> Reply

    private let lock = NSLock()
    private var listener: NWListener?
    private var route: Route
    private var seen: [Request] = []
    private(set) var port: UInt16 = 0
    private let queue = DispatchQueue(label: "TinyHub")

    init(route: @escaping Route) { self.route = route }

    var origin: URL { URL(string: "http://127.0.0.1:\(port)")! }
    var requests: [Request] { lock.withLock { seen } }

    func setRoute(_ route: @escaping Route) { lock.withLock { self.route = route } }

    /// Starts listening, on `port` when given (to come back on the same one).
    func start(port wanted: UInt16 = 0) async throws {
        let params = NWParameters.tcp
        params.allowLocalEndpointReuse = true
        params.requiredLocalEndpoint = .hostPort(host: "127.0.0.1", port: NWEndpoint.Port(rawValue: wanted)!)
        let listener = try NWListener(using: params)
        listener.newConnectionHandler = { [weak self] connection in self?.serve(connection) }
        let ready = AsyncStream<UInt16?> { continuation in
            listener.stateUpdateHandler = { state in
                switch state {
                case .ready: continuation.yield(listener.port?.rawValue); continuation.finish()
                case .failed, .cancelled: continuation.yield(nil); continuation.finish()
                default: break
                }
            }
        }
        listener.start(queue: queue)
        var bound: UInt16?
        for await value in ready { bound = value }
        guard let bound else { throw URLError(.cannotConnectToHost) }
        lock.withLock {
            self.listener = listener
            self.port = bound
        }
    }

    func stop() {
        let listener = lock.withLock { () -> NWListener? in
            defer { self.listener = nil }
            return self.listener
        }
        listener?.cancel()
    }

    private func serve(_ connection: NWConnection) {
        connection.start(queue: queue)
        read(connection, Data())
    }

    private func read(_ connection: NWConnection, _ sofar: Data) {
        connection.receive(minimumIncompleteLength: 1, maximumLength: 65536) { [weak self] data, _, done, error in
            guard let self else { return }
            var buffer = sofar
            if let data { buffer.append(data) }
            guard let end = buffer.range(of: Data("\r\n\r\n".utf8)) else {
                if done || error != nil { connection.cancel() } else { self.read(connection, buffer) }
                return
            }
            let head = String(decoding: buffer[..<end.lowerBound], as: UTF8.self)
            var lines = head.components(separatedBy: "\r\n")
            let first = lines.removeFirst().split(separator: " ")
            var headers: [String: String] = [:]
            for line in lines {
                guard let colon = line.firstIndex(of: ":") else { continue }
                headers[line[..<colon].lowercased()] = line[line.index(after: colon)...]
                    .trimmingCharacters(in: .whitespaces)
            }
            let request = Request(method: first.first.map(String.init) ?? "GET",
                                  target: first.dropFirst().first.map(String.init) ?? "/", headers: headers)
            let route = self.lock.withLock { () -> Route in
                self.seen.append(request)
                return self.route
            }
            let reply = route(request)
            let body = Data(reply.body.utf8)
            let text = "HTTP/1.1 \(reply.status) X\r\nContent-Type: \(reply.type)\r\n"
                + "Content-Length: \(body.count)\r\nCache-Control: no-cache\r\nConnection: close\r\n\r\n"
            connection.send(content: Data(text.utf8) + body, completion: .contentProcessed { _ in connection.cancel() })
        }
    }
}
