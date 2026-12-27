import Foundation
import Network

/// A server for one test: it answers what the test says and remembers what it was asked.
final class Stub: @unchecked Sendable {
    struct Request {
        let method: String
        let path: String
        let headers: [String: String]
        let body: Data

        var json: [String: String] { (try? JSONDecoder().decode([String: String].self, from: body)) ?? [:] }
    }

    struct Answer {
        var status = 200
        var headers: [String: String] = [:]
        var body = Data()
        var after: Duration = .zero

        static func json(_ value: [String: Any], status: Int = 200, after: Duration = .zero) -> Answer {
            Answer(status: status, body: try! JSONSerialization.data(withJSONObject: value), after: after)
        }

        static func tokens(_ name: String, after: Duration = .zero) -> Answer {
            json(["access_token": "access-\(name)", "refresh_token": "refresh-\(name)", "expires_in": 900], after: after)
        }
    }

    private let listener = try! NWListener(using: .tcp, on: .any)
    private let queue = DispatchQueue(label: "stub")
    private let answer: @Sendable (Request) -> Answer
    private var asked: [Request] = []
    private var sent = 0

    /// Not what the widgets ask: they do by themselves, whatever a test is about.
    var requests: [Request] { queue.sync { asked.filter { !$0.path.contains("/me/tasks/feed") } } }
    /// The bytes of bodies that the network took.
    var bytes: Int { queue.sync { sent } }
    var url: URL { URL(string: "http://localhost:\(listener.port!.rawValue)")! }

    init(_ answer: @escaping @Sendable (Request) -> Answer) async {
        self.answer = answer
        listener.newConnectionHandler = { [weak self] connection in
            guard let self else { return connection.cancel() }
            connection.start(queue: queue)
            read(connection, Data())
        }
        await withCheckedContinuation { ready in
            listener.stateUpdateHandler = { if case .ready = $0 { ready.resume() } }
            listener.start(queue: queue)
        }
        listener.stateUpdateHandler = nil
    }

    deinit { listener.cancel() }

    private func read(_ connection: NWConnection, _ before: Data) {
        connection.receive(minimumIncompleteLength: 1, maximumLength: 1 << 16) { [weak self] data, _, done, error in
            guard let self, error == nil else { return }
            let all = before + (data ?? Data())
            if let request = Self.parse(all) {
                asked.append(request)
                let answer = answer(request)
                let wait = Double(answer.after.components.seconds)
                    + Double(answer.after.components.attoseconds) / 1e18
                queue.asyncAfter(deadline: .now() + wait) { self.write(connection, answer) }
            } else if !done {
                read(connection, all)
            }
        }
    }

    private static func parse(_ data: Data) -> Request? {
        guard let end = data.range(of: Data("\r\n\r\n".utf8)) else { return nil }
        let lines = String(decoding: data[..<end.lowerBound], as: UTF8.self).components(separatedBy: "\r\n")
        let first = lines[0].split(separator: " ").map(String.init)
        var headers: [String: String] = [:]
        for line in lines.dropFirst() {
            let parts = line.split(separator: ":", maxSplits: 1).map(String.init)
            headers[parts[0].lowercased()] = parts[1].trimmingCharacters(in: .whitespaces)
        }
        let body = data[end.upperBound...]
        guard body.count >= Int(headers["content-length"] ?? "0")! else { return nil }
        return Request(method: first[0], path: first[1], headers: headers, body: Data(body))
    }

    private func write(_ connection: NWConnection, _ answer: Answer) {
        var head = "HTTP/1.1 \(answer.status) X\r\nConnection: close\r\nContent-Length: \(answer.body.count)\r\n"
        for (name, value) in answer.headers { head += "\(name): \(value)\r\n" }
        connection.send(content: Data((head + "\r\n").utf8), completion: .contentProcessed { [weak self] _ in
            self?.pour(connection, answer.body, from: 0)
        })
    }

    private func pour(_ connection: NWConnection, _ body: Data, from start: Int) {
        guard start < body.count else {
            connection.send(content: nil, contentContext: .finalMessage, isComplete: true, completion: .idempotent)
            return
        }
        let end = min(start + (1 << 16), body.count)
        connection.send(content: body[start..<end], completion: .contentProcessed { [weak self] error in
            guard let self, error == nil else { return }
            sent += end - start
            pour(connection, body, from: end)
        })
    }
}
