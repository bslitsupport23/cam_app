"""Mobile number + one-time code login (offline TOTP, copied from MeetingRecorder).

The app never connects to the internet, so codes are not sent by SMS. The
login is linked to the user's mobile number and an authenticator app on that
phone (Google / Microsoft Authenticator, ...): standard TOTP, RFC 6238
(HMAC-SHA1, 6 digits, 30 s). Stdlib only.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import struct
import time
from urllib.parse import quote

MOBILE_PREFIX = "898687"
MOBILE_LEN = 10
_MOBILE_RE = re.compile(r"%s[0-9]{%d}" % (MOBILE_PREFIX, MOBILE_LEN - len(MOBILE_PREFIX)))  # ASCII digits only

DIGITS = 6
PERIOD = 30
WINDOW = 1              # accept one step of clock drift either side
ISSUER = "LAN Chat"


def normalize_mobile(text: str) -> str:
    """Strip spaces/dashes and an optional +91 / 91 / 0 country or trunk prefix."""
    s = re.sub(r"[\s\-()]", "", text or "")
    if s.startswith("+91"):
        s = s[3:]
    elif len(s) == MOBILE_LEN + 2 and s.startswith("91"):
        s = s[2:]
    elif len(s) == MOBILE_LEN + 1 and s.startswith("0"):
        s = s[1:]
    return s


def mobile_problem(text: str) -> str | None:
    s = normalize_mobile(text)
    if not s:
        return "Enter your mobile number."
    if not (s.isascii() and s.isdigit()):
        return "Mobile number can contain digits 0-9 only."
    if len(s) != MOBILE_LEN:
        return f"Mobile number must be {MOBILE_LEN} digits."
    if not _MOBILE_RE.fullmatch(s):
        return f"Only mobile numbers starting with {MOBILE_PREFIX} are allowed."
    return None


def is_wire_mobile(value) -> bool:
    """For numbers received from the network: the exact canonical form only.

    No clean-up is applied, so "+918986871234", "8986871234 " or numbers written with
    non-ASCII digits are refused instead of becoming a second identity for one number.
    """
    return isinstance(value, str) and _MOBILE_RE.fullmatch(value) is not None


def mask_mobile(mobile: str) -> str:
    return mobile[:2] + "x" * (len(mobile) - 4) + mobile[-2:] if len(mobile) > 4 else mobile


def new_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def pretty_secret(secret: str) -> str:
    return " ".join(secret[i:i + 4] for i in range(0, len(secret), 4))


def _key(secret: str) -> bytes:
    s = secret.replace(" ", "").upper()
    return base64.b32decode(s + "=" * (-len(s) % 8))


def code_at(secret: str, step: int) -> str:
    mac = hmac.new(_key(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    off = mac[-1] & 0x0F
    n = struct.unpack(">I", mac[off:off + 4])[0] & 0x7FFFFFFF
    return str(n % 10 ** DIGITS).zfill(DIGITS)


def current_step(now: float | None = None) -> int:
    return int((time.time() if now is None else now) // PERIOD)


def match_step(secret: str, code: str, now: float | None = None) -> int | None:
    """Return the time step the code belongs to, or None."""
    code = (code or "").strip().replace(" ", "")
    if len(code) != DIGITS or not (code.isascii() and code.isdigit()):
        return None
    base = current_step(now)
    found = None
    for step in range(base - WINDOW, base + WINDOW + 1):
        if hmac.compare_digest(code_at(secret, step), code):
            found = step                   # constant work: keep looping
    return found


def provisioning_uri(secret: str, mobile: str) -> str:
    label = quote(f"{ISSUER}:{mobile}")
    return (f"otpauth://totp/{label}?secret={secret}&issuer={quote(ISSUER)}"
            f"&algorithm=SHA1&digits={DIGITS}&period={PERIOD}")
