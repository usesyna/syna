import Capacitor
import QuickLook
import UIKit
import WebKit

/// What the web side of one server, or of none, may ask of the native one. The refresh token is
/// not among it, nor anything of the other servers: only the list, which is of none, sees them.
@objc(ServersPlugin)
public final class ServersPlugin: CAPPlugin, CAPBridgedPlugin, QLPreviewControllerDataSource, QLPreviewControllerDelegate {
    public let identifier = "ServersPlugin"
    public let jsName = "Servers"
    public let pluginMethods: [CAPPluginMethod] = [
        CAPPluginMethod(name: "list", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "look", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "signIn", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "activate", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "remove", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "token", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "write", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "discard", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "open", returnType: CAPPluginReturnPromise),
    ]
    /// What a page asks while its view is going away, or of a server that is not its own.
    struct NotItsOwn: Error {}

    let server: Server?
    private var signingIn: SignIn?
    private var shown: URL?

    init(server: Server?) {
        self.server = server
        super.init()
    }

    /// Whether this page may choose what is on screen: only the one that is there.
    @MainActor
    private func inUse() throws {
        guard Servers.shared.active?.id == server?.id else { throw NotItsOwn() }
    }

    @objc func list(_ call: CAPPluginCall) {
        answer(call) {
            [
                "servers": Servers.shared.all.filter { self.server == nil || $0.id == self.server?.id }.map {
                    ["id": $0.id.uuidString, "url": $0.url.absoluteString, "person": $0.person]
                },
                "active": Servers.shared.active?.id.uuidString as Any? ?? NSNull(),
            ]
        }
    }

    /// What `/instance` of an address says. Asked from here: a server older than the app does
    /// not answer its pages, which could not tell it from one that is not there.
    @objc func look(_ call: CAPPluginCall) {
        answer(call) {
            let server = try Self.server(call)
            let data = try await Http.call(server.appending(path: "api/v1/instance"))
            guard let instance = try JSONSerialization.jsonObject(with: data) as? [String: Any],
                instance["edition"] != nil
            else { throw URLError(.cannotParseResponse) }
            return ["url": server.absoluteString, "contract": instance["app_contract"] ?? "missing"]
        }
    }

    @objc func signIn(_ call: CAPPluginCall) {
        answer(call) {
            let address = try Self.server(call)
            try self.inUse()
            guard self.server == nil || address == self.server?.url else { throw NotItsOwn() }
            guard let window = self.bridge?.viewController?.view.window else { throw SignIn.Cancelled() }
            let signIn = SignIn(window: window)
            self.signingIn = signIn
            defer { self.signingIn = nil }
            try await signIn.run(server: address)
            return [:]
        }
    }

    /// Without an id, back to the list of servers: another one is chosen there.
    @objc func activate(_ call: CAPPluginCall) {
        answer(call) {
            try self.inUse()
            guard self.server == nil || call.getString("id") == nil else { throw NotItsOwn() }
            Servers.shared.activate(call.getString("id").flatMap(UUID.init))
            return [:]
        }
    }

    @objc func remove(_ call: CAPPluginCall) {
        answer(call) {
            guard let id = call.getString("id").flatMap(UUID.init), self.server == nil || self.server?.id == id
            else { throw NotItsOwn() }
            await Servers.shared.remove(id)
            return [:]
        }
    }

    /// The short token of its server, for the requests of the web side.
    @objc func token(_ call: CAPPluginCall) {
        answer(call) {
            guard let server = self.server else { throw DeviceSession.SignedOut() }
            let session = Servers.shared.session(of: server)
            return ["token": try await session.token(refused: call.getString("refused"))]
        }
    }

    /// A file the page made arrives in pieces: one large message could end its process.
    @objc func write(_ call: CAPPluginCall) {
        answer(call) {
            let text = call.getString("data") ?? ""
            let first = call.getString("file") == nil
            let id = try call.getString("file").map(Self.uuid) ?? UUID()
            let file = self.written(id)
            try await Task.detached { try Self.append(text, to: file, first: first) }.value
            return ["file": id.uuidString]
        }
    }

    /// Half a file is of no use: it does not stay when the rest cannot be written.
    nonisolated static func append(_ text: String, to file: URL, first: Bool) throws {
        do {
            guard let data = Data(base64Encoded: text) else { throw URLError(.badURL) }
            if first {
                try FileManager.default.createDirectory(
                    at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
                try Data().write(to: file)
            }
            let handle = try FileHandle(forWritingTo: file)
            defer { try? handle.close() }
            try handle.seekToEnd()
            try handle.write(contentsOf: data)
        } catch {
            try? FileManager.default.removeItem(at: file)
            throw error
        }
    }

    /// Deletes a file the page wrote that nobody took: it is not encrypted.
    @objc func discard(_ call: CAPPluginCall) {
        answer(call) {
            try? FileManager.default.removeItem(at: self.written(try Self.uuid(call.getString("file") ?? "")))
            return [:]
        }
    }

    /// Shows a file the page wrote, from where the person can save it or send it on.
    @objc func open(_ call: CAPPluginCall) {
        answer(call) {
            let file = self.written(try Self.uuid(call.getString("file") ?? ""))
            try self.present(file, name: call.getString("name") ?? "file")
            return [:]
        }
    }

    private static func uuid(_ text: String) throws -> UUID {
        guard let id = UUID(uuidString: text) else { throw URLError(.badURL) }
        return id
    }

    private func written(_ id: UUID) -> URL {
        Servers.files(of: server?.id).appending(path: id.uuidString)
    }

    /// https only, but for a server on this very Mac while the app is being written.
    private static func server(_ call: CAPPluginCall) throws -> URL {
        guard var parts = URLComponents(string: call.getString("url") ?? ""), let host = parts.host,
            !host.isEmpty, parts.user == nil, parts.password == nil
        else { throw URLError(.badURL) }
        parts.path = ""
        parts.query = nil
        parts.fragment = nil
        var allowed = parts.scheme == "https"
        #if DEBUG
        allowed = allowed || (parts.scheme == "http" && host == "localhost")
        #endif
        guard allowed, let url = parts.url else { throw URLError(.badURL) }
        return url
    }

    private func answer(_ call: CAPPluginCall, _ work: @escaping @MainActor () async throws -> [String: Any]) {
        Task { @MainActor in
            do {
                call.resolve(try await work())
            } catch is DeviceSession.SignedOut {
                call.reject("Signed out", "signed_out")
            } catch is SignIn.Cancelled {
                call.reject("Cancelled", "cancelled")
            } catch is NotItsOwn {
                call.reject("Not of this page", "not_its_own")
            } catch let refused as Refused {
                call.reject("Refused with \(refused.status)", refused.code ?? (ServerFiles.isAway(refused) ? "restarting" : "refused"))
            } catch let error as URLError where [.badURL, .cannotParseResponse].contains(error.code) {
                call.reject("Not a Syna server", "not_syna")
            } catch {
                call.reject(error.localizedDescription, "unreachable")
            }
        }
    }

    // MARK: - Files

    /// A link to a file of the server opens here: going there would leave the app, and show
    /// what somebody uploaded in its place.
    override public func shouldOverrideLoad(_ action: WKNavigationAction) -> NSNumber? {
        guard action.targetFrame?.isMainFrame != false, let url = action.request.url,
            let local = bridge?.config.localURL
        else { return nil }
        let ofApp = url.scheme == local.scheme && url.host() == local.host()
        guard ofApp || Self.origin(url) == server.map({ Self.origin($0.url) }) else { return nil }
        if ServerFiles.isOfServer(url) {
            Task { @MainActor in await self.show(url) }
            return true
        }
        // A link with the whole address of the server in use stays in the app.
        if !ofApp, let page = try? ServerFiles.address(url, on: local) {
            action.sourceFrame.webView?.load(URLRequest(url: page))
            return true
        }
        return nil
    }

    private static func origin(_ url: URL) -> String {
        "\(url.scheme ?? "")://\(url.host() ?? ""):\(url.port ?? 0)"
    }

    @MainActor
    private func show(_ url: URL) async {
        guard let server, let address = try? ServerFiles.address(url, on: server.url),
            let token = try? await Servers.shared.session(of: server).token()
        else {
            notifyListeners("fileFailed", data: [:])
            return
        }
        var request = URLRequest(url: address)
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        guard let (file, response) = try? await Http.session.download(for: request, delegate: OwnToken()),
            (response as? HTTPURLResponse)?.statusCode == 200
        else {
            notifyListeners("fileFailed", data: [:])
            return
        }
        try? present(file, name: response.suggestedFilename ?? "file")
    }

    @MainActor
    private func present(_ file: URL, name: String) throws {
        // In a folder of its own, so that it keeps its name.
        let folder = Servers.files(of: server?.id).appending(path: UUID().uuidString)
        let place = folder.appending(path: name.replacingOccurrences(of: "/", with: "-"))
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        try FileManager.default.moveItem(at: file, to: place)
        shown = place
        let preview = QLPreviewController()
        preview.dataSource = self
        preview.delegate = self
        bridge?.viewController?.present(preview, animated: true)
    }

    /// Nothing of the server stays on the device once it is closed.
    public func previewControllerDidDismiss(_ controller: QLPreviewController) {
        if let shown { try? FileManager.default.removeItem(at: shown.deletingLastPathComponent()) }
        shown = nil
    }

    public func numberOfPreviewItems(in controller: QLPreviewController) -> Int { shown == nil ? 0 : 1 }

    public func previewController(_ controller: QLPreviewController, previewItemAt index: Int) -> QLPreviewItem {
        shown! as NSURL
    }
}
