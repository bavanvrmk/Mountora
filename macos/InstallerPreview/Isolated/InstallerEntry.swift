import AppKit

@main
enum InstallerEntry {
    static func main() {
        let app = NSApplication.shared
        let controller = InstallerWindow()
        app.delegate = controller
        app.setActivationPolicy(.regular)
        withExtendedLifetime(controller) { app.run() }
    }
}
