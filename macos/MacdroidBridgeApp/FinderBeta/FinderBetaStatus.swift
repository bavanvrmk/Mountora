import AppKit
import Darwin
import Foundation

struct FinderBetaStatus: Decodable {
    enum State: String, Decodable {
        case ready, sleep, closed
        case uncertainWrite = "uncertain-write"
        case phoneLocked = "phone-locked"
        case modeChanged = "usb-mode-changed"
        case usbLost = "usb-lost"
        case workerExited = "worker-exited"
    }

    let state: State
    let sentToFinder: UInt64
    let uploadForwarded: UInt64?
    let uploadSize: UInt64?
    let pendingEmpty: Bool?
    let deviceName: String?
    let deviceModel: String?
    let usbBitsPerSecond: UInt64?
    let writable: Bool?
    let refreshDirectory: [String]?
    struct Storage: Decodable, Equatable {
        let name: String
        let primary: Bool
        let total: UInt64?
        let free: UInt64?

        var detail: String {
            guard let total, let free, free <= total else { return "Capacity unknown" }
            return "\(FinderBetaStatus.bytes(total - free)) used · \(FinderBetaStatus.bytes(free)) available of \(FinderBetaStatus.bytes(total))"
        }
    }
    let volumes: [Storage]?

    init(state: State) {
        self.state = state
        sentToFinder = 0
        uploadForwarded = nil
        uploadSize = nil
        pendingEmpty = nil
        deviceName = nil
        deviceModel = nil
        usbBitsPerSecond = nil
        writable = nil
        refreshDirectory = nil
        volumes = nil
    }

    var title: String {
        switch state {
        case .ready:
            let mode = writable == false ? "Read-only" : "Read–write"
            let name = deviceName ?? "Finder volume"
            let label = deviceModel.map { name.localizedCaseInsensitiveContains($0) ? name : "\(name) (\($0))" } ?? name
            let title = "\(label) · \(mode)"
            guard let rate = usbBitsPerSecond, rate >= 1_000_000 else { return title }
            return title + " · USB \(rate / 1_000_000) Mb/s"
        case .uncertainWrite: return "Transfer outcome uncertain"
        case .sleep: return "Session stopped for sleep"
        case .phoneLocked: return "Phone locked · Connection stopped"
        case .modeChanged: return "USB mode changed · Connection stopped"
        case .usbLost: return "USB disconnected"
        case .workerExited: return "Transfer service unavailable"
        case .closed: return "Session ended"
        }
    }

    var transfer: String? {
        guard state == .ready else { return nil }
        if let sent = uploadForwarded, let total = uploadSize, total > 0, sent <= total {
            if sent == total { return "Upload data forwarded · Verifying" }
            return "Forwarded to worker: \(Self.bytes(sent)) of \(Self.bytes(total))"
        }
        if pendingEmpty == true { return "Empty Finder file pending · Keep the original on your Mac" }
        return sentToFinder == 0 ? nil : "Sent to Finder this session: \(Self.bytes(sentToFinder))"
    }

    func recovery(guarded: Bool) -> String {
        if !guarded { return "Eject the synthetic volume. Manual Retry starts a new local session after cleanup." }
        switch state {
        case .uncertainWrite:
            return "Eject the Finder volume if present. Unplug the Android device and wait for clearance before reconnecting. Check the source and destination files before copying again."
        case .phoneLocked, .modeChanged, .usbLost:
            return "Eject the previous Finder volume. Reconnect only after clearance, unlock the Android device, select File Transfer, and allow data access if prompted."
        default:
            return "Eject the Finder volume and wait for the previous session to close. A new guarded connection requires separate authorization."
        }
    }

    private static func bytes(_ count: UInt64) -> String {
        ByteCountFormatter.string(fromByteCount: Int64(clamping: count), countStyle: .file)
    }
}

enum FinderBetaAppearance: String, CaseIterable {
    case system = "System"
    case light = "Light"
    case dark = "Dark"

    var appearance: NSAppearance? {
        switch self {
        case .system: return nil
        case .light: return NSAppearance(named: .aqua)
        case .dark: return NSAppearance(named: .darkAqua)
        }
    }
}

final class FinderBetaExclusiveLease {
    static var root: URL {
        let system = FileManager.default.temporaryDirectory.resolvingSymlinksInPath()
        #if PERSONAL_AGENT_TEST
        if let sandbox = ProcessInfo.processInfo.environment["MACDROIDBRIDGE_OFFLINE_MOUNT_ROOT"] {
            let directory = URL(fileURLWithPath: sandbox, isDirectory: true).resolvingSymlinksInPath()
            var info = stat()
            if directory.deletingLastPathComponent().path == system.path,
               directory.lastPathComponent.hasPrefix("m14-finder-"),
               lstat(directory.path, &info) == 0, info.st_uid == geteuid(),
               info.st_mode & S_IFMT == S_IFDIR, info.st_mode & 0o777 == 0o700 {
                return directory
            }
        }
        #endif
        return system
    }
    static func lockURL() throws -> URL {
        guard let path = FinderUSBLease.path() else { throw FinderBetaError.invalidSession }
        return URL(fileURLWithPath: path, isDirectory: false)
    }

    private let fd: Int32

    // The personal Python service receives the read-only lease as its unused
    // stderr descriptor and passes a duplicate to the native USB worker.
    var workerLease: FileHandle { FileHandle(fileDescriptor: fd, closeOnDealloc: false) }

    init() throws {
        let path = try Self.lockURL().path
        guard let opened = FinderUSBLease.acquire(at: path) else { throw FinderBetaError.sessionBusy }
        fd = opened
    }

    deinit { close(fd) }
}

struct FinderBetaMountRecord: Codable, Equatable {
    static let name = ".finder-beta-owner"
    let port: Int
    var host: String? = nil
    let directoryDevice: Int32
    let directoryInode: UInt64
    let firstID: Int32
    let secondID: Int32
    let mountpointDevice: Int32
    let mountpointInode: UInt64

    static func read(from directory: URL) -> Self? {
        let path = directory.appendingPathComponent(name).path
        let fd = open(path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
        guard fd >= 0 else { return nil }
        let file = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
        var info = stat()
        guard fstat(fd, &info) == 0, info.st_uid == geteuid(), info.st_nlink == 1,
              info.st_mode & S_IFMT == S_IFREG, info.st_mode & 0o777 == 0o600,
              (1...1024).contains(info.st_size),
              let raw = try? file.read(upToCount: 1025), raw.count == info.st_size
        else { return nil }
        return try? JSONDecoder().decode(Self.self, from: raw)
    }

    func write(to directory: URL) throws {
        let path = directory.appendingPathComponent(Self.name).path
        let fd = open(path, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0o600)
        guard fd >= 0 else { throw FinderBetaError.invalidSession }
        let file = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
        do {
            try file.write(contentsOf: JSONEncoder().encode(self))
            try file.synchronize()
            let dir = open(directory.path, O_RDONLY | O_NOFOLLOW | O_DIRECTORY | O_CLOEXEC)
            guard dir >= 0 else { throw FinderBetaError.invalidSession }
            defer { close(dir) }
            guard fsync(dir) == 0 else { throw FinderBetaError.invalidSession }
        } catch {
            _ = unlink(path)
            throw error
        }
    }
}
