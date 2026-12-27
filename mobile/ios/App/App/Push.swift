import UIKit
import UserNotifications

/// Notifications on this phone, for all its servers.
@MainActor
final class Push: NSObject, UNUserNotificationCenterDelegate {
    static let shared = Push()

    private struct Address: Decodable { let endpoint: String }

    /// The page on screen.
    weak var page: PushPlugin?
    /// Where the notification the person tapped leads, until the page of that server is there.
    private var opening: (server: String, path: String)?
    private var waiting: [CheckedContinuation<String, Error>] = []

    // MARK: - On and off

    /// The device for this server, with a new address when what it was made for has changed.
    func device(server: String, relay: String, key: String) async throws -> PushDevice {
        let center = UNUserNotificationCenter.current()
        guard try await center.requestAuthorization(options: [.alert, .badge, .sound]) else {
            throw PushPlugin.Blocked()
        }
        return try await device(server: server, relay: relay, key: key, token: appleToken())
    }

    func device(server: String, relay: String, key: String, token: String) async throws -> PushDevice {
        if let known = PushVault.device(server), known.relay == relay, known.serverKey == key,
            known.token == token
        { return known }
        guard let url = URL(string: relay), Self.allowed(url) else { throw URLError(.badURL) }
        #if DEBUG
        let platform = "apns-sandbox"
        #else
        let platform = "apns"
        #endif
        let data = try await Http.call(
            url.appending(path: "v1/addresses"), body: ["platform": platform, "token": token, "server": key])
        let device = PushDevice(
            server: server, relay: relay, serverKey: key, token: token,
            endpoint: try JSONDecoder().decode(Address.self, from: data).endpoint, keys: PushKeys())
        guard PushVault.write(device) else { throw URLError(.cannotWriteToFile) }
        return device
    }

    private static func allowed(_ url: URL) -> Bool {
        #if DEBUG
        if url.scheme == "http", url.host() == "localhost" { return true }
        #endif
        return url.scheme == "https"
    }

    /// The person signed in to this server again: it has to be told of the device again.
    func signedInAgain(_ server: String) {
        guard var device = PushVault.device(server) else { return }
        device.id = nil
        PushVault.write(device)
    }

    /// What arrives from now on cannot be opened, whether or not the server knows.
    func forget(_ server: String) async {
        guard PushVault.device(server) != nil else { return }
        await unread(0, on: server)
        PushVault.delete(server)
        if PushVault.all().isEmpty { UIApplication.shared.unregisterForRemoteNotifications() }
    }

    func unread(_ count: Int, on server: String) async {
        guard var device = PushVault.device(server) else { return }
        if device.unread != count {
            device.unread = count
            PushVault.write(device)
        }
        let center = UNUserNotificationCenter.current()
        try? await center.setBadgeCount(PushVault.unread)
        // All read elsewhere: what is still on the lock screen is old.
        guard count == 0 else { return }
        let old = await center.deliveredNotifications().filter {
            $0.request.content.userInfo["server"] as? String == server
        }
        center.removeDeliveredNotifications(withIdentifiers: old.map(\.request.identifier))
    }

    // MARK: - The name Apple knows this device by

    private func appleToken() async throws -> String {
        // Without a network the answer may never come.
        let late = Task {
            try await Task.sleep(for: .seconds(20))
            answered(.failure(URLError(.timedOut)))
        }
        defer { late.cancel() }
        return try await withCheckedThrowingContinuation {
            waiting.append($0)
            UIApplication.shared.registerForRemoteNotifications()
        }
    }

    func answered(_ token: Result<String, Error>) {
        let all = waiting
        waiting = []
        for one in all { one.resume(with: token) }
    }

    // MARK: - What arrives

    nonisolated func userNotificationCenter(
        _ center: UNUserNotificationCenter, willPresent notification: UNNotification,
        withCompletionHandler show: @escaping (UNNotificationPresentationOptions) -> Void
    ) {
        show([.banner, .list, .sound, .badge])
    }

    /// Not the async form: it answers away from the main thread, and there UIKit stops the app.
    nonisolated func userNotificationCenter(
        _ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
        withCompletionHandler done: @escaping @MainActor @Sendable () -> Void
    ) {
        let info = response.notification.request.content.userInfo
        let server = info["server"] as? String, path = info["path"] as? String
        Task { @MainActor in
            if let server, let path { open(path, on: server) }
            done()
        }
    }

    /// Opens a place of a server, which becomes the one in use.
    func open(_ path: String, on server: String) {
        guard let known = Servers.shared.all.first(where: { $0.id.uuidString == server }) else { return }
        opening = (server, path)
        if Servers.shared.active != known { Servers.shared.activate(known.id) }
        tell()
    }

    /// Kept by the page until it is ready to go there.
    func tell() {
        guard let page, let opening, page.server?.id.uuidString == opening.server else { return }
        self.opening = nil
        page.notifyListeners("open", data: ["path": opening.path], retainUntilConsumed: true)
    }
}
