# LAN Chat 1.2 — office messenger, peer-to-peer, LAN only

A WhatsApp-style chat app for the office network. There is **no server**: every
PC finds its colleagues on the local subnet and talks to them directly. All
message content is end-to-end encrypted and the app refuses to talk to any address
outside the private LAN ranges.

> LAN Chat is a separate app from MeetingRecorder. MeetingRecorder stays fully
> offline; nothing in `main.py` / `app/` was changed for LAN Chat.

## Get the exe

Every push that touches `lanchat/` runs **LAN Chat (tests + exe)** on GitHub
Actions. Open the run → *Artifacts* → `LanChat-<n>` → `LanChat.exe`
(+ `SHA256SUMS.txt`). Copy it to each PC; nothing needs to be installed.

On first start Windows Firewall asks whether LAN Chat may use the network:
allow it on **Private networks** (domain/office) only.

## First run (each PC)

1. Enter your 10-digit mobile number (must start with `898687`). Your name is
   taken from your Windows sign-in on this PC (the Active Directory display name
   Windows already cached at sign-in, else the login name; LAN Chat never queries
   AD itself). It cannot be typed, and it is refreshed at every start.
2. On your phone open Google Authenticator / Microsoft Authenticator, tap **+**
   and scan the QR code. Type the 6-digit OTP it shows.
3. Write down the **recovery key**. You need it if you lose your phone
   (*Lost phone…* on the login screen).

From then on only the current OTP is asked: the app already knows your number and
shows your name (the profile belongs to your Windows account). Each OTP works once;
after 5 wrong tries the login is locked for 30 s, doubling each time (max 15 min).

## Daily use

- **Contacts** tab: everybody running LAN Chat on the subnet (🟢 online), with
  their mobile number and Windows login ID (`DOMAIN\user`, no PC name). The
  login ID is sent only inside the encrypted channel, never in the clear.
  Click a contact to chat. *Add by IP* connects directly when the network
  blocks broadcast (e.g. different VLAN): `192.168.1.25` or `192.168.1.25:47800`.
- **Chats** tab: conversations, newest first, with unread counts.
- Messages to someone who is offline are kept (🕓) and delivered automatically
  when they come online. ✓ = sent, ✓✓ = delivered, ✓✓ ⬇ = file downloaded.
- **📎** sends a file. **Only pictures (JPG, PNG, GIF, BMP, WEBP, TIFF), PDF,
  Word (`.doc/.docx`), Excel (`.xls/.xlsx`) and PowerPoint (`.ppt/.pptx/.pps/.ppsx`)
  are allowed.** Macro files (`.docm`, `.xlsm` …), programs, scripts, archives
  and everything else are refused, on sending *and* on receiving. The content
  must also match the type: a program renamed to `report.pdf` is blocked (⛔).
  Transfers resume where they stopped if the
  connection or a PC drops. Received files go to `Downloads\LAN Chat`:
  files up to 25 MB download automatically, bigger ones only when you click
  **Download**. Received files are marked as coming from outside (Windows
  SmartScreen / Office Protected View apply).
- **👥 New group**: name + members. The creator is the group admin and can
  rename it and add/remove members (*Group info*). Removed members stop
  receiving messages.
- **📹 Meeting** (in a group or a 1:1 chat): starts a video meeting. The online
  members get a *Join* popup.
  - Controls: 🎤 mute/unmute, 📷 camera on/off, 🖥 share your screen (one sharer
    at a time), *Invite again* (host) for members who came online later.
  - The person who starts the meeting is the **host**: everybody's audio and
    video go to the host PC, which forwards them to the others. Keep the host on
    a wired, fast PC for big meetings. If the host leaves, the meeting ends.
  - Media travels over the same LAN-only, authenticated and encrypted links as
    chat, and only members of the group can join.
  - The host relays the media, so the host can see and hear it, like every
    participant. Silence is not sent, which keeps the LAN load low.
  - Rough load per participant: camera about 0.5–1 Mbit/s, screen share about
    2–4 Mbit/s. The host needs about N × that, which is fine on a 1 Gbit LAN
    for 20+ people when most cameras are off.
  - Windows must allow desktop apps to use the camera and microphone
    (Settings → Privacy & security).
- **Verify key**: compare the 60-digit number with your colleague (in person
  or by phone). If it matches, *Mark as verified* (✔). Until you do, anyone on
  the LAN could have claimed that number first. If someone's key ever
  changes, LAN Chat stops sending to them and shows the new key's number;
  accept it only after your colleague reads the same number from their 🔑 screen.
- The app locks itself after 10 minutes without input (or **Lock** in the
  menu); unlock with the OTP.

Testing on one PC: `LanChat.exe --profile second --loopback` starts a second,
independent profile (own login, keys, history) that can talk to the first one
over 127.0.0.1.

## How it works

| Part | Design |
|---|---|
| Identity | Ed25519 key pair per profile, bound to the mobile number. Pinned on first contact (TOFU); fingerprint shown for verification. |
| Discovery | Self-signed UDP announcement every 5 s to broadcast (`255.255.255.255`, /24) and multicast `239.255.80.80` (TTL 1), port 47801. Malformed, stale, replayed or tampered announcements are dropped. The signature proves possession of the key, not ownership of the number. |
| Transport | TCP port 47800 (falls back to a free port). One connection per pair of PCs. |
| Handshake | SIGMA-style: ephemeral X25519 + Ed25519 signatures over the transcript → forward secrecy and mutual authentication (see `core/crypto.py`). |
| Encryption | ChaCha20-Poly1305 per direction with counter nonces: modified, replayed, reordered or dropped frames break the connection. |
| LAN-only | `core/netfilter.py`: every address we send to / accept from must be in 10/8, 172.16/12, 192.168/16 or 169.254/16. Public IPs, IPv6, multicast-as-peer are refused. Optional `--subnets` narrows this to the office networks. |
| Offline queue | Every outgoing frame is stored in the encrypted outbox until the peer acknowledges it, then deleted. |
| Groups | Group state (name, members, version) is published by the admin to every member; members accept state only from the admin and only with a higher version. Messages are fanned out by the sender to each member. |
| Files | Offer (name, size, SHA-256) → receiver pulls 16-chunk windows of 256 KiB; every frame is authenticated by the channel; only whole chunks are kept on disk; the whole file must match the SHA-256 from the offer before it appears in Downloads (then tagged Zone 3). |
| Storage | `%LOCALAPPDATA%\LanChat\<profile>\`: `account.bin` (DPAPI-protected keys + OTP secret), `history.db` (SQLite; every row AES-256-GCM encrypted and bound to its chat and time, padded; conversation ids replaced by HMAC tags), `partial\` (unfinished downloads). |

For IT: start with `--subnets 10.20.0.0/16,192.168.5.0/24` or set the
`LANCHAT_SUBNETS` environment variable (e.g. by GPO) so LAN Chat works only on
the office networks and stays silent on hotel or home Wi-Fi. `--no-discovery`
turns broadcasting off completely (connect with *Add by IP*).

Government / office policy settings (environment variables can be set by GPO;
see [docs/GOVT_DEPLOYMENT_CHECKLIST.md](docs/GOVT_DEPLOYMENT_CHECKLIST.md)):

| Setting | What it does |
|---|---|
| `--retention-days N` / `LANCHAT_RETENTION_DAYS` | delete chat messages older than N days (checked at start and every 6 h). `0` (default) keeps them. Files already in Downloads are not deleted |
| `LANCHAT_LOG_DIR` | folder for the security log (default `%LOCALAPPDATA%\LanChat\<profile>\logs`). One sub-folder per Windows user and profile |
| `LANCHAT_LOG_KEEP_DAYS` | how long log files are kept (default 190, minimum 180, as CERT-In requires) |
| `LANCHAT_NOTICE_FILE` | a UTF-8 text file with the office's own usage rules / privacy notice. It replaces the built-in text; `{retention}` and `{logdir}` are filled in. Users accept it once, and again whenever it changes |

The security log (`security-YYYY-MM.log`, one JSON line per event) records:
- logins, failed logins and lockouts
- key pins, key changes and verifications
- refused connections and identities
- files sent, received and blocked (name, size, SHA-256)
- group changes, meetings and screen sharing
- retention clean-ups, app start, stop and lock

It **never** holds message text, file contents, OTP codes or keys. Each line
carries a hash chained to the previous line, so a deleted or edited line is
detectable.

The release also contains:
- `LanChat-sbom.cdx.json`: a CycloneDX SBOM
- `THIRD_PARTY_LICENSES.txt`: the licence texts, including the LGPL notice for Qt; also under the **Licences** menu

Limits worth knowing (full list: [docs/SECURITY_REVIEW.md](docs/SECURITY_REVIEW.md)):

- With no server, a colleague's number cannot be proven over the network. Keys
  are pinned on first contact (at most 3 new numbers per PC address per hour),
  so compare fingerprints once in person.
- The OTP only gates the app window. The keys and history are protected by
  Windows (DPAPI): anyone already logged in as you can read them. Lock Windows.
- Message content is end-to-end encrypted, but who talks to whom (number,
  name) is visible to someone sniffing the LAN, and `history.db` shows how many
  messages each (unnamed) chat has and when.
- Downloaded files are ordinary files in `Downloads\LAN Chat` (Mark-of-the-Web applies, see above).

## Development

```
pip install -r lanchat/requirements.txt
python lanchat/main.py                 # run
python lanchat/run_tests.py            # tests (protocol, crypto, numbers, LAN filter, files, live nodes, UI)
python lanchat/build_lanchat.py        # LanChat.exe -> dist-lanchat/
```

Layout: `core/` (no Qt: otp, netfilter, identity, crypto, protocol, store,
files, node, account, keystore), `ui/` (PySide6), `tests/`, `docs/`.

Reviewing the code? Start with [docs/REVIEW_GUIDE.md](docs/REVIEW_GUIDE.md):
file and function map, data flows, security checkpoints and a checklist.
