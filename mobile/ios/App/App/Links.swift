import Foundation

/// The links that open the app: `syna://open?url=` and the address of a page of a server. One
/// waits here until the page of its server takes it. A server that is not in the app is only
/// named: the person decides whether to add it.
@MainActor
final class Links: ObservableObject {
    static let shared = Links()

    /// Set for the page that is open, which asks for what waits.
    var onChange: (() -> Void)?
    private(set) var waiting: URL?
    /// What only a link of a widget may say: which of two accounts on a server, and what to begin.
    private var of: UUID?
    private var start: Glance.Start?

    enum Answer: Equatable {
        case none
        case path(String, start: Glance.Start? = nil)
        case unknown(String)
    }

    func receive(_ link: URL) {
        guard let url = Self.address(in: link) else { return }
        let server = Self.widget(link)
        // The account of a widget, or nothing: another one is not what was touched.
        if let server, !Self.has(server, url) { return }
        waiting = url
        of = server
        // Only what the widget has is begun, and only there.
        start = server != nil && url.path == "/capture" ? Self.value("start", in: link).flatMap(Glance.Start.init) : nil
        bringServer()
        onChange?()
    }

    /// Puts on screen the server of the link, if it is another one. Not while the app is
    /// locked: nothing of what is inside moves until it is opened.
    func bringServer() {
        guard let waiting, !Lock.shared.locked else { return }
        let servers = Servers.shared
        if let active = servers.active, leads(waiting, to: active) { return }
        if let known = servers.all.first(where: { leads(waiting, to: $0) }) {
            servers.activate(known.id)
        }
    }

    /// What the page of a server, or of none, has to open.
    func take(for server: Server?) -> Answer {
        guard let waiting, !Lock.shared.locked else { return .none }
        if let server, leads(waiting, to: server) {
            let start = start
            forget()
            return .path(Self.path(of: waiting), start: start)
        }
        if Servers.shared.all.contains(where: { leads(waiting, to: $0) }) { return .none }
        guard of == nil else {
            // Its account went away in the meantime.
            forget()
            return .none
        }
        return .unknown(Self.origin(waiting))
    }

    func forget() {
        waiting = nil
        of = nil
        start = nil
    }

    private func leads(_ link: URL, to server: Server) -> Bool {
        Self.origin(server.url) == Self.origin(link) && (of == nil || of == server.id)
    }

    /// The account a widget is of. Nil without its key: a link like any other.
    private static func widget(_ link: URL) -> UUID? {
        guard let key = value("key", in: link), key == Widgets.shared.store.known?.key else { return nil }
        // One that says none is of none that is here.
        return value("server", in: link).flatMap(UUID.init) ?? UUID()
    }

    private static func has(_ server: UUID, _ url: URL) -> Bool {
        Servers.shared.all.contains { $0.id == server && origin($0.url) == origin(url) }
    }

    private static func value(_ name: String, in link: URL) -> String? {
        URLComponents(url: link, resolvingAgainstBaseURL: false)?.queryItems?.first { $0.name == name }?.value
    }

    /// The address of a page inside a link, or nil when it is not one the app opens.
    static func address(in link: URL) -> URL? {
        guard link.scheme == SignIn.scheme, link.host() == "open",
            let text = URLComponents(url: link, resolvingAgainstBaseURL: false)?
                .queryItems?.first(where: { $0.name == "url" })?.value,
            let url = URL(string: text), let host = url.host(), !host.isEmpty, url.user() == nil,
            // The answers of the server are not pages, and a device is let in by the browser only.
            !["api", "app"].contains(url.path.split(separator: "/").first?.lowercased())
        else { return nil }
        var allowed = url.scheme == "https"
        #if DEBUG
        allowed = allowed || (url.scheme == "http" && host == "localhost")
        #endif
        return allowed ? url : nil
    }

    private static func origin(_ url: URL) -> String {
        let port = url.port.map { ":\($0)" } ?? ""
        return "\(url.scheme ?? "")://\((url.host() ?? "").lowercased())\(port)"
    }

    private static func path(of url: URL) -> String {
        let parts = URLComponents(url: url, resolvingAgainstBaseURL: false)
        let path = "/" + (parts?.percentEncodedPath ?? "").drop { $0 == "/" }
        return path + (parts?.percentEncodedQuery.map { "?\($0)" } ?? "")
            + (parts?.percentEncodedFragment.map { "#\($0)" } ?? "")
    }
}
