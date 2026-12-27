import Capacitor
import SwiftUI
import WebKit

/// The web side of one server, or of none: another server is another view, with its storage.
struct CapacitorView: UIViewControllerRepresentable {
    let server: Server?

    func makeUIViewController(context: Context) -> CAPBridgeViewController {
        let controller = ServerViewController()
        controller.server = server
        return controller
    }

    func updateUIViewController(_ controller: CAPBridgeViewController, context: Context) {}
}

final class ServerViewController: CAPBridgeViewController {
    var server: Server?
    private var instance: InstanceConfiguration?

    override func webViewConfiguration(for instance: InstanceConfiguration) -> WKWebViewConfiguration {
        self.instance = instance
        let configuration = super.webViewConfiguration(for: instance)
        if let server { configuration.websiteDataStore = WKWebsiteDataStore(forIdentifier: server.id) }
        return configuration
    }

    /// Capacitor has set its own handler for the address of the app, and a configuration takes
    /// one only: this starts from a new one, with ours before it.
    override func webView(with frame: CGRect, configuration: WKWebViewConfiguration) -> WKWebView {
        guard let instance, let scheme = instance.localURL.scheme,
            let app = configuration.urlSchemeHandler(forURLScheme: scheme)
        else { return super.webView(with: frame, configuration: configuration) }
        let ours = webViewConfiguration(for: instance)
        ours.userContentController = configuration.userContentController
        ours.userContentController.addUserScript(WKUserScript(
            source: "window.synaApp = \(described)", injectionTime: .atDocumentStart, forMainFrameOnly: true))
        ours.setURLSchemeHandler(ServerFiles(app: app, server: server), forURLScheme: scheme)
        return super.webView(with: frame, configuration: ours)
    }

    /// What the page must know before it runs: that it is the app, and which server it is for.
    private var described: String {
        let server = server.map { ["id": $0.id.uuidString, "url": $0.url.absoluteString, "person": $0.person] }
        let data = try? JSONEncoder().encode(["server": server])
        return data.flatMap { String(data: $0, encoding: .utf8) } ?? "{ server: null }"
    }

    override func capacitorDidLoad() {
        bridge?.registerPluginInstance(ServersPlugin(server: server))
        bridge?.registerPluginInstance(PhonePlugin(server: server))
        bridge?.registerPluginInstance(OfflinePlugin(server: server))
        bridge?.registerPluginInstance(PushPlugin(server: server))
    }
}
