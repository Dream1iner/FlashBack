import Foundation

/// Adds music to a card the iPod has already started from, through the
/// volume macOS mounted. No disk access dialog: a mounted FAT volume is
/// the user's to write.
///
/// The database limit: the engine decides it from the iPod's SysInfo (over
/// a mount) or its firmware (raw). The app adds `--usb-class` from the USB
/// id, which can only stop a sync whose sources disagree, never lift the
/// limit. When the library is past the 1st-3rd generation limit and the
/// engine can't tell the class, it copies nothing and exits 3; the app then
/// asks which iPod this is (NeedModel) and runs the same add with --model.
enum SyncJob {
    /// The engine's "need-model" exit code (flashpod cli.EXIT_NEED_MODEL).
    static let needModelExit: Int32 = 3

    /// Thrown when the engine stopped for the model question. Not a
    /// failure: nothing was written. `rerun(model)` is the same job with
    /// the user's explicit choice.
    struct NeedModel: Error {
        let rerun: (String) -> ((@escaping (String) -> Void) throws -> Void)
    }

    /// The class arguments: `--usb-class` from the USB id (when there is
    /// one: a card in a reader has none), `--model` only from the user's
    /// explicit answer to the model question.
    private static func classArgs(_ disk: Disk, model: String?) -> [String] {
        var args: [String] = []
        if let usb = ModelDetector.fromUSB(bsdName: disk.id),
           let cls = ModelDetector.limitClass(usb.model) {
            args += ["--usb-class", cls]
        }
        if let model { args += ["--model", model] }
        return args
    }

    /// For an iPod macOS mustn't mount (MountGuard): through the raw device,
    /// with the same disk access dialog as flashing (Touch ID or password).
    /// A disk the engine can't vouch for goes only with the user's typed
    /// confirmation (`confirmed`), passed on as --confirmed-reader.
    static func runRaw(disk: Disk, paths: [String], model: String? = nil, confirmed: Bool,
                       onLine: @escaping (String) -> Void) throws {
        guard let engine = Engine.executable else { throw FlashJob.Failure.noEngine }
        try FlashJob.checkUnchanged(disk, confirmed: confirmed)
        onLine("Asking macOS for access to \(disk.id)…")
        let fd = try FlashJob.authopenReadWrite(disk.rawPath)
        var env = ProcessInfo.processInfo.environment
        env["FLASHPOD_RAW_FD"] = "3"
        env["FLASHPOD_RAW_DEV"] = disk.devicePath
        var args = ["add", "--raw", disk.devicePath] + classArgs(disk, model: model)
        if confirmed { args += ["--confirmed-reader", disk.id] }
        let code = try FlashJob.spawn(engine.path, args + paths,
                                      env: env, passing: fd, onLine: onLine)
        if code == needModelExit && model == nil {
            throw NeedModel(rerun: { (chosen: String) -> ((@escaping (String) -> Void) throws -> Void) in
                return { (say: @escaping (String) -> Void) throws -> Void in
                    try runRaw(disk: disk, paths: paths, model: chosen, confirmed: confirmed, onLine: say)
                }
            })
        }
        if code != 0 { throw FlashJob.Failure.engine(code) }
    }

    static func run(disk: Disk, mountPoint: String, paths: [String], model: String? = nil,
                    onLine: @escaping (String) -> Void) throws {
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

        let args = ["add", "--mount", mountPoint] + classArgs(disk, model: model)
        let code = try FlashJob.spawn(engine.path, args + paths,
                                      env: env, passing: -1, onLine: onLine)
        if code == needModelExit && model == nil {
            throw NeedModel(rerun: { (chosen: String) -> ((@escaping (String) -> Void) throws -> Void) in
                return { (say: @escaping (String) -> Void) throws -> Void in
                    try run(disk: disk, mountPoint: mountPoint, paths: paths, model: chosen, onLine: say)
                }
            })
        }
        if code != 0 { throw FlashJob.Failure.engine(code) }
    }
}
