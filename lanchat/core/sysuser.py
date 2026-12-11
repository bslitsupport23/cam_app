"""The display name of the Windows user who is logged in - read from THIS PC only.

LAN Chat does not let people type their name: colleagues see the name of the Windows
account, so it matches the office (Active Directory) login.

No Active Directory / domain controller traffic: nothing here calls LDAP,
GetUserNameEx(NameDisplay) or any other API that may ask a DC. Only data Windows
already keeps on the PC is read:

  1. the logon cache Windows writes at sign-in for this session
     HKLM\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Authentication\\LogonUI\\SessionData\\<id>
       LoggedOnDisplayName / LoggedOnSAMUser      (e.g. "Asha Sharma" / "CORP\\asha.s")
  2. the same cache for the last sign-in (LastLoggedOnDisplayName / LastLoggedOnSAMUser)
     - both only if the SAM user is the user running LAN Chat
  3. a LOCAL account's "Full name" (NetUserGetInfo on this PC, never for domain accounts)
  4. the login name (USERNAME)

Note: this is a convenience, not proof. A modified client can still announce any
name; identity is the number + key (compare fingerprints).
"""
from __future__ import annotations

import ctypes
import getpass
import os

from . import protocol as P

_LOGONUI = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Authentication\LogonUI"


def login_name() -> str:
    try:
        return os.environ.get("USERNAME") or getpass.getuser()
    except Exception:          # noqa: BLE001 - no user name at all: very unusual
        return ""


def sam_user() -> str:
    """DOMAIN\\user of the current user, from the process environment (no network)."""
    dom, user = os.environ.get("USERDOMAIN", ""), login_name()
    return f"{dom}\\{user}" if dom and user else user


def is_domain_account() -> bool:
    dom, pc = os.environ.get("USERDOMAIN", ""), os.environ.get("COMPUTERNAME", "")
    return bool(dom) and dom.upper() != pc.upper()


def _same_user(cached_sam: str) -> bool:
    """Is the cached sign-in ("CORP\\asha.s", "asha.s@corp.local" or "asha.s") the user
    running LAN Chat? Never use another person's cached name."""
    cached = (cached_sam or "").strip().upper()
    user = login_name().upper()
    if not cached or not user:
        return False
    if "\\" in cached:
        dom, _, name = cached.partition("\\")
        mine = os.environ.get("USERDOMAIN", "").upper()
        return name == user and (not mine or dom == mine or dom == ".")
    return cached.split("@")[0] == user


def _session_id() -> int | None:
    sid = ctypes.c_ulong()
    k32 = ctypes.WinDLL("kernel32")
    if k32.ProcessIdToSessionId(k32.GetCurrentProcessId(), ctypes.byref(sid)):
        return sid.value
    return None


def _reg(path: str, *names: str) -> list[str]:
    import winreg
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as k:
        out = []
        for n in names:
            try:
                v, _ = winreg.QueryValueEx(k, n)
                out.append(v if isinstance(v, str) else "")
            except OSError:
                out.append("")
        return out


def _logon_cache_name() -> str:
    """Display name Windows cached at sign-in (local registry, written by LogonUI)."""
    sid = _session_id()
    if sid is not None:
        try:
            name, sam = _reg(rf"{_LOGONUI}\SessionData\{sid}", "LoggedOnDisplayName", "LoggedOnSAMUser")
            if name and _same_user(sam):
                return name
        except OSError:
            pass
    name, sam = _reg(_LOGONUI, "LastLoggedOnDisplayName", "LastLoggedOnSAMUser")
    return name if name and _same_user(sam) else ""


class _USER_INFO_10(ctypes.Structure):
    _fields_ = [("usri10_name", ctypes.c_wchar_p), ("usri10_comment", ctypes.c_wchar_p),
                ("usri10_usr_comment", ctypes.c_wchar_p), ("usri10_full_name", ctypes.c_wchar_p)]


def _local_full_name(login: str) -> str:
    """Full name of a LOCAL account. servername=None means this PC's own SAM database."""
    if is_domain_account():
        return ""                      # would not be in the local database anyway
    netapi = ctypes.WinDLL("netapi32")
    ptr = ctypes.c_void_p()
    if netapi.NetUserGetInfo(None, ctypes.c_wchar_p(login), 10, ctypes.byref(ptr)) != 0 or not ptr:
        return ""
    try:
        return ctypes.cast(ptr, ctypes.POINTER(_USER_INFO_10)).contents.usri10_full_name or ""
    finally:
        netapi.NetApiBufferFree(ptr)


def system_name() -> str:
    """Name to show colleagues: never empty (falls back to "User")."""
    login = login_name()
    candidates = []
    if os.name == "nt":
        for fn in (_logon_cache_name, lambda: _local_full_name(login)):
            try:
                candidates.append(fn())
            except (OSError, AttributeError, ValueError, ImportError):
                pass
    candidates.append(login)
    for name in candidates:
        name = P.clean_name(name or "")
        if name:
            return name
    return "User"
