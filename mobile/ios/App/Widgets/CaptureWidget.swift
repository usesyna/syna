import AppIntents
import SwiftUI
import WidgetKit

enum CaptureKind: String, AppEnum {
    case note, photo, voice

    static let typeDisplayRepresentation: TypeDisplayRepresentation = "capture.kind"
    static let caseDisplayRepresentations: [CaptureKind: DisplayRepresentation] = [
        .note: "note", .photo: "photo", .voice: "voice",
    ]

    var start: Glance.Start { Glance.Start(rawValue: rawValue)! }
    var symbol: String { ["note": "square.and.pencil", "photo": "camera", "voice": "mic"][rawValue]! }
    var name: LocalizedStringKey { LocalizedStringKey(rawValue) }
}

struct CaptureSettings: WidgetConfigurationIntent {
    static let title: LocalizedStringResource = "capture.name"
    static let description = IntentDescription("capture.settings")
    /// For the sizes that are a single place to touch. The wide one has all three.
    @Parameter(title: "capture.kind", default: .note) var kind: CaptureKind
    @Parameter(title: "server") var server: ServerChoice?
}

/// Opens a note, the camera or a recording. It shows nothing of what is inside.
@main
struct CaptureWidget: Widget {
    var body: some WidgetConfiguration {
        AppIntentConfiguration(kind: "capture", intent: CaptureSettings.self, provider: CaptureProvider()) { entry in
            CaptureView(entry: entry).paper()
        }
        .configurationDisplayName("capture.name")
        .description("capture.about")
        .supportedFamilies([.systemSmall, .systemMedium, .accessoryCircular])
    }
}

struct CaptureEntry: TimelineEntry {
    let date = Date.now
    var kind: CaptureKind = .note
    var place: Glance.Place?
    var key = ""

    func link(_ kind: CaptureKind) -> URL? {
        place.flatMap { Glance.link("/capture", to: $0, key: key, start: kind.start) }
    }
}

struct CaptureProvider: AppIntentTimelineProvider {
    func placeholder(in context: Context) -> CaptureEntry { CaptureEntry() }

    func snapshot(for settings: CaptureSettings, in context: Context) async -> CaptureEntry {
        let known = Glance.shared.known
        return CaptureEntry(kind: settings.kind, place: known?.place(settings.server), key: known?.key ?? "")
    }

    /// The app says when the servers change.
    func timeline(for settings: CaptureSettings, in context: Context) async -> Timeline<CaptureEntry> {
        Timeline(entries: [await snapshot(for: settings, in: context)], policy: .never)
    }
}

struct CaptureView: View {
    @Environment(\.widgetFamily) private var family
    @Environment(\.widgetRenderingMode) private var mode
    let entry: CaptureEntry

    var body: some View {
        switch family {
        case .accessoryCircular:
            ZStack {
                AccessoryWidgetBackground()
                Image(systemName: entry.kind.symbol).font(.title2.weight(.medium)).widgetAccentable()
            }
            .accessibilityElement()
            .accessibilityLabel(Text(entry.kind.name))
            .widgetURL(entry.link(entry.kind))
        case .systemSmall:
            VStack(alignment: .leading) {
                symbol(entry.kind).font(.system(size: 30, weight: .medium))
                Spacer(minLength: 0)
                Text(entry.kind.name).font(.headline)
                Text("capture.where").font(.caption).foregroundStyle(Color("Muted"))
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .leading)
            .foregroundStyle(Color("Ink"))
            .dynamicTypeSize(...DynamicTypeSize.xLarge)
            .widgetURL(entry.link(entry.kind))
        default:
            VStack(alignment: .leading, spacing: 10) {
                Text("capture.name").font(.subheadline.weight(.semibold))
                HStack(spacing: 8) {
                    ForEach(CaptureKind.allCases, id: \.self) { kind in
                        if let url = entry.link(kind) { Link(destination: url) { tile(kind) } } else { tile(kind) }
                    }
                }
            }
            .foregroundStyle(Color("Ink"))
            .dynamicTypeSize(...DynamicTypeSize.xLarge)
        }
    }

    private func symbol(_ kind: CaptureKind) -> some View {
        Image(systemName: kind.symbol).foregroundStyle(Color("Accent")).widgetAccentable().accessibilityHidden(true)
    }

    private func tile(_ kind: CaptureKind) -> some View {
        VStack(spacing: 8) {
            symbol(kind).font(.system(size: 22, weight: .medium)).frame(height: 26)
            Text(kind.name).font(.footnote.weight(.medium)).lineLimit(1).minimumScaleFactor(0.8)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        // Tinted by the system, only how opaque a color is counts: a full one would cover the rest.
        .background(mode == .fullColor ? Color("Subtle") : .primary.opacity(0.12), in: RoundedRectangle(cornerRadius: 12))
    }
}
