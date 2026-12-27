import WebKit
import XCTest

@testable import App

@MainActor
final class WidgetTests: XCTestCase {
    private let widgets = Widgets.shared
    private let tokens = Tokens(access_token: "a", refresh_token: "r", expires_in: 900)

    private let onScreen = Widgets.shared.wanted

    override func setUp() async throws {
        widgets.setQuiet(false)
        widgets.wanted = { Set(Servers.shared.all.map(\.id)) }
    }

    override func tearDown() async throws {
        Links.shared.forget()
        for server in Servers.shared.all { await Servers.shared.remove(server.id) }
        widgets.setQuiet(false)
        widgets.wanted = onScreen
    }

    private nonisolated static func feed(_ title: String = "Secret offer", due: String? = nil) -> Stub.Answer {
        let row = { (title: String, due: Any) -> [String: Any] in
            ["id": UUID().uuidString.lowercased(), "title": title, "project_name": "Secret project", "due": due]
        }
        let far = Glance.day(Date() + 30 * 24 * 3600)
        return .json(["tasks": [row(title, due ?? Glance.day(.now)), row("Far", far), row("Never", NSNull())]])
    }

    private func signIn(_ stub: Stub, _ person: String = "a") async throws -> Server {
        try await Servers.shared.add(url: stub.url, tokens: tokens, personId: person, person: "\(person)@example.com")
        await widgets.refresh()
        return try XCTUnwrap(Servers.shared.active)
    }

    func testWhatIsDueSoonIsKeptAndIsNotReadable() async throws {
        let stub = await Stub { $0.path.contains("/me/tasks/feed") ? Self.feed() : .json([:]) }
        let server = try await signIn(stub)
        let rows = try XCTUnwrap(widgets.store.rows(of: server.id)).rows
        XCTAssertEqual(rows.map(\.title), ["Secret offer"])
        XCTAssertEqual(rows.map(\.day), [Glance.day(.now)])
        let files = try FileManager.default.contentsOfDirectory(at: widgets.store.folder, includingPropertiesForKeys: nil)
        XCTAssertGreaterThanOrEqual(files.count, 2)
        for file in files {
            let data = try Data(contentsOf: file)
            for word in ["Secret", "example.com", "localhost"] { XCTAssertNil(data.range(of: Data(word.utf8))) }
        }
        // No token is there, in any form.
        let known = try XCTUnwrap(widgets.store.known)
        let all = String(decoding: try JSONEncoder().encode(known), as: UTF8.self)
        XCTAssertFalse(all.contains("token"))
        XCTAssertEqual(known.active, server.id)
    }

    func testWithTheLockOnOnlyDaysAreKept() async throws {
        let stub = await Stub { $0.path.contains("/me/tasks/feed") ? Self.feed() : .json([:]) }
        let server = try await signIn(stub)
        let bare = [Glance.Row(day: Glance.day(.now))]
        // What was there loses its names at once, and what comes next never has them.
        widgets.setQuiet(true)
        XCTAssertEqual(widgets.store.rows(of: server.id)?.rows, bare)
        await widgets.refresh()
        XCTAssertEqual(widgets.store.rows(of: server.id)?.rows, bare)
    }

    func testTheLockOfTheAppIsTheOneOfTheWidgets() async throws {
        let lock = Lock()
        lock.ask = { _ in }
        try await lock.set(0)
        XCTAssertEqual(widgets.store.known?.quiet, true)
        try await lock.set(nil)
        XCTAssertEqual(widgets.store.known?.quiet, false)
    }

    func testNothingIsLeftOfAServerThatIsOut() async throws {
        let stub = await Stub { $0.path.contains("/me/tasks/feed") ? Self.feed() : .json([:]) }
        let server = try await signIn(stub)
        XCTAssertNotNil(widgets.store.rows(of: server.id))
        await Servers.shared.session(of: server).signOut()
        XCTAssertNil(widgets.store.rows(of: server.id))
        await Servers.shared.remove(server.id)
        XCTAssertEqual(widgets.store.known?.places, [])
    }

    func testAnEndedSessionClearsAndNoNetworkDoesNot() async throws {
        let state = Box(200)
        let stub = await Stub { request in
            if state.value == 500 { return .json([:], status: 500) }
            if request.path.contains("/me/tasks/feed") { return state.value == 200 ? Self.feed() : .json([:], status: 401) }
            if request.path.contains("/refresh") { return .json(["code": "app.sign_in_expired"], status: 401) }
            return .json([:])
        }
        let server = try await signIn(stub)
        state.value = 500
        await widgets.refresh()
        XCTAssertNotNil(widgets.store.rows(of: server.id))
        state.value = 401
        await widgets.refresh()
        XCTAssertNil(widgets.store.rows(of: server.id))
    }

    func testAnAnswerThatComesAfterTheSignOutIsNotKept() async throws {
        let slow = Box(false)
        let stub = await Stub { request in
            guard request.path.contains("/me/tasks/feed") else { return .json([:]) }
            var answer = Self.feed()
            if slow.value { answer.after = .milliseconds(600) }
            return answer
        }
        let server = try await signIn(stub)
        slow.value = true
        let late = Task { await widgets.refresh() }
        try await Task.sleep(for: .milliseconds(200))
        await Servers.shared.session(of: server).signOut()
        await late.value
        XCTAssertNil(widgets.store.rows(of: server.id))
    }

    func testTheDaysPassWithoutTheApp() throws {
        let now = try XCTUnwrap(ISO8601DateFormatter().date(from: "2026-12-27T11:00:00Z"))
        let rows = Glance.Rows(at: now, rows: ["2026-12-20", "2026-12-27", "2026-12-28"].map {
            .init(day: $0, id: UUID(), title: "x")
        })
        let today = Glance.shown(rows, at: now, quiet: false)
        XCTAssertEqual([today.late, today.today, today.rows.count], [1, 1, 2])
        XCTAssertNil(today.since)
        let tomorrow = Glance.shown(rows, at: now + 24 * 3600, quiet: true)
        XCTAssertEqual([tomorrow.late, tomorrow.today, tomorrow.rows.count], [2, 1, 0])
        XCTAssertEqual(tomorrow.since, now)
    }

    func testADateOfTheServerIsTheDayItIsHere() {
        XCTAssertEqual(Glance.day(due: "2026-12-27"), "2026-12-27")
        let noon = ISO8601DateFormatter().date(from: "2026-12-27T23:30:00Z")!
        for text in ["2026-12-27T23:30:00Z", "2026-12-27T23:30:00.123+00:00", "2026-12-27T23:30Z", "2026-12-28T01:30:00+02:00"] {
            XCTAssertEqual(Glance.day(due: text), Glance.day(noon), text)
        }
        XCTAssertEqual(Glance.day(due: "2026-12-27T23:30:00"), "2026-12-27")
    }

    /// Two accounts on one server: the link opens the one of the widget. Anybody can write such a
    /// link, so without the key it chooses nothing and begins nothing.
    func testOnlyALinkOfAWidgetChoosesTheAccountAndBegins() async throws {
        let stub = await Stub { _ in .json(["tasks": []]) }
        let first = try await signIn(stub), second = try await signIn(stub, "b")
        let known = try XCTUnwrap(widgets.store.known)
        let place = try XCTUnwrap(known.places.first { $0.id == first.id })
        let links = Links.shared

        links.receive(try XCTUnwrap(Glance.link("/capture", to: place, key: "guessed", start: .voice)))
        XCTAssertEqual(Servers.shared.active, second)
        XCTAssertEqual(links.take(for: second), .path("/capture"))

        links.receive(try XCTUnwrap(Glance.link("/capture", to: place, key: known.key, start: .voice)))
        XCTAssertEqual(Servers.shared.active, first)
        XCTAssertEqual(links.take(for: second), .none)
        XCTAssertEqual(links.take(for: first), .path("/capture", start: .voice))
        XCTAssertEqual(links.take(for: first), .none)
    }
    /// The account of the widget went away, or its server is another: nothing opens, and nothing
    /// begins, in the account that is left.
    func testAWidgetOfAnAccountThatIsGoneOpensNothing() async throws {
        let stub = await Stub { _ in .json(["tasks": []]) }
        let first = try await signIn(stub), second = try await signIn(stub, "b")
        let known = try XCTUnwrap(widgets.store.known)
        let place = try XCTUnwrap(known.places.first { $0.id == first.id })
        let links = Links.shared
        let link = try XCTUnwrap(Glance.link("/capture", to: place, key: known.key, start: .photo))

        let elsewhere = Glance.Place(id: first.id, url: URL(string: "https://other.example.com")!, person: "a")
        links.receive(try XCTUnwrap(Glance.link("/capture", to: elsewhere, key: known.key, start: .photo)))
        XCTAssertNil(links.waiting)
        // Only a capture is begun.
        links.receive(try XCTUnwrap(Glance.link("/tasks", to: place, key: known.key, start: .photo)))
        XCTAssertEqual(links.take(for: first), .path("/tasks"))

        // Gone while the link waits, then before it is touched.
        links.receive(link)
        await Servers.shared.remove(first.id)
        XCTAssertEqual(links.take(for: second), .none)
        links.receive(link)
        XCTAssertNil(links.waiting)
        XCTAssertEqual(links.take(for: second), .none)
    }

    func testWithTheLockOnTheSettingsNameNobody() async throws {
        let stub = await Stub { _ in .json(["tasks": []]) }
        _ = try await signIn(stub)
        let host = try XCTUnwrap(widgets.store.known?.places.first?.host)
        XCTAssertEqual(widgets.store.known?.names, [host])
        _ = try await signIn(stub, "b")
        XCTAssertEqual(widgets.store.known?.names, ["\(host), a@example.com", "\(host), b@example.com"])
        widgets.setQuiet(true)
        XCTAssertEqual(widgets.store.known?.names, [nil, nil])
        XCTAssertEqual(ServerChoice.all.map(\.name), ["The one in use", "Server 1", "Server 2"])
    }

    func testOnlyTheServersOfTheWidgetsAreAskedAndNotOverAndOver() async throws {
        let asked = Box<[String]>([])
        let stub = await Stub { request in
            guard request.path.contains("/me/tasks/feed") else { return .json([:]) }
            asked.value.append(request.headers["authorization"] ?? "")
            return Self.feed()
        }
        widgets.wanted = { [] }
        let first = try await signIn(stub)
        _ = try await signIn(stub, "b")
        let none = await widgets.refresh()
        XCTAssertEqual(none, .noData)
        XCTAssertEqual(asked.value.count, 0)

        widgets.wanted = { [first.id] }
        let one = await widgets.refresh(after: Widgets.pause)
        XCTAssertEqual(one, .newData)
        XCTAssertEqual(asked.value.count, 1)
        XCTAssertNil(widgets.store.rows(of: try XCTUnwrap(Servers.shared.active).id))
        let soon = await widgets.refresh(after: Widgets.pause)
        XCTAssertEqual(soon, .noData)
        XCTAssertEqual(asked.value.count, 1)
        // Leaving the app is always worth it.
        await widgets.refresh()
        XCTAssertEqual(asked.value.count, 2)
    }

    func testANotificationIsAnsweredInTimeWithWhatHappened() async throws {
        let state = Box(200)
        let stub = await Stub { request in
            guard request.path.contains("/me/tasks/feed") else { return .json([:]) }
            if state.value == 0 {
                var late = Self.feed()
                late.after = .seconds(3)
                return late
            }
            return state.value == 200 ? Self.feed() : .json([:], status: state.value)
        }
        let server = try await signIn(stub)
        let good = await widgets.refresh(within: .seconds(5))
        XCTAssertEqual(good, .newData)
        state.value = 500
        let bad = await widgets.refresh(within: .seconds(5))
        XCTAssertEqual(bad, .failed)
        state.value = 0
        widgets.store.forget(server.id)
        let start = ContinuousClock.now
        let late = await widgets.refresh(within: .milliseconds(300))
        XCTAssertEqual(late, .failed)
        XCTAssertLessThan(.now - start, .seconds(2))
        // What was under way is not thrown away.
        await widgets.refresh()
        XCTAssertNotNil(widgets.store.rows(of: server.id))
    }

    /// The place for it cannot be written: nothing new is there, and it is tried again at once.
    func testWhatCouldNotBeKeptIsNotCalledAnUpdate() async throws {
        let stub = await Stub { $0.path.contains("/me/tasks/feed") ? Self.feed() : .json([:]) }
        let file = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        try Data().write(to: file)
        let store = widgets.store
        defer { widgets.store = store }
        widgets.store = Glance(folder: file.appending(path: "Widgets"))
        let server = try await signIn(stub)
        let bad = await widgets.refresh()
        XCTAssertEqual(bad, .failed)
        widgets.store = store
        let good = await widgets.refresh(after: Widgets.pause)
        XCTAssertEqual(good, .newData)
        XCTAssertNotNil(store.rows(of: server.id))
    }

    /// What changed while an answer was on its way, or just after it, is asked for once more.
    func testANotificationIsNeverLeftOut() async throws {
        let title = Box("Before"), asked = Box(0)
        let stub = await Stub { request in
            guard request.path.contains("/me/tasks/feed") else { return .json([:]) }
            asked.value += 1
            var answer = Self.feed(title.value)
            answer.after = .milliseconds(400)
            return answer
        }
        let server = try await signIn(stub)
        let before = asked.value
        let slow = Task { await widgets.refresh() }
        try await Task.sleep(for: .milliseconds(200))
        title.value = "During"
        async let one = widgets.refresh(within: .seconds(5))
        async let two = widgets.refresh(within: .seconds(5))
        let both = await [one, two]
        XCTAssertEqual(both, [.newData, .newData])
        await slow.value
        XCTAssertEqual(widgets.store.rows(of: server.id)?.rows.first?.title, "During")
        XCTAssertEqual(asked.value, before + 2)

        title.value = "After"
        _ = await widgets.refresh(within: .seconds(5))
        XCTAssertEqual(widgets.store.rows(of: server.id)?.rows.first?.title, "After")
        try await Task.sleep(for: .milliseconds(600))
        XCTAssertEqual(asked.value, before + 3)
    }

    /// Only the camera of the capture, and only while it can take a photo: whatever has the focus.
    func testOnlyTheCameraOfTheCaptureIsPressed() async throws {
        let page = WKWebView()
        page.loadHTMLString(
            """
            <button id="other" onclick="window.pressed = 'other'">x</button>
            <input id="camera" type="file" capture="environment" onclick="window.pressed = id; return false">
            """, baseURL: nil)
        while page.isLoading { try await Task.sleep(for: .milliseconds(50)) }
        let press = { (id: String, before: String) in
            _ = try await page.evaluateJavaScript("window.pressed = 'none'; other.focus(); \(before); true")
            _ = try await page.callAsyncJavaScript(PhonePlugin.camera, arguments: ["id": id], contentWorld: .page)
            return try await page.evaluateJavaScript("window.pressed") as? String
        }
        let good = try await press("camera", "")
        XCTAssertEqual(good, "camera")
        for (id, before) in [("other", ""), ("gone", ""), ("camera", "camera.disabled = true")] {
            let pressed = try await press(id, before)
            XCTAssertEqual(pressed, "none", id)
        }
    }
}

/// Something a test changes while its server answers.
private final class Box<Value>: @unchecked Sendable {
    var value: Value
    init(_ value: Value) { self.value = value }
}
