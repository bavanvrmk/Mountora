# Mountora

[![MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)
[![Public beta](https://img.shields.io/badge/public_beta-v0.1.0--beta.3-blue)](https://github.com/pramitm1910-droid/Mountora/releases/tag/v0.1.0-beta.3)

[Release history](CHANGELOG.md) · [Compatibility](COMPATIBILITY.md) · [Roadmap](ROADMAP.md) · [Discussions](https://github.com/pramitm1910-droid/Mountora/discussions)

Mountora lets you browse a USB-connected Android phone in macOS Finder and copy files in either direction. Built for Apple silicon and macOS 26 or later. Transfers run locally without accounts or telemetry. Keep originals and verify copies. Pause transfers on 0.2 build 3 because Finder can report incomplete or misleading results. Version 0.2.5 build 8 is the [recommended beta](https://github.com/pramitm1910-droid/Mountora/releases/tag/v0.1.0-beta.3).

- [Build and verify](BUILD.md) · [Architecture and testing](docs/ARCHITECTURE.md) · [Maintainer workflows](docs/MAINTAINERS.md)
- [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)
- [MIT license](LICENSE) for eligible first-party code and documentation. Original branding is reserved separately. Third-party materials retain their own terms in [the notices](legal/THIRD-PARTY-NOTICES.md).
- [Approved first-party MIT scope](legal/FIRST-PARTY-LICENSE.txt)

© 2026 Pramit M for rights-confirmed first-party materials. Mountora’s logos and brand icons are reserved. Support, privacy and security reports go to cordlark@gmail.com.

Public uploads stop at 4,294,967,282 bytes on compatible writable storage. Sparse layout is unsupported. Finder may expand holes or reject the copy. Allow free Mac space for the full upload, Finder cache and at least 1 GiB of headroom. Verify SHA-256 after copying.

Build 8 introduces **Check for Updates…**. Build 7 users must install build 8 manually from the official release. Follow the [installation guide](https://pramitm1910-droid.github.io/Mountora/guide.html).
