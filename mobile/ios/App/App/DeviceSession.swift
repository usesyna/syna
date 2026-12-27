import Foundation
import UIKit

struct Tokens: Decodable {
    let access_token: String
    let refresh_token: String
    let expires_in: Double
}

/// An answer of the server that is not the one asked for, with the code of the API.
struct Refused: Error {
    let status: Int
    let code: String?
}

/// Calls to the API made by the native side. No cookies, nothing kept on disk and no redirect:
/// what they carry is for the address the person chose.
enum Http {
    static let session: URLSession = {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.httpCookieStorage = nil
        configuration.httpShouldSetCookies = false
        configuration.urlCache = nil
        configuration.timeoutIntervalForRequest = 30
        return URLSession(configuration: configuration)
    }()

    private struct Failure: Decodable { let code: String? }

    private final class NoRedirect: NSObject, URLSessionTaskDelegate {
        func urlSession(
            _ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
            newRequest request: URLRequest
        ) async -> URLRequest? { nil }
    }

    static func call(
        _ url: URL, body: (any Encodable)? = nil, token: String? = nil, within seconds: Double = 30
    ) async throws -> Data {
        var request = URLRequest(url: url, timeoutInterval: seconds)
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        if let token { request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization") }
        if let body {
            request.httpMethod = "POST"
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.httpBody = try JSONEncoder().encode(body)
        }
        let (data, response) = try await session.data(for: request, delegate: NoRedirect())
        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        guard (200..<300).contains(status) else {
            throw Refused(status: status, code: (try? JSONDecoder().decode(Failure.self, from: data))?.code)
        }
        return data
    }
}

/// Time to finish after the person leaves the app. Given back also when there is no more: the
/// system would end the app.
@MainActor
final class Background {
    private var id = UIBackgroundTaskIdentifier.invalid

    init() { id = UIApplication.shared.beginBackgroundTask { MainActor.assumeIsolated { self.end() } } }

    func end() {
        UIApplication.shared.endBackgroundTask(id)
        id = .invalid
    }
}

/// The tokens of this device on one server: the short one in memory, the long one in the
/// keychain. Only one refresh runs at a time: a token used twice would sign the device out.
actor DeviceSession {
    /// The device is signed out there: the person must let the app in again.
    struct SignedOut: Error {}

    /// The person signed in too long ago. Kept to be said again, until they do.
    private static let expired = "app.sign_in_expired"

    private let server: URL
    private let account: String
    private var access: (token: String, until: Date)?
    private var refreshing: Task<String, Error>?

    init(server: URL, account: String) {
        self.server = server
        self.account = account
    }

    /// A token that is good for a while. `refused`: one the server did not accept any more.
    func token(refused: String? = nil) async throws -> String {
        if let access, access.token != refused, access.until > Date() { return access.token }
        if let refreshing { return try await refreshing.value }
        let task = Task {
            defer { refreshing = nil }
            return try await refresh()
        }
        refreshing = task
        return try await task.value
    }

    func replace(with tokens: Tokens) throws {
        // Saved first: once used, the one before is no longer good.
        try Keychain.write(tokens.refresh_token, account)
        UserDefaults.standard.removeObject(forKey: Self.shut(account))
        access = (tokens.access_token, Date().addingTimeInterval(tokens.expires_in - 30))
    }

    func signOut() async {
        // A refresh under way would save a new token after this.
        while let refreshing { _ = try? await refreshing.value }
        let refresh = Keychain.read(account)
        Keychain.delete(account)
        access = nil
        await ended()
        guard let refresh else { return }
        _ = try? await Http.call(
            server.appending(path: "api/v1/auth/app/sign-out"), body: ["refresh_token": refresh])
    }

    private func refresh() async throws -> String {
        guard let old = Keychain.read(account) else { throw SignedOut() }
        // The answer must not be lost because the person left the app in the meantime.
        let background = await Background()
        defer { Task { await background.end() } }
        do {
            let data = try await Http.call(
                server.appending(path: "api/v1/auth/app/refresh"), body: ["refresh_token": old])
            let tokens = try JSONDecoder().decode(Tokens.self, from: data)
            try replace(with: tokens)
            if let server = UUID(uuidString: account) { Offline.shared.reached(server) }
            return tokens.access_token
        } catch let refused as Refused where refused.code == "app.disabled" {
            await ended()
            throw refused
        } catch let refused as Refused where refused.status == 401 {
            guard refused.code != Self.expired else {
                await ended()
                throw refused
            }
            Keychain.delete(account)
            access = nil
            await ended()
            throw SignedOut()
        }
    }

    /// The widgets no longer show what was read with it, and nothing of it is left to read. What
    /// was not sent stays, and opens again when the same person is let in.
    private func ended() async {
        UserDefaults.standard.set(true, forKey: Self.shut(account))
        guard let server = UUID(uuidString: account) else { return }
        Offline.shared.eraseAll(of: server)
        await Widgets.shared.clear(server)
    }

    /// Whether the server closed this device out: signed out, too long ago, or no app allowed.
    static func isShut(_ server: UUID) -> Bool { UserDefaults.standard.bool(forKey: shut(server.uuidString)) }

    private static func shut(_ account: String) -> String { "shut.\(account)" }
}
