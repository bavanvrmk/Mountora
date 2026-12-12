# Mountora

[Release history](CHANGELOG.md)

Mountora brings compatible Android USB storage into Finder on Apple silicon Macs running macOS 26 or later. Transfers run locally without accounts or telemetry.

[Website](https://pramitm1910-droid.github.io/Mountora/) · [Download Beta](https://github.com/pramitm1910-droid/Mountora/releases/tag/v0.1.0-beta.2) · [Installation and recovery guide](https://pramitm1910-droid.github.io/Mountora/guide.html)

## Free & Open Source · MIT Licensed

Rights-cleared first-party source is available under the [MIT license](LICENSE). Mountora artwork is reserved separately. See the [build instructions](BUILD.md) and [third-party notices](legal/THIRD-PARTY-NOTICES.md). The release source ZIP records the exact engineering revision used to build the installers.

## Mountora 0.2.4 build 7

The public upload ceiling is **4 GiB−14 bytes (4,294,967,282 bytes)** on compatible writable MTP storage. Build 7 passed SHA-256 verification at this boundary on OPPO CPH2603. Finder MKV copies were verified on OPPO CPH2603 and Galaxy S24 FE. The OPPO boundary test over the bundled WebDAV service measured 34.2 MiB/s up and 27.8 MiB/s down over USB 2.0. Throughput and Finder responsiveness vary. USB 3 and Windows performance are unmeasured.

Sparse allocation is unsupported. Use a fully allocated source and keep originals until SHA-256 matches. If a write outcome is uncertain, eject, unplug and reconnect before inspecting the destination. Automatic resume and in-place overwrite are unsupported. The installer is ad hoc signed and unnotarized. Independent clean-Mac acceptance is pending. Stable is unavailable.

**Build 3 was withdrawn.** Pause build 3 transfers, keep originals and [read the integrity warning](docs/BUILD3-INTEGRITY-WARNING.md).

## Contribute

[Contribute to Mountora](CONTRIBUTING.md), [report device compatibility](https://github.com/pramitm1910-droid/Mountora/issues), or star the project on GitHub. Use [private security reporting](SECURITY.md) for vulnerabilities.
