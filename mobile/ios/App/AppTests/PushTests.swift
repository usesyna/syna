import CryptoKit
import UserNotifications
import XCTest

@testable import App

@MainActor
final class PushTests: XCTestCase {
    override func tearDown() async throws { PushVault.delete(nil) }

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
            "server": "a", "relay": "", "serverKey": "", "token": "", "endpoint": "", "unread": 0,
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

    func testAnAddressIsAskedOnceForWhatItWasMadeFor() async throws {
        let stub = await Stub { _ in .json(["endpoint": "https://push.example.com/v1/\(UUID())"], status: 201) }
        let relay = stub.url.absoluteString
        let first = try await Push.shared.device(server: "a", relay: relay, key: "k", token: "ab")
        XCTAssertEqual(stub.requests.first?.path, "/v1/addresses")
        XCTAssertEqual(stub.requests.first?.json, ["platform": "apns-sandbox", "token": "ab", "server": "k"])
        var again = try await Push.shared.device(server: "a", relay: relay, key: "k", token: "ab")
        XCTAssertEqual(again.endpoint, first.endpoint)
        again.id = "d1"
        PushVault.write(again)
        // Apple gave the device another name, or the server has another key.
        for (key, token) in [("k", "cd"), ("k2", "cd")] {
            let next = try await Push.shared.device(server: "a", relay: relay, key: key, token: token)
            XCTAssertNil(next.id)
            XCTAssertNotEqual(next.key, first.key)
        }
        XCTAssertEqual(stub.requests.count, 3)
        do {
            _ = try await Push.shared.device(server: "b", relay: "http://push.example.com", key: "k", token: "ab")
            XCTFail("Sent without https")
        } catch {}
    }

    func testRemovingAServerForgetsItsKeysAndItsNumber() async throws {
        let stub = await Stub { _ in .json([:]) }
        let tokens = Tokens(access_token: "a", refresh_token: "r", expires_in: 900)
        try await Servers.shared.add(url: stub.url, tokens: tokens, personId: "anna", person: "anna@example.com")
        let server = try XCTUnwrap(Servers.shared.active)
        var known = device(server.id.uuidString)
        known.id = "d1"
        PushVault.write(known)
        _ = device("other")
        await Push.shared.unread(4, on: server.id.uuidString)
        XCTAssertEqual(PushVault.unread, 4)
        // Signing in again there is a new device for the server, with the same keys here.
        try await Servers.shared.add(url: stub.url, tokens: tokens, personId: "anna", person: "anna@example.com")
        XCTAssertNil(try XCTUnwrap(PushVault.device(server.id.uuidString)).id)
        await Servers.shared.remove(server.id)
        XCTAssertEqual(PushVault.all().map(\.server), ["other"])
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
        for server in Servers.shared.all { await Servers.shared.remove(server.id) }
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
