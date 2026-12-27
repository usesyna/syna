import Capacitor
import Network

/// What a page may ask of what is kept to be read without a network, for its server alone.
@objc(OfflinePlugin)
public final class OfflinePlugin: CAPPlugin, CAPBridgedPlugin {
    public let identifier = "OfflinePlugin"
    public let jsName = "Offline"
    public let pluginMethods: [CAPPluginMethod] = [
        CAPPluginMethod(name: "allow", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "save", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "read", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "forget", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "challenge", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "left", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "unconfirmed", returnType: CAPPluginReturnPromise),
    ]

    let server: Server?
    var store = Offline.shared
    private let network = NWPathMonitor()

    init(server: Server?) {
        self.server = server
        super.init()
    }

    override public func load() { network.start(queue: .global(qos: .utility)) }

    deinit { network.cancel() }

    /// Off, everything that was kept is erased.
    @objc func allow(_ call: CAPPluginCall) {
        let on = call.getBool("on") ?? false
        answer(call) { store, server in
            try store.allow(on, server)
            return [:]
        }
    }

    @objc func save(_ call: CAPPluginCall) {
        let address = call.getString("address") ?? "", body = call.getString("body") ?? ""
        answer(call) { store, server in
            try store.save(Data(body.utf8), type: "application/json", at: address, of: server)
            return [:]
        }
    }

    @objc func read(_ call: CAPPluginCall) {
        let address = call.getString("address") ?? ""
        answer(call) { store, server in
            let locked = await Lock.shared.locked
            let (entry, data) = try store.read(address, of: server, locked: locked)
            return ["body": String(decoding: data, as: UTF8.self), "at": entry.at.timeIntervalSince1970 * 1000]
        }
    }

    @objc func forget(_ call: CAPPluginCall) {
        let address = call.getString("address") ?? ""
        answer(call) { store, server in
            store.forget(address, of: server)
            return [:]
        }
    }

    @objc func challenge(_ call: CAPPluginCall) {
        answer(call) { store, server in
            try store.challenge(server)
            return [:]
        }
    }

    @objc func left(_ call: CAPPluginCall) {
        answer(call) { store, server in
            try store.left(server)
            return [:]
        }
    }

    /// Nothing on a connection that is paid for by what goes through it.
    @objc func unconfirmed(_ call: CAPPluginCall) {
        let path = network.currentPath
        let free = path.status == .satisfied && !path.isExpensive && !path.isConstrained
        answer(call) { store, server in
            guard free, let address = store.unconfirmed(of: server) else { return [:] }
            return ["address": address]
        }
    }

    private func answer(
        _ call: CAPPluginCall, _ work: @escaping @Sendable (Offline, UUID) async throws -> [String: Any]
    ) {
        guard let server else { return call.reject("No server", "nothing") }
        let store = store
        Task.detached {
            do {
                call.resolve(try await work(store, server.id))
            } catch let missing as Offline.Missing {
                call.reject("Not kept", "\(missing)")
            } catch {
                call.reject(error.localizedDescription, "failed")
            }
        }
    }
}
