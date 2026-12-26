// swift-tools-version:5.9
import PackageDescription

let package = Package(
    name: "AtlasPhone",
    platforms: [.iOS(.v16)],
    products: [.library(name: "AtlasPhone", targets: ["AtlasPhone"])],
    dependencies: [.package(url: "https://github.com/polarofficial/polar-ble-sdk.git", .upToNextMajor(from: "8.3.0"))],
    targets: [.target(name: "AtlasPhone", dependencies: [.product(name: "PolarBleSdk", package: "polar-ble-sdk")])]
)
