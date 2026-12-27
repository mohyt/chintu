// swift-tools-version:5.9
// Only for tests of the app's core without a simulator: `swift test` in this folder. The app itself is Chintu.xcodeproj.
import PackageDescription

let package = Package(
    name: "ChintuCore",
    platforms: [.macOS(.v14), .iOS(.v17)],
    targets: [
        .target(name: "ChintuCore", path: "Chintu/Core"),
        .testTarget(name: "ChintuCoreTests", dependencies: ["ChintuCore"], path: "CoreTests"),
    ]
)
