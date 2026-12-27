import Capacitor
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
        CAPPluginMethod(name: "turnOff", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "unread", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "openSettings", returnType: CAPPluginReturnPromise),
    ]
    struct Blocked: Error {}
    /// The server uses a relay this app does not know.
    struct Unsupported: Error {}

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
    /// has it already. `relay`: the only one it can use.
    @objc func state(_ call: CAPPluginCall) {
        answer(call) { server in
            let status = await UNUserNotificationCenter.current().notificationSettings().authorizationStatus
            let permission = switch status {
            case .notDetermined: "prompt"
            case .denied: "denied"
            default: "granted"
            }
            let device = PushVault.device(server.id.uuidString)
            return [
                "supported": true, "permission": permission, "on": device != nil,
                "id": device?.id as Any? ?? NSNull(), "relay": Push.shared.relay,
            ]
        }
    }

    /// Asks the person, the first time, and registers this device with the server.
    @objc func turnOn(_ call: CAPPluginCall) {
        answer(call) { server in
            guard let relay = call.getString("relay"), let key = call.getString("key") else {
                throw URLError(.badURL)
            }
            _ = try await Push.shared.turnOn(server, relay: relay, key: key)
            return [:]
        }
    }

    @objc func turnOff(_ call: CAPPluginCall) {
        answer(call) { server in
            await Push.shared.forget(server.id.uuidString)
            return [:]
        }
    }

    /// What the person has not read, as the page sees it now.
    @objc func unread(_ call: CAPPluginCall) {
        answer(call) { server in
            await Push.shared.unread(call.getInt("count") ?? 0, on: server.id.uuidString)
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

    private func answer(_ call: CAPPluginCall, _ work: @escaping @MainActor (Server) async throws -> [String: Any]) {
        Task { @MainActor in
            guard let server else { return call.reject("No server", "failed") }
            do {
                call.resolve(try await work(server))
            } catch is Blocked {
                call.reject("Not allowed", "blocked")
            } catch is Unsupported {
                call.reject("Not a relay of this app", "unsupported")
            } catch {
                call.reject(error.localizedDescription, "failed")
            }
        }
    }
}
