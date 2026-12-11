// swift-tools-version:5.7
import PackageDescription

let package = Package(
    name: "FlashBack",
    platforms: [.macOS(.v13)],
    targets: [
        .executableTarget(name: "FlashBack", path: "Sources/FlashBack")
    ]
)
