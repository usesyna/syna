import SwiftUI
import Capacitor

@main
struct CapacitorApp: App {
    @UIApplicationDelegateAdaptor(AppDelegate.self) var appDelegate

    @StateObject private var servers = Servers.shared
    @StateObject private var lock = Lock.shared

    var body: some Scene {
        WindowGroup {
            Group {
                // Behind the lock no page has started, and nothing has been read.
                if lock.opened {
                    CapacitorView(server: servers.active)
                        .id(servers.active?.id)
                        .ignoresSafeArea()
                        // Here and not outside: WebKit ends the app when asked before its first view.
                        .task { await servers.removeOldStorage() }
                } else {
                    Color("Page").ignoresSafeArea()
                }
            }
            .onOpenURL { url in
                if url.scheme == SignIn.scheme { return Links.shared.receive(url) }
                SceneDelegateProxy.shared.handle(openURL: url)
            }
            .onContinueUserActivity(NSUserActivityTypeBrowsingWeb) { activity in
                SceneDelegateProxy.shared.handle(userActivity: activity)
            }
        }
    }
}
