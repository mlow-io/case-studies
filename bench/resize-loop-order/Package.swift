// swift-tools-version:5.9
import PackageDescription

let package = Package(
    name: "ResizeLoopOrder",
    platforms: [.macOS(.v13)],
    targets: [
        .executableTarget(
            name: "resize-bench",
            path: "Sources/ResizeBench"
        )
    ]
)
