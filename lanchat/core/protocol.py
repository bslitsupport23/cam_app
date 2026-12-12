"""Wire format.

TCP stream = sequence of frames:  length (4 bytes, big-endian) || payload.
The first three frames of a connection are the plaintext handshake (see
crypto.py); every later payload is a ChaCha20-Poly1305 ciphertext of one
JSON message.

A message is a JSON object with a type field "t". Binary values are base64.
Unknown types are passed to handlers unchanged and otherwise ignored, so new
features (Phase 2 meetings: "call.*") can be added without breaking old peers.

UDP discovery packet: JSON, signed with the sender's identity key.
"""
from __future__ import annotations

import base64
import json
import re
import socket
import struct
import time
import unicodedata
import uuid

PROTO = b"lanchat/1"
VERSION = 1
MAX_FRAME = 2 * 1024 * 1024          # file chunks are 256 KiB, so this is plenty
MAX_HANDSHAKE_FRAME = 4096           # hello / proof before the peer is authenticated
MAX_NAME = 64
CAPS = ["chat", "group", "file", "call"]

# message types
HELLO = "hello"
PROOF = "proof"
MSG = "msg"                # chat text (one-to-one or group)
ACK = "ack"                # delivery receipt for msg / group / file offer
GROUP = "group"            # full group state from its admin
FILE_OFFER = "file.offer"
FILE_REQ = "file.req"      # receiver asks for a window of chunks starting at `idx`
FILE_CHUNK = "file.chunk"
FILE_CANCEL = "file.cancel"
PING = "ping"
PONG = "pong"
PROFILE = "profile"      # after the handshake, encrypted: {login} (Windows login id)
# reserved for Phase 2 (see docs/PHASE2_MEETINGS.md)
CALL_PREFIX = "call."
CALL_INVITE = "call.invite"   # meeting host -> members: {mid, gid?, title}
CALL_JOIN = "call.join"       # participant -> host
CALL_LEAVE = "call.leave"     # participant -> host
CALL_STATE = "call.state"     # participant -> host: {mic, cam, screen}
CALL_ROSTER = "call.roster"   # host -> participants: who is in, who is muted / sharing
CALL_MEDIA = "call.media"     # audio / camera / screen frame, relayed by the host
CALL_END = "call.end"         # host -> participants

KNOWN = {HELLO, PROOF, MSG, ACK, GROUP, FILE_OFFER, FILE_REQ, FILE_CHUNK, FILE_CANCEL, PING, PONG, PROFILE}


class ProtocolError(Exception):
    pass


def b64e(b: bytes) -> str:
    return base64.b64encode(b).decode("ascii")


def b64d(s) -> bytes:
    if not isinstance(s, str):
        raise ProtocolError("expected base64 string")
    try:
        return base64.b64decode(s.encode("ascii"), validate=True)
    except (ValueError, UnicodeEncodeError) as e:
        raise ProtocolError(f"bad base64: {e}") from None


def new_id() -> str:
    return uuid.uuid4().hex


def now_ms() -> int:
    return int(time.time() * 1000)


def encode(msg: dict) -> bytes:
    if not isinstance(msg, dict) or not isinstance(msg.get("t"), str):
        raise ProtocolError("message must be a dict with a string 't'")
    return json.dumps(msg, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def decode(data: bytes) -> dict:
    try:
        msg = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as e:
        raise ProtocolError(f"bad message: {e}") from None
    if not isinstance(msg, dict) or not isinstance(msg.get("t"), str):
        raise ProtocolError("message must be an object with a string 't'")
    return msg


def require(msg: dict, **fields) -> None:
    """Check that `msg` has each field with the given type(s)."""
    for name, typ in fields.items():
        if not isinstance(msg.get(name), typ) or isinstance(msg.get(name), bool) and typ is int:
            raise ProtocolError(f"{msg.get('t')}: field {name!r} missing or wrong type")


# ---- framing ---------------------------------------------------------------

def pack_frame(payload: bytes) -> bytes:
    if len(payload) > MAX_FRAME:
        raise ProtocolError("frame too large")
    return struct.pack(">I", len(payload)) + payload


_LOGIN = re.compile(r"[A-Za-z0-9._$-]{1,20}\\[A-Za-z0-9._$@-]{1,64}|[A-Za-z0-9._$@-]{1,64}")


def clean_login(login) -> str:
    """Windows login id shown next to a contact ("CORP\\asha.s"). ASCII only, so no
    look-alike letters; anything else is dropped (shown as no login id)."""
    if not isinstance(login, str) or not _LOGIN.fullmatch(login):
        return ""
    return login


def clean_name(name, limit: int = MAX_NAME) -> str:
    """Display names from the network: no control, format (bidi), line or private-use chars.

    Stops fake "verified" lines, right-to-left tricks and multi-line spoofing in the UI.
    """
    if not isinstance(name, str):
        return ""
    out = "".join(ch for ch in name if unicodedata.category(ch) not in ("Cc", "Cf", "Cs", "Co", "Zl", "Zp"))
    out = out.replace("<", "‹").replace(">", "›")   # never HTML, in any Qt widget
    return " ".join(out.split())[:limit]


def _recv_exact(sock: socket.socket, n: int, deadline: float | None) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        if deadline is not None:
            left = deadline - time.monotonic()
            if left <= 0:
                raise socket.timeout("handshake took too long")
            sock.settimeout(left)
        part = sock.recv(min(n - len(buf), 1 << 20))
        if not part:
            raise ConnectionError("connection closed")
        buf += part
    return bytes(buf)


def read_frame(sock: socket.socket, max_size: int = MAX_FRAME, deadline: float | None = None) -> bytes:
    """Read one frame. `deadline` (time.monotonic) bounds the WHOLE read, not each recv,
    so a peer trickling one byte at a time cannot hold the connection open."""
    (n,) = struct.unpack(">I", _recv_exact(sock, 4, deadline))
    if n > max_size:
        raise ProtocolError("frame too large")
    return _recv_exact(sock, n, deadline)


class FrameBuffer:
    """Incremental frame parser (for tests and non-blocking readers)."""

    def __init__(self, max_size: int = MAX_FRAME):
        self._buf = bytearray()
        self._max = max_size

    def feed(self, data: bytes) -> list[bytes]:
        self._buf += data
        out = []
        while len(self._buf) >= 4:
            (n,) = struct.unpack(">I", self._buf[:4])
            if n > self._max:
                raise ProtocolError("frame too large")
            if len(self._buf) < 4 + n:
                break
            out.append(bytes(self._buf[4:4 + n]))
            del self._buf[:4 + n]
        return out


# ---- discovery -------------------------------------------------------------

DISCOVERY_PORT = 47801
DEFAULT_TCP_PORT = 47800
MIN_PEER_PORT = 1024
# well-known services above 1024 that a fake announce could aim every client at
BLOCKED_PEER_PORTS = {1433, 1521, 2049, 3306, 3389, 5432, 5900, 5985, 5986, 6379, 8080, 8443,
                      9100, 9101, 9102, 27017}


def allowed_peer_port(port) -> bool:
    return type(port) is int and MIN_PEER_PORT <= port <= 65535 and port not in BLOCKED_PEER_PORTS
MULTICAST_GROUP = "239.255.80.80"      # administratively scoped: never routed off-site
ANNOUNCE_EVERY = 5.0
PEER_TIMEOUT = 20.0
MAX_ANNOUNCE = 2048


def _lp(*parts: bytes) -> bytes:
    return b"".join(struct.pack(">H", len(p)) + p for p in parts)


def announce_body(mobile: str, name: str, port: int, public: bytes, ts: int) -> bytes:
    """Length-prefixed, with its own context string (cannot collide with handshake proofs)."""
    return b"lanchat/1 announce-sig\x00" + _lp(mobile.encode("ascii"), name.encode("utf-8"),
                                                struct.pack(">H", port), public, struct.pack(">Q", ts))


def make_announce(identity, name: str, port: int) -> bytes:
    ts = now_ms()
    name = clean_name(name)
    sig = identity.sign(announce_body(identity.mobile, name, port, identity.public, ts))
    return json.dumps({"app": "lanchat", "v": VERSION, "mobile": identity.mobile, "name": name,
                       "port": port, "pub": b64e(identity.public), "ts": ts, "sig": b64e(sig),
                       "caps": CAPS}, separators=(",", ":")).encode("utf-8")


def parse_announce(data: bytes, max_age_ms: int = 120_000) -> dict | None:
    """Return the verified announce, or None if malformed, stale or badly signed.

    Never raises: this runs on every datagram anybody on the LAN sends.
    """
    from . import identity as ident, otp
    if not data or len(data) > MAX_ANNOUNCE or data[:1] != b"{":
        return None
    try:
        a = json.loads(data.decode("utf-8"))
        if not isinstance(a, dict) or a.get("app") != "lanchat":
            return None
        mobile, name, port, ts = a["mobile"], a["name"], a["port"], a["ts"]
        if not (otp.is_wire_mobile(mobile) and isinstance(name, str) and type(port) is int
                and type(ts) is int):
            return None
        if not allowed_peer_port(port) or name != clean_name(name) or not name:
            return None
        if abs(now_ms() - ts) > max_age_ms:
            return None
        pub, sig = b64d(a["pub"]), b64d(a["sig"])
        if len(pub) != 32 or not ident.verify(pub, sig, announce_body(mobile, name, port, pub, ts)):
            return None
        return {"mobile": mobile, "name": name, "port": port, "pub": pub, "ts": ts,
                "caps": a.get("caps") if isinstance(a.get("caps"), list) else []}
    except Exception:          # noqa: BLE001 - hostile input must never kill the listener
        return None
