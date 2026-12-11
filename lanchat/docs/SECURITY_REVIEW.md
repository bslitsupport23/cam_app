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

## Recommended for IT before roll-out

1. **Restrict to office networks.** Set `LANCHAT_SUBNETS` (e.g. via GPO), or start the app with `--subnets`, listing the office subnets.
2. **Firewall.** Allow `LanChat.exe` on TCP 47800 and UDP 47801 for the Domain/Private profile and the local subnet only.
3. **Verify keys.** Ask users to compare fingerprints (🔑) once with the colleagues they work with.
4. **Lock PCs.** Keep Windows screen lock on; LAN Chat also locks itself after 10 minutes idle.
5. **Optional follow-up:** an IT-signed staff list (number → key) to replace trust on first use.
