import SwiftUI
import WatchKit

@main
struct LolRemoteApp: App {
    @WKApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate   // notifications push
    @Environment(\.scenePhase) private var scenePhase

    var body: some Scene {
        WindowGroup {
            ContentView()
        }
        .onChange(of: scenePhase) { _, phase in
            // Poignet relevé : jeton APNs renvoyé au Pi (il peut avoir changé).
            if phase == .active {
                WKApplication.shared().registerForRemoteNotifications()
            }
        }
    }
}
