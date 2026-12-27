import CryptoKit
import Foundation
import Security

/// What was shared to Syna and is still on this phone, waiting for the app to send it. The
/// share extension writes here and knows the names of the servers, never a token of theirs.
/// Every piece is encrypted with a key that stays on this device.
struct Waiting {
    static let group = "group.com.usesyna.app"
    static let shared = Waiting(
        folder: FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: group)?
            .appending(path: "Waiting") ?? FileManager.default.temporaryDirectory.appending(path: "Waiting"),
        defaults: UserDefaults(suiteName: group) ?? .standard)

    /// A server a thing can be shared to.
    struct Place: Codable, Identifiable, Hashable {
        let id: UUID
        let host: String
        let person: String
        /// The largest file it takes, once the app has asked it.
        var maxBytes: Int?
    }

    struct Item: Codable {
        struct File: Codable {
            let name: String
            let type: String
            let size: Int
        }

        /// The one the server knows the attempt by, however many times it is sent.
        let id: UUID
        let at: Date
        var url: String?
        var title: String?
        var text: String?
        var note: String?
        var files: [File] = []
    }

    struct Unreadable: Error {}
    struct TooLarge: Error { let name: String }

    static let piece = 1 << 20
    /// What a piece takes on disk beyond its bytes: the nonce and the seal.
    private static let extra = 28
    static let usualMax = 25 << 20

    let folder: URL
    let defaults: UserDefaults

    // MARK: - The servers

    var places: [Place] {
        defaults.data(forKey: "places").flatMap { try? JSONDecoder().decode([Place].self, from: $0) } ?? []
    }

    /// The one in use comes first: it is the one proposed.
    func set(places: [Place]) {
        let known = self.places
        let all = places.map { place in
            var place = place
            place.maxBytes = place.maxBytes ?? known.first { $0.id == place.id }?.maxBytes
            return place
        }
        defaults.set(try? JSONEncoder().encode(all), forKey: "places")
    }

    /// Everything that waits for a server that is no longer here goes with it.
    func keepOnly(_ servers: [UUID]) {
        for folder in contents(of: folder) where !servers.contains(where: { $0.uuidString == folder.lastPathComponent }) {
            try? FileManager.default.removeItem(at: folder)
        }
    }

    // MARK: - Writing

    /// Keeps a thing with its files, all of it or nothing.
    func add(_ item: Item, files: [URL], for place: Place) throws {
        let key = try Self.key()
        // Hidden until it is whole: the app may look at any moment.
        let started = folder.appending(path: "\(place.id.uuidString)/.\(item.id.uuidString)")
        let manager = FileManager.default
        try manager.createDirectory(at: started, withIntermediateDirectories: true)
        // A copy on another phone could not be read: the key does not leave this one.
        var all = folder
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        try all.setResourceValues(values)
        do {
            var item = item
            item.files = []
            for (index, file) in files.enumerated() {
                let size = try file.resourceValues(forKeys: [.fileSizeKey]).fileSize ?? 0
                let name = file.lastPathComponent
                guard size <= place.maxBytes ?? Self.usualMax else { throw TooLarge(name: name) }
                try Self.seal(file, into: started.appending(path: String(index)), key) {
                    Self.mark(item.id, index, $0)
                }
                item.files.append(.init(name: name, type: file.mimeType, size: size))
            }
            let sealed = try AES.GCM.seal(
                JSONEncoder().encode(item), using: key, authenticating: Self.mark(item.id, -1, 0))
            try sealed.combined!.write(to: started.appending(path: "item"))
            try manager.moveItem(at: started, to: home(place.id, item.id))
        } catch {
            try? manager.removeItem(at: started)
            throw error
        }
    }

    private static func seal(
        _ file: URL, into place: URL, _ key: SymmetricKey, _ mark: (Int) -> Data
    ) throws {
        try Data().write(to: place)
        let source = try FileHandle(forReadingFrom: file), target = try FileHandle(forWritingTo: place)
        defer {
            try? source.close()
            try? target.close()
        }
        var index = 0
        while let data = try source.read(upToCount: piece), !data.isEmpty {
            try autoreleasepool {
                try target.write(contentsOf: AES.GCM.seal(data, using: key, authenticating: mark(index)).combined!)
            }
            index += 1
        }
    }

    // MARK: - Reading

    /// What waits for a server, the oldest first. What cannot be read any more is let go.
    func items(of server: UUID) -> [Item] {
        contents(of: folder.appending(path: server.uuidString)).compactMap { place in
            guard let id = UUID(uuidString: place.lastPathComponent) else {
                // One that was never finished, unless it is being written right now.
                let at = try? place.resourceValues(forKeys: [.creationDateKey]).creationDate
                if let at, at.timeIntervalSinceNow < -3600 { try? FileManager.default.removeItem(at: place) }
                return nil
            }
            // A keychain that cannot be read now is not a reason to lose anything.
            guard let key = try? Self.key() else { return nil }
            guard let data = try? Data(contentsOf: place.appending(path: "item")),
                let box = try? AES.GCM.SealedBox(combined: data),
                let text = try? AES.GCM.open(box, using: key, authenticating: Self.mark(id, -1, 0)),
                let item = try? JSONDecoder().decode(Item.self, from: text)
            else {
                try? FileManager.default.removeItem(at: place)
                return nil
            }
            return item
        }.sorted { $0.at < $1.at }
    }

    /// One piece of a file of an item: all of them have `piece` bytes, but the last.
    func read(_ id: UUID, of server: UUID, file: Int, piece: Int) throws -> Data {
        let handle = try FileHandle(forReadingFrom: home(server, id).appending(path: String(file)))
        defer { try? handle.close() }
        guard piece >= 0 else { throw Unreadable() }
        try handle.seek(toOffset: UInt64(piece) * UInt64(Self.piece + Self.extra))
        guard let data = try handle.read(upToCount: Self.piece + Self.extra), !data.isEmpty else { return Data() }
        return try AES.GCM.open(
            AES.GCM.SealedBox(combined: data), using: Self.key(), authenticating: Self.mark(id, file, piece))
    }

    func forget(_ id: UUID, of server: UUID) throws {
        try FileManager.default.removeItem(at: home(server, id))
    }

    private func home(_ server: UUID, _ id: UUID) -> URL {
        folder.appending(path: "\(server.uuidString)/\(id.uuidString)")
    }

    private func contents(of folder: URL) -> [URL] {
        (try? FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: [.creationDateKey])) ?? []
    }

    /// Ties a piece to its place: moved elsewhere, it no longer opens.
    private static func mark(_ id: UUID, _ file: Int, _ piece: Int) -> Data {
        Data("\(id.uuidString)/\(file)/\(piece)".utf8)
    }

    // MARK: - The key

    private static let item: [CFString: Any] = [
        kSecClass: kSecClassGenericPassword,
        kSecAttrService: "com.usesyna.app.waiting",
        kSecAttrAccount: "key",
        kSecAttrAccessGroup: group,
    ]

    private static func key() throws -> SymmetricKey {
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

    private static func saved() throws -> SymmetricKey? {
        var query = item
        query[kSecReturnData] = true
        var found: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &found)
        if status == errSecItemNotFound { return nil }
        guard status == errSecSuccess, let data = found as? Data else { throw Unreadable() }
        return SymmetricKey(data: data)
    }

    static func deleteKey() {
        SecItemDelete(item as CFDictionary)
    }
}
