import AppKit

@main
enum InstallerWindowTests {
    static func main() throws {
        guard CommandLine.arguments.count == 3 else { throw InstallerError.invalidManifest }
        NSApplication.shared.setActivationPolicy(.prohibited)
        let package = URL(fileURLWithPath: CommandLine.arguments[1])
        let pin = CommandLine.arguments[2]
        let installation = IsolatedInstallation(testSuffix: UUID())
        defer { try? FileManager.default.removeItem(at: installation.sandbox) }
        var opened: URL?
        let controller = InstallerWindow(installation: installation, candidate: { (package, pin) },
                                         openApplication: { url, _ in opened = url })
        controller.prepareWindow()
        let elements = descendants(controller.window.contentView!)
        let buttons = elements.compactMap { $0 as? NSButton }
        let install = try button("Install Candidate", in: buttons)
        let uninstall = try button("Uninstall", in: buttons)
        let rollback = try button("Restore Candidate", in: buttons)
        let reveal = try button("Reveal Files", in: buttons)
        let open = try button("Open Menu Bar Beta", in: buttons)

        try require(install.isEnabled && !uninstall.isEnabled && !rollback.isEnabled && !reveal.isEnabled && !open.isEnabled)
        install.performClick(nil)
        try require(try installation.state().active == pin && uninstall.isEnabled && reveal.isEnabled && open.isEnabled)
        try require(install.title == "Verify Candidate" && rollback.title == "Rollback")
        try require(opened == nil)
        open.performClick(nil)
        try require(opened?.lastPathComponent == "MacdroidBridgeBeta.app")
        uninstall.performClick(nil)
        try require(try installation.state().active == nil && !uninstall.isEnabled && rollback.isEnabled && !open.isEnabled)
        try require(rollback.title == "Restore Candidate")
        rollback.performClick(nil)
        try require(try installation.state().active == pin && uninstall.isEnabled && !rollback.isEnabled)
        try require(elements.compactMap { $0 as? NSTextField }.contains {
            $0.stringValue.contains("Verified recovery copy restored.")
        })
        print("1 AppKit control lifecycle test passed")
    }

    private static func descendants(_ view: NSView) -> [NSView] {
        [view] + view.subviews.flatMap { descendants($0) }
    }

    private static func button(_ name: String, in buttons: [NSButton]) throws -> NSButton {
        guard let result = buttons.first(where: { $0.title == name }) else {
            throw InstallerError.invalidManifest
        }
        return result
    }

    private static func require(_ result: Bool) throws {
        guard result else { throw InstallerError.verificationFailed }
    }
}
