import Foundation

/// Adds music to a card the iPod has already started from, through the
/// volume macOS mounted. No disk access dialog: a mounted FAT volume is
/// the user's to write.
enum SyncJob {
    /// For an iPod macOS mustn't mount (MountGuard): through the raw device,
    /// with the same disk access dialog as flashing (Touch ID or password).
    static func runRaw(disk: Disk, paths: [String], onLine: @escaping (String) -> Void) throws {
        guard let engine = Engine.executable else { throw FlashJob.Failure.noEngine }
        onLine("Asking macOS for access to \(disk.id)…")
        let fd = try FlashJob.authopenReadWrite(disk.rawPath)
        var env = ProcessInfo.processInfo.environment
        env["FLASHPOD_RAW_FD"] = "3"
        env["FLASHPOD_RAW_DEV"] = disk.devicePath
        let code = try FlashJob.spawn(engine.path, ["add", "--raw", disk.devicePath] + paths,
                                      env: env, passing: fd, onLine: onLine)
        if code != 0 { throw FlashJob.Failure.engine(code) }
    }

    static func run(mountPoint: String, paths: [String], onLine: @escaping (String) -> Void) throws {
        guard let engine = Engine.executable else { throw FlashJob.Failure.noEngine }
        let env = ProcessInfo.processInfo.environment

        // `init` overwrites an existing database, so only when there is none.
        let db = mountPoint + "/iPod_Control/iTunes/iTunesDB"
        if !FileManager.default.fileExists(atPath: db) {
            onLine("No music database yet: creating one…")
            let code = try FlashJob.spawn(engine.path, ["init", "--mount", mountPoint],
                                          env: env, passing: -1, onLine: onLine)
            if code != 0 { throw FlashJob.Failure.engine(code) }
        }

        let code = try FlashJob.spawn(engine.path, ["add", "--mount", mountPoint] + paths,
                                      env: env, passing: -1, onLine: onLine)
        if code != 0 { throw FlashJob.Failure.engine(code) }
    }
}
