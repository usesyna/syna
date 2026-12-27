import CryptoKit
import Foundation

/// What the widgets show, left by the app: they ask no server and have no token. For each server
/// the rows assigned to the person that have a day, and with the lock of the app on only the
/// days. Encrypted with a key that stays on this device.
struct Glance {
    static let shared = Glance(
        folder: FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: GroupKey.group)?
            .appending(path: "Widgets") ?? FileManager.default.temporaryDirectory.appending(path: "Widgets"))

    struct Place: Codable, Identifiable, Hashable {
        let id: UUID
        let url: URL
        let person: String

        var host: String { (url.host() ?? "") + (url.port.map { ":\($0)" } ?? "") }
    }

    /// The servers of the app, and what the widgets must know of it.
    struct Known: Codable {
        var places: [Place] = []
        var active: UUID?
        /// The app is locked by its person: nothing but numbers. So until the app says otherwise.
        var quiet = true
        /// What tells a link of a widget from one of a page or of another app.
        var key = UUID().uuidString

        /// What each place is called where a widget is set up. Nothing with the lock on: whoever
        /// holds the phone gets there without opening the app.
        var names: [String?] {
            places.map { place in
                if quiet { return nil }
                // Two accounts on the same server are told apart by who they are of.
                let alone = places.filter { $0.host == place.host }.count == 1
                return alone ? place.host : "\(place.host), \(place.person)"
            }
        }
    }

    struct Row: Codable, Equatable {
        /// As `2026-12-31`, where the phone is.
        let day: String
        var id: UUID?
        var title: String?
        var project: String?
    }

    struct Rows: Codable {
        let at: Date
        var rows: [Row]
    }

    /// The largest page of the server. With as many as this there may be more.
    static let most = 100
    /// Rows further away than this wait for the next time the app is opened.
    static let ahead = 7
    /// After this a widget says when it was updated.
    static let old: TimeInterval = 3 * 3600

    let folder: URL
    private static let kept = GroupKey(service: "com.usesyna.app.widgets")

    // MARK: - Files

    var known: Known? { read("known") }

    /// Changes what is known. Nothing is written while the keychain cannot be read.
    func change(_ change: (inout Known) -> Void) {
        guard (try? Self.kept.key()) != nil else { return }
        var known = known ?? Known()
        change(&known)
        write(known, "known")
    }

    func rows(of server: UUID) -> Rows? { read(server.uuidString) }

    /// They have names: with the phone locked they can be replaced and not read.
    @discardableResult
    func keep(_ rows: Rows, of server: UUID) -> Bool { write(rows, server.uuidString, .completeFileProtectionUnlessOpen) }

    func forget(_ server: UUID) {
        try? FileManager.default.removeItem(at: folder.appending(path: server.uuidString))
    }

    func keepOnly(_ servers: [UUID]) {
        let left = (try? FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil)) ?? []
        for id in left.compactMap({ UUID(uuidString: $0.lastPathComponent) }) where !servers.contains(id) {
            forget(id)
        }
    }

    static func deleteKey() { kept.delete() }

    private func read<Value: Decodable>(_ name: String) -> Value? {
        guard let key = try? Self.kept.saved(),
            let data = try? Data(contentsOf: folder.appending(path: name)),
            let box = try? AES.GCM.SealedBox(combined: data),
            let text = try? AES.GCM.open(box, using: key, authenticating: Data(name.utf8))
        else { return nil }
        return try? JSONDecoder().decode(Value.self, from: text)
    }

    /// What cannot be written is deleted: the one before may say more than it should.
    @discardableResult
    private func write(
        _ value: some Encodable, _ name: String,
        _ protection: Data.WritingOptions = .completeFileProtectionUntilFirstUserAuthentication
    ) -> Bool {
        let place = folder.appending(path: name)
        do {
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
            var all = folder
            var values = URLResourceValues()
            values.isExcludedFromBackup = true
            try all.setResourceValues(values)
            let sealed = try AES.GCM.seal(
                JSONEncoder().encode(value), using: Self.kept.key(), authenticating: Data(name.utf8))
            try sealed.combined!.write(to: place, options: [.atomic, protection])
            return true
        } catch {
            try? FileManager.default.removeItem(at: place)
            return false
        }
    }

    // MARK: - Days

    static func day(_ date: Date) -> String {
        let parts = Calendar(identifier: .gregorian).dateComponents([.year, .month, .day], from: date)
        return String(format: "%04d-%02d-%02d", parts.year!, parts.month!, parts.day!)
    }

    /// The day of a date of the server: one with a time is an instant, seen from here.
    static func day(due: String) -> String {
        let plain = due.replacing(/[.]\d+/, with: "")
        guard plain.count > 10 else { return plain }
        let format = DateFormatter()
        format.locale = Locale(identifier: "en_US_POSIX")
        for shape in ["ss", ""].flatMap({ end in ["XXXXX", "XXX", ""].map { "yyyy-MM-dd'T'HH:mm\(end.isEmpty ? "" : ":ss")\($0)" } }) {
            format.dateFormat = shape
            if let date = format.date(from: plain) { return day(date) }
        }
        return String(plain.prefix(10))
    }

    // MARK: - What is shown

    struct Shown {
        var late = 0
        var today = 0
        /// Those that have a name to show, the oldest first.
        var rows: [Row] = []
        /// There may be more than the server gave at once.
        var more = false
        /// When it was updated, once that is worth saying.
        var since: Date?

        var count: Int { late + today }
    }

    static func shown(_ all: Rows, at now: Date, quiet: Bool) -> Shown {
        let today = day(now)
        let due = all.rows.filter { $0.day <= today }
        var shown = Shown()
        shown.late = due.filter { $0.day < today }.count
        shown.today = due.count - shown.late
        shown.rows = quiet ? [] : due.filter { $0.id != nil }
        shown.more = due.count >= most
        shown.since = now.timeIntervalSince(all.at) >= old ? all.at : nil
        return shown
    }

    // MARK: - Links

    enum Start: String, CaseIterable { case note, photo, voice }

    /// A link of a widget: the ordinary one of the app, with which of the servers it is for and
    /// what to begin. `Links` listens to those two only with the key.
    static func link(_ path: String, to place: Place, key: String, start: Start? = nil) -> URL? {
        var items = [
            URLQueryItem(name: "url", value: place.url.absoluteString + path),
            URLQueryItem(name: "server", value: place.id.uuidString),
            URLQueryItem(name: "key", value: key),
        ]
        if let start { items.append(.init(name: "start", value: start.rawValue)) }
        return URL(string: "syna://open")?.appending(queryItems: items)
    }
}
