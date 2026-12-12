#!/bin/sh
set -eu
umask 077
source=$(CDPATH='' cd -- "$(dirname -- "$0")/../.." && pwd)
output=$(cd "$1" && pwd)
mode=${2:-release}
case "$mode" in release|mock|metadata) ;; *) exit 2 ;; esac
if [ "$mode" != mock ] && [ -z "${MACDROIDBRIDGE_PYTHON_FRAMEWORK:-}" ]; then
    printf '%s\n' 'The acceptance build requires the reviewed CPython framework.' >&2
    exit 2
fi
installer="$source/InstallerPreview/Isolated"
app="$output/payload/MacdroidBridgeBeta.app"
resources="$app/Contents/Resources"
mkdir "$output/payload"
mkdir -p "$app/Contents/MacOS" "$resources"
for asset in Mountora.icns MenuBarTemplate.png; do
    if [ -f "$source/../branding/$asset" ]; then cp "$source/../branding/$asset" "$resources/"; fi
done
cp "$source/../legal/FIRST-PARTY-LICENSE.txt" "$resources/"
cp "$source/MacdroidBridgeApp/FinderBeta/extract-update.py" "$resources/"
if [ -n "${MOUNTORA_UPDATE_PUBLIC_KEY:-}" ]; then
    test "$(wc -c < "$MOUNTORA_UPDATE_PUBLIC_KEY" | tr -d ' ')" = 32
    cp "$MOUNTORA_UPDATE_PUBLIC_KEY" "$resources/MountoraUpdatePublicKey"
fi
python3 -B "$source/../scripts/build-legal-pages.py" "$resources/Legal"
for name in beta_session_state directory_spool finder_personal_service finder_ordinary_streaming finder_write_dav native_mock_dav synthetic_streaming_dav synthetic_write_dav synthetic_writes webdav; do
    cp "$source/WebDAVPrototype/$name.py" "$resources/"
done
set --
if [ "$mode" = mock ]; then
    set -- -D PERSONAL_AGENT_TEST MockUSBWriteSession.swift OrdinaryMockTransport.swift
elif [ "$mode" = metadata ]; then
    set -- -D PERSONAL_METADATA_VALIDATION
fi
sh "$source/MTPProbe/WriteCandidate/build-personal.sh" "$resources/MacdroidBridgePersonalAgent" "$@"
/usr/bin/codesign --force --sign - --timestamp=none "$resources/MacdroidBridgePersonalAgent"
"$resources/MacdroidBridgePersonalAgent" --offline-check
/usr/bin/swiftc -target arm64-apple-macosx26.0 -O -parse-as-library \
    "$source/MacdroidBridgeApp/FinderBeta/DAVRequestXML.swift" -o "$resources/MacdroidBridgeDAVRequestXML"
/usr/bin/codesign --force --sign - --timestamp=none "$resources/MacdroidBridgeDAVRequestXML"
set --
if [ "$mode" = mock ]; then set -- -D PERSONAL_AGENT_TEST; fi
if [ "$mode" = metadata ]; then set -- -D PERSONAL_METADATA_VALIDATION; fi
if [ -n "${MACDROIDBRIDGE_PYTHON_FRAMEWORK:-}" ]; then
    python3 -B "$source/MacdroidBridgeApp/FinderBeta/stage-python-runtime.py" "$MACDROIDBRIDGE_PYTHON_FRAMEWORK" "$resources/PythonRuntime"
    /usr/bin/env -i PATH=/usr/bin:/bin "$resources/PythonRuntime/bin/python3" -I -S -B -c '
import hashlib, importlib.util, os, sys
from pathlib import Path
runtime, resources = sys.argv[1:]
assert sys.version_info[:3] == (3, 14, 11)
assert importlib.util.find_spec("pyexpat") is None and importlib.util.find_spec("_elementtree") is None
assert sys.prefix == runtime and all(path.startswith(runtime + os.sep) for path in sys.path)
sys.path.insert(0, resources)
import finder_personal_service
import webdav
webdav.use_native_request_parser(Path(resources) / "MacdroidBridgeDAVRequestXML")
assert webdav.prop_request(b"<propfind xmlns=\"DAV:\"><allprop/></propfind>") == ("allprop", [])
assert hashlib.sha256(b"abc").hexdigest() == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
' "$resources/PythonRuntime" "$resources"
    set -- "$@" -D BUNDLED_PYTHON
fi
/usr/bin/swiftc -target arm64-apple-macosx26.0 -O -parse-as-library -D PERSONAL_USE -D MOUNTORA_UPDATER "$@"     "$source/MacdroidBridgeApp/FinderBeta/FinderBeta.swift"     "$source/MacdroidBridgeApp/FinderBeta/FinderBetaStatus.swift" \
    "$source/MacdroidBridgeApp/FinderBeta/MountoraUpdater.swift" \
    "$source/MacdroidBridgeApp/FinderBeta/PersonalAttachment.swift" \
    "$source/MTPProbe/Sources/MTPProbeLib/USBTargetSelection.swift" "$source/MTPProbe/Sources/MTPProbeLib/FinderUSBLease.swift" -framework NetFS     -o "$app/Contents/MacOS/MacdroidBridgeBeta"
set --
if [ "$mode" = mock ]; then set -- --offline-mock; fi
if [ "$mode" = metadata ]; then set -- --metadata; fi
python3 -B "$source/MacdroidBridgeApp/FinderBeta/write-beta-info.py" "$app/Contents/Info.plist" --personal "$@"
/usr/bin/codesign --force --sign - --timestamp=none "$app"
/usr/bin/codesign --verify --strict --deep "$app"
if [ "$mode" = metadata ]; then
    test "$("$resources/MacdroidBridgePersonalAgent" --mode-check)" = metadata-only
    exit 0
fi
if [ "$mode" = mock ]; then
    stem=Mountora-Mock
else
    stem=Mountora-Beta
fi
archive="$stem-candidate.tar.gz"
setup="$stem-Installer.app"
python3 -B "$installer/archive-beta.py" tar "$output/payload" "$output/$archive"
python3 -B "$installer/build-installer.py" --personal "$@" "$output/$archive" "$output/$setup"
python3 -B "$installer/archive-beta.py" zip "$output/$setup" "$output/$stem-Installer.zip"
cd "$output"
/usr/bin/shasum -a 256 "$archive" "$stem-Installer.zip" > SHA256SUMS
