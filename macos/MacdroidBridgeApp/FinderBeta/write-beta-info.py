#!/usr/bin/env python3
import plistlib
from pathlib import Path
import sys

personal = '--personal' in sys.argv[2:]
mock = '--offline-mock' in sys.argv[2:]
metadata = '--metadata' in sys.argv[2:]
identifier = 'org.macdroidbridge.finder-beta'
backend = 'validation'
if personal:
    identifier = 'org.macdroidbridge.legal-review'
    backend = 'personal-usb'
    if mock:
        identifier += '.mock'
        backend = 'offline-mock'
    if metadata:
        identifier += '.metadata'
        backend = 'metadata-only'

with open(sys.argv[1], 'xb') as stream:
    plistlib.dump(dict(CFBundleIdentifier=identifier,
                       CFBundleName='Mountora', CFBundleDisplayName='Mountora',
                       **({'CFBundleIconFile': 'Mountora.icns'} if (Path(sys.argv[1]).parent / 'Resources/Mountora.icns').is_file() else {}), NSHumanReadableCopyright='© 2026 Pramit M',
                       CFBundleExecutable='MacdroidBridgeBeta', CFBundlePackageType='APPL',
                       CFBundleVersion='8' if personal else '7', CFBundleShortVersionString='0.2.5' if personal else '0.2.4',
                       LSUIElement=True, **({"MountoraUpdateChannel": "beta"} if personal else {}),
                       LSMinimumSystemVersion='26.0', USBBackendKind=backend), stream)
