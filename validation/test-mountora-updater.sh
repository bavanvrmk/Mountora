#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
umask 077
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT HUP INT TERM
code=macos/MacdroidBridgeApp/FinderBeta
/usr/bin/swiftc -parse-as-library "$code/MountoraUpdater.swift" validation/mountora-updater-tests.swift -o "$out/tests"
"$out/tests"
python3 -B - "$code/extract-update.py" <<'PY'
from pathlib import Path
import runpy
import stat
import sys
import tempfile
import zipfile

extract = runpy.run_path(sys.argv[1])["extract"]
app = "Mountora-Beta-Installer.app"
for names, accepted in (
    ([(app + "/Contents/file", stat.S_IFREG)], True),
    ([(app + "/../outside", stat.S_IFREG)], False),
    ([("/" + app + "/file", stat.S_IFREG)], False),
    ([(app + "/symlink", stat.S_IFLNK)], False),
    ([(app + "/one", stat.S_IFREG), (app + "/One", stat.S_IFREG)], False),
    ([("Other.app/Contents/file", stat.S_IFREG)], False),
):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        archive = root / "installer.zip"
        out = root / "out"
        out.mkdir()
        with zipfile.ZipFile(archive, "w") as target:
            for name, mode in names:
                item = zipfile.ZipInfo(name)
                item.create_system = 3
                item.external_attr = (mode | 0o755) << 16
                target.writestr(item, b"fixture")
        try:
            extract(archive, out)
        except ValueError:
            assert not accepted and not list(out.iterdir()), names
        else:
            assert accepted and (out / names[0][0]).read_bytes() == b"fixture", names
print("Updater ZIP traversal, collisions, symlinks and valid archive checks passed")
PY
/usr/bin/swiftc -parse-as-library -D MOUNTORA_INSTALL_INTERLOCK \
    macos/InstallerPreview/Isolated/Installation.swift validation/mountora-update-installation-tests.swift \
    -o "$out/install-tests"
"$out/install-tests"
