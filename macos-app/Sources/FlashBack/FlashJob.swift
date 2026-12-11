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

    /// Blocking; run off the main thread. `onLine` gets each output line.
    static func run(disk: Disk, model: String, firmwareFile: String,
                    onLine: @escaping (String) -> Void) throws {
        guard let engine = Engine.executable else { throw Failure.noEngine }

        onLine("Unmounting \(disk.devicePath)…")
        do {
            _ = try Shell.run("/usr/sbin/diskutil", ["unmountDisk", disk.devicePath])
        } catch {
            throw Failure.unmount(error.localizedDescription)
        }

        onLine("Asking macOS for access to \(disk.id)…")
        let fd = try authopenReadWrite(disk.rawPath)
        onLine("Access granted.")

        let args = ["flash", disk.devicePath,
                    "--model", model,
                    "--catalog-file", firmwareFile,
                    "--yes", "--no-arm"]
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
        return received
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
        if fd >= 0 { posix_spawn_file_actions_adddup2(&actions, fd, 3) }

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
