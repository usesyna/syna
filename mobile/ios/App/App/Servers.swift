import Foundation
import WebKit

/// A server the person signed in to. Each has a storage of its own for the web side.
struct Server: Codable, Identifiable, Equatable {
    let id: UUID
    let url: URL
    /// Who is signed in there: the same person coming back finds their storage again.
    var personId: String
    var person: String
}

/// The servers of this device and the one in use. What signs in to them is in the keychain.
@MainActor
final class Servers: ObservableObject {
    static let shared = Servers()

    @Published private(set) var all: [Server]
    /// None: the web side shows the list, where a server is chosen or added.
    @Published private(set) var active: Server?

    private let defaults: UserDefaults
    private var sessions: [UUID: DeviceSession] = [:]

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
        let saved = defaults.data(forKey: "servers")
        // The keychain outlives the app: installed again, it starts from nothing.
        if saved == nil {
            Keychain.deleteAll()
            Waiting.deleteKey()
            Glance.deleteKey()
            PushVault.delete(nil)
            PushVault.setQuiet(false)
        }
        let all = saved.flatMap { try? JSONDecoder().decode([Server].self, from: $0) } ?? []
        self.all = all
        active = defaults.string(forKey: "active").flatMap { id in
            all.first { $0.id.uuidString == id }
        }
        tellExtensions()
    }

    func session(of server: Server) -> DeviceSession {
        if let session = sessions[server.id] { return session }
        let session = DeviceSession(server: server.url, account: server.id.uuidString)
        sessions[server.id] = session
        return session
    }

    func activate(_ id: UUID?) {
        active = all.first { $0.id == id }
        save()
        // A widget may be of the one in use.
        Task { await Widgets.shared.refresh() }
    }

    /// Where files wait to be shown, those of each server apart. None outlives the view it is for.
    static func files(of server: UUID?) -> URL {
        FileManager.default.temporaryDirectory
            .appending(path: "files").appending(path: server?.uuidString ?? "none")
    }

    /// When a view opens: the files another one left halfway, and the storage of servers that
    /// were removed while it could not be, as when the app was closed.
    func removeOldStorage() async {
        try? FileManager.default.removeItem(at: Self.files(of: nil).deletingLastPathComponent())
        Offline.shared.clean(keeping: all.map(\.id))
        for server in all where DeviceSession.isShut(server.id) { Waiting.shared.dropOld(of: server.id) }
        for id in await WKWebsiteDataStore.allDataStoreIdentifiers where !all.contains(where: { $0.id == id }) {
            try? await WKWebsiteDataStore.remove(forIdentifier: id)
        }
    }

    /// The server just signed in to, in the place it had if the person was already there.
    func add(url: URL, tokens: Tokens, personId: String, person: String) async throws {
        var server = Server(id: UUID(), url: url, personId: personId, person: person)
        if let index = all.firstIndex(where: { $0.url == url && $0.personId == personId }) {
            server = all[index]
            all[index].person = person
            // The device is there once: what it had before ends.
            await session(of: server).signOut()
            Push.shared.signedInAgain(server.id.uuidString)
        } else {
            all.append(server)
        }
        try await session(of: server).replace(with: tokens)
        activate(server.id)
        // Signed in again, it is a new device for the server.
        Task { await Push.shared.renew(now: true) }
    }

    /// Signs out and forgets everything this device kept of the server.
    func remove(_ id: UUID) async {
        guard let server = all.first(where: { $0.id == id }) else { return }
        await session(of: server).signOut()
        await Push.shared.forget(id.uuidString)
        sessions[id] = nil
        all.removeAll { $0.id == id }
        // Again, now that nothing can be kept for it any more.
        Offline.shared.eraseAll(of: id)
        if active?.id == id { active = nil }
        save()
        try? FileManager.default.removeItem(at: Self.files(of: id))
        // Refused while a web view still uses it: the one of this server is going away.
        for _ in 0..<10 {
            do {
                try await WKWebsiteDataStore.remove(forIdentifier: id)
                return
            } catch {
                try? await Task.sleep(for: .milliseconds(300))
            }
        }
    }

    private func save() {
        defaults.set(try? JSONEncoder().encode(all), forKey: "servers")
        defaults.set(active?.id.uuidString, forKey: "active")
        tellExtensions()
    }

    /// The servers a thing can be shared to and a widget can be of. What is kept for the others goes.
    private func tellExtensions() {
        let first = all.filter { $0.id == active?.id }, others = all.filter { $0.id != active?.id }
        Waiting.shared.set(places: (first + others).map {
            let port = $0.url.port.map { ":\($0)" } ?? ""
            return .init(id: $0.id, host: ($0.url.host() ?? "") + port, person: $0.person)
        })
        Waiting.shared.keepOnly(all.map(\.id))
        Widgets.shared.set(all, active: active)
    }
}
