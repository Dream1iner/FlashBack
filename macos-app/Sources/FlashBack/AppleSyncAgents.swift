import Foundation

/// Finder's and Music's iPod services (AMPDevicesAgent syncs, AMPDevice-
/// DiscoveryAgent finds devices). They grab an attached iPod as an iPod, not
/// a disk, and can read or write its database while we do.
///
/// System Integrity Protection doesn't let an app unload them (launchctl
/// bootout fails with error 150), and launchd would restart a killed one on
/// demand. So while a flash or sync runs they are frozen (SIGSTOP): the
/// process stays, holds its place, and does nothing. Afterwards it gets
/// SIGCONT and carries on as if nothing happened. Nothing persistent changes.
///
/// A flag is kept while they are frozen; if the app dies mid-job, the next
/// launch (or quit) thaws them.
enum AppleSyncAgents {
    static let processes = ["AMPDevicesAgent", "AMPDeviceDiscoveryAgent"]
    static let labels = ["com.apple.AMPDevicesAgent", "com.apple.AMPDeviceDiscoveryAgent"]
    private static let flag = "AppleSyncAgentsPaused"

    static func pause(_ say: (String) -> Void) {
        UserDefaults.standard.set(true, forKey: flag)
        var frozen: [String] = []
        for name in processes {
            // pkill: 0 = signalled, 1 = not running (nothing to freeze)
            let (code, out) = run("/usr/bin/pkill", ["-STOP", "-x", name])
            if code == 0 { frozen.append(name) }
            else if code != 1 { say("Couldn't pause \(name): \(out.isEmpty ? "pkill exit \(code)" : out)") }
        }
        if !frozen.isEmpty { say("Paused Finder/Music iPod services: \(frozen.joined(separator: ", "))") }
    }

    static func resume(_ say: ((String) -> Void)? = nil) {
        var thawed = false
        for name in processes where run("/usr/bin/pkill", ["-CONT", "-x", name]).0 == 0 { thawed = true }
        // An earlier build used `launchctl disable`, which persists: undo it.
        let domain = "gui/\(getuid())"
        for label in labels { _ = run("/bin/launchctl", ["enable", "\(domain)/\(label)"]) }
        UserDefaults.standard.set(false, forKey: flag)
        if thawed { say?("Finder/Music iPod services are back on.") }
    }

    /// At launch and quit: thaw them if an earlier run didn't get to. A
    /// FlashBack killed outright (kill -9, a crash) can't thaw them itself;
    /// they stay paused until FlashBack is opened again, and that launch
    /// says so in the log.
    static func recoverIfNeeded(_ when: String = "launch") {
        guard UserDefaults.standard.bool(forKey: flag) else { return }
        ActivityLog.write("Finder/Music iPod services were still paused by an earlier FlashBack that didn't finish (\(when)): resuming them.")
        resume { ActivityLog.write($0) }
    }

    private static func run(_ path: String, _ args: [String]) -> (Int32, String) {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: path)
        p.arguments = args
        let pipe = Pipe()
        p.standardOutput = pipe
        p.standardError = pipe
        do { try p.run() } catch { return (-1, error.localizedDescription) }
        let out = String(decoding: pipe.fileHandleForReading.readDataToEndOfFile(), as: UTF8.self)
        p.waitUntilExit()
        return (p.terminationStatus, out.trimmingCharacters(in: .whitespacesAndNewlines))
    }
}
