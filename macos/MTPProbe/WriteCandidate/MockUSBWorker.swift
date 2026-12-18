import Foundation

@main
enum MockUSBWorker {
    static func main() throws {
        let mode = CommandLine.arguments.dropFirst().first ?? "atomic"
        if mode == "verify-source-guard" {
            // Exercise the real command encoder with a session advertising all
            // three operations but lacking the mock-only mutation exception.
            let session = MockUSBWriteSession(mode: "deny", fixtureMutations: false)
            let transport = FramedWriteTransport(session: session)
            for operation in [WriteCommand.delete, .move, .setProperty] {
                do {
                    _ = try transport.command(operation, [2], data: nil, generation: session.generation)
                    throw WriteFailure.conflict
                } catch WriteFailure.readOnly { }
            }
            guard session.operationsSeen.isEmpty, session.maxPacket == 0 else { throw WriteFailure.conflict }
            return
        }
        guard ["atomic", "deny", "reject", "lost-before", "lost-after", "unknown", "unsettled", "wrong-size", "large", "experimental-large", "disk-fixture"].contains(mode) else {
            throw WriteFailure.invalidInput
        }
        let session = MockUSBWriteSession(mode: mode)
        try CandidateWriteWorker.run(session)
    }
}
