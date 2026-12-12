// swift-tools-version: 6.2
import PackageDescription

let package = Package(
    name: "Probe", platforms: [.macOS(.v14)],
    dependencies: [
        .package(url: "https://github.com/FluidInference/FluidAudio.git",
                 revision: "21da845be254c736aa7f02e68e0b5e129f8deb6f", traits: [])
    ],
    targets: [.executableTarget(name: "Probe", dependencies: ["FluidAudio"])]
)
