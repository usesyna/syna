import Capacitor
import CryptoKit
import UIKit
import UserNotifications

/// The notifications of this device, for the page of one server: on, off, and what it left unread.
@objc(PushPlugin)
final class PushPlugin: CAPPlugin, CAPBridgedPlugin {
    let identifier = "PushPlugin"
    let jsName = "Push"
    let pluginMethods: [CAPPluginMethod] = [
        CAPPluginMethod(name: "state", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "turnOn", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "registered", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "turnOff", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "unread", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "openSettings", returnType: CAPPluginReturnPromise),
    ]
    struct Blocked: Error {}

    let server: Server?

    init(server: Server?) {
        self.server = server
        super.init()
    }

    override func load() {
        Task { @MainActor in
            Push.shared.page = self
            Push.shared.tell()
        }
    }

    /// `on`: this device has an address for the server. `id`: what the server calls it, if it
    /// has it already.
    @objc func state(_ call: CAPPluginCall) {
        answer(call) { server in
            let status = await UNUserNotificationCenter.current().notificationSettings().authorizationStatus
            let permission = switch status {
            case .notDetermined: "prompt"
            case .denied: "denied"
            default: "granted"
            }
            let device = PushVault.device(server)
            return [
                "supported": true, "permission": permission, "on": device != nil,
                "id": device?.id as Any? ?? NSNull(),
            ]
        }
    }

    /// Asks the person, the first time, and gives what the server must know to write here.
    @objc func turnOn(_ call: CAPPluginCall) {
        answer(call) { server in
            guard let relay = call.getString("relay"), let key = call.getString("key") else {
                throw URLError(.badURL)
            }
            let device = try await Push.shared.device(server: server, relay: relay, key: key)
            let mine = try P256.KeyAgreement.PrivateKey(rawRepresentation: device.key).publicKey
            return [
                "endpoint": device.endpoint,
                "keys": ["p256dh": mine.x963Representation.base64URL, "auth": device.secret.base64URL],
                "label": UIDevice.current.name,
                "id": device.id as Any? ?? NSNull(),
            ]
        }
    }

    @objc func registered(_ call: CAPPluginCall) {
        answer(call) { server in
            guard var device = PushVault.device(server) else { return [:] }
            device.id = call.getString("id")
            PushVault.write(device)
            return [:]
        }
    }

    @objc func turnOff(_ call: CAPPluginCall) {
        answer(call) { server in
            await Push.shared.forget(server)
            return [:]
        }
    }

    /// What the person has not read, as the page sees it now.
    @objc func unread(_ call: CAPPluginCall) {
        answer(call) { server in
            await Push.shared.unread(call.getInt("count") ?? 0, on: server)
            return [:]
        }
    }

    @objc func openSettings(_ call: CAPPluginCall) {
        answer(call) { _ in
            guard let url = URL(string: UIApplication.openNotificationSettingsURLString) else { return [:] }
            await UIApplication.shared.open(url)
            return [:]
        }
    }

    private func answer(_ call: CAPPluginCall, _ work: @escaping @MainActor (String) async throws -> [String: Any]) {
        Task { @MainActor in
            guard let server else { return call.reject("No server", "failed") }
            do {
                call.resolve(try await work(server.id.uuidString))
            } catch is Blocked {
                call.reject("Not allowed", "blocked")
            } catch {
                call.reject(error.localizedDescription, "failed")
            }
        }
    }
}
