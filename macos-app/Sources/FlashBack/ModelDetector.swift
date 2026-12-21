import Foundation
import IOKit

/// Works out which iPod generation a disk belongs to, but only from signs
/// that can't be wrong. A guess is worse than asking: firmware for the wrong
/// generation leaves the iPod unusable.
///
/// - USB: an iPod in disk mode on USB reports Apple's vendor id and a
///   product id per generation (3G and later; 1G and 2G are FireWire only).
///   Only the ids below name a model; any other 0x12xx names none (the
///   60 GB 5G and the 5.5G are not in the catalog).
/// - SysInfo: an iPod writes its model number (ModelNumStr) to
///   iPod_Control/Device/SysInfo; the number names the generation.
///
/// A card in a card reader shows neither: the user picks the model.
enum ModelDetector {
    struct Detection: Equatable {
        let model: String      // catalog id: 1G, 2G, 3G, 4G, photo, 5G
        let source: String     // shown next to the picker
    }

    static func detect(_ disk: Disk) -> Detection? {
        if let d = fromUSB(bsdName: disk.id) { return d }
        if let mp = disk.mountPoint, let d = fromSysInfo(mountPoint: mp) { return d }
        return nil
    }

    // MARK: USB

    private static let appleVendor = 0x05AC
    private static let usbProducts: [Int: String] = [
        0x1201: "3G",
        0x1203: "4G",
        0x1204: "photo",
        0x1209: "5G",
    ]

    /// The database-limit class of a catalog model id, as the engine's
    /// `add --usb-class` takes it: "1g-3g" or "4g+". nil for anything else.
    static func limitClass(_ model: String) -> String? {
        switch model {
        case "1G", "2G", "3G": return "1g-3g"
        case "4G", "photo", "5G": return "4g+"
        default: return nil
        }
    }

    static func fromUSB(bsdName: String) -> Detection? {
        let service = IOServiceGetMatchingService(kIOMainPortDefault,
                                                  IOBSDNameMatching(kIOMainPortDefault, 0, bsdName))
        guard service != 0 else { return nil }
        defer { IOObjectRelease(service) }
        let options = IOOptionBits(kIORegistryIterateRecursively | kIORegistryIterateParents)
        func number(_ key: String) -> Int? {
            (IORegistryEntrySearchCFProperty(service, kIOServicePlane, key as CFString,
                                             kCFAllocatorDefault, options) as? NSNumber)?.intValue
        }
        guard number("idVendor") == appleVendor, let pid = number("idProduct"),
              let model = usbProducts[pid] else { return nil }
        return Detection(model: model, source: String(format: "USB id 05ac:%04x", pid))
    }

    // MARK: SysInfo

    /// Apple model numbers (without the M/MA prefix) by generation.
    private static let modelNumbers: [String: String] = [
        // 1st generation
        "8513": "1G", "8541": "1G", "8697": "1G", "8709": "1G",
        // 2nd generation
        "8737": "2G", "8740": "2G", "8738": "2G", "8741": "2G",
        // 3rd generation
        "8976": "3G", "8946": "3G", "9460": "3G", "9244": "3G", "8948": "3G", "9245": "3G",
        // 4th generation
        "9282": "4G", "9268": "4G", "9787": "4G",
        // iPod photo
        "9585": "photo", "9586": "photo",
        // 5th generation, 30 GB (white, black). The 60 GB 5G and the 5.5G
        // use other firmware families and are not listed yet.
        "A002": "5G", "A146": "5G",
    ]

    static func fromSysInfo(mountPoint: String) -> Detection? {
        let path = mountPoint + "/iPod_Control/Device/SysInfo"
        guard let data = FileManager.default.contents(atPath: path) else { return nil }
        let text = String(decoding: data, as: UTF8.self)
        for line in text.split(whereSeparator: \.isNewline) {
            let parts = line.split(separator: ":", maxSplits: 1)
            guard parts.count == 2, parts[0].trimmingCharacters(in: .whitespaces) == "ModelNumStr" else { continue }
            let value = parts[1].trimmingCharacters(in: .whitespaces)   // e.g. xM8541, M9282, MA079
            guard value.count >= 4 else { return nil }
            let key = String(value.suffix(4)).uppercased()
            guard let model = modelNumbers[key] else { return nil }
            return Detection(model: model, source: "SysInfo model \(value)")
        }
        return nil
    }
}
