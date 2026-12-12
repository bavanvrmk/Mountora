import AppKit

final class InstallerWindow: NSObject, NSApplicationDelegate {
    private let installation: IsolatedInstallation
    private let candidate: () throws -> (URL, String)
    private let openApplication: (URL, @escaping (Error?) -> Void) -> Void
    private(set) var window: NSWindow!
    private let status = NSTextField(wrappingLabelWithString: "")
    private var installButton: NSButton!
    private var uninstallButton: NSButton!
    private var rollbackButton: NSButton!
    private var revealButton: NSButton!
    private var openButton: NSButton!

    init(installation: IsolatedInstallation = IsolatedInstallation(),
         candidate: @escaping () throws -> (URL, String) = {
             guard let resources = Bundle.main.resourceURL,
                   let pin = Bundle.main.object(forInfoDictionaryKey: "CandidateManifestSHA256") as? String else {
                 throw InstallerError.invalidManifest
             }
             return (resources.appendingPathComponent("Candidate"), pin)
         },
         openApplication: @escaping (URL, @escaping (Error?) -> Void) -> Void = { url, completion in
             let expected = url.resolvingSymlinksInPath().standardizedFileURL
             guard let identifier = Bundle(url: url)?.bundleIdentifier else {
                 completion(InstallerError.invalidManifest)
                 return
             }
             let running = NSRunningApplication.runningApplications(withBundleIdentifier: identifier)
             guard running.allSatisfy({ $0.bundleURL?.resolvingSymlinksInPath().standardizedFileURL.path == expected.path })
             else {
                 completion(InstallerError.differentBetaRunning)
                 return
             }
             NSWorkspace.shared.openApplication(at: url, configuration: NSWorkspace.OpenConfiguration()) { application, error in
                 if let error { completion(error) }
                 else if application?.bundleURL?.resolvingSymlinksInPath().standardizedFileURL.path == expected.path {
                     completion(nil)
                 } else {
                     completion(InstallerError.differentBetaRunning)
                 }
             }
         }) {
        self.installation = installation
        self.candidate = candidate
        self.openApplication = openApplication
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        prepareWindow()
        window.center()
        window.makeKeyAndOrderFront(nil)
        NSApplication.shared.activate(ignoringOtherApps: true)
    }

    func prepareWindow() {
        let headline = NSTextField(labelWithString: "Mountora Beta")
        headline.font = .systemFont(ofSize: 22, weight: .semibold)
        let explanation = NSTextField(wrappingLabelWithString:
            Self.installDescription)
        explanation.maximumNumberOfLines = 0
        installButton = NSButton(title: "Install Candidate", target: self, action: #selector(installCandidate))
        installButton.keyEquivalent = "\r"
        uninstallButton = NSButton(title: "Uninstall", target: self, action: #selector(uninstallCandidate))
        rollbackButton = NSButton(title: "Rollback", target: self, action: #selector(rollbackCandidate))
        revealButton = NSButton(title: "Reveal Files", target: self, action: #selector(revealFiles))
        openButton = NSButton(title: "Open Menu Bar Beta", target: self, action: #selector(openCandidate))
        let legalButton = NSButton(title: "Legal Information", target: self, action: #selector(showLegal))
        let activeActions = NSStackView(views: [openButton, revealButton, legalButton])
        let installActions = NSStackView(views: [uninstallButton, rollbackButton, installButton])
        activeActions.spacing = 9
        installActions.spacing = 9
        let content = NSStackView(views: [headline, explanation, NSBox.separator(), status, activeActions, installActions])
        content.orientation = .vertical
        content.alignment = .leading
        content.spacing = 16
        content.edgeInsets = NSEdgeInsets(top: 24, left: 24, bottom: 24, right: 24)
        status.maximumNumberOfLines = 0
        status.setAccessibilityLabel("Candidate installation status")
        content.translatesAutoresizingMaskIntoConstraints = false
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 570, height: 310),
                          styleMask: [.titled, .closable, .miniaturizable], backing: .buffered, defer: false)
        window.title = "Mountora Installer"
        let host = NSView()
        host.addSubview(content)
        NSLayoutConstraint.activate([
            content.leadingAnchor.constraint(equalTo: host.leadingAnchor),
            content.trailingAnchor.constraint(equalTo: host.trailingAnchor),
            content.topAnchor.constraint(equalTo: host.topAnchor),
            explanation.widthAnchor.constraint(equalTo: content.widthAnchor, constant: -48),
            status.widthAnchor.constraint(equalTo: explanation.widthAnchor),
        ])
        window.contentView = host
        window.defaultButtonCell = installButton.cell as? NSButtonCell
        window.initialFirstResponder = installButton
        refresh()
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    private static let installDescription: String = {
        #if PERSONAL_USE
        return "Installs Mountora for this Mac account. The app and installer are ad hoc signed. Apple has not notarized it. Keep macOS protections enabled."
        #else
        return "Stages the ad hoc-signed test candidate in a private temporary directory. Apple has not notarized it."
        #endif
    }()

    @objc private func showLegal() {
        guard let resources = Bundle.main.resourceURL else { return }
        let page = resources.appendingPathComponent(
            "Candidate/payload/MacdroidBridgeBeta.app/Contents/Resources/Legal/index.html"
        )
        NSWorkspace.shared.open(page)
    }

    @objc private func installCandidate() {
        changeInstallation {
            let (package, pin) = try candidate()
            let previous = try installation.state().active
            try installation.install(from: package, expectedManifest: pin)
            if previous == pin { return "Installed candidate verified." }
            if previous != nil { return "Candidate upgraded. The previous version is available for rollback." }
            return "Mountora installed for this Mac account."
        }
    }

    @objc private func uninstallCandidate() {
        changeInstallation {
            try installation.uninstall()
            return "Candidate deactivated. A recovery copy is available."
        }
    }

    @objc private func rollbackCandidate() {
        changeInstallation {
            try installation.rollback()
            return "Verified recovery copy restored."
        }
    }

    @objc private func revealFiles() {
        guard let state = try? installation.state(), let files = installation.activePayload(for: state) else { return }
        NSWorkspace.shared.activateFileViewerSelecting([files])
    }

    @objc private func openCandidate() {
        do {
            let app = try installation.verifiedActiveApplication()
            openApplication(app) { [weak self] error in
                guard let error else { return }
                DispatchQueue.main.async { self?.present(error) }
            }
        } catch {
            present(error)
        }
    }

    private func changeInstallation(_ change: () throws -> String) {
        do {
            #if MOUNTORA_INSTALL_INTERLOCK
            let connectionLease: FileHandle
            do { connectionLease = try FinderUSBLease.retain() }
            catch { throw InstallerError.finderSessionActive }
            defer { try? connectionLease.close() }
            #endif
            try refresh(message: change())
        } catch {
            present(error)
        }
    }

    private func present(_ error: Error) {
        refresh(message: error.localizedDescription)
        NSAlert(error: error).beginSheetModal(for: window)
    }

    private func refresh(message: String? = nil) {
        do {
            let state = try installation.state()
            let active = state.active.map { "Active candidate: " + $0.prefix(12) } ?? "No active candidate."
            let pin = (try? candidate())?.1
            status.stringValue = [message, active].compactMap { $0 }.joined(separator: "\n")
            if let current = state.active {
                installButton.title = current == pin ? "Verify Candidate" : "Upgrade Candidate"
            } else {
                installButton.title = "Install Candidate"
            }
            installButton.isEnabled = pin != nil
            uninstallButton.isEnabled = state.active != nil
            revealButton.isEnabled = state.active != nil
            openButton.isEnabled = state.active != nil
            rollbackButton.isEnabled = state.rollback != nil
            rollbackButton.title = state.active == nil ? "Restore Candidate" : "Rollback"
        } catch {
            status.stringValue = message ?? error.localizedDescription
            installButton.isEnabled = false
            uninstallButton.isEnabled = false
            revealButton.isEnabled = false
            openButton.isEnabled = false
            rollbackButton.isEnabled = false
        }
    }
}

private extension NSBox {
    static func separator() -> NSBox {
        let box = NSBox()
        box.boxType = .separator
        return box
    }
}
