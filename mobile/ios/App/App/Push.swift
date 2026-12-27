import CryptoKit
import UIKit
import UserNotifications

/// Notifications on this phone, for all its servers.
@MainActor
final class Push: NSObject, UNUserNotificationCenterDelegate {
    static let shared = Push()

    private struct Address: Decodable { let endpoint: String }
    private struct Instance: Decodable {
        let push_public_key: String?
        let push_relay_url: String?
    }
    private struct Registered: Decodable { let id: String }
    private struct Registration: Encodable {
        struct Keys: Encodable { let p256dh: String, auth: String }
        let endpoint: String
        let keys: Keys
        let label: String
        let replaces: String?
    }

    /// The one relay this app gives its name to. A server cannot choose another: it would learn
    /// which phone this is, and what it does with it is not known. Replaced in the tests.
    var relay = Bundle.main.object(forInfoDictionaryKey: "SynaPushRelay") as? String ?? ""
    /// An address is renewed after a week; nobody renews one of an app that is not opened.
    private static let renewal: TimeInterval = 7 * 24 * 3600

    /// The page on screen.
    weak var page: PushPlugin?
    /// Where the notification the person tapped leads, until the page of that server is there.
    private var opening: (server: String, path: String)?
    private var waiting: [CheckedContinuation<String, Error>] = []
    /// How many times notifications of a server were turned off: what was asked before is not kept.
    private var turns: [String: Int] = [:]
    private var renewing = false
    private var renewed: Date?

    // MARK: - On and off

    func turnOn(_ server: Server, relay: String, key: String) async throws -> PushDevice {
        guard relay == self.relay else { throw PushPlugin.Unsupported() }
        guard try await UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .badge, .sound])
        else { throw PushPlugin.Blocked() }
        // One at a time: the server and this phone must keep the same keys.
        while renewing { try await Task.sleep(for: .milliseconds(100)) }
        renewing = true
        defer { renewing = false }
        // Asked by the person: it counts also after they removed this device from another one.
        signedInAgain(server.id.uuidString)
        return try await register(server, key: key, token: appleToken())
    }

    /// Tells the server where this device is, with a new address when what the one it has was made
    /// for has changed. What was there before works until the server has the new one.
    func register(_ server: Server, key: String, token: String) async throws -> PushDevice {
        let id = server.id.uuidString
        let turn = turns[id, default: 0]
        let known = PushVault.device(id)
        var device: PushDevice
        if let known, known.relay == relay, known.serverKey == key, known.token == token,
            known.made > Date() - Self.renewal
        {
            device = known
        } else {
            device = PushDevice(
                server: id, relay: relay, serverKey: key, token: token,
                endpoint: try await address(key: key, token: token), keys: PushKeys())
        }
        let mine = try P256.KeyAgreement.PrivateKey(rawRepresentation: device.key).publicKey
        let registration = Registration(
            endpoint: device.endpoint,
            keys: .init(p256dh: mine.x963Representation.base64URL, auth: device.secret.base64URL),
            label: UIDevice.current.name, replaces: known?.id)
        let data = try await Http.call(
            server.url.appending(path: "api/v1/notifications/push/subscriptions"), body: registration,
            token: Servers.shared.session(of: server).token())
        device.id = try JSONDecoder().decode(Registered.self, from: data).id
        guard turns[id, default: 0] == turn else { throw CancellationError() }
        guard PushVault.write(device) else { throw URLError(.cannotWriteToFile) }
        return device
    }

    private func address(key: String, token: String) async throws -> String {
        guard let url = URL(string: relay) else { throw URLError(.badURL) }
        #if DEBUG
        let platform = "apns-sandbox"
        #else
        let platform = "apns"
        #endif
        let data = try await Http.call(
            url.appending(path: "v1/addresses"), body: ["platform": platform, "token": token, "server": key],
            within: 10)
        return try JSONDecoder().decode(Address.self, from: data).endpoint
    }

    /// Whenever the app is opened, a few times a day at most, and when Apple gives this device
    /// another name: every server with notifications on is told, not only the one on screen.
    func renew(now: Bool = false) async {
        if let renewed, !now, renewed > Date() - 12 * 3600 { return }
        guard !renewing, !PushVault.all().isEmpty else { return }
        renewing = true
        defer { renewing = false }
        let status = await UNUserNotificationCenter.current().notificationSettings().authorizationStatus
        guard status != .denied, status != .notDetermined, let token = try? await appleToken() else { return }
        // Without a network, or a server that does not answer: again the next time.
        if await renew(token: token) { renewed = Date() }
    }

    /// Whether every server was told.
    func renew(token: String) async -> Bool {
        var all = true
        for device in PushVault.all() {
            guard let server = Servers.shared.all.first(where: { $0.id.uuidString == device.server }) else {
                PushVault.delete(device.server)
                continue
            }
            do {
                let data = try await Http.call(server.url.appending(path: "api/v1/instance"))
                let instance = try JSONDecoder().decode(Instance.self, from: data)
                // Turned off there for now, or not for this app.
                guard let key = instance.push_public_key, instance.push_relay_url == relay else { continue }
                _ = try await register(server, key: key, token: token)
            } catch let refused as Refused where refused.code == "push.not_found" {
                // The person removed this device from another one.
                await forget(device.server)
            } catch {
                all = false
            }
        }
        return all
    }

    /// The person signed in to this server again: it has to be told of the device again.
    func signedInAgain(_ server: String) {
        turns[server, default: 0] += 1
        guard var device = PushVault.device(server) else { return }
        device.id = nil
        PushVault.write(device)
    }

    /// What arrives from now on cannot be opened, whether or not the server knows.
    func forget(_ server: String) async {
        turns[server, default: 0] += 1
        guard PushVault.device(server) != nil else { return }
        await unread(0, on: server)
        PushVault.delete(server)
        if PushVault.all().isEmpty { UIApplication.shared.unregisterForRemoteNotifications() }
    }

    func unread(_ count: Int, on server: String) async {
        guard PushVault.device(server) != nil else { return }
        PushVault.setUnread(count, on: server)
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
        // Nobody asked: Apple changed the name of this device.
        if all.isEmpty, case .success(let new) = token, PushVault.all().contains(where: { $0.token != new }) {
            Task { await renew(now: true) }
        }
        for one in all { one.resume(with: token) }
    }

    // MARK: - What arrives

    nonisolated func userNotificationCenter(
        _ center: UNUserNotificationCenter, willPresent notification: UNNotification,
        withCompletionHandler show: @escaping (UNNotificationPresentationOptions) -> Void
    ) {
        show([.banner, .list, .sound, .badge])
        Task { await Widgets.shared.refresh() }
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
