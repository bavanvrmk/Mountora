# Mountora update signing

Use the official [Mountora GitHub releases](https://github.com/pramitm1910-droid/Mountora/releases). Mountora checks only when someone chooses **Check for Updates…**. Beta installations consider stable and beta tags. The verified application version and increasing build number control upgrade eligibility. GitHub tag numbering tracks publication and may differ from the application version.

## Create and provision the release key

Use a trusted offline Mac. Create a dedicated private directory outside the repository. Back up the private key securely. Never commit or upload it, add it to the app, or put it in a shared build log.

```sh
umask 077
mkdir /absolute/private/update-keys
swift scripts/mountora-update-sign.swift generate \
  /absolute/private/update-keys/private.raw /absolute/private/update-keys/public.raw
```

Provide the verified 32-byte public key when preparing a future official build:

```sh
export MOUNTORA_UPDATE_PUBLIC_KEY=/absolute/reviewed/public.raw
```

The normal build stages the public key inside the app before sealing it. Provision it via the trusted distribution channel after review of the key fingerprint. A build without the key offers manual downloads only. The published build 7 and its releases remain unchanged. Rotate keys by distributing a reviewed installer through the trusted manual channel, or from an update signed by the still-trusted old key. If the old key is compromised, stop signed updates immediately and use the manual channel for new trust.

## Prepare an approved update

1. Create a draft release in the official repository using a canonical tag such as `v0.1.0-beta.3`. Set GitHub's prerelease flag for beta tags. Keep release tags and signed app versions increasing on each channel.
2. Upload the reviewed `Mountora-Beta-Installer.zip` and obtain the numeric release and asset IDs using the GitHub REST release response. Verify the byte length and lowercase SHA-256 of the exact ZIP. The installer must be built with the update interlock and must advance the application build number.
3. Write `Mountora-update.json` using the fields below. Replace the illustrative values with the reviewed release values. `channel` is `beta` or `stable`. `minimumMacOSMajor` is the tested compatibility floor. The app version uses three numeric fields.
4. Sign the exact JSON bytes offline and verify them with the reviewed public key. Upload the JSON and raw 64-byte signature alongside the ZIP in the same draft. After approval, publish the release. Replacing an asset changes its identity and requires a newly signed manifest. A withdrawn release or missing asset fails the check.

```json
{
  "schema": 1,
  "repository": "pramitm1910-droid/Mountora",
  "releaseID": 1001,
  "tag": "v0.1.0-beta.3",
  "channel": "beta",
  "version": "0.2.5",
  "build": "8",
  "architecture": "arm64",
  "minimumMacOSMajor": 26,
  "assetID": 2002,
  "asset": "Mountora-Beta-Installer.zip",
  "size": 9000000,
  "sha256": "replace-with-the-lowercase-64-character-digest"
}
```

```sh
swift scripts/mountora-update-sign.swift sign /absolute/private/update-keys/private.raw \
  Mountora-update.json Mountora-update.sig
swift scripts/mountora-update-sign.swift verify /absolute/reviewed/public.raw \
  Mountora-update.json Mountora-update.sig
```

[GitHub release API reference](https://docs.github.com/en/rest/releases/releases)

## Installation and recovery

Finish or cancel any copy, eject through Mountora and unplug Android before proceeding. Resolve uncertain writes and verify affected files first. The menu refuses to hand off while a transfer session, unresolved write, sleep transition or attachment remains. It rechecks the release and asset identities just before opening the installer. The installer takes the existing Finder lease during installation changes, verifies its candidate inventory and preserves the rollback entry. The normal installer UI still asks the user to choose **Upgrade Candidate** and **Open Menu Bar Beta**. Downloaded and installed apps retain quarantine. Follow the normal macOS approval flow or use the official manual download.

Failed downloads are discarded. A process interruption can leave an unused private temporary directory. A subsequent check creates a fresh one. After a failed install, use the existing installer recovery controls and keep personal backups. Offline checks, missing signatures or keys, invalid assets and withdrawn releases do not install anything. The manual link always points to the official release list.

Run `sh validation/test-mountora-updater.sh` for the offline verifier and archive checks.

## Build 8 and reproducibility

The beta.3 candidate is the first build that embeds the release key. Build 7 users must install it manually from the official release after publication. The updater can verify later releases from build 8 onward. The public key is a separate build input. Verify its SHA-256 using the beta.3 checksum manifest before setting `MOUNTORA_UPDATE_PUBLIC_KEY`. Reuse the recorded Swift and CPython inputs to reproduce the keyed installer. Independent builds can leave the key unset or provision their own trust root.

An acceptance signature uses test-only GitHub release and asset IDs. Keep it out of publication files. Use the actual IDs assigned to the authorized GitHub draft to create its manifest and signature. Keep the public key in the published checksums, and keep the private key in the offline signing store.

The isolated acceptance harness uses the URLSession delegate with a fixture URL protocol, the genuine signed installer, the production extractor and separate installation state. The fixture transport and pre-activation interruption are compile-time test features. The isolated test verifies the activated app identity and quarantine, then starts the identical local build in offline mode to check its build and embedded key. The quarantined app requires a separate Gatekeeper and normal menu relaunch acceptance run.
