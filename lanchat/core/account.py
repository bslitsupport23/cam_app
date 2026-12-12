"""Local profile: login (mobile + TOTP), identity key, data key, lockout.

Everything sits in one DPAPI-protected file (account.bin) in the profile
folder, so another Windows user (or a copied disk) cannot read the keys or
the TOTP secret. The login gate is offline: the 6-digit code comes from the
authenticator app linked once by QR code, exactly like MeetingRecorder.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from pathlib import Path

from . import keystore, otp
from .audit import NullLog
from .identity import Identity

MAX_FREE_TRIES = 5
LOCK_BASE = 30          # seconds, doubles after each further failure
LOCK_MAX = 15 * 60


def default_root(profile: str = "") -> Path:
    base = os.environ.get("LANCHAT_HOME")
    if base:
        root = Path(base)
    else:
        root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share") / "LanChat"
    return root / (profile or "default")


def default_downloads() -> Path:
    return Path.home() / "Downloads" / "LAN Chat"


def new_recovery_key() -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    raw = "".join(secrets.choice(alphabet) for _ in range(20))
    return "-".join(raw[i:i + 5] for i in range(0, 20, 5))


def _recovery_hash(key: str, salt: bytes) -> str:
    norm = key.replace("-", "").replace(" ", "").upper().encode()
    return hashlib.scrypt(norm, salt=salt, n=2 ** 14, r=8, p=1, dklen=32).hex()


class Profile:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.path = self.root / "account.bin"
        self._lock = threading.Lock()
        self._state: dict | None = None
        self.audit = NullLog()          # main.py sets the real security log
        if self.path.exists():
            self._state = json.loads(keystore.read_secret(self.path).decode("utf-8"))

    # ---- persistence
    def exists(self) -> bool:
        return self._state is not None

    def _save(self):
        keystore.write_secret(self.path, json.dumps(self._state).encode("utf-8"))

    # ---- setup
    def create(self, mobile: str, name: str, secret: str, step: int) -> str:
        """Create the profile. Returns the one-time recovery key to show the user."""
        problem = otp.mobile_problem(mobile)
        if problem:
            raise ValueError(problem)
        name = (name or "").strip()[:64]
        if not name:
            raise ValueError("Enter your name.")
        recovery = new_recovery_key()
        salt = secrets.token_bytes(16)
        ident = Identity.generate(otp.normalize_mobile(mobile))
        self._state = {
            "v": 1, "mobile": ident.mobile, "name": name,
            "otp_secret": secret, "last_step": step,
            "id_seed": ident.private_bytes().hex(), "data_key": secrets.token_bytes(32).hex(),
            "recovery_salt": salt.hex(), "recovery_hash": _recovery_hash(recovery, salt),
            "fails": 0, "locked_until": 0.0, "created": time.time(),
        }
        self.root.mkdir(parents=True, exist_ok=True)
        self._save()
        self.audit.who = ident.mobile
        self.audit.event("profile_created", mobile=ident.mobile)
        return recovery

    # ---- accessors
    @property
    def mobile(self) -> str:
        return self._state["mobile"]

    @property
    def name(self) -> str:
        return self._state["name"]

    def set_name(self, name: str):
        name = (name or "").strip()[:64]
        if name:
            self._state["name"] = name
            self._save()

    def identity(self) -> Identity:
        return Identity.from_bytes(self.mobile, bytes.fromhex(self._state["id_seed"]))

    def data_key(self) -> bytes:
        return bytes.fromhex(self._state["data_key"])

    # ---- login
    def lockout_remaining(self) -> float:
        return max(0.0, float(self._state.get("locked_until", 0)) - time.time())

    def _fail(self):
        self._state["fails"] = self._state.get("fails", 0) + 1
        extra = self._state["fails"] - MAX_FREE_TRIES
        if extra >= 0:
            self._state["locked_until"] = time.time() + min(LOCK_MAX, LOCK_BASE * 2 ** extra)
        self._save()

    def verify_login(self, mobile: str, code: str, now: float | None = None) -> tuple[bool, str]:
        with self._lock:
            if self.lockout_remaining() > 0:
                self.audit.event("login_refused_locked", throttle_key="login",
                                 seconds_left=int(self.lockout_remaining()) + 1)
                return False, f"Too many wrong attempts. Try again in {int(self.lockout_remaining()) + 1} s."
            problem = otp.mobile_problem(mobile)
            if problem:
                return False, problem
            number_ok = hmac.compare_digest(otp.normalize_mobile(mobile), self.mobile)
            step = otp.match_step(self._state["otp_secret"], code, now)
            if number_ok and step is not None and step > int(self._state.get("last_step", -1)):
                self._state["last_step"] = step          # each code works only once
                self._state["fails"] = 0
                self._state["locked_until"] = 0.0
                self._save()
                self.audit.event("login_ok")
                return True, ""
            self._fail()
            reused = number_ok and step is not None
            self.audit.event("login_failed", reason="otp_reused" if reused else "wrong_otp",
                             fails=self._state.get("fails", 0),
                             locked_for=int(self.lockout_remaining()))
            if reused:
                return False, "This OTP was already used. Wait for the next code."
            return False, "Wrong mobile number or OTP."

    def check_recovery(self, key: str) -> bool:
        with self._lock:
            if self.lockout_remaining() > 0:
                return False
            ok = hmac.compare_digest(
                _recovery_hash(key, bytes.fromhex(self._state["recovery_salt"])),
                self._state["recovery_hash"])
            if not ok:
                self._fail()
            self.audit.event("recovery_key_ok" if ok else "recovery_key_failed",
                             fails=self._state.get("fails", 0))
            return ok

    def relink(self, secret: str, step: int):
        """New authenticator (lost phone), after check_recovery() succeeded."""
        self._state["otp_secret"] = secret
        self._state["last_step"] = step
        self._state["fails"] = 0
        self._state["locked_until"] = 0.0
        self._save()
        self.audit.event("authenticator_relinked")
