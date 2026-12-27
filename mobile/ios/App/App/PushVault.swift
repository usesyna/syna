import CryptoKit
import Foundation
import Security
import UserNotifications

/// This device as one server knows it for notifications. It has keys of its own for each server:
/// what opens a packet says which server wrote it.
struct PushDevice: Codable {
    /// The id of the server in `Servers`.
    let server: String
    /// The relay that gave the address, the key of the server it is for and the name Apple knows
    /// this device by: when one changes, another address is needed.
    let relay: String
    let serverKey: String
    let token: String
    let endpoint: String
    let key: Data
    let secret: Data
    /// What the server calls it, once it has it.
    var id: String?
    /// When the relay gave the address, which ends if nobody renews it.
    let made: Date

    init(
        server: String, relay: String, serverKey: String, token: String, endpoint: String, keys: PushKeys,
        made: Date = Date()
    ) {
        self.made = made
        self.server = server
        self.relay = relay
        self.serverKey = serverKey
        self.token = token
        self.endpoint = endpoint
        key = keys.key.rawRepresentation
        secret = keys.secret
    }
}

struct PushKeys {
    let key = P256.KeyAgreement.PrivateKey()
    let secret = SymmetricKey(size: .bits128).withUnsafeBytes { Data($0) }
}

/// The devices of this phone, in the part of the keychain the app shares with its extension for
/// notifications. The tokens of the servers are not there (`Keychain`).
enum PushVault {
    private static let service = "com.usesyna.app.push"
    /// What is unread on each server, apart from the devices: the extension writes it, and must
    /// never bring back a device the app removed or replaced in the meantime.
    private static let counts = "com.usesyna.app.push.unread"
    private static let quietly = "com.usesyna.app.push.quiet"
    private static let most = 9999
    private static let group = Bundle.main.object(forInfoDictionaryKey: "SynaPushGroup") as? String ?? ""

    private static func item(_ server: String?, _ service: String = service) -> [CFString: Any] {
        var item: [CFString: Any] = [
            kSecClass: kSecClassGenericPassword, kSecAttrService: service, kSecAttrAccessGroup: group,
        ]
        if let server { item[kSecAttrAccount] = server }
        return item
    }

    private static func read(_ item: [CFString: Any]) -> [Data] {
        var query = item
        query[kSecReturnData] = true
        query[kSecMatchLimit] = kSecMatchLimitAll
        var found: CFTypeRef?
        guard SecItemCopyMatching(query as CFDictionary, &found) == errSecSuccess else { return [] }
        return found as? [Data] ?? []
    }

    static func all() -> [PushDevice] {
        read(item(nil)).compactMap { try? JSONDecoder().decode(PushDevice.self, from: $0) }
    }

    static func device(_ server: String) -> PushDevice? { all().first { $0.server == server } }

    @discardableResult
    static func write(_ device: PushDevice) -> Bool {
        guard let data = try? JSONEncoder().encode(device) else { return false }
        return save(data, item(device.server))
    }

    private static func save(_ data: Data, _ item: [CFString: Any]) -> Bool {
        var status = SecItemUpdate(item as CFDictionary, [kSecValueData: data] as CFDictionary)
        if status == errSecItemNotFound {
            var new = item
            new[kSecValueData] = data
            // Notifications come while the phone is locked, also after it started again.
            new[kSecAttrAccessible] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
            status = SecItemAdd(new as CFDictionary, nil)
        }
        return status == errSecSuccess
    }

    static func delete(_ server: String?) {
        SecItemDelete(item(server) as CFDictionary)
        SecItemDelete(item(server, counts) as CFDictionary)
    }

    static func unread(on server: String) -> Int {
        read(item(server, counts)).first.flatMap { Int(String(decoding: $0, as: UTF8.self)) } ?? 0
    }

    /// A server may say any number: what is shown is one that makes sense.
    static func setUnread(_ count: Int, on server: String) {
        _ = save(Data(String(min(max(count, 0), most)).utf8), item(server, counts))
    }

    /// The number on the icon: what is unread on every server.
    static var unread: Int { min(all().reduce(0) { $0 + unread(on: $1.server) }, most) }

    /// Notifications say only that there is a message: who locks the app does not want to read
    /// on the lock screen what is inside.
    static var quiet: Bool { !read(item("quiet", quietly)).isEmpty }

    @discardableResult
    static func setQuiet(_ quiet: Bool) -> Bool {
        if quiet { return save(Data("1".utf8), item("quiet", quietly)) }
        let status = SecItemDelete(item("quiet", quietly) as CFDictionary)
        return status == errSecSuccess || status == errSecItemNotFound
    }
}

/// A message encrypted for a device (RFC 8291, one record of the `aes128gcm` of RFC 8188).
enum PushPacket {
    struct Unreadable: Error {}

    static func open(_ packet: Data, with device: PushDevice) throws -> Data {
        // 16 bytes of salt, 4 of record size, the length of the key of the sender, and the key.
        let bytes = [UInt8](packet)
        guard bytes.count > 86 + 16, bytes[20] == 65 else { throw Unreadable() }
        let salt = Data(bytes[..<16]), sender = Data(bytes[21..<86]), sealed = Data(bytes[86...])
        let key = try P256.KeyAgreement.PrivateKey(rawRepresentation: device.key)
        let shared = try key.sharedSecretFromKeyAgreement(with: .init(x963Representation: sender))
        let input = shared.hkdfDerivedSymmetricKey(
            using: SHA256.self, salt: device.secret,
            sharedInfo: Data("WebPush: info\0".utf8) + key.publicKey.x963Representation + sender,
            outputByteCount: 32)
        let derived = { (name: String, count: Int) in
            HKDF<SHA256>.deriveKey(
                inputKeyMaterial: input, salt: salt, info: Data("Content-Encoding: \(name)\0".utf8),
                outputByteCount: count)
        }
        let nonce = try AES.GCM.Nonce(data: derived("nonce", 12).withUnsafeBytes { Data($0) })
        let box = try AES.GCM.SealedBox(
            nonce: nonce, ciphertext: sealed.dropLast(16), tag: sealed.suffix(16))
        let text = try AES.GCM.open(box, using: derived("aes128gcm", 16))
        // The text ends with a 2, and zeros may follow.
        guard let end = text.lastIndex(where: { $0 != 0 }), text[end] == 2 else { throw Unreadable() }
        return text[..<end]
    }
}

/// What a server says in a notification.
struct PushMessage: Decodable {
    let title: String
    let body: String
    let path: String
    let workspace_id: String?
    let unread: Int?

    /// The notification to show for one that arrived. When no server of this device wrote it, it
    /// stays the one of the app, "You have news in Syna", and leads nowhere.
    static func shown(for arrived: UNNotificationContent) -> UNNotificationContent {
        guard let content = arrived.mutableCopy() as? UNMutableNotificationContent else { return arrived }
        let packet = (arrived.userInfo["packet"] as? String).flatMap { Data(base64URL: $0) }
        content.userInfo = [:]
        guard let packet else { return content }
        for device in PushVault.all() {
            guard let text = try? PushPacket.open(packet, with: device),
                let message = try? JSONDecoder().decode(PushMessage.self, from: text)
            else { continue }
            if PushVault.quiet {
                content.title = ""
                content.body = NSString.localizedUserNotificationString(forKey: "PUSH_QUIET", arguments: nil)
            } else {
                content.title = message.title
                content.body = message.body
                content.threadIdentifier = "\(device.server) \(message.workspace_id ?? "")"
            }
            content.userInfo = ["server": device.server, "path": message.path]
            if let unread = message.unread {
                PushVault.setUnread(unread, on: device.server)
                content.badge = NSNumber(value: PushVault.unread)
            }
            break
        }
        return content
    }
}

extension Data {
    var base64URL: String {
        base64EncodedString()
            .replacingOccurrences(of: "+", with: "-")
            .replacingOccurrences(of: "/", with: "_")
            .replacingOccurrences(of: "=", with: "")
    }

    init?(base64URL text: String) {
        let plain = text.replacingOccurrences(of: "-", with: "+").replacingOccurrences(of: "_", with: "/")
        self.init(base64Encoded: plain + String(repeating: "=", count: (4 - plain.count % 4) % 4))
    }
}
