"""The peer-to-peer node: discovery, connections, chat, groups, offline queue, files.

Threads (all daemon):
  accept        TCP listener, one reader + one writer thread per connection
  discovery     UDP listener for signed announcements (broadcast + multicast)
  announce      sends our announcement every few seconds on every LAN interface
  maintenance   keep-alive pings, dead-connection cleanup, reconnects, pruning

Everything that must survive a restart (messages, outbox, groups, contacts,
transfers) lives in the encrypted Store. A frame stays in the outbox until the
peer acknowledges it, so messages for an offline peer are delivered when it
comes back, and a dropped connection never loses a message.

Security rules enforced here (see docs/SECURITY_REVIEW.md):
  * every address passes netfilter (private LAN only)
  * numbers from the network must be in exact canonical form
  * a key is pinned on first contact (TOFU); a different key for a pinned number
    is refused until the user accepts that exact key after comparing fingerprints
  * at most NEW_IDS_PER_IP new identities per source address per hour
  * group ids are bound to the admin's key, so nobody else can publish group state
  * message / transfer ids are scoped to the sender, so one peer cannot shadow another
  * bounded threads, handshakes, send queues, peers, placeholder groups and downloads

The UI subscribes with `on_event(kind, data)`; it is called from network
threads (the Qt layer re-posts it to the GUI thread).

Events: "peer" {mobile}, "message" {msg}, "conv" {conv}, "group" {group},
        "transfer" {fid, msg_id, conv, done, size, dir}, "key_changed" {mobile},
        "status" {text}, "purged" {count} (retention deleted old messages)
"""
from __future__ import annotations

import hashlib
import queue
import random
import re
import shutil
import socket
import struct
import threading
import time
from pathlib import Path

from . import crypto, files, netfilter, otp
from . import protocol as P
from .audit import NullLog
from .identity import Identity, fingerprint
from .store import Store

PING_EVERY = 10.0
DEAD_AFTER = 40.0
RECONNECT_EVERY = 8.0
RECONNECT_MAX = 300.0
HANDSHAKE_TIMEOUT = 10.0
MAX_TEXT = 16_000
MAX_HANDSHAKES = 64             # concurrent unauthenticated connections, total
MAX_HANDSHAKES_PER_IP = 6
MAX_CONNECTS = 16               # concurrent outgoing connection attempts
MAX_QUEUE = 4096                # frames waiting in one connection's send queue
MAX_MEDIA_BYTES = {"a": 64_000, "v": 1_500_000, "s": 3_000_000}   # queued live media per link
MAX_WINDOWS = 4                 # file windows served at once per connection
MAX_PEERS = 2000
NEW_IDS_PER_IP = 3              # new (unpinned) numbers per source address per hour
MAX_PLACEHOLDERS = 20           # groups known only from a message, not yet from the admin
MAX_GROUP_MEMBERS = 256
MAX_PENDING_KEYS = 5
AUTO_DOWNLOAD = 25 * 1024 * 1024        # larger files wait for the user to click Download
DISK_RESERVE = 1024 ** 3                # always leave 1 GiB free
MAX_ACTIVE_DOWNLOADS_PER_PEER = 4
MAX_BACKDATE_MS = 7 * 24 * 3600 * 1000  # older sender timestamps are replaced by receive time
ANNOUNCE_TS_KEEP_MS = 180_000          # > parse_announce max age (120 s)
_GID = re.compile(r"[0-9a-f]{32}")      # group id: 16 bytes as hex
_NONCE = re.compile(r"[0-9a-f]{32}")    # group nonce: 16 bytes as hex


def group_conv(gid: str) -> str:
    return "g:" + gid


def is_group_conv(conv: str) -> bool:
    return conv.startswith("g:")


def make_gid(admin_mobile: str, admin_pub: bytes, nonce: str) -> str:
    """Group id = hash of the admin's number + key + random nonce.

    Anyone can recompute it from the admin's pinned key, and nobody without that key
    can produce state that matches it, so a member cannot take over the group.
    """
    h = hashlib.sha256(b"lanchat/gid\x00" + admin_mobile.encode("ascii") + admin_pub + bytes.fromhex(nonce))
    return h.hexdigest()[:32]


def clamp_ts(ts: int) -> int:
    now = P.now_ms()
    if ts > now + 60_000:
        return now + 60_000
    if ts < now - MAX_BACKDATE_MS:
        return now
    return ts


class Connection:
    def __init__(self, node: "Node", sock: socket.socket, addr, initiator: bool):
        self.node = node
        self.sock = sock
        self.addr = addr
        self.initiator = initiator
        self.session: crypto.Session | None = None
        self.mobile: str | None = None
        self.alive = True
        self.created = time.monotonic()
        self.last_rx = self.last_tx = self.created
        self._q: queue.Queue = queue.Queue()
        self._closed_lock = threading.Lock()
        self.inflight: dict[str, int] = {}     # fid -> chunk frames still queued
        self.media_bytes = {"a": 0, "v": 0, "s": 0}   # live media waiting in the queue, per kind
        self._inflight_lock = threading.Lock()

    @property
    def preferred(self) -> bool:
        """Of two connections between the same pair, keep the one the lower number opened."""
        me, peer = self.node.me.mobile, self.mobile or ""
        return (me < peer) == self.initiator

    def send(self, msg: dict) -> bool:
        if not self.alive:
            return False
        if msg.get("t") == P.CALL_MEDIA:
            k, size = msg.get("k"), len(msg.get("d") or "")
            with self._inflight_lock:
                if k not in self.media_bytes or self.media_bytes[k] + size > MAX_MEDIA_BYTES[k]:
                    return False               # live media: drop a frame, never the link
                self.media_bytes[k] += size    # own budget per kind: files or video never starve audio
        if self._q.qsize() >= MAX_QUEUE:
            self.close()                       # peer does not read: drop it, never grow forever
            return False
        if msg.get("t") == P.FILE_CHUNK:
            with self._inflight_lock:
                self.inflight[msg["fid"]] = self.inflight.get(msg["fid"], 0) + 1
        self._q.put(msg)
        return True

    def windows_busy(self, fid: str) -> tuple[bool, int]:
        with self._inflight_lock:
            return self.inflight.get(fid, 0) > 0, sum(1 for v in self.inflight.values() if v > 0)

    def start_writer(self):
        threading.Thread(target=self._writer, name=f"lc-tx-{self.mobile}", daemon=True).start()

    def _writer(self):
        while True:
            msg = self._q.get()
            if msg is None:
                return
            if msg.get("t") == P.FILE_CHUNK:      # counted while waiting in the queue only
                with self._inflight_lock:
                    self.inflight[msg["fid"]] = self.inflight.get(msg["fid"], 1) - 1
            elif msg.get("t") == P.CALL_MEDIA:
                with self._inflight_lock:
                    self.media_bytes[msg["k"]] -= len(msg.get("d") or "")
            try:
                self.sock.sendall(P.pack_frame(self.session.seal(msg)))
                self.last_tx = time.monotonic()
            except (OSError, P.ProtocolError, crypto.HandshakeError):
                self.close()
                return

    def close(self):
        with self._closed_lock:
            if not self.alive:
                return
            self.alive = False
        self._q.put(None)
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass
        self.node._on_closed(self)


class Node:
    def __init__(self, me: Identity, name: str, store: Store, data_dir: Path, downloads: Path,
                 on_event=None, tcp_port: int = P.DEFAULT_TCP_PORT,
                 discovery_port: int = P.DISCOVERY_PORT, bind_host: str = "0.0.0.0",
                 allow_loopback: bool = False, discovery: bool = True,
                 login: str = "", audit=None, retention_days: int = 0):
        if not otp.is_wire_mobile(me.mobile):
            raise ValueError("invalid mobile number")
        self.me = me
        self.name = P.clean_name(name) or me.mobile
        self.login = P.clean_login(login)     # Windows login id, sent only inside the encrypted channel
        self.audit = audit or NullLog()       # local security log for IT (core/audit.py)
        self.retention_days = max(0, int(retention_days or 0))   # 0 = keep chats
        self._purged_at = float("-inf")      # monotonic time of the last retention run
        self.store = store
        self.data_dir = Path(data_dir)
        self.partial_dir = self.data_dir / "partial"
        self.downloads = Path(downloads)
        self.on_event = on_event
        self.tcp_port = tcp_port
        self.discovery_port = discovery_port
        self.bind_host = bind_host
        self.allow_loopback = allow_loopback
        self.discovery_enabled = discovery
        self.auto_download = AUTO_DOWNLOAD
        self.handlers: dict = {}           # extra message types, e.g. "call.*" in Phase 2
        self._lock = threading.RLock()
        # serialises read-modify-write of stored messages / conversations: acks from
        # several members arrive on different connection threads at the same time
        self._state_lock = threading.RLock()
        self._pin_lock = threading.Lock()  # pin check + connection registration as one step
        self._conns: dict[str, Connection] = {}
        self._connecting: set[str] = set()
        self._peers: dict[str, dict] = {}  # mobile -> {name, addr, pub, last_seen, failed}
        self._last_try: dict[str, float] = {}
        self._backoff: dict[str, float] = {}
        self._announce_ts: dict[bytes, int] = {}
        self._new_ids: dict[str, list] = {}  # source ip -> [(time, mobile)]
        self._hs_per_ip: dict[str, int] = {}
        self._hs_total = 0
        self._connect_sem = threading.BoundedSemaphore(MAX_CONNECTS)
        self._incoming: dict[str, files.IncomingFile] = {}
        self._progress_at: dict[str, float] = {}
        self._req: dict[str, tuple[int, int]] = {}   # xin key -> (first, end) of the last request
        self._finishing: set[str] = set()            # xin keys whose final hash check is running
        self._running = False
        self._server: socket.socket | None = None
        self._udp: socket.socket | None = None
        self.close_hooks: list = []        # called with a Connection when a registered peer link closes
        from .meeting import MeetingManager   # Phase 2: meetings ride on the same encrypted links
        self.meetings = MeetingManager(self)

    # ------------------------------------------------------------------ life cycle
    def start(self):
        self._running = True
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            srv.bind((self.bind_host, self.tcp_port))
        except OSError:
            srv.bind((self.bind_host, 0))     # port taken (second profile on this PC)
        srv.listen(32)
        self._server = srv
        self.tcp_port = srv.getsockname()[1]
        self._thread(self._accept_loop, "lc-accept")
        self._thread(self._maintenance_loop, "lc-maint")
        if self.discovery_enabled:
            self._thread(self._discovery_loop, "lc-disc")
            self._thread(self._announce_loop, "lc-announce")
        self._emit("status", text=f"Listening on port {self.tcp_port}")

    def stop(self):
        self._running = False
        for s in (self._server, self._udp):
            if s is not None:
                try:
                    s.close()
                except OSError:
                    pass
        with self._lock:
            conns = list(self._conns.values())
        for c in conns:
            c.close()

    def _thread(self, fn, name, *args):
        t = threading.Thread(target=fn, args=args, name=name, daemon=True)
        t.start()
        return t

    def _emit(self, kind: str, **data):
        if self.on_event:
            try:
                self.on_event(kind, data)
            except Exception:
                pass

    # ------------------------------------------------------------------ presence / contacts
    def is_online(self, mobile: str) -> bool:
        with self._lock:
            c = self._conns.get(mobile)
            return bool(c and c.alive)

    def peer_name(self, mobile: str) -> str:
        if mobile == self.me.mobile:
            return self.name or "Me"
        with self._lock:
            p = self._peers.get(mobile)
        if p and p.get("name"):
            return p["name"]
        c = self.store.get("contact:" + mobile)
        return (c or {}).get("name") or mobile

    def contacts(self) -> list[dict]:
        out = []
        for c in self.store.items("contact:").values():
            c = dict(c)
            c["online"] = self.is_online(c["mobile"])
            out.append(c)
        out.sort(key=lambda c: (not c["online"], (c.get("name") or c["mobile"]).lower()))
        return out

    def contact(self, mobile: str) -> dict | None:
        return self.store.get("contact:" + mobile)

    def set_verified(self, mobile: str, verified: bool = True):
        c = self.contact(mobile)
        if c:
            c["verified"] = bool(verified)
            self.store.put("contact:" + mobile, c)
            self.audit.event("key_verified" if verified else "key_unverified", mobile=mobile,
                             fingerprint=fingerprint(P.b64d(c["pub"])))
            self._emit("peer", mobile=mobile)

    def pending_keys(self, mobile: str) -> list[bytes]:
        """Different keys that tried to use this number since it was pinned."""
        c = self.contact(mobile) or {}
        return [P.b64d(k) for k in c.get("pending", [])]

    def accept_new_key(self, mobile: str, pub: bytes):
        """User compared THIS key's fingerprint with the colleague and accepts it."""
        c = self.contact(mobile)
        if not c or P.b64e(pub) not in c.get("pending", []):
            raise ValueError("That key was not offered for this number.")
        old = c.get("pub")
        c["pub"] = P.b64e(pub)
        c["pending"] = []
        c["verified"] = False
        self.store.put("contact:" + mobile, c)
        self.audit.event("key_change_accepted", mobile=mobile, new_fingerprint=fingerprint(pub),
                         old_fingerprint=fingerprint(P.b64d(old)) if old else "")
        self._emit("peer", mobile=mobile)
        with self._lock:
            self._last_try.pop(mobile, None)
            self._backoff.pop(mobile, None)
        self._try_connect(mobile)

    def connect_ip(self, ip: str, port: int = P.DEFAULT_TCP_PORT):
        """Manual connect (when the network blocks broadcast). LAN addresses only."""
        netfilter.require_lan(ip, self.allow_loopback)
        if not 1 <= int(port) <= 65535:
            raise ValueError("bad port")
        self.audit.event("manual_connect", ip=ip, port=int(port))
        self._thread(self._connect, "lc-connect", (ip, int(port)), None)

    def _allow_new_identity(self, ip: str, mobile: str) -> bool:
        """At most NEW_IDS_PER_IP unknown numbers per source address per hour.

        Stops one machine from pre-claiming the whole 898687xxxx number space.
        """
        now = time.monotonic()
        with self._lock:
            seen = [(t, m) for t, m in self._new_ids.get(ip, []) if now - t < 3600]
            if any(m == mobile for _, m in seen):
                self._new_ids[ip] = seen
                return True
            if len(seen) >= NEW_IDS_PER_IP:
                self._new_ids[ip] = seen
                return False
            seen.append((now, mobile))
            self._new_ids[ip] = seen
            return True

    # ------------------------------------------------------------------ discovery
    def _discovery_loop(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("", self.discovery_port))
        except OSError as e:
            self._emit("status", text=f"Discovery port busy ({e}); use Add by IP")
            return
        self._udp = s
        joined: set[str] = set()
        s.settimeout(1.0)
        next_join = 0.0
        while self._running:
            try:
                if time.monotonic() >= next_join:       # interfaces can change (Wi-Fi, VPN)
                    next_join = time.monotonic() + 30
                    for ip in netfilter.local_lan_ips():
                        if ip in joined:
                            continue
                        try:
                            mreq = socket.inet_aton(P.MULTICAST_GROUP) + socket.inet_aton(ip)
                            s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
                            joined.add(ip)
                        except OSError:
                            pass
                try:
                    data, (ip, _port) = s.recvfrom(65535)
                except socket.timeout:
                    continue
                except OSError:
                    if not self._running:
                        return
                    continue                          # e.g. oversized datagram: just skip it
                if len(data) > P.MAX_ANNOUNCE or not netfilter.is_lan_ip(ip, self.allow_loopback):
                    continue                          # refuse anything from a public address
                a = P.parse_announce(data)
                if a:
                    self._on_announce(a, ip)
            except Exception:                         # noqa: BLE001 - never let one packet kill discovery
                time.sleep(0.05)

    def _announce_loop(self):
        while self._running:
            pkt = P.make_announce(self.me, self.name, self.tcp_port)
            for ip in netfilter.local_lan_ips():
                try:
                    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                    try:
                        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
                        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(ip))
                        s.bind((ip, 0))
                        for target in netfilter.broadcast_targets(ip) + [P.MULTICAST_GROUP]:
                            try:
                                s.sendto(pkt, (target, self.discovery_port))
                            except OSError:
                                pass
                    finally:
                        s.close()
                except OSError:
                    pass
            if self.allow_loopback:
                try:
                    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                        s.sendto(pkt, ("127.0.0.1", self.discovery_port))
                except OSError:
                    pass
            for _ in range(int(P.ANNOUNCE_EVERY * 10)):
                if not self._running:
                    return
                time.sleep(0.1)

    def _on_announce(self, a: dict, ip: str):
        mobile, pub = a["mobile"], a["pub"]
        if mobile == self.me.mobile or pub == self.me.public:
            return
        with self._lock:
            if a["ts"] <= self._announce_ts.get(pub, 0):
                return                                # replayed or reordered announce
        c = self.contact(mobile)
        if c and c.get("pub") != P.b64e(pub):
            return        # not the pinned key: ignore (only a completed handshake can raise a warning)
        if c is None and not self._allow_new_identity(ip, mobile):
            return
        with self._lock:                              # recorded only for announces we accept
            if a["ts"] <= self._announce_ts.get(pub, 0):
                return
            self._announce_ts[pub] = a["ts"]
        now = time.monotonic()
        with self._lock:
            old = self._peers.get(mobile)
            if old is None and len(self._peers) >= MAX_PEERS:
                return
            addr = (ip, a["port"])
            if old and old.get("addr") and old["addr"] != addr:
                # someone may be replaying this announce from another machine: only move
                # when we are not connected and the old address is stale or failing
                if self.is_online(mobile) or (now - old["last_seen"] < P.PEER_TIMEOUT
                                              and not old.get("failed")):
                    old["last_seen"] = now
                    return
            self._peers[mobile] = {"name": a["name"], "addr": addr, "pub": pub, "last_seen": now,
                                   "failed": False if not old or old.get("addr") != addr else old.get("failed")}
            changed = not old or old["name"] != a["name"] or old.get("addr") != addr
        if changed:
            self._emit("peer", mobile=mobile)
        self._try_connect(mobile)

    # ------------------------------------------------------------------ connections
    def _try_connect(self, mobile: str):
        with self._lock:
            if self.is_online(mobile) or mobile in self._connecting:
                return
            p = self._peers.get(mobile)
            if not p or not p.get("addr"):
                return
            now = time.monotonic()
            wait = self._backoff.get(mobile, RECONNECT_EVERY)
            if now - self._last_try.get(mobile, -1e9) < wait:
                return
            self._last_try[mobile] = now
            self._connecting.add(mobile)
            addr = p["addr"]
        self._thread(self._connect, "lc-connect", addr, mobile)

    def _connect(self, addr, expect_mobile: str | None):
        """Outgoing connection. The connect slot is held only until the handshake ends."""
        state = {"held": False}

        def done(ok: bool):
            if state["held"]:
                state["held"] = False
                self._connect_sem.release()
            if expect_mobile:
                with self._lock:
                    self._connecting.discard(expect_mobile)
                    p = self._peers.get(expect_mobile)
                    if ok:
                        self._backoff.pop(expect_mobile, None)
                    else:
                        self._backoff[expect_mobile] = min(
                            RECONNECT_MAX, self._backoff.get(expect_mobile, RECONNECT_EVERY / 2) * 2)
                        if p is not None and p.get("addr") == addr:
                            p["failed"] = True

        reported = {"v": False}

        def report(ok: bool):
            if not reported["v"]:
                reported["v"] = True
                done(ok)

        try:
            if not netfilter.is_lan_ip(addr[0], self.allow_loopback):
                return
            if not self._connect_sem.acquire(timeout=1):
                return
            state["held"] = True
            try:
                sock = socket.create_connection(addr, timeout=HANDSHAKE_TIMEOUT)
            except OSError:
                return
            self._run_connection(sock, addr, True, expect_mobile, report)
        finally:
            report(False)          # no-op when the handshake already reported

    def _accept_loop(self):
        while self._running:
            try:
                sock, addr = self._server.accept()
            except OSError:
                if not self._running:
                    return
                time.sleep(0.5)
                continue
            ip = addr[0]
            with self._lock:
                busy = (self._hs_total >= MAX_HANDSHAKES
                        or self._hs_per_ip.get(ip, 0) >= MAX_HANDSHAKES_PER_IP)
            if busy or not netfilter.is_lan_ip(ip, self.allow_loopback):
                self.audit.event("connection_refused", throttle_key=ip, ip=ip,
                                 reason="too_many_handshakes" if busy else "not_office_lan")
                try:
                    sock.close()                      # public address / flood: refuse at once
                except OSError:
                    pass
                continue
            self._thread(self._run_connection, "lc-conn", sock, addr, False, None)

    def _handshake(self, sock, addr, initiator, expect_mobile):
        ip = addr[0]
        with self._lock:
            self._hs_total += 1
            self._hs_per_ip[ip] = self._hs_per_ip.get(ip, 0) + 1
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            if initiator:
                return crypto.client_handshake(sock, self.me, self.name, expect_mobile, HANDSHAKE_TIMEOUT)
            return crypto.server_handshake(sock, self.me, self.name, HANDSHAKE_TIMEOUT)
        finally:
            with self._lock:
                self._hs_total -= 1
                n = self._hs_per_ip.get(ip, 1) - 1
                if n <= 0:
                    self._hs_per_ip.pop(ip, None)
                else:
                    self._hs_per_ip[ip] = n

    def _run_connection(self, sock: socket.socket, addr, initiator: bool, expect_mobile,
                        on_handshake=None) -> bool:
        report = on_handshake or (lambda ok: None)
        conn = Connection(self, sock, addr, initiator)
        try:
            sess = self._handshake(sock, addr, initiator, expect_mobile)
        except (OSError, ConnectionError, ValueError, P.ProtocolError, crypto.HandshakeError,
                struct.error) as e:
            report(False)
            self.audit.event("handshake_failed", throttle_key=addr[0], ip=addr[0],
                             direction="out" if initiator else "in", error=type(e).__name__)
            conn.alive = False
            try:
                sock.close()
            except OSError:
                pass
            return False
        conn.session = sess
        conn.mobile = sess.peer["mobile"]
        with self._pin_lock:
            accepted = self._check_pin(sess.peer, addr) and self._register(conn)
        report(accepted)
        if not accepted:
            conn.alive = False
            try:
                sock.close()
            except OSError:
                pass
            return False
        sock.settimeout(DEAD_AFTER)
        conn.start_writer()
        try:
            self._on_connected(conn)           # inside the try: an error here still closes the link
            while conn.alive:
                data = P.read_frame(sock)
                conn.last_rx = time.monotonic()
                msg = sess.open(data)
                try:
                    self._dispatch(conn, msg)
                except (P.ProtocolError, KeyError, TypeError, ValueError, OverflowError, IndexError,
                        AttributeError, RuntimeError):
                    pass                               # one bad message: ignore it, keep the link
        except (OSError, ConnectionError, P.ProtocolError, struct.error):
            pass
        finally:
            conn.close()
        return True

    def _check_pin(self, peer: dict, addr) -> bool:
        """Trust on first use: pin the key the first time we meet a number."""
        mobile, pub = peer["mobile"], P.b64e(peer["pub"])
        if mobile == self.me.mobile:
            self.audit.event("identity_refused", throttle_key=addr[0], ip=addr[0], mobile=mobile,
                             reason="uses_my_number")
            return False
        c = self.contact(mobile)
        if c is None:
            if not self._allow_new_identity(addr[0], mobile):
                self.audit.event("identity_refused", throttle_key=addr[0], ip=addr[0], mobile=mobile,
                                 reason="too_many_new_numbers_from_this_ip")
                return False
            self.store.put("contact:" + mobile, {"mobile": mobile, "name": peer["name"], "pub": pub,
                                                 "verified": False, "added": P.now_ms(), "pending": []})
            self.audit.event("key_pinned", ip=addr[0], mobile=mobile, name=peer["name"],
                             fingerprint=fingerprint(peer["pub"]))
            return True
        if c.get("pub") != pub:
            pend = c.get("pending", [])
            if pub not in pend:
                c["pending"] = (pend + [pub])[-MAX_PENDING_KEYS:]
                self.store.put("contact:" + mobile, c)
            self.audit.event("key_mismatch", throttle_key=(mobile, pub), ip=addr[0], mobile=mobile,
                             name=peer["name"], offered_fingerprint=fingerprint(peer["pub"]),
                             pinned_fingerprint=fingerprint(P.b64d(c["pub"])))
            self._emit("key_changed", mobile=mobile)
            return False
        if c.get("name") != peer["name"]:
            c["name"] = peer["name"]
            self.store.put("contact:" + mobile, c)
        return True

    def _register(self, conn: Connection) -> bool:
        with self._lock:
            old = self._conns.get(conn.mobile)
            if old and old.alive:
                stale = time.monotonic() - old.last_rx > PING_EVERY * 1.5
                if not stale and (old.preferred and not conn.preferred):
                    return False
                loser = old
            else:
                loser = None
            self._conns[conn.mobile] = conn
            p = self._peers.setdefault(conn.mobile, {"name": conn.session.peer["name"], "pub":
                                                     conn.session.peer["pub"], "addr": None,
                                                     "last_seen": time.monotonic()})
            p["name"] = conn.session.peer["name"]
            p["pub"] = conn.session.peer["pub"]
            if conn.initiator:
                p["addr"] = conn.addr
                p["failed"] = False
        if loser:
            loser.close()
        return True

    def _on_closed(self, conn: Connection):
        with self._lock:
            if self._conns.get(conn.mobile) is conn:
                del self._conns[conn.mobile]
                p = self._peers.get(conn.mobile)
                if p:
                    p["last_seen"] = time.monotonic()    # keep trying to reconnect for a while
            else:
                return
        self._emit("peer", mobile=conn.mobile)
        for hook in list(self.close_hooks):
            try:
                hook(conn)
            except Exception:      # noqa: BLE001 - a hook must never break the node
                pass

    def _on_connected(self, conn: Connection):
        self._emit("peer", mobile=conn.mobile)
        if self.login:
            conn.send({"t": P.PROFILE, "login": self.login})
        # 1) offline queue, paced so a long backlog never overflows the send queue
        self._thread(self._flush_outbox, "lc-flush", conn)
        # 2) resume unfinished (accepted) downloads from this peer; a download whose last
        #    chunk arrived just before a crash is complete on disk and only needs its check
        # 3) "downloaded" receipts that could not be sent because the peer had gone
        for key, rec in self.store.items("xin:").items():
            if rec.get("peer") != conn.mobile:
                continue
            if rec.get("accepted") and not rec.get("done"):
                self._start_download(conn, key, rec)
            elif rec.get("done") and not rec.get("failed") and not rec.get("notified"):
                if conn.send({"t": P.ACK, "id": rec["offer"]["id"], "file_done": True}):
                    rec["notified"] = True
                    self.store.put(key, rec)

    def _flush_outbox(self, conn: Connection):
        for frame_id, frame in self.store.pending(conn.mobile):
            while conn.alive and conn._q.qsize() > MAX_QUEUE // 2:
                time.sleep(0.05)
            if not conn.alive or not conn.send(frame):
                return
            if frame.get("t") in (P.MSG, P.FILE_OFFER):
                m = self.store.get_message(frame_id)
                if m and m.get("status") == "queued":
                    self._emit("message", msg=self._mark_sent(frame_id))

    def _send_or_queue(self, peer: str, frame_id: str, frame: dict) -> bool:
        """Durably queue a frame for `peer`, and send it now if connected."""
        self.store.queue(peer, frame_id, frame, P.now_ms())
        return self._send_now(peer, frame)

    def _send_now(self, peer: str, frame: dict) -> bool:
        with self._lock:
            c = self._conns.get(peer)
        return bool(c and c.alive and c.send(frame))

    def _maintenance_loop(self):
        while self._running:
            time.sleep(1.0 + random.random())
            if not self._running:
                return
            now = time.monotonic()
            with self._lock:
                conns = list(self._conns.values())
                peers = list(self._peers.items())
            for c in conns:
                if now - c.last_rx > DEAD_AFTER:
                    c.close()
                elif now - c.last_tx > PING_EVERY:
                    c.send({"t": P.PING})
            self._prune(now)
            if now - self._purged_at > self.PURGE_EVERY:
                self._purged_at = now
                try:
                    self.audit.expire()        # old security-log months (≥ 180 days kept)
                    self.purge_old()           # no-op when retention_days is 0
                except Exception:          # noqa: BLE001 - never stop the maintenance loop
                    pass
            for mobile, p in peers:
                if self.is_online(mobile):
                    continue
                if now - p["last_seen"] > 600:
                    with self._lock:                  # forget peers gone for 10 min
                        if self._peers.get(mobile) is p:
                            del self._peers[mobile]
                    continue
                if p.get("addr") and now - p["last_seen"] < P.PEER_TIMEOUT * 3:
                    self._try_connect(mobile)

    def _prune(self, now: float):
        """Keep the in-memory bookkeeping bounded: announces and source addresses come
        from the network (UDP sources can be spoofed), so these tables must not grow forever."""
        with self._lock:
            # an announce older than parse_announce's max age is refused anyway, so its
            # replay entry is no longer needed
            oldest = P.now_ms() - ANNOUNCE_TS_KEEP_MS
            for pub in [k for k, ts in self._announce_ts.items() if ts < oldest]:
                del self._announce_ts[pub]
            for ip in list(self._new_ids):
                seen = [(t, m) for t, m in self._new_ids[ip] if now - t < 3600]
                if seen:
                    self._new_ids[ip] = seen
                else:
                    del self._new_ids[ip]
            for mobile in [m for m in self._last_try
                           if m not in self._peers and now - self._last_try[m] > RECONNECT_MAX * 2]:
                self._last_try.pop(mobile, None)
                self._backoff.pop(mobile, None)
            for mid in [m for m, t in self._progress_at.items() if now - t > 3600]:
                del self._progress_at[mid]

    # ------------------------------------------------------------------ dispatch
    def _dispatch(self, conn: Connection, msg: dict):
        t = msg["t"]
        peer = conn.mobile
        if t == P.PING:
            conn.send({"t": P.PONG})
        elif t == P.PONG:
            pass
        elif t == P.MSG:
            self._on_msg(conn, msg)
        elif t == P.ACK:
            self._on_ack(peer, msg)
        elif t == P.GROUP:
            self._on_group(conn, msg)
        elif t == P.FILE_OFFER:
            self._on_file_offer(conn, msg)
        elif t == P.FILE_REQ:
            self._on_file_req(conn, msg)
        elif t == P.FILE_CHUNK:
            self._on_file_chunk(conn, msg)
        elif t == P.FILE_CANCEL:
            pass
        elif t == P.PROFILE:
            self._on_profile(conn, msg)
        else:
            h = self.handlers.get(t) or (self.handlers.get(P.CALL_PREFIX) if t.startswith(P.CALL_PREFIX)
                                         else None)
            if h:
                h(self, conn, msg)

    def _on_profile(self, conn: Connection, msg: dict):
        """Contact details sent inside the encrypted channel (never in the cleartext hello,
        so a LAN sniffer cannot collect Windows login ids)."""
        login = P.clean_login(msg.get("login"))
        with self._pin_lock:          # same lock as _check_pin: one writer of contact records
            c = self.contact(conn.mobile)
            if c is None or c.get("login", "") == login:
                return
            c["login"] = login
            self.store.put("contact:" + conn.mobile, c)
        self._emit("peer", mobile=conn.mobile)

    # ------------------------------------------------------------------ chat
    def _touch_conv(self, conv: str, msg: dict | None, incoming: bool, active: bool = False):
        with self._state_lock:
            c = self.store.get("conv:" + conv) or {"id": conv, "unread": 0, "last_ts": 0, "last_text": ""}
            if msg is not None:
                c["last_ts"] = max(c.get("last_ts", 0), int(msg["ts"]))
                c["last_text"] = msg.get("text") or (("📎 " + msg["file"]["name"]) if msg.get("file") else "")
                if incoming and not active:
                    c["unread"] = c.get("unread", 0) + 1
            self.store.put("conv:" + conv, c)
        self._emit("conv", conv=conv)

    active_conv: str | None = None      # set by the UI: no unread badge for the open chat

    def conversations(self) -> list[dict]:
        out = []
        for c in self.store.items("conv:").values():
            c = dict(c)
            if is_group_conv(c["id"]):
                g = self.group(c["id"][2:]) or {}
                c["title"] = g.get("name") or "Group"
                c["group"] = True
                c["left"] = bool(g.get("left"))
            else:
                c["title"] = self.peer_name(c["id"])
                c["group"] = False
                c["online"] = self.is_online(c["id"])
            out.append(c)
        out.sort(key=lambda c: -c.get("last_ts", 0))
        return out

    def open_conv(self, conv: str):
        if not self.store.get("conv:" + conv):
            self._touch_conv(conv, None, False)

    def mark_read(self, conv: str):
        changed = False
        with self._state_lock:
            c = self.store.get("conv:" + conv)
            if c and c.get("unread"):
                c["unread"] = 0
                self.store.put("conv:" + conv, c)
                changed = True
        if changed:
            self._emit("conv", conv=conv)

    def history(self, conv: str, limit: int = 500) -> list[dict]:
        return self.store.history(conv, limit)

    # ------------------------------------------------------------------ retention
    PURGE_EVERY = 6 * 3600.0

    def purge_old(self) -> int:
        """Delete chats older than retention_days (office policy; 0 = keep).

        Removes the messages, undelivered queued chat frames, the chat-list preview of
        an expired last message, and the bookkeeping of transfers whose message is gone.
        Files already saved in Downloads are the user's files and are not touched."""
        if not self.retention_days:
            return 0
        cutoff = P.now_ms() - self.retention_days * 86_400_000
        with self._state_lock:
            n, q = self.store.purge_before(cutoff)
            for key, c in self.store.items("conv:").items():
                if c.get("last_ts", 0) < cutoff and c.get("last_text"):
                    c["last_text"] = ""
                    c["unread"] = 0
                    self.store.put(key, c)
            stale = 0
            for prefix in ("xin:", "xout:"):
                for key, rec in self.store.items(prefix).items():
                    if self.store.get_message(rec.get("msg_id", "")) is None:
                        with self._lock:
                            busy = key in self._incoming or key in self._finishing
                        if not busy:
                            if prefix == "xin:":      # unfinished download: its chunks go too
                                part = self.partial_dir / f"{self.store.tag('part:' + key)}.part"
                                try:
                                    part.unlink()
                                except OSError:
                                    pass
                            self.store.delete(key)
                            stale += 1
        if n or q:
            self.audit.event("retention_purge", days=self.retention_days, messages=n, queued=q,
                             transfers=stale)
            self._emit("purged", count=n)
        return n

    def _in_id(self, peer: str, wire_id: str) -> str:
        """Local id of a message received from `peer`: scoped to the sender, so another
        peer reusing the same wire id can never shadow or overwrite it."""
        return "r" + self.store.tag(f"msg:{peer}:{wire_id}")

    def _targets(self, conv: str) -> tuple[list[str], dict | None]:
        if is_group_conv(conv):
            g = self.group(conv[2:])
            if not g or g.get("left") or self.me.mobile not in g["members"]:
                raise ValueError("You are not a member of this group.")
            return [m for m in g["members"] if m != self.me.mobile], g
        if not otp.is_wire_mobile(conv) or conv == self.me.mobile:
            raise ValueError("invalid contact")
        return [conv], None

    def send_text(self, conv: str, text: str) -> dict:
        text = (text or "").strip()
        if not text:
            raise ValueError("empty message")
        if len(text) > MAX_TEXT:
            raise ValueError(f"Message is too long (max {MAX_TEXT} characters).")
        targets, g = self._targets(conv)
        mid, ts = P.new_id(), P.now_ms()
        frame = {"t": P.MSG, "id": mid, "ts": ts, "text": text}
        if g:
            frame["group"] = g["id"]
            frame["gname"] = g["name"]
        msg = {"id": mid, "conv": conv, "from": self.me.mobile, "ts": ts, "text": text, "dir": "out",
               "kind": "text", "status": "queued", "delivered_to": []}
        self.store.add_message(msg)
        sent = False
        for peer in targets:
            sent = self._send_or_queue(peer, mid, frame) or sent
        if sent:
            msg = self._mark_sent(mid) or msg
        self._touch_conv(conv, msg, False)
        self._emit("message", msg=msg)
        return msg

    def _group_for_incoming(self, conn: Connection, m: dict) -> tuple[str | None, bool]:
        """Resolve the conversation of an incoming group message / offer.

        Returns (conv, deliver). conv None + deliver False means "drop but ack";
        deliver False with a conv means "do not ack now, retry later".
        """
        gid = m.get("group")
        peer = conn.mobile
        if not isinstance(gid, str) or not _GID.fullmatch(gid):
            raise P.ProtocolError("bad group id")
        g = self.group(gid)
        if g is None:
            # the message overtook the admin's group state: keep it in a placeholder
            placeholders = sum(1 for x in self.store.items("group:").values() if x.get("placeholder"))
            if placeholders >= MAX_PLACEHOLDERS:
                return group_conv(gid), False          # no ack: it is resent later
            g = {"id": gid, "name": P.clean_name(m.get("gname")) or "Group", "admin": None,
                 "members": [self.me.mobile, peer], "version": 0, "placeholder": True}
            self.store.put("group:" + gid, g)
            self._emit("group", group=g)
        elif g.get("placeholder"):
            if peer not in g["members"] and len(g["members"]) < MAX_GROUP_MEMBERS:
                g["members"].append(peer)              # real membership comes with the admin's state
                self.store.put("group:" + gid, g)
        elif g.get("left") or peer not in g["members"]:
            return None, False                         # not a member (any more): drop
        return group_conv(gid), True

    def _on_msg(self, conn: Connection, m: dict):
        P.require(m, id=str, ts=int)
        peer = conn.mobile
        text = m.get("text")
        if not isinstance(text, str) or not text or len(text) > MAX_TEXT or len(m["id"]) > 64:
            raise P.ProtocolError("bad msg")
        conv = peer
        if m.get("group") is not None:
            conv, deliver = self._group_for_incoming(conn, m)
            if not deliver:
                if conv is None:
                    conn.send({"t": P.ACK, "id": m["id"]})   # stop resends
                return
        msg = {"id": self._in_id(peer, m["id"]), "wire_id": m["id"], "conv": conv, "from": peer,
               "ts": clamp_ts(m["ts"]), "rx": P.now_ms(), "text": text, "dir": "in", "kind": "text",
               "status": "received"}
        if self.store.add_message(msg):
            self._touch_conv(conv, msg, True, self.active_conv == conv)
            self._emit("message", msg=msg)
        conn.send({"t": P.ACK, "id": m["id"]})

    def _on_ack(self, peer: str, a: dict):
        P.require(a, id=str)
        with self._state_lock:
            self.store.unqueue(peer, a["id"])
            msg = self.store.get_message(a["id"])
            if not msg or msg.get("dir") != "out":
                return
            targets = msg.get("targets")
            if is_group_conv(msg["conv"]):
                g = self.group(msg["conv"][2:]) or {"members": []}
                if peer not in g["members"] and peer not in msg.get("delivered_to", []):
                    return                             # not a recipient: ignore its receipts
            elif msg["conv"] != peer:
                return
            if a.get("file_done"):
                done = set(msg.get("downloaded_by", [])) | {peer}
                changes = {"downloaded_by": sorted(done)}
                if not is_group_conv(msg["conv"]):
                    changes["status"] = "downloaded"
                upd = self.store.update_message(a["id"], **changes)
            else:
                delivered = set(msg.get("delivered_to", [])) | {peer}
                changes = {"delivered_to": sorted(delivered)}
                if is_group_conv(msg["conv"]):
                    g = self.group(msg["conv"][2:]) or {"members": []}
                    others = set(targets or g["members"]) - {self.me.mobile}
                    if others <= delivered:
                        changes["status"] = "delivered"
                elif msg.get("status") != "downloaded":
                    changes["status"] = "delivered"
                upd = self.store.update_message(a["id"], **changes)
        self._emit("message", msg=upd)

    def _mark_sent(self, mid: str) -> dict | None:
        """queued -> sent, unless an ack already moved it further."""
        with self._state_lock:
            m = self.store.get_message(mid)
            if m and m.get("status") == "queued":
                m = self.store.update_message(mid, status="sent")
            return m

    # ------------------------------------------------------------------ groups
    def group(self, gid: str) -> dict | None:
        return self.store.get("group:" + gid)

    def groups(self) -> list[dict]:
        gs = list(self.store.items("group:").values())
        gs.sort(key=lambda g: g.get("name", "").lower())
        return gs

    def _system(self, conv: str, text: str):
        msg = {"id": P.new_id(), "conv": conv, "from": "", "ts": P.now_ms(), "text": text,
               "dir": "sys", "kind": "system", "status": ""}
        self.store.add_message(msg)
        self._touch_conv(conv, msg, False)
        self._emit("message", msg=msg)

    def _describe_change(self, old: dict | None, new: dict, actor: str) -> list[str]:
        who = "You" if actor == self.me.mobile else self.peer_name(actor)
        if not old or old.get("version", 0) == 0:
            if actor != self.me.mobile:
                return [f"{who} added you to the group \"{new['name']}\""]
            return [f"{who} created the group \"{new['name']}\""]
        notes = []
        if old["name"] != new["name"]:
            notes.append(f"{who} renamed the group to \"{new['name']}\"")
        for m in sorted(set(new["members"]) - set(old["members"])):
            notes.append(f"{who} added {'you' if m == self.me.mobile else self.peer_name(m)}")
        for m in sorted(set(old["members"]) - set(new["members"])):
            notes.append(f"{who} removed {'you' if m == self.me.mobile else self.peer_name(m)}")
        return notes

    def _apply_group(self, new: dict, actor: str):
        old = self.group(new["id"])
        new = dict(new)
        new.pop("placeholder", None)
        new["left"] = self.me.mobile not in new["members"]
        self.store.put("group:" + new["id"], new)
        before = set((old or {}).get("members", []))
        after = set(new["members"])
        self.audit.event("group_state", gid=new["id"], admin=new.get("admin"), by=actor,
                         version=new.get("version"), members=len(after),
                         added=sorted(after - before) if old else [],
                         removed=sorted(before - after), i_am_member=not new["left"])
        conv = group_conv(new["id"])
        for note in self._describe_change(old, new, actor):
            self._system(conv, note)
        self._emit("group", group=new)

    def _publish_group(self, g: dict, notify: set[str]):
        frame_id = P.new_id()
        frame = {"t": P.GROUP, "id": frame_id,
                 "group": {k: g[k] for k in ("id", "name", "admin", "members", "version", "nonce")}}
        for m in notify - {self.me.mobile}:
            self._send_or_queue(m, frame_id, frame)

    def _check_members(self, members) -> list[str]:
        out = []
        for m in members:
            m = otp.normalize_mobile(m)
            if not otp.is_wire_mobile(m):
                raise ValueError(f"{m}: {otp.mobile_problem(m) or 'invalid number'}")
            if m not in out:
                out.append(m)
        if len(out) >= MAX_GROUP_MEMBERS:
            raise ValueError(f"A group can have at most {MAX_GROUP_MEMBERS} members.")
        return out

    def _admin_group(self, gid: str) -> dict:
        g = self.group(gid)
        if not g:
            raise ValueError("unknown group")
        if g.get("admin") != self.me.mobile:
            raise ValueError("Only the group admin can change the group.")
        return g

    def create_group(self, name: str, members) -> dict:
        name = P.clean_name(name)
        if not name:
            raise ValueError("Enter a group name.")
        ms = [self.me.mobile] + [m for m in self._check_members(members) if m != self.me.mobile]
        nonce = P.new_id()
        g = {"id": make_gid(self.me.mobile, self.me.public, nonce), "nonce": nonce, "name": name,
             "admin": self.me.mobile, "members": ms, "version": 1}
        self._apply_group(g, self.me.mobile)
        self._publish_group(g, set(ms))
        return self.group(g["id"])

    def _change_group(self, gid: str, name: str | None = None, add=(), remove=()) -> dict:
        g = self._admin_group(gid)
        old_members = set(g["members"])
        new = dict(g)
        if name is not None:
            name = P.clean_name(name)
            if not name:
                raise ValueError("Enter a group name.")
            new["name"] = name
        ms = list(g["members"])
        for m in self._check_members(add):
            if m not in ms:
                ms.append(m)
        for m in self._check_members(remove):
            if m == self.me.mobile:
                raise ValueError("The admin cannot remove themselves.")
            if m in ms:
                ms.remove(m)
        if len(ms) > MAX_GROUP_MEMBERS:
            raise ValueError(f"A group can have at most {MAX_GROUP_MEMBERS} members.")
        new["members"] = ms
        new["version"] = g["version"] + 1
        new.pop("left", None)
        self._apply_group(new, self.me.mobile)
        self._publish_group(new, old_members | set(ms))   # removed members learn it too
        return self.group(gid)

    def rename_group(self, gid: str, name: str) -> dict:
        return self._change_group(gid, name=name)

    def add_members(self, gid: str, members) -> dict:
        return self._change_group(gid, add=members)

    def remove_members(self, gid: str, members) -> dict:
        return self._change_group(gid, remove=members)

    def _on_group(self, conn: Connection, m: dict):
        P.require(m, id=str, group=dict)
        g = m["group"]
        P.require(g, id=str, name=str, admin=str, members=list, version=int, nonce=str)
        conn.send({"t": P.ACK, "id": m["id"]})
        if g["admin"] != conn.mobile or not _GID.fullmatch(g["id"]) or not _NONCE.fullmatch(g["nonce"]):
            return                                  # only the admin may publish the group state
        if make_gid(conn.mobile, conn.session.peer["pub"], g["nonce"]) != g["id"]:
            return                                  # group id is not bound to this admin's key
        if not (0 < g["version"] < 2 ** 53):
            return
        members = list(dict.fromkeys(x for x in g["members"] if otp.is_wire_mobile(x)))
        if g["admin"] not in members or len(members) > MAX_GROUP_MEMBERS:
            return
        old = self.group(g["id"])
        if old and not old.get("placeholder") and g["version"] <= old.get("version", 0):
            return                                  # stale or replayed state
        self._apply_group({"id": g["id"], "nonce": g["nonce"], "name": P.clean_name(g["name"]) or "Group",
                           "admin": g["admin"], "members": members, "version": g["version"]}, conn.mobile)

    # ------------------------------------------------------------------ files
    def send_file(self, conv: str, path) -> dict:
        path = Path(path)
        if not path.is_file():
            raise ValueError("file not found")
        files.check_type(path, path.name)            # office allowlist + real content
        targets, g = self._targets(conv)
        mid = P.new_id()
        offer = files.make_offer(path, mid)
        offer["ts"] = P.now_ms()
        if g:
            offer["group"] = g["id"]
            offer["gname"] = g["name"]
        info = {k: offer[k] for k in ("fid", "name", "size", "sha256")}
        info["path"] = str(path)
        msg = {"id": mid, "conv": conv, "from": self.me.mobile, "ts": offer["ts"], "text": "",
               "dir": "out", "kind": "file", "file": info, "status": "queued", "delivered_to": []}
        with self._state_lock:              # one step for purge_old: record + message together
            self.store.put("xout:" + offer["fid"], {"path": str(path), "offer": offer,
                                                    "recipients": targets, "msg_id": mid, "conv": conv})
            self.store.add_message(msg)
        self.audit.event("file_sent", name=info["name"], size=info["size"], sha256=info["sha256"],
                         to=targets, group=g["id"] if g else "")
        sent = False
        for peer in targets:
            sent = self._send_or_queue(peer, mid, offer) or sent
        if sent:
            msg = self._mark_sent(mid) or msg
        self._touch_conv(conv, msg, False)
        self._emit("message", msg=msg)
        return msg

    def _xin_key(self, peer: str, fid: str) -> str:
        return f"xin:{peer}:{fid}"

    def _incoming_for(self, key: str, rec: dict) -> files.IncomingFile | None:
        with self._lock:
            inc = self._incoming.get(key)
            if inc is None:
                try:
                    inc = files.IncomingFile(rec["offer"], self.partial_dir, self.downloads,
                                             key=self.store.tag("part:" + key), peer=rec["peer"], strict=True)
                except (OSError, P.ProtocolError):
                    return None
                self._incoming[key] = inc
            return inc

    def _disk_ok(self, size: int) -> bool:
        try:
            for folder in (self.partial_dir, self.downloads):
                folder.mkdir(parents=True, exist_ok=True)
                if shutil.disk_usage(folder).free < size + DISK_RESERVE:
                    return False
        except OSError:
            return False
        return True

    def _active_downloads(self, peer: str) -> int:
        return sum(1 for r in self.store.items("xin:").values()
                   if r.get("peer") == peer and r.get("accepted") and not r.get("done"))

    def _on_file_offer(self, conn: Connection, offer: dict):
        files.check_offer(offer)
        peer = conn.mobile
        P.require(offer, ts=int)
        conv = peer
        if offer.get("group") is not None:
            conv, deliver = self._group_for_incoming(conn, offer)
            if not deliver:
                if conv is None:
                    conn.send({"t": P.ACK, "id": offer["id"]})
                return
        key = self._xin_key(peer, offer["fid"])
        mid = self._in_id(peer, offer["id"])
        with self._state_lock:
            rec = self.store.get(key)
            if rec is None:
                rec = {"offer": {k: offer[k] for k in ("id", "fid", "name", "size", "sha256", "chunk")},
                       "peer": peer, "conv": conv, "msg_id": mid, "done": False, "accepted": False}
                status = "offered"
                if not files.is_allowed(files.safe_name(offer["name"])):
                    rec.update(done=True, failed=True, blocked=True)   # never downloaded
                    status = "blocked"
                    self.audit.event("file_blocked", mobile=peer, name=files.safe_name(offer["name"]),
                                     size=offer["size"], sha256=offer["sha256"], reason="type_not_allowed")
                    self._emit("status", text=f"Blocked a file from {self.peer_name(peer)}: only "
                                              f"{files.ALLOWED_TEXT} files are allowed.")
                if status == "offered" and offer["size"] <= self.auto_download and self._active_downloads(peer) < MAX_ACTIVE_DOWNLOADS_PER_PEER:
                    if self._disk_ok(offer["size"]):
                        rec["accepted"] = True
                        status = "downloading"
                self.store.put(key, rec)
                msg = {"id": mid, "wire_id": offer["id"], "conv": conv, "from": peer,
                       "ts": clamp_ts(offer["ts"]), "rx": P.now_ms(), "text": "", "dir": "in",
                       "kind": "file", "status": status,
                       "file": {"fid": offer["fid"], "name": files.safe_name(offer["name"]),
                                "size": offer["size"], "sha256": offer["sha256"], "path": "", "done": 0}}
                if self.store.add_message(msg):
                    self._touch_conv(conv, msg, True, self.active_conv == conv)
                    self._emit("message", msg=msg)
        conn.send({"t": P.ACK, "id": offer["id"]})
        if rec.get("done") and not rec.get("failed"):
            conn.send({"t": P.ACK, "id": offer["id"], "file_done": True})
            return
        if rec.get("accepted") and not rec.get("done"):
            self._start_download(conn, key, rec)

    def accept_file(self, msg_id: str) -> bool:
        """User clicked Download on an offered file. Returns False if there is no room."""
        for key, rec in self.store.items("xin:").items():
            if rec.get("msg_id") != msg_id or rec.get("done"):
                continue
            if not self._disk_ok(rec["offer"]["size"]):
                raise ValueError("Not enough free disk space for this file.")
            rec["accepted"] = True
            self.store.put(key, rec)
            self._emit("message", msg=self.store.update_message(msg_id, status="downloading"))
            with self._lock:
                conn = self._conns.get(rec["peer"])
            if conn and conn.alive:
                self._start_download(conn, key, rec)
            return True
        return False

    def _start_download(self, conn: Connection, key: str, rec: dict):
        inc = self._incoming_for(key, rec)
        if inc is None:
            return
        if inc.complete:
            self._finish_incoming(conn, key, rec, inc)
        else:
            self._request(conn, key, inc)

    def _on_file_req(self, conn: Connection, req: dict):
        P.require(req, fid=str, idx=int, n=int)
        rec = self.store.get("xout:" + req["fid"])
        if not rec or conn.mobile not in rec["recipients"]:
            conn.send({"t": P.FILE_CANCEL, "fid": req["fid"], "why": "unknown file"})
            return
        if is_group_conv(rec["conv"]):
            g = self.group(rec["conv"][2:]) or {"members": []}
            if conn.mobile not in g["members"]:          # removed from the group since
                conn.send({"t": P.FILE_CANCEL, "fid": req["fid"], "why": "not a member"})
                return
        busy, windows = conn.windows_busy(req["fid"])
        if busy or windows >= MAX_WINDOWS:
            return                    # one window per file, a few files at a time: no memory blow-up
        offer = rec["offer"]
        count = files.chunk_count(offer["size"], offer["chunk"])
        idx = max(0, min(req["idx"], count))
        n = max(1, min(req["n"], files.WINDOW * 2))
        try:
            if Path(rec["path"]).stat().st_size != offer["size"]:
                raise OSError("changed")
            out = files.OutgoingFile(rec["path"], offer)
            for frame in out.chunk_frames(idx, n):
                if not conn.send(frame):
                    return
        except (OSError, IndexError):
            conn.send({"t": P.FILE_CANCEL, "fid": req["fid"], "why": "file is no longer available"})
            return
        done = min(offer["size"], (idx + n) * offer["chunk"])
        self._progress(offer["fid"], rec["msg_id"], rec["conv"], done, offer["size"], "out",
                       force=done >= offer["size"])

    def _request(self, conn: Connection, key: str, inc: files.IncomingFile):
        req = inc.request()
        self._req[key] = (req["idx"], req["idx"] + req["n"])
        conn.send(req)

    def _progress(self, fid, msg_id, conv, done, size, direction, force=False):
        now = time.monotonic()
        last = self._progress_at.get(msg_id, 0)
        if now - last < (0.05 if force else 0.15):
            return
        self._progress_at[msg_id] = now
        self._emit("transfer", fid=fid, msg_id=msg_id, conv=conv, done=done, size=size, dir=direction)

    def _on_file_chunk(self, conn: Connection, ch: dict):
        P.require(ch, fid=str, idx=int)
        key = self._xin_key(conn.mobile, ch["fid"])
        rec = self.store.get(key)
        if not rec or not rec.get("accepted") or rec.get("done"):
            return
        inc = self._incoming_for(key, rec)
        if inc is None:
            return
        try:
            ok = inc.accept_chunk(ch)
        except OSError as e:
            self._emit("status", text=f"Cannot write download: {e}")
            return
        if not ok:
            if ch["idx"] == inc.next_index() or self._req.get(key, (-1, 0))[0] != inc.next_index():
                self._request(conn, key, inc)     # corrupt or out of order: ask again, once
            return
        self._progress(inc.fid, rec["msg_id"], rec["conv"], inc.received, inc.size, "in",
                       force=inc.complete)
        if inc.complete:
            self._finish_incoming(conn, key, rec, inc)
        elif inc.next_index() >= self._req.get(key, (0, 0))[1]:
            self._request(conn, key, inc)         # window done: next window

    def _finish_incoming(self, conn: Connection, key: str, rec: dict, inc: files.IncomingFile):
        """All chunks are in. Hashing a multi-GB file takes a while, so it runs on its own
        thread: the connection's reader thread keeps reading (pings, other chats) meanwhile."""
        with self._lock:
            if inc.finished or key in self._finishing:
                return
            self._finishing.add(key)

        def work():
            try:
                self._finish_now(key, rec, inc)
            finally:
                with self._lock:
                    self._finishing.discard(key)
        self._thread(work, "lc-verify")

    def _conn_for(self, mobile: str) -> Connection | None:
        with self._lock:
            c = self._conns.get(mobile)
        return c if c and c.alive else None

    def _finish_now(self, key: str, rec: dict, inc: files.IncomingFile):
        if inc.finished:
            return
        try:
            dest = inc.finish()
        except files.BlockedType as e:              # content did not match its type
            self.audit.event("file_blocked", mobile=rec["peer"], name=rec["offer"]["name"],
                             size=rec["offer"]["size"], sha256=rec["offer"]["sha256"],
                             reason="content_does_not_match_type")
            self._emit("status", text=str(e))
            with self._lock:
                self._incoming.pop(key, None)
                self._req.pop(key, None)
            rec.update(done=True, failed=True, blocked=True)
            self.store.put(key, rec)
            self._emit("message", msg=self.store.update_message(rec["msg_id"], status="blocked"))
            return
        except files.IntegrityError as e:
            if inc.finished:
                return
            self._emit("status", text=str(e))
            with self._lock:
                self._incoming.pop(key, None)
                self._req.pop(key, None)
            rec["retries"] = rec.get("retries", 0) + 1
            if rec["retries"] > 2:
                rec["done"] = rec["failed"] = True
                self.store.put(key, rec)
                self._emit("message", msg=self.store.update_message(rec["msg_id"], status="failed"))
                return
            self.store.put(key, rec)
            inc2 = self._incoming_for(key, rec)      # start over from zero
            conn = self._conn_for(rec["peer"])
            if inc2 is not None and conn:
                self._request(conn, key, inc2)
            return
        except OSError as e:
            self._emit("status", text=f"Cannot save download: {e}")
            return
        rec["done"] = True                 # stored first: late chunks are then ignored
        rec["path"] = str(dest)
        rec["notified"] = False
        self.store.put(key, rec)
        self.audit.event("file_received", mobile=rec["peer"], name=dest.name, size=inc.size,
                         sha256=rec["offer"]["sha256"], saved_to=str(dest))
        with self._lock:
            self._incoming.pop(key, None)
            self._req.pop(key, None)
            self._progress_at.pop(rec["msg_id"], None)
        m = self.store.get_message(rec["msg_id"])
        if m:
            f = dict(m.get("file") or {})
            f["path"] = str(dest)
            f["name"] = dest.name
            f["done"] = inc.size
            f["unsafe"] = files.is_dangerous(dest.name)
            self._emit("message", msg=self.store.update_message(rec["msg_id"], file=f, status="received"))
        conn = self._conn_for(rec["peer"])
        if conn and conn.send({"t": P.ACK, "id": rec["offer"]["id"], "file_done": True}):
            rec["notified"] = True
            self.store.put(key, rec)
        # not sent (peer gone)? _on_connected sends the receipt on the next connection
