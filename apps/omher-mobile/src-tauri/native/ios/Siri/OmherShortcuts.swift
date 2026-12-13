#if canImport(AppIntents)
import AppIntents
import Foundation

// These are navigation destinations. There is no server address, bot name, message or microphone command
// in the invocation. The foreground app consumes the destination once and discards requests older than a minute.
@available(iOS 16.0, *)
private enum OmherDestination: String {
    case bots
    case voice

    func request() {
        let defaults = UserDefaults.standard
        defaults.set(Date().timeIntervalSince1970, forKey: "omher.pendingShortcutAt")
        defaults.set(rawValue, forKey: "omher.pendingShortcut")
    }
}

@available(iOS 16.0, *)
struct ShowOmherBots: AppIntent {
    static let title: LocalizedStringResource = "Show bots"
    static let openAppWhenRun = true

    func perform() async throws -> some IntentResult {
        OmherDestination.bots.request()
        return .result()
    }
}

@available(iOS 16.0, *)
struct PrepareOmherVoice: AppIntent {
    static let title: LocalizedStringResource = "Choose a bot for voice chat"
    static let openAppWhenRun = true

    func perform() async throws -> some IntentResult {
        OmherDestination.voice.request()
        return .result()
    }
}

@available(iOS 16.0, *)
struct OmherShortcuts: AppShortcutsProvider {
    static var appShortcuts: [AppShortcut] {
        AppShortcut(
            intent: ShowOmherBots(),
            phrases: ["Show my bots in \(.applicationName)"],
            shortTitle: "Show bots",
            systemImageName: "bubble.left.and.bubble.right"
        )
        AppShortcut(
            intent: PrepareOmherVoice(),
            phrases: ["Open voice chat in \(.applicationName)"],
            shortTitle: "Voice chat",
            systemImageName: "waveform"
        )
    }
}
#endif
