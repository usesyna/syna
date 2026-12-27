import Foundation
import WebKit

/// Answers the web side when it asks its own address for something of the server: images,
/// videos and files, whose tags cannot carry a token. The rest comes from the app itself.
final class ServerFiles: NSObject, WKURLSchemeHandler {
    private let app: WKURLSchemeHandler
    private let server: Server?
    /// The requests under way, by their object: WebKit must not hear of one it stopped.
    private var running: [ObjectIdentifier: Task<Void, Never>] = [:]

    init(app: WKURLSchemeHandler, server: Server?) {
        self.app = app
        self.server = server
    }

    /// A page somebody wrote runs in a frame of its own, whose origin is `null`: it gets nothing.
    static func isFromApp(_ request: URLRequest) -> Bool {
        guard let origin = request.value(forHTTPHeaderField: "Origin"), let url = request.url else { return true }
        return origin == "\(url.scheme ?? "")://\(url.host() ?? "")"
    }

    static func isOfServer(_ url: URL) -> Bool { url.path.hasPrefix("/api/") }

    func webView(_ webView: WKWebView, start task: WKURLSchemeTask) {
        guard let url = task.request.url, Self.isOfServer(url) else {
            app.webView(webView, start: task)
            return
        }
        let id = ObjectIdentifier(task)
        running[id] = Task { @MainActor in
            do {
                try await self.answer(task, url: url)
                guard self.running[id] != nil else { return }
                task.didFinish()
            } catch {
                guard self.running[id] != nil else { return }
                task.didFailWithError(error)
            }
            self.running[id] = nil
        }
    }

    func webView(_ webView: WKWebView, stop task: WKURLSchemeTask) {
        guard let url = task.request.url, Self.isOfServer(url) else {
            app.webView(webView, stop: task)
            return
        }
        running.removeValue(forKey: ObjectIdentifier(task))?.cancel()
    }

    @MainActor
    private func answer(_ task: WKURLSchemeTask, url: URL) async throws {
        guard ["GET", "HEAD"].contains(task.request.httpMethod ?? "GET"), Self.isFromApp(task.request) else {
            throw URLError(.unsupportedURL)
        }
        if let range = ShortRange(task.request) {
            let block = try await block(of: task.request, url, holding: range)
            try Task.checkCancellation()
            if let (headers, data) = block.part(range) {
                task.didReceive(HTTPURLResponse(
                    url: url, statusCode: 206, httpVersion: nil, headerFields: headers)!)
                task.didReceive(data)
                return
            }
        }
        let kept = Self.keepable(task.request)
        let (body, response): (Body, HTTPURLResponse)
        do {
            (body, response) = try await ask(task.request, url)
            if (502...504).contains(response.statusCode) { throw Refused(status: response.statusCode, code: nil) }
        } catch let error where kept != nil && Self.isAway(error) {
            try Task.checkCancellation()
            let (entry, data) = try Offline.shared.read(kept!, of: server!.id, locked: Lock.shared.locked)
            task.didReceive(HTTPURLResponse(
                url: url, statusCode: 200, httpVersion: nil,
                headerFields: Self.guarded(["content-type": entry.type, "content-length": String(data.count)]))!)
            task.didReceive(data)
            return
        }
        try Task.checkCancellation()
        let type = response.value(forHTTPHeaderField: "Content-Type") ?? ""
        let keeps = kept != nil && response.statusCode == 200 && type.hasPrefix("image/")
        if let kept, let server, [403, 404, 410].contains(response.statusCode) {
            Offline.shared.forget(kept, of: server.id)
        }
        var whole = Data()
        task.didReceive(HTTPURLResponse(
            url: url, statusCode: response.statusCode, httpVersion: nil,
            headerFields: Self.headers(of: response))!)
        for try await chunk in body {
            try Task.checkCancellation()
            task.didReceive(chunk)
            if keeps, whole.count <= Offline.largest { whole.append(chunk) }
        }
        if keeps, let kept, let server { try? Offline.shared.save(whole, type: type, at: kept, of: server.id) }
    }

    /// The images of pages, messages and people, whole: what is kept to be seen without a network.
    /// Of the other files nothing stays on the device.
    static func keepable(_ request: URLRequest) -> String? {
        guard let url = request.url, request.httpMethod ?? "GET" == "GET",
            request.value(forHTTPHeaderField: "Range") == nil,
            url.path.wholeMatch(
                of: /\/api\/v1\/((conversations\/[^\/]+\/)?attachments\/[^\/]+\/content|users\/[^\/]+\/avatar|workspaces\/[^\/]+\/emoji\/[^\/]+\/image)/) != nil
        else { return nil }
        return "IMAGE \(url.path)" + (url.query.map { "?\($0)" } ?? "")
    }

    /// Whether the server could not be reached, or said it is starting. Any other answer is one.
    static func isAway(_ error: Error) -> Bool {
        if let refused = error as? Refused { return refused.code == nil && (502...504).contains(refused.status) }
        guard let code = (error as? URLError)?.code else { return false }
        return ![.cancelled, .unsupportedURL, .badURL, .userAuthenticationRequired].contains(code)
    }

    /// A video is read a few bytes at a time, hundreds of times: one request to the server
    /// brings what the next ones will ask for. Kept a minute, the last ones only.
    private var blocks: [Block] = []

    @MainActor
    private func block(of request: URLRequest, _ url: URL, holding range: ShortRange) async throws -> Block {
        blocks.removeAll { $0.at.timeIntervalSinceNow < -60 }
        if let block = blocks.first(where: { $0.url == url && $0.part(range) != nil }) { return block }
        var request = request
        request.setValue(
            "bytes=\(range.first)-\(range.first + ShortRange.block - 1)", forHTTPHeaderField: "Range")
        let (body, response) = try await ask(request, url)
        var data = Data()
        if response.statusCode == 206 { for try await chunk in body { data.append(chunk) } }
        let block = Block(url: url, first: range.first, data: data, headers: Self.headers(of: response))
        blocks = [block] + blocks.prefix(3)
        return block
    }

    @MainActor
    private func ask(
        _ request: URLRequest, _ url: URL
    ) async throws -> (Body, HTTPURLResponse) {
        guard let server else { throw URLError(.userAuthenticationRequired) }
        let session = Servers.shared.session(of: server)
        let token = try await session.token()
        let answer = try await Self.fetch(request, url, from: server.url, token: token)
        guard answer.1.statusCode == 401 else { return answer }
        return try await Self.fetch(
            request, url, from: server.url, token: try await session.token(refused: token))
    }

    private static func headers(of response: HTTPURLResponse) -> [String: String] {
        var headers: [String: String] = [:]
        for (name, value) in response.allHeaderFields as? [String: String] ?? [:] {
            headers[name.lowercased()] = value
        }
        // The body arrives here already unpacked.
        if headers.removeValue(forKey: "content-encoding") != nil { headers["content-length"] = nil }
        headers["transfer-encoding"] = nil
        headers["set-cookie"] = nil
        return guarded(headers)
    }

    private static func guarded(_ headers: [String: String]) -> [String: String] {
        var headers = headers
        // A file somebody uploaded never runs with the rights of the app, whatever shows it.
        // Nor does a page somebody wrote ask for anything here: its images say no origin, so a
        // second policy leaves out the address of the app, whatever the one of the server says.
        headers["content-security-policy"] = (headers["content-security-policy"] ?? "sandbox")
            + ", default-src http: https: ws: wss: data: blob: 'unsafe-inline' 'unsafe-eval'"
        headers["x-content-type-options"] = "nosniff"
        return headers
    }

    private static func fetch(
        _ asked: URLRequest, _ url: URL, from server: URL, token: String
    ) async throws -> (Body, HTTPURLResponse) {
        var request = URLRequest(url: try address(url, on: server))
        request.httpMethod = asked.httpMethod
        for name in ["Accept", "Range"] {
            request.setValue(asked.value(forHTTPHeaderField: name), forHTTPHeaderField: name)
        }
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        return try await Download(request).start()
    }

    /// The same path and query on the server.
    static func address(_ url: URL, on server: URL) throws -> URL {
        var parts = URLComponents(url: server, resolvingAgainstBaseURL: false)
        let asked = URLComponents(url: url, resolvingAgainstBaseURL: false)
        parts?.percentEncodedPath = asked?.percentEncodedPath ?? ""
        parts?.percentEncodedQuery = asked?.percentEncodedQuery
        guard let address = parts?.url, !url.path.split(separator: "/").contains("..") else {
            throw URLError(.badURL)
        }
        return address
    }
}

/// Some bytes of a file, fewer than one block.
private struct ShortRange {
    static let block = 1 << 20
    let first: Int
    let last: Int

    init?(_ request: URLRequest) {
        guard let match = request.value(forHTTPHeaderField: "Range")?.wholeMatch(of: /bytes=(\d+)-(\d+)/),
            let first = Int(match.1), let last = Int(match.2), first <= last, last - first < Self.block
        else { return nil }
        self.first = first
        self.last = last
    }
}

private struct Block {
    let at = Date()
    let url: URL
    let first: Int
    let data: Data
    let headers: [String: String]

    /// None when these bytes are not all here.
    func part(_ range: ShortRange) -> ([String: String], Data)? {
        let from = range.first - first, to = range.last - first
        guard from >= 0, to < data.count, let total = headers["content-range"]?.split(separator: "/").last
        else { return nil }
        var headers = headers
        headers["content-range"] = "bytes \(range.first)-\(range.last)/\(total)"
        headers["content-length"] = String(to - from + 1)
        return (headers, data.subdata(in: from..<(to + 1)))
    }
}

/// The token goes to the server it belongs to and nowhere else.
class OwnToken: NSObject, URLSessionTaskDelegate {
    func urlSession(
        _ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
        newRequest request: URLRequest
    ) async -> URLRequest? {
        guard let first = task.originalRequest?.url, let url = request.url else { return nil }
        var next = request
        if (url.scheme, url.host(), url.port) != (first.scheme, first.host(), first.port) {
            next.setValue(nil, forHTTPHeaderField: "Authorization")
        }
        return next
    }
}

/// One request, whose body is handed over as it arrives and no faster than it is read.
final class Download: OwnToken, URLSessionDataDelegate, @unchecked Sendable {
    /// Above this much waiting to be read, the network waits too.
    static let limit = 4 << 20

    private let task: URLSessionDataTask
    private let lock = NSLock()
    private var answered: CheckedContinuation<HTTPURLResponse, Error>?
    private var reader: CheckedContinuation<Data?, Error>?
    private var waiting: [Data] = []
    private(set) var held = 0
    private var suspended = false
    private var end: Result<Data?, Error>?

    init(_ request: URLRequest) {
        task = Http.session.dataTask(with: request)
        super.init()
        task.delegate = self
    }

    func start() async throws -> (Body, HTTPURLResponse) {
        let body = Body(self)
        let response = try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { continuation in
                let over: Error? = lock.withLock {
                    // Stopped before it began, it says so only once: here nobody waited for it.
                    if case .failure(let error) = end { return error }
                    answered = continuation
                    return nil
                }
                if let over { continuation.resume(throwing: over) } else { task.resume() }
            }
        } onCancel: {
            task.cancel()
        }
        return (body, response)
    }

    func cancel() { task.cancel() }

    fileprivate func next() async throws -> Data? {
        try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { continuation in
                lock.withLock {
                    if waiting.isEmpty {
                        if let end { continuation.resume(with: end) } else { reader = continuation }
                        return
                    }
                    let data = waiting.removeFirst()
                    held -= data.count
                    if suspended, held < Self.limit / 2 {
                        suspended = false
                        task.resume()
                    }
                    continuation.resume(returning: data)
                }
            }
        } onCancel: {
            task.cancel()
        }
    }

    func urlSession(
        _ session: URLSession, dataTask: URLSessionDataTask, didReceive response: URLResponse
    ) async -> URLSession.ResponseDisposition {
        guard let response = response as? HTTPURLResponse else { return .cancel }
        lock.withLock {
            answered?.resume(returning: response)
            answered = nil
        }
        return .allow
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
        lock.withLock {
            if let reader {
                self.reader = nil
                reader.resume(returning: data)
                return
            }
            waiting.append(data)
            held += data.count
            if held > Self.limit, !suspended {
                suspended = true
                task.suspend()
            }
        }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        lock.withLock {
            let end: Result<Data?, Error> = error.map { .failure($0) } ?? .success(nil)
            self.end = end
            answered?.resume(throwing: error ?? URLError(.badServerResponse))
            answered = nil
            reader?.resume(with: end)
            reader = nil
        }
    }
}

/// The body of a download, which stops when nobody reads it any more.
final class Body: AsyncSequence, AsyncIteratorProtocol {
    typealias Element = Data
    private let download: Download

    init(_ download: Download) {
        self.download = download
    }

    deinit { download.cancel() }

    func makeAsyncIterator() -> Body { self }

    func next() async throws -> Data? { try await download.next() }
}
