# Phase 2 design: audio/video meetings for 20+ people (LAN only)

Status: **an MVP is implemented** in `core/meeting.py` (signalling, host relay, roster, security checks) and `ui/meeting.py` (camera, microphone, speaker mixing, screen share, grid).

The MVP differs from the full design below:

| Full design (below) | MVP today |
|---|---|
| UDP media, Opus / VP8-H.264, simulcast layers | JPEG frames (camera ~320×240 at ≤10 fps; screen ≤1600 px at 2 fps) and 16 kHz PCM audio (only when someone speaks), over the existing encrypted TCP links |
| SFrame-style payload keys, so the host cannot see the media | Each link is end-to-end encrypted, but the host decrypts and forwards. The host is a participant anyway |
| Host migration (`call.migrate`) | If the host leaves, the meeting ends |
| Loudest-3 audio forwarding | All speaking participants are forwarded; receivers mix (voice detection keeps it small) |

Messages: `call.invite`, `call.join`, `call.leave`, `call.state`, `call.roster`, `call.media`, `call.end` (`core/protocol.py`).

Security rules:
- The host stamps every frame's sender from the authenticated link.
- Participants accept media, roster and end only from the host.
- Joins are re-checked against group membership.
- Media is never queued offline and is dropped, not buffered, when a link is busy.

The design below stays the target for a later version (better codecs, a host that cannot see the media).

## Goals

- Zoom-style meetings on the office LAN: 1:1 calls and group meetings of
  20–30 people, with audio, camera video and screen sharing.
- Still no central server, still LAN-only (`core/netfilter.py`), still
  end-to-end authenticated with the Phase 1 identity keys.

## Why not a full mesh

In a mesh every participant sends its stream to every other participant.
With N people each PC uploads N−1 copies and decodes N−1 streams:

| People | Upload per PC at 1 Mbit/s video | Streams each PC decodes |
|---|---|---|
| 4  | 3 Mbit/s  | 3  |
| 10 | 9 Mbit/s  | 9  |
| 25 | 24 Mbit/s | 24 |

25 people means 600 streams on the network and a CPU that cannot encode or
decode that many. So meetings use a **host-forwarding hub** (SFU style).

## Topology: the host PC is the SFU

```
          ┌──────────── host PC (meeting organiser) ────────────┐
 Asha ───▶│  receives 1 upstream per participant                │──▶ Asha   (N-1 streams, selected)
 Bharat ─▶│  forwards packets unchanged, never decodes video    │──▶ Bharat
 Chitra ─▶│  picks which layers go to whom (simulcast)          │──▶ Chitra
          └─────────────────────────────────────────────────────┘
```

- Each participant uploads **one** stream (two/three simulcast layers:
  e.g. 180p / 360p / 720p) to the host.
- The host forwards packets without decoding (cheap: no transcoding).
  It sends each receiver the high layer only for the active speaker and the
  pinned/screen-share tile, the low layer for the thumbnails, and audio of
  the 3 loudest speakers (audio level header extension).
- Upload per participant stays ~1.5 Mbit/s whatever N is. The host needs
  roughly N × 1.5 Mbit/s down and N × (2–4) Mbit/s up — fine on a 1 Gbit LAN
  (25 people ≈ 100 Mbit/s up), and the CPU cost is packet copying.
- 1:1 calls skip the hub: direct peer-to-peer.

Host election: the person who starts the meeting is the host. If the host
leaves, the participant with the best "host score" (wired link, CPU, not on
battery; announced in `call.join`) becomes host, everyone re-joins the new
hub automatically (`call.migrate`). The meeting id and keys survive.

## Signalling: reuse the Phase 1 channel

All control messages are new `call.*` types on the existing encrypted TCP
connection (unknown types are ignored by Phase 1 clients; `Node.handlers`
is the registration point, and `"call"` is added to `protocol.CAPS` so
the UI only offers calls to peers that support them).

| Message | Direction | Content |
|---|---|---|
| `call.invite` | host → invitee (also queued for offline members of a group) | meeting id, title, host mobile, host media address/port |
| `call.join` / `call.leave` | participant → host | capabilities (codecs, max resolution), host score |
| `call.roster` | host → all | participants, who is muted / sharing / speaking |
| `call.keys` | host → each participant | media key epoch (see below) |
| `call.layers` | participant → host | which layers/tiles it wants |
| `call.migrate` | new host → all | new hub address |
| `call.end` | host → all | |

## Media transport

- **UDP** for media (RTP-like packets), one socket per participant to the
  host; TCP is only a fallback for networks that drop UDP.
- Every media packet's source must pass `netfilter.is_lan_ip`, like Phase 1.
- Codecs: Opus (audio, 20 ms frames, FEC on), VP8 or H.264 (hardware
  encoder via Media Foundation where available) for video. Candidate
  libraries: `aiortc`/`av` (PyAV, FFmpeg) for codecs, PySide6 QtMultimedia
  for camera/microphone capture and playback.
- Jitter buffer + NACK retransmission for video, PLC for audio; the host
  requests key frames (PLI) when a receiver switches layer.

## Media encryption (end-to-end, the host cannot see/hear)

- Per meeting the host creates a random 256-bit **media key** with an epoch
  number and sends it to every participant inside the Phase 1 encrypted
  channel (`call.keys`). So keys are only given to authenticated identities.
- Each sender encrypts the media *payload* with AES-GCM (key derived per
  sender: `HKDF(media_key, "sender" || mobile || epoch)`), with the nonce
  built from the sender id and packet sequence number. RTP-like headers stay
  in clear so the host can route and drop layers without decrypting
  (same idea as WebRTC Insertable Streams / SFrame).
- On every join/leave the host rotates to a new epoch, so a person who left
  cannot decrypt later media and a new joiner cannot decrypt earlier media.
- The host-to-participant UDP path is additionally authenticated with a key
  exported from the Phase 1 session (`Session.export_key(b"media")`), so
  nobody else on the LAN can inject packets into a meeting.

## Code layout (planned)

```
lanchat/core/call/
  signalling.py   call.* handlers registered in Node.handlers
  hub.py          the forwarder (runs only on the host)
  media.py        capture → encode → encrypt → send; receive → decrypt → decode
  srtp.py         payload encryption, key epochs
lanchat/ui/meeting.py   grid view, active speaker, mute/camera/share, roster
```

## Rough milestones

1. 1:1 audio call, direct (no hub): signalling, Opus, encryption.
2. Group audio via host hub (20+ people, loudest-speaker forwarding).
3. Video with simulcast and layer selection; active-speaker grid.
4. Screen sharing (one high-resolution layer, low frame rate).
5. Host migration, network quality indicators, meeting chat (reuses Phase 1
   group messages).
