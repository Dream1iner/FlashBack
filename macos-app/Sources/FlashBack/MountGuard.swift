import DiskArbitration
import Foundation
import IOKit

/// Keeps macOS from mounting an iPod volume that would make it drop the iPod.
///
/// Some iPods (seen on a 4th generation, 05ac:1203) report one sector more
/// than they have. When the music partition runs to that reported end,
/// mounting reads the missing sector, the iPod refuses, and after a few
/// refusals macOS resets the USB device: it connects and is gone again a few
/// seconds later. Windows and Linux allow for this; macOS doesn't.
///
/// While the app runs, it vetoes the mount of exactly those volumes (an Apple
/// USB iPod whose partition reaches the disk's reported last sector). The app
/// then works with the iPod through the raw device instead.
final class MountGuard {
    private let session: DASession
    private let onBlock: (String) -> Void
    private let onDisksChanged: () -> Void

    /// `onBlock` gets the whole disk's BSD name (disk6) on the main thread.
    /// `onDisksChanged` runs when any disk appears or goes away, mounted or
    /// not: a vetoed iPod never mounts, so mount notifications miss it.
    init?(onBlock: @escaping (String) -> Void, onDisksChanged: @escaping () -> Void) {
        guard let s = DASessionCreate(kCFAllocatorDefault) else { return nil }
        session = s
        self.onBlock = onBlock
        self.onDisksChanged = onDisksChanged
        let context = Unmanaged.passUnretained(self).toOpaque()
        DARegisterDiskMountApprovalCallback(session, nil, { disk, context in
            guard let context else { return nil }
            let guardian = Unmanaged<MountGuard>.fromOpaque(context).takeUnretainedValue()
            guard let whole = MountGuard.unsafeIPodVolume(disk) else { return nil }
            guardian.onBlock(whole)
            let dissenter = DADissenterCreate(
                kCFAllocatorDefault,
                DAReturn(bitPattern: UInt32(kDAReturnNotPermitted)),
                "FlashBack: this iPod drops off when its volume is mounted; the app uses it directly instead." as CFString)
            return Unmanaged.passRetained(dissenter)
        }, context)
        DARegisterDiskAppearedCallback(session, nil, { _, context in
            guard let context else { return }
            Unmanaged<MountGuard>.fromOpaque(context).takeUnretainedValue().onDisksChanged()
        }, context)
        DARegisterDiskDisappearedCallback(session, nil, { _, context in
            guard let context else { return }
            Unmanaged<MountGuard>.fromOpaque(context).takeUnretainedValue().onDisksChanged()
        }, context)
        DASessionScheduleWithRunLoop(session, CFRunLoopGetMain(), CFRunLoopMode.defaultMode.rawValue)
    }

    deinit {
        DASessionUnscheduleFromRunLoop(session, CFRunLoopGetMain(), CFRunLoopMode.defaultMode.rawValue)
    }

    /// Same test by BSD name (disk6s2), for an iPod that is already attached.
    static func isUnsafeIPodPartition(_ bsdName: String) -> Bool {
        guard let session = DASessionCreate(kCFAllocatorDefault),
              let disk = DADiskCreateFromBSDName(kCFAllocatorDefault, session, bsdName) else { return false }
        return unsafeIPodVolume(disk) != nil
    }

    /// The whole disk's BSD name if `disk` is such a volume, else nil.
    static func unsafeIPodVolume(_ disk: DADisk) -> String? {
        let media = DADiskCopyIOMedia(disk)
        guard media != 0 else { return nil }
        defer { IOObjectRelease(media) }

        let options = IOOptionBits(kIORegistryIterateRecursively | kIORegistryIterateParents)
        func number(_ key: String, _ entry: io_registry_entry_t, search: Bool) -> Int64? {
            let value: AnyObject? = search
                ? IORegistryEntrySearchCFProperty(entry, kIOServicePlane, key as CFString, kCFAllocatorDefault, options)
                : IORegistryEntryCreateCFProperty(entry, key as CFString, kCFAllocatorDefault, 0)?.takeRetainedValue()
            return (value as? NSNumber)?.int64Value
        }

        // an Apple iPod on USB (product ids 0x12xx)
        guard number("idVendor", media, search: true) == 0x05AC,
              let pid = number("idProduct", media, search: true), (0x1200...0x12FF).contains(pid) else { return nil }

        // a partition whose end is the whole disk's reported end.
        // Ownership: DADiskCopyWholeDisk's DADisk is a managed CF object in
        // Swift (DiskArbitration is audited), so ARC releases `whole` on
        // every path out, the early returns included. The io_object_t from
        // DADiskCopyIOMedia is not: it is released by the defer right after
        // the zero check, before any other return can happen.
        guard let whole = DADiskCopyWholeDisk(disk) else { return nil }
        let wholeMedia = DADiskCopyIOMedia(whole)
        guard wholeMedia != 0 else { return nil }
        defer { IOObjectRelease(wholeMedia) }
        guard let base = number("Base", media, search: false),
              let size = number("Size", media, search: false),
              let diskSize = number("Size", wholeMedia, search: false),
              base > 0, base + size >= diskSize else { return nil }

        guard let name = DADiskGetBSDName(whole) else { return nil }
        return String(cString: name)
    }
}
