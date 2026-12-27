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

    enum Answer: Equatable {
        case none
        case path(String)
        case unknown(String)
    }

    func receive(_ link: URL) {
        guard let url = Self.address(in: link) else { return }
        waiting = url
        bringServer()
        onChange?()
    }

    /// Puts on screen the server of the link, if it is another one. Not while the app is
    /// locked: nothing of what is inside moves until it is opened.
    func bringServer() {
        guard let waiting, !Lock.shared.locked else { return }
        let servers = Servers.shared
        if let active = servers.active, Self.origin(active.url) == Self.origin(waiting) { return }
        if let known = servers.all.first(where: { Self.origin($0.url) == Self.origin(waiting) }) {
            servers.activate(known.id)
        }
    }

    /// What the page of a server, or of none, has to open.
    func take(for server: Server?) -> Answer {
        guard let waiting, !Lock.shared.locked else { return .none }
        if let server, Self.origin(server.url) == Self.origin(waiting) {
            self.waiting = nil
            return .path(Self.path(of: waiting))
        }
        let known = Servers.shared.all.contains { Self.origin($0.url) == Self.origin(waiting) }
        return known ? .none : .unknown(Self.origin(waiting))
    }

    func forget() { waiting = nil }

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
