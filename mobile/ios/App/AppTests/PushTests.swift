import CryptoKit
import UserNotifications
import XCTest

@testable import App

@MainActor
final class PushTests: XCTestCase {
    private let relay = Push.shared.relay

    override func tearDown() async throws {
        Push.shared.relay = relay
        PushVault.delete(nil)
        PushVault.setQuiet(false)
        for server in Servers.shared.all { await Servers.shared.remove(server.id) }
    }

    /// What a Syna server does (RFC 8291).
    private func packet(_ message: [String: Any], for device: PushDevice) throws -> String {
        let receiver = try P256.KeyAgreement.PrivateKey(rawRepresentation: device.key).publicKey
        let sender = P256.KeyAgreement.PrivateKey(), salt = SymmetricKey(size: .bits128).withUnsafeBytes { Data($0) }
        let mine = sender.publicKey.x963Representation
        let input = try sender.sharedSecretFromKeyAgreement(with: receiver).hkdfDerivedSymmetricKey(
            using: SHA256.self, salt: device.secret,
            sharedInfo: Data("WebPush: info\0".utf8) + receiver.x963Representation + mine, outputByteCount: 32)
        let derived = { (name: String, count: Int) in
            HKDF<SHA256>.deriveKey(
                inputKeyMaterial: input, salt: salt, info: Data("Content-Encoding: \(name)\0".utf8),
                outputByteCount: count)
        }
        let nonce = try AES.GCM.Nonce(data: derived("nonce", 12).withUnsafeBytes { Data($0) })
        let text = try JSONSerialization.data(withJSONObject: message) + Data([2])
        let box = try AES.GCM.seal(text, using: derived("aes128gcm", 16), nonce: nonce)
        return (salt + Data([0, 0, 16, 0, 65]) + mine + box.ciphertext + box.tag).base64URL
    }

    private func device(_ server: String = UUID().uuidString) -> PushDevice {
        let device = PushDevice(
            server: server, relay: "https://push.example.com", serverKey: "key", token: "ab",
            endpoint: "https://push.example.com/v1/x", keys: PushKeys())
        XCTAssertTrue(PushVault.write(device))
        return device
    }

    private func arrived(_ packet: String?) -> UNNotificationContent {
        let content = UNMutableNotificationContent()
        content.body = "generic"
        content.userInfo = ["server": "forged", "path": "/forged", "packet": packet as Any]
        return PushMessage.shown(for: content)
    }

    /// The example of RFC 8291, appendix A.
    func testAPacketOfTheStandardOpens() throws {
        let key = try XCTUnwrap(Data(base64URL: "q1dXpw3UpT5VOmu_cf_v6ih07Aems3njxI-JWgLcM94"))
        let json: [String: Any] = [
            "server": "a", "relay": "", "serverKey": "", "token": "", "endpoint": "", "made": 0,
            "key": key.base64EncodedString(), "secret": Data(base64URL: "BTBZMqHH6r4Tts7J_aSIgg")!.base64EncodedString(),
        ]
        let device = try JSONDecoder().decode(PushDevice.self, from: JSONSerialization.data(withJSONObject: json))
        let packet = try XCTUnwrap(Data(base64URL:
            "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN"))
        XCTAssertEqual(
            String(data: try PushPacket.open(packet, with: device), encoding: .utf8),
            "When I grow up, I want to be a watermelon")
    }

    func testANotificationIsOpenedWithTheKeysOfItsServer() throws {
        let one = device(), two = device()
        let shown = arrived(try packet(
            ["title": "Anna mentioned you", "body": "Ciao", "path": "/w/acme", "workspace_id": "w", "unread": 3], for: two))
        XCTAssertEqual(shown.title, "Anna mentioned you")
        XCTAssertEqual(shown.body, "Ciao")
        XCTAssertEqual(shown.userInfo as? [String: String], ["server": two.server, "path": "/w/acme"])
        XCTAssertEqual(shown.threadIdentifier, "\(two.server) w")
        // The number on the icon is of all the servers together.
        XCTAssertEqual(shown.badge, 3)
        let next = arrived(try packet(["title": "x", "body": "", "path": "/", "unread": 2], for: one))
        XCTAssertEqual(next.badge, 5)
    }

    func testWhatCannotBeOpenedSaysNothingAndLeadsNowhere() throws {
        let known = device()
        let good = try packet(["title": "x", "body": "y", "path": "/"], for: known)
        let last = good.hasSuffix("A") ? "Q" : "A"
        for text in [nil, "", "not base64 ?", "AAAA", String(good.dropLast()) + last, String(good.prefix(60))] {
            let shown = arrived(text)
            XCTAssertEqual(shown.body, "generic")
            XCTAssertTrue(shown.userInfo.isEmpty)
        }
        PushVault.delete(known.server)
        XCTAssertEqual(arrived(good).body, "generic")
    }

    /// A server that is its own relay, which knows its devices by these names.
    private func server(
        _ person: String = "anna", key: String = "k", answers: @escaping @Sendable (Stub.Request) -> Stub.Answer? = { _ in nil }
    ) async throws -> (stub: Stub, server: Server) {
        let relay = Box<String?>(nil)
        let stub = await Stub { request in
            if let answer = answers(request) { return answer }
            if request.path == "/v1/addresses" {
                return .json(["endpoint": "https://push.example.com/v1/\(UUID())"], status: 201)
            }
            if request.path.hasSuffix("/instance") {
                return .json(["push_public_key": key, "push_relay_url": relay.value ?? ""])
            }
            return request.path.hasSuffix("subscriptions") ? .json(["id": "d1"], status: 201) : .json([:])
        }
        relay.value = relay.value ?? stub.url.absoluteString
        let tokens = Tokens(access_token: "access", refresh_token: "r", expires_in: 900)
        try await Servers.shared.add(url: stub.url, tokens: tokens, personId: person, person: person)
        return (stub, try XCTUnwrap(Servers.shared.active))
    }

    private final class Box<T>: @unchecked Sendable {
        var value: T
        init(_ value: T) { self.value = value }
    }

    private func registrations(_ stub: Stub) -> [[String: Any]] {
        stub.requests.filter { $0.path.hasSuffix("subscriptions") }.map {
            (try? JSONSerialization.jsonObject(with: $0.body)) as? [String: Any] ?? [:]
        }
    }

    func testAnAddressIsAskedOnceForWhatItWasMadeFor() async throws {
        let (stub, server) = try await server()
        Push.shared.relay = stub.url.absoluteString
        let first = try await Push.shared.register(server, key: "k", token: "ab")
        let asked = try XCTUnwrap(stub.requests.first { $0.path == "/v1/addresses" })
        XCTAssertEqual(asked.json, ["platform": "apns-sandbox", "token": "ab", "server": "k"])
        XCTAssertNil(asked.headers["authorization"])
        XCTAssertEqual(first.id, "d1")
        let again = try await Push.shared.register(server, key: "k", token: "ab")
        XCTAssertEqual(again.endpoint, first.endpoint)
        // Apple gave the device another name, or the server has another key.
        var last = first
        for (key, token) in [("k", "cd"), ("k2", "cd")] {
            let next = try await Push.shared.register(server, key: key, token: token)
            XCTAssertNotEqual(next.key, last.key)
            last = next
        }
        XCTAssertEqual(stub.requests.filter { $0.path == "/v1/addresses" }.count, 3)
        let sent = registrations(stub)
        XCTAssertEqual(sent.map { $0["replaces"] as? String }, [nil, "d1", "d1", "d1"])
        XCTAssertEqual(sent.last?["endpoint"] as? String, last.endpoint)
        XCTAssertEqual(stub.requests.last?.headers["authorization"], "Bearer access")
        // An old one is renewed before it ends.
        let old = PushDevice(
            server: last.server, relay: last.relay, serverKey: last.serverKey, token: last.token,
            endpoint: last.endpoint, keys: PushKeys(), made: Date() - 8 * 24 * 3600)
        PushVault.write(old)
        let renewed = try await Push.shared.register(server, key: "k2", token: "cd")
        XCTAssertNotEqual(renewed.endpoint, old.endpoint)
    }

    func testARelayTheServerChoosesGetsNothing() async throws {
        let (stub, server) = try await server()
        do {
            _ = try await Push.shared.turnOn(server, relay: stub.url.absoluteString, key: "k")
            XCTFail("Accepted")
        } catch { XCTAssertTrue(error is PushPlugin.Unsupported) }
        _ = device(server.id.uuidString)
        let told = await Push.shared.renew(token: "cd")
        XCTAssertTrue(told)
        XCTAssertFalse(stub.requests.contains { $0.path == "/v1/addresses" })
        XCTAssertTrue(registrations(stub).isEmpty)
        XCTAssertEqual(relay, "https://push.usesyna.com")
    }

    func testAnotherNameOfTheDeviceReachesEveryServer() async throws {
        let (one, first) = try await server("anna")
        Push.shared.relay = one.url.absoluteString
        let shared = one.url.absoluteString
        let (two, second) = try await server("bruno", key: "k2") {
            $0.path.hasSuffix("/instance") ? .json(["push_public_key": "k2", "push_relay_url": shared]) : nil
        }
        for server in [first, second] { _ = try await Push.shared.register(server, key: "k", token: "ab") }
        XCTAssertEqual(Servers.shared.active, second)
        let told = await Push.shared.renew(token: "cd")
        XCTAssertTrue(told)
        XCTAssertEqual(PushVault.all().map(\.token), ["cd", "cd"])
        for stub in [one, two] { XCTAssertEqual(registrations(stub).count, 2) }
    }

    func testAServerThatIsAwayKeepsWhatWorked() async throws {
        let away = Box(false)
        let (stub, server) = try await server {
            away.value && $0.path.hasSuffix("subscriptions") ? .json([:], status: 503) : nil
        }
        Push.shared.relay = stub.url.absoluteString
        let before = try await Push.shared.register(server, key: "k", token: "ab")
        away.value = true
        let told = await Push.shared.renew(token: "cd")
        XCTAssertFalse(told)
        XCTAssertEqual(PushVault.device(server.id.uuidString)?.key, before.key)
    }

    func testADeviceRemovedElsewhereStaysRemoved() async throws {
        let (stub, server) = try await server {
            String(decoding: $0.body, as: UTF8.self).contains("replaces")
                ? .json(["code": "push.not_found"], status: 404) : nil
        }
        Push.shared.relay = stub.url.absoluteString
        _ = try await Push.shared.register(server, key: "k", token: "ab")
        _ = await Push.shared.renew(token: "cd")
        XCTAssertNil(PushVault.device(server.id.uuidString))
        XCTAssertEqual(registrations(stub).count, 2)
        // Nothing is asked for it any more.
        _ = await Push.shared.renew(token: "ef")
        XCTAssertEqual(registrations(stub).count, 2)
    }

    func testTurnedOffWhileTheRelayAnswersItStaysOff() async throws {
        let (stub, server) = try await server {
            $0.path == "/v1/addresses" ? .json(["endpoint": "https://x/v1/y"], status: 201, after: .milliseconds(400)) : nil
        }
        Push.shared.relay = stub.url.absoluteString
        let turning = Task { try await Push.shared.register(server, key: "k", token: "ab") }
        while !stub.requests.contains(where: { $0.path == "/v1/addresses" }) { try await Task.sleep(for: .milliseconds(10)) }
        await Push.shared.forget(server.id.uuidString)
        _ = try? await turning.value
        XCTAssertNil(PushVault.device(server.id.uuidString))
    }

    /// The extension is another process: what it writes must not depend on what it read.
    func testAnUnreadCountNeverBringsADeviceBack() {
        let gone = device()
        PushVault.delete(gone.server)
        PushVault.setUnread(4, on: gone.server)
        XCTAssertNil(PushVault.device(gone.server))
        XCTAssertEqual(PushVault.unread, 0)
        let replaced = device(gone.server)
        PushVault.setUnread(4, on: gone.server)
        XCTAssertEqual(PushVault.device(gone.server)?.key, replaced.key)
    }

    func testANumberThatMakesNoSenseIsNotShown() throws {
        let one = device(), two = device()
        for (said, shown) in [(-5, 0), (Int.max, 9999)] {
            for server in [one, two] {
                let content = arrived(try packet(["title": "x", "body": "", "path": "/", "unread": said], for: server))
                if server.server == two.server { XCTAssertEqual(content.badge?.intValue, shown) }
            }
        }
    }

    func testWithTheAppLockedANotificationSaysOnlyThatThereIsAMessage() throws {
        let known = device()
        let message: [String: Any] = [
            "title": "Anna mentioned you in #secret", "body": "Ciao", "path": "/w/acme", "workspace_id": "w", "unread": 1,
        ]
        XCTAssertTrue(PushVault.setQuiet(true))
        let shown = arrived(try packet(message, for: known))
        XCTAssertEqual(shown.title, "")
        XCTAssertEqual(shown.body, NSString.localizedUserNotificationString(forKey: "PUSH_QUIET", arguments: nil))
        XCTAssertEqual(shown.threadIdentifier, "")
        XCTAssertEqual(shown.userInfo["path"] as? String, "/w/acme")
        XCTAssertNotEqual(NSLocalizedString("PUSH_QUIET", comment: ""), "PUSH_QUIET")
        XCTAssertTrue(PushVault.setQuiet(false))
        XCTAssertEqual(arrived(try packet(message, for: known)).title, "Anna mentioned you in #secret")
    }

    func testRemovingAServerForgetsItsKeysAndItsNumber() async throws {
        let stub = await Stub { _ in .json([:]) }
        let tokens = Tokens(access_token: "a", refresh_token: "r", expires_in: 900)
        try await Servers.shared.add(url: stub.url, tokens: tokens, personId: "anna", person: "anna@example.com")
        let server = try XCTUnwrap(Servers.shared.active)
        var known = device(server.id.uuidString)
        known.id = "d1"
        PushVault.write(known)
        await Push.shared.unread(4, on: server.id.uuidString)
        XCTAssertEqual(PushVault.unread, 4)
        // Signing in again there is a new device for the server, with the same keys here.
        try await Servers.shared.add(url: stub.url, tokens: tokens, personId: "anna", person: "anna@example.com")
        XCTAssertNil(try XCTUnwrap(PushVault.device(server.id.uuidString)).id)
        await Servers.shared.remove(server.id)
        XCTAssertNil(PushVault.device(server.id.uuidString))
        XCTAssertEqual(PushVault.unread, 0)
    }

    func testATapOpensItsServer() async throws {
        let stub = await Stub { _ in .json([:]) }
        for person in ["anna", "bruno"] {
            let tokens = Tokens(access_token: "a", refresh_token: "r", expires_in: 900)
            try await Servers.shared.add(url: stub.url, tokens: tokens, personId: person, person: person)
        }
        let anna = try XCTUnwrap(Servers.shared.all.first { $0.person == "anna" })
        XCTAssertNotEqual(Servers.shared.active, anna)
        Push.shared.open("/w/acme", on: "unknown")
        XCTAssertNotEqual(Servers.shared.active, anna)
        Push.shared.open("/w/acme", on: anna.id.uuidString)
        XCTAssertEqual(Servers.shared.active, anna)
    }

    func testTheTokensOfTheServersAreNotInTheSharedPart() throws {
        try Keychain.write("secret", "a-server")
        defer { Keychain.delete("a-server") }
        let group = Bundle.main.object(forInfoDictionaryKey: "SynaPushGroup") as! String
        let query: [CFString: Any] = [
            kSecClass: kSecClassGenericPassword, kSecAttrAccount: "a-server", kSecAttrAccessGroup: group,
        ]
        XCTAssertEqual(SecItemCopyMatching(query as CFDictionary, nil), errSecItemNotFound)
        XCTAssertEqual(Keychain.read("a-server"), "secret")
    }
}
