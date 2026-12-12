import CryptoKit
import Darwin
import Foundation

private enum TestError: Error { case assertion(String) }

private func require(_ result: Bool, _ message: String) throws {
    if !result { throw TestError.assertion(message) }
}

private func expectFailure(_ result: InstallerError, in operation: () throws -> Void) throws {
    do {
        try operation()
        throw TestError.assertion("Operation unexpectedly succeeded")
    } catch let error as InstallerError {
        try require(error == result, "Expected \(result), got \(error)")
    }
}

private func package(at base: URL, label: String, contents: String, executable: Bool = false,
                     path: String = "bin/fixture") throws -> (URL, String) {
    let data = Data(contents.utf8)
    let target = base.appendingPathComponent("payload/bin", isDirectory: true)
    try FileManager.default.createDirectory(at: target, withIntermediateDirectories: true)
    let file = target.appendingPathComponent("fixture")
    try data.write(to: file)
    if executable { try require(chmod(file.path, 0o700) == 0, "Unable to set fixture permissions") }
    let entry = CandidateFile(path: path, sha256: digest(data), size: UInt64(data.count), executable: executable)
    let manifest = try JSONEncoder().encode(CandidateManifest(label: label, files: [entry]))
    try manifest.write(to: base.appendingPathComponent("manifest.json"))
    return (base, digest(manifest))
}

private func digest(_ input: Data) -> String {
    SHA256.hash(data: input).map { String(format: "%02x", $0) }.joined()
}

@main
struct InstallationTests {
    static func main() throws {
        if CommandLine.arguments.count == 3 || CommandLine.arguments.count == 5 {
            try testBuiltPackage()
            print("1 packaged candidate lifecycle check passed")
            return
        }
        try run("Install, upgrade, rollback, uninstall, restore") { lab, temp in
            let first = try package(at: temp.appendingPathComponent("first"), label: "first", contents: "v1")
            let second = try package(at: temp.appendingPathComponent("second"), label: "second", contents: "v2", executable: true)
            let start = try lab.state()
            try require(start == InstallationState(), "An empty target was active")
            let v1 = try lab.install(from: first.0, expectedManifest: first.1)
            try require(v1.active == first.1 && v1.rollback == nil, "Wrong first install")
            let v2 = try lab.install(from: second.0, expectedManifest: second.1)
            try require(v2.active == second.1 && v2.rollback == first.1, "Wrong upgrade")
            let path = lab.activePayload(for: v2)!.appendingPathComponent("bin/fixture")
            try require((try String(contentsOf: path, encoding: .utf8)) == "v2", "Wrong installed payload")
            try require(FileManager.default.isExecutableFile(atPath: path.path), "Executable mode lost")
            let restored = try lab.rollback()
            try require(restored.active == first.1, "Rollback did not restore v1")
            let removed = try lab.uninstall()
            try require(removed == InstallationState(active: nil, rollback: first.1), "Uninstall still active")
            let uninstalled = try lab.uninstall()
            try require(uninstalled == removed, "Repeated uninstall changed recovery")
            let reinstated = try lab.rollback()
            try require(reinstated.active == first.1, "Uninstall was not recoverable")
        }
        try run("Corrupt upgrade preserves active candidate") { lab, temp in
            let first = try package(at: temp.appendingPathComponent("first"), label: "first", contents: "initial")
            let stable = try lab.install(from: first.0, expectedManifest: first.1)
            let changed = try package(at: temp.appendingPathComponent("second"), label: "second", contents: "second")
            try Data("forged".utf8).write(to: changed.0.appendingPathComponent("payload/bin/fixture"))
            try expectFailure(.verificationFailed) {
                try lab.install(from: changed.0, expectedManifest: changed.1)
            }
            let actual = try lab.state()
            try require(stable == actual, "Failed install changed active state")
            let releases = try FileManager.default.contentsOfDirectory(
                atPath: lab.sandbox.appendingPathComponent("releases").path)
            try require(releases == [first.1], "Failed install left staging behind")
        }
        try run("Corrupt rollback preserves current state") { lab, temp in
            let first = try package(at: temp.appendingPathComponent("first"), label: "first", contents: "first")
            let second = try package(at: temp.appendingPathComponent("second"), label: "second", contents: "second")
            let v1 = try lab.install(from: first.0, expectedManifest: first.1)
            let backup = lab.activePayload(for: v1)!.appendingPathComponent("bin/fixture")
            let stable = try lab.install(from: second.0, expectedManifest: second.1)
            try Data("other".utf8).write(to: backup)
            try expectFailure(.verificationFailed) { try lab.rollback() }
            let actual = try lab.state()
            try require(stable == actual, "Failed rollback changed active install")
        }
        try run("Reject wrong pin, unexpected file, symlink, and traversal") { lab, temp in
            let first = try package(at: temp.appendingPathComponent("first"), label: "first", contents: "first")
            try expectFailure(.verificationFailed) {
                try lab.install(from: first.0, expectedManifest: String(repeating: "0", count: 64))
            }
            let unexpected = first.0.appendingPathComponent("payload/surprise")
            try Data().write(to: unexpected)
            try expectFailure(.verificationFailed) { try lab.install(from: first.0, expectedManifest: first.1) }
            try FileManager.default.removeItem(at: unexpected)
            let real = first.0.appendingPathComponent("payload/bin/fixture")
            try FileManager.default.moveItem(at: real, to: temp.appendingPathComponent("moved"))
            try FileManager.default.createSymbolicLink(at: real, withDestinationURL: temp.appendingPathComponent("moved"))
            try expectFailure(.verificationFailed) { try lab.install(from: first.0, expectedManifest: first.1) }
            let traversing = try package(at: temp.appendingPathComponent("traversal"), label: "bad",
                                         contents: "first", path: "../../fixture")
            try expectFailure(.invalidManifest) { try lab.install(from: traversing.0, expectedManifest: traversing.1) }
        }
        try run("Refuse symlink sandbox") { lab, temp in
            try FileManager.default.createSymbolicLink(at: lab.sandbox, withDestinationURL: temp)
            try expectFailure(.unsafeTarget) { _ = try lab.state() }
            let remaining = try FileManager.default.contentsOfDirectory(atPath: temp.path)
            try require(remaining.isEmpty, "Installer changed redirected target")
        }
        try run("Refuse concurrent transaction") { lab, _ in
            _ = try lab.state()
            let directory = open(lab.sandbox.path, O_RDONLY | O_DIRECTORY)
            try require(directory >= 0, "Could not open lab")
            defer { close(directory) }
            try require(flock(directory, LOCK_EX | LOCK_NB) == 0, "Could not acquire test lock")
            try expectFailure(.busy) { _ = try lab.state() }
        }
        try run("Ignore interrupted staging and activate only a verified release") { lab, temp in
            let one = try package(at: temp.appendingPathComponent("first"), label: "first", contents: "first")
            let two = try package(at: temp.appendingPathComponent("second"), label: "second", contents: "second")
            let initial = try lab.install(from: one.0, expectedManifest: one.1)
            let orphan = lab.sandbox.appendingPathComponent("releases/.staging-orphan")
            try FileManager.default.createDirectory(at: orphan, withIntermediateDirectories: false)
            try Data("incomplete".utf8).write(to: orphan.appendingPathComponent("manifest.json"))
            let untouched = try lab.state()
            try require(initial == untouched, "Orphan staging changed state")
            let upgraded = try lab.install(from: two.0, expectedManifest: two.1)
            try require(upgraded.active == two.1 && upgraded.rollback == one.1, "Staging affected upgrade")
        }
        try run("Reject widened permissions before using a retained release") { lab, temp in
            let first = try package(at: temp.appendingPathComponent("first"), label: "first", contents: "first")
            let second = try package(at: temp.appendingPathComponent("second"), label: "second", contents: "second")
            let installed = try lab.install(from: first.0, expectedManifest: first.1)
            let backup = lab.activePayload(for: installed)!.appendingPathComponent("bin/fixture")
            let stable = try lab.install(from: second.0, expectedManifest: second.1)
            try require(chmod(backup.path, 0o644) == 0, "Cannot widen fixture permissions")
            try expectFailure(.verificationFailed) { try lab.rollback() }
            try require(try lab.state() == stable, "Rejected rollback changed active state")
        }
        print("8 isolated installer tests passed")
    }

    private static func testBuiltPackage() throws {
        try run("Built installer payload install, deactivation and rollback") { lab, _ in
            let url = URL(fileURLWithPath: CommandLine.arguments[1])
            let pin = CommandLine.arguments[2]
            try expectFailure(.noActiveCandidate) { _ = try lab.verifiedActiveApplication() }
            let installed = try lab.install(from: url, expectedManifest: pin)
            try require(installed.active == pin, "Inventory pin not activated")
            if CommandLine.arguments.count == 5 {
                let upgrade = URL(fileURLWithPath: CommandLine.arguments[3])
                let upgradePin = CommandLine.arguments[4]
                let upgraded = try lab.install(from: upgrade, expectedManifest: upgradePin)
                try require(upgradePin != pin && upgraded.active == upgradePin && upgraded.rollback == pin,
                            "Upgrade did not retain the previous package")
                let upgradedApp = try lab.verifiedActiveApplication()
                try require(upgradedApp.path.contains(upgradePin), "Wrong application was verified after upgrade")
                let previous = try lab.rollback()
                try require(previous.active == pin && previous.rollback == upgradePin,
                            "Rollback did not restore the exact previous package")
            }
            let uninstalled = try lab.uninstall()
            try require(uninstalled.active == nil, "Candidate was not deactivated")
            let rolledBack = try lab.rollback()
            try require(rolledBack.active == pin, "Exact installed candidate was not recovered")
            let application = try lab.verifiedActiveApplication()
            let backend = Bundle(url: application)?.object(forInfoDictionaryKey: "USBBackendKind") as? String
            if backend == "offline-mock" {
                try verifyInstalledPersonalApp(application)
            } else if backend == "personal-usb" {
                try verifyInstalledReleaseAgent(application)
            } else {
                let worker = application.appendingPathComponent("Contents/Resources/mock-usb-worker")
                try verifyRestoredMockWorker(worker)
            }
            let executable = application.appendingPathComponent("Contents/MacOS/MacdroidBridgeBeta")
            try require(chmod(executable.path, 0o755) == 0, "Cannot widen app permissions")
            try expectFailure(.verificationFailed) { _ = try lab.verifiedActiveApplication() }
        }
    }

    private static func verifyInstalledReleaseAgent(_ app: URL) throws {
        let agent = Process()
        let output = Pipe()
        agent.executableURL = app.appendingPathComponent("Contents/Resources/MacdroidBridgePersonalAgent")
        agent.arguments = ["--offline-check"]
        agent.standardOutput = output
        try agent.run()
        agent.waitUntilExit()
        let result = String(decoding: output.fileHandleForReading.readDataToEndOfFile(), as: UTF8.self)
        try require(agent.terminationStatus == 0 && result.trimmingCharacters(in: .whitespacesAndNewlines)
                    == "Personal Android USB Agent; no synthetic mode", "Unexpected release agent backend")
    }

    private static func verifyInstalledPersonalApp(_ app: URL) throws {
        for check in ["--offline-automatic-lifecycle", "--offline-mount-check"] {
            let process = Process()
            let exited = DispatchSemaphore(value: 0)
            process.executableURL = app.appendingPathComponent("Contents/MacOS/MacdroidBridgeBeta")
            process.arguments = [check]
            process.terminationHandler = { _ in exited.signal() }
            try process.run()
            guard exited.wait(timeout: .now() + 90) == .success else {
                process.terminate()
                throw TestError.assertion("Installed mock Finder lifecycle timed out")
            }
            try require(process.terminationStatus == 0, "Installed mock Finder lifecycle failed: \(check)")
        }
    }

    private static func verifyRestoredMockWorker(_ worker: URL) throws {
        let process = Process()
        let request = Pipe()
        let response = Pipe()
        let exited = DispatchSemaphore(value: 0)
        process.executableURL = worker
        process.standardInput = request
        process.standardOutput = response
        process.terminationHandler = { _ in exited.signal() }
        try process.run()
        try request.fileHandleForWriting.write(contentsOf: Data("{\"method\":\"hello\"}\n".utf8))
        try request.fileHandleForWriting.close()
        guard exited.wait(timeout: .now() + 5) == .success else {
            process.terminate()
            throw TestError.assertion("Restored mock worker did not exit")
        }
        let bytes = response.fileHandleForReading.readDataToEndOfFile()
        let reply = try JSONSerialization.jsonObject(with: bytes) as? [String: Any]
        try require(process.terminationStatus == 0 && reply?["mock"] as? Bool == true &&
                    reply?["status"] as? Int == 200, "Restored executable did not identify as mock USB")
        print("PASS Restored mock USB worker answered hello")
    }

    private static func run(_ name: String, _ operation: (IsolatedInstallation, URL) throws -> Void) throws {
        let lab = IsolatedInstallation(testSuffix: UUID())
        let temp = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: temp, withIntermediateDirectories: false)
        defer {
            try? FileManager.default.removeItem(at: lab.sandbox)
            try? FileManager.default.removeItem(at: temp)
        }
        try operation(lab, temp)
        print("PASS \(name)")
    }
}
