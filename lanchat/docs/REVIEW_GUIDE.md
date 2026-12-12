# LAN Chat: guide for human code review

This guide is for a person reviewing LAN Chat 1.1. It covers:
- where each file lives and what each function does
- how data flows from login to message, group and file
- where the security checks sit
- what to check, in a suggested reading order

Line numbers are for this version (they drift as the code changes; search for the function name).

> **Short version (Hinglish):** Pura app `lanchat/` folder me hai. `core/` me
> saara logic hai (Qt nahi). `ui/` sirf screens. `node.py` dil hai: discovery,
> connection, chat, group aur file sab yahin. Security ka core
> `crypto.py` (handshake + encryption), `netfilter.py` (sirf LAN IP) aur
> `node.py` ke `_check_pin` / `_on_group` / `_on_file_*` me hai. Review
> karne ka order neeche "Reading order" me diya hai.

MeetingRecorder (`main.py`, `app/` at the repo root) is a separate app and
is **not** touched by LAN Chat. The reviewer should confirm that `git diff main -- app main.py`
is empty.

---

## 1. Big picture

```
 main.py ──► ui/login.py (SetupDialog / LoginDialog)   ── core/account.py (Profile: OTP, keys)
    │
    ├──► core/store.py   Store(history.db, data_key)    ── encrypted SQLite
    ├──► core/node.py    Node(identity, store, ...)     ── all networking + chat logic
    └──► ui/main_window.py MainWindow(node)             ── shows node events

 node.py uses:
   protocol.py  frames, JSON messages, signed UDP announce
   crypto.py    handshake (X25519 + Ed25519) and ChaCha20-Poly1305 channel
   netfilter.py "is this a private LAN address?"
   files.py     chunked file transfer, safe file names, Mark-of-the-Web
   otp.py       number format (898687xxxx)
   identity.py  Ed25519 key pair, fingerprint
```

Threads (all daemon, started in `Node.start`):

| Thread | Function | What it does |
|---|---|---|
| `lc-accept` | `_accept_loop` | accepts TCP connections, one handshake thread each |
| `lc-disc` | `_discovery_loop` | receives UDP announces |
| `lc-announce` | `_announce_loop` | sends our announce every 5 s |
| `lc-maint` | `_maintenance_loop` | pings, drops dead links, reconnects, prunes tables |
| `lc-rx-*` / `lc-tx-*` | `_run_connection` / `Connection._writer` | one reader and one writer per connection |
| `lc-flush` | `_flush_outbox` | sends the offline queue after a connect |
| `lc-verify` | `_finish_incoming` → `_finish_now` | final SHA-256 check of a received file |
| `lc-send-file` | `MainWindow.send_file` | hashes a file to send, off the UI thread |

The UI never touches sockets. Node calls `on_event(kind, data)` from network
threads; `ui/main_window.py` `Bridge` re-posts it to the Qt thread.

---

## 2. Data flows (follow these when reviewing)

### 2.1 First start and login
1. `main.py:main`: parses flags, calls `netfilter.set_office_subnets`, locks the profile (`QLockFile`).
2. No profile yet: `ui/login.py:SetupDialog`.
   - The name is read from the Windows account (`sysuser.system_name`, read-only). It takes the number (`otp.mobile_problem`), then shows the QR (`otp.provisioning_uri`).
   - The user types the OTP (`otp.match_step`), then `Profile.create` makes the Ed25519 key, the data key and the recovery key.
   - Everything goes into `account.bin` via `keystore.write_secret` (DPAPI).
3. Profile exists: `LoginDialog`, then `Profile.verify_login`.
   - Each OTP step is usable once (`last_step`).
   - Lockout is in `_fail`.
4. The profile name is synced with `sysuser.system_name()` (follows a renamed Windows account).
5. `Store(history.db, profile.data_key())`, then `Node(...)`, then `MainWindow`, then `node.start()`.

### 2.2 Discovery to connection
1. `_announce_loop`: `protocol.make_announce` signs (number, name, port, pub, ts) with Ed25519.
2. `_discovery_loop`: drops datagrams from non-LAN IPs or of too-large size, then calls `parse_announce`.
   - `parse_announce` never raises. It checks the signature, age (≤120 s), number format and port rules.
3. `_on_announce`:
   - drops replays (`_announce_ts`)
   - ignores an announce whose key differs from the pinned key
   - applies the new-identity rate limit
   - stores the address in `_peers`, then calls `_try_connect`
4. `_try_connect` (backoff), then `_connect` (thread, `MAX_CONNECTS`), then `_run_connection(initiator=True)`.
5. Incoming side: `_accept_loop` → `_handshake` (limits: 64 total / 6 per IP) → `_run_connection(initiator=False)`.
6. `_run_connection`:
   - runs `crypto.client_handshake` / `server_handshake`
   - `_check_pin`: TOFU pin, or refuse plus a "key changed" warning
   - `_register`: one connection per peer, choosing `Connection.preferred` if both sides dialled
   - then reads frames (`session.open`) and calls `_dispatch`
7. `_on_connected`:
   - flushes the outbox
   - resumes accepted downloads
   - re-sends any "downloaded" receipts that were not sent

### 2.3 Text message
- Send: `send_text` → `_targets(conv)` (1 peer or the group members) → store message → `_send_or_queue` per peer.
  - `_send_or_queue` puts the frame in the outbox first, then sends it if the peer is online.
- Receive: `_dispatch` → `_on_msg`.
  - For a group message, `_group_for_incoming` checks membership or creates a placeholder.
  - The local id comes from `_in_id` (scoped to the sender). `clamp_ts` fixes the time. Then `add_message`, then ACK.
- ACK: `_on_ack` → `store.unqueue` → status `delivered` (✓✓). Receipts from non-recipients are ignored.

### 2.4 Groups
- `create_group`: random nonce, `make_gid(admin number, admin key, nonce)`, then `_publish_group` to every member.
- `_change_group` (rename / add / remove): admin only (`_admin_group`), version+1, publish.
- Receive, in `_on_group`:
  - accepted only if the sender is the admin
  - `make_gid(sender, sender's pinned key, nonce) == id`
  - version higher than the one we have
  - then `_apply_group`, plus system lines from `_describe_change`

### 2.5 File transfer
- Send: `send_file` → `files.check_type` (office allowlist + real content) → `files.make_offer` (hashes the whole file) → stored as `xout:<fid>` → `file.offer` to targets.
- Receive: `_on_file_offer` → `check_offer` → record `xin:<peer>:<fid>`.
  - A type not on the allowlist is stored as `blocked` and never downloaded.
  - After download, `IncomingFile(strict=True)` checks that the first bytes match the type. If not, the file is deleted and marked `blocked`.
  - If size ≤ 25 MB, fewer than 4 active downloads and the disk has room → `accepted`.
  - Otherwise status `offered`, and the user clicks Download (`accept_file`).
- `_start_download` → `_request` sends `file.req {idx, n}` (window of 16 × 256 KiB).
- Sender `_on_file_req` checks, in order:
  1. the file is ours and the peer is a recipient
  2. the peer is still a group member
  3. one window per file, at most 4 per connection
  4. the file size is unchanged
  - Then it sends `file.chunk` frames.
- Receiver `_on_file_chunk` → `IncomingFile.accept_chunk`.
  - It appends only the next whole chunk, then asks for the next window.
- When complete, `_finish_incoming` starts a thread that runs `_finish_now` → `IncomingFile.finish`:
  1. SHA-256 must match the offer
  2. `safe_name`
  3. `unique_path` (O_EXCL)
  4. move the file
  5. `mark_of_the_web` (Zone 3)
  - After that, the message status is `received` and an `ack file_done` goes to the sender (✓✓ ⬇).
- Resume: the `.part` file stays in `partial\`. After a reconnect, `_on_connected` → `_start_download` continues from `next_index()`.

---

## 3. File-by-file map

### `lanchat/main.py`
| Function | Line | Does |
|---|---|---|
| `parse_args` | 23 | flags: `--profile --port --loopback --downloads --subnets --no-discovery` |
| `main` | 36 | Qt app, office subnets, profile lock, login, Store + Node + MainWindow, cleanup |

### `core/otp.py` (numbers and TOTP)
| Function | Line | Does |
|---|---|---|
| `normalize_mobile` | 29 | typed input → 10 digits (strips +91, spaces, dashes) |
| `mobile_problem` | 41 | error text for a typed number, or `None`; ASCII digits only |
| `is_wire_mobile` | 54 | **security**: a number from the network must be exactly `898687[0-9]{4}` |
| `new_secret` / `pretty_secret` | 67 / 71 | 160-bit TOTP secret, shown in groups of 4 |
| `code_at` / `current_step` | 80 / 87 | RFC 6238 code for a time step |
| `match_step` | 91 | which step (±1) the code matches; constant-time compare |
| `provisioning_uri` | 104 | `otpauth://` URI for the QR |

### `core/netfilter.py` (LAN only)
| Function | Line | Does |
|---|---|---|
| `LAN_NETWORKS` | 13 | 10/8, 172.16/12, 192.168/16, 169.254/16 |
| `set_office_subnets` | 26 | `--subnets` / `LANCHAT_SUBNETS`: narrows to office networks; refuses public ranges |
| `is_lan_ip` | 46 | **security**: the single check used on accept, connect and every datagram |
| `require_lan` | 70 | raises `NotLanError` |
| `local_lan_ips` | 76 | this PC's LAN addresses (for announce/multicast) |
| `broadcast_targets` | 103 | 255.255.255.255 + the /24 broadcast |

### `core/identity.py`
| Function | Line | Does |
|---|---|---|
| `Identity` | 18 | Ed25519 key + number; `generate`, `from_bytes`, `sign`, `fingerprint` |
| `verify` | 45 | signature check, returns bool, never raises |
| `fingerprint` | 53 | 60 digits (12 groups of 5) from SHA-256 of the public key |

### `core/sysuser.py` (display name from Windows, this PC only, no AD traffic)
| Function | Line | Does |
|---|---|---|
| `login_name` / `sam_user` / `is_domain_account` | 32 / 39 / 45 | `USERNAME`, `USERDOMAIN\USERNAME`, domain vs local account (environment only) |
| `_same_user` | 50 | the cached sign-in must be the user running LAN Chat (never another person's name) |
| `_logon_cache_name` | 85 | `HKLM\...\Authentication\LogonUI` (`SessionData\<id>` then `LastLoggedOn*`): display name Windows cached at sign-in |
| `_local_full_name` | 104 | local accounts only: `NetUserGetInfo` on this PC's own database |
| `system_name` | 118 | first non-empty of the above, through `clean_name`; never empty |

**Rule for reviewers:** nothing here may contact a domain controller. No LDAP, no `GetUserNameEx(NameDisplay)`, no `DsGetDcName`. `test_sysuser.test_no_directory_calls` checks this. The name is a label, not proof of identity: a modified client can announce any name. Identity = number + key.


### `core/keystore.py`
| Function | Line | Does |
|---|---|---|
| `protect` / `unprotect` (Windows) | 41 / 53 | DPAPI CurrentUser with app entropy |
| `protect` / `unprotect` (other OS) | 65 / 68 | plain, development only |
| `write_secret` / `read_secret` | 74 / 83 | atomic write of `account.bin` |

### `core/account.py` (login)
| Function | Line | Does |
|---|---|---|
| `default_root` / `default_downloads` | 27 / 36 | `%LOCALAPPDATA%\LanChat\<profile>`, `Downloads\LAN Chat` |
| `new_recovery_key` / `_recovery_hash` | 40 / 46 | about 100-bit recovery key, scrypt hash |
| `Profile.create` | 68 | makes keys, OTP secret and recovery key; returns the recovery key |
| `Profile.verify_login` | 122 | number + OTP, one use per step, lockout |
| `Profile._fail` | 115 | 5 free tries, then 30 s doubling up to 15 min |
| `Profile.check_recovery` / `relink` | 142 / 153 | lost phone: recovery key → new QR |

### `core/protocol.py` (wire format)
| Function | Line | Does |
|---|---|---|
| constants | 24-46 | `PROTO`, frame sizes, message types, `CALL_PREFIX` for Phase 2 |
| `b64d` | 57 | strict base64 (raises `ProtocolError`) |
| `encode` / `decode` | 74 / 80 | JSON; `decode` turns deep nesting (`RecursionError`) into `ProtocolError` |
| `require` | 90 | field type check (bool is not int) |
| `clean_login` | 110 | Windows login id (`DOMAIN\user`): ASCII only, otherwise dropped |
| `clean_name` | 121 | **security**: strips control/bidi/newline characters, `<>` → `‹›`, max 64 |
| `pack_frame` / `read_frame` | 99 / 132 | 4-byte length + payload, size cap, deadline |
| `BLOCKED_PEER_PORTS` / `allowed_peer_port` | 168 / 172 | announced ports must be ≥1024 and not printers/RDP/DB |
| `announce_body` / `make_announce` / `parse_announce` | 184 / 190 / 199 | signed UDP announce; parse never raises |

### `core/crypto.py` (handshake and channel)
| Function | Line | Does |
|---|---|---|
| `hkdf` / `_transcript` | 44 / 48 | HKDF-SHA256; TH = SHA-256 of both hellos, length-prefixed |
| `CipherState` | 56 | ChaCha20-Poly1305, 64-bit counter nonce, one per direction |
| `Session` | 82 | `seal` / `open` frames; `export_key` (secret, for Phase 2 media) |
| `_hello` / `_parse_hello` | 107 / 113 | hello frame; checks number format and key lengths |
| `_proof` / `_check_proof` | 130 / 134 | Ed25519 signature over `"resp"`/`"init"` + TH |
| `_keys` | 146 | X25519 → HKDF(salt=TH) → i2r, r2i, exporter; rejects an all-zero secret |
| `client_handshake` / `server_handshake` | 157 / 176 | the 3-message SIGMA exchange; one deadline; refuses "peer is me" |
| `Sealer` | 193 | AES-256-GCM for records at rest |

### `core/store.py` (encrypted history)
| Function | Line | Does |
|---|---|---|
| `Store.__init__` | 28 | tables `messages`, `outbox`, `kv`; WAL; secure_delete; migrates v1.0 `kv.grp` |
| `tag` / `_grp` | 57 / 60 | HMAC tags (no plaintext number or chat id in the DB) |
| `_seal` / `_open` | 64 / 69 | AES-GCM with AAD = table/key; pad to 128 bytes |
| `put` / `get` / `delete` / `items` | 73-91 | encrypted key-value (contacts, groups, transfers, conversations) |
| `add_message` / `update_message` / `get_message` / `history` | 109-143 | message rows; AAD binds id + chat + time |
| `queue` / `pending` / `unqueue` | 158-175 | offline outbox, one row per (peer, frame id) |

Key-value prefixes used by node.py:

| Prefix | Content |
|---|---|
| `contact:<mobile>` | name, pinned `pub`, `verified`, `pending` keys, `login` |
| `group:<gid>` | id, nonce, name, admin, members, version, `placeholder`, `left` |
| `conv:<conv>` | unread count, last text/time (conv = mobile or `g:<gid>`) |
| `xout:<fid>` | a file we offered: path, offer, recipients |
| `xin:<peer>:<fid>` | a file offered to us: offer, accepted, done, failed, retries, notified |

### `core/files.py` (file transfer)
| Function | Line | Does |
|---|---|---|
| `CHUNK` / `WINDOW` / `MAX_FILE` | 34-36 | 256 KiB chunks, 16 per request, 64 GiB max |
| `_MAGIC` / `ALLOWED_EXT` / `check_type` | 77 / 88 / 118 | **office policy**: only pictures, PDF, Word, Excel, PowerPoint; the first bytes must match the type (`BlockedType`) |
| `safe_name` | 125 | **security**: path parts, bad characters, bidi, device names, long extension, `.unsafe` |
| `DANGEROUS_EXT` / `is_dangerous` | 60 / 93 | types that run code or leak NTLM |
| `unique_path` | 97 | reserves a free name with O_EXCL (never overwrites) |
| `mark_of_the_web` | 111 | `Zone.Identifier` ZoneId=3 |
| `make_offer` / `OutgoingFile` | 126 / 135 | sender side; `chunk_frames` clamps the window |
| `check_offer` | 159 | validates fid/sha256/size/chunk |
| `IncomingFile` | 169 | `.part` file; `_trim` after a crash; `accept_chunk` (next chunk only, under lock); `finish` (once: hash, move, MOTW) |

### `core/node.py` (the heart)
| Area | Functions (line) | Notes for the reviewer |
|---|---|---|
| Limits | constants 49-71 | every resource the network can grow is capped here |
| Helpers | `make_gid` 82, `clamp_ts` 92 | group id bound to the admin key; timestamps ≥ −7 days, ≤ +60 s |
| `Connection` | `send` 123, `_writer` 142, `close` 157 | bounded queue (drops the peer when full); counts queued file chunks per fid |
| Life cycle | `start` 219, `stop` 238 | binds TCP (falls back to a free port), starts threads |
| Contacts / keys | `contacts` 279, `set_verified` 291, `pending_keys` 298, `accept_new_key` 303 | a new key is accepted only if it was seen in a handshake and the user picked that exact key |
| Rate limit | `_allow_new_identity` 325 | 3 new numbers per IP per hour |
| Discovery | `_discovery_loop` 344, `_announce_loop` 385, `_on_announce` 416 | see 2.2 |
| Connect | `_try_connect` 450, `_connect` 466, `_accept_loop` 507, `_handshake` 528 | backoff; handshake limits |
| Connection | `_run_connection` 547, `_check_pin` 592, `_register` 616, `_on_closed` 639, `_on_connected` 650 | **security**: TOFU pin + registration under one lock |
| Queue | `_flush_outbox` 667, `_send_or_queue` 678, `_send_now` 683 | outbox first, then send |
| Upkeep | `_maintenance_loop` 688, `_prune` 714 | pings, dead links, reconnects; prunes the announce/rate tables |
| Dispatch | `_dispatch` 741 | message type → handler; `handlers` for Phase 2 `call.*` |
| Profile | `_on_profile` 770 | contact's login id, received only inside the encrypted channel (sent from `_on_connected`, never in the cleartext hello) |
| Chat | `_touch_conv` 765, `conversations` 778, `mark_read` 799, `history` 810, `_in_id` 813, `_targets` 818, `send_text` 828, `_group_for_incoming` 852, `_on_msg` 880, `_on_ack` 901, `_mark_sent` 934 | see 2.3; `_state_lock` serialises message updates |
| Groups | `group` 943, `_apply_group` 973, `_publish_group` 984, `_check_members` 991, `_admin_group` 1003, `create_group` 1011, `_change_group` 1023, `rename_group`/`add_members`/`remove_members` 1050-1056, `_on_group` 1059 | see 2.4 |
| Files | `send_file` 1080, `_incoming_for` 1110, `_disk_ok` 1122, `_on_file_offer` 1136, `accept_file` 1175, `_start_download` 1192, `_on_file_req` 1201, `_request` 1233, `_progress` 1238, `_on_file_chunk` 1246, `_finish_incoming` 1271, `_finish_now` 1292 | see 2.5 |

### `ui/login.py`
| Function | Line | Does |
|---|---|---|
| `SetupDialog` | 64 | page 1 name + number, page 2 QR + OTP, page 3 recovery key |
| `LoginDialog` | 198 | daily login: shows the Windows name and the masked number, asks **only the OTP**; `_tick` shows the lockout; `_forgot` runs the recovery-key relink |

### `core/meeting.py` (video meetings: host relays, SFU-style)
| Function | Line | Does |
|---|---|---|
| `KINDS` / `RATE` | 54 / 55 | media kinds `a` (PCM audio), `v` (camera JPEG), `s` (screen JPEG): max frame size and max frames per second |
| `Meeting` | 63 | one meeting: id, chat, host, participants {mic, cam, screen}, `confirmed`, cached members |
| `_RateLimit` | 83 | per (sender, kind) frames-per-second limit, used by the host and by participants |
| `MeetingManager.start` / `join` / `leave` / `decline` | 191 / 232 / 261 / 257 | user actions, one meeting at a time. `join` gives up after `JOIN_TIMEOUT` if no roster confirms it. A host's `leave` sends *end* to every member, including invited ones |
| `set_state` / `send_media` | 274 / 287 | my mic/cam/screen flags; send a frame (to the host, or to every current member if I am the host) |
| `_host_members` | 172 | host: re-reads group membership every 2 s; removed members get *end* and leave the roster |
| `_handle` (via `_on_call`) | 324 | **security**: host accepts join/leave/state/media only from participants; a participant accepts roster/media/end only from the host's link. All errors are swallowed, so a bad frame never drops chat |
| `_not_in_meeting` | 385 | a join for an unknown meeting gets *end*; media for a meeting we left gets *leave* (once) |
| `_on_invite` / `_on_join` | 415 / 445 | invite only from a member, ≤ 3 per peer per minute, and **a second invite with the same id from someone else is refused** (no hijack); join re-checked against membership, max 32 |
| `_relay` | 470 | host forwards a frame with `src` = the authenticated sender (cannot be spoofed), rate-limited |
| `_on_link_closed` | 305 | participant link lost → removed from roster; host link lost → meeting ended |

The meeting rides on the Phase 1 links:
- `Node.handlers["call."]` and `Node.close_hooks`
- `Connection.send` drops media (never the link) when that link's per-kind byte budget (`MAX_MEDIA_BYTES`) is used up, so file transfers and video never starve audio, and a meeting never stalls chat.

### `ui/meeting.py`
| Part | Does |
|---|---|
| `MeetingWindow` | grid of `Tile`s, big screen-share view, buttons Mute / Video / Share screen / Invite again / Leave-End |
| `_from_network` / `_on_media` | network thread → GUI thread. Video/screen keep only the newest undrawn frame per sender, so Qt's event queue cannot fill up |
| `_start_audio` / `_mic_state` / `_read_mic` / `_play` | `QAudioSource` / `QAudioSink`, 16 kHz mono, format checked with `isFormatSupported`, errors via `error()` / `stateChanged`. 40 ms frames are sent only when speaking (`VAD_LEVEL`). Each sender has a jitter buffer (trimmed to ≤ 160 ms); frames are mixed while the sink has room |
| `_start_camera` / `_cam_error` / `_on_cam_frame` | `QCamera` (format ≤ 640 px wide) → `QVideoSink` → 320×240 JPEG at ≤ 10 fps. Camera busy, blocked or unplugged → turned off and reported |
| `_grab_screen` | `QScreen.grabWindow` (primary screen, **the whole screen**) every 500 ms → ≤ 1440 px JPEG |
| `MainWindow.start_meeting` / `_on_meeting` / `_on_invite` | 📹 button. Only one Join prompt at a time, and never over the lock screen. Events are matched to the open meeting's id. Locking leaves the meeting. If the window cannot open, the meeting is left |


### `core/audit.py` (security log for IT, v1.2)
| Function | Does |
|---|---|
| `SecurityLog.event(kind, throttle_key=None, **fields)` | one JSON line in `security-YYYY-MM.log`. Each string field is cut to 300 characters and control characters are replaced. `h` = SHA-256(previous `h` + line), so the lines are chained. A `throttle_key` limits an event to one line a minute per source (with `suppressed`). **Never raises** |
| `SecurityLog.expire` | deletes monthly files whose month ended more than `keep_days` ago (minimum 180) |
| `verify(path)` | re-computes the chain; it reports the first line that was changed or whose predecessor was removed |
| `NullLog` | no-op, used when no log is wanted (tests) |

**Review point:** search for `audit.event(`. No call should pass message text, OTP codes or key material. Fingerprints and file SHA-256 values are fine.

### `core/notice.py` and `ui/notice.py` (usage rules / privacy notice, v1.2)
| Function | Does |
|---|---|
| `notice_text(retention_days, logdir)` | built-in English + Hindi text, or the office file from `LANCHAT_NOTICE_FILE` (≤ 64 KB, plain text). `{retention}` and `{logdir}` are filled in with plain `replace` |
| `accepted` / `mark_accepted` | the hash of the accepted text is stored in the encrypted store (`setting:notice_accepted`). A new text means a new hash, so the user is asked again |
| `NoticeDialog` | plain-text view (never HTML). Accept stays disabled until the box is ticked. *Decline and quit* closes the app (`main.py`) |

### `core/licences.py` (licence notice, v1.2)
- `notice_text()` returns the summary: components, licences and the LGPL relinking statement. When a `THIRD_PARTY_LICENSES.txt` is bundled, its full texts follow.
- `build_lanchat.write_licences` writes that file from the installed packages' metadata at build time.

### Retention (v1.2)
- `Node.purge_old` runs on the maintenance thread, at start and then every `PURGE_EVERY` (6 h), only when `retention_days > 0`.
- What it removes:
  - messages older than the cutoff (`Store.purge_before`, with `secure_delete` and a WAL checkpoint)
  - undelivered **chat** frames in the outbox. Group-state frames stay, so a member who was away still gets the current group
  - the chat-list preview of an expired last message
  - transfer bookkeeping whose message is gone, except transfers still running
- Emits `purged`; the UI reloads the open chat.

### `ui/groups.py`
| Function | Line | Does |
|---|---|---|
| `GroupDialog` | 11 | create a group, or (admin) rename and tick members; others see it read-only |

### `ui/main_window.py`
| Function | Line | Does |
|---|---|---|
| `Bridge` | 46 | Qt signal: node thread → GUI thread |
| `MessageWidget` | 62 | one bubble; `update_msg` sets status/links; `_link` handles Download / Open (asks first) / Show in folder |
| `KeyDialog` | 182 | my and their fingerprint, pending keys, Mark as verified |
| `MainWindow.__init__` | 227 | layout, menus, idle-lock filter |
| `refresh_lists` / `open_conv` / `_update_header` | 347 / 393 / 409 | lists and header (header is **plain text**) |
| `send_text` / `send_file` / `new_group` / `add_by_ip` | 456-491 | user actions (`send_file` hashes in a background thread) |
| `_on_event` | 512 | handles node events |
| `_key_changed` | 556 | warning with each candidate key's fingerprint; accept a specific one |
| `eventFilter` / `_check_idle` / `lock` | 602 / 607 / 613 | auto-lock after 10 min |

### Tests (`lanchat/tests/`, run by `python lanchat/run_tests.py`)
| File | Covers |
|---|---|
| `test_otp.py` | number rules, TOTP vectors, step window |
| `test_netfilter.py` | private/public/IPv6/mapped addresses |
| `test_protocol.py` | frames, base64, announce sign/verify |
| `test_crypto.py` | handshake, tamper/replay/reorder, wrong key |
| `test_files.py` | chunking, resume, corrupt chunk, safe names |
| `test_store.py` | encryption, outbox, kv items |
| `test_account.py` | setup, login, reuse, lockout, recovery |
| `test_node.py` | live nodes on 127.0.0.1: chat, offline queue, groups, file + resume, changed key, public IP |
| `test_security.py` | one regression test per finding in `SECURITY_REVIEW.md`, plus the self-review fixes |
| `test_meeting.py` | group meeting via host relay (B and C not linked), sender stamping, non-member refused, host offline, bad frames dropped |
| `test_policy.py` | allowed file types, renamed program blocked (send and receive), login id checks and exchange |
| `test_sysuser.py` | name from Windows: order of sources, same-user check, cleaning, never empty, no AD calls |
| `test_compliance.py` | security log (chain, tamper detection, throttle, 180-day minimum, never raises, no OTP in the log); retention (old messages and chat frames go, group state stays, previews cleared, 0 = keep); events of live nodes logged; notice text, office file and re-acceptance; licence file; Accept needs the tick |
| `test_ui.py` | offscreen smoke test of the windows |

### Build and CI
- `build_lanchat.py`: PyInstaller one-file `dist-lanchat/LanChat.exe`, which excludes WebEngine/Multimedia.
- `.github/workflows/lanchat.yml` (repo root) runs on windows-latest with Python 3.11:
  1. `pip-audit`
  2. tests
  3. build. This also writes `THIRD_PARTY_LICENSES.txt`, inside the exe and next to it
  4. CycloneDX SBOM of the runtime packages, from a clean venv
  5. `SHA256SUMS.txt` over the exe, the SBOM and the licence file
  6. upload all of them, plus `build-dependencies.txt`

---

## 4. Security checkpoints (where to look hardest)

| # | Rule | Where it is enforced |
|---|---|---|
| 1 | Only private LAN addresses | `netfilter.is_lan_ip`, called in `_discovery_loop`, `_accept_loop`, `connect_ip`, `_connect` |
| 2 | Numbers from the network in exact form | `otp.is_wire_mobile` in `_parse_hello`, `parse_announce`, group members (`_check_members`) |
| 3 | Mutual authentication + forward secrecy | `crypto.client_handshake` / `server_handshake` |
| 4 | Key pinning (TOFU), changed key refused | `node._check_pin`, `accept_new_key` |
| 5 | Nobody but the admin changes a group | `node._on_group` (`make_gid` check + version) |
| 6 | Ids scoped to the sender | `node._in_id`, `_xin_key`, `store.tag("part:"…)` |
| 7 | Only pictures/PDF/Office files; received files cannot run by accident | `files.check_type` (send + receive, content checked), `files.safe_name`, `DANGEROUS_EXT`, `mark_of_the_web`, `MessageWidget._link` confirm |
| 8 | No rich-text injection | `protocol.clean_name` + `Qt.PlainText` labels in `ui/` |
| 9 | Resource limits | `node.py` constants, `Connection.send`, `_handshake`, `_on_file_req`, `_prune` |
| 10 | Data at rest | `store.py` (AES-GCM + HMAC tags), `keystore.py` (DPAPI) |
| 11 | Meetings: only members join (re-checked); invites cannot be hijacked; sender cannot be faked by participants; media rate-limited and never stalls chat | `meeting._handle`, `_on_invite`, `_on_join`, `_host_members`, `_relay`, `_RateLimit`, `Connection.send` (`MAX_MEDIA_BYTES`) |

## 5. Reviewer checklist

- [ ] `git diff main -- app main.py` is empty (MeetingRecorder untouched, `app/security/guard.py` unchanged).
- [ ] Every socket `bind/connect/accept/recvfrom` path checks `is_lan_ip`.
- [ ] No `eval`, `pickle`, `shell=True`, or `subprocess` with peer data. (`main_window._link` runs `explorer /select,` with a local path only.)
- [ ] Every string from the network that reaches the UI goes through `clean_name` or plain text.
- [ ] Every handler in `_dispatch` validates its fields with `P.require` before use.
- [ ] Every dict or set that grows from network input has a cap or is pruned. (Check: `_peers` MAX_PEERS, `_announce_ts`/`_new_ids` `_prune`, placeholders MAX_PLACEHOLDERS, pending keys MAX_PENDING_KEYS, send queue MAX_QUEUE.)
- [ ] Crypto uses only `cryptography` primitives, with no custom ciphers; nonces never repeat (counter / random 96-bit).
- [ ] The file path written on disk is never taken from the peer (the `.part` name is an HMAC tag; the final name goes through `safe_name` + `unique_path`).
- [ ] Tests pass in CI and `pip-audit` is clean.

## 6. Self-review (v1.1, after the security review)

Found and fixed in this pass:

| Issue | Fix |
|---|---|
| `_announce_ts` (keyed by public key) and `_new_ids` (keyed by source IP, which UDP lets anyone spoof) grew forever: slow memory growth from fake announces | `_prune` in the maintenance loop: announce entries older than the announce max age, rate-limit entries older than 1 h, old reconnect/progress entries |
| Crash after the last chunk but before the hash check: on reconnect the receiver asked for chunk `count` and the download never finished | `_on_connected` uses `_start_download`, which runs the final check when the file is already complete |
| The final SHA-256 of a large download ran on the connection's reader thread; a multi-GB file could take longer than `DEAD_AFTER` (40 s) and drop the connection | Runs on its own `lc-verify` thread (`_finish_incoming` → `_finish_now`), guarded so it runs once per file |
| The "downloaded" receipt (✓✓ ⬇) was lost if the sender went offline during the check | `notified` flag on the transfer; `_on_connected` re-sends it |
| Sending a big file froze the window while it was hashed | `MainWindow.send_file` hashes in a background thread |
| A damaged `account.bin` crashed the app at start | `main.py` also catches `ValueError` and shows a message |
| Small: unused name `_HEX16`, an outdated store docstring, a broken path in the README | Fixed |

Known and accepted (see `SECURITY_REVIEW.md` "Mitigated" and "Accepted"):
- trust on first use
- cleartext hellos
- OTP gates only the UI
- no message-count quota

## 7. Reading order (about 2–3 hours)

1. `README.md`, then `docs/SECURITY_REVIEW.md` (threat model).
2. `core/protocol.py` → `core/crypto.py` (handshake). Compare with section 2.2.
3. `core/netfilter.py`, `core/otp.py`, `core/identity.py` (short).
4. `core/node.py`, in the order of section 2: discovery → connection → chat → groups → files.
5. `core/files.py`, `core/store.py`, `core/account.py`, `core/keystore.py`.
6. `ui/` (look for rich text and file opening), `main.py`.
7. `tests/test_security.py` and `tests/test_node.py`, to see the attacks that are tested.
8. `core/meeting.py` → `ui/meeting.py` → `tests/test_meeting.py` (meetings).
9. [TECHNOLOGY.md](TECHNOLOGY.md) for every library, protocol, Windows API and file used.

## 8. Manual test checklist (office PCs, before roll-out)

CI cannot test real devices or a real network. Use 3 PCs on the office LAN, at least one of them a laptop.

**Login and profile**
- [ ] First start: the name shown is the Windows display name and cannot be edited. The QR scans in Google/Microsoft Authenticator, and the recovery key is shown.
- [ ] Restart: only the OTP is asked. A wrong OTP 5× locks for 30 s. *Lost phone…* works with the recovery key.

**Discovery and chat**
- [ ] The PCs find each other within ~10 s. The contacts show `DOMAIN\user` and no PC name.
- [ ] Offline delivery: send to a closed app, open it, and the message arrives (✓✓).
- [ ] Group: create, rename, remove a member; the removed member gets no more messages.

**Files**
- [ ] PDF, DOCX, XLSX, PPTX, JPG and PNG send and open. EXE, ZIP, TXT and DOCM are refused on sending.
- [ ] An `.exe` renamed to `.pdf` is refused on sending.
- [ ] A 1 GB PDF resumes after unplugging the network cable for 30 s.

**Meetings**
- [ ] Start from a group: the others get one Join prompt. Join from 2 PCs.
- [ ] Audio both ways; mute works; the speaking border lights up. With laptop speakers there is echo, so use headsets.
- [ ] Camera on/off on each PC. While Teams is using the camera, LAN Chat says the camera is busy.
- [ ] Turn off camera/mic access in Windows privacy settings: LAN Chat reports it and does not crash.
- [ ] Screen share: the others see it within ~1 s; a second person cannot share at the same time.
- [ ] *Lock* during a meeting leaves the meeting. The host closing the window ends it for everybody.
- [ ] Unplug the host's cable: the participants are told that the meeting ended.
- [ ] 10+ participants with 3 cameras on: watch the host PC's CPU and network in Task Manager.

**Government settings (v1.2)**
- [ ] First start after login: the rules / privacy notice appears. *Accept* stays grey until the box is ticked. *Decline* quits. On the next start it is not asked again.
- [ ] Set `LANCHAT_NOTICE_FILE` to an office text: the new text is asked once.
- [ ] `%LOCALAPPDATA%\LanChat\default\logs\security-YYYY-MM.log` exists after the steps above. It shows `login_ok`, `login_failed`, `key_pinned`, `file_sent` / `file_received` / `file_blocked`, `meeting_started` and `screen_share_on`. It contains **no** message text and no OTP.
- [ ] Edit one line of the log by hand: `python -m lanchat.core.audit <file>` (from the source) reports that line as BROKEN.
- [ ] Start with `--retention-days 1`, and set the PC clock forward 2 days (test PC only): the old messages disappear from the chat.
- [ ] *Licences* menu shows the licence texts; `THIRD_PARTY_LICENSES.txt` and `LanChat-sbom.cdx.json` are in the CI artifact.

**Firewall**
- [ ] Rule for `LanChat.exe` only, TCP 47800 / UDP 47801, office subnets only.
