# Mountora support

Use the [official guide](https://pramitm1910-droid.github.io/Mountora/guide.html) for installation, USB setup, Finder browsing and troubleshooting.

Report compatibility and reproducible issues via [GitHub Issues](https://github.com/pramitm1910-droid/Mountora/issues) or [cordlark@gmail.com](mailto:cordlark@gmail.com). Include your Android device model, macOS version, Mountora version and the steps needed to reproduce the issue.

Share a redacted summary. Keep credentials, device identifiers, account details, full local paths, device files and raw logs out of public posts. For suspected vulnerabilities, follow the [security policy](SECURITY.md).

## Interrupted Finder downloads

Keep the Android original. A successful Finder progress bar or matching file size does not verify a copy. In development builds a warning in the menu bar means at least one read failed during this mount. Check any files copied in that session before using them. The warning clears on a new mount. A preview can also request a file, and the service cannot identify the destination chosen by a Mac app.

For a verified download, eject the volume, choose Advanced mode and use **Download by Android Path…** with an authorized ADB connection. Save to a fresh location. This separate workflow checks the byte count and SHA-256 before publishing the local file. Native Finder copies use macOS WebDAVFS and do not provide that end-to-end guarantee.
