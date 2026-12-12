# Build 0.2.5 (8) · local development

Use Apple silicon, macOS 26, Command Line Tools with Apple Swift 6.3.3, Python 3.13 for build scripts and the reviewed python.org CPython 3.14.11 framework for the embedded runtime. Use the extracted framework directory ending in Versions/3.14, not a virtual environment. The staging script checks runtime contents and applies the bundled notices. No network or account is needed once these inputs are available.

The code checkpoint omits reserved artwork. For the exact official build the maintainer supplies branding/Mountora.icns and branding/MenuBarTemplate.png separately. Run the commands below directly without artwork for a generic icon build. Its checksum differs from the branded package. Do not redistribute reserved branding. The source ZIP excludes Git history. The source revision is recorded in REVISION when exported.

```sh
export MACDROIDBRIDGE_PYTHON_FRAMEWORK=/absolute/path/to/Python.framework/Versions/3.14
out=$(mktemp -d)
sh macos/MacdroidBridgeApp/FinderBeta/build-personal.sh "$out" release
(cd "$out" && shasum -a 256 -c SHA256SUMS)
codesign --verify --deep --strict "$out/Mountora-Beta-Installer.app"
```

The installer is 1.1.5 build 8. Signatures are ad hoc. No notarization or independent clean-Mac acceptance. Compare builds by verifying the manifest, code signatures and file content. Compiler paths, signing, archive metadata and runtime inputs can change binary hashes. Do not infer identical binaries from the revision. Verify the trusted old and new ZIPs in isolated stores with `sh macos/InstallerPreview/Isolated/verify-upgrade.sh OLD_ZIP OLD_SHA256 NEW_ZIP NEW_SHA256`. Do not point installation tests at a live store. Release tests and historical evidence remain in the engineering repository.

Mountora uses factual model identifiers and product names from [Samsung support](https://www.samsung.com/levant/support/model/SM-S721BLBCMEA/), the [OPPO Reno11 F declaration](https://www.oppo.com/content/dam/oppo/uk/static/certification/Reno11%20F%205G%28CPH2603%29_SoC.pdf) and [OPPO Reno11 A specifications](https://www.oppo.com/jp/smartphones/series-reno/reno11-a/specs/). OPPO reports CPH2603 in both regions, so Mountora shows the manufacturer and model code when MTP provides only that identifier.

For updater trust provisioning, [see the offline signing workflow](docs/UPDATE-SIGNING.md). Leave the key unset for local manual-only builds.
