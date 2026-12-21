# Export an interrupted upload trial

This applies to the Advanced and Hybrid disposable fixture trial (up to 8 MiB). It does not enable editor saves, general writes or Standard MTP publication.

After a lost reply or interrupted verification, stop the session. Keep the phone copy unchanged. From the repository root run the following on the same Mac account with a fresh destination on a local disk.

```sh
python3 -B macos/WebDAVPrototype/upload_journal.py "$HOME/Recovered-upload.bin"
```

The command checks the private receipt, size and SHA-256, publishes an independent copy using a hard link from a temporary file and prints the digest. It refuses existing destinations. It never contacts Android, changes the outcome or permits a retry. A missing, older or damaged stage requires manual investigation.

The private directory `~/.mountora-exclusive-upload` can contain plaintext payloads and device metadata. Keep it private. An unresolved upload blocks subsequent uploads. Verified completion (including read-only reconciliation), definitive refusal or pre-dispatch abort allows cleanup. A crash before dispatch or during cleanup may leave an orphan. The receipt tracks only the latest request. Export before reconciling if you want to keep a separate copy.
