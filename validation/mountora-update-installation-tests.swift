import CryptoKit
import Darwin
import Foundation

@main
enum MountoraUpdateInstallationTests {
    static func main() throws {
        let manager = FileManager.default
        let suffix = UUID()
        let lab = IsolatedInstallation(testSuffix: suffix)
        let temp = manager.temporaryDirectory.appendingPathComponent("mountora-install-review-" + suffix.uuidString)
        try manager.createDirectory(at: temp, withIntermediateDirectories: false, attributes: [.posixPermissions: 0o700])
        defer {
            try? manager.removeItem(at: temp)
            try? manager.removeItem(at: lab.sandbox)
        }
        let relative = "MacdroidBridgeBeta.app/Contents/fixture"
        let payload = temp.appendingPathComponent("payload")
        let app = payload.appendingPathComponent("MacdroidBridgeBeta.app")
        let target = payload.appendingPathComponent(relative)
        try manager.createDirectory(at: target.deletingLastPathComponent(), withIntermediateDirectories: true)
        let contents = Data("fixture".utf8)
        try contents.write(to: target)
        let bytes = "0081;00000000;Mountora;"
        precondition(bytes.withCString { setxattr(app.path, "com.apple.quarantine", $0, bytes.utf8.count, 0, 0) } == 0)
        func hash(_ data: Data) -> String { SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined() }
        let manifest = try JSONEncoder().encode(CandidateManifest(label: "quarantine", files: [
            CandidateFile(path: relative, sha256: hash(contents), size: UInt64(contents.count), executable: false)
        ]))
        try manifest.write(to: temp.appendingPathComponent("manifest.json"))
        let state = try lab.install(from: temp, expectedManifest: hash(manifest))
        let installed = lab.activePayload(for: state)!.appendingPathComponent("MacdroidBridgeBeta.app")
        var quarantine = Data(count: 128)
        let length = quarantine.withUnsafeMutableBytes {
            getxattr(installed.path, "com.apple.quarantine", $0.baseAddress, 128, 0, XATTR_NOFOLLOW)
        }
        precondition(length == bytes.utf8.count && quarantine.prefix(length) == Data(bytes.utf8))
        print("Installer keeps quarantine on the staged app before activation")
    }
}
