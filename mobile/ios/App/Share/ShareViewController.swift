import SwiftUI
import UIKit

/// "Share to Syna" from another app. It leaves what it is given on this phone, encrypted, for
/// the app to send: it has no token and speaks to no server.
final class ShareViewController: UIViewController {
    override func viewDidLoad() {
        super.viewDidLoad()
        // Closed only by its buttons: they clean up, and wait for what is being saved.
        isModalInPresentation = true
        let share = Share(items: extensionContext?.inputItems as? [NSExtensionItem] ?? []) { [weak self] saved in
            if saved {
                self?.extensionContext?.completeRequest(returningItems: nil)
            } else {
                self?.extensionContext?.cancelRequest(withError: CocoaError(.userCancelled))
            }
        }
        let host = UIHostingController(rootView: ShareView(share: share))
        addChild(host)
        host.view.frame = view.bounds
        host.view.autoresizingMask = [.flexibleWidth, .flexibleHeight]
        view.addSubview(host.view)
        host.didMove(toParent: self)
        Task { await share.load() }
    }
}
