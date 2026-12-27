import Capacitor
import XCTest

@testable import App

@MainActor
final class PhoneTests: XCTestCase {
    private let place = Waiting.Place(id: UUID(), host: "syna.example.com", person: "anna@example.com", maxBytes: 5 << 20)
    private let store = Waiting(
        folder: FileManager.default.temporaryDirectory.appending(path: "waiting-\(UUID().uuidString)"),
        defaults: UserDefaults(suiteName: "tests")!)

    override func setUp() async throws {
        store.set(places: [place])
    }

    override func tearDown() async throws {
        Links.shared.forget()
        for server in Servers.shared.all { await Servers.shared.remove(server.id) }
        try? FileManager.default.removeItem(at: store.folder)
        Keychain.delete("lock")
    }

    private func file(_ name: String, _ data: Data) throws -> URL {
        let folder = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        try data.write(to: folder.appending(path: name))
        return folder.appending(path: name)
    }

    // MARK: - Shared to Syna

    func testWhatWaitsComesBackWholeAndIsNotReadable() throws {
        let data = Data((0..<(2 << 20) + 7).map { UInt8(truncatingIfNeeded: $0 / 5) })
        let item = Waiting.Item(id: UUID(), at: .now, url: "https://example.com/secret", note: "secret words")
        try store.add(item, files: [try file("van.jpg", data), try file("empty.txt", Data())], for: place)

        let found = try XCTUnwrap(store.items(of: place.id).first)
        XCTAssertEqual(found.note, "secret words")
        XCTAssertEqual(found.files.map(\.name), ["van.jpg", "empty.txt"])
        XCTAssertEqual(found.files[0].type, "image/jpeg")
        XCTAssertEqual(found.files[0].size, data.count)
        var read = Data()
        for piece in 0..<3 { read += try store.read(item.id, of: place.id, file: 0, piece: piece) }
        XCTAssertEqual(read, data)
        XCTAssertEqual(try store.read(item.id, of: place.id, file: 1, piece: 0), Data())

        let home = store.folder.appending(path: "\(place.id.uuidString)/\(item.id.uuidString)")
        XCTAssertNil(try Data(contentsOf: home.appending(path: "item")).range(of: Data("secret".utf8)))
        XCTAssertNil(try Data(contentsOf: home.appending(path: "0")).range(of: data[1000..<1040]))
        // A piece put in the place of another does not open.
        XCTAssertThrowsError(try {
            try FileManager.default.removeItem(at: home.appending(path: "1"))
            try FileManager.default.copyItem(at: home.appending(path: "0"), to: home.appending(path: "1"))
            _ = try store.read(item.id, of: place.id, file: 1, piece: 0)
        }())
    }

    func testWhatIsKeptAgainDoesNotStartItsDaysAgain() throws {
        for days in [29.0, 31] {
            let at = Date.now.addingTimeInterval(-days * 86_400)
            try store.add(.init(id: UUID(), at: at, text: "of \(Int(days))"), files: [], for: place)
        }
        store.dropOld(of: place.id)
        XCTAssertEqual(store.items(of: place.id).map(\.text), ["of 29"])
    }

    func testAFileTooLargeLeavesNothingBehind() throws {
        let large = try file("film.mov", Data(count: (5 << 20) + 1))
        XCTAssertThrowsError(try store.add(.init(id: UUID(), at: .now), files: [large], for: place)) {
            XCTAssertEqual(($0 as? Waiting.TooLarge)?.name, "film.mov")
        }
        let left = try FileManager.default.contentsOfDirectory(
            at: store.folder.appending(path: place.id.uuidString), includingPropertiesForKeys: nil)
        XCTAssertEqual(left, [])
    }

    func testFilesTooLargeTogetherAreRefusedBeforeAnyIsKept() throws {
        let small = Waiting.Place(id: UUID(), host: "b.example.com", person: "b", maxBytes: 60 << 20)
        store.set(places: [small])
        let files = try (0..<2).map { try file("\($0).mov", Data(count: 51 << 20)) }
        XCTAssertThrowsError(try store.add(.init(id: UUID(), at: .now), files: files, for: small)) {
            XCTAssertTrue($0 is Waiting.TooMuch)
        }
        XCTAssertEqual(try FileManager.default.contentsOfDirectory(atPath: store.folder.appending(path: small.id.uuidString).path), [])
    }

    func testNothingIsKeptForAServerTakenOutMeanwhile() async throws {
        // Also when it goes while a large file is being written.
        let large = try file("film.mov", Data(count: 5 << 20)), store = store, place = place
        for wait in [0, 2, 5, 10] {
            store.set(places: [place])
            let saving = Task.detached { try store.add(.init(id: UUID(), at: .now), files: [large], for: place) }
            try await Task.sleep(for: .milliseconds(wait))
            store.keepOnly([])
            _ = await saving.result
            XCTAssertFalse(FileManager.default.fileExists(atPath: store.folder.appending(path: place.id.uuidString).path))
        }
        XCTAssertThrowsError(try store.add(.init(id: UUID(), at: .now), files: [], for: place)) {
            XCTAssertTrue($0 is Waiting.Gone)
        }
        XCTAssertEqual(try FileManager.default.contentsOfDirectory(atPath: store.folder.path), [])
    }

    func testWhatAStoppedShareLeftIsEmptied() throws {
        let folder = try file("van.jpg", Data(count: 9)).deletingLastPathComponent()
        Waiting.empty(folder)
        XCTAssertEqual(try FileManager.default.contentsOfDirectory(atPath: folder.path), [])
    }

    func testNothingIsCopiedOnceTheShareIsGivenUp() async throws {
        let parent = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        let copies = Copies(in: parent), lent = try file("van.jpg", Data(count: 20 << 20))
        XCTAssertNotNil(copies.keep(lent, named: "a.jpg", number: 0))
        // Many still arriving when the person cancels, and one after.
        let arriving = (1..<20).map { number in
            Task.detached { copies.keep(lent, named: "a.jpg", number: number) }
        }
        await copies.end()
        XCTAssertFalse(FileManager.default.fileExists(atPath: copies.folder.path))
        for one in arriving { _ = await one.value }
        XCTAssertNil(copies.keep(lent, named: "a.jpg", number: 20))
        XCTAssertFalse(FileManager.default.fileExists(atPath: copies.folder.path))
    }

    func testWhatWaitsGoesWithItsServer() async throws {
        let stub = await Stub { _ in .json([:]) }
        let tokens = Tokens(access_token: "a", refresh_token: "r", expires_in: 900)
        try await Servers.shared.add(url: stub.url, tokens: tokens, personId: "anna", person: "anna@example.com")
        let server = try XCTUnwrap(Servers.shared.active)
        let here = try XCTUnwrap(Waiting.shared.places.first)
        XCTAssertEqual(here.id, server.id)
        XCTAssertEqual(here.person, "anna@example.com")
        let item = Waiting.Item(id: UUID(), at: .now, note: "x")
        try Waiting.shared.add(item, files: [], for: here)

        // Only the page of its server sees it.
        let other = Server(id: UUID(), url: stub.url, personId: "b", person: "b")
        let seen = try await ask(PhonePlugin(server: other).waiting)["items"] as? [Any]
        XCTAssertEqual(seen?.count, 0)
        let own = try await ask(PhonePlugin(server: server).waiting, ["maxBytes": 1234])["items"] as? [[String: Any]]
        XCTAssertEqual(own?.first?["id"] as? String, item.id.uuidString.lowercased())
        XCTAssertEqual(Waiting.shared.places.first?.maxBytes, 1234)

        await Servers.shared.remove(server.id)
        XCTAssertEqual(Waiting.shared.items(of: server.id).count, 0)
        XCTAssertEqual(Waiting.shared.places.count, 0)
    }

    private func ask(
        _ method: (CAPPluginCall) -> Void, _ options: [String: Any] = [:]
    ) async throws -> [String: Any] {
        try await withCheckedThrowingContinuation { answered in
            method(CAPPluginCall(
                callbackId: UUID().uuidString, methodName: "", options: options,
                success: { result, _ in answered.resume(returning: result?.data ?? [:]) },
                error: { _ in answered.resume(throwing: URLError(.unknown)) })!)
        }
    }

    // MARK: - The lock

    func testItLocksAfterTheTimeAndOpensOnlyForThePerson() async throws {
        let lock = Lock()
        XCTAssertFalse(lock.locked)
        var now = ContinuousClock.now
        var asked = 0
        var own = true
        lock.now = { now }
        lock.ask = { _ in
            asked += 1
            if !own { throw Lock.Cancelled() }
        }
        own = false
        do {
            try await lock.set(60)
            XCTFail("Turned on by somebody else")
        } catch {}
        XCTAssertNil(lock.after)
        own = true
        try await lock.set(60)
        XCTAssertTrue(PushVault.quiet, "Notifications say nothing of what is inside")
        XCTAssertEqual(Lock().locked, true, "A new start is locked")
        XCTAssertEqual(Lock().opened, false, "And no page has started")

        lock.leave()
        now += .seconds(59)
        lock.enter(nil)
        XCTAssertFalse(lock.locked)

        lock.leave()
        now += .seconds(60)
        own = false
        asked = 0
        lock.enter(nil)
        XCTAssertTrue(lock.locked)
        try await Task.sleep(for: .milliseconds(100))
        XCTAssertEqual(asked, 1)
        // Refused, it does not ask again by itself when the question of the system goes away.
        lock.enter(nil)
        try await Task.sleep(for: .milliseconds(100))
        XCTAssertEqual(asked, 1)
        XCTAssertTrue(lock.locked)
        do {
            try await lock.set(nil)
            XCTFail("Turned off while locked")
        } catch {}
        own = true
        await lock.unlock()
        XCTAssertFalse(lock.locked)
        try await lock.set(nil)
        XCTAssertFalse(Lock().locked)
    }

    func testLeavingWhileAskedIsNoted() async throws {
        let lock = Lock(), scene = UIApplication.shared.connectedScenes.first as? UIWindowScene
        XCTAssertNotNil(scene)
        var now = ContinuousClock.now
        lock.now = { now }
        lock.ask = { _ in }
        try await lock.set(60)

        // They go away for a minute in the middle of the question, and come back.
        func away() {
            lock.resign(scene)
            XCTAssertTrue(lock.covered)
            lock.leave()
            now += .seconds(60)
            lock.enter(scene)
            XCTAssertTrue(lock.locked)
        }
        lock.ask = { _ in away() }
        try await lock.set(0)
        XCTAssertFalse(lock.locked, "It was them")
        XCTAssertFalse(lock.covered)

        lock.ask = { _ in
            away()
            throw Lock.Cancelled()
        }
        do {
            try await lock.set(nil)
            XCTFail("Turned off without an answer")
        } catch {}
        XCTAssertTrue(lock.locked)
        XCTAssertTrue(lock.covered)
        lock.ask = { _ in }
        await lock.unlock()
        XCTAssertFalse(lock.covered)
    }

    // MARK: - Links

    private func link(_ url: String) -> URL {
        URL(string: "syna://open")!.appending(queryItems: [URLQueryItem(name: "url", value: url)])
    }

    func testALinkIsOnlyAPageOfAServer() {
        let page = "https://syna.example.com/w/acme/p/a?view=1&x=%20#here"
        XCTAssertEqual(Links.address(in: link(page))?.absoluteString, page)
        for wrong in [
            "http://syna.example.com/w/a", "javascript:alert(1)", "https://user@syna.example.com/w/a", "/w/a",
            "https://syna.example.com/api/v1/files/1", "https://syna.example.com//App/authorize",
        ] {
            XCTAssertNil(Links.address(in: link(wrong)), wrong)
        }
        XCTAssertNil(Links.address(in: URL(string: "syna://signed-in?url=https://syna.example.com/w/a")!))
    }

    func testALinkOpensItsServerAndAnUnknownOneIsOnlyNamed() async throws {
        let servers = Servers.shared, links = Links.shared
        let stub = await Stub { _ in .json([:]) }, other = await Stub { _ in .json([:]) }
        let tokens = Tokens(access_token: "a", refresh_token: "r", expires_in: 900)
        try await servers.add(url: stub.url, tokens: tokens, personId: "a", person: "a@example.com")
        let first = try XCTUnwrap(servers.active)
        try await servers.add(url: other.url, tokens: tokens, personId: "a", person: "a@example.com")
        let second = try XCTUnwrap(servers.active)

        links.receive(link("\(stub.url.absoluteString)/w/acme?x=1#y"))
        XCTAssertEqual(servers.active, first)
        XCTAssertEqual(links.take(for: second), .none)
        XCTAssertEqual(links.take(for: first), .path("/w/acme?x=1#y"))
        XCTAssertEqual(links.take(for: first), .none)

        links.receive(link("https://unknown.example.com/w/a"))
        XCTAssertEqual(servers.all.count, 2)
        XCTAssertEqual(servers.active, first)
        XCTAssertEqual(links.take(for: first), .unknown("https://unknown.example.com"))
        // It stays for the list of the servers, until the person says no.
        XCTAssertEqual(links.take(for: nil), .unknown("https://unknown.example.com"))
        links.forget()
        XCTAssertEqual(links.take(for: nil), .none)
    }
}
