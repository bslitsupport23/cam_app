"""Long-term identity: an Ed25519 signing key bound to the user's mobile number.

The public key is the user's identity on the LAN. Its fingerprint is shown in
the UI so two people can compare it in person (or by phone) once; after that
the key is pinned (trust on first use) and a changed key is flagged loudly.
"""
from __future__ import annotations

import hashlib

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

_RAW = dict(encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw)


class Identity:
    def __init__(self, mobile: str, private: Ed25519PrivateKey):
        self.mobile = mobile
        self._sk = private
        self.public = private.public_key().public_bytes(**_RAW)

    @classmethod
    def generate(cls, mobile: str) -> "Identity":
        return cls(mobile, Ed25519PrivateKey.generate())

    @classmethod
    def from_bytes(cls, mobile: str, seed: bytes) -> "Identity":
        return cls(mobile, Ed25519PrivateKey.from_private_bytes(seed))

    def private_bytes(self) -> bytes:
        return self._sk.private_bytes(encoding=serialization.Encoding.Raw,
                                      format=serialization.PrivateFormat.Raw,
                                      encryption_algorithm=serialization.NoEncryption())

    def sign(self, data: bytes) -> bytes:
        return self._sk.sign(data)

    @property
    def fingerprint(self) -> str:
        return fingerprint(self.public)


def verify(public: bytes, signature: bytes, data: bytes) -> bool:
    try:
        Ed25519PublicKey.from_public_bytes(public).verify(signature, data)
        return True
    except (InvalidSignature, ValueError):
        return False


def fingerprint(public: bytes) -> str:
    """60-digit number in 12 groups of 5, easy to read out over the phone."""
    h = hashlib.sha256(b"LanChat-fp-v1" + public).digest()
    digits = str(int.from_bytes(h, "big") % 10 ** 60).zfill(60)
    return " ".join(digits[i:i + 5] for i in range(0, 60, 5))


def short_fingerprint(public: bytes) -> str:
    return " ".join(fingerprint(public).split()[:3])
