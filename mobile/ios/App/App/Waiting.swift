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
    struct TooMuch: Error {}
    /// The server was taken out of the app in the meantime.
    struct Gone: Error {}

    static let piece = 1 << 20
    /// What a piece takes on disk beyond its bytes: the nonce and the seal.
    private static let extra = 28
    static let usualMax = 25 << 20
    /// The files of one capture: `CAPTURE_FILES` and `CAPTURE_TOTAL_MB` of the server.
    static let most = 10
    static func totalMax(_ place: Place) -> Int { max(100 << 20, place.maxBytes ?? usualMax) }

    let folder: URL
    let defaults: UserDefaults

    // MARK: - The servers

    var places: [Place] {
        defaults.data(forKey: "places").flatMap { try? JSONDecoder().decode([Place].self, from: $0) } ?? []
    }

    /// The one in use comes first: it is the one proposed. Each has its folder from here on:
    /// where there is none, nothing is kept.
    func set(places: [Place]) {
        let known = self.places
        let all = places.map { place in
            var place = place
            place.maxBytes = place.maxBytes ?? known.first { $0.id == place.id }?.maxBytes
            return place
        }
        defaults.set(try? JSONEncoder().encode(all), forKey: "places")
        for place in places {
            try? FileManager.default.createDirectory(at: home(place.id), withIntermediateDirectories: true)
        }
    }

    /// Everything that waits for a server that is no longer here goes with it.
    func keepOnly(_ servers: [UUID]) {
        for place in contents(of: folder) where !servers.contains(where: { $0.uuidString == place.lastPathComponent }) {
            // Moved away in one step: what the extension is writing there now finds no way in.
            let gone = folder.appending(path: ".\(UUID().uuidString)")
            let moved = (try? FileManager.default.moveItem(at: place, to: gone)) != nil
            try? FileManager.default.removeItem(at: moved ? gone : place)
        }
    }

    // MARK: - Writing

    /// Keeps a thing with its files, all of it or nothing.
    func add(_ item: Item, files: [URL], for place: Place) throws {
        let sizes = try files.map { try $0.resourceValues(forKeys: [.fileSizeKey]).fileSize ?? 0 }
        for (file, size) in zip(files, sizes) where size > place.maxBytes ?? Self.usualMax {
            throw TooLarge(name: file.lastPathComponent)
        }
        guard sizes.reduce(0, +) <= Self.totalMax(place) else { throw TooMuch() }
        let key = try Self.key()
        let manager = FileManager.default
        guard manager.fileExists(atPath: home(place.id).path) else { throw Gone() }
        // Hidden until it is whole: the app may look at any moment.
        let started = home(place.id).appending(path: ".\(item.id.uuidString)")
        // Of a try that was stopped.
        try? manager.removeItem(at: started)
        try manager.createDirectory(at: started, withIntermediateDirectories: false)
        // A copy on another phone could not be read: the key does not leave this one.
        var all = folder
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        try all.setResourceValues(values)
        do {
            var item = item
            item.files = []
            for (index, file) in files.enumerated() {
                try Self.seal(file, into: started.appending(path: String(index)), key) {
                    Self.mark(item.id, index, $0)
                }
                item.files.append(.init(name: file.lastPathComponent, type: file.mimeType, size: sizes[index]))
            }
            let sealed = try AES.GCM.seal(
                JSONEncoder().encode(item), using: key, authenticating: Self.mark(item.id, -1, 0))
            try sealed.combined!.write(to: started.appending(path: "item"))
            try manager.moveItem(at: started, to: home(place.id, item.id))
        } catch {
            try? manager.removeItem(at: started)
            throw manager.fileExists(atPath: home(place.id).path) ? error : Gone()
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

    private func home(_ server: UUID) -> URL { folder.appending(path: server.uuidString) }
    private func home(_ server: UUID, _ id: UUID) -> URL { home(server).appending(path: id.uuidString) }

    /// What a share that was stopped in the middle left in clear.
    static func empty(_ folder: URL) {
        let left = try? FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil)
        for file in left ?? [] { try? FileManager.default.removeItem(at: file) }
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

/// The copies in clear of what is being shared, until it is kept or given up. Another app may
/// still be handing a file over when the person cancels: after `end` nothing is copied any more.
final class Copies: @unchecked Sendable {
    let folder: URL
    private let lock = NSLock()
    private var ended = false

    init(in parent: URL) { folder = parent.appending(path: UUID().uuidString) }

    func keep(_ file: URL, named name: String, number: Int) -> URL? {
        lock.withLock {
            guard !ended else { return nil }
            let home = folder.appending(path: String(number)), place = home.appending(path: name)
            do {
                try FileManager.default.createDirectory(at: home, withIntermediateDirectories: true)
                try FileManager.default.copyItem(at: file, to: place)
                return place
            } catch {
                try? FileManager.default.removeItem(at: home)
                return nil
            }
        }
    }

    /// Waits for the copy being made: when this returns nothing is left, and nothing follows.
    func end() async {
        await Task.detached { [self] in
            lock.withLock {
                ended = true
                try? FileManager.default.removeItem(at: folder)
            }
        }.value
    }
}
