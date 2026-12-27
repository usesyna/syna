import Foundation
import Security

/// The refresh token of each server, and when the app locks. A token never leaves this device,
/// nor this module and `DeviceSession`: the web side has no way to ask for it.
enum Keychain {
    struct Failure: Error { let status: OSStatus }

    private static let service = "com.usesyna.app.refresh"

    private static func item(_ account: String) -> [CFString: Any] {
        [
            kSecClass: kSecClassGenericPassword,
            kSecAttrService: service,
            kSecAttrAccount: account,
        ]
    }

    static func read(_ account: String) -> String? {
        var query = item(account)
        query[kSecReturnData] = true
        var found: CFTypeRef?
        guard SecItemCopyMatching(query as CFDictionary, &found) == errSecSuccess else { return nil }
        return (found as? Data).flatMap { String(data: $0, encoding: .utf8) }
    }

    /// Whether there is surely nothing, and not only nothing that can be read now.
    static func lacks(_ account: String) -> Bool {
        SecItemCopyMatching(item(account) as CFDictionary, nil) == errSecItemNotFound
    }

    static func write(_ value: String, _ account: String) throws {
        let data = [kSecValueData: Data(value.utf8)]
        var status = SecItemUpdate(item(account) as CFDictionary, data as CFDictionary)
        if status == errSecItemNotFound {
            var new = item(account)
            new[kSecValueData] = Data(value.utf8)
            // Readable once the phone was unlocked after it started, for what runs in background.
            new[kSecAttrAccessible] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
            status = SecItemAdd(new as CFDictionary, nil)
        }
        guard status == errSecSuccess else { throw Failure(status: status) }
    }

    static func deleteAll() {
        let every: [CFString: Any] = [kSecClass: kSecClassGenericPassword, kSecAttrService: service]
        SecItemDelete(every as CFDictionary)
    }

    static func delete(_ account: String) {
        SecItemDelete(item(account) as CFDictionary)
    }
}
