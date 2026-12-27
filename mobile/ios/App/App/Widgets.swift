import UIKit
import WidgetKit

/// Keeps what the widgets show up to date, for all the servers: when the app opens, when it
/// leaves and when a notification comes.
@MainActor
final class Widgets {
    static let shared = Widgets()

    private struct Feed: Decodable {
        struct Task: Decodable {
            let id: UUID
            let title: String
            let project_name: String
            let due: String?
        }
        let tasks: [Task]
    }

    /// Replaced in the tests.
    var store = Glance.shared
    /// How many times what a server left was cleared: an answer asked before that is not kept.
    private var turns: [UUID: Int] = [:]
    private var refreshing: Task<Void, Never>?
    /// Asked again in the meantime: what is under way may have read too early.
    private var again = false

    func set(_ servers: [Server], active: Server?) {
        store.change {
            $0.places = servers.map { .init(id: $0.id, url: $0.url, person: $0.person) }
            $0.active = active?.id
        }
        store.keepOnly(servers.map(\.id))
        show()
    }

    /// With the lock of the app on, what was kept loses its names at once.
    func setQuiet(_ quiet: Bool) {
        guard store.known?.quiet != quiet else { return }
        store.change { $0.quiet = quiet }
        if quiet {
            for place in store.known?.places ?? [] {
                guard let all = store.rows(of: place.id) else { continue }
                store.keep(.init(at: all.at, rows: all.rows.map { .init(day: $0.day) }), of: place.id)
            }
        }
        show()
    }

    /// Signed out, removed, or a session that ended.
    func clear(_ server: UUID) {
        turns[server, default: 0] += 1
        store.forget(server)
        show()
    }

    func refresh() async {
        again = true
        if let refreshing { return await refreshing.value }
        let task = Task {
            // The person may be leaving the app.
            let background = UIApplication.shared.beginBackgroundTask()
            while again {
                again = false
                await withTaskGroup(of: Void.self) { all in
                    for server in Servers.shared.all { all.addTask { await self.refresh(server) } }
                }
                show()
            }
            refreshing = nil
            UIApplication.shared.endBackgroundTask(background)
        }
        refreshing = task
        await task.value
    }

    private func refresh(_ server: Server) async {
        let turn = turns[server.id, default: 0]
        do {
            let feed = try JSONDecoder().decode(Feed.self, from: try await ask(server))
            guard turns[server.id, default: 0] == turn, Servers.shared.all.contains(where: { $0.id == server.id })
            else { return }
            let last = Glance.day(Date() + Double(Glance.ahead) * 24 * 3600)
            let quiet = store.known?.quiet ?? true
            let rows = feed.tasks.compactMap { task -> Glance.Row? in
                guard let day = task.due.map(Glance.day(due:)), day <= last else { return nil }
                return quiet
                    ? .init(day: day) : .init(day: day, id: task.id, title: task.title, project: task.project_name)
            }
            store.keep(.init(at: .now, rows: rows), of: server.id)
        } catch let refused as Refused where [401, 403].contains(refused.status) {
            // The server no longer lets this person, or the app, read them.
            if turns[server.id, default: 0] == turn { clear(server.id) }
        } catch {
            // No network: what is there stays, and says how old it is.
        }
    }

    private func ask(_ server: Server) async throws -> Data {
        let session = Servers.shared.session(of: server)
        let url = server.url.appending(path: "api/v1/me/tasks/feed")
            .appending(queryItems: [.init(name: "limit", value: String(Glance.most))])
        let token = try await session.token()
        do {
            return try await Http.call(url, token: token, within: 15)
        } catch let refused as Refused where refused.status == 401 {
            return try await Http.call(url, token: session.token(refused: token), within: 15)
        }
    }

    private func show() { WidgetCenter.shared.reloadAllTimelines() }
}
