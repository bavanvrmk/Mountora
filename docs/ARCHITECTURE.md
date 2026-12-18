# Architecture

The menu owns a canonical Finder lease. It launches the local Python WebDAV service, which uses the native parser and a token-bound Swift MTP worker. Finder connects over loopback. The agent serializes MTP commands, bounds reads and fences uncertain mutations before a later attachment can proceed. Listings are cached with expiry and mutation checks. Chunked uploads validate framing before native file creation.

Personal sessions reject Android deletion, rename and move. The ADB upload preview uses exclusive creation and a separate upload journal. The mock USB worker supports synthetic mutations for regression tests. See [source identity](SOURCE-IDENTITY.md) for the conditions required before enabling these operations on a phone.

The manual updater checks GitHub, verifies Ed25519 metadata, then hashes and stages the exact installer. The installer takes the Finder lease, verifies the candidate inventory and atomically changes the active release pointer. The previous release remains available for rollback. Both install and launch require the normal macOS approval flow.

Run `sh validation/public-ci.sh` on Apple silicon with macOS 26, Swift and Python 3. Local CI uses an isolated synthetic MTP worker. The packaging job builds a mock application without private artwork or the production signing key. See [BUILD.md](../BUILD.md) for release builds and [maintainer workflows](MAINTAINERS.md) for dependency review.
