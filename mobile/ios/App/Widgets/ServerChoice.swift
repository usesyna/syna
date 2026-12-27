import AppIntents

/// The app reads it too, to ask only for the servers that a widget shows.
struct TodaySettings: WidgetConfigurationIntent {
    static let title: LocalizedStringResource = "today.name"
    @Parameter(title: "server") var server: ServerChoice?
}

/// The server a widget is of, chosen in its settings: the one in use until the person says so.
struct ServerChoice: AppEntity {
    static let inUse = ServerChoice(id: "in-use", name: String(localized: "server.inUse"))
    static let typeDisplayRepresentation: TypeDisplayRepresentation = "server"
    static let defaultQuery = ServerQuery()

    let id: String
    let name: String

    var displayRepresentation: DisplayRepresentation { DisplayRepresentation(title: "\(name)") }

    static var all: [ServerChoice] {
        guard let known = Glance.shared.known else { return [inUse] }
        return [inUse] + zip(known.places, known.names).enumerated().map { index, one in
            .init(id: one.0.id.uuidString, name: one.1 ?? String(localized: "server \(index + 1)"))
        }
    }
}

struct ServerQuery: EntityQuery {
    func entities(for ids: [String]) async throws -> [ServerChoice] {
        ServerChoice.all.filter { ids.contains($0.id) }
    }
    func suggestedEntities() async throws -> [ServerChoice] { ServerChoice.all }
    func defaultResult() async -> ServerChoice? { .inUse }
}

extension Glance.Known {
    /// None when the one chosen is no longer in the app: another would not be what was asked.
    func place(_ choice: ServerChoice?) -> Glance.Place? {
        guard let choice, choice.id != ServerChoice.inUse.id else {
            return places.first { $0.id == active } ?? places.first
        }
        return places.first { $0.id.uuidString == choice.id }
    }
}
