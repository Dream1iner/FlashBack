import AppKit
import Foundation

struct Disk: Identifiable, Hashable {
    let id: String            // e.g. "disk4"
    let mediaName: String
    let size: Int64
    let busProtocol: String
    let removable: Bool
    /// Where macOS mounted the card's music partition, if it did.
    let mountPoint: String?

    var devicePath: String { "/dev/\(id)" }
    var rawPath: String { "/dev/r\(id)" }
    var sizeText: String { ByteCountFormatter.string(fromByteCount: size, countStyle: .decimal) }
    /// Music sync needs a flashed card that the iPod has started from once:
    /// the iPod creates iPod_Control on that first start.
    enum MusicState: Equatable {
        case notMounted
        /// macOS was kept from mounting it (see MountGuard): sync goes raw.
        case rawOnly
        case notStartedInIPod(String)
        case ready(String)
    }

    /// Set when MountGuard vetoed this disk's mount.
    var guarded = false

    var musicState: MusicState {
        if guarded && mountPoint == nil { return .rawOnly }
        guard let mp = mountPoint else { return .notMounted }
        var isDir: ObjCBool = false
        if FileManager.default.fileExists(atPath: mp + "/iPod_Control", isDirectory: &isDir), isDir.boolValue {
            return .ready(mp)
        }
        return .notStartedInIPod(mp)
    }

    var title: String { mediaName.isEmpty ? id : mediaName }
    var subtitle: String {
        [id, sizeText, busProtocol].filter { !$0.isEmpty }.joined(separator: " · ")
    }
}

enum ShellError: LocalizedError {
    case failed(String)
    var errorDescription: String? {
        switch self { case .failed(let s): return s }
    }
}

enum Shell {
    /// Runs a tool and returns its stdout. Read-only commands only.
    static func run(_ path: String, _ args: [String]) throws -> Data {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: path)
        p.arguments = args
        let out = Pipe()
        p.standardOutput = out
        p.standardError = Pipe()
        try p.run()
        let data = out.fileHandleForReading.readDataToEndOfFile()
        p.waitUntilExit()
        if p.terminationStatus != 0 {
            throw ShellError.failed("\(path) \(args.joined(separator: " ")) exited \(p.terminationStatus)")
        }
        return data
    }

    static func plist(_ path: String, _ args: [String]) throws -> [String: Any] {
        let data = try run(path, args)
        guard let dict = try PropertyListSerialization.propertyList(from: data, format: nil) as? [String: Any] else {
            throw ShellError.failed("unexpected output from \(path)")
        }
        return dict
    }
}

/// External physical disks, from diskutil. Listing never needs root.
enum DiskScanner {
    static func scan() throws -> [Disk] {
        let list = try Shell.plist("/usr/sbin/diskutil", ["list", "-plist", "external", "physical"])
        let whole = list["WholeDisks"] as? [String] ?? []
        // mounted partitions per whole disk, music partition (label IPOD) first
        var mounts: [String: String] = [:]
        var unsafeIPods: Set<String> = []
        for entry in list["AllDisksAndPartitions"] as? [[String: Any]] ?? [] {
            guard let id = entry["DeviceIdentifier"] as? String else { continue }
            let parts = entry["Partitions"] as? [[String: Any]] ?? []
            let mounted = parts.filter { ($0["MountPoint"] as? String)?.isEmpty == false }
            let pick = mounted.first(where: { ($0["VolumeName"] as? String)?.uppercased() == "IPOD" })
                ?? mounted.first
            if let mp = pick?["MountPoint"] as? String { mounts[id] = mp }
            // an iPod macOS mustn't mount (see MountGuard), even if it was
            // attached before the app started
            if parts.contains(where: { ($0["DeviceIdentifier"] as? String).map(MountGuard.isUnsafeIPodPartition) ?? false }) {
                unsafeIPods.insert(id)
            }
        }
        return whole.compactMap { id in
            guard let info = try? Shell.plist("/usr/sbin/diskutil", ["info", "-plist", id]) else { return nil }
            let size = (info["TotalSize"] as? NSNumber ?? info["Size"] as? NSNumber)?.int64Value ?? 0
            let removable = (info["Removable"] as? Bool ?? false)
                || (info["RemovableMedia"] as? Bool ?? false)
                || (info["Ejectable"] as? Bool ?? false)
            return Disk(
                id: id,
                mediaName: (info["MediaName"] as? String ?? "").trimmingCharacters(in: .whitespaces),
                size: size,
                busProtocol: info["BusProtocol"] as? String ?? "",
                removable: removable,
                mountPoint: mounts[id],
                guarded: unsafeIPods.contains(id)
            )
        }
    }
}

@MainActor
final class DiskStore: ObservableObject {
    @Published var disks: [Disk] = []
    /// Whole disks whose mount MountGuard vetoed since the app started.
    @Published var guardedDisks: Set<String> = []
    private var mountGuard: MountGuard?
    @Published var error: String?
    @Published var scanning = false

    // the one running job (flash or sync): its log and the lamp
    @Published var log: [String] = []
    @Published var running = false
    @Published var lastResult: Bool?

    var phase: StatusLamp.Phase {
        if running { return .working }
        guard let ok = lastResult else { return .idle }
        return ok ? .done : .failed
    }

    /// Runs one job off the main thread, feeding the log and the lamp.
    func start(_ job: @escaping (@escaping (String) -> Void) throws -> Void) {
        guard !running else { return }
        running = true
        lastResult = nil
        log = []
        ActivityLog.beginJob()
        Task.detached(priority: .userInitiated) {
            let say: (String) -> Void = { line in
                ActivityLog.write(line)
                Task { @MainActor in self.log.append(line) }
            }
            var failure: String?
            AppleSyncAgents.pause(say)
            do {
                try job(say)
            } catch {
                failure = error.localizedDescription
            }
            AppleSyncAgents.resume(say)
            let failed = failure   // a let: safe to hand to the main actor
            await MainActor.run {
                if let failed { self.append(failed) }   // detail in the log; the lamp says Failed
                ActivityLog.write(failed == nil ? "==== job finished: OK" : "==== job finished: FAILED")
                self.lastResult = failed == nil
                self.running = false
                self.refresh()
            }
        }
    }

    /// A line for the panel and the log file (ActivityLog).
    func append(_ line: String) {
        ActivityLog.write(line)
        log.append(line)
    }

    @Published var ejecting: Set<Disk.ID> = []
    @Published var ejectError: String?

    private var observers: [NSObjectProtocol] = []

    init() {
        mountGuard = MountGuard(onBlock: { [weak self] whole in
            guard let self else { return }
            self.guardedDisks.insert(whole)
            self.append("\(whole): kept macOS from mounting this iPod (it reports a sector it doesn't have, and mounting it makes it drop off). Use it from here.")
            self.refreshSoon()
        }, onDisksChanged: { [weak self] in
            self?.refreshSoon()
        })
        refresh()
        // A volume mounting or going away usually means a card or iPod came
        // or went: rescan so the list and the Sync button follow along.
        let center = NSWorkspace.shared.notificationCenter
        for name in [NSWorkspace.didMountNotification, NSWorkspace.didUnmountNotification] {
            observers.append(center.addObserver(forName: name, object: nil, queue: .main) { [weak self] _ in
                Task { @MainActor in self?.refresh() }
            })
        }
    }

    /// diskutil eject: unmounts every volume and powers the device down,
    /// so it is safe to unplug. Needs no root for an external disk.
    func eject(_ disk: Disk) {
        ejecting.insert(disk.id)
        Task.detached(priority: .userInitiated) {
            let p = Process()
            p.executableURL = URL(fileURLWithPath: "/usr/sbin/diskutil")
            p.arguments = ["eject", disk.devicePath]
            let err = Pipe()
            p.standardOutput = err   // diskutil explains a refusal on either stream
            p.standardError = err
            var message: String?
            do {
                try p.run()
                let detail = String(decoding: err.fileHandleForReading.readDataToEndOfFile(), as: UTF8.self)
                p.waitUntilExit()
                // An iPod often powers down or re-enumerates the moment its volume
                // is unmounted, so diskutil's last step (the eject) finds no device
                // and reports "Volume failed to eject" although nothing is left
                // mounted. Judge by the outcome, not the exit code.
                if p.terminationStatus != 0 && !DiskStore.isSafelyDetached(disk) {
                    message = detail.trimmingCharacters(in: .whitespacesAndNewlines)
                    if message?.isEmpty ?? true { message = "\(disk.id) is busy." }
                }
            } catch {
                message = error.localizedDescription
            }
            let ejectMessage = message   // a let: safe to hand to the main actor
            await MainActor.run {
                self.ejecting.remove(disk.id)
                self.ejectError = ejectMessage
                self.refresh()
            }
        }
    }

    /// True when the disk is gone, or is still listed but none of its volumes
    /// is mounted: either way nothing is left to write and it can be unplugged.
    nonisolated static func isSafelyDetached(_ disk: Disk) -> Bool {
        Thread.sleep(forTimeInterval: 1.0)   // let the device finish going away
        let info = Process()
        info.executableURL = URL(fileURLWithPath: "/usr/sbin/diskutil")
        info.arguments = ["info", disk.devicePath]
        info.standardOutput = FileHandle.nullDevice
        info.standardError = FileHandle.nullDevice
        guard (try? info.run()) != nil else { return false }
        info.waitUntilExit()
        if info.terminationStatus != 0 { return true }          // disk is gone

        let mount = Process()
        mount.executableURL = URL(fileURLWithPath: "/sbin/mount")
        let out = Pipe()
        mount.standardOutput = out
        guard (try? mount.run()) != nil else { return false }
        let text = String(decoding: out.fileHandleForReading.readDataToEndOfFile(), as: UTF8.self)
        mount.waitUntilExit()
        let prefix = disk.devicePath + "s"                     // /dev/disk6s2 on /Volumes/...
        return !text.split(separator: "\n").contains { line in
            line.hasPrefix(prefix) || line.hasPrefix(disk.devicePath + " ")
        }
    }

    private var refreshPending = false

    /// Coalesces the burst of events one attach makes (disk, partitions).
    func refreshSoon() {
        guard !refreshPending else { return }
        refreshPending = true
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.7) { [weak self] in
            self?.refreshPending = false
            self?.refresh()
        }
    }

    func refresh() {
        scanning = true
        Task.detached(priority: .userInitiated) {
            let result = Result { try DiskScanner.scan() }
            await MainActor.run {
                self.scanning = false
                switch result {
                case .success(var d):
                    for i in d.indices where self.guardedDisks.contains(d[i].id) { d[i].guarded = true }
                    self.disks = d; self.error = nil
                case .failure(let e): self.error = e.localizedDescription
                }
            }
        }
    }
}
