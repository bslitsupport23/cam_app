"""Meetings: audio, camera and screen sharing for a group (or a 1:1 chat).

Design (see docs/PHASE2_MEETINGS.md):
  * the person who starts the meeting is the HOST; everybody else connects only to
    the host (star, SFU-style), so a meeting works even when members are not all
    linked to each other and each participant uploads its stream once
  * everything rides on the existing Phase 1 connections: LAN-only, mutually
    authenticated, ChaCha20-Poly1305 encrypted per link. The host decrypts and
    re-encrypts when it forwards (the host is a participant of the meeting anyway)
  * the host never trusts a participant's claim of who sent a frame: it stamps the
    sender from the authenticated connection ("src"), and participants accept media,
    rosters and "end" only from the host's connection
  * only members of the group (re-checked on every join) may join
  * live media is never queued in the offline outbox and is dropped, not buffered,
    when a link is busy (node.MAX_MEDIA_QUEUE), so a meeting can never stall chat

Media payloads (bytes, base64 in the frame):
  "a" audio   16 kHz mono signed 16-bit PCM, 40 ms per frame (1280 bytes)
  "v" camera  JPEG, about 320x240, up to ~10 fps
  "s" screen  JPEG, up to 1600 px wide, ~2 fps

No Qt in here: capture and playback live in ui/meeting.py.

Events (node.on_event "meeting"): {event: "invite"|"started"|"joined"|"roster"|"ended",
                                    meeting: info dict}
Media callback: manager.on_media(src_mobile, kind, data_bytes)   (network thread)
"""
from __future__ import annotations

import re
import threading
import time

from . import otp
from . import protocol as P

MAX_PARTICIPANTS = 32
MAX_INVITES = 10                   # remembered invitations
INVITE_TTL = 4 * 3600              # an invitation older than this is forgotten
KINDS = {"a": 8_000, "v": 300_000, "s": 1_400_000}   # max base64 length per frame kind
_MID = re.compile(r"[0-9a-f]{32}")


def _flags(d: dict) -> dict:
    return {k: bool(d.get(k)) for k in ("mic", "cam", "screen")}


class Meeting:
    def __init__(self, mid: str, conv: str, host: str, title: str, is_host: bool):
        self.mid = mid
        self.conv = conv
        self.host = host
        self.title = title
        self.is_host = is_host
        self.joined = is_host
        self.created = time.monotonic()
        self.participants: dict[str, dict] = {}      # mobile -> {mic, cam, screen}

    def info(self) -> dict:
        return {"mid": self.mid, "conv": self.conv, "host": self.host, "title": self.title,
                "is_host": self.is_host, "joined": self.joined,
                "participants": {m: dict(v) for m, v in self.participants.items()}}


class MeetingManager:
    def __init__(self, node):
        self.node = node
        self.on_media = None                 # callable(src, kind, data) set by the UI
        self._lock = threading.RLock()
        self.current: Meeting | None = None  # the meeting we are in (host or joined)
        self.invites: dict[str, Meeting] = {}
        node.handlers[P.CALL_PREFIX] = self._on_call
        node.close_hooks.append(self._on_link_closed)

    # ------------------------------------------------------------------ helpers
    @property
    def me(self) -> str:
        return self.node.me.mobile

    def _members(self, conv: str) -> set[str]:
        """Who may be in a meeting of this chat (including me), re-read every time."""
        from .node import is_group_conv
        if is_group_conv(conv):
            g = self.node.group(conv[2:])
            if not g or g.get("left"):
                return set()
            return set(g["members"])
        return {conv, self.me}

    def _send(self, mobile: str, msg: dict) -> bool:
        conn = self.node._conn_for(mobile)
        return bool(conn and conn.send(msg))

    def _emit(self, event: str, m: Meeting | None):
        self.node._emit("meeting", event=event, meeting=m.info() if m else None)

    def _deliver(self, src: str, kind: str, data: bytes):
        cb = self.on_media
        if cb:
            try:
                cb(src, kind, data)
            except Exception:       # noqa: BLE001 - a UI problem must not kill the reader thread
                pass

    def _broadcast_roster(self, m: Meeting):
        frame = {"t": P.CALL_ROSTER, "mid": m.mid, "title": m.title,
                 "participants": {k: dict(v) for k, v in m.participants.items()}}
        for mobile in list(m.participants):
            if mobile != self.me:
                self._send(mobile, frame)
        self._emit("roster", m)

    # ------------------------------------------------------------------ user actions
    def start(self, conv: str, title: str = "") -> dict:
        """Start a meeting in a group (or 1:1) chat; we become the host."""
        from .node import is_group_conv
        with self._lock:
            if self.current:
                raise ValueError("You are already in a meeting. Leave it first.")
            members = self._members(conv)
            if self.me not in members:
                raise ValueError("You are not a member of this group.")
            if is_group_conv(conv):
                title = title or (self.node.group(conv[2:]) or {}).get("name", "Meeting")
            else:
                title = title or self.node.peer_name(conv)
            m = Meeting(P.new_id(), conv, self.me, P.clean_name(title) or "Meeting", True)
            m.participants[self.me] = _flags({"mic": True})
            self.current = m
        invite = {"t": P.CALL_INVITE, "mid": m.mid, "title": m.title}
        if is_group_conv(conv):
            invite["gid"] = conv[2:]
        reached = sum(self._send(peer, invite) for peer in members - {self.me})
        self._emit("started", m)
        if not reached:
            self.node._emit("status", text="Nobody from this chat is online right now; "
                                           "they can join when they come online and you invite again.")
        return m.info()

    def invite_again(self):
        """Host: re-send the invitation (e.g. to members who came online later)."""
        from .node import is_group_conv
        m = self.current
        if not m or not m.is_host:
            return
        invite = {"t": P.CALL_INVITE, "mid": m.mid, "title": m.title}
        if is_group_conv(m.conv):
            invite["gid"] = m.conv[2:]
        for peer in self._members(m.conv) - set(m.participants):
            self._send(peer, invite)

    def join(self, mid: str) -> dict:
        with self._lock:
            if self.current:
                raise ValueError("You are already in a meeting. Leave it first.")
            m = self.invites.pop(mid, None)
            if not m:
                raise ValueError("This meeting is no longer available.")
            m.joined = True
            self.current = m          # set first: the host's roster can arrive right after the join
            if not self._send(m.host, {"t": P.CALL_JOIN, "mid": mid, **_flags({"mic": True})}):
                self.current = None
                raise ValueError("The meeting host is not reachable.")
        self._emit("joined", m)
        return m.info()

    def decline(self, mid: str):
        with self._lock:
            self.invites.pop(mid, None)

    def leave(self):
        with self._lock:
            m, self.current = self.current, None
        if not m:
            return
        if m.is_host:
            for peer in list(m.participants):
                if peer != self.me:
                    self._send(peer, {"t": P.CALL_END, "mid": m.mid})
        else:
            self._send(m.host, {"t": P.CALL_LEAVE, "mid": m.mid})
        self._emit("ended", m)

    def set_state(self, mic: bool, cam: bool, screen: bool):
        m = self.current
        if not m:
            return
        flags = _flags({"mic": mic, "cam": cam, "screen": screen})
        if m.is_host:
            with self._lock:
                m.participants[self.me] = flags
            self._broadcast_roster(m)
        else:
            m.participants[self.me] = flags
            self._send(m.host, {"t": P.CALL_STATE, "mid": m.mid, **flags})
            self._emit("roster", m)

    def send_media(self, kind: str, data: bytes) -> None:
        m = self.current
        if not m or kind not in KINDS:
            return
        d = P.b64e(data)
        if len(d) > KINDS[kind]:
            return                                       # too big: the capture side must shrink it
        frame = {"t": P.CALL_MEDIA, "mid": m.mid, "k": kind, "d": d}
        if m.is_host:
            frame["src"] = self.me
            for peer in list(m.participants):
                if peer != self.me:
                    self._send(peer, frame)
        else:
            self._send(m.host, frame)

    # ------------------------------------------------------------------ network
    def _on_link_closed(self, conn):
        peer = conn.mobile
        m = self.current
        if not m:
            return
        if m.is_host and peer in m.participants:
            with self._lock:
                m.participants.pop(peer, None)
            self._broadcast_roster(m)
        elif not m.is_host and peer == m.host:
            with self._lock:
                if self.current is m:
                    self.current = None
            self.node._emit("status", text="The meeting host went offline; the meeting ended.")
            self._emit("ended", m)

    def _on_call(self, node, conn, msg: dict):
        t = msg["t"]
        P.require(msg, mid=str)
        mid = msg["mid"]
        if not _MID.fullmatch(mid):
            return
        peer = conn.mobile
        if t == P.CALL_INVITE:
            self._on_invite(peer, msg)
            return
        m = self.current
        if not m or m.mid != mid:
            return
        if m.is_host:
            if t == P.CALL_JOIN:
                self._on_join(m, peer, msg)
            elif peer not in m.participants:
                return
            elif t == P.CALL_LEAVE:
                with self._lock:
                    m.participants.pop(peer, None)
                self._broadcast_roster(m)
            elif t == P.CALL_STATE:
                with self._lock:
                    m.participants[peer] = _flags(msg)
                self._broadcast_roster(m)
            elif t == P.CALL_MEDIA:
                self._relay(m, peer, msg)
            return
        # participant: everything must come from the host's own connection
        if peer != m.host:
            return
        if t == P.CALL_ROSTER:
            parts = msg.get("participants")
            if not isinstance(parts, dict) or len(parts) > MAX_PARTICIPANTS:
                return
            clean = {k: _flags(v) for k, v in parts.items()
                     if otp.is_wire_mobile(k) and isinstance(v, dict)}
            allowed = self._members(m.conv)
            with self._lock:
                m.participants = {k: v for k, v in clean.items() if k in allowed}
            self._emit("roster", m)
        elif t == P.CALL_MEDIA:
            src = msg.get("src")
            if not isinstance(src, str) or src not in m.participants or src == self.me:
                return
            data = self._payload(msg)
            if data is not None:
                self._deliver(src, msg["k"], data)
        elif t == P.CALL_END:
            with self._lock:
                if self.current is m:
                    self.current = None
            self._emit("ended", m)

    def _on_invite(self, peer: str, msg: dict):
        from .node import group_conv
        gid = msg.get("gid")
        conv = group_conv(gid) if isinstance(gid, str) else peer
        members = self._members(conv)
        if peer not in members or self.me not in members:
            return                                        # only a member may invite us
        m = Meeting(msg["mid"], conv, peer, P.clean_name(msg.get("title")) or "Meeting", False)
        now = time.monotonic()
        with self._lock:
            if self.current and self.current.mid == m.mid:
                return
            for k in [k for k, v in self.invites.items() if now - v.created > INVITE_TTL]:
                del self.invites[k]
            while len(self.invites) >= MAX_INVITES:
                self.invites.pop(next(iter(self.invites)))
            self.invites[m.mid] = m
        self._emit("invite", m)

    def _on_join(self, m: Meeting, peer: str, msg: dict):
        if peer not in self._members(m.conv):
            return                                        # not (or no longer) a member
        with self._lock:
            if peer not in m.participants and len(m.participants) >= MAX_PARTICIPANTS:
                self._send(peer, {"t": P.CALL_END, "mid": m.mid})
                return
            m.participants[peer] = _flags(msg)
        self._broadcast_roster(m)

    @staticmethod
    def _payload(msg: dict) -> bytes | None:
        k, d = msg.get("k"), msg.get("d")
        if k not in KINDS or not isinstance(d, str) or len(d) > KINDS[k]:
            return None
        try:
            return P.b64d(d)
        except P.ProtocolError:
            return None

    def _relay(self, m: Meeting, src: str, msg: dict):
        data = self._payload(msg)
        if data is None:
            return
        self._deliver(src, msg["k"], data)
        frame = {"t": P.CALL_MEDIA, "mid": m.mid, "k": msg["k"], "d": msg["d"], "src": src}
        for peer in list(m.participants):
            if peer not in (self.me, src):
                self._send(peer, frame)
