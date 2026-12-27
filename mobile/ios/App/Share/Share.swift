import ImageIO
import UIKit
import UniformTypeIdentifiers

/// What another app shares, read once and kept when the person says so.
@MainActor
final class Share: ObservableObject {
    enum State { case reading, ready, nothing, saving, saved }

    let places = Waiting.shared.places
    @Published var place: UUID?
    @Published var note = ""
    @Published private(set) var state = State.reading
    @Published private(set) var problem: String?
    @Published private(set) var url: URL?
    @Published private(set) var text: String?
    @Published private(set) var files: [URL] = []
    @Published private(set) var picture: UIImage?

    private let items: [NSExtensionItem]
    private let done: (Bool) -> Void
    private var title: String?
    /// The same for every try: it is kept once.
    private let id = UUID()
    private let folder = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)

    init(items: [NSExtensionItem], done: @escaping (Bool) -> Void) {
        self.items = items
        self.done = done
        place = places.first?.id
    }

    var name: String {
        title ?? url?.absoluteString ?? text ?? (files.count > 1
            ? String(format: NSLocalizedString("files", comment: ""), files.count)
            : files.first?.lastPathComponent ?? "")
    }

    func load() async {
        for item in items {
            let said = item.attributedContentText?.string.trimmingCharacters(in: .whitespacesAndNewlines)
            for provider in item.attachments ?? [] { await take(provider) }
            guard let said, !said.isEmpty else { continue }
            // Beside a link it is the name of the page; beside a photo, what goes with it.
            if url != nil { title = String(said.prefix(300)) } else if text == nil { text = said }
        }
        if let file = files.first { picture = Self.thumbnail(file) }
        state = url == nil && text == nil && files.isEmpty ? .nothing : .ready
    }

    private func take(_ provider: NSItemProvider) async {
        let types = provider.registeredTypeIdentifiers.compactMap { UTType($0) }
        let isLink = types.contains { $0.conforms(to: .url) && !$0.conforms(to: .fileURL) }
        if isLink, let link = try? await provider.loadItem(forTypeIdentifier: UTType.url.identifier) as? URL {
            if !link.isFileURL {
                url = link
                return
            }
        }
        // Words, and not a text file, which has a name.
        if provider.suggestedName == nil, types.contains(where: { $0.conforms(to: .plainText) }),
            let words = await Self.words(provider) {
            text = words
            return
        }
        // Photos offers its own format and one that everybody reads.
        let order = types.filter { $0.conforms(to: .jpeg) || $0.conforms(to: .png) } + types
        guard let type = order.first(where: { $0.conforms(to: .data) || $0.conforms(to: .fileURL) }) else { return }
        if let file = await copy(provider, type, number: files.count) { files.append(file) }
    }

    private static func words(_ provider: NSItemProvider) async -> String? {
        await withCheckedContinuation { continuation in
            guard provider.canLoadObject(ofClass: NSString.self) else { return continuation.resume(returning: nil) }
            _ = provider.loadObject(ofClass: NSString.self) { text, _ in
                continuation.resume(returning: text as? String)
            }
        }
    }

    /// The file the other app lends is gone when this returns: it is copied, never read whole.
    private func copy(_ provider: NSItemProvider, _ type: UTType, number: Int) async -> URL? {
        let folder = folder.appending(path: String(number))
        let given = provider.suggestedName
        return await withCheckedContinuation { continuation in
            _ = provider.loadFileRepresentation(forTypeIdentifier: type.identifier) { file, _ in
                guard let file else { return continuation.resume(returning: nil) }
                var name = given.map { $0.replacingOccurrences(of: "/", with: "-") } ?? file.lastPathComponent
                let ending = file.pathExtension
                if !ending.isEmpty, (name as NSString).pathExtension.lowercased() != ending.lowercased() {
                    name += ".\(ending)"
                }
                let place = folder.appending(path: name)
                do {
                    try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
                    try FileManager.default.copyItem(at: file, to: place)
                    continuation.resume(returning: place)
                } catch {
                    continuation.resume(returning: nil)
                }
            }
        }
    }

    /// Small, and read small: an extension that takes much memory is closed.
    private static func thumbnail(_ file: URL) -> UIImage? {
        guard let source = CGImageSourceCreateWithURL(file as CFURL, nil) else { return nil }
        let options: [CFString: Any] = [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true,
            kCGImageSourceThumbnailMaxPixelSize: 800,
        ]
        return CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary).map { UIImage(cgImage: $0) }
    }

    func save() async {
        guard state == .ready, let place = places.first(where: { $0.id == place }) else { return }
        state = .saving
        problem = nil
        let note = note.trimmingCharacters(in: .whitespacesAndNewlines)
        let item = Waiting.Item(
            id: id, at: .now, url: url?.absoluteString, title: title, text: text.map { String($0.prefix(50_000)) },
            note: note.isEmpty ? nil : String(note.prefix(4000)))
        do {
            let files = files
            try await Task.detached { try Waiting.shared.add(item, files: files, for: place) }.value
            clean()
            state = .saved
            UINotificationFeedbackGenerator().notificationOccurred(.success)
            try? await Task.sleep(for: .milliseconds(900))
            done(true)
        } catch let large as Waiting.TooLarge {
            let max = Int64((place.maxBytes ?? Waiting.usualMax) >> 20)
            problem = String(format: NSLocalizedString("tooLarge", comment: ""), large.name, max)
            state = .ready
        } catch {
            problem = NSLocalizedString("failed", comment: "")
            state = .ready
        }
    }

    func cancel() {
        clean()
        done(false)
    }

    /// The copies in clear do not stay.
    private func clean() { try? FileManager.default.removeItem(at: folder) }
}
