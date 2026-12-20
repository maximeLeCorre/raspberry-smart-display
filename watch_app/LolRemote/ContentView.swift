// Seul écran : à quoi sert l'app et où en est l'inscription aux notifications.
// État toujours ÉCRIT (pas seulement coloré).
import SwiftUI

struct ContentView: View {
    @ObservedObject private var status = PushStatus.shared

    var body: some View {
        VStack(spacing: 8) {
            Image(systemName: "bell.badge")
                .font(.system(size: 30)).foregroundStyle(Theme.accent)
            Text("Notifications du Pi")
                .font(.system(size: 15, weight: .semibold))
            Text("Pannes du serveur, ami Steam en jeu")
                .font(.system(size: 12)).foregroundStyle(Theme.muted)
                .multilineTextAlignment(.center)
            Text(status.text)
                .font(.system(size: 12, weight: .semibold))
                .multilineTextAlignment(.center)
        }
        .padding(.horizontal, 6)
    }
}
