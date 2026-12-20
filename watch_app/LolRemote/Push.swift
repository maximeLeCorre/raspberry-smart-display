// Notifications push envoyées par le Pi (pi_display/push_apns.py) : pannes du
// serveur, ami Steam qui lance le même jeu. À chaque lancement, le jeton APNs de
// la montre est renvoyé au Pi (POST /push/register). Le lien montre ↔ League of
// Legends n'est plus ici : c'est le projet NexusLink.
import Foundation
import UserNotifications
import WatchKit

/// Wi-Fi seul (le relais de l'iPhone ne joint pas le Pi).
private let pushSession = wifiSession(.ephemeral, timeout: 10)

/// POST JSON vers le Pi ; renvoie le statut HTTP (0 = injoignable).
@discardableResult
func postToPi(_ path: String, _ body: [String: Any]) async -> Int {
    var req = apiRequest(path)
    req.httpMethod = "POST"
    req.setValue("application/json", forHTTPHeaderField: "Content-Type")
    req.httpBody = try? JSONSerialization.data(withJSONObject: body)
    req.timeoutInterval = 10
    guard let result = try? await pushSession.data(for: req) else { return 0 }
    return (result.1 as? HTTPURLResponse)?.statusCode ?? 0
}

/// État de l'inscription, affiché par ContentView (modifié sur le fil principal).
final class PushStatus: ObservableObject {
    static let shared = PushStatus()
    @Published var text = "Inscription auprès du Pi…"

    func set(_ text: String) {
        DispatchQueue.main.async { self.text = text }
    }
}

final class AppDelegate: NSObject, WKApplicationDelegate, UNUserNotificationCenterDelegate {
    func applicationDidFinishLaunching() {
        let center = UNUserNotificationCenter.current()
        center.delegate = self
        // Ami Steam : simple information, sans bouton.
        center.setNotificationCategories([
            UNNotificationCategory(identifier: "FRIEND_INFO", actions: [],
                                   intentIdentifiers: [], options: []),
        ])
        center.requestAuthorization(options: [.alert, .sound]) { granted, _ in
            guard granted else {
                PushStatus.shared.set("Notifications refusées (Réglages de la montre)")
                return
            }
            DispatchQueue.main.async { WKApplication.shared().registerForRemoteNotifications() }
        }
    }

    func didRegisterForRemoteNotifications(withDeviceToken deviceToken: Data) {
        let hex = deviceToken.map { String(format: "%02x", $0) }.joined()
        Task {
            let status = await postToPi("/push/register", ["token": hex])
            switch status {
            case 200: PushStatus.shared.set("Inscrite auprès du Pi")
            case 0: PushStatus.shared.set("Pi injoignable (Wi-Fi ?)")
            default: PushStatus.shared.set("Refusée par le Pi (\(status))")
            }
        }
    }

    func didFailToRegisterForRemoteNotificationsWithError(_ error: Error) {
        print("[push] enregistrement impossible : \(error)")
        PushStatus.shared.set("Inscription impossible")
    }

    /// App à l'écran : la notification s'affiche quand même.
    func userNotificationCenter(_ center: UNUserNotificationCenter,
                                willPresent notification: UNNotification) async -> UNNotificationPresentationOptions {
        [.banner, .sound]
    }
}
