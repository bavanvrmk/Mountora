"""Build a user-mode GUI installer for an offline candidate archive."""
import hashlib
import json
import os
import plistlib
import re
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile

EXECUTABLE = "MacdroidBridgeCandidateInstaller"
TOTAL_LIMIT = 128 * 1024 * 1024
VALID_COMPONENT = re.compile(r"[A-Za-z0-9_.-]+")
PRIVATE_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".p8", ".pk8", ".pkcs8", ".jks", ".keystore", ".kdbx")
PRIVATE_COMPONENTS = {".git", ".ssh", ".gnupg", "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519"}


def private_component(part):
    name = part.casefold()
    return name in PRIVATE_COMPONENTS or name == ".env" or name.startswith(".env.") or name.endswith(PRIVATE_SUFFIXES)


def stage_payload(archive, candidate):
    payload = candidate / "payload"
    payload.mkdir(parents=True)
    files = []
    total = 0
    paths = set()
    with tarfile.open(archive, "r:*") as source:
        for count, member in enumerate(source, start=1):
            path = member.name.removeprefix("./").rstrip("/")
            if count > 512:
                raise ValueError("Archive contains too many entries")
            if member.isdir() and path in {"", "."}:
                continue
            parts = path.split("/")
            if any(private_component(part) for part in parts):
                raise ValueError("Candidate contains a private configuration or signing path")
            if (len(path) > 512 or any(part in {".", ".."} or part.startswith("._") or not VALID_COMPONENT.fullmatch(part) for part in parts)
                    or path.casefold() in paths):
                raise ValueError(f"Unsafe candidate entry {path!r}")
            paths.add(path.casefold())
            if member.isdir():
                continue
            if not member.isfile() or len(files) >= 128:
                raise ValueError(f"Unsafe candidate entry {path!r}")
            total += member.size
            if member.size < 0 or total > TOTAL_LIMIT:
                raise ValueError("Archive exceeds the isolated installer's payload limit")
            output = payload.joinpath(*parts)
            output.parent.mkdir(parents=True, exist_ok=True)
            executable = bool(member.mode & stat.S_IXUSR)
            mode = 0o700 if executable else 0o600
            digest = hashlib.sha256()
            count = 0
            with source.extractfile(member) as original, output.open("xb") as copy:
                while chunk := original.read(65_536):
                    digest.update(chunk)
                    count += len(chunk)
                    copy.write(chunk)
            if count != member.size:
                raise ValueError("Archive member is incomplete")
            output.chmod(mode)
            files.append(dict(path=path, sha256=digest.hexdigest(), size=count, executable=executable))
    if not files:
        raise ValueError("Empty candidate archive")
    manifest = json.dumps(dict(label="Mountora Finder beta",
                               files=sorted(files, key=lambda item: item["path"])),
                          sort_keys=True, separators=(",", ":")).encode()
    if len(manifest) > 65_536:
        raise ValueError("Candidate manifest exceeds its limit")
    (candidate / "manifest.json").write_bytes(manifest)
    return hashlib.sha256(manifest).hexdigest()


def build(archive, output, *, personal=False, offline_mock=False):
    if not output.is_absolute() or output.suffix != ".app" or os.path.lexists(output):
        raise ValueError("Use an absolute path to a new .app bundle")
    here = Path(__file__).resolve().parent
    with tempfile.TemporaryDirectory(prefix=".candidate-installer-", dir=output.parent) as temporary:
        app = Path(temporary) / output.name
        contents = app / "Contents"
        binary = contents / "MacOS" / EXECUTABLE
        binary.parent.mkdir(parents=True)
        pin = stage_payload(archive, contents / "Resources" / "Candidate")
        if personal:
            resources = contents / "Resources/Candidate/payload/MacdroidBridgeBeta.app/Contents/Resources"
            required = {"MacdroidBridgePersonalAgent", "finder_personal_service.py"}
            forbidden = {"mock-usb-worker", "finder_beta_service.py"}
            if not all((resources / name).is_file() for name in required) or any(
                    (resources / name).exists() for name in forbidden):
                raise ValueError("Personal-use payload must contain only the USB launcher")
            info = plistlib.loads((resources.parent / "Info.plist").read_bytes())
            expected_kind = "offline-mock" if offline_mock else "personal-usb"
            if info.get("USBBackendKind") != expected_kind:
                raise ValueError("Installer and USB backend types must match")
            agent_mode = subprocess.check_output([resources / "MacdroidBridgePersonalAgent", "--offline-check"],
                                                 text=True, timeout=10).strip()
            expected_mode = "Mock USB test executable" if offline_mock else "Personal Android USB Agent; no synthetic mode"
            if agent_mode != expected_mode:
                raise ValueError("Bundled Agent differs from the designated backend")
        icon = here.parents[2] / "branding" / "Mountora.icns"
        if icon.is_file():
            shutil.copyfile(icon, contents / "Resources" / icon.name)
        with (contents / "Info.plist").open("wb") as file:
            plistlib.dump(dict(CFBundleIdentifier=("org.macdroidbridge.legal-review-installer.mock" if offline_mock else "org.macdroidbridge.legal-review-installer") if personal else "org.macdroidbridge.candidate-installer",
                               CFBundleName="Mountora Installer", CFBundleDisplayName="Mountora Installer",
                               **({"CFBundleIconFile": icon.name} if icon.is_file() else {}), NSHumanReadableCopyright="© 2026 Pramit M",
                               CFBundleExecutable=EXECUTABLE, CFBundlePackageType="APPL",
                               CFBundleVersion="8" if personal else "7", CFBundleShortVersionString="1.1.5" if personal else "1.1.4",
                               MountoraSafeUpdateHandoff=personal and not offline_mock,
                               LSMinimumSystemVersion="26.0",
                               CandidateManifestSHA256=pin), file)
        subprocess.run(["/usr/bin/swiftc", "-target", "arm64-apple-macosx26.0", "-O", "-parse-as-library",
                        str(here / "Installation.swift"), str(here / "InstallerWindow.swift"),
                        str(here / "InstallerEntry.swift"),
                        *(["-D", "PERSONAL_USE", "-D", "MOUNTORA_INSTALL_INTERLOCK",
                           str(here.parents[1] / "MTPProbe/Sources/MTPProbeLib/FinderUSBLease.swift")]
                          if personal and not offline_mock else []), "-o", str(binary)], check=True)
        subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", "--timestamp=none", str(app)], check=True)
        subprocess.run(["/usr/bin/codesign", "--verify", "--strict", str(app)], check=True)
        shutil.move(app, output)
    print(output)


if __name__ == "__main__":
    args = sys.argv[1:]
    personal = args and args[0] == "--personal"
    if personal:
        args = args[1:]
    offline_mock = personal and args and args[0] == "--offline-mock"
    if offline_mock:
        args = args[1:]
    if len(args) != 2:
        sys.exit("Usage: build-installer.py [--personal [--offline-mock]] CANDIDATE.tar.gz /absolute/new/Installer.app")
    build(*(Path(value) for value in args), personal=personal, offline_mock=offline_mock)
