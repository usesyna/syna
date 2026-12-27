import Capacitor
import WebKit
import XCTest

@testable import App

@MainActor
final class AppTests: XCTestCase {
    private var servers: Servers { .shared }

    override func tearDown() async throws {
        for server in servers.all { await servers.remove(server.id) }
    }

    /// Signs the device in to the stub and makes it the one in use.
    private func signIn(_ stub: Stub, person: String = "anna", tokens: String = "one") async throws -> Server {
        let tokens = Tokens(access_token: "access-\(tokens)", refresh_token: "refresh-\(tokens)", expires_in: 900)
        try await servers.add(url: stub.url, tokens: tokens, personId: person, person: "\(person)@example.com")
        return try XCTUnwrap(servers.active)
    }

    private struct Rejected: Error, Equatable { let code: String? }

    /// What a page gets when it calls a method of the plugin of its view.
    @discardableResult
    private func ask(
        _ method: (CAPPluginCall) -> Void, _ options: [String: Any] = [:]
    ) async throws -> [String: Any] {
        try await withCheckedThrowingContinuation { answered in
            method(CAPPluginCall(
                callbackId: UUID().uuidString, methodName: "", options: options,
                success: { result, _ in answered.resume(returning: result?.data ?? [:]) },
                error: { answered.resume(throwing: Rejected(code: $0?.code)) })!)
        }
    }

    private func refused(_ code: String, _ work: () async throws -> Void) async {
        do {
            try await work()
            XCTFail("Not refused")
        } catch {
            XCTAssertEqual(error as? Rejected, Rejected(code: code))
        }
    }

    // MARK: - What the native side sends

    func testACallFollowsNoRedirect() async throws {
        let elsewhere = await Stub { _ in .json([:]) }
        let address = elsewhere.url.absoluteString
        for status in [302, 307, 308] {
            let stub = await Stub { _ in .init(status: status, headers: ["Location": "\(address)/taken"]) }
            do {
                _ = try await Http.call(stub.url.appending(path: "x"), body: ["refresh_token": "secret"])
                XCTFail("Followed")
            } catch let error as Refused {
                XCTAssertEqual(error.status, status)
            }
        }
        XCTAssertEqual(elsewhere.requests.count, 0)
    }

    func testAFileElsewhereGetsNoToken() async throws {
        let elsewhere = await Stub { _ in .init(body: Data("file".utf8)) }
        let address = elsewhere.url.absoluteString
        let stub = await Stub { _ in .init(status: 302, headers: ["Location": "\(address)/file"]) }
        let task = Asked("/api/v1/files/1")
        try await load(task, of: signIn(stub))
        XCTAssertEqual(task.body, Data("file".utf8))
        XCTAssertEqual(stub.requests.first?.headers["authorization"], "Bearer access-one")
        XCTAssertNil(try XCTUnwrap(elsewhere.requests.first).headers["authorization"])
    }

    // MARK: - The tokens of a device

    func testOneRefreshForAllWhoAsk() async throws {
        let stub = await Stub { _ in .tokens("two", after: .milliseconds(200)) }
        let session = try await servers.session(of: signIn(stub))
        let tokens = try await withThrowingTaskGroup(of: String.self) { group in
            for _ in 0..<8 { group.addTask { try await session.token(refused: "access-one") } }
            return try await group.reduce(into: Set()) { $0.insert($1) }
        }
        XCTAssertEqual(tokens, ["access-two"])
        XCTAssertEqual(stub.requests.count, 1)
    }

    func testSigningOutDuringARefreshEndsWhatItBrought() async throws {
        let stub = await Stub { $0.path.hasSuffix("refresh") ? .tokens("two", after: .milliseconds(300)) : .json([:]) }
        let server = try await signIn(stub)
        let session = servers.session(of: server)
        let refresh = Task { try await session.token(refused: "access-one") }
        // Under way for sure, however busy the computer is.
        while !stub.requests.contains(where: { $0.path.hasSuffix("refresh") }) {
            try await Task.sleep(for: .milliseconds(10))
        }
        await session.signOut()
        _ = try? await refresh.value
        XCTAssertEqual(stub.requests.last?.json, ["refresh_token": "refresh-two"])
        XCTAssertNil(Keychain.read(server.id.uuidString))
    }

    func testASignInTooOldIsSaidEveryTime() async throws {
        let stub = await Stub { _ in .json(["code": "app.sign_in_expired"], status: 401) }
        let plugin = try await ServersPlugin(server: signIn(stub))
        for _ in 0..<2 {
            await refused("app.sign_in_expired") { try await ask(plugin.token, ["refused": "access-one"]) }
        }
        let gone = await Stub { _ in .json(["code": "app.sign_in_again"], status: 401) }
        let other = try await ServersPlugin(server: signIn(gone))
        for _ in 0..<2 {
            await refused("signed_out") { try await ask(other.token, ["refused": "access-one"]) }
        }
        XCTAssertEqual(gone.requests.count, 1)
    }

    // MARK: - One view, one server

    func testAPageReachesOnlyItsServer() async throws {
        let stub = await Stub { _ in .json([:]) }
        let a = try await signIn(stub, person: "anna", tokens: "a")
        let page = ServersPlugin(server: a)
        let b = try await signIn(stub, person: "bruno", tokens: "b")
        servers.activate(a.id)

        await refused("not_its_own") { try await ask(page.activate, ["id": b.id.uuidString]) }
        await refused("not_its_own") { try await ask(page.remove, ["id": b.id.uuidString]) }
        await refused("not_its_own") { try await ask(page.signIn, ["url": "https://elsewhere.example.com"]) }
        XCTAssertEqual(servers.active, a)
        let seen = try await ask(page.list)["servers"] as? [[String: String]]
        XCTAssertEqual(seen?.map { $0["id"] }, [a.id.uuidString])

        // Still open while another one is chosen: it has its own token, and no say.
        servers.activate(b.id)
        let token = try await ask(page.token)["token"] as? String
        XCTAssertEqual(token, "access-a")
        let task = Asked("/api/v1/files/1")
        try await load(task, of: a)
        XCTAssertEqual(stub.requests.last?.headers["authorization"], "Bearer access-a")
        await refused("not_its_own") { try await ask(page.activate) }
        XCTAssertEqual(servers.active, b)

        // The list chooses any.
        servers.activate(nil)
        try await ask(ServersPlugin(server: nil).activate, ["id": a.id.uuidString])
        XCTAssertEqual(servers.active, a)
    }

    func testTheSamePersonOnTheSameServerIsThereOnce() async throws {
        let stub = await Stub { _ in .json([:]) }
        let first = try await signIn(stub, tokens: "one")
        let other = try await signIn(stub, person: "bruno", tokens: "b")
        let again = try await signIn(stub, tokens: "two")
        XCTAssertEqual(again.id, first.id)
        XCTAssertEqual(servers.all.map(\.id), [first.id, other.id])
        XCTAssertEqual(stub.requests.last?.json, ["refresh_token": "refresh-one"])
        XCTAssertEqual(Keychain.read(first.id.uuidString), "refresh-two")
    }

    func testStorageLeftBehindGoesAtLaunch() async throws {
        let server = try await signIn(await Stub { _ in .json([:]) })
        let left = UUID()
        for id in [left, server.id] {
            let cookie = HTTPCookie(properties: [.name: "a", .value: "b", .domain: "localhost", .path: "/"])!
            await WKWebsiteDataStore(forIdentifier: id).httpCookieStore.setCookie(cookie)
        }
        // WebKit lets go of a store some time after it was used.
        for _ in 0..<20 {
            await servers.removeOldStorage()
            if await !WKWebsiteDataStore.allDataStoreIdentifiers.contains(left) { break }
            try await Task.sleep(for: .milliseconds(200))
        }
        let ids = await WKWebsiteDataStore.allDataStoreIdentifiers
        XCTAssertFalse(ids.contains(left))
        XCTAssertTrue(ids.contains(server.id))
    }

    // MARK: - Files

    func testOnlyTheAppGetsFiles() async throws {
        let stub = await Stub { _ in .init(body: Data("file".utf8)) }
        let server = try await signIn(stub)
        for origin in ["null", "https://elsewhere.example.com"] {
            let task = Asked("/api/v1/files/1", ["Origin": origin])
            try await load(task, of: server)
            XCTAssertNotNil(task.failure)
        }
        XCTAssertEqual(stub.requests.count, 0)
        let task = Asked("/api/v1/files/1", ["Origin": "capacitor://localhost", "If-None-Match": "\"1\""])
        try await load(task, of: server)
        XCTAssertEqual(task.body, Data("file".utf8))
        // An answer without a body is one the page could not show.
        XCTAssertNil(stub.requests[0].headers["if-none-match"])
    }

    func testADownloadWaitsForWhoReadsIt() async throws {
        let size = 64 << 20
        let stub = await Stub { _ in .init(body: Data(count: size)) }
        let download = Download(URLRequest(url: stub.url))
        let (body, _) = try await download.start()
        try await Task.sleep(for: .seconds(2))
        XCTAssertLessThan(download.held, Download.limit * 2)
        XCTAssertLessThan(stub.bytes, size / 2)
        var read = 0
        for try await part in body { read += part.count }
        XCTAssertEqual(read, size)
    }

    func testADownloadNobodyReadsStops() async throws {
        let size = 64 << 20
        let stub = await Stub { _ in .init(body: Data(count: size)) }
        _ = try await Download(URLRequest(url: stub.url)).start().1
        try await Task.sleep(for: .seconds(1))
        XCTAssertLessThan(stub.bytes, size / 2)
    }

    func testAFileArrivesInPieces() async throws {
        let plugin = ServersPlugin(server: nil)
        let piece = { (text: String) in Data(text.utf8).base64EncodedString() }
        let file = try await ask(plugin.write, ["data": piece("one ")])["file"] as! String
        try await ask(plugin.write, ["file": file, "data": piece("two")])
        let written = Servers.files(of: nil).appending(path: file)
        XCTAssertEqual(try String(contentsOf: written, encoding: .utf8), "one two")
        await refused("not_syna") { try await ask(plugin.write, ["file": "../x", "data": piece("x")]) }
        await refused("not_syna") { try await ask(plugin.open, ["file": "../x", "name": "x"]) }
    }

    func testAFileLeftHalfwayGoes() async throws {
        let stub = await Stub { _ in .json([:]) }
        let write = { (server: Server) in
            let plugin = ServersPlugin(server: server)
            let file = try await self.ask(plugin.write, ["data": "YQ=="])["file"] as! String
            return Servers.files(of: server.id).appending(path: file).path
        }
        let kept = try await signIn(stub, person: "bruno"), gone = try await signIn(stub)
        let first = try await write(kept), second = try await write(gone)
        XCTAssertTrue(FileManager.default.fileExists(atPath: second))
        await servers.remove(gone.id)
        XCTAssertFalse(FileManager.default.fileExists(atPath: second))
        XCTAssertTrue(FileManager.default.fileExists(atPath: first))
        // The next view, also of the next launch.
        await servers.removeOldStorage()
        XCTAssertFalse(FileManager.default.fileExists(atPath: first))
    }

    func testADownloadStoppedBeforeItStartsEnds() async throws {
        let stub = await Stub { _ in .json([:]) }
        let download = Download(URLRequest(url: stub.url))
        download.cancel()
        try await Task.sleep(for: .milliseconds(300))
        let ended = expectation(description: "It says it was stopped")
        Task {
            do { _ = try await download.start() } catch { ended.fulfill() }
        }
        await fulfillment(of: [ended], timeout: 5)
    }

    /// A page somebody wrote, sent as the server sends it, in the frame the app opens it in.
    func testAPageSomebodyWroteReachesNothing() async throws {
        let api = "capacitor://localhost/api/v1/files"
        let html = """
            <script>fetch('\(api)/fetch').catch(() => {}); fetch('http://HERE/ran', { mode: 'no-cors' })</script>
            <img src='\(api)/img'><img referrerpolicy='unsafe-url' src='\(api)/img-unsafe'>
            <script src='\(api)/script'></script><video autoplay muted src='\(api)/video'></video>
            <link rel='stylesheet' href='\(api)/style'><iframe src='\(api)/frame'></iframe>
            """
        // The policy of the server, and none, as if the page depended on this side alone.
        for policy in [
            "sandbox allow-scripts; frame-src 'none'; default-src http: https: data: blob:; "
                + "script-src 'unsafe-inline' 'unsafe-eval' http: https: blob:; connect-src http: https: ws: wss:",
            "sandbox allow-scripts",
        ] {
            let stub = await Stub {
                $0.path.hasSuffix("/document")
                    ? .init(headers: ["Content-Type": "text/html", "Content-Security-Policy": policy,
                        "Referrer-Policy": "no-referrer"], body: Data(html.replacing("HERE", with: $0.headers["host"] ?? "").utf8))
                    : .json([:])
            }
            let configuration = WKWebViewConfiguration()
            configuration.websiteDataStore = .nonPersistent()
            configuration.setURLSchemeHandler(
                ServerFiles(app: Host(), server: try await signIn(stub)), forURLScheme: "capacitor")
            let view = WKWebView(frame: CGRect(x: 0, y: 0, width: 300, height: 300), configuration: configuration)
            view.load(URLRequest(url: URL(string: "capacitor://localhost/w/acme")!))
            try await Task.sleep(for: .seconds(4))
            let asked = Set(stub.requests.map(\.path).filter { $0.hasPrefix("/api/v1/files") || $0.hasSuffix("/document") || $0 == "/ran" })
            // It runs and reaches the rest of the web, as in a browser.
            XCTAssertEqual(asked, ["/api/v1/html-pages/1/document", "/api/v1/files/own", "/ran"], policy)
        }
    }

    /// Answers a request of the page of a server, as its view would.
    private func load(_ task: Asked, of server: Server) async throws {
        let files = ServerFiles(app: Nothing(), server: server)
        let view = WKWebView()
        files.webView(view, start: task)
        for _ in 0..<100 where !task.done { try await Task.sleep(for: .milliseconds(50)) }
        XCTAssertTrue(task.done)
    }
}

/// The page of the app, with an image of its own and the frame of somebody's page.
private final class Host: NSObject, WKURLSchemeHandler {
    func webView(_ webView: WKWebView, start task: WKURLSchemeTask) {
        let html = """
            <img src='/api/v1/files/own'>
            <iframe sandbox='allow-scripts' referrerpolicy='no-referrer' src='/api/v1/html-pages/1/document'></iframe>
            """
        task.didReceive(HTTPURLResponse(
            url: task.request.url!, statusCode: 200, httpVersion: nil, headerFields: ["Content-Type": "text/html"])!)
        task.didReceive(Data(html.utf8))
        task.didFinish()
    }

    func webView(_ webView: WKWebView, stop task: WKURLSchemeTask) {}
}

private final class Nothing: NSObject, WKURLSchemeHandler {
    func webView(_ webView: WKWebView, start task: WKURLSchemeTask) {}
    func webView(_ webView: WKWebView, stop task: WKURLSchemeTask) {}
}

private final class Asked: NSObject, WKURLSchemeTask {
    let request: URLRequest
    private(set) var body = Data()
    private(set) var failure: Error?
    private(set) var done = false

    init(_ path: String, _ headers: [String: String] = [:]) {
        var request = URLRequest(url: URL(string: "capacitor://localhost\(path)")!)
        for (name, value) in headers { request.setValue(value, forHTTPHeaderField: name) }
        self.request = request
    }

    func didReceive(_ response: URLResponse) {}
    func didReceive(_ data: Data) { body += data }
    func didFinish() { done = true }
    func didFailWithError(_ error: Error) {
        failure = error
        done = true
    }
}
