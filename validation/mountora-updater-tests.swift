import CryptoKit
import Foundation

@main
enum MountoraUpdateTests {
    static func main() throws {
        func reject(_ action: () throws -> Void) {
            do { try action(); preconditionFailure("Accepted unsafe update input") }
            catch { }
        }
        let v7 = MountoraVersion("0.2.4", build: "7")!
        precondition(MountoraVersion("0.2.4", build: "10")!.canUpgrade(v7))
        precondition(MountoraVersion("0.2.10", build: "11")!.canUpgrade(v7))
        precondition(!MountoraVersion("0.3.0", build: "6")!.canUpgrade(v7))
        precondition(!MountoraVersion("0.2.3", build: "8")!.canUpgrade(v7))
        precondition(!v7.canUpgrade(v7))
        precondition(MountoraVersion("0.2.-3", build: "8") == nil)
        precondition(MountoraVersion("0.2.04", build: "8") == nil)

        let beta2 = MountoraRelease(id: 479656199, tag_name: "v0.1.0-beta.2", draft: false,
                                    prerelease: true, body: nil, assets: [])
        precondition(beta2.legacyVersion == v7)
        let impostor = MountoraRelease(id: 20, tag_name: beta2.tag_name, draft: false,
                                       prerelease: true, body: nil, assets: [])
        precondition(impostor.legacyVersion == nil)
        let installed = MountoraVersion("0.2.5", build: "8")!
        for (version, build) in [("0.2.4","7"), ("0.2.5","8"), ("0.2.6","7"), ("0.2.4","9")] {
            let result = try MountoraUpdater.presentationFixture(installed: installed, version: version, build: build)
            precondition(MountoraUpdatePresentation(result).title == "You're up to date!")
        }
        let new = try MountoraUpdater.presentationFixture(installed: installed, version: "0.2.6", build: "9")
        let presentation = MountoraUpdatePresentation(new)
        precondition(presentation.buttons == ["Upgrade Now", "Later"])
        precondition(presentation.message.contains("Release highlights\nVerified notes with a checksum.\nRead the guide."))
        precondition(!presentation.message.contains("https://example.org"))

        let tag = "v0.1.0-beta.3"
        let file = MountoraRelease.Asset(id: 94, name: MountoraUpdater.installerName, size: 100,
            browser_download_url: MountoraUpdater.repository + "/releases/download/" + tag + "/" + MountoraUpdater.installerName)
        let release = MountoraRelease(id: 1001, tag_name: tag, draft: false, prerelease: true, body: nil, assets: [file])
        let signed = MountoraUpdateManifest(schema: 1, repository: MountoraUpdater.slug, releaseID: 1001,
            tag: tag, channel: "beta", version: "0.2.5", build: "8", architecture: "arm64", minimumMacOSMajor: 26,
            assetID: 94, asset: file.name, size: 100, sha256: String(repeating: "a", count: 64))
        let bytes = try JSONEncoder().encode(signed)
        let key = Curve25519.Signing.PrivateKey()
        let signature = try key.signature(for: bytes)
        let publicKey = key.publicKey.rawRepresentation
        let verified = try MountoraUpdateManifest.verify(bytes, signature: signature, key: publicKey, release: release, macOSMajor: 26)
        precondition(verified == signed)
        reject { _ = try MountoraUpdateManifest.verify(bytes + Data([32]), signature: signature, key: publicKey, release: release, macOSMajor: 26) }
        reject { _ = try MountoraUpdateManifest.verify(bytes, signature: Data(), key: publicKey, release: release, macOSMajor: 26) }
        reject { _ = try MountoraUpdateManifest.verify(bytes, signature: signature, key: Data(), release: release, macOSMajor: 26) }
        reject { _ = try MountoraUpdateManifest.verify(bytes, signature: signature, key: Curve25519.Signing.PrivateKey().publicKey.rawRepresentation, release: release, macOSMajor: 26) }
        reject { _ = try MountoraUpdateManifest.verify(bytes, signature: signature, key: publicKey, release: release, macOSMajor: 25) }
        let changedRelease = MountoraRelease(id: 1002, tag_name: tag, draft: false, prerelease: true, body: nil, assets: [file])
        reject { _ = try MountoraUpdateManifest.verify(bytes, signature: signature, key: publicKey, release: changedRelease, macOSMajor: 26) }
        let withdrawn = MountoraRelease(id: 1001, tag_name: tag, draft: false, prerelease: true, body: nil, assets: [])
        reject { _ = try MountoraUpdateManifest.verify(bytes, signature: signature, key: publicKey, release: withdrawn, macOSMajor: 26) }
        for (id, size, url) in [(95, 100, file.browser_download_url), (94, 101, file.browser_download_url), (94, 100, "https://example.org/Mountora-Beta-Installer.zip")] {
            let replacement = MountoraRelease.Asset(id: Int64(id), name: file.name, size: size, browser_download_url: url)
            let current = MountoraRelease(id: 1001, tag_name: tag, draft: false, prerelease: true, body: nil, assets: [replacement])
            reject { _ = try MountoraUpdateManifest.verify(bytes, signature: signature, key: publicKey, release: current, macOSMajor: 26) }
        }
        precondition(!MountoraFetch.allowed(URL(string: "https://github.com.example.org/a"), asset: true))
        precondition(!MountoraFetch.allowed(URL(string: "http://github.com/a"), asset: true))
        precondition(!MountoraFetch.allowed(URL(string: "https://github.com:8443/a"), asset: true))
        precondition(!MountoraFetch.allowed(URL(string: "https://user@github.com/a"), asset: true))
        precondition(!MountoraFetch.allowed(URL(string: "https://github.com/a"), asset: false))
        precondition(MountoraFetch.allowed(URL(string: "https://release-assets.githubusercontent.com/a"), asset: true))
        let tmp = try MountoraUpdater.privateDirectory()
        defer { try? FileManager.default.removeItem(at: tmp) }
        let filePath = tmp.appendingPathComponent("asset")
        try Data("abc".utf8).write(to: filePath)
        let digest = try MountoraUpdater.sha256(filePath)
        precondition(digest == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")
        let download = tmp.appendingPathComponent("partial")
        precondition(FileManager.default.createFile(atPath: download.path, contents: nil))
        var complete = false
        let delegate = try MountoraFetch(file: FileHandle(forWritingTo: download), limit: 3, isAsset: true) {
            if case .failure = $0 { complete = true }
        }
        let session = URLSession(configuration: .ephemeral)
        let task = session.dataTask(with: URL(string: "https://github.com/")!)
        delegate.urlSession(session, dataTask: task, didReceive: Data([1, 2]))
        delegate.urlSession(session, dataTask: task, didReceive: Data([3, 4]))
        delegate.urlSession(session, task: task, didCompleteWithError: URLError(.cancelled))
        let partial = try Data(contentsOf: download)
        precondition(complete && partial == Data([1,2]))
        print("Updater version, channel, Ed25519, withdrawal, asset identity, HTTPS, digest and partial download checks passed")
    }
}
