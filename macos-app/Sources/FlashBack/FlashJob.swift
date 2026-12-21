import Darwin
import Foundation

/// Erases a card and writes the iPod layout and firmware.
///
/// 1. diskutil unmounts the card's volumes (no root needed for external disks).
/// 2. authopen opens /dev/rdiskN read-write: macOS shows its own dialog
///    (Touch ID or password) and hands back a descriptor for that disk only.
/// 3. The bundled flashpod engine runs as the user with that descriptor as
///    fd 3 (FLASHPOD_RAW_FD), writes in small chunks, checks the end of the
///    card, verifies the firmware and ejects.
enum FlashJob {
    enum Failure: LocalizedError {
        case noEngine
        case unmount(String)
        case denied
        case system(String)
        case engine(Int32)

        var errorDescription: String? {
            switch self {
            case .noEngine: return "The engine is missing from the app. Rebuild with build_app.sh."
            case .unmount(let s): return "Could not unmount the card: \(s)"
            case .denied: return "Access to the disk was not granted."
            case .system(let s): return s
            case .engine(let code): return "The engine stopped with exit code \(code). See the log above."
            }
        }
    }

    /// Before the disk access dialog: the disk must still be the one the
    /// list showed (and, for a disk that needed it, the one the user typed
    /// CARD READER for). The engine's snapshot of it is taken again and
    /// compared; any difference stops the job before anything is opened.
    static func checkUnchanged(_ disk: Disk, confirmed: Bool) throws {
        guard let now = try DiskFilter.current(disk.id) else {
            throw Failure.system("\(disk.id) is gone. Nothing was written.")
        }
        guard now.decision == "allow" || now.decision == "confirm" else {
            throw Failure.system("\(disk.id) may not be written (\(now.decision)). Nothing was written.")
        }
        guard now.snapshot == disk.snapshot, now.decision == disk.decision else {
            throw Failure.system("\(disk.id) is not the disk it was when you chose it. Refresh and choose it again. Nothing was written.")
        }
        if now.decision == "confirm" && !confirmed {
            throw Failure.system("\(disk.id) needs the CARD READER confirmation first. Nothing was written.")
        }
    }

    /// Blocking; run off the main thread. `onLine` gets each output line.
    /// `confirmed`: the user typed CARD READER diskN for this disk (needed
    /// when the engine's filter says "confirm").
    static func run(disk: Disk, model: String, firmwareFile: String, confirmed: Bool,
                    onLine: @escaping (String) -> Void) throws {
        guard let engine = Engine.executable else { throw Failure.noEngine }
        try checkUnchanged(disk, confirmed: confirmed)

        onLine("Unmounting \(disk.devicePath)…")
        do {
            _ = try Shell.run("/usr/sbin/diskutil", ["unmountDisk", disk.devicePath])
        } catch {
            throw Failure.unmount(error.localizedDescription)
        }

        onLine("Asking macOS for access to \(disk.id)…")
        let fd = try authopenReadWrite(disk.rawPath)
        onLine("Access granted.")

        var args = ["flash", disk.devicePath,
                    "--model", model,
                    "--catalog-file", firmwareFile,
                    "--yes", "--no-arm"]
        if confirmed { args += ["--confirmed-reader", disk.id] }
        var env = ProcessInfo.processInfo.environment
        env["FLASHPOD_RAW_FD"] = "3"
        env["FLASHPOD_RAW_DEV"] = disk.devicePath
        // The engine's closing "Done. /dev/diskN is ready — insert it…" reads just "Done" here.
        let code = try spawn(engine.path, args, env: env, passing: fd) { line in
            onLine(line.hasPrefix("Done.") ? "Done" : line)
        }
        if code != 0 { throw Failure.engine(code) }
    }

    // MARK: - authopen

    /// `authopen -stdoutpipe -o O_RDWR path`: authopen sends the opened
    /// descriptor back over its stdout, which must be a Unix socket.
    static func authopenReadWrite(_ path: String) throws -> Int32 {
        var sv: [Int32] = [-1, -1]
        guard socketpair(AF_UNIX, SOCK_STREAM, 0, &sv) == 0 else {
            throw Failure.system("socketpair: \(String(cString: strerror(errno)))")
        }
        defer { close(sv[0]) }

        var actions: posix_spawn_file_actions_t?
        posix_spawn_file_actions_init(&actions)
        defer { posix_spawn_file_actions_destroy(&actions) }
        posix_spawn_file_actions_adddup2(&actions, sv[1], STDOUT_FILENO)
        posix_spawn_file_actions_addclose(&actions, sv[0])

        let argv = ["/usr/libexec/authopen", "-stdoutpipe", "-o", String(O_RDWR), path]
        var pid: pid_t = 0
        let rc = withCStrings(argv) { cargv in
            posix_spawn(&pid, argv[0], &actions, nil, cargv, environ)
        }
        close(sv[1])
        guard rc == 0 else { throw Failure.system("authopen: \(String(cString: strerror(rc)))") }

        let received = receiveFD(sv[0])
        var status: Int32 = 0
        while waitpid(pid, &status, 0) == -1 && errno == EINTR {}
        guard received >= 0, exitCode(status) == 0 else {
            if received >= 0 { close(received) }
            throw Failure.denied
        }
        // Close-on-exec on our copy, so no other child (diskutil, pkill,
        // a second engine) inherits the disk. Not on fd 3: spawn hands the
        // disk to the engine at that number, and its dup2 to the same
        // number would leave the flag set (see spawn).
        if received != 3 { _ = setCloseOnExec(received, true) }
        return received
    }

    /// Sets or clears FD_CLOEXEC on `fd`; false if fcntl failed.
    @discardableResult
    static func setCloseOnExec(_ fd: Int32, _ on: Bool) -> Bool {
        let flags = fcntl(fd, F_GETFD)
        guard flags >= 0 else { return false }
        let want = on ? (flags | FD_CLOEXEC) : (flags & ~FD_CLOEXEC)
        return fcntl(fd, F_SETFD, want) == 0
    }

    /// One SCM_RIGHTS message on `sock`; -1 if none came (cancelled).
    private static func receiveFD(_ sock: Int32) -> Int32 {
        var data = [UInt8](repeating: 0, count: 256)
        var control = [UInt8](repeating: 0, count: 64)
        return data.withUnsafeMutableBytes { dataPtr -> Int32 in
            control.withUnsafeMutableBytes { ctrlPtr -> Int32 in
                var iov = iovec(iov_base: dataPtr.baseAddress, iov_len: dataPtr.count)
                return withUnsafeMutablePointer(to: &iov) { iovPtr -> Int32 in
                    var msg = msghdr()
                    msg.msg_iov = iovPtr
                    msg.msg_iovlen = 1
                    msg.msg_control = ctrlPtr.baseAddress
                    msg.msg_controllen = socklen_t(ctrlPtr.count)
                    var n: Int
                    repeat { n = recvmsg(sock, &msg, 0) } while n == -1 && errno == EINTR
                    // cmsghdr is 12 bytes on Darwin; the int follows it.
                    guard n >= 0, msg.msg_controllen >= 16 else { return -1 }
                    let level = ctrlPtr.load(fromByteOffset: 4, as: Int32.self)
                    let type = ctrlPtr.load(fromByteOffset: 8, as: Int32.self)
                    guard level == SOL_SOCKET, type == SCM_RIGHTS else { return -1 }
                    return ctrlPtr.load(fromByteOffset: 12, as: Int32.self)
                }
            }
        }
    }

    // MARK: - engine process

    /// Runs `path args` with `fd` (if >= 0) as its fd 3, stdin from /dev/null (so it
    /// never prompts), stdout and stderr merged into `onLine`. Closes `fd`.
    static func spawn(_ path: String, _ args: [String], env: [String: String],
                      passing fd: Int32, onLine: @escaping (String) -> Void) throws -> Int32 {
        var pipeFDs: [Int32] = [-1, -1]
        guard pipe(&pipeFDs) == 0 else {
            if fd >= 0 { close(fd) }
            throw Failure.system("pipe: \(String(cString: strerror(errno)))")
        }

        var actions: posix_spawn_file_actions_t?
        posix_spawn_file_actions_init(&actions)
        defer { posix_spawn_file_actions_destroy(&actions) }
        // The pipe's read end may hold any number, 3 included: close it in the
        // child before the dup2s, or it could close the disk fd just placed at 3.
        posix_spawn_file_actions_addclose(&actions, pipeFDs[0])
        posix_spawn_file_actions_addopen(&actions, STDIN_FILENO, "/dev/null", O_RDONLY, 0)
        posix_spawn_file_actions_adddup2(&actions, pipeFDs[1], STDOUT_FILENO)
        posix_spawn_file_actions_adddup2(&actions, pipeFDs[1], STDERR_FILENO)
        if fd >= 0 {
            // dup2(fd, 3) in the child gives a 3 without FD_CLOEXEC, while
            // fd itself (close-on-exec, see authopenReadWrite) closes at
            // exec. When fd already IS 3 the dup2 is a no-op that keeps
            // the flag, and the engine would start without its disk: clear
            // it here, in the parent, before the spawn.
            if fd == 3 {
                guard setCloseOnExec(3, false) else {
                    close(fd); close(pipeFDs[0]); close(pipeFDs[1])
                    throw Failure.system("fcntl on the disk descriptor: \(String(cString: strerror(errno)))")
                }
            } else {
                setCloseOnExec(fd, true)
            }
            posix_spawn_file_actions_adddup2(&actions, fd, 3)
        }

        let argv = [path] + args
        let envp = env.map { "\($0.key)=\($0.value)" }
        var pid: pid_t = 0
        let rc = withCStrings(argv) { cargv in
            withCStrings(envp) { cenv in
                posix_spawn(&pid, path, &actions, nil, cargv, cenv)
            }
        }
        close(pipeFDs[1])
        if fd >= 0 { close(fd) }   // the engine has its own copy; ours would keep the disk busy
        guard rc == 0 else {
            close(pipeFDs[0])
            throw Failure.system("Could not start the engine: \(String(cString: strerror(rc)))")
        }

        let handle = FileHandle(fileDescriptor: pipeFDs[0], closeOnDealloc: true)
        var pending = Data()
        while true {
            let chunk = handle.availableData
            if chunk.isEmpty { break }
            pending.append(chunk)
            while let i = pending.firstIndex(where: { $0 == 0x0A || $0 == 0x0D }) {
                let line = String(decoding: pending[pending.startIndex..<i], as: UTF8.self)
                pending.removeSubrange(pending.startIndex...i)
                if !line.trimmingCharacters(in: .whitespaces).isEmpty { onLine(line) }
            }
        }
        if !pending.isEmpty { onLine(String(decoding: pending, as: UTF8.self)) }

        var status: Int32 = 0
        while waitpid(pid, &status, 0) == -1 && errno == EINTR {}
        return exitCode(status)
    }

    private static func exitCode(_ status: Int32) -> Int32 {
        (status & 0x7f) == 0 ? (status >> 8) & 0xff : 128 + (status & 0x7f)
    }

    /// A NULL-terminated C string array for posix_spawn.
    private static func withCStrings<R>(_ strings: [String],
                                        _ body: ([UnsafeMutablePointer<CChar>?]) -> R) -> R {
        var c: [UnsafeMutablePointer<CChar>?] = strings.map { strdup($0) }
        c.append(nil)
        defer { c.forEach { free($0) } }
        return body(c)
    }
}
