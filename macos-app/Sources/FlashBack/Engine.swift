import Foundation

/// The firmware catalog shipped with flashpod (flashpod/firmware/firmware.json).
struct Catalog: Decodable {
    struct Model: Decodable, Identifiable, Hashable {
        let id: String
        let name: String
    }

    struct Firmware: Decodable, Identifiable, Hashable {
        let file: String
        let version: String
        let models: [String]?
        let `default`: Bool?
        let maker: String?

        var id: String { file }
        var label: String {
            let who = maker ?? "Apple"
            return "\(version) (\(who))" + (`default` == true ? ", recommended" : "")
        }
    }

    let models: [Model]
    let firmwares: [Firmware]

    func firmwares(for model: String) -> [Firmware] {
        firmwares.filter { $0.models?.contains(model) ?? false }
    }

    func defaultFirmware(for model: String) -> Firmware? {
        let list = firmwares(for: model)
        return list.first(where: { $0.default == true }) ?? list.first
    }
}

/// The flashpod command line (a PyInstaller build of the Python code),
/// bundled in the app's Resources by build_app.sh. It does the real work;
/// the app only talks to it through arguments and its output.
enum Engine {
    static var executable: URL? {
        Bundle.main.url(forResource: "flashpod", withExtension: nil)
    }

    static func loadCatalog() -> Catalog? {
        guard let url = Bundle.main.url(forResource: "firmware", withExtension: "json"),
              let data = try? Data(contentsOf: url) else { return nil }
        return try? JSONDecoder().decode(Catalog.self, from: data)
    }
}
