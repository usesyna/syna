import AppIntents
import SwiftUI
import WidgetKit

struct TodaySettings: WidgetConfigurationIntent {
    static let title: LocalizedStringResource = "today.name"
    @Parameter(title: "server") var server: ServerChoice?
}

/// The rows assigned to the person that are due today or late.
struct TodayWidget: Widget {
    var body: some WidgetConfiguration {
        AppIntentConfiguration(kind: "today", intent: TodaySettings.self, provider: TodayProvider()) { entry in
            TodayView(entry: entry).paper()
        }
        .configurationDisplayName("today.name")
        .description("today.about")
        .supportedFamilies([.systemSmall, .systemMedium, .systemLarge])
    }
}

struct TodayEntry: TimelineEntry {
    enum State {
        /// No server: the app has to be opened, and signed in to.
        case noServer
        /// The app has not said anything of this server yet.
        case nothingYet
        case shown(Glance.Shown, quiet: Bool)
    }

    let date: Date
    var state: State
    var place: Glance.Place?
    var key = ""

    func link(_ path: String) -> URL? { place.flatMap { Glance.link(path, to: $0, key: key) } }
}

struct TodayProvider: AppIntentTimelineProvider {
    func placeholder(in context: Context) -> TodayEntry { sample(quiet: true) }

    func snapshot(for settings: TodaySettings, in context: Context) async -> TodayEntry {
        let entry = entry(settings, at: .now)
        // The gallery, before there is anything to show.
        if context.isPreview, case .shown = entry.state { return entry }
        return context.isPreview ? sample(quiet: Glance.shared.known?.quiet ?? false) : entry
    }

    /// The days pass also when the app is not opened: what was for tomorrow becomes for today.
    func timeline(for settings: TodaySettings, in context: Context) async -> Timeline<TodayEntry> {
        let calendar = Calendar.current, start = calendar.startOfDay(for: .now)
        var dates = [Date.now] + (1...3).compactMap { calendar.date(byAdding: .day, value: $0, to: start) }
        if let place = Glance.shared.known?.place(settings.server), let at = Glance.shared.rows(of: place.id)?.at {
            dates.append(at + Glance.old)
        }
        let entries = dates.filter { $0 >= dates[0] }.sorted().map { entry(settings, at: $0) }
        return Timeline(entries: entries, policy: .atEnd)
    }

    private func entry(_ settings: TodaySettings, at date: Date) -> TodayEntry {
        guard let known = Glance.shared.known, let place = known.place(settings.server) else {
            return TodayEntry(date: date, state: .noServer)
        }
        let rows = Glance.shared.rows(of: place.id)
        let state = rows.map { TodayEntry.State.shown(Glance.shown($0, at: date, quiet: known.quiet), quiet: known.quiet) }
        return TodayEntry(date: date, state: state ?? .nothingYet, place: place, key: known.key)
    }

    private func sample(quiet: Bool) -> TodayEntry {
        let today = Glance.day(.now), before = Glance.day(.now - 24 * 3600)
        let rows = [(before, "sample.1"), (today, "sample.2"), (today, "sample.3")].map { day, name in
            Glance.Row(day: day, id: UUID(), title: NSLocalizedString(name, comment: ""))
        }
        return TodayEntry(
            date: .now, state: .shown(Glance.shown(.init(at: .now, rows: rows), at: .now, quiet: quiet), quiet: quiet))
    }
}

struct TodayView: View {
    @Environment(\.widgetFamily) private var family
    let entry: TodayEntry

    var body: some View {
        Group {
            switch entry.state {
            case .noServer: said("open.signIn")
            case .nothingYet: said("open.update")
            case .shown(let shown, let quiet):
                if shown.count == 0 {
                    said("today.none", since: shown.since)
                } else if quiet {
                    numbers(shown)
                } else if family == .systemSmall {
                    small(shown)
                } else {
                    list(shown)
                }
            }
        }
        .foregroundStyle(Color("Ink"))
        .dynamicTypeSize(...DynamicTypeSize.xLarge)
        .widgetURL(small?.id.flatMap { entry.link("/pages/\($0.uuidString.lowercased())") } ?? entry.link("/"))
    }

    /// The small one is a single place to touch: the row it names.
    private var small: Glance.Row? {
        guard family == .systemSmall, case .shown(let shown, _) = entry.state else { return nil }
        return shown.rows.first
    }

    private var title: some View {
        Text("today.name").font(.subheadline.weight(.semibold)).lineLimit(1).minimumScaleFactor(0.8)
    }

    private func said(_ words: LocalizedStringKey, since: Date? = nil) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            title
            Spacer(minLength: 0)
            Text(words).font(.subheadline).foregroundStyle(Color("Muted"))
            updated(since)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .leading)
    }

    private func numbers(_ shown: Glance.Shown) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            title
            Spacer(minLength: 0)
            HStack(alignment: .firstTextBaseline, spacing: family == .systemSmall ? 18 : 36) {
                number(shown.today, "today.number", Color("Accent"))
                if shown.late > 0 { number(shown.late, "late.number", Color("Danger")) }
            }
            updated(shown.since)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .leading)
    }

    private func number(_ count: Int, _ what: LocalizedStringKey, _ color: Color) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(verbatim: "\(count)\(count >= Glance.most ? "+" : "")")
                .font(.system(size: 36, weight: .semibold)).monospacedDigit()
                .foregroundStyle(color).widgetAccentable()
            Text(what).font(.caption).foregroundStyle(Color("Muted"))
        }
        .lineLimit(1)
        .minimumScaleFactor(0.6)
        .accessibilityElement(children: .combine)
    }

    private func small(_ shown: Glance.Shown) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                title
                Spacer(minLength: 4)
                total(shown)
            }
            Spacer(minLength: 0)
            if let row = shown.rows.first {
                Text(name(row)).font(.callout.weight(.medium)).lineLimit(3).privacySensitive()
                when(row)
            }
            updated(shown.since)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .leading)
    }

    private func list(_ shown: Glance.Shown) -> some View {
        // One less where a line of words has to stay below them.
        let room = (family == .systemLarge ? 8 : 3) - (shown.since != nil && family == .systemMedium ? 1 : 0)
        return VStack(alignment: .leading, spacing: 0) {
            HStack {
                title
                Spacer(minLength: 4)
                total(shown)
            }
            .padding(.bottom, 6)
            ForEach(Array(shown.rows.prefix(room).enumerated()), id: \.offset) { _, row in
                Divider().overlay(Color("Line"))
                if let id = row.id, let url = entry.link("/pages/\(id.uuidString.lowercased())") {
                    Link(destination: url) { line(row) }
                } else {
                    line(row)
                }
            }
            Spacer(minLength: 0)
            updated(shown.since)
        }
    }

    private func line(_ row: Glance.Row) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            VStack(alignment: .leading, spacing: 1) {
                Text(name(row)).font(.subheadline.weight(.medium))
                if family == .systemLarge, let project = row.project {
                    Text(project).font(.caption2).foregroundStyle(Color("Muted"))
                }
            }
            .privacySensitive()
            Spacer(minLength: 0)
            when(row).layoutPriority(1)
        }
        .lineLimit(1)
        .padding(.vertical, family == .systemLarge ? 5 : 6)
        .contentShape(Rectangle())
    }

    private func total(_ shown: Glance.Shown) -> some View {
        Text(verbatim: "\(shown.count)\(shown.more ? "+" : "")")
            .font(.subheadline.weight(.semibold)).monospacedDigit()
            .foregroundStyle(Color("Accent")).widgetAccentable()
            .accessibilityLabel("total \(shown.count)")
    }

    private func name(_ row: Glance.Row) -> String {
        row.title.flatMap { $0.isEmpty ? nil : $0 } ?? String(localized: "untitled")
    }

    /// Late ones say since when.
    @ViewBuilder private func when(_ row: Glance.Row) -> some View {
        if row.day < Glance.day(entry.date) {
            Text(Self.date(row.day)).font(.caption).foregroundStyle(Color("Danger"))
                .accessibilityLabel("late \(Self.date(row.day))")
        } else {
            Text("today").font(.caption).foregroundStyle(Color("Muted"))
        }
    }

    private static func date(_ day: String) -> String {
        let parts = day.split(separator: "-").compactMap { Int($0) }
        guard parts.count == 3,
            let date = Calendar(identifier: .gregorian).date(
                from: DateComponents(year: parts[0], month: parts[1], day: parts[2]))
        else { return day }
        return date.formatted(.dateTime.day().month(.abbreviated))
    }

    @ViewBuilder private func updated(_ at: Date?) -> some View {
        if let at {
            let same = Calendar.current.isDate(at, inSameDayAs: entry.date)
            let when = same
                ? at.formatted(date: .omitted, time: .shortened) : at.formatted(.dateTime.day().month(.abbreviated))
            Text("updated \(when)").font(.caption2).foregroundStyle(Color("Muted")).lineLimit(1).minimumScaleFactor(0.8)
        }
    }
}
