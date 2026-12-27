import CryptoKit
import Foundation

/// What a person opened on a server, kept to be read again without a network. Each server has a
/// key of its own in the keychain and a folder that no backup takes: without the key the folder
/// says nothing, so erasing begins with the key and is over even if the app is stopped there.
///
/// What was kept is what the server let the person read then. Whenever the server is reached again
/// after it was not, a new round begins (`challenge`), and what belongs to an earlier one is not
/// shown until the server gives it again: that is the only way to know it may still be read. So
/// without a network one finds what was confirmed in the last round. What the server refuses
/// meanwhile is forgotten at once.
final class Offline: @unchecked Sendable {
    static let shared = Offline(
        folder: URL.applicationSupportDirectory.appending(path: "Offline"))

    enum Missing: Error {
        /// Nothing that may be shown.
        case nothing
        /// Too long without reaching the server, or a clock that was set back.
        case expired
        case locked
    }

    struct Entry: Codable {
        let address: String
        let type: String
        let at: Date
        let round: Int
    }

    private struct State: Codable {
        /// When the server last answered this device.
        var reached: Date
        /// The latest time this phone was seen to have: a clock set back does not give more days.
        var seen: Date
        var round = 0
        /// A round began, and the server has not said since that this may be kept.
        var asking: Bool?
    }

    static let most = 300
    static let mostBytes = 200 << 20
    static let largest = 10 << 20
    static let days: TimeInterval = 7 * 86_400
    /// How long a round lasts at most: then all is asked again, also if the server never went away.
    static let longest: TimeInterval = 86_400
    /// How many of the last ones are confirmed without being opened.
    static let recent = 50

    let folder: URL
    var now: () -> Date = { .now }
    private let lock = NSLock()

    init(folder: URL) { self.folder = folder }

    // MARK: - Whether anything is kept

    /// Nothing is kept until the server says it may be, by the setting of its administrator. Said
    /// again in a round of its own, it is the only thing that makes the days start again: what the
    /// widgets or the notifications ask of the server says nothing of what is kept.
    func allow(_ on: Bool, _ server: UUID) throws {
        try lock.withLock {
            guard on else { return erase(server) }
            guard !DeviceSession.isShut(server) else { throw Missing.nothing }
            if var state = state(server), now().timeIntervalSince(state.reached) <= Self.days {
                let old = abs(now().timeIntervalSince(state.reached)) > Self.longest
                guard state.asking == true || old else { return }
                if state.asking != true { state.round += 1 }
                state.asking = nil
                state.reached = now()
                state.seen = now()
                return try write(state, server)
            }
            erase(server)
            try FileManager.default.createDirectory(at: home(server), withIntermediateDirectories: true)
            var all = folder
            var values = URLResourceValues()
            values.isExcludedFromBackup = true
            try all.setResourceValues(values)
            let key = SymmetricKey(size: .bits256).withUnsafeBytes { Data($0) }
            try Keychain.write(key.base64EncodedString(), Self.account(server))
            try write(State(reached: now(), seen: now()), server)
        }
    }

    func eraseAll(of server: UUID) { lock.withLock { erase(server) } }

    /// What is left of servers that are gone, and what is too old, also if nobody opens it.
    func clean(keeping servers: [UUID]) {
        lock.withLock {
            for place in contents(of: folder) {
                guard let server = UUID(uuidString: place.lastPathComponent), servers.contains(server) else {
                    try? FileManager.default.removeItem(at: place)
                    continue
                }
                if DeviceSession.isShut(server) { erase(server) } else { _ = try? current(server) }
            }
        }
    }

    /// The key goes first: from then on what is left on the disk cannot be read.
    private func erase(_ server: UUID) {
        Keychain.delete(Self.account(server))
        try? FileManager.default.removeItem(at: home(server))
    }

    // MARK: - The server

    /// The server is back after it could not be reached: what is kept waits to be confirmed.
    func challenge(_ server: UUID) throws {
        try lock.withLock {
            guard var state = state(server) else { return }
            state.round += 1
            state.asking = true
            do { try write(state, server) } catch {
                // What cannot be closed goes.
                erase(server)
                throw error
            }
        }
    }

    /// Throws `expired` once what was read may no longer be, also where it is on screen.
    func left(_ server: UUID) throws { try lock.withLock { _ = try current(server) } }

    // MARK: - Keeping and reading

    func save(_ data: Data, type: String, at address: String, of server: UUID) throws {
        guard data.count <= Self.largest else { return forget(address, of: server) }
        try lock.withLock {
            guard let state = state(server), let key = key(server) else { return }
            let name = Self.name(address, key)
            let entry = try JSONEncoder().encode(Entry(address: address, type: type, at: now(), round: state.round))
            let head = try AES.GCM.seal(entry, using: key, authenticating: Data("\(name)/head".utf8)).combined!
            let body = try AES.GCM.seal(data, using: key, authenticating: Data("\(name)/body".utf8)).combined!
            let length = withUnsafeBytes(of: UInt32(head.count).littleEndian) { Data($0) }
            try (length + head + body).write(to: home(server).appending(path: name), options: .atomic)
            trim(server)
        }
    }

    func read(_ address: String, of server: UUID, locked: Bool) throws -> (Entry, Data) {
        guard !locked else { throw Missing.locked }
        return try lock.withLock {
            let state = try current(server)
            guard let key = key(server) else { throw Missing.nothing }
            let name = Self.name(address, key), place = home(server).appending(path: name)
            guard let (entry, handle) = head(place, key) else { throw Missing.nothing }
            defer { try? handle.close() }
            guard entry.round == state.round, let sealed = try? handle.readToEnd(),
                let box = try? AES.GCM.SealedBox(combined: sealed),
                let data = try? AES.GCM.open(box, using: key, authenticating: Data("\(name)/body".utf8))
            else { throw Missing.nothing }
            // Read again, it is among the last to go.
            try? FileManager.default.setAttributes([.modificationDate: now()], ofItemAtPath: place.path)
            return (entry, data)
        }
    }

    func forget(_ address: String, of server: UUID) {
        lock.withLock {
            guard let key = key(server) else { return }
            try? FileManager.default.removeItem(at: home(server).appending(path: Self.name(address, key)))
        }
    }

    /// The next of the last ones that the server has not confirmed since it is back.
    func unconfirmed(of server: UUID) -> String? {
        lock.withLock {
            guard let state = try? current(server), let key = key(server) else { return nil }
            for place in entries(server).prefix(Self.recent) {
                guard let (entry, handle) = head(place, key) else { continue }
                try? handle.close()
                if entry.round != state.round { return entry.address }
            }
            return nil
        }
    }

    // MARK: - On the disk

    /// What holds now, or why nothing may be read.
    private func current(_ server: UUID) throws -> State {
        guard FileManager.default.fileExists(atPath: home(server).appending(path: "state").path) else {
            throw Missing.nothing
        }
        guard var state = state(server) else { throw Missing.expired }
        let now = now()
        guard now.timeIntervalSince(state.reached) <= Self.days else {
            // The state stays, without its key: it still says why.
            Keychain.delete(Self.account(server))
            for place in entries(server) { try? FileManager.default.removeItem(at: place) }
            throw Missing.expired
        }
        guard now.timeIntervalSince(state.seen) > -300 else { throw Missing.expired }
        if now.timeIntervalSince(state.seen) > 600 {
            state.seen = now
            try write(state, server)
        }
        return state
    }

    private func state(_ server: UUID) -> State? {
        guard let key = key(server), let data = try? Data(contentsOf: home(server).appending(path: "state")),
            let box = try? AES.GCM.SealedBox(combined: data),
            let text = try? AES.GCM.open(box, using: key, authenticating: Data("state".utf8))
        else { return nil }
        return try? JSONDecoder().decode(State.self, from: text)
    }

    private func write(_ state: State, _ server: UUID) throws {
        guard let key = key(server) else { throw Missing.nothing }
        try AES.GCM.seal(JSONEncoder().encode(state), using: key, authenticating: Data("state".utf8)).combined!
            .write(to: home(server).appending(path: "state"), options: .atomic)
    }

    /// Who it is, and the rest of the file still to be read.
    private func head(_ place: URL, _ key: SymmetricKey) -> (Entry, FileHandle)? {
        guard let handle = try? FileHandle(forReadingFrom: place) else { return nil }
        guard let count = try? handle.read(upToCount: 4), count.count == 4,
            let sealed = try? handle.read(upToCount: count.enumerated().reduce(0) { $0 | Int($1.element) << (8 * $1.offset) }),
            let box = try? AES.GCM.SealedBox(combined: sealed),
            let text = try? AES.GCM.open(
                box, using: key, authenticating: Data("\(place.lastPathComponent)/head".utf8)),
            let entry = try? JSONDecoder().decode(Entry.self, from: text)
        else {
            try? handle.close()
            return nil
        }
        return (entry, handle)
    }

    /// The oldest go first.
    private func trim(_ server: UUID) {
        var bytes = 0
        for (index, place) in entries(server).enumerated() {
            bytes += (try? place.resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? 0
            if index >= Self.most || bytes > Self.mostBytes { try? FileManager.default.removeItem(at: place) }
        }
    }

    /// The last ones kept or read come first.
    private func entries(_ server: UUID) -> [URL] {
        contents(of: home(server)).filter { $0.lastPathComponent.count == 64 }
            .map { ($0, (try? $0.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate) ?? .distantPast) }
            .sorted { $0.1 > $1.1 }
            .map(\.0)
    }

    private func contents(of folder: URL) -> [URL] {
        (try? FileManager.default.contentsOfDirectory(
            at: folder, includingPropertiesForKeys: [.contentModificationDateKey, .fileSizeKey])) ?? []
    }

    /// The names say nothing of what was opened either.
    private static func name(_ address: String, _ key: SymmetricKey) -> String {
        HMAC<SHA256>.authenticationCode(for: Data(address.utf8), using: key).map { String(format: "%02x", $0) }.joined()
    }

    private func home(_ server: UUID) -> URL { folder.appending(path: server.uuidString) }
    private static func account(_ server: UUID) -> String { "offline.\(server.uuidString)" }

    private func key(_ server: UUID) -> SymmetricKey? {
        Keychain.read(Self.account(server)).flatMap { Data(base64Encoded: $0) }.map { SymmetricKey(data: $0) }
    }
}
