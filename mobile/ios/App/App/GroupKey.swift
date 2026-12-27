import CryptoKit
import Foundation
import Security

/// A key the app shares with an extension, for what it leaves in their group. It does not leave
/// this device: a copy of the files elsewhere cannot be read.
struct GroupKey {
    struct Unreadable: Error {}

    static let group = "group.com.usesyna.app"
    let service: String

    private var item: [CFString: Any] {
        [
            kSecClass: kSecClassGenericPassword,
            kSecAttrService: service,
            kSecAttrAccount: "key",
            kSecAttrAccessGroup: Self.group,
        ]
    }

    func key() throws -> SymmetricKey {
        if let key = try saved() { return key }
        let new = SymmetricKey(size: .bits256)
        var entry = item
        entry[kSecValueData] = new.withUnsafeBytes { Data($0) }
        entry[kSecAttrAccessible] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        // The app and the extension may both be the first: the one that came second takes the other's.
        let status = SecItemAdd(entry as CFDictionary, nil)
        if status == errSecDuplicateItem, let key = try saved() { return key }
        guard status == errSecSuccess else { throw Unreadable() }
        return new
    }

    func saved() throws -> SymmetricKey? {
        var query = item
        query[kSecReturnData] = true
        var found: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &found)
        if status == errSecItemNotFound { return nil }
        guard status == errSecSuccess, let data = found as? Data else { throw Unreadable() }
        return SymmetricKey(data: data)
    }

    func delete() { SecItemDelete(item as CFDictionary) }
}
