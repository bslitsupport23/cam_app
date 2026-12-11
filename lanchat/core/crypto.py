"""End-to-end encrypted, mutually authenticated channel (SIGMA-style).

    I -> R   hello_i  {mobile, name, id (Ed25519 pub), eph (X25519 pub), nonce, caps}
    R -> I   hello_r  {same fields}
    R -> I   proof_r  {sig = Sign_R("resp" || TH)}
    I -> R   proof_i  {sig = Sign_I("init" || TH)}

    TH  = SHA-256(PROTO || len||hello_i || len||hello_r)   (exact bytes on the wire)
    key = HKDF-SHA256(X25519(eph_i, eph_r), salt=TH, info=PROTO "keys") -> k_i2r || k_r2i

Ephemeral keys give forward secrecy; the signatures over the transcript bind
both identities (and their mobile numbers) to this exact key exchange, so a
man in the middle would need a user's private key. Each direction then uses
ChaCha20-Poly1305 with an implicit 64-bit counter nonce: any modified,
replayed, dropped or reordered frame fails authentication and closes the
connection.
"""
from __future__ import annotations

import hashlib
import secrets
import socket
import struct
import time

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM, ChaCha20Poly1305
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from . import identity as ident
from . import otp
from . import protocol as P

_RAW = dict(encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw)
_AAD = P.PROTO + b"/data"


class HandshakeError(Exception):
    pass


def hkdf(secret: bytes, info: bytes, length: int = 32, salt: bytes | None = None) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=length, salt=salt, info=info).derive(secret)


def _transcript(hello_i: bytes, hello_r: bytes) -> bytes:
    h = hashlib.sha256(P.PROTO)
    for part in (hello_i, hello_r):
        h.update(struct.pack(">I", len(part)))
        h.update(part)
    return h.digest()


class CipherState:
    """One direction of the channel: key + strictly increasing counter."""

    def __init__(self, key: bytes):
        self._aead = ChaCha20Poly1305(key)
        self.counter = 0

    def _nonce(self) -> bytes:
        return b"\x00\x00\x00\x00" + struct.pack(">Q", self.counter)

    def encrypt(self, plaintext: bytes) -> bytes:
        if self.counter >= 2 ** 63:
            raise HandshakeError("key exhausted")
        ct = self._aead.encrypt(self._nonce(), plaintext, _AAD)
        self.counter += 1
        return ct

    def decrypt(self, ciphertext: bytes) -> bytes:
        try:
            pt = self._aead.decrypt(self._nonce(), ciphertext, _AAD)
        except InvalidTag:
            raise P.ProtocolError("frame failed authentication") from None
        self.counter += 1
        return pt


class Session:
    """Result of a completed handshake."""

    def __init__(self, send_key: bytes, recv_key: bytes, peer: dict, transcript: bytes,
                 exporter: bytes):
        self.tx = CipherState(send_key)
        self.rx = CipherState(recv_key)
        self.peer = peer                 # {"mobile", "name", "pub", "caps"}
        self.transcript = transcript     # public (hash of the plaintext hellos): an id, not a key
        self._exporter = exporter        # secret: from the X25519 shared secret

    def seal(self, msg: dict) -> bytes:
        return self.tx.encrypt(P.encode(msg))

    def open(self, data: bytes) -> dict:
        return P.decode(self.rx.decrypt(data))

    def export_key(self, label: bytes, length: int = 32) -> bytes:
        """Derive an independent SECRET key bound to this session (for future media streams).

        Based on the DH shared secret, so a passive observer of the handshake cannot compute it.
        """
        return hkdf(self._exporter, b"lanchat/export/" + label, length, salt=self.transcript)


def _hello(me: ident.Identity, name: str, eph_pub: bytes) -> bytes:
    return P.encode({"t": P.HELLO, "v": P.VERSION, "mobile": me.mobile, "name": P.clean_name(name),
                     "id": P.b64e(me.public), "eph": P.b64e(eph_pub),
                     "nonce": P.b64e(secrets.token_bytes(16)), "caps": P.CAPS})


def _parse_hello(raw: bytes) -> dict:
    try:
        h = P.decode(raw)
        if h.get("t") != P.HELLO:
            raise HandshakeError("expected hello")
        P.require(h, mobile=str, name=str, id=str, eph=str, v=int)
        if not otp.is_wire_mobile(h["mobile"]):
            raise HandshakeError("peer mobile number is not allowed")
        pub, eph = P.b64d(h["id"]), P.b64d(h["eph"])
    except P.ProtocolError as e:
        raise HandshakeError(str(e)) from None
    if len(pub) != 32 or len(eph) != 32:
        raise HandshakeError("bad key length")
    return {"mobile": h["mobile"], "name": P.clean_name(h["name"]) or h["mobile"], "pub": pub, "eph": eph,
            "caps": h.get("caps") if isinstance(h.get("caps"), list) else []}


def _proof(me: ident.Identity, label: bytes, th: bytes) -> bytes:
    return P.encode({"t": P.PROOF, "sig": P.b64e(me.sign(label + th))})


def _check_proof(raw: bytes, pub: bytes, label: bytes, th: bytes) -> None:
    try:
        m = P.decode(raw)
        if m.get("t") != P.PROOF:
            raise HandshakeError("expected proof")
        sig = P.b64d(m.get("sig"))
    except P.ProtocolError as e:
        raise HandshakeError(str(e)) from None
    if not ident.verify(pub, sig, label + th):
        raise HandshakeError("peer failed to prove its identity key")


def _keys(eph_sk: X25519PrivateKey, peer_eph: bytes, th: bytes) -> tuple[bytes, bytes, bytes]:
    try:
        shared = eph_sk.exchange(X25519PublicKey.from_public_bytes(peer_eph))
    except ValueError as e:
        raise HandshakeError(f"bad ephemeral key: {e}") from None
    if shared == b"\x00" * 32:
        raise HandshakeError("degenerate key exchange")
    okm = hkdf(shared, P.PROTO + b" keys", 96, salt=th)
    return okm[:32], okm[32:64], okm[64:]          # i->r, r->i, exporter


def client_handshake(sock: socket.socket, me: ident.Identity, name: str,
                     expect_mobile: str | None = None, timeout: float = 10.0) -> Session:
    deadline = time.monotonic() + timeout          # for the whole handshake, not per recv
    eph = X25519PrivateKey.generate()
    hi = _hello(me, name, eph.public_key().public_bytes(**_RAW))
    sock.sendall(P.pack_frame(hi))
    hr = P.read_frame(sock, P.MAX_HANDSHAKE_FRAME, deadline)
    peer = _parse_hello(hr)
    if expect_mobile and peer["mobile"] != expect_mobile:
        raise HandshakeError("connected to a different user than expected")
    if peer["pub"] == me.public or peer["mobile"] == me.mobile:
        raise HandshakeError("peer claims to be me")
    th = _transcript(hi, hr)
    _check_proof(P.read_frame(sock, P.MAX_HANDSHAKE_FRAME, deadline), peer["pub"], b"resp", th)
    sock.sendall(P.pack_frame(_proof(me, b"init", th)))
    k_i2r, k_r2i, exp = _keys(eph, peer["eph"], th)
    return Session(k_i2r, k_r2i, peer, th, exp)


def server_handshake(sock: socket.socket, me: ident.Identity, name: str, timeout: float = 10.0) -> Session:
    deadline = time.monotonic() + timeout
    hi = P.read_frame(sock, P.MAX_HANDSHAKE_FRAME, deadline)
    peer = _parse_hello(hi)
    if peer["pub"] == me.public or peer["mobile"] == me.mobile:
        raise HandshakeError("peer claims to be me")
    eph = X25519PrivateKey.generate()
    hr = _hello(me, name, eph.public_key().public_bytes(**_RAW))
    th = _transcript(hi, hr)
    sock.sendall(P.pack_frame(hr) + P.pack_frame(_proof(me, b"resp", th)))
    _check_proof(P.read_frame(sock, P.MAX_HANDSHAKE_FRAME, deadline), peer["pub"], b"init", th)
    k_i2r, k_r2i, exp = _keys(eph, peer["eph"], th)
    return Session(k_r2i, k_i2r, peer, th, exp)


# ---- at-rest encryption ----------------------------------------------------

class Sealer:
    """AES-256-GCM for local records; `aad` binds a record to its slot."""

    def __init__(self, key: bytes):
        if len(key) != 32:
            raise ValueError("key must be 32 bytes")
        self._aead = AESGCM(key)

    def seal(self, data: bytes, aad: bytes = b"") -> bytes:
        nonce = secrets.token_bytes(12)
        return nonce + self._aead.encrypt(nonce, data, aad)

    def open(self, blob: bytes, aad: bytes = b"") -> bytes:
        try:
            return self._aead.decrypt(blob[:12], blob[12:], aad)
        except (InvalidTag, ValueError):
            raise P.ProtocolError("stored record failed authentication") from None
