import SwiftUI
import Capacitor

@main
struct CapacitorApp: App {
    @UIApplicationDelegateAdaptor(AppDelegate.self) var appDelegate

    @StateObject private var servers = Servers.shared

    var body: some Scene {
        WindowGroup {
            CapacitorView(server: servers.active)
                .id(servers.active?.id)
                .ignoresSafeArea()
                .task { await servers.removeOldStorage() }
                .onOpenURL { url in
                    SceneDelegateProxy.shared.handle(openURL: url)
                }
                .onContinueUserActivity(NSUserActivityTypeBrowsingWeb) { activity in
                    SceneDelegateProxy.shared.handle(userActivity: activity)
                }
        }
    }
}
