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
    /// The engine's disk filter (`flashpod disks --json`): "allow" for an
    /// iPod, "confirm" for a disk nothing says is safe (a card reader, but
    /// as well a USB stick), which is written only after the user types
    /// CARD READER diskN. "deny" never reaches the list.
    var decision: String = "confirm"
    /// What the typed confirmation is bound to (engine's snapshot, as JSON):
    /// if it changes, the confirmation no longer holds.
    var snapshot: String = ""

    var needsReaderConfirmation: Bool { decision == "confirm" }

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
    /// stdout and stderr are read at the same time: a tool that fills the
    /// stderr pipe while we wait on stdout would otherwise never finish.
    /// A failure carries what the tool wrote to stderr.
    static func run(_ path: String, _ args: [String]) throws -> Data {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: path)
        p.arguments = args
        let out = Pipe()
        let err = Pipe()
        p.standardOutput = out
        p.standardError = err
        try p.run()
        var errData = Data()
        let group = DispatchGroup()
        group.enter()
        DispatchQueue.global(qos: .userInitiated).async {
            errData = err.fileHandleForReading.readDataToEndOfFile()
            group.leave()
        }
        let data = out.fileHandleForReading.readDataToEndOfFile()
        group.wait()
        p.waitUntilExit()
        if p.terminationStatus != 0 {
            let detail = String(decoding: errData, as: UTF8.self)
                .trimmingCharacters(in: .whitespacesAndNewlines)
            let base = "\(path) \(args.joined(separator: " ")) exited \(p.terminationStatus)"
            throw ShellError.failed(detail.isEmpty ? base : "\(base): \(detail)")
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

/// The engine's verdict on each attached disk: `flashpod disks --json`,
/// run once per refresh. The rules live only in the engine
/// (flashpod/diskallow.py); the app reads the answer and keeps no copy.
enum DiskFilter {
    static let format = 1

    struct Verdict {
        let decision: String
        let snapshot: String
    }

    static func verdicts() throws -> [String: Verdict] {
        guard let engine = Engine.executable else { throw FlashJob.Failure.noEngine }
        let data = try Shell.run(engine.path, ["disks", "--json"])
        guard let json = try JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            throw ShellError.failed("The engine's disk list could not be read.")
        }
        guard let fmt = json["format"] as? Int, fmt == format else {
            throw ShellError.failed("The engine's disk list has a format this app doesn't know (\(json["format"] ?? "none")). Rebuild the app.")
        }
        var out: [String: Verdict] = [:]
        for entry in json["disks"] as? [[String: Any]] ?? [] {
            guard let id = entry["id"] as? String, let decision = entry["decision"] as? String else { continue }
            let snap = entry["snapshot"] ?? [:]
            let snapData = (try? JSONSerialization.data(withJSONObject: snap, options: [.sortedKeys])) ?? Data()
            out[id] = Verdict(decision: decision, snapshot: String(decoding: snapData, as: UTF8.self))
        }
        return out
    }

    /// The disk's verdict now, for the check right before a write: the
    /// confirmation holds only if the snapshot is the one it was given for.
    static func current(_ id: String) throws -> Verdict? {
        try verdicts()[id]
    }
}

/// External physical disks, from diskutil. Listing never needs root.
enum DiskScanner {
    /// The disks to list, and the `diskutil info` errors met on the way
    /// (a disk whose info failed is left out, but not silently).
    static func scan() throws -> (disks: [Disk], problems: [String]) {
        let list = try Shell.plist("/usr/sbin/diskutil", ["list", "-plist", "external", "physical"])
        let whole = list["WholeDisks"] as? [String] ?? []
        let verdicts = try DiskFilter.verdicts()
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
        var problems: [String] = []
        let disks: [Disk] = whole.compactMap { id in
            // only what the engine lets through: allow and confirm
            guard let verdict = verdicts[id], verdict.decision == "allow" || verdict.decision == "confirm" else { return nil }
            let info: [String: Any]
            do {
                info = try Shell.plist("/usr/sbin/diskutil", ["info", "-plist", id])
            } catch {
                problems.append("\(id): \(error.localizedDescription)")
                return nil
            }
            let size = (info["TotalSize"] as? NSNumber ?? info["Size"] as? NSNumber)?.int64Value ?? 0
            guard size > 0 else { return nil }   // an empty slot is nothing to write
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
                decision: verdict.decision,
                snapshot: verdict.snapshot,
                guarded: unsafeIPods.contains(id)
            )
        }
        return (disks, problems)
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

    /// The disk whose CARD READER confirmation the user typed, and the
    /// engine snapshot it was typed for. Any change of selection, a refresh
    /// that shows a different snapshot, or the disk leaving drops it.
    @Published private(set) var confirmedReader: (id: String, snapshot: String)?

    func confirmReader(_ disk: Disk) { confirmedReader = (disk.id, disk.snapshot) }
    func clearReaderConfirmation() { confirmedReader = nil }

    /// Whether `disk` may be written now: an iPod (allow), or a disk the
    /// user confirmed as a card reader with the same snapshot.
    func writable(_ disk: Disk) -> Bool {
        guard disk.needsReaderConfirmation else { return true }
        guard let c = confirmedReader else { return false }
        return c.id == disk.id && c.snapshot == disk.snapshot
    }

    /// A sync the engine stopped before copying anything because the
    /// library is past the 1G limit and the iPod's class is unknown
    /// (exit 3): the app asks which iPod it is and runs it again.
    struct ModelRequest: Identifiable {
        let id = UUID()
        let rerun: (String) -> ((@escaping (String) -> Void) throws -> Void)
    }
    @Published var modelRequest: ModelRequest?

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
            var needModel: SyncJob.NeedModel?
            AppleSyncAgents.pause(say)
            do {
                try job(say)
            } catch let ask as SyncJob.NeedModel {
                needModel = ask      // not a failure: nothing was written
            } catch {
                failure = error.localizedDescription
            }
            AppleSyncAgents.resume(say)
            let failed = failure   // a let: safe to hand to the main actor
            let ask = needModel
            await MainActor.run {
                if let failed { self.append(failed) }   // detail in the log; the lamp says Failed
                if let ask {
                    self.append("The library is larger than a 1st-3rd generation iPod can show, and this iPod doesn't say which it is. Choose the model to continue; nothing was copied.")
                    ActivityLog.write("==== job paused: model needed")
                    self.lastResult = nil
                    self.modelRequest = ModelRequest(rerun: ask.rerun)
                } else {
                    ActivityLog.write(failed == nil ? "==== job finished: OK" : "==== job finished: FAILED")
                    self.lastResult = failed == nil
                }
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
        guard !running else { return }      // never under a running job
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
        guard !running, !refreshPending else { return }
        refreshPending = true
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.7) { [weak self] in
            self?.refreshPending = false
            self?.refresh()
        }
    }

    /// Rescans. While a job runs the list stays as it is: no refresh, from
    /// the button, a mount event or MountGuard, may swap the disk under it.
    func refresh() {
        guard !running else { return }
        scanning = true
        Task.detached(priority: .userInitiated) {
            let result = Result { try DiskScanner.scan() }
            await MainActor.run {
                self.scanning = false
                // a job started while this scan ran: keep the list it saw
                guard !self.running else { return }
                switch result {
                case .success(let found):
                    var d = found.disks
                    for i in d.indices where self.guardedDisks.contains(d[i].id) { d[i].guarded = true }
                    self.disks = d
                    // diskutil info failures are reported, not cleared by a
                    // list that otherwise worked
                    self.error = found.problems.isEmpty ? nil : found.problems.joined(separator: "\n")
                    if let c = self.confirmedReader,
                       !d.contains(where: { $0.id == c.id && $0.snapshot == c.snapshot }) {
                        self.confirmedReader = nil
                    }
                case .failure(let e): self.error = e.localizedDescription
                }
            }
        }
    }
}
