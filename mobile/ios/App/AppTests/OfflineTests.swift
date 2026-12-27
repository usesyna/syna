import WebKit
import XCTest

@testable import App

@MainActor
final class OfflineTests: XCTestCase {
    private let store = Offline.shared

    override func tearDown() async throws {
        store.now = { .now }
        for server in Servers.shared.all { await Servers.shared.remove(server.id) }
        Keychain.delete("lock")
    }

    private func signIn(_ stub: Stub, _ person: String = "anna") async throws -> UUID {
        let tokens = try JSONDecoder().decode(Tokens.self, from: Stub.Answer.tokens("one").body)
        try await Servers.shared.add(url: stub.url, tokens: tokens, personId: person, person: "\(person)@example.com")
        return try XCTUnwrap(Servers.shared.active?.id)
    }

    private func home(_ server: UUID) -> URL { store.folder.appending(path: server.uuidString) }

    private func keep(_ text: String, _ address: String, _ server: UUID) throws {
        try store.save(Data(text.utf8), type: "application/json", at: address, of: server)
    }

    private func read(_ address: String, _ server: UUID) -> String? {
        (try? store.read(address, of: server, locked: false)).map { String(decoding: $0.1, as: UTF8.self) }
    }

    private func missing(_ address: String, _ server: UUID, locked: Bool = false) -> Offline.Missing? {
        do { _ = try store.read(address, of: server, locked: locked) } catch { return error as? Offline.Missing }
        return nil
    }

    func testWhatIsKeptIsReadAgainAndSaysNothingOnTheDisk() async throws {
        let stub = await Stub { _ in .json([:]) }
        let server = try await signIn(stub)
        // Nothing before the server says it may be.
        try keep("secret words", "GET /pages/secret", server)
        XCTAssertNil(read("GET /pages/secret", server))
        try store.allow(true, server)
        try keep("secret words", "GET /pages/secret", server)
        XCTAssertEqual(read("GET /pages/secret", server), "secret words")
        XCTAssertEqual(missing("GET /pages/secret", server, locked: true), .locked)
        for file in try FileManager.default.contentsOfDirectory(at: home(server), includingPropertiesForKeys: nil) {
            XCTAssertNil(try Data(contentsOf: file).range(of: Data("secret".utf8)))
            XCTAssertFalse(file.lastPathComponent.contains("secret"))
        }
        // One put in the place of another does not open.
        try keep("other", "GET /other", server)
        let names = try FileManager.default.contentsOfDirectory(at: home(server), includingPropertiesForKeys: nil)
            .filter { $0.lastPathComponent != "state" }
        let (first, second) = (try Data(contentsOf: names[0]), try Data(contentsOf: names[1]))
        try first.write(to: names[1])
        try second.write(to: names[0])
        XCTAssertNil(read("GET /pages/secret", server))
        XCTAssertNil(read("GET /other", server))
        // Too large for what is kept, the one of before does not stay in its place.
        try keep("small", "GET /large", server)
        try store.save(Data(count: Offline.largest + 1), type: "image/png", at: "GET /large", of: server)
        XCTAssertNil(read("GET /large", server))
    }

    func testOnceTheServerIsBackOnlyWhatItConfirmsIsShown() async throws {
        let stub = await Stub { _ in .json([:]) }
        let server = try await signIn(stub)
        try store.allow(true, server)
        for name in ["one", "two", "three"] { try keep(name, name, server) }
        XCTAssertNil(store.unconfirmed(of: server))
        try store.challenge(server)
        XCTAssertNil(read("one", server))
        XCTAssertNotNil(store.unconfirmed(of: server))
        try keep("one again", "one", server)
        store.forget("two", of: server)
        XCTAssertEqual(store.unconfirmed(of: server), "three")
        XCTAssertEqual(read("one", server), "one again")
        XCTAssertEqual(missing("three", server), .nothing)
        // Asking twice whether it may be kept does not bring back what waits.
        try store.allow(true, server)
        XCTAssertNil(read("three", server))
    }

    func testAfterSevenDaysOrWithTheClockSetBackNothingOpens() async throws {
        let stub = await Stub { _ in .json([:]) }
        let server = try await signIn(stub)
        try store.allow(true, server)
        try keep("text", "one", server)
        store.now = { .now.addingTimeInterval(6 * 86_400) }
        XCTAssertEqual(read("one", server), "text")
        store.now = { .now.addingTimeInterval(3 * 86_400) }
        XCTAssertEqual(missing("one", server), .expired)
        store.now = { .now.addingTimeInterval(6 * 86_400) }
        XCTAssertEqual(read("one", server), "text")
        store.now = { .now.addingTimeInterval(8 * 86_400) }
        store.clean(keeping: [server])
        XCTAssertEqual(try FileManager.default.contentsOfDirectory(atPath: home(server).path), ["state"])
        store.now = { .now }
        XCTAssertEqual(missing("one", server), .expired)
        // The server answers again: it starts from nothing.
        try store.allow(true, server)
        XCTAssertEqual(missing("one", server), .nothing)
        try keep("new", "one", server)
        XCTAssertEqual(read("one", server), "new")
    }

    func testOnlyARoundTheServerAllowsMakesTheDaysStartAgain() async throws {
        let stub = await Stub { $0.path.hasSuffix("/refresh") ? .tokens("two") : .json([:]) }
        let server = try await signIn(stub)
        try store.allow(true, server)
        try keep("text", "one", server)
        // A widget or a notification that renews the token says nothing of what is kept.
        store.now = { .now.addingTimeInterval(6 * 86_400) }
        _ = try await Servers.shared.session(of: XCTUnwrap(Servers.shared.active)).token(refused: "access-one")
        XCTAssertNoThrow(try store.left(server))
        store.now = { .now.addingTimeInterval(8 * 86_400) }
        XCTAssertThrowsError(try store.left(server)) { XCTAssertEqual($0 as? Offline.Missing, .expired) }
        // Nor does a round alone, before the setting is known, nor what is kept in it.
        store.now = { .now }
        try store.allow(true, server)
        try store.challenge(server)
        store.now = { .now.addingTimeInterval(6 * 86_400) }
        try store.challenge(server)
        try keep("again", "one", server)
        store.now = { .now.addingTimeInterval(8 * 86_400) }
        XCTAssertEqual(missing("one", server), .expired)
        store.now = { .now }
        try store.allow(true, server)
        store.now = { .now.addingTimeInterval(6 * 86_400) }
        try store.challenge(server)
        try store.allow(true, server)
        try keep("again", "one", server)
        store.now = { .now.addingTimeInterval(12 * 86_400) }
        XCTAssertEqual(read("one", server), "again")
        // Said again a day later without a round, it begins one: all is asked again.
        try store.allow(true, server)
        XCTAssertEqual(missing("one", server), .nothing)
    }

    func testHalfAFileIsNotLeftBehind() throws {
        let file = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        try ServersPlugin.append(Data("one".utf8).base64EncodedString(), to: file, first: true)
        try ServersPlugin.append(Data(" two".utf8).base64EncodedString(), to: file, first: false)
        XCTAssertEqual(try String(contentsOf: file, encoding: .utf8), "one two")
        XCTAssertThrowsError(try ServersPlugin.append("not base64!", to: file, first: false))
        XCTAssertFalse(FileManager.default.fileExists(atPath: file.path))
    }

    func testTheOldestGoFirst() async throws {
        let stub = await Stub { _ in .json([:]) }
        let server = try await signIn(stub)
        try store.allow(true, server)
        let start = Date.now
        for number in 0..<Offline.most { try keep("\(number)", "\(number)", server) }
        store.now = { start.addingTimeInterval(60) }
        XCTAssertEqual(read("0", server), "0")
        try keep("last", "last", server)
        XCTAssertEqual(read("0", server), "0")
        XCTAssertEqual(read("last", server), "last")
        let files = try FileManager.default.contentsOfDirectory(atPath: home(server).path)
        XCTAssertEqual(files.count, Offline.most + 1)
    }

    func testItIsErasedWhenTheServerClosesTheDeviceOut() async throws {
        for (status, code) in [(401, "app.sign_in_again"), (401, "app.sign_in_expired"), (403, "app.disabled")] {
            let stub = await Stub { $0.path.hasSuffix("/refresh") ? .json(["code": code], status: status) : .json([:]) }
            let server = try await signIn(stub)
            try store.allow(true, server)
            try keep("text", "one", server)
            let item = Waiting.Item(id: UUID(), at: .now, text: "not sent")
            let place = try XCTUnwrap(Waiting.shared.places.first { $0.id == server })
            try Waiting.shared.add(item, files: [], for: place)
            _ = try? await Servers.shared.session(of: XCTUnwrap(Servers.shared.active)).token(refused: "access-one")
            XCTAssertFalse(FileManager.default.fileExists(atPath: home(server).path), code)
            XCTAssertNil(Keychain.read("offline.\(server.uuidString)"), code)
            // An answer that comes late keeps nothing.
            XCTAssertThrowsError(try store.allow(true, server))
            try keep("late", "one", server)
            XCTAssertFalse(FileManager.default.fileExists(atPath: home(server).path), code)
            // What was not sent waits for the same person.
            XCTAssertTrue(DeviceSession.isShut(server))
            let again = try await signIn(stub)
            XCTAssertEqual(again, server)
            XCTAssertFalse(DeviceSession.isShut(server))
            XCTAssertEqual(Waiting.shared.items(of: server).map(\.text), ["not sent"])
            await Servers.shared.remove(server)
        }
    }

    func testEachServerHasItsOwnAndOneGoesAlone() async throws {
        let stub = await Stub { _ in .json([:]) }
        let anna = try await signIn(stub), bruno = try await signIn(stub, "bruno")
        for (server, text) in [(anna, "of anna"), (bruno, "of bruno")] {
            try store.allow(true, server)
            try keep(text, "one", server)
        }
        XCTAssertEqual(read("one", anna), "of anna")
        await Servers.shared.remove(anna)
        XCTAssertNil(read("one", anna))
        XCTAssertFalse(FileManager.default.fileExists(atPath: home(anna).path))
        XCTAssertEqual(read("one", bruno), "of bruno")
        // The administrator turned it off.
        try store.allow(false, bruno)
        XCTAssertFalse(FileManager.default.fileExists(atPath: home(bruno).path))
        XCTAssertNil(Keychain.read("offline.\(bruno.uuidString)"))
    }

    func testOnlyImagesAreKeptOfTheFiles() {
        func kept(_ path: String, _ headers: [String: String] = [:]) -> String? {
            var request = URLRequest(url: URL(string: "capacitor://localhost/api/v1\(path)")!)
            for (name, value) in headers { request.setValue(value, forHTTPHeaderField: name) }
            return ServerFiles.keepable(request)
        }
        XCTAssertEqual(kept("/attachments/a/content?size=2"), "IMAGE /api/v1/attachments/a/content?size=2")
        for path in ["/conversations/a/attachments/b/content", "/users/a/avatar", "/workspaces/a/emoji/b/image"] {
            XCTAssertNotNil(kept(path), path)
        }
        XCTAssertNil(kept("/attachments/a/content", ["Range": "bytes=0-1"]))
        for path in ["/exports/a/download", "/memory/items/a/file", "/instance/audit", "/attachments/a/content/b"] {
            XCTAssertNil(kept(path), path)
        }
        XCTAssertTrue(ServerFiles.isAway(URLError(.notConnectedToInternet)))
        XCTAssertTrue(ServerFiles.isAway(Refused(status: 503, code: nil)))
        XCTAssertFalse(ServerFiles.isAway(Refused(status: 500, code: nil)))
        XCTAssertFalse(ServerFiles.isAway(URLError(.cancelled)))
    }
}
