import Foundation

/// Raw disk access through macOS's own authopen: the system shows its
/// authorization dialog (Touch ID or password) and grants access to that one
/// device only. The app itself never runs as root.
///
/// This first version only READS: it asks for access, reads the first sector
/// and checks for a partition table. Nothing here writes to a disk.
enum DiskAccess {
    struct ReadCheck {
        let bytesRead: Int
        let hasMBRSignature: Bool
    }

    enum Failure: LocalizedError {
        case denied
        case launch(String)

        var errorDescription: String? {
            switch self {
            case .denied: return "Access was not granted (cancelled, or the disk is busy)."
            case .launch(let s): return "Could not start authopen: \(s)"
            }
        }
    }

    /// Blocking; call off the main thread.
    static func checkReadAccess(to disk: Disk) throws -> ReadCheck {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/libexec/authopen")
        // No -w: read-only. authopen copies the device to stdout; we stop after one sector.
        p.arguments = [disk.rawPath]
        let out = Pipe()
        p.standardOutput = out
        p.standardError = Pipe()
        do { try p.run() } catch { throw Failure.launch(error.localizedDescription) }

        var sector = Data()
        let handle = out.fileHandleForReading
        while sector.count < 512 {
            guard let chunk = try? handle.read(upToCount: 512 - sector.count), !chunk.isEmpty else { break }
            sector.append(chunk)
        }
        if p.isRunning { p.terminate() }
        p.waitUntilExit()

        guard sector.count == 512 else { throw Failure.denied }
        let sig = sector[sector.startIndex + 510] == 0x55 && sector[sector.startIndex + 511] == 0xAA
        return ReadCheck(bytesRead: sector.count, hasMBRSignature: sig)
    }
}
