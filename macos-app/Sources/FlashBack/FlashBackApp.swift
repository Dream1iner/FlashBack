import AppKit
import SwiftUI

/// Dark theme by default, whatever the system setting is; the toolbar button
/// switches to light and the choice is remembered (Theme.swift).
final class AppDelegate: NSObject, NSApplicationDelegate {
    func applicationWillFinishLaunching(_ notification: Notification) {
        AppleSyncAgents.recoverIfNeeded()   // a crash mid-job left them off
        ThemeSwitcher.applySaved()
        NSApp.setActivationPolicy(.regular)
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.activate(ignoringOtherApps: true)
    }

    func applicationWillTerminate(_ notification: Notification) {
        AppleSyncAgents.recoverIfNeeded("quit")
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        true
    }
}

@main
struct FlashBackApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate
    @StateObject private var store = DiskStore()
    @StateObject private var themes = ThemeSwitcher()

    var body: some Scene {
        WindowGroup("FlashBack") {
            ContentView()
                .environmentObject(store)
                .environmentObject(themes)
                .frame(minWidth: 880, minHeight: 680)
        }
        .defaultSize(width: 880, height: 680)
        .commands {
            CommandGroup(replacing: .newItem) {}
        }
    }
}
