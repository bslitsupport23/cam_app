"""The peer-to-peer node: discovery, connections, chat, groups, offline queue, files.

Threads (all daemon):
  accept        TCP listener, one reader + one writer thread per connection
  discovery     UDP listener for signed announcements (broadcast + multicast)
  announce      sends our announcement every few seconds on every LAN interface
  maintenance   keep-alive pings, dead-connection cleanup, reconnects

Everything that must survive a restart (messages, outbox, groups, contacts,
transfers) lives in the encrypted Store. A frame stays in the outbox until the
peer acknowledges it, so messages for an offline peer are delivered when it
comes back, and a dropped connection never loses a message.

The UI subscribes with `on_event(kind, data)`; it is called from network
threads (the Qt layer re-posts it to the GUI thread).

Events: "peer" {mobile}, "message" {msg}, "conv" {conv}, "group" {group},
        "transfer" {fid, msg_id, conv, done, size, dir}, "key_changed" {mobile},
        "status" {text}
"""
from __future__ import annotations

import queue
import random
import re
import socket
import struct
import threading
import time
from pathlib import Path

from . import crypto, files, netfilter, otp
from . import protocol as P
from .identity import Identity
from .store import Store

PING_EVERY = 10.0
DEAD_AFTER = 40.0
RECONNECT_EVERY = 8.0
HANDSHAKE_TIMEOUT = 10.0
MAX_TEXT = 16_000
_GID = re.compile(r"[0-9a-f]{32}")


def group_conv(gid: str) -> str:
    return "g:" + gid


def is_group_conv(conv: str) -> bool:
    return conv.startswith("g:")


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

    @property
    def preferred(self) -> bool:
        """Of two connections between the same pair, keep the one the lower number opened."""
        me, peer = self.node.me.mobile, self.mobile or ""
        return (me < peer) == self.initiator

    def send(self, msg: dict) -> bool:
        if not self.alive:
            return False
        self._q.put(msg)
        return True

    def start_writer(self):
        threading.Thread(target=self._writer, name=f"lc-tx-{self.mobile}", daemon=True).start()

    def _writer(self):
        while True:
            msg = self._q.get()
            if msg is None:
                return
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
                 allow_loopback: bool = False, discovery: bool = True):
        if otp.mobile_problem(me.mobile):
            raise ValueError("invalid mobile number")
        self.me = me
        self.name = name[:64]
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
        self.handlers: dict = {}           # extra message types, e.g. "call.*" in Phase 2
        self._lock = threading.RLock()
        # serialises read-modify-write of stored messages / conversations: acks from
        # several members arrive on different connection threads at the same time
        self._state_lock = threading.RLock()
        self._conns: dict[str, Connection] = {}
        self._connecting: set[str] = set()
        self._peers: dict[str, dict] = {}  # mobile -> {name, addr, pub, last_seen}
        self._last_try: dict[str, float] = {}
        self._incoming: dict[str, files.IncomingFile] = {}
        self._progress_at: dict[str, float] = {}
        self._req: dict[str, tuple[int, int]] = {}   # fid -> (first, end) of the last request
        self._running = False
        self._server: socket.socket | None = None
        self._udp: socket.socket | None = None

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

    # ------------------------------------------------------------------ presence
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
        for k, c in self.store.items("contact:").items():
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
            self._emit("peer", mobile=mobile)

    def accept_new_key(self, mobile: str):
        """User confirmed (in person) that the contact really changed PC/key."""
        c = self.contact(mobile)
        if c and c.get("pending_pub"):
            c["pub"] = c.pop("pending_pub")
            c["verified"] = False
            self.store.put("contact:" + mobile, c)
            self._emit("peer", mobile=mobile)
            self._try_connect(mobile)

    def connect_ip(self, ip: str, port: int = P.DEFAULT_TCP_PORT):
        """Manual connect (when the network blocks broadcast). LAN addresses only."""
        netfilter.require_lan(ip, self.allow_loopback)
        self._thread(self._connect, "lc-connect", (ip, int(port)), None)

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
                data, (ip, _port) = s.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                if not self._running:
                    return
                time.sleep(1)
                continue
            if not netfilter.is_lan_ip(ip, self.allow_loopback):
                continue                              # refuse anything from a public address
            a = P.parse_announce(data)
            if a:
                self._on_announce(a, ip)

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
        mobile = a["mobile"]
        if mobile == self.me.mobile or a["pub"] == self.me.public:
            return
        c = self.contact(mobile)
        if c and c.get("pub") and c["pub"] != P.b64e(a["pub"]):
            if c.get("pending_pub") != P.b64e(a["pub"]):
                c["pending_pub"] = P.b64e(a["pub"])
                self.store.put("contact:" + mobile, c)
                self._emit("key_changed", mobile=mobile)
            return
        with self._lock:
            old = self._peers.get(mobile)
            self._peers[mobile] = {"name": a["name"], "addr": (ip, a["port"]), "pub": a["pub"],
                                   "last_seen": time.monotonic()}
            changed = not old or old["name"] != a["name"] or old["addr"] != (ip, a["port"])
        if changed:
            self._emit("peer", mobile=mobile)
        self._try_connect(mobile)

    # ------------------------------------------------------------------ connections
    def _try_connect(self, mobile: str):
        with self._lock:
            if self.is_online(mobile) or mobile in self._connecting:
                return
            p = self._peers.get(mobile)
            if not p:
                return
            now = time.monotonic()
            if now - self._last_try.get(mobile, -1e9) < RECONNECT_EVERY:
                return
            self._last_try[mobile] = now
            self._connecting.add(mobile)
            addr = p["addr"]
        self._thread(self._connect, "lc-connect", addr, mobile)

    def _connect(self, addr, expect_mobile: str | None):
        try:
            if not netfilter.is_lan_ip(addr[0], self.allow_loopback):
                return
            try:
                sock = socket.create_connection(addr, timeout=HANDSHAKE_TIMEOUT)
            except OSError:
                return
            self._run_connection(sock, addr, True, expect_mobile)
        finally:
            if expect_mobile:
                with self._lock:
                    self._connecting.discard(expect_mobile)

    def _accept_loop(self):
        while self._running:
            try:
                sock, addr = self._server.accept()
            except OSError:
                if not self._running:
                    return
                time.sleep(0.5)
                continue
            if not netfilter.is_lan_ip(addr[0], self.allow_loopback):
                try:
                    sock.close()                      # public address: refuse before any byte
                except OSError:
                    pass
                continue
            self._thread(self._run_connection, "lc-conn", sock, addr, False, None)

    def _run_connection(self, sock: socket.socket, addr, initiator: bool, expect_mobile):
        conn = Connection(self, sock, addr, initiator)
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            sock.settimeout(HANDSHAKE_TIMEOUT)
            if initiator:
                sess = crypto.client_handshake(sock, self.me, self.name, expect_mobile)
            else:
                sess = crypto.server_handshake(sock, self.me, self.name)
        except (OSError, ConnectionError, ValueError, P.ProtocolError, crypto.HandshakeError,
                struct.error):
            conn.alive = False
            try:
                sock.close()
            except OSError:
                pass
            return
        conn.session = sess
        conn.mobile = sess.peer["mobile"]
        if not self._check_pin(sess.peer, addr) or not self._register(conn):
            conn.alive = False
            try:
                sock.close()
            except OSError:
                pass
            return
        sock.settimeout(DEAD_AFTER)
        conn.start_writer()
        self._on_connected(conn)
        try:
            while conn.alive:
                data = P.read_frame(sock)
                conn.last_rx = time.monotonic()
                msg = sess.open(data)
                try:
                    self._dispatch(conn, msg)
                except (P.ProtocolError, KeyError, TypeError, ValueError):
                    pass                               # one bad message: ignore it, keep the link
        except (OSError, ConnectionError, P.ProtocolError, struct.error):
            pass
        finally:
            conn.close()

    def _check_pin(self, peer: dict, addr) -> bool:
        """Trust on first use: pin the key the first time we meet a number."""
        mobile, pub = peer["mobile"], P.b64e(peer["pub"])
        c = self.contact(mobile)
        if c is None:
            self.store.put("contact:" + mobile, {"mobile": mobile, "name": peer["name"], "pub": pub,
                                                 "verified": False, "added": P.now_ms()})
            return True
        if c.get("pub") != pub:
            if c.get("pending_pub") != pub:
                c["pending_pub"] = pub
                self.store.put("contact:" + mobile, c)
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
                self._conns[conn.mobile] = conn
                loser = old
            else:
                self._conns[conn.mobile] = conn
                loser = None
            p = self._peers.setdefault(conn.mobile, {"name": conn.session.peer["name"], "pub":
                                                     conn.session.peer["pub"], "addr": None,
                                                     "last_seen": time.monotonic()})
            p["name"] = conn.session.peer["name"]
            if conn.initiator:
                p["addr"] = conn.addr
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

    def _on_connected(self, conn: Connection):
        self._emit("peer", mobile=conn.mobile)
        # 1) offline queue
        for frame_id, frame in self.store.pending(conn.mobile):
            conn.send(frame)
            if frame.get("t") in (P.MSG, P.FILE_OFFER):
                m = self.store.get_message(frame_id)
                if m and m.get("status") == "queued":
                    self._emit("message", msg=self._mark_sent(frame_id))
        # 2) resume unfinished downloads from this peer
        for k, rec in self.store.items("xin:").items():
            if rec.get("peer") == conn.mobile and not rec.get("done"):
                inc = self._incoming_for(rec)
                if inc is not None:
                    self._request(conn, inc)

    def _send_or_queue(self, peer: str, frame_id: str, frame: dict) -> bool:
        """Durably queue a frame for `peer`, and send it now if connected."""
        self.store.queue(peer, frame_id, frame, P.now_ms())
        with self._lock:
            c = self._conns.get(peer)
        return bool(c and c.alive and c.send(frame))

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
            for mobile, p in peers:
                if self.is_online(mobile):
                    continue
                if p.get("addr") and now - p["last_seen"] < P.PEER_TIMEOUT * 3:
                    self._try_connect(mobile)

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
        else:
            h = self.handlers.get(t) or (self.handlers.get(P.CALL_PREFIX) if t.startswith(P.CALL_PREFIX)
                                         else None)
            if h:
                h(self, conn, msg)

    # ------------------------------------------------------------------ chat
    def _touch_conv(self, conv: str, msg: dict | None, incoming: bool, active: bool = False):
        with self._state_lock:
            self._touch_conv_locked(conv, msg, incoming, active)

    def _touch_conv_locked(self, conv: str, msg: dict | None, incoming: bool, active: bool):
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
        for k, c in self.store.items("conv:").items():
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
        with self._state_lock:
            self._mark_read_locked(conv)

    def _mark_read_locked(self, conv: str):
        c = self.store.get("conv:" + conv)
        if c and c.get("unread"):
            c["unread"] = 0
            self.store.put("conv:" + conv, c)
            self._emit("conv", conv=conv)

    def history(self, conv: str, limit: int = 500) -> list[dict]:
        return self.store.history(conv, limit)

    def _targets(self, conv: str) -> tuple[list[str], dict | None]:
        if is_group_conv(conv):
            g = self.group(conv[2:])
            if not g or g.get("left") or self.me.mobile not in g["members"]:
                raise ValueError("You are not a member of this group.")
            return [m for m in g["members"] if m != self.me.mobile], g
        if otp.mobile_problem(conv):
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

    def _on_msg(self, conn: Connection, m: dict):
        P.require(m, id=str, ts=int)
        peer = conn.mobile
        text = m.get("text")
        if not isinstance(text, str) or not text or len(text) > MAX_TEXT or len(m["id"]) > 64:
            raise P.ProtocolError("bad msg")
        conv = peer
        gid = m.get("group")
        if gid is not None:
            if not isinstance(gid, str) or not _GID.fullmatch(gid):
                raise P.ProtocolError("bad group id")
            g = self.group(gid)
            if g is None:
                # message overtook the group invitation (admin offline): keep it
                name = m.get("gname") if isinstance(m.get("gname"), str) else "Group"
                g = {"id": gid, "name": name[:64], "admin": None, "members": [self.me.mobile, peer],
                     "version": 0}
                self.store.put("group:" + gid, g)
                self._emit("group", group=g)
            elif g.get("left") or peer not in g["members"]:
                conn.send({"t": P.ACK, "id": m["id"]})       # not a member: drop, stop resends
                return
            conv = group_conv(gid)
        ts = min(m["ts"], P.now_ms() + 60_000)
        msg = {"id": m["id"], "conv": conv, "from": peer, "ts": ts, "text": text, "dir": "in",
               "kind": "text", "status": "received"}
        if self.store.add_message(msg):
            self._touch_conv(conv, msg, True, self.active_conv == conv)
            self._emit("message", msg=msg)
        conn.send({"t": P.ACK, "id": m["id"]})

    def _on_ack(self, peer: str, a: dict):
        with self._state_lock:
            self._on_ack_locked(peer, a)

    def _mark_sent(self, mid: str) -> dict | None:
        """queued -> sent, unless an ack already moved it further."""
        with self._state_lock:
            m = self.store.get_message(mid)
            if m and m.get("status") == "queued":
                m = self.store.update_message(mid, status="sent")
            return m

    def _on_ack_locked(self, peer: str, a: dict):
        P.require(a, id=str)
        self.store.unqueue(peer, a["id"])
        msg = self.store.get_message(a["id"])
        if not msg or msg.get("dir") != "out":
            return
        if a.get("file_done"):
            done = set(msg.get("downloaded_by", [])) | {peer}
            changes = {"downloaded_by": sorted(done)}
            if not is_group_conv(msg["conv"]):
                changes["status"] = "downloaded"
            self._emit("message", msg=self.store.update_message(a["id"], **changes))
            return
        delivered = set(msg.get("delivered_to", [])) | {peer}
        changes = {"delivered_to": sorted(delivered)}
        if is_group_conv(msg["conv"]):
            g = self.group(msg["conv"][2:]) or {"members": []}
            others = set(g["members"]) - {self.me.mobile}
            if others <= delivered:
                changes["status"] = "delivered"
        elif msg.get("status") != "downloaded":
            changes["status"] = "delivered"
        self._emit("message", msg=self.store.update_message(a["id"], **changes))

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
        new["left"] = self.me.mobile not in new["members"]
        self.store.put("group:" + new["id"], new)
        conv = group_conv(new["id"])
        for note in self._describe_change(old, new, actor):
            self._system(conv, note)
        self._emit("group", group=new)

    def _publish_group(self, g: dict, notify: set[str]):
        frame_id = P.new_id()
        frame = {"t": P.GROUP, "id": frame_id,
                 "group": {k: g[k] for k in ("id", "name", "admin", "members", "version")}}
        for m in notify - {self.me.mobile}:
            self._send_or_queue(m, frame_id, frame)

    def _check_members(self, members) -> list[str]:
        out = []
        for m in members:
            m = otp.normalize_mobile(m)
            if otp.mobile_problem(m):
                raise ValueError(f"{m}: {otp.mobile_problem(m)}")
            if m not in out:
                out.append(m)
        return out

    def _admin_group(self, gid: str) -> dict:
        g = self.group(gid)
        if not g:
            raise ValueError("unknown group")
        if g.get("admin") != self.me.mobile:
            raise ValueError("Only the group admin can change the group.")
        return g

    def create_group(self, name: str, members) -> dict:
        name = (name or "").strip()[:64]
        if not name:
            raise ValueError("Enter a group name.")
        ms = [self.me.mobile] + [m for m in self._check_members(members) if m != self.me.mobile]
        g = {"id": P.new_id(), "name": name, "admin": self.me.mobile, "members": ms, "version": 1}
        self._apply_group(g, self.me.mobile)
        self._publish_group(g, set(ms))
        return self.group(g["id"])

    def _change_group(self, gid: str, name: str | None = None, add=(), remove=()) -> dict:
        g = self._admin_group(gid)
        old_members = set(g["members"])
        new = dict(g)
        if name is not None:
            name = name.strip()[:64]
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
        P.require(g, id=str, name=str, admin=str, members=list, version=int)
        conn.send({"t": P.ACK, "id": m["id"]})
        if not _GID.fullmatch(g["id"]) or g["admin"] != conn.mobile:
            return                                  # only the admin may publish the group state
        members = [x for x in g["members"] if isinstance(x, str) and not otp.mobile_problem(x)]
        if g["admin"] not in members or len(members) > 256:
            return
        old = self.group(g["id"])
        if old and old.get("admin") and old["admin"] != conn.mobile:
            return
        if old and g["version"] <= old.get("version", 0):
            return                                  # stale or replayed state
        self._apply_group({"id": g["id"], "name": g["name"].strip()[:64] or "Group",
                           "admin": g["admin"], "members": list(dict.fromkeys(members)),
                           "version": g["version"]}, conn.mobile)

    # ------------------------------------------------------------------ files
    def send_file(self, conv: str, path) -> dict:
        path = Path(path)
        if not path.is_file():
            raise ValueError("file not found")
        targets, g = self._targets(conv)
        mid = P.new_id()
        offer = files.make_offer(path, mid)
        offer["ts"] = P.now_ms()
        if g:
            offer["group"] = g["id"]
            offer["gname"] = g["name"]
        self.store.put("xout:" + offer["fid"], {"path": str(path), "offer": offer, "recipients": targets,
                                                "msg_id": mid, "conv": conv})
        info = {k: offer[k] for k in ("fid", "name", "size", "sha256")}
        info["path"] = str(path)
        msg = {"id": mid, "conv": conv, "from": self.me.mobile, "ts": offer["ts"], "text": "",
               "dir": "out", "kind": "file", "file": info, "status": "queued", "delivered_to": []}
        self.store.add_message(msg)
        sent = False
        for peer in targets:
            sent = self._send_or_queue(peer, mid, offer) or sent
        if sent:
            msg = self._mark_sent(mid) or msg
        self._touch_conv(conv, msg, False)
        self._emit("message", msg=msg)
        return msg

    def _incoming_for(self, rec: dict) -> files.IncomingFile | None:
        fid = rec["offer"]["fid"]
        with self._lock:
            inc = self._incoming.get(fid)
            if inc is None:
                try:
                    inc = files.IncomingFile(rec["offer"], self.partial_dir, self.downloads)
                except (OSError, P.ProtocolError):
                    return None
                self._incoming[fid] = inc
            return inc

    def _on_file_offer(self, conn: Connection, offer: dict):
        files.check_offer(offer)
        peer = conn.mobile
        P.require(offer, ts=int)
        conv = peer
        gid = offer.get("group")
        if gid is not None:
            if not isinstance(gid, str) or not _GID.fullmatch(gid):
                raise P.ProtocolError("bad group id")
            g = self.group(gid)
            if g and (g.get("left") or peer not in g["members"]):
                conn.send({"t": P.ACK, "id": offer["id"]})
                return
            if g is None:
                name = offer.get("gname") if isinstance(offer.get("gname"), str) else "Group"
                g = {"id": gid, "name": name[:64], "admin": None, "members": [self.me.mobile, peer],
                     "version": 0}
                self.store.put("group:" + gid, g)
                self._emit("group", group=g)
            conv = group_conv(gid)
        key = "xin:" + offer["fid"]
        rec = self.store.get(key)
        if rec is None:
            rec = {"offer": {k: offer[k] for k in ("id", "fid", "name", "size", "sha256", "chunk")},
                   "peer": peer, "conv": conv, "msg_id": offer["id"], "done": False}
            self.store.put(key, rec)
            msg = {"id": offer["id"], "conv": conv, "from": peer,
                   "ts": min(offer["ts"], P.now_ms() + 60_000), "text": "", "dir": "in", "kind": "file",
                   "file": {"fid": offer["fid"], "name": files.safe_name(offer["name"]),
                            "size": offer["size"], "sha256": offer["sha256"], "path": "", "done": 0},
                   "status": "downloading"}
            if self.store.add_message(msg):
                self._touch_conv(conv, msg, True, self.active_conv == conv)
                self._emit("message", msg=msg)
        elif rec.get("peer") != peer:
            return
        conn.send({"t": P.ACK, "id": offer["id"]})
        if rec.get("done"):
            conn.send({"t": P.ACK, "id": offer["id"], "file_done": True})
            return
        inc = self._incoming_for(rec)
        if inc is not None:
            if inc.complete:
                self._finish_incoming(conn, rec, inc)
            else:
                self._request(conn, inc)

    def _on_file_req(self, conn: Connection, req: dict):
        P.require(req, fid=str, idx=int, n=int)
        rec = self.store.get("xout:" + req["fid"])
        if not rec or conn.mobile not in rec["recipients"]:
            conn.send({"t": P.FILE_CANCEL, "fid": req["fid"], "why": "unknown file"})
            return
        try:
            out = files.OutgoingFile(rec["path"], rec["offer"])
            if Path(rec["path"]).stat().st_size != rec["offer"]["size"]:
                raise OSError("file changed since it was sent")
            for frame in out.chunk_frames(req["idx"], req["n"]):
                conn.send(frame)
        except (OSError, IndexError) as e:
            conn.send({"t": P.FILE_CANCEL, "fid": req["fid"], "why": str(e)[:200]})
            return
        done = min(rec["offer"]["size"], (req["idx"] + req["n"]) * rec["offer"]["chunk"])
        self._progress(rec["offer"]["fid"], rec["msg_id"], rec["conv"], done, rec["offer"]["size"],
                       "out", force=done >= rec["offer"]["size"])

    def _request(self, conn: Connection, inc: files.IncomingFile):
        req = inc.request()
        self._req[inc.fid] = (req["idx"], req["idx"] + req["n"])
        conn.send(req)

    def _progress(self, fid, msg_id, conv, done, size, direction, force=False):
        now = time.monotonic()
        if not force and now - self._progress_at.get(fid, 0) < 0.15:
            return
        self._progress_at[fid] = now
        self._emit("transfer", fid=fid, msg_id=msg_id, conv=conv, done=done, size=size, dir=direction)

    def _on_file_chunk(self, conn: Connection, ch: dict):
        P.require(ch, fid=str, idx=int)
        rec = self.store.get("xin:" + ch["fid"])
        if not rec or rec.get("peer") != conn.mobile or rec.get("done"):
            return
        inc = self._incoming_for(rec)
        if inc is None:
            return
        try:
            ok = inc.accept_chunk(ch)
        except OSError as e:
            self._emit("status", text=f"Cannot write download: {e}")
            return
        if not ok:
            if ch["idx"] == inc.next_index() or self._req.get(inc.fid, (-1, 0))[0] != inc.next_index():
                self._request(conn, inc)          # corrupt or out of order: ask again, once
            return
        self._progress(inc.fid, rec["msg_id"], rec["conv"], inc.received, inc.size, "in",
                       force=inc.complete)
        if inc.complete:
            self._finish_incoming(conn, rec, inc)
        elif inc.next_index() >= self._req.get(inc.fid, (0, 0))[1]:
            self._request(conn, inc)              # window done: next window

    def _finish_incoming(self, conn: Connection, rec: dict, inc: files.IncomingFile):
        try:
            dest = inc.finish()
        except files.IntegrityError as e:
            self._emit("status", text=str(e))
            with self._lock:
                self._incoming.pop(inc.fid, None)
            rec["retries"] = rec.get("retries", 0) + 1
            if rec["retries"] > 2:
                rec["done"] = rec["failed"] = True
                self.store.put("xin:" + inc.fid, rec)
                self._emit("message", msg=self.store.update_message(rec["msg_id"], status="failed"))
                return
            self.store.put("xin:" + inc.fid, rec)
            inc2 = self._incoming_for(rec)       # start over from zero
            if inc2 is not None:
                self._request(conn, inc2)
            return
        with self._lock:
            self._incoming.pop(inc.fid, None)
        rec["done"] = True
        rec["path"] = str(dest)
        self.store.put("xin:" + inc.fid, rec)
        m = self.store.get_message(rec["msg_id"])
        if m:
            f = dict(m.get("file") or {})
            f["path"] = str(dest)
            f["done"] = inc.size
            self._emit("message", msg=self.store.update_message(rec["msg_id"], file=f, status="received"))
        conn.send({"t": P.ACK, "id": rec["msg_id"], "file_done": True})
