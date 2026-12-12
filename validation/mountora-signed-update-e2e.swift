import Foundation
import Darwin

private final class ReleaseFixture: URLProtocol, @unchecked Sendable {
    enum Failure { case none, tamperManifest, badSignature, corruptArchive, interruptedDownload, withdrawn }
    nonisolated(unsafe) static var failure = Failure.none
    nonisolated(unsafe) static var list = Data()
    nonisolated(unsafe) static var release = Data()
    nonisolated(unsafe) static var files: [String: Data] = [:]

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func stopLoading() {}

    override func startLoading() {
        let url = request.url!
        let name = url.lastPathComponent
        var data = Self.files[name]
        if url.host == "api.github.com" {
            data = name == "releases" ? Self.list : (Self.failure == .withdrawn ? nil : Self.release)
        }
        if var body = data, !body.isEmpty {
            switch (name, Self.failure) {
            case (MountoraUpdater.manifestName, .tamperManifest), (MountoraUpdater.signatureName, .badSignature),
                 (MountoraUpdater.installerName, .corruptArchive): body[0] ^= 1
            default: break
            }
            client?.urlProtocol(self, didReceive: HTTPURLResponse(url: url, statusCode: 200,
                httpVersion: "HTTP/1.1", headerFields: ["Content-Length": String(body.count)])!, cacheStoragePolicy: .notAllowed)
            if name == MountoraUpdater.installerName && Self.failure == .interruptedDownload {
                client?.urlProtocol(self, didLoad: Data(body.prefix(4096)))
                client?.urlProtocol(self, didFailWithError: URLError(.networkConnectionLost))
                return
            }
            for start in stride(from: 0, to: body.count, by: 65536) {
                client?.urlProtocol(self, didLoad: Data(body[start..<min(start + 65536, body.count)]))
            }
        } else {
            client?.urlProtocol(self, didReceive: HTTPURLResponse(url: url, statusCode: 404,
                httpVersion: "HTTP/1.1", headerFields: nil)!, cacheStoragePolicy: .notAllowed)
        }
        client?.urlProtocolDidFinishLoading(self)
    }
}

@main enum SignedUpdateAcceptance {
    static func run(_ binary: URL, _ arguments: [String], environment: [String: String] = [:]) throws -> (Int32, String) {
        let process = Process()
        let output = Pipe()
        process.executableURL = binary
        process.arguments = arguments
        process.environment = ProcessInfo.processInfo.environment.merging(environment) { _, new in new }
        process.standardOutput = output
        try process.run()
        let data = output.fileHandleForReading.readDataToEndOfFile()
        process.waitUntilExit()
        return (process.terminationStatus, String(decoding: data, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines))
    }

    static func main() async throws {
        let args = CommandLine.arguments
        if args.count == 5 && args[1] == "interrupt" {
            let lab = IsolatedInstallation(testSuffix: UUID(uuidString: args[2])!)
            try lab.install(from: URL(fileURLWithPath: args[3]), expectedManifest: args[4])
            fatalError("Expected the isolated installer to terminate before activation")
        }
        precondition(args.count == 8)
        func path(_ i: Int) -> URL { URL(fileURLWithPath: args[i]) }
        let oldPackage = path(1)
        let oldPin = args[2]
        let archive = path(3)
        let resources = path(4)
        let manifestData = try Data(contentsOf: path(5))
        let manifest = try JSONDecoder().decode(MountoraUpdateManifest.self, from: manifestData)
        let key = try Data(contentsOf: resources.appendingPathComponent("MountoraUpdatePublicKey"))
        ReleaseFixture.files = [MountoraUpdater.installerName: try Data(contentsOf: archive),
            MountoraUpdater.manifestName: manifestData, MountoraUpdater.signatureName: try Data(contentsOf: path(6))]
        let assets = ReleaseFixture.files.sorted(by: { $0.key < $1.key }).enumerated().map { index, asset in
            ["name": asset.key, "id": asset.key == MountoraUpdater.installerName ? manifest.assetID : Int64(800 + index),
             "size": asset.value.count, "browser_download_url": "\(MountoraUpdater.repository)/releases/download/\(manifest.tag)/\(asset.key)"] as [String: Any]
        }
        let object: [String: Any] = ["tag_name": manifest.tag, "id": manifest.releaseID, "draft": false,
                                     "prerelease": true, "body": "Isolated acceptance fixture", "assets": assets]
        ReleaseFixture.release = try JSONSerialization.data(withJSONObject: object)
        ReleaseFixture.list = try JSONSerialization.data(withJSONObject: [object])
        var client = MountoraUpdater(publicKey: key, includeBetas: true)
        client.protocolClasses = [ReleaseFixture.self]
        let oldVersion = MountoraVersion("0.2.4", build: "7")!
        for fault: ReleaseFixture.Failure in [.tamperManifest, .badSignature] {
            ReleaseFixture.failure = fault
            guard case .manual = try await client.check(installed: oldVersion) else { fatalError("Untrusted metadata accepted") }
        }
        ReleaseFixture.failure = .none
        guard case .verified(let offer) = try await client.check(installed: oldVersion),
              case .current = try await client.check(installed: MountoraVersion("0.2.5", build: "8")!),
              case .current = try await client.check(installed: MountoraVersion("0.2.6", build: "9")!)
        else { fatalError("Version floor failed") }
        for fault: ReleaseFixture.Failure in [.corruptArchive, .interruptedDownload] {
            ReleaseFixture.failure = fault
            do { _ = try await client.download(offer, resources: resources); fatalError("Invalid download accepted") }
            catch { }
        }
        ReleaseFixture.failure = .withdrawn
        do { try await client.checkStillPublished(offer); fatalError("Withdrawn release accepted") }
        catch { }
        ReleaseFixture.failure = .none
        let installer = try await client.download(offer, resources: resources)
        defer { try? FileManager.default.removeItem(at: installer.deletingLastPathComponent()) }
        try await client.checkStillPublished(offer)
        let candidate = installer.appendingPathComponent("Contents/Resources/Candidate")
        let pin = Bundle(url: installer)!.object(forInfoDictionaryKey: "CandidateManifestSHA256") as! String

        let id = UUID()
        let lab = IsolatedInstallation(testSuffix: id)
        defer { try? FileManager.default.removeItem(at: lab.sandbox) }
        let original = try lab.install(from: oldPackage, expectedManifest: oldPin)
        let selfBinary = URL(fileURLWithPath: args[0])
        let interrupted = try run(selfBinary, ["interrupt", id.uuidString, candidate.path, pin],
                                  environment: ["MOUNTORA_TEST_INTERRUPT_BEFORE_ACTIVATION": "1"])
        let afterInterruption = try lab.state()
        precondition(interrupted.0 == 77 && afterInterruption == original)
        let upgraded = try lab.install(from: candidate, expectedManifest: pin)
        precondition(upgraded.active == pin && upgraded.rollback == oldPin)
        let app = try lab.verifiedActiveApplication()
        precondition(getxattr(app.path, "com.apple.quarantine", nil, 0, 0, XATTR_NOFOLLOW) > 0)
        // The installed copy remains quarantined. Exercise startup using the
        // identical local build, which has never been a download.
        let localBuild = resources.deletingLastPathComponent().deletingLastPathComponent()
        let installedIdentity = MountoraUpdater.codeIdentity(app)
        precondition(installedIdentity != nil && installedIdentity == MountoraUpdater.codeIdentity(localBuild))
        let relaunched = try run(localBuild.appendingPathComponent("Contents/MacOS/MacdroidBridgeBeta"), ["--offline-updater-check"])
        precondition(relaunched.0 == 0 && relaunched.1 == "0.2.5 8 " + args[7])
        let rolledBack = try lab.rollback()
        precondition(rolledBack.active == oldPin && rolledBack.rollback == pin)
        let restored = try lab.verifiedActiveApplication()
        precondition(Bundle(url: restored)?.object(forInfoDictionaryKey: "CFBundleVersion") as? String == "7")
        let restoredProbe = try run(restored.appendingPathComponent("Contents/Resources/MacdroidBridgePersonalAgent"), ["--offline-check"])
        precondition(restoredProbe.0 == 0)
        print("Signed update: verified download, interrupted activation recovery, quarantined upgrade, identical build 8 offline startup and build 7 rollback passed")
    }
}
