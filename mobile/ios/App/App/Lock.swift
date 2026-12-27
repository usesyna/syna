import LocalAuthentication
import SwiftUI
import UIKit
import UserNotifications

/// The lock of the app, off until the person turns it on: their face, their finger or the code
/// of the phone. While it is on, what is inside is covered as soon as the app is not in front,
/// also in the list of the apps, and the page of a server does not even start before the first
/// unlock.
@MainActor
final class Lock: ObservableObject {
    static let shared = Lock()

    struct NoCode: Error {}
    struct Cancelled: Error {}

    /// The choices, in seconds.
    static let choices = [0, 60, 300, 900, 3600]
    private static let account = "lock"

    /// How long after leaving the app it locks. Nil: never.
    @Published private(set) var after: Int?
    @Published private(set) var locked: Bool
    /// Whether the content may start: once unlocked it stays, under the cover.
    @Published private(set) var opened: Bool

    /// Asks the person. Replaced in the tests.
    var ask: @MainActor (_ reason: String) async throws -> Void = Lock.askTheSystem
    /// Counts also while the phone sleeps, and nobody can set it back.
    var now: @MainActor () -> ContinuousClock.Instant = { .now }

    private var leftAt: ContinuousClock.Instant?
    private var asking = false
    /// Asked by itself once for each time the person comes back: refused, it waits for the button.
    private var offered = false
    private var cover: UIWindow?

    init() {
        // Reads what the app kept only once it is known not to be of an installation before.
        _ = Servers.shared
        let after = Self.saved
        self.after = after
        locked = after != nil
        opened = after == nil
        // Also for who locked the app before it had notifications.
        PushVault.setQuiet(after != nil)
        Widgets.shared.setQuiet(after != nil)
    }

    /// What cannot be read, as before the phone was ever unlocked, counts as locked.
    private static var saved: Int? {
        Keychain.read(account).flatMap(Int.init) ?? (Keychain.lacks(account) ? nil : 0)
    }

    // MARK: - Leaving and coming back

    /// The app is no longer in front: the list of the apps, a call, a system question.
    func resign(_ scene: UIWindowScene?) {
        guard after != nil else { return }
        show(in: scene)
    }

    /// Also while the person is being asked: they may go away without an answer.
    func leave() {
        guard after != nil else { return }
        offered = false
        if !locked { leftAt = now() }
    }

    func enter(_ scene: UIWindowScene?) {
        guard let after else { return }
        if let leftAt, now() - leftAt >= .seconds(after) { locked = true }
        leftAt = nil
        guard locked else { return hide() }
        show(in: scene)
        seal(true)
        guard !offered, !asking else { return }
        offered = true
        Task { await unlock() }
    }

    func unlock() async {
        guard locked, !asking else { return }
        asking = true
        defer { asking = false }
        guard (try? await ask(Self.text("reason.open"))) != nil else { return }
        open()
        Links.shared.bringServer()
        Links.shared.onChange?()
    }

    /// It is them: whatever was noted while they were asked no longer counts.
    private func open() {
        locked = false
        opened = true
        leftAt = nil
        seal(false)
        hide()
    }

    /// Turning it on, off or changing when: the person of the phone, each time.
    func set(_ after: Int?) async throws {
        guard !locked, after.map(Self.choices.contains) ?? true else { throw Cancelled() }
        asking = true
        defer { asking = false }
        try await ask(Self.text("reason.change"))
        open()
        if let after { try Keychain.write(String(after), Self.account) } else { Keychain.delete(Self.account) }
        self.after = after
        PushVault.setQuiet(after != nil)
        Widgets.shared.setQuiet(after != nil)
        if after == nil { Task { await Widgets.shared.refresh() } }
        // From now on they say nothing of what is inside: neither do those already shown.
        if after != nil { UNUserNotificationCenter.current().removeAllDeliveredNotifications() }
    }

    // MARK: - The system

    /// What the phone knows its person by.
    static var kind: String {
        let context = LAContext()
        guard context.canEvaluatePolicy(.deviceOwnerAuthentication, error: nil) else { return "none" }
        // Known only after asking whether the face or the finger can be used now.
        guard context.canEvaluatePolicy(.deviceOwnerAuthenticationWithBiometrics, error: nil) else { return "code" }
        switch context.biometryType {
        case .faceID: return "face"
        case .touchID: return "touch"
        case .opticID: return "optic"
        default: return "code"
        }
    }

    private static func askTheSystem(_ reason: String) async throws {
        let context = LAContext()
        guard context.canEvaluatePolicy(.deviceOwnerAuthentication, error: nil) else { throw NoCode() }
        do {
            guard try await context.evaluatePolicy(.deviceOwnerAuthentication, localizedReason: reason) else {
                throw Cancelled()
            }
        } catch {
            throw Cancelled()
        }
    }

    static func text(_ key: String) -> String {
        NSLocalizedString(key, tableName: "Lock", comment: "")
    }

    // MARK: - The cover

    var covered: Bool { cover != nil }

    private func show(in scene: UIWindowScene?) {
        guard cover == nil, let scene else { return }
        let window = UIWindow(windowScene: scene)
        // Above everything the app shows, also what it presents over itself.
        window.windowLevel = .alert + 1
        window.rootViewController = UIHostingController(rootView: Cover(lock: self))
        window.isHidden = false
        cover = window
    }

    private func hide() {
        cover?.isHidden = true
        cover = nil
    }

    /// Locked, what is inside takes no keys and is read out to nobody.
    private func seal(_ sealed: Bool) {
        guard let cover, let scene = cover.windowScene else { return }
        for window in scene.windows where window !== cover {
            if sealed { window.endEditing(true) }
            window.isHidden = sealed
        }
        if sealed { cover.makeKey() } else { scene.windows.first { $0 !== cover }?.makeKey() }
    }
}

/// What is seen instead of the app. No name, no number: it would say something.
struct Cover: View {
    @ObservedObject var lock: Lock

    var body: some View {
        let kind = Lock.kind
        VStack(spacing: 18) {
            Image("Mark").resizable().frame(width: 72, height: 72).accessibilityHidden(true)
            if lock.locked {
                Text(Lock.text("locked")).font(.title3.weight(.semibold))
                if kind == "none" {
                    Text(Lock.text("noCode"))
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                        .multilineTextAlignment(.center)
                        .frame(maxWidth: 280)
                }
            }
        }
        // Above the middle, where the system asks for the face.
        .padding(.top, 120)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
        .overlay(alignment: .bottom) {
            if lock.locked, kind != "none" {
                Button { Task { await lock.unlock() } } label: {
                    Text(Lock.text("open.\(kind)")).fontWeight(.semibold).frame(maxWidth: 320, minHeight: 34)
                }
                .buttonStyle(.borderedProminent)
                .tint(Color("Button"))
                .foregroundStyle(.white)
                .padding(.horizontal, 24)
                .padding(.bottom, 28)
            }
        }
        .foregroundStyle(Color("Ink"))
        .background(Color("Page"))
    }
}
