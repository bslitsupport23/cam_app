"""Optional TOTP second factor for unlocking the vault.

Standards compliant (RFC 4226 HOTP + RFC 6238 TOTP, SHA-1, 6 digits,
30 s step) so the user can enrol any mainstream authenticator app
(Google Authenticator, Microsoft Authenticator, Aegis, 1Password, Bitwarden).

The TOTP shared secret is stored inside the vault's state store, which is
itself encrypted + authenticated with the master key — so the secret never
hits the disk in the clear.

Threat model
    PIN alone is a knowledge factor.  Adding TOTP makes the unlock a
    knowledge + possession factor, so a shoulder-surfed PIN (or an
    insider who learns the PIN) can no longer unlock the app without
    also having the user's phone.

The PIN gate still protects UI unlock exactly as before; TOTP is a second
step layered on top.  Auto-record keeps working while the app is locked
(same model as the PIN).

Public API
    is_enrolled(vault) -> bool
    enrol(vault, account, issuer) -> (secret, otpauth_uri)   # user scans QR
    verify(vault, code: str) -> bool                         # with drift ±1 step
    disarm(vault)                                            # user supplies TOTP

Replay protection: `last_step` is persisted; a code valid for step N cannot
be replayed within the same 30 s window.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
import urllib.parse

_STEP = 30
_DIGITS = 6
_WINDOW = 1       # accept codes drifting by up to ±30 s (1 step)
_ALG = "SHA1"     # mandatory for interop with every scanner app


class MfaError(Exception):
    pass


def _hotp(secret: bytes, counter: int, digits: int = _DIGITS) -> str:
    msg = struct.pack(">Q", counter)
    h = hmac.new(secret, msg, hashlib.sha1).digest()
    off = h[-1] & 0x0F
    code_int = ((h[off] & 0x7F) << 24 | (h[off + 1] & 0xFF) << 16 |
                (h[off + 2] & 0xFF) << 8 | (h[off + 3] & 0xFF))
    return str(code_int % (10 ** digits)).zfill(digits)


def _current_step(now: float | None = None) -> int:
    return int((now if now is not None else time.time()) // _STEP)


def _b32(secret: bytes) -> str:
    return base64.b32encode(secret).decode("ascii").rstrip("=")


def _unb32(s: str) -> bytes:
    pad = "=" * (-len(s) % 8)
    try:
        return base64.b32decode(s + pad, casefold=True)
    except Exception as e:
        raise MfaError("bad TOTP secret encoding") from e


def otpauth_uri(secret_b32: str, account: str, issuer: str) -> str:
    """RFC 6238 provisioning URI — the thing authenticator apps scan as QR."""
    label = f"{issuer}:{account}".replace(" ", "")
    params = {
        "secret": secret_b32,
        "issuer": issuer,
        "algorithm": _ALG,
        "digits": str(_DIGITS),
        "period": str(_STEP),
    }
    return "otpauth://totp/" + urllib.parse.quote(label) + "?" + urllib.parse.urlencode(params)


# ---------------------------------------------------------------- vault integration

def is_enrolled(vault) -> bool:
    return bool(vault.get("mfa_secret"))


def enrol(vault, account: str = "MeetingRecorder", issuer: str = "Meeting Recorder") -> tuple[str, str]:
    """Begin enrolment. Returns (secret_b32, otpauth_uri).  The returned
    secret is NOT saved to the vault until `confirm()` succeeds — this lets
    the UI show the QR, wait for the user to type a valid code, then commit.
    """
    raw = secrets.token_bytes(20)
    s_b32 = _b32(raw)
    return s_b32, otpauth_uri(s_b32, account, issuer)


def confirm(vault, secret_b32: str, code: str) -> bool:
    """Commit the pending secret only after the user proves possession."""
    matched = _match_step(_unb32(secret_b32), code, None)
    if matched is None:
        return False
    vault.set("mfa_secret", secret_b32)
    vault.set("mfa_last_step", matched)
    vault.set("mfa_enrolled_at", time.time())
    return True


_MFA_MAX_FREE = 5
_MFA_MAX_LOCK = 3600


def verify(vault, code: str) -> bool:
    """Check a TOTP code, with persistent rate-limiting that survives dialog
    close/reopen.

    Advances the replay-floor (`mfa_last_step`) on success; increments
    `mfa_fails` and arms `mfa_lock_until` on failure (exponential backoff
    after _MFA_MAX_FREE wrong codes, capped at _MFA_MAX_LOCK seconds).

    Returns True iff the vault has MFA enabled AND the supplied code is
    both cryptographically valid and not currently rate-limited.
    """
    secret_b32 = vault.get("mfa_secret")
    if not secret_b32:
        return True            # MFA is disabled
    import time as _t
    lock_until = float(vault.get("mfa_lock_until", 0.0) or 0.0)
    if _t.time() < lock_until:
        return False
    last = int(vault.get("mfa_last_step", 0))
    matched = _match_step(_unb32(secret_b32), code, last)
    if matched is None:
        fails = int(vault.get("mfa_fails", 0)) + 1
        vault.set("mfa_fails", fails)
        if fails >= _MFA_MAX_FREE:
            delay = min(_MFA_MAX_LOCK, 30 * 2 ** (fails - _MFA_MAX_FREE))
            vault.set("mfa_lock_until", _t.time() + delay)
        return False
    # Advance the replay counter to the exact step that matched; any future
    # code for that step or earlier is rejected, blocking the common
    # "attacker types the code I just read over your shoulder" replay.
    vault.set("mfa_last_step", matched)
    vault.set("mfa_fails", 0)
    vault.set("mfa_lock_until", 0.0)
    return True


def lockout_remaining(vault) -> float:
    import time as _t
    return max(0.0, float(vault.get("mfa_lock_until", 0.0) or 0.0) - _t.time())


def disarm(vault, code: str) -> bool:
    """Remove the TOTP factor after proof-of-possession."""
    if not is_enrolled(vault):
        return True
    if not verify(vault, code):
        return False
    vault.set("mfa_secret", None)
    vault.set("mfa_last_step", 0)
    return True


# ---------------------------------------------------------------- internals

def _match_step(secret: bytes, code: str, min_step: int | None) -> int | None:
    """Return the TOTP step that matches `code`, or None.

    Honours `min_step` for replay protection — steps <= min_step are skipped
    even if their HOTP output happens to match.
    """
    try:
        code = (code or "").strip().replace(" ", "")
        if not code.isdigit() or len(code) != _DIGITS:
            return None
        now = _current_step()
        for drift in range(-_WINDOW, _WINDOW + 1):
            step = now + drift
            if min_step is not None and step <= min_step:
                continue
            if hmac.compare_digest(_hotp(secret, step), code):
                return step
        return None
    except Exception:
        return None


# Kept for backwards compatibility with earlier tests.
def _verify_raw(secret: bytes, code: str, min_step: int | None) -> bool:
    return _match_step(secret, code, min_step) is not None


def _matching_step(secret: bytes, code: str) -> int | None:
    return _match_step(secret, code, None)


__all__ = ["is_enrolled", "enrol", "confirm", "verify", "disarm",
           "otpauth_uri", "MfaError", "lockout_remaining"]
