// swift-tools-version:5.9
import PackageDescription

// No UIKit, SwiftUI or CoreBluetooth in here, so the analysis is tested on Linux too.
let package = Package(
    name: "TremorCore",
    platforms: [.iOS(.v17), .macOS(.v14)],
    products: [.library(name: "TremorCore", targets: ["TremorCore"])],
    targets: [
        .target(name: "TremorCore", resources: [.copy("Resources/protocols.json")]),
        .executableTarget(name: "tremor-sim", dependencies: ["TremorCore"]),
        .testTarget(
            name: "TremorCoreTests", dependencies: ["TremorCore"], resources: [.copy("Fixtures")]),
    ]
)
