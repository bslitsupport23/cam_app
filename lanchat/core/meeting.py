"""Meetings: audio, camera and screen sharing for a group (or a 1:1 chat).

Design (see docs/PHASE2_MEETINGS.md):
  * the person who starts the meeting is the HOST; everybody else connects only to
    the host (star, SFU-style), so a meeting works even when members are not all
    linked to each other and each participant uploads its stream once
  * everything rides on the existing Phase 1 connections: LAN-only, mutually
    authenticated, ChaCha20-Poly1305 encrypted per link. The host decrypts and
    re-encrypts when it forwards (the host is a participant of the meeting anyway,
    and - like any relay - could alter what it forwards; see SECURITY_REVIEW.md)

Security rules (each one has a test in tests/test_meeting.py):
  * the host stamps the sender of every frame from the authenticated connection
    ("src"); a participant's own claim is ignored
  * participants accept media, rosters and "end" only from the host's connection
  * an invitation is bound to the peer that sent it: a second invitation with the
    same meeting id from somebody else is refused (no hijacking of a real invite)
  * only current members of the group may join; membership is re-checked every
    MEMBER_RECHECK seconds and removed members are dropped from the meeting
  * invitations are rate-limited per peer; at most MAX_INVITES are remembered
  * media is rate-limited per (sender, kind) at the host and at each participant,
    never queued in the offline outbox, and dropped (never the link) when a link
    is busy (node.MAX_MEDIA_BYTES)
  * a join the host does not accept is answered with "end", and a participant whose
    join is not confirmed by a roster within JOIN_TIMEOUT leaves on its own, so
    nobody can be stuck in a meeting that does not exist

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
INVITES_PER_PEER_MIN = 3           # invitations accepted from one peer per minute
JOIN_TIMEOUT = 10.0                # no roster with me in it by then: the join failed
MEMBER_RECHECK = 2.0               # seconds between group-membership re-checks (host)
KINDS = {"a": 8_000, "v": 300_000, "s": 1_400_000}   # max base64 length per frame kind
RATE = {"a": 30, "v": 15, "s": 3}  # max frames per second per (sender, kind)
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
        self.confirmed = is_host                     # participant: a roster with me arrived
        self.members: set[str] = set()               # host: cached group members
        self.members_at = 0.0

    def info(self) -> dict:
        return {"mid": self.mid, "conv": self.conv, "host": self.host, "title": self.title,
                "is_host": self.is_host, "joined": self.joined,
                "participants": {m: dict(v) for m, v in list(self.participants.items())}}


class _RateLimit:
    """At most RATE[kind] frames per second per (sender, kind); one-second windows."""

    def __init__(self):
        self._win: dict[tuple[str, str], list] = {}
        self._lock = threading.Lock()

    def allow(self, src: str, kind: str) -> bool:
        now = time.monotonic()
        with self._lock:
            w = self._win.get((src, kind))
            if w is None or now - w[0] >= 1.0:
                if len(self._win) > 4 * MAX_PARTICIPANTS * len(RATE):
                    self._win.clear()                 # bounded: senders come and go
                self._win[(src, kind)] = [now, 1]
                return True
            if w[1] >= RATE[kind]:
                return False
            w[1] += 1
            return True


class MeetingManager:
    def __init__(self, node):
        self.node = node
        self.on_media = None                 # callable(src, kind, data) set by the UI
        self._lock = threading.RLock()
        self.current: Meeting | None = None  # the meeting we are in (host or joined)
        self.invites: dict[str, Meeting] = {}
        self._invite_times: dict[str, list] = {}   # peer -> recent invite times
        self._left_notified: list[str] = []         # mids we already answered with "leave"
        self._rate = _RateLimit()
        node.handlers[P.CALL_PREFIX] = self._on_call
        node.close_hooks.append(self._on_link_closed)

    # ------------------------------------------------------------------ helpers
    @property
    def me(self) -> str:
        return self.node.me.mobile

    def _members(self, conv: str) -> set[str]:
        """Who may be in a meeting of this chat (including me), read from the store."""
        from .node import is_group_conv
        if is_group_conv(conv):
            g = self.node.group(conv[2:])
            if not g or g.get("left"):
                return set()
            return set(g["members"])
        return {conv, self.me}

    def _snapshot(self, m: Meeting) -> dict:
        with self._lock:
            return {k: dict(v) for k, v in m.participants.items()}

    def _send(self, mobile: str, msg: dict) -> bool:
        conn = self.node._conn_for(mobile)
        return bool(conn and conn.send(msg))

    def _emit(self, event: str, m: Meeting | None):
        with self._lock:
            info = m.info() if m else None
        if info and event in ("started", "joined", "ended", "invite"):
            self.node.audit.event("meeting_" + event, mid=info["mid"], host=info["host"],
                                  chat=info["conv"], participants=sorted(info["participants"]))
        self.node._emit("meeting", event=event, meeting=info)

    def _deliver(self, src: str, kind: str, data: bytes):
        cb = self.on_media
        if cb:
            try:
                cb(src, kind, data)
            except Exception:       # noqa: BLE001 - a UI problem must not kill the reader thread
                pass

    def _broadcast_roster(self, m: Meeting):
        parts = self._snapshot(m)
        frame = {"t": P.CALL_ROSTER, "mid": m.mid, "title": m.title, "participants": parts}
        for mobile in parts:
            if mobile != self.me:
                self._send(mobile, frame)
        self._emit("roster", m)

    def _end_for_me(self, m: Meeting, why: str = ""):
        """Participant side: the meeting is over for us."""
        with self._lock:
            if self.current is not m:
                return
            self.current = None
        if why:
            self.node._emit("status", text=why)
        self._emit("ended", m)

    def _host_members(self, m: Meeting) -> set[str]:
        """Host: current group members, cached for MEMBER_RECHECK seconds. Anybody who
        was removed from the group since is dropped from the meeting."""
        now = time.monotonic()
        if now - m.members_at < MEMBER_RECHECK:
            return m.members
        members = self._members(m.conv)
        with self._lock:
            m.members, m.members_at = members, now
            gone = [p for p in m.participants if p != self.me and p not in members]
            for p in gone:
                m.participants.pop(p, None)
        for p in gone:
            self._send(p, {"t": P.CALL_END, "mid": m.mid})
        if gone:
            self._broadcast_roster(m)
        return members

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
            m.members, m.members_at = members, time.monotonic()
            self.current = m
        reached = sum(self._send(peer, self._invite_frame(m)) for peer in members - {self.me})
        self._emit("started", m)
        if not reached:
            self.node._emit("status", text="Nobody from this chat is online right now; "
                                           "use Invite again when they come online.")
        return m.info()

    @staticmethod
    def _invite_frame(m: Meeting) -> dict:
        from .node import is_group_conv
        invite = {"t": P.CALL_INVITE, "mid": m.mid, "title": m.title}
        if is_group_conv(m.conv):
            invite["gid"] = m.conv[2:]
        return invite

    def invite_again(self):
        """Host: re-send the invitation (e.g. to members who came online later)."""
        m = self.current
        if not m or not m.is_host:
            return
        joined = set(self._snapshot(m))
        for peer in self._members(m.conv) - joined:
            self._send(peer, self._invite_frame(m))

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
            with self._lock:
                if self.current is m:
                    self.current = None
            raise ValueError("The meeting host is not reachable.")
        timer = threading.Timer(JOIN_TIMEOUT, self._join_timeout, args=(m,))
        timer.daemon = True
        timer.start()
        self._emit("joined", m)
        return m.info()

    def _join_timeout(self, m: Meeting):
        if self.current is m and not m.confirmed:
            self._send(m.host, {"t": P.CALL_LEAVE, "mid": m.mid})
            self._end_for_me(m, "The meeting host did not let you in (the meeting may have ended).")

    def decline(self, mid: str):
        with self._lock:
            self.invites.pop(mid, None)

    def leave(self):
        with self._lock:
            m, self.current = self.current, None
        if not m:
            return
        if m.is_host:
            # everybody who might hold the invitation, not only those who joined
            for peer in (self._members(m.conv) | set(self._snapshot(m))) - {self.me}:
                self._send(peer, {"t": P.CALL_END, "mid": m.mid})
        else:
            self._send(m.host, {"t": P.CALL_LEAVE, "mid": m.mid})
        self._emit("ended", m)

    def set_state(self, mic: bool, cam: bool, screen: bool):
        m = self.current
        if not m:
            return
        flags = _flags({"mic": mic, "cam": cam, "screen": screen})
        with self._lock:
            was = bool(m.participants.get(self.me, {}).get("screen"))
            m.participants[self.me] = flags
        if was != flags["screen"]:
            self.node.audit.event("screen_share_" + ("on" if flags["screen"] else "off"), mid=m.mid)
        if m.is_host:
            self._broadcast_roster(m)
        else:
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
            members = self._host_members(m)
            for peer in self._snapshot(m):
                if peer != self.me and peer in members:
                    self._send(peer, frame)
        else:
            self._send(m.host, frame)

    # ------------------------------------------------------------------ network
    def _on_link_closed(self, conn):
        peer = conn.mobile
        m = self.current
        if not m:
            return
        if m.is_host:
            with self._lock:
                was_in = m.participants.pop(peer, None) is not None
            if was_in:
                self._broadcast_roster(m)
        elif peer == m.host:
            self._end_for_me(m, "The meeting host went offline; the meeting ended.")

    def _on_call(self, node, conn, msg: dict):
        try:
            self._handle(conn.mobile, msg)
        except (P.ProtocolError, KeyError, TypeError, ValueError, AttributeError, RuntimeError):
            pass                       # a bad meeting frame must never drop the chat link

    def _handle(self, peer: str, msg: dict):
        t = msg["t"]
        mid = msg.get("mid")
        if not isinstance(mid, str) or not _MID.fullmatch(mid):
            return
        if t == P.CALL_INVITE:
            self._on_invite(peer, msg)
            return
        m = self.current
        if not m or m.mid != mid:
            self._not_in_meeting(peer, t, mid)
            return
        if m.is_host:
            if t == P.CALL_JOIN:
                self._on_join(m, peer, msg)
                return
            with self._lock:
                inside = peer in m.participants
            if not inside:
                return
            if t == P.CALL_LEAVE:
                with self._lock:
                    m.participants.pop(peer, None)
                self._broadcast_roster(m)
            elif t == P.CALL_STATE:
                with self._lock:
                    if peer in m.participants:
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
            allowed = self._members(m.conv)
            clean = {k: _flags(v) for k, v in parts.items()
                     if otp.is_wire_mobile(k) and isinstance(v, dict) and k in allowed}
            if self.me not in clean:
                self._end_for_me(m, "You were removed from the meeting.")
                return
            with self._lock:
                m.participants = clean
                m.confirmed = True
            self._emit("roster", m)
        elif t == P.CALL_MEDIA:
            src = msg.get("src")
            with self._lock:
                ok = isinstance(src, str) and src in m.participants and src != self.me
            if not ok or msg.get("k") not in KINDS or not self._rate.allow(src, msg["k"]):
                return
            data = self._payload(msg)
            if data is not None:
                self._deliver(src, msg["k"], data)
        elif t == P.CALL_END:
            self._end_for_me(m)

    def _not_in_meeting(self, peer: str, t: str, mid: str):
        """A frame for a meeting we are not in."""
        if t == P.CALL_JOIN:
            self._send(peer, {"t": P.CALL_END, "mid": mid})   # don't leave the joiner hanging
        elif t == P.CALL_END:
            with self._lock:
                inv = self.invites.get(mid)
                if inv and inv.host == peer:
                    del self.invites[mid]                     # meeting over before we joined
        elif t in (P.CALL_MEDIA, P.CALL_ROSTER):
            # e.g. we restarted and the host still thinks we are in: tell it once
            with self._lock:
                if mid in self._left_notified:
                    return
                self._left_notified = (self._left_notified + [mid])[-20:]
            self._send(peer, {"t": P.CALL_LEAVE, "mid": mid})

    def _invite_allowed(self, peer: str) -> bool:
        now = time.monotonic()
        with self._lock:
            times = [x for x in self._invite_times.get(peer, []) if now - x < 60]
            if len(times) >= INVITES_PER_PEER_MIN:
                self._invite_times[peer] = times
                return False
            times.append(now)
            self._invite_times[peer] = times
            if len(self._invite_times) > 500:
                self._invite_times = {peer: times}
            return True

    def _on_invite(self, peer: str, msg: dict):
        from .node import group_conv
        gid = msg.get("gid")
        conv = group_conv(gid) if isinstance(gid, str) else peer
        members = self._members(conv)
        if peer not in members or self.me not in members:
            return                                        # only a member may invite us
        mid = msg["mid"]
        with self._lock:
            cur = self.current
            if cur and cur.mid == mid:
                return
            old = self.invites.get(mid)
            if old is not None:
                if old.host != peer:
                    return                # same meeting id from someone else: hijack attempt
                old.created = time.monotonic()
                return                    # "invite again" for an invite we still hold
        if not self._invite_allowed(peer):
            return
        m = Meeting(mid, conv, peer, P.clean_name(msg.get("title")) or "Meeting", False)
        now = time.monotonic()
        with self._lock:
            for k in [k for k, v in self.invites.items() if now - v.created > INVITE_TTL]:
                del self.invites[k]
            while len(self.invites) >= MAX_INVITES:
                self.invites.pop(next(iter(self.invites)))
            self.invites[mid] = m
        self._emit("invite", m)

    def _on_join(self, m: Meeting, peer: str, msg: dict):
        if peer not in self._members(m.conv):
            self._send(peer, {"t": P.CALL_END, "mid": m.mid})   # not (or no longer) a member
            return
        with self._lock:
            if peer not in m.participants and len(m.participants) >= MAX_PARTICIPANTS:
                full = True
            else:
                full = False
                m.participants[peer] = _flags(msg)
        if full:
            self._send(peer, {"t": P.CALL_END, "mid": m.mid})
            return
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
        k = msg.get("k")
        if k not in KINDS or not self._rate.allow(src, k):
            return                                       # flood from one participant: dropped
        members = self._host_members(m)
        if src not in members:
            return
        data = self._payload(msg)
        if data is None:
            return
        self._deliver(src, k, data)
        frame = {"t": P.CALL_MEDIA, "mid": m.mid, "k": k, "d": msg["d"], "src": src}
        for peer in self._snapshot(m):
            if peer not in (self.me, src) and peer in members:
                self._send(peer, frame)
