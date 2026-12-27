import UIKit
import WidgetKit

/// Keeps what the widgets show up to date, for the servers they are of: when the app opens, when
/// it leaves and when a notification comes. With no widget of the things to do nothing is asked.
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
    var wanted: @MainActor () async -> Set<UUID> = Widgets.onScreen
    /// The app opens many times in a row: once in this long is enough.
    static let pause: Duration = .seconds(30)
    private var asked: [UUID: ContinuousClock.Instant] = [:]
    /// How many times what a server left was cleared: an answer asked before that is not kept.
    private var turns: [UUID: Int] = [:]
    private var refreshing: Task<UIBackgroundFetchResult, Never>?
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
        asked[server] = nil
        store.forget(server)
        show()
    }

    /// `after`: not again for a server that answered less than this ago.
    @discardableResult
    func refresh(after pause: Duration = .zero) async -> UIBackgroundFetchResult {
        if let refreshing {
            if pause == .zero { again = true }
            return await refreshing.value
        }
        let task = Task { () -> UIBackgroundFetchResult in
            // The person may be leaving the app.
            let background = Background()
            defer { background.end() }
            var results: [UIBackgroundFetchResult] = [], pause = pause
            repeat {
                again = false
                let wanted = await wanted()
                let servers = Servers.shared.all.filter { server in
                    wanted.contains(server.id) && asked[server.id].map { .now - $0 >= pause } ?? true
                }
                await withTaskGroup(of: UIBackgroundFetchResult.self) { all in
                    for server in servers { all.addTask { await self.refresh(server) } }
                    for await result in all { results.append(result) }
                }
                if !servers.isEmpty { show() }
                pause = .zero
            } while again
            refreshing = nil
            return results.contains(.newData) ? .newData : results.contains(.failed) ? .failed : .noData
        }
        refreshing = task
        return await task.value
    }

    /// For a notification, which says that something changed: always asked again, also after what
    /// is under way. Answers in time, whatever the servers do. What is late goes on for as long as the system
    /// lets it: stopped halfway, a new token could be lost.
    func refresh(within limit: Duration) async -> UIBackgroundFetchResult {
        await withCheckedContinuation { answer in
            var waiting: CheckedContinuation<UIBackgroundFetchResult, Never>? = answer
            let say = { (result: UIBackgroundFetchResult) in
                waiting?.resume(returning: result)
                waiting = nil
            }
            Task { say(await refresh()) }
            Task {
                try? await Task.sleep(for: limit)
                say(.failed)
            }
        }
    }

    /// The servers of the "My things today" widgets the person has.
    private static func onScreen() async -> Set<UUID> {
        let all = await withCheckedContinuation { answer in
            WidgetCenter.shared.getCurrentConfigurations { answer.resume(returning: (try? $0.get()) ?? []) }
        }
        guard let known = shared.store.known else { return [] }
        return Set(all.filter { $0.kind == "today" }.compactMap {
            known.place($0.widgetConfigurationIntent(of: TodaySettings.self)?.server)?.id
        })
    }

    private func refresh(_ server: Server) async -> UIBackgroundFetchResult {
        let turn = turns[server.id, default: 0]
        do {
            let feed = try JSONDecoder().decode(Feed.self, from: try await ask(server))
            guard turns[server.id, default: 0] == turn, Servers.shared.all.contains(where: { $0.id == server.id })
            else { return .noData }
            let last = Glance.day(Date() + Double(Glance.ahead) * 24 * 3600)
            let quiet = store.known?.quiet ?? true
            let rows = feed.tasks.compactMap { task -> Glance.Row? in
                guard let day = task.due.map(Glance.day(due:)), day <= last else { return nil }
                return quiet
                    ? .init(day: day) : .init(day: day, id: task.id, title: task.title, project: task.project_name)
            }
            guard store.keep(.init(at: .now, rows: rows), of: server.id) else { return .failed }
            asked[server.id] = .now
            return .newData
        } catch let refused as Refused where [401, 403].contains(refused.status) {
            // The server no longer lets this person, or the app, read them.
            if turns[server.id, default: 0] == turn { clear(server.id) }
        } catch {
            // No network: what is there stays, and says how old it is.
        }
        return .failed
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
