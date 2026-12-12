#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT
(
  cd macos/MTPProbe/WriteCandidate
  /usr/bin/swiftc -O ../Sources/MTPProbeLib/MTPConstants.swift ../Sources/MTPProbeLib/MTPPacket.swift \
    ../Sources/MTPProbeLib/USBTargetSelection.swift NativeWrites.swift FramedWriteTransport.swift \
    UploadDataPhase.swift GuardedHardwareHost.swift GuardedWitness.swift CandidateWriteWorker.swift \
    OrdinaryFinderBoundary.swift MockUSBWriteSession.swift MockUSBWorker.swift -o "$scratch/mock-usb-worker"
)
export MACDROIDBRIDGE_MOCK_USB_WORKER="$scratch/mock-usb-worker"
export PYTHONPATH="$PWD/macos/WebDAVPrototype:$PWD/macos/WebDAVPrototype/tests"
python3 -B -m unittest test_beta_session_recovery test_finder_ordinary_streaming test_personal_directory_cache
python3 -B - <<'PY'
import ast
from pathlib import Path
for root in ("macos", "scripts", "validation"):
    for file in Path(root).rglob("*.py"):
        ast.parse(file.read_bytes(), filename=str(file))
PY
/usr/bin/swiftc -typecheck -D PERSONAL_USE -D MOUNTORA_UPDATER \
  macos/MacdroidBridgeApp/FinderBeta/FinderBeta.swift macos/MacdroidBridgeApp/FinderBeta/FinderBetaStatus.swift \
  macos/MacdroidBridgeApp/FinderBeta/PersonalAttachment.swift macos/MacdroidBridgeApp/FinderBeta/MountoraUpdater.swift \
  macos/MTPProbe/Sources/MTPProbeLib/USBTargetSelection.swift macos/MTPProbe/Sources/MTPProbeLib/FinderUSBLease.swift
sh validation/test-mountora-updater.sh
