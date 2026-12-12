# LAN Chat: security review (v1.0 → v1.1)

Date: 2026-12-11. Scope: everything in `lanchat/`. That covers:
- `core/`: number validation, LAN filter, identity, handshake, wire protocol, files, storage, keystore, node, login
- `ui/`
- the build script, the CI workflow, the third-party libraries and the documentation

**How it was done**
- Two independent adversarial code reviews: one on crypto, protocol, files and storage; one on the node, login and UI.
- A separate pass over the libraries, build, CI and docs.
- Every finding was checked against the source before it was accepted.
- The fixes are in the same change. Each fixed finding has a regression test in `tests/test_security.py`, and the existing tests were updated.

**Limits of this review**
- It is a code review. There was no penetration test, no fuzzing campaign and no test on real office PCs.
- Python is not installed on the review PC, so the tests run only in GitHub CI (`.github/workflows/lanchat.yml`).
- Nothing below claims a test that has not been run.

## Threat model

| Attacker | Example |
|---|---|
| Anyone on the same LAN | Sends arbitrary UDP/TCP, spoofs source IPs on the subnet, sniffs traffic, does a man-in-the-middle via ARP spoofing |
| A colleague with a modified client | Has a valid `898687` number; is a member of your groups |
| Physical access / another Windows account | Reads the disk, steals the PC, uses an unlocked PC |
| **Out of scope** | Malware running as *your* Windows user, a compromised Windows install, someone who knows your Windows password |

## Findings and status

Severity: H = high, M = medium, L = low, I = info.

### Fixed

| # | Sev | Finding | Fix |
|---|---|---|---|
| 1 | H | One UDP packet (`[` × 2000) raised `RecursionError` in the announce parser and killed discovery on every PC on the subnet | `parse_announce` never raises; the discovery loop catches every exception per packet; the buffer is 64 KiB with a size check (`protocol.py`, `node.py`) |
| 2 | H | Numbers from the network were checked after clean-up but used raw. So `+918986871234`, `8986871234␠` and `898687١٢٣٤` were *different* identities with the same look, which bypassed key pinning | Numbers from the network must match `898687[0-9]{4}` exactly (`otp.is_wire_mobile`); typed numbers must be ASCII digits (`otp.py`, `crypto.py`, `protocol.py`, `node.py`) |
| 3 | H | Group takeover: a member could publish "admin = me" state for a group a colleague had only seen as a placeholder | The group id is `SHA-256(admin number ‖ admin key ‖ nonce)`. State is accepted only from the peer whose pinned key reproduces the id (`node.make_gid`, `_on_group`) |
| 4 | H | Received files were downloaded automatically with no Mark-of-the-Web, and "Open" ran `.exe`/`.lnk`/`.hta` directly. A right-to-left-override character could hide the real extension, and `.url`/`.library-ms` files could leak NTLM hashes | Auto-download only ≤ 25 MB (larger files need **Download**). Free disk space is checked (1 GiB reserve), with at most 4 active downloads per peer. Every file gets `Zone.Identifier` ZoneId=3. Code-running and shell types get `.unsafe` appended. Unicode Cc/Cf/Zl/Zp characters are stripped from names. "Open" asks first (`files.py`, `node.py`, `ui/main_window.py`) |
| 5 | H | Peer and group names were shown as Qt rich text, so `<img src="file://10.x.x.x/...">` could trigger an SMB/NTLM leak or fake UI text | Header and dialogs use `Qt.PlainText`. `clean_name` removes control/bidi/newline characters and replaces `<` `>` for every name from the network |
| 6 | H | Key-change acceptance was blind: no fingerprint was shown, and the "new key" was whatever announce arrived last | Pending keys come only from completed handshakes, never from announces, and are kept as a list (max 5). The warning shows each key's fingerprint and says when several keys compete. `accept_new_key(mobile, pub)` accepts only a key that was shown |
| 7 | H (latent) | `Session.export_key` (planned for Phase 2 media keys) was derived from the public transcript only, so any sniffer could compute it | Derived from a third HKDF output of the X25519 secret. A test checks it differs from HKDF(transcript) |
| 9 | M | Placeholder groups (message arrived before the admin's state) dropped real members' messages, and any peer could create unlimited "spam groups" | Placeholders accept messages from anyone until the admin's state arrives; at most 20 placeholders, and further ones are not acknowledged so they are resent later |
| 10 | M | Message and file ids were global, so a group member could deliver a message with a copied id first and suppress the real one | Received messages are stored under `HMAC(sender ‖ id)`; transfers under `xin:<sender>:<fid>`; partial files under a per-sender tag |
| 11 | M | Handshake slow-loris (1 byte every 9 s kept a thread forever) and unlimited parallel handshakes of up to 2 MiB each | One deadline for the whole handshake; 4 KiB maximum before authentication; at most 64 handshakes in total and 6 per IP |
| 12 | M | A recipient could make the sender queue ~11 MB per tiny `file.req`, with no limit (out-of-memory) | One window per file and 4 per connection; the send queue is bounded (4096 frames, then the connection is dropped); the outbox backlog is flushed with pacing |
| 13 | M | Replayed announces could redirect connections. Fake announces could make every client hammer any LAN address/port (e.g. printers on 9100) every 8 s | Announce `ts` must increase per key; the address cannot move while connected or recently good; ports must be ≥ 1024 and not a well-known service port (printers 9100, RDP, databases …); at most 2000 peers with pruning; exponential reconnect backoff (to 5 min); at most 16 parallel connects |
| 17 | M | A hostile timestamp (negative / huge) broke the chat view or dropped the connection, and backdating was unlimited | Timestamps are clamped (no more than 60 s in the future; older than 7 days → receive time); `_time()` is guarded; `OverflowError` is handled |
| 19 | L | `safe_name` edge cases: a long fake extension overflowed the length; `CONIN$`/`COM¹`/`con .txt` were not caught; a check-then-move race could overwrite a file | Extension capped at 20 characters; fuller list of device names; free name reserved with `O_EXCL` before the move |
| 21 | L | The announce signature used `|`-joined fields | Length-prefixed fields with their own context string `lanchat/1 announce-sig\0` |
| 22 | L | Races: pin check vs. registration, double `finish()`, two connections appending the same chunk | One lock around pin + register; a per-file lock; `finish()` runs once |
| 23 | L | A recipient could fake upload progress and flood the UI with events | Requests clamped to real chunks; progress throttled per message |
| 24 | L | `file.cancel` sent the local file path to the peer | Generic reason only |
| 25 | L | Members removed from a group could still download files offered earlier | Group membership is re-checked on every `file.req` |
| 26 | L | Receipts from peers who were not recipients were counted | Ignored |
| 28 | I | Non-ASCII digits typed at login crashed it (`hmac.compare_digest` TypeError) | ASCII digits only |

### Mitigated (some risk remains, documented)

| # | Sev | Finding | What was done | What remains |
|---|---|---|---|---|
| 8 | M | **Trust on first use over a 10,000-number space**: anyone on the LAN can claim numbers of colleagues you have not met yet | At most 3 new numbers per source IP per hour; your own number is refused; contacts show "not verified" until fingerprints are compared | A determined attacker with several IPs can still claim a few numbers before the real person appears. **Compare fingerprints once with each colleague.** The strong fix (an IT-issued signed list of number → key) is a recommended follow-up |
| 14 | M | "LAN only" meant *any* private network: on hotel or home Wi-Fi the laptop announced name and number | `--subnets 10.20.0.0/16,…` or the `LANCHAT_SUBNETS` environment variable (e.g. set by GPO) restricts everything to the office networks; `--no-discovery` turns broadcasting off; the /16 directed broadcast was removed | Without `--subnets` the app still works on any private network. IT should set `LANCHAT_SUBNETS` |
| 15 | M | Disk and store growth; the UI decrypted the whole key-value table every refresh | Key-value prefix index, disk reserve, download limits | No overall quota on the number of messages or contacts |
| 16 | M | The OTP gates only the UI. Keys and the TOTP secret are protected only by DPAPI (your Windows account). Restoring an old `account.bin` resets the lockout | Added an idle auto-lock (10 min) and a **Lock** menu item. This is now stated plainly in the README | Anyone already running as your Windows user can read the keys. Lock Windows (Win+L) |
| 18 | L | At-rest metadata | AAD now binds each row to its conversation and timestamp; bodies are padded to 128 bytes; received message ids are hashed | Message counts and timing per (tagged) conversation are visible in `history.db`; `partial\` and Downloads are plain files (NTFS permissions only) |

### Accepted (by design, documented)

| # | Sev | Finding |
|---|---|---|
| 20 | L | The handshake hellos are cleartext. A sniffer sees *who* connects to whom (number, name, public key), and anyone can connect to an IP to learn which user is there. Message content stays encrypted |
| 27 | I | Doc over-claims were corrected: the per-chunk hash is not a security control; "end-to-end encrypted" is only as strong as fingerprint verification; history metadata is visible (see #18) |
| 29 | I | The non-Windows keystore stores keys in plain text (development only; the product is Windows) |
| 30 | I | During login lockout, a wrong recovery key is reported as "not correct" rather than "locked" |

## What was checked and is fine

- **Handshake (SIGMA-style):** the transcript hashes both full hellos, length-prefixed. Role labels (`init`/`resp`) and the self-key check rule out reflection. The signatures bind both identities to the exchange, which rules out identity mis-binding and unknown-key-share. The all-zero X25519 output is rejected. Keys differ per direction and per session.
- **Channel:** ChaCha20-Poly1305 with a 64-bit counter nonce per direction, so nonces never repeat. Any failure closes the link, which stops replay, reordering and tampering.
- **At rest:** AES-256-GCM with random 96-bit nonces; separate HKDF sub-keys for records and tags; `secure_delete`.
- **DPAPI:** CurrentUser scope, UI forbidden, app-specific entropy.
- **TOTP (RFC 6238):** 160-bit secret, ±1 step window, constant work, codes can't be reused, doubling lockout. The recovery key is about 100 bits, hashed with scrypt.
- **LAN filter:** IPv4-mapped IPv6 is unwrapped; other IPv6 is refused; 0.0.0.0, broadcast, multicast and loopback (unless `--loopback`) are refused; odd IP formats are rejected by Python 3.11. Checked on accept, connect and every datagram.
- **File access:** `file.req` serves only files we offered, and only to their recipients; the partial file path is a fixed-format tag, so no path traversal.

## Libraries, build and CI

| Component | Used for | Assessment |
|---|---|---|
| `cryptography` ≥ 44.0.1 (OpenSSL) | X25519, Ed25519, ChaCha20-Poly1305, AES-GCM, HKDF | Only standard, high-level primitives; no home-made crypto. Floor raised from 43 to 44.0.1 (wheels before it bundled a vulnerable OpenSSL, CVE-2024-12797); CI resolves the newest version and `pip-audit` checks it |
| `PySide6` ≥ 6.7 (Qt) | UI | The main risk was rich-text rendering of untrusted strings (finding #5, fixed). WebEngine and Multimedia are excluded from the exe |
| `qrcode` ≥ 7.4 | QR for the authenticator setup | Local only; it never sees network data |
| Python stdlib | `socket`, `sqlite3`, `json`, `hashlib.scrypt`, `ctypes` (DPAPI) | `json` recursion is handled (#1) |
| PyInstaller (build only) | Single-file exe | The one-file exe unpacks to `%TEMP%\_MEI…` at start; normal for PyInstaller |

Supply chain:
- `pip-audit` scans the requirements on every build and **fails** the build on known vulnerabilities.
- The exact versions bundled are now published as `build-dependencies.txt` next to the exe.

Recommendations (not done):
- Hash-pinned lock file (`pip-compile --generate-hashes`).
- Pin GitHub Actions to commit SHAs instead of tags.
- Sign `LanChat.exe` with a code-signing certificate; today `SHA256SUMS.txt` comes in the same artifact, so it proves integrity of the download, not origin.

## v1.2 review: meetings, OTP-only login, file policy, Windows name and login id

Date: 2026-12-12.

**Scope:**
- `core/meeting.py`, `ui/meeting.py`
- the node changes (`MAX_MEDIA_BYTES`, `close_hooks`, `_on_profile`)
- `core/files.py` allowlist, `core/sysuser.py`, `ui/login.py`, `build_lanchat.py`
- the new tests

**How it was done:** two independent adversarial reviews (core/network and UI/Qt Multimedia), then a check of each finding against the code by the author. Nothing was run locally (Python is not installed on the review PC); the tests run in CI.

### Fixed

| # | Sev | Finding | Fix |
|---|---|---|---|
| M1 | H | **Invite hijack.** A hostile group member could resend a real meeting's id as their own invite. Joiners then sent their mic, camera and screen to that member | An invite is bound to the peer that sent it. The same id from anyone else is refused. Join goes to the host that was shown (`_on_invite`). Test: `test_invite_cannot_be_hijacked` |
| M2 | M | Invite flood: unlimited stacked modal Join prompts, also over the lock screen | ≤ 3 invites per peer per minute (`_invite_allowed`). Only one prompt at a time, none while locked; extra invites go to the status bar (`MainWindow._on_invite`) |
| M3 | M | The participants dict was read without the lock while other threads changed it. A rare `RuntimeError` killed a reader thread and dropped the link | Copied under the lock (`_snapshot`, `info`). Meeting frames are handled in a catch-all (`_on_call`). The reader also catches `AttributeError` / `RuntimeError` per message |
| M4 | M | A participant could get stuck in a meeting that no longer existed, which blocked new meetings | The host answers an unaccepted join with *end*. The host's *end* goes to every member, including invited ones. Join times out after 10 s without a roster. A roster without me means removed. Test: `test_ended_meeting_cannot_be_joined` |
| M5 | M | Members removed from the group kept receiving the meeting | The host re-checks membership every 2 s; removed members get *end* (`_host_members`). Test: `test_removed_member_dropped_from_meeting` |
| M6 | M | No per-sender media rate; the Qt event queue could grow without limit | Per (sender, kind) limits: audio 30/s, video 15/s, screen 3/s, at the host and at participants (`_RateLimit`). The UI keeps only the newest undrawn frame per sender (`_from_network`). Test: `test_media_rate_limited` |
| M7 | M | Media drop counted every queued frame (file chunks too), so audio froze during file sends, while 32 screen frames (~45 MB) could queue | Per-link, per-kind **byte** budget for media only: audio 64 KB, video 1.5 MB, screen 3 MB (`Connection.send`, `MAX_MEDIA_BYTES`) |
| M8 | L | A ghost participant stayed after an app restart; contact updates were lost between two locks | Media/roster for a meeting we are not in is answered with *leave* (once). `_on_profile` uses the same lock as `_check_pin` |
| M9 | L | An error in `_on_connected` left a half-dead link; `_announce_ts` grew from announces that were refused anyway | `_on_connected` runs inside the reader's `try`; the replay timestamp is recorded only for accepted announces |
| U1 | H | Camera/mic failures (privacy settings, device busy in Teams) were silent, so peers were told "camera on" | `error()` checked after `start()`; `QCamera.errorOccurred` and `QAudioSource.stateChanged` turn the feature off and say why |
| U2 | M | The audio format was never checked | `isFormatSupported`; if unsupported, the device is reported and not used |
| U3 | M | Audio delay built up, and a frame was thrown away when the sink was full | The sink is fed while it has room; jitter queues trimmed to ≤ 160 ms; `bytesFree` checked before a frame is taken |
| U4 | M | The meeting window could be deleted inside its own `closeEvent` (PySide crash pattern) | A reference is kept until the next event-loop turn (`meeting_closed`) |
| U5 | M | Locking left the camera and mic live behind the lock screen | `lock()` leaves the meeting first |
| U6 | M | If the window failed to build, the app stayed "in a meeting" | The meeting is left when `MeetingWindow` raises |
| U7 | L | Events were not matched to the current meeting | Matched by meeting id |
| U8–U16 | L | Camera decoded at full 1080p; tile restyled 4×/s; grid re-add; bridge without parent; Quit from lock skipped leave; file-send errors swallowed; FFmpeg camera plugin maybe missing from the exe | Camera format ≤ 640 px; restyle only on change; `removeWidget` first; bridge parented with a `_live` guard; lock leaves the meeting; all send errors reported; `build_lanchat.py` adds the multimedia plugin and FFmpeg DLLs explicitly |

### Accepted / remaining (documented)

| # | Sev | What remains |
|---|---|---|
| R1 | M | **The host is a trusted relay.** It decrypts and re-encrypts every frame. It can see and hear the meeting (it is a participant) and could alter frames or attribute them to another participant. Only start or join meetings hosted by people you trust; the full design (SFrame-style keys, `PHASE2_MEETINGS.md`) would remove this |
| R2 | M | **Screen share sends the whole primary screen**, including chat windows and notifications that pop up. Close private windows before sharing. A window or screen picker is a follow-up |
| R3 | L | No echo cancellation: use headsets in meetings, or others hear themselves |
| R4 | L | Legacy `.doc` / `.xls` / `.ppt` can contain macros, and any ZIP renamed to `.docx` passes the content check. Mark-of-the-Web plus Office Protected View / macro policy are the defence (IT: block macros from the Internet zone by GPO) |
| R5 | L | The login id (`DOMAIN\user`) is reported by the peer's own PC: a modified client can claim any id. Identity is the number + key (fingerprints) |
| R6 | L | Camera, microphone, speaker and screen capture were **not** tested on real hardware (CI has none). Hand testing on office PCs is required before roll-out (checklist in `REVIEW_GUIDE.md`) |

## Recommended for IT before roll-out

1. **Restrict to office networks.** Set `LANCHAT_SUBNETS` (e.g. via GPO), or start the app with `--subnets`, listing the office subnets.
2. **Firewall.** Allow `LanChat.exe` on TCP 47800 and UDP 47801 for the Domain/Private profile and the local subnet only.
3. **Verify keys.** Ask users to compare fingerprints (🔑) once with the colleagues they work with.
4. **Lock PCs.** Keep Windows screen lock on; LAN Chat also locks itself after 10 minutes idle.
5. **Optional follow-up:** an IT-signed staff list (number → key) to replace trust on first use.
6. **Office macros.** Block macros in files from the Internet zone (GPO). LAN Chat marks every received file Zone 3.
7. **Meetings.**
   - Allow desktop apps to use the camera and microphone (Privacy settings).
   - Recommend headsets.
   - Use wired PCs as hosts for large meetings.
   - Before sharing the screen, close private windows.
