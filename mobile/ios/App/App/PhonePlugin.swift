import Capacitor

/// What a page may ask of the phone: what was shared to its server, the lock of the app and the
/// link that opened it. Nothing of the other servers.
@objc(PhonePlugin)
public final class PhonePlugin: CAPPlugin, CAPBridgedPlugin {
    public let identifier = "PhonePlugin"
    public let jsName = "Phone"
    public let pluginMethods: [CAPPluginMethod] = [
        CAPPluginMethod(name: "waiting", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "keep", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "read", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "forget", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "lock", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "setLock", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "link", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "forgetLink", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "press", returnType: CAPPluginReturnPromise),
    ]

    let server: Server?
    var store = Waiting.shared
    /// The person asked for the camera from a widget, and the page has not opened it yet.
    private var mayPress = false

    init(server: Server?) {
        self.server = server
        super.init()
    }

    override public func load() {
        Task { @MainActor [weak self] in
            Links.shared.onChange = { [weak self] in self?.notifyListeners("link", data: [:]) }
        }
    }

    // MARK: - Shared to Syna

    /// `maxBytes`: the largest file the server takes, for the next things shared to it.
    @objc func waiting(_ call: CAPPluginCall) {
        answer(call) {
            // Closed out, nobody reads it: it waits for the same person to be let in again.
            guard let server = self.server, !DeviceSession.isShut(server.id) else { return ["items": []] }
            if let max = call.getInt("maxBytes") {
                self.store.set(places: self.store.places.map {
                    var place = $0
                    if place.id == server.id { place.maxBytes = max }
                    return place
                })
            }
            return ["items": self.store.items(of: server.id).map { item in
                var said: [String: Any] = [
                    "id": item.id.uuidString.lowercased(),
                    "at": item.at.ISO8601Format(),
                    "files": item.files.map { ["name": $0.name, "type": $0.type, "size": $0.size] },
                ]
                for (name, value) in [("url", item.url), ("title", item.title), ("text", item.text), ("note", item.note), ("more", item.more)] {
                    if let value { said[name] = value }
                }
                return said
            }]
        }
    }

    /// Something written here that could not be sent, or may not be. `files`: handed over with
    /// `Servers.write`. The same `id` twice is kept once.
    @objc func keep(_ call: CAPPluginCall) {
        answer(call) {
            let (server, id) = try self.item(call)
            guard let place = self.store.places.first(where: { $0.id == server }) else { throw Waiting.Gone() }
            guard !self.store.has(id, for: server) else { return [:] }
            // Written before, and kept again: it does not start its days again.
            let at = call.getDouble("at").map { min(.now, Date(timeIntervalSince1970: $0 / 1000)) } ?? .now
            let item = Waiting.Item(
                id: id, at: at, url: call.getString("url"), title: call.getString("title"),
                text: call.getString("text"), note: call.getString("note"), more: call.getString("more"))
            let folder = Servers.files(of: server).appending(path: UUID().uuidString)
            defer { try? FileManager.default.removeItem(at: folder) }
            var files: [URL] = [], types: [String] = []
            for (index, file) in (call.getArray("files") ?? []).enumerated() {
                guard let file = file as? [String: Any], let written = (file["file"] as? String).flatMap(UUID.init)
                else { throw Waiting.Unreadable() }
                let home = folder.appending(path: String(index))
                let name = (file["name"] as? String ?? "file").replacingOccurrences(of: "/", with: "-")
                try FileManager.default.createDirectory(at: home, withIntermediateDirectories: true)
                try FileManager.default.moveItem(
                    at: Servers.files(of: server).appending(path: written.uuidString), to: home.appending(path: name))
                files.append(home.appending(path: name))
                types.append(file["type"] as? String ?? "")
            }
            let store = self.store, all = files, kinds = types
            try await Task.detached { try store.add(item, files: all, types: kinds, for: place) }.value
            return [:]
        }
    }

    /// A file crosses in pieces: one large message could end the process of the page.
    @objc func read(_ call: CAPPluginCall) {
        answer(call) {
            let (server, id) = try self.item(call)
            let store = self.store, file = call.getInt("file") ?? 0, piece = call.getInt("piece") ?? 0
            let data = try await Task.detached { try store.read(id, of: server, file: file, piece: piece) }.value
            return ["data": data.base64EncodedString()]
        }
    }

    @objc func forget(_ call: CAPPluginCall) {
        answer(call) {
            let (server, id) = try self.item(call)
            try self.store.forget(id, of: server)
            return [:]
        }
    }

    private func item(_ call: CAPPluginCall) throws -> (server: UUID, id: UUID) {
        guard let server, !DeviceSession.isShut(server.id), let id = call.getString("id").flatMap(UUID.init) else { throw Waiting.Unreadable() }
        return (server.id, id)
    }

    // MARK: - The lock

    @objc func lock(_ call: CAPPluginCall) {
        answer(call) { self.lockNow }
    }

    /// `after`: seconds, or nothing to turn it off.
    @objc func setLock(_ call: CAPPluginCall) {
        answer(call) {
            try await Lock.shared.set(call.getInt("after"))
            return self.lockNow
        }
    }

    @MainActor
    private var lockNow: [String: Any] {
        ["after": Lock.shared.after as Any? ?? NSNull(), "kind": Lock.kind, "choices": Lock.choices]
    }

    // MARK: - Links

    @objc func link(_ call: CAPPluginCall) {
        answer(call) {
            switch Links.shared.take(for: self.server) {
            case .none: return [:]
            case .path(let path, let start):
                self.mayPress = start == .photo
                return ["path": path].merging(start.map { ["start": $0.rawValue] } ?? [:]) { first, _ in first }
            case .unknown(let origin): return ["unknown": origin]
            }
        }
    }

    @objc func forgetLink(_ call: CAPPluginCall) {
        answer(call) {
            Links.shared.forget()
            return [:]
        }
    }

    /// Opens the camera of the capture on the page, whose input is `id`: a page may only for a
    /// finger, and here the finger was on the widget. Once for each time, and nothing else.
    @objc func press(_ call: CAPPluginCall) {
        answer(call) {
            guard self.mayPress, !Lock.shared.locked, let id = call.getString("id") else { return [:] }
            self.mayPress = false
            _ = try? await self.bridge?.webView?.callAsyncJavaScript(
                Self.camera, arguments: ["id": id], contentWorld: .page)
            return [:]
        }
    }

    static let camera = """
        const input = document.getElementById(id)
        if (input?.matches('input[type=file][capture]:enabled')) input.click()
        """

    private func answer(_ call: CAPPluginCall, _ work: @escaping @MainActor () async throws -> [String: Any]) {
        Task { @MainActor in
            do {
                call.resolve(try await work())
            } catch is Lock.Cancelled {
                call.reject("Cancelled", "cancelled")
            } catch is Waiting.TooLarge {
                call.reject("Too large", "too_large")
            } catch is Waiting.TooMuch {
                call.reject("Too much", "too_large")
            } catch is Lock.NoCode {
                call.reject("No passcode on this phone", "no_code")
            } catch {
                call.reject(error.localizedDescription, "failed")
            }
        }
    }
}
