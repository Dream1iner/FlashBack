import AppKit
import Foundation

/// Every line the activity panel shows, also written to a file, so a failed
/// flash can still be read (and sent) after the app quits or the panel is
/// cleared by the next job:
///
///     ~/Library/Logs/FlashBack/FlashBack.log
///
/// Each line carries a timestamp; each job starts with a header line. The
/// file is appended to; past 5 MB it moves to FlashBack.old.log and a fresh
/// one starts. Console.app shows it under Log Reports.
enum ActivityLog {
    static let directory = FileManager.default
        .urls(for: .libraryDirectory, in: .userDomainMask)[0]
        .appendingPathComponent("Logs/FlashBack", isDirectory: true)
    static let file = directory.appendingPathComponent("FlashBack.log")
    private static let old = directory.appendingPathComponent("FlashBack.old.log")
    private static let maxBytes: UInt64 = 5 * 1024 * 1024

    private static let queue = DispatchQueue(label: "FlashBack.ActivityLog")
    private static let stamp: DateFormatter = {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyy-MM-dd HH:mm:ss"
        return f
    }()

    /// A header for a new job: the time, the app version and macOS.
    static func beginJob() {
        let info = Bundle.main.infoDictionary
        let version = info?["CFBundleShortVersionString"] as? String ?? "?"
        let build = info?["CFBundleVersion"] as? String ?? "?"
        let os = ProcessInfo.processInfo.operatingSystemVersionString
        write("", raw: true)
        write("==== job started · FlashBack \(version) (\(build)) · macOS \(os)")
    }

    /// Appends one line; never throws and never blocks the caller.
    static func write(_ line: String, raw: Bool = false) {
        let now = Date()
        queue.async {
            let text = raw ? line + "\n" : "\(stamp.string(from: now))  \(line)\n"
            let fm = FileManager.default
            try? fm.createDirectory(at: directory, withIntermediateDirectories: true)
            if let size = (try? fm.attributesOfItem(atPath: file.path))?[.size] as? UInt64,
               size > maxBytes {
                try? fm.removeItem(at: old)
                try? fm.moveItem(at: file, to: old)
            }
            if !fm.fileExists(atPath: file.path) {
                fm.createFile(atPath: file.path, contents: nil)
            }
            guard let h = try? FileHandle(forWritingTo: file) else { return }
            defer { try? h.close() }
            _ = try? h.seekToEnd()
            try? h.write(contentsOf: Data(text.utf8))
        }
    }

    /// Shows the log file in Finder (selected), or its folder if there is no file yet.
    static func reveal() {
        if FileManager.default.fileExists(atPath: file.path) {
            NSWorkspace.shared.activateFileViewerSelecting([file])
        } else {
            try? FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
            NSWorkspace.shared.open(directory)
        }
    }
}
