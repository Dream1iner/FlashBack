import Foundation

/// For an iPod already set up whose music partition runs to the disk's last
/// reported sector (MountGuard keeps macOS from mounting it). The engine's
/// `fix-end` shortens the FAT32 partition in place: music and format stay,
/// and the partition then ends 2048 sectors early, as a fresh flash leaves it.
enum FixEndJob {
    static func run(disk: Disk, confirmed: Bool, onLine: @escaping (String) -> Void) throws {
        guard let engine = Engine.executable else { throw FlashJob.Failure.noEngine }
        try FlashJob.checkUnchanged(disk, confirmed: confirmed)

        if disk.mountPoint != nil {
            onLine("Unmounting \(disk.devicePath)…")
            do {
                _ = try Shell.run("/usr/sbin/diskutil", ["unmountDisk", disk.devicePath])
            } catch {
                throw FlashJob.Failure.unmount(error.localizedDescription)
            }
        }

        onLine("Asking macOS for access to \(disk.id)…")
        let fd = try FlashJob.authopenReadWrite(disk.rawPath)
        var env = ProcessInfo.processInfo.environment
        env["FLASHPOD_RAW_FD"] = "3"
        env["FLASHPOD_RAW_DEV"] = disk.devicePath
        var args = ["fix-end", disk.devicePath, "--yes"]
        if confirmed { args += ["--confirmed-reader", disk.id] }
        let code = try FlashJob.spawn(engine.path, args,
                                      env: env, passing: fd) { line in
            onLine(line.hasPrefix("Done.") ? "Done" : line)
        }
        if code != 0 { throw FlashJob.Failure.engine(code) }
    }
}
