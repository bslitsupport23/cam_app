# LAN Chat: what it is built with, and why

This document lists every technology, library, protocol, Windows API and file
LAN Chat uses. A reviewer can use it to check the design without reading all
the code first. For the function-by-function map, see [REVIEW_GUIDE.md](REVIEW_GUIDE.md).
For the threat model and findings, see [SECURITY_REVIEW.md](SECURITY_REVIEW.md).

> **Short version (Hinglish):** Python 3.11 + 3 libraries, aur kuch nahi.
> - **PySide6 (Qt):** screens, camera, mic, speaker.
> - **cryptography (OpenSSL):** saari encryption.
> - **qrcode:** sirf setup ka QR.
>
> Koi server nahi, koi cloud nahi, internet nahi, Active Directory se koi baat nahi.
> Sirf office LAN pe ek PC doosre PC se seedha baat karta hai.
> Ports: TCP 47800 (chat, files, meetings) aur UDP 47801 (dhoondhna).

---

## 1. Runtime and libraries

| Component | Version | Used for | Why this one |
|---|---|---|---|
| Python | 3.11 (CI and exe) | the whole app | Same stack as MeetingRecorder; stdlib has sockets, sqlite3, hashlib, ctypes |
| **PySide6** (Qt for Python) | ≥ 6.7 | windows and dialogs (QtWidgets); camera, microphone, speaker (QtMultimedia); screen capture (`QScreen.grabWindow`); JPEG encode/decode (`QImage`) | Official Qt binding (LGPL). One library covers both UI and media, so no extra codec library is needed |
| **cryptography** | ≥ 44.0.1 | X25519, Ed25519, ChaCha20-Poly1305, AES-256-GCM, HKDF-SHA256 | Maintained by PyCA. A thin layer over OpenSSL; only high-level, standard primitives are used, with no home-made crypto. 44.0.1 is the floor because older wheels bundled an OpenSSL with CVE-2024-12797 |
| **qrcode** | ≥ 7.4 | QR image for linking the authenticator app at setup | Pure Python, offline, never sees network data |
| PyInstaller | latest (build only) | single `LanChat.exe` | Same tool as MeetingRecorder |
| pip-audit | latest (CI only) | fails the build on known vulnerable dependencies | Supply-chain check |
| cyclonedx-bom | latest (CI only) | writes the CycloneDX SBOM of the bundled packages | CERT-In SBOM guidelines |

Python standard library modules and their purpose:
- `socket`: TCP and UDP
- `threading`, `queue`: network threads
- `sqlite3`: history database
- `json`: wire format
- `hashlib`: SHA-256 and scrypt
- `hmac`: tags and OTP
- `base64`, `secrets`, `uuid`
- `ctypes`: Windows APIs
- `winreg`: reads the local logon cache
- `ipaddress`: LAN filter
- `unicodedata`: name cleaning
- `audioop`: optional mixing speed-up; a fallback is used if it is missing

**Not used, on purpose:**
- no web server, HTTP client or browser engine (QtWebEngine is excluded from the exe)
- no LDAP/AD client, no cloud SDK
- no `pickle`, `eval` or `shell=True`
- no FFmpeg, OpenCV or NumPy (excluded from the exe)

## 2. What talks to what

```
        office LAN only (10/8, 172.16/12, 192.168/16, 169.254/16; optionally only --subnets)

   PC A ── UDP 47801 broadcast + multicast 239.255.80.80 (TTL 1) ──►  every PC: "I am here" (signed)
   PC A ◄────────────── TCP 47800, one encrypted link per pair ──────► PC B
                         chat · receipts · groups · files · meetings

   Nothing goes to the internet, to a server, or to Active Directory.
```

| Flow | Transport | Content | Protection |
|---|---|---|---|
| Discovery | UDP 47801: broadcast to 255.255.255.255 and the /24, plus multicast 239.255.80.80 with TTL 1, every 5 s | number, name, TCP port, public key, time | Ed25519 signature, age ≤ 120 s, replay check, LAN-only source, port rules |
| Handshake | TCP 47800, the first 3 frames | hellos (number, name, keys) in clear, plus signatures | SIGMA: X25519 ephemeral DH + Ed25519 signatures over the transcript |
| Everything else | the same TCP link | JSON messages | ChaCha20-Poly1305 per direction, counter nonce: any change, replay or reorder closes the link |
| Meetings | the same TCP links, star-shaped through the host PC | audio PCM / camera JPEG / screen JPEG frames | the same link encryption; the host stamps the sender; only group members |

The address filter (`core/netfilter.py`) runs on every accept, connect and
datagram. It allows private IPv4 only: no public addresses and no IPv6
(IPv4-mapped addresses are unwrapped first).

## 3. Cryptography, in one table

| Purpose | Algorithm | Where |
|---|---|---|
| Identity (one per profile) | Ed25519 key pair; fingerprint = 60 digits from SHA-256 | `core/identity.py` |
| Key agreement per connection | X25519 (ephemeral, so forward secrecy) | `core/crypto.py` `_keys` |
| Session keys | HKDF-SHA256(salt = transcript hash) produces 96 bytes: key A→B, key B→A, exporter | `core/crypto.py` |
| Channel encryption | ChaCha20-Poly1305, 96-bit nonce = 4 zero bytes + 64-bit counter | `CipherState` |
| History at rest | AES-256-GCM with random 96-bit nonces; HMAC-SHA256 tags instead of plaintext ids | `core/store.py` |
| Keys at rest | Windows DPAPI (CurrentUser, app entropy) | `core/keystore.py` |
| Login | TOTP RFC 6238 (HMAC-SHA1, 6 digits, 30 s, ±1 step), 160-bit secret | `core/otp.py` |
| Recovery key | about 100 random bits, stored as scrypt(N=2^14, r=8, p=1) | `core/account.py` |
| File integrity | SHA-256 of the whole file, from the offer | `core/files.py` |

Trust model: **trust on first use**. The first key seen for a number is
pinned. Users compare the 60-digit fingerprint once (🔑 → *Mark as verified*).
A later different key is refused until the user accepts that exact key.

## 4. Windows APIs used (all local to the PC)

| API / place | Why | Network? |
|---|---|---|
| `CryptProtectData` / `CryptUnprotectData` (crypt32) | protect `account.bin` (keys, OTP secret) with the Windows account | no |
| Registry `HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Authentication\LogonUI` (`SessionData\<id>\LoggedOnDisplayName`, `LastLoggedOnDisplayName`, `…SAMUser`) | the user's display name, as Windows cached it at sign-in | no: a registry read |
| `NetUserGetInfo(NULL, user, 10)` (netapi32) | full name of a **local** account (skipped for domain accounts) | no: `NULL` means this PC's own database |
| `ProcessIdToSessionId` (kernel32) | which logon session's cache to read | no |
| Env `USERNAME`, `USERDOMAIN`, `COMPUTERNAME` | login id `DOMAIN\user`; domain vs local account | no |
| NTFS stream `file:Zone.Identifier` | Mark-of-the-Web (ZoneId=3) on received files, so SmartScreen / Office Protected View apply | no |
| `explorer /select,<path>` | "Show in folder" (local path only, argument list, no shell) | no |
| Windows privacy settings | the camera and microphone need "Let desktop apps access…" | no |

**Active Directory:** LAN Chat never contacts a domain controller.
`GetUserNameEx(NameDisplay)`, LDAP and `DsGetDcName` are deliberately not
used, and a test (`test_sysuser.test_no_directory_calls`) checks this.

## 5. What is stored, and where

| Path | Content | Protection |
|---|---|---|
| `%LOCALAPPDATA%\LanChat\<profile>\account.bin` | number, Ed25519 seed, data key, OTP secret, recovery hash, lockout counter | DPAPI (only this Windows user on this PC) |
| `…\history.db` (SQLite, WAL) | messages, outbox, contacts, pinned keys, groups, transfer state | each row AES-256-GCM, bound to its chat and time; ids are HMAC tags; padded to 128 bytes |
| `…\partial\*.part` | unfinished downloads | NTFS permissions; names are HMAC tags |
| `…\instance.lock` | one instance per profile | |
| `%USERPROFILE%\Downloads\LAN Chat\` | received files | Mark-of-the-Web; only allowed types |
| `…\logs\security-YYYY-MM.log` (or `LANCHAT_LOG_DIR\<user>_<profile>\`) | security events for IT. Never contains message text, file contents, OTP codes or keys | plain JSON lines, so IT can read them; a SHA-256 hash chain shows deleted or edited lines (`audit.verify`); kept ≥ 180 days (default 190) |

Nothing is written to the registry. Uninstalling means deleting the exe and the folders above.

## 6. Features and the code behind them

| Feature | Main code | Notes |
|---|---|---|
| Login (first time: number + QR + OTP; then OTP only) | `ui/login.py`, `core/account.py`, `core/otp.py` | name from Windows (`core/sysuser.py`), read-only |
| Discovery and contacts | `core/node.py` discovery and connect section, `core/protocol.py` announce | the contact list shows name, number and Windows login id (sent encrypted) |
| 1:1 and group chat, receipts, offline queue | `core/node.py` chat and groups sections, `core/store.py` outbox | admin-only group changes; group id bound to the admin key |
| File sharing | `core/files.py`, `core/node.py` files section | **only** JPG/PNG/GIF/BMP/WEBP/TIFF, PDF, DOC/DOCX, XLS/XLSX, PPT/PPTX/PPS/PPSX; the content must match the type; resumable; SHA-256 checked; ≤ 25 MB auto-download |
| Meetings: audio, camera, screen share | `core/meeting.py`, `ui/meeting.py` | the host relays; ≤ 32 people; only members |
| Idle lock | `ui/main_window.py` `lock` | after 10 min (not during a meeting) |
| Security log (CERT-In) | `core/audit.py` | logins, key pins/changes, refused connections, files sent/received/blocked, meetings, screen share; throttled; chained hashes |
| Usage rules + privacy notice (DPDP) | `core/notice.py`, `ui/notice.py` | must be accepted once; asked again when the text changes; office text via `LANCHAT_NOTICE_FILE` |
| Retention | `Node.purge_old`, `Store.purge_before` | `--retention-days` / `LANCHAT_RETENTION_DAYS`; 0 = keep |
| Licence notice | `core/licences.py`, `build_lanchat.write_licences` | "Licences" menu; full texts next to the exe |

### Meeting media formats

| Stream | Format | Rate | Approx. bandwidth |
|---|---|---|---|
| Audio | 16 kHz mono 16-bit PCM, 40 ms frames (1280 B); sent only while speaking | 25 frames/s | ~0.35 Mbit/s per speaker (base64 + JSON) |
| Camera | JPEG 320×240, quality 55 | ≤ 10 fps | ~0.5–1 Mbit/s |
| Screen | JPEG ≤ 1440 px wide, quality 60→30 to fit ≤ ~1 MB | 2 fps | ~2–4 Mbit/s |

The host PC receives one stream per participant and sends N−1 copies.
Example: 20 people, 5 cameras on, 1 screen share, 3 speakers. The host uploads
about 19 × (5 × 0.8 + 3 + 3 × 0.35) ≈ 150 Mbit/s, which is fine on wired
gigabit but not on Wi-Fi. Use a wired PC as host for big meetings.

## 7. Threads

The table is in [REVIEW_GUIDE.md §1](REVIEW_GUIDE.md#1-big-picture).

Rules:
- Qt widgets are touched only on the GUI thread. Network events reach the UI through Qt queued signals (`Bridge`, `MediaBridge`).
- Long jobs run on their own threads: hashing a file to send, the final hash check of a received file, the outbox flush.

## 8. Build, test and release

| Step | Tool | Detail |
|---|---|---|
| Tests | `python lanchat/run_tests.py` (unittest) | crypto, protocol, LAN filter, files, store, account, live nodes on 127.0.0.1, meetings, policy, security log, retention, notice, UI offscreen |
| Vulnerability scan | `pip-audit` | fails the build on a known CVE |
| Build | `python lanchat/build_lanchat.py` | PyInstaller one-file, windowed; bundles QtMultimedia; excludes WebEngine, NumPy, OpenCV, tkinter |
| CI | `.github/workflows/lanchat.yml` | windows-latest, Python 3.11, `QT_QPA_PLATFORM=offscreen`, read-only token |
| SBOM | `cyclonedx-bom` (`cyclonedx-py environment`) | CycloneDX JSON of the runtime packages only (clean venv), per the CERT-In SBOM guidelines |
| Artifacts | `LanChat.exe`, `SHA256SUMS.txt`, `build-dependencies.txt` (exact bundled versions), `LanChat-sbom.cdx.json`, `THIRD_PARTY_LICENSES.txt` | kept 30 days |

**What the tests cannot cover:**
- real cameras, microphones, speakers and screens (CI has none)
- real multi-PC networks: broadcast across switches, firewalls, Wi-Fi
- performance with 20+ people

These must be tried by hand on office PCs before roll-out (see the checklist in REVIEW_GUIDE.md).

## 9. Ports and firewall (for IT)

| Port | Protocol | Direction | Purpose |
|---|---|---|---|
| 47800 | TCP | in + out, LAN only | encrypted links: chat, files, meetings |
| 47801 | UDP | in + out, LAN only | discovery announcements (`--no-discovery` turns them off) |

Recommended firewall rule:
- program `LanChat.exe` only
- Domain/Private profile
- remote address = office subnets
- never forward these ports to the internet

Restrict the app itself with `LANCHAT_SUBNETS` or `--subnets`.
