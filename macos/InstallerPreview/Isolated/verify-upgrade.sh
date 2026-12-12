#!/bin/sh
# Exercise two locally trusted personal USB installers in disposable UUID stores.
# Run only the bundled agents' --offline-check, never the menu apps or GUI installers.
set -eu
umask 077
if [ "$#" -ne 4 ]; then
    echo "Usage: sh $0 old.zip old-sha256 new.zip new-sha256" >&2
    exit 2
fi
here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT

verify_zip() {
    archive=$1
    expected=$2
    target=$3
    actual=$(/usr/bin/shasum -a 256 < "$archive")
    test "${actual%% *}" = "$expected"
    /usr/bin/ditto -x -k "$archive" "$target"
    installer="$target/Mountora-Beta-Installer.app"
    candidate="$installer/Contents/Resources/Candidate"
    app="$candidate/payload/MacdroidBridgeBeta.app"
    /usr/bin/codesign --verify --deep --strict "$installer"
    /usr/bin/codesign --verify --deep --strict "$app"
    test "$(/usr/bin/plutil -extract USBBackendKind raw -o - "$app/Contents/Info.plist")" = personal-usb
    pin=$(/usr/bin/plutil -extract CandidateManifestSHA256 raw -o - "$installer/Contents/Info.plist")
    digest=$(/usr/bin/shasum -a 256 < "$candidate/manifest.json")
    test "${digest%% *}" = "$pin"
    version=$(/usr/bin/plutil -extract CFBundleShortVersionString raw -o - "$app/Contents/Info.plist")
    build=$(/usr/bin/plutil -extract CFBundleVersion raw -o - "$app/Contents/Info.plist")
    echo "Verified Mountora $version ($build) with manifest $pin"
}

verify_zip "$1" "$2" "$scratch/previous"
old=$candidate
old_pin=$pin
old_build=$build
verify_zip "$3" "$4" "$scratch/candidate"
test "$build" -gt "$old_build"

/usr/bin/swiftc -parse-as-library -D PERSONAL_USE "$here/Installation.swift" "$here/InstallationTests.swift" -o "$scratch/tests"
"$scratch/tests"
"$scratch/tests" "$old" "$old_pin" "$candidate" "$pin"
"$scratch/tests" "$candidate" "$pin"
/usr/bin/swiftc -parse-as-library -D PERSONAL_USE "$here/Installation.swift" "$here/InstallerWindow.swift" \
    "$here/InstallerWindowTests.swift" -o "$scratch/window-tests"
"$scratch/window-tests" "$candidate" "$pin"
