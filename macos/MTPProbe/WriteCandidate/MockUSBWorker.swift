import Foundation

@main
enum MockUSBWorker {
    static func main() throws {
        let mode = CommandLine.arguments.dropFirst().first ?? "atomic"
        guard ["atomic", "deny", "reject", "lost-before", "lost-after", "unknown", "unsettled", "wrong-size", "large", "experimental-large", "disk-fixture"].contains(mode) else {
            throw WriteFailure.invalidInput
        }
        let session = MockUSBWriteSession(mode: mode)
        try CandidateWriteWorker.run(session)
    }
}
