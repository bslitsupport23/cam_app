# LAN Chat 1.0 — office messenger, peer-to-peer, LAN only

A WhatsApp-style chat app for the office network. There is **no server**: every
PC finds its colleagues on the local subnet and talks to them directly. All
traffic is end-to-end encrypted and the app refuses to talk to any address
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

1. Enter your name and your 10-digit mobile number (must start with `898687`).
2. On your phone open Google Authenticator / Microsoft Authenticator, tap **+**
   and scan the QR code. Type the 6-digit OTP it shows.
3. Write down the **recovery key**. You need it if you lose your phone
   (*Lost phone…* on the login screen).

From then on: mobile number + current OTP to open the app. Each OTP works once;
after 5 wrong tries the login is locked for 30 s, doubling each time (max 15 min).

## Daily use

- **Contacts** tab: everybody running LAN Chat on the subnet (🟢 online).
  Click a contact to chat. *Add by IP* connects directly when the network
  blocks broadcast (e.g. different VLAN): `192.168.1.25` or `192.168.1.25:47800`.
- **Chats** tab: conversations, newest first, with unread counts.
- Messages to someone who is offline are kept (🕓) and delivered automatically
  when they come online. ✓ = sent, ✓✓ = delivered, ✓✓ ⬇ = file downloaded.
- **📎** sends a file (any size). Transfers resume where they stopped if the
  connection or a PC drops. Received files go to `Downloads\LAN Chat`.
- **👥 New group**: name + members. The creator is the group admin and can
  rename it and add/remove members (*Group info*). Removed members stop
  receiving messages.
- **Verify key**: compare the 60-digit number with your colleague (in person
  or by phone). If it matches, *Mark as verified* (✔). If someone's key ever
  changes, LAN Chat stops sending to them and warns you until you accept it.

Testing on one PC: `LanChat.exe --profile second --loopback` starts a second,
independent profile (own login, keys, history) that can talk to the first one
over 127.0.0.1.

## How it works

| Part | Design |
|---|---|
| Identity | Ed25519 key pair per profile, bound to the mobile number. Pinned on first contact (TOFU); fingerprint shown for verification. |
| Discovery | Signed UDP announcement every 5 s to broadcast (`255.255.255.255`, subnet) and multicast `239.255.80.80` (TTL 1), port 47801. Unsigned, stale or tampered announcements are dropped. |
| Transport | TCP port 47800 (falls back to a free port). One connection per pair of PCs. |
| Handshake | SIGMA-style: ephemeral X25519 + Ed25519 signatures over the transcript → forward secrecy and mutual authentication (see `core/crypto.py`). |
| Encryption | ChaCha20-Poly1305 per direction with counter nonces: modified, replayed, reordered or dropped frames break the connection. |
| LAN-only | `core/netfilter.py`: every address we send to / accept from must be in 10/8, 172.16/12, 192.168/16 or 169.254/16. Public IPs, IPv6, multicast-as-peer are refused. |
| Offline queue | Every outgoing frame is stored in the encrypted outbox until the peer acknowledges it, then deleted. |
| Groups | Group state (name, members, version) is published by the admin to every member; members accept state only from the admin and only with a higher version. Messages are fanned out by the sender to each member. |
| Files | Offer (name, size, SHA-256) → receiver pulls 16-chunk windows of 256 KiB; each chunk has its own SHA-256; only whole verified chunks are kept on disk; the whole file is checked against the offer before it appears in Downloads. |
| Storage | `%LOCALAPPDATA%\LanChat\<profile>\`: `account.bin` (DPAPI-protected keys + OTP secret), `history.db` (SQLite; every row AES-256-GCM encrypted, conversation ids replaced by HMAC tags), `partial\` (unfinished downloads). |

Limits worth knowing: the OTP protects the app on *this* PC. With no server, a
colleague's mobile number cannot be proven to you over the network — that is
why keys are pinned and should be verified once in person.

## Development

```
pip install -r lanchat/requirements.txt
python lanchat/main.py                 # run
python lanchat/run_tests.py            # tests (protocol, crypto, numbers, LAN filter, files, live nodes, UI)
python lanchat/build_lanchat.py        # LanChat.exe -> dist-lanchat/
```

Layout: `core/` (no Qt: otp, netfilter, identity, crypto, protocol, store,
files, node, account, keystore), `ui/` (PySide6), `tests/`, `docs/`.
