import UIKit

// SwiftUI owns the window, and a scene delegate that implements scene(_:openURLContexts:) would
// take URL delivery away from App.swift's .onOpenURL. This only tells the lock of the app when
// the scene leaves the front, before the system takes the picture for the list of the apps.
class SceneDelegate: UIResponder, UIWindowSceneDelegate {
    func sceneWillResignActive(_ scene: UIScene) { Lock.shared.resign(scene as? UIWindowScene) }
    func sceneDidEnterBackground(_ scene: UIScene) { Lock.shared.leave() }
    func sceneDidBecomeActive(_ scene: UIScene) { Lock.shared.enter(scene as? UIWindowScene) }
}
