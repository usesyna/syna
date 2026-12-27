import AuthenticationServices
import CryptoKit
import UIKit

/// Lets the app in from the browser of the system, where the person signs in as always.
@MainActor
final class SignIn: NSObject, ASWebAuthenticationPresentationContextProviding {
    struct Cancelled: Error {}
    struct Person: Decodable {
        struct User: Decodable {
            let id: String
            let email: String
        }
        let user: User
    }

    static let scheme = "syna"
    private let window: UIWindow
    private var session: ASWebAuthenticationSession?

    init(window: UIWindow) {
        self.window = window
    }

    func presentationAnchor(for session: ASWebAuthenticationSession) -> ASPresentationAnchor { window }

    func run(server: URL) async throws {
        let verifier = Self.random(), state = Self.random()
        let challenge = Data(SHA256.hash(data: Data(verifier.utf8))).base64URL
        let ask = server.appending(path: "app/authorize").appending(queryItems: [
            URLQueryItem(name: "challenge", value: challenge),
            URLQueryItem(name: "state", value: state),
            URLQueryItem(name: "platform", value: Self.platform),
            URLQueryItem(name: "name", value: UIDevice.current.name),
        ])
        let answer = try await open(ask)
        let items = URLComponents(url: answer, resolvingAgainstBaseURL: false)?.queryItems ?? []
        let value = { (name: String) in items.first { $0.name == name }?.value }
        // Not the answer to this question: somebody else opened the address of the app.
        guard value("state") == state, let code = value("code") else { throw Cancelled() }
        let tokens = try JSONDecoder().decode(Tokens.self, from: await Http.call(
            server.appending(path: "api/v1/auth/app/token"), body: ["code": code, "verifier": verifier]))
        let me = try JSONDecoder().decode(Person.self, from: await Http.call(
            server.appending(path: "api/v1/auth/me"), token: tokens.access_token))
        try await Servers.shared.add(
            url: server, tokens: tokens, personId: me.user.id, person: me.user.email)
    }

    private func open(_ url: URL) async throws -> URL {
        try await withCheckedThrowingContinuation { continuation in
            let session = ASWebAuthenticationSession(url: url, callbackURLScheme: Self.scheme) {
                if let answer = $0 {
                    continuation.resume(returning: answer)
                } else if ($1 as? ASWebAuthenticationSessionError)?.code == .canceledLogin {
                    continuation.resume(throwing: Cancelled())
                } else {
                    continuation.resume(throwing: $1 ?? Cancelled())
                }
            }
            session.presentationContextProvider = self
            self.session = session
            session.start()
        }
    }

    private static func random() -> String {
        var bytes = [UInt8](repeating: 0, count: 32)
        precondition(SecRandomCopyBytes(kSecRandomDefault, bytes.count, &bytes) == errSecSuccess)
        return Data(bytes).base64URL
    }

    static var platform: String {
        if ProcessInfo.processInfo.isiOSAppOnMac { return "macos" }
        return UIDevice.current.userInterfaceIdiom == .pad ? "ipados" : "ios"
    }
}

private extension Data {
    var base64URL: String {
        base64EncodedString()
            .replacingOccurrences(of: "+", with: "-")
            .replacingOccurrences(of: "/", with: "_")
            .replacingOccurrences(of: "=", with: "")
    }
}
