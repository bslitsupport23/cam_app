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
import socket
import struct
import time
import uuid

PROTO = b"lanchat/1"
VERSION = 1
MAX_FRAME = 2 * 1024 * 1024          # file chunks are 256 KiB, so this is plenty
CAPS = ["chat", "group", "file"]     # Phase 2 adds "call"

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
# reserved for Phase 2 (see docs/PHASE2_MEETINGS.md)
CALL_PREFIX = "call."

KNOWN = {HELLO, PROOF, MSG, ACK, GROUP, FILE_OFFER, FILE_REQ, FILE_CHUNK, FILE_CANCEL, PING, PONG}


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
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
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


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        part = sock.recv(n - len(buf))
        if not part:
            raise ConnectionError("connection closed")
        buf += part
    return bytes(buf)


def read_frame(sock: socket.socket) -> bytes:
    (n,) = struct.unpack(">I", _recv_exact(sock, 4))
    if n > MAX_FRAME:
        raise ProtocolError("frame too large")
    return _recv_exact(sock, n)


class FrameBuffer:
    """Incremental frame parser (for tests and non-blocking readers)."""

    def __init__(self):
        self._buf = bytearray()

    def feed(self, data: bytes) -> list[bytes]:
        self._buf += data
        out = []
        while len(self._buf) >= 4:
            (n,) = struct.unpack(">I", self._buf[:4])
            if n > MAX_FRAME:
                raise ProtocolError("frame too large")
            if len(self._buf) < 4 + n:
                break
            out.append(bytes(self._buf[4:4 + n]))
            del self._buf[:4 + n]
        return out


# ---- discovery -------------------------------------------------------------

DISCOVERY_PORT = 47801
DEFAULT_TCP_PORT = 47800
MULTICAST_GROUP = "239.255.80.80"      # administratively scoped: never routed off-site
ANNOUNCE_EVERY = 5.0
PEER_TIMEOUT = 20.0


def announce_body(mobile: str, name: str, port: int, public: bytes, ts: int) -> bytes:
    return b"|".join([PROTO, b"announce", mobile.encode(), name.encode("utf-8"),
                      str(port).encode(), public, str(ts).encode()])


def make_announce(identity, name: str, port: int) -> bytes:
    ts = now_ms()
    sig = identity.sign(announce_body(identity.mobile, name, port, identity.public, ts))
    return json.dumps({"app": "lanchat", "v": VERSION, "mobile": identity.mobile, "name": name,
                       "port": port, "pub": b64e(identity.public), "ts": ts, "sig": b64e(sig),
                       "caps": CAPS}, separators=(",", ":")).encode("utf-8")


def parse_announce(data: bytes, max_age_ms: int = 120_000) -> dict | None:
    """Return the verified announce, or None if malformed, stale or badly signed."""
    from . import identity as ident, otp
    if len(data) > 4096:
        return None
    try:
        a = json.loads(data.decode("utf-8"))
        if not isinstance(a, dict) or a.get("app") != "lanchat":
            return None
        mobile, name, port, ts = a["mobile"], a["name"], a["port"], a["ts"]
        if not (isinstance(mobile, str) and isinstance(name, str) and isinstance(port, int)
                and isinstance(ts, int)):
            return None
        if otp.mobile_problem(mobile) or not (1 <= port <= 65535) or len(name) > 64:
            return None
        if abs(now_ms() - ts) > max_age_ms:
            return None
        pub, sig = b64d(a["pub"]), b64d(a["sig"])
        if len(pub) != 32 or not ident.verify(pub, sig, announce_body(mobile, name, port, pub, ts)):
            return None
        return {"mobile": mobile, "name": name, "port": port, "pub": pub, "ts": ts,
                "caps": a.get("caps") if isinstance(a.get("caps"), list) else []}
    except (KeyError, ValueError, ProtocolError, UnicodeDecodeError):
        return None
