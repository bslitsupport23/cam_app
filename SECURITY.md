# Security design — MeetingRecorder 2.0

This document describes what the app actually does to protect recordings, what was tested, and what it
cannot protect against. Earlier versions of this repository contained a "security audit report" that
claimed Wireshark, firewall and VM tests that were never performed, plus compliance claims. That report
was wrong and has been removed. Nothing below claims a test that has not been run.

## Threat model

| Protected against | How |
|---|---|
| Someone copies the recordings folder, steals or decommissions the disk, restores a backup elsewhere | Every file is AES-256-GCM encrypted; the master key is DPAPI-bound to your Windows account |
| Other Windows users on the same PC | Encryption + folder ACLs restricted to your account and SYSTEM |
| Cloud sync / backup tools picking up recordings | They only ever see ciphertext |
| Silent modification of a recording, transcript, thumbnail or the library | Authenticated encryption (any changed byte fails), SHA-256 per recording, files bound to their meeting |
| Editing or deleting audit-log entries | HMAC hash chain + anchor in the encrypted state store |
| Editing `settings.json` (e.g. pointing recordings at a network share, turning auto-record off) | HMAC-signed settings; tampering → defaults restored + audit entry; network/UNC folders rejected |
| Any network transfer by the app | In-process guard on every socket/DNS/URL call, optional Windows Firewall block rule, ffmpeg restricted to `file,pipe` protocols |
| Someone at your unlocked PC opening the app | PIN (6–12 digits, scrypt-hashed), escalating lockout, auto-lock on idle/minimise, window hidden from screen capture |
| Recovering deleted recordings | Header (wrapped per-file key) destroyed + file overwritten; see SSD note |

**Not protected against** (no application can do this): malware or a person already running as your logged-in
Windows account (they can call DPAPI themselves), someone who knows your Windows password, a compromised
Windows installation, or someone filming the screen. Keep Windows updated, use a strong Windows password, and press Win+L when you leave the PC.

**The PIN** gates the app's UI. It is not part of the encryption key, by design: auto-record must keep
working while the app is locked (and after a reboot, before anyone unlocks it).

## Cryptography

* **Master key**: 256-bit random, stored in `%LOCALAPPDATA%\MeetingRecorder\vault.key`, encrypted with Windows
  DPAPI (CurrentUser scope, app-specific entropy). Sub-keys via HKDF-SHA256: KEK, state, audit, settings.
* **File format `MRV1`**: random 256-bit data key per file, wrapped by the KEK with AES-GCM. Content in 1 MiB
  AES-GCM chunks; nonce = 64-bit random prefix ‖ 32-bit counter; AAD = file-id ‖ counter ‖ final-flag.
  Detects modification, reordering and truncation. The header label (e.g. `video:<meeting-id>`) is
  authenticated, so files cannot be swapped between meetings.
* **Library**: in-memory SQLite, persisted only as an `MRV1` blob. Transcripts, notes, titles and tags are never written in plaintext.
* **PIN**: scrypt (N=2¹⁵, r=8, p=1), constant-time compare. 5 free attempts, then 30 s, 60 s, 120 s … up to
  1 h. The lockout counter is persisted in the encrypted state store, so restarting the app does not reset it.
* **Recovery key**: the master key encrypted with AES-GCM under scrypt(N=2¹⁷) of a passphrase of 12+ characters. It is
  the only way to reopen recordings after a Windows reinstall or an administrator password reset, and the only way
  to reset a forgotten PIN.
* Library used for crypto: `cryptography` (OpenSSL). No custom primitives.

## Where plaintext can exist

1. **RAM**: live camera frames, the few-second pre-roll buffer, and decrypted data while it is processed.
2. **During recording: nowhere on disk.** One ffmpeg process receives frames on stdin and microphone audio
   through a private named pipe. The pipe has a random 128-bit name, accepts a single instance, rejects remote
   clients, and checks that the connected process is our ffmpeg. The encoded stream comes back on stdout and is
   encrypted chunk by chunk before it is written. A crash loses at most a few seconds (packets are flushed, and
   clusters are closed every 2 s).
3. **While playing in the app**: a decrypted MP4 in `%LOCALAPPDATA%\MeetingRecorder\tmp` (restricted to your account). It is shredded when the player closes, and the folder is also wiped at every start and exit.
4. **Explicit export**: only where you choose, after a warning. Every export is written to the audit log.

## Offline enforcement

* `sys.addaudithook` is installed before any third-party import and cannot be removed. It blocks IPv4/IPv6
  socket creation, connect, bind, sendto, DNS lookups and urllib, as well as `os.system`, exec and spawn.
  It only lets `subprocess` start programs on an allow-list (the hash-verified ffmpeg copy, and netsh, icacls and whoami from System32), and blocks `os.startfile` on URLs and UNC paths.
* **Updates carve-out (v2.2+):** the Security tab's *Check for updates…* button may launch the user's default
  browser with one allow-listed URL (`https://github.com/`). It uses a thread-local, single-shot
  `allow_one_url_open()` flag that the guard consumes on the very next `_winapi.CreateProcess` and that
  the caller also clears in `try/finally`. The recorder's own process still opens no socket — the launched
  browser is a separate Windows process. Every click is written to the audit log.
* ffmpeg is the copy bundled in the exe. It is copied to `%LOCALAPPDATA%\MeetingRecorder\bin`, and its SHA-256 is compared with the bundled original at every start. PATH is never searched. Every input uses `-protocol_whitelist file,pipe`.
* The speech model is loaded from a bundled folder with `local_files_only=True`. `HF_HUB_OFFLINE=1` and the other offline flags are set as well.
* **Limit**: the audit hook only covers Python code. Native code inside a DLL could open a socket without going through Python. That is what the optional Windows Firewall rule (Security tab, one UAC prompt) covers: it blocks all inbound and outbound traffic for the exe and the ffmpeg copy.

## Supply chain

* All dependencies are installed only on the GitHub build server, never on your PC.
* CI runs `pip-audit` on the exact packages it bundles, runs the test suite on Windows (real DPAPI, real named pipes), and publishes `SHA256SUMS.txt` and `build-dependencies.txt` next to the exe.
* MediaPipe was removed in 2.0 to cut the native code that ships in the exe (it pulled in JAX, matplotlib, a second OpenCV and protobuf). Face detection now uses OpenCV's YuNet model (~230 KB).

Verify a download in PowerShell: `Get-FileHash .\MeetingRecorder.exe -Algorithm SHA256` must match `SHA256SUMS.txt`.

## Hardening pass over 2.2 insights code (2026-12-07)

Everything added for the Smart Insights feature in v2.2 was pushed through an
adversarial review (eight independent lenses, each finding verified by three
skeptics). It found no breaks in the encryption, PIN or offline enforcement,
but surfaced eight defects in the *new* code, which are now fixed and tested:

* **Markdown export is injection-safe.** Names, dates, numbers, keywords, chapter
  titles and all text fields go through a bracket / backtick / pipe escaper
  before they reach the exported `.md`. A transcript containing
  `"[click here](http://evil)"` can no longer render as a link in an export.
* **Auto-title is atomic.** `Library.set_title_if_empty()` runs the read-and-set
  under one lock acquisition. The earlier version could overwrite a title the
  user typed while the transcript was finishing.
* **Insights-tab worker publishes under a lock.** A single `_state_lock` now
  guards `_loading` / `_last_load` / `_cache`, and the worker publishes the
  cache *before* releasing the loading flag. A concurrent `reload()` can only
  see a consistent (cache, not-loading) pair.
* **Hostile transcripts cannot blow up memory.**
  * `insights._extract_names` caps the distinct-name set per transcript; keys
    past the cap are dropped rather than recorded.
  * `analytics.keyword_trends` caps the distinct-term set globally and per-week
    (default 20 000). Repeats of existing terms still count; truly new terms
    past the cap are ignored.
* **Scan limit is visible.** The Insights dashboard scans at most the 300
  most-recent meetings per refresh, and shows an amber "Showing insights from
  the X most recent meetings out of Y" line so the top numbers are never
  silently truncated.
* **Untrusted ints in summary files are validated.** `InsightsTab._safe_int`
  rejects non-numeric, negative and oversized values before they are added to
  `Counter`. A tampered per-meeting summary cannot poison the cross-meeting
  people counter with `"count": "-9…"`.
* **Sub-sentence timestamps cannot overshoot their segment.** When a transcript
  segment is split into many short sentences, `_sentences` now clamps every
  derived `end` to the segment's real `end`, so player jumps always land
  inside the correct segment.

Unit tests for every fix live in `tests/test_insights.py` under
`SecurityHardeningTests`.

## Independent review (2026-12-07)

A separate reviewer read the security modules without seeing the design notes. It found no breaks in the encryption
format or key separation. These issues were fixed:

* **The guard did not cover `_winapi.CreateProcess` or ctypes.** Both are now covered: process creation is allow-listed and ctypes may not load network DLLs. `os.startfile` is limited to media files in the private tmp folder.
* **Test-only variables (`MR_FFMPEG`, `MR_DATA_DIR`) were still honoured in the release exe.** They are now ignored there.
* **The audio pipe used Windows' default permissions**, which let Everyone and Anonymous read it. It now has a DACL that admits only the current user, and a client-PID check that fails closed.
* **Restoring an old state file reset the PIN lockout and rolled the audit anchor back.** A generation counter in HKCU (DPAPI-protected and HMAC-bound) now detects this, and the silent `.bak` fallback is gone.
* **The audit log's last line was trusted at startup.** The full chain is now verified at every start.
* **System32 and LocalAppData came from environment variables.** They are now resolved through `GetSystemDirectoryW` and the Known Folder API.
* **ffmpeg was hash-checked only at startup.** The file is now held open with write and delete sharing denied, and re-hashed before each launch where it can't be locked.
* **Smaller items:** exports to network locations are rejected; a warning appears if a recovery key from a different vault is being installed; SQLite temp data stays in RAM; the firewall command builder rejects `% < > !`; recompression and recovery no longer shred the original before its replacement is in place.

**Remaining limits:** the guard is not a sandbox against hostile code already running in the process; use the firewall rule for an OS-level block. Someone with full control of your Windows account could roll back both the files and the registry counter together. Windows crash dumps or the pagefile could contain key material; turn on BitLocker for full-disk protection.

## Secure delete and SSDs

Deleting a meeting overwrites the header (which destroys the wrapped data key), overwrites the rest of the file,
renames it and removes it. On SSDs, wear levelling can keep old blocks that software cannot reach. Those
blocks only ever contained ciphertext, which is the real protection.

## What has been tested

The test suite in `tests/` runs in the development sandbox (Linux) and on every CI build (Windows):

* Encryption round trip. Detection of a single flipped byte, truncation, wrong key, and a file swapped between meetings.
* Vault: reopening, PIN lockout that survives a restart, weak-PIN rejection, recovery-key round trip, a tampered state file. DPAPI test on Windows only.
* Audit log: detection of an edited line, a deleted line, a truncated log, a deleted file, and the tamper entry being recorded at the next start.
* Guard, run in a separate process: TCP, sockets, DNS, urllib, UDP, unlisted subprocesses, `os.system` and URL `startfile` are all blocked. Allow-listed programs still run.
* Full recording pipeline with real ffmpeg: every file in the vault is encrypted, there is no plaintext Matroska on disk, video and audio stay within 0.25 s of each other, verification passes, a tampered file fails verification, recovery after a simulated crash works, and secure delete removes the files.
* Library encrypted at rest and searchable. Settings tampering detected. Network folders rejected. The 48 → 16 kHz resampler keeps tone and length.

**Not yet tested on a real PC**: a real webcam and microphone, the Windows Firewall rule and UAC prompt, the
screen-capture exclusion, and in-app playback inside the packaged exe. Check these when you first run the build.
