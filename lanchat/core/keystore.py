"""Protect small secrets at rest.

On Windows the secret is wrapped with DPAPI (bound to the Windows user
account, same approach as MeetingRecorder). Elsewhere - only used for tests
and development - it falls back to a plain file readable by the owner only.
"""
from __future__ import annotations

import ctypes
import os
from pathlib import Path

IS_WINDOWS = os.name == "nt"
_ENTROPY = b"LanChat/keystore/v1"
CRYPTPROTECT_UI_FORBIDDEN = 0x01

if IS_WINDOWS:
    from ctypes import wintypes

    _crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class _BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    _crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_BLOB), wintypes.LPCWSTR, ctypes.POINTER(_BLOB),
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_BLOB)]
    _crypt32.CryptProtectData.restype = wintypes.BOOL
    _crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_BLOB), ctypes.c_void_p, ctypes.POINTER(_BLOB),
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_BLOB)]
    _crypt32.CryptUnprotectData.restype = wintypes.BOOL
    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    _kernel32.LocalFree.restype = ctypes.c_void_p

    def _blob(data: bytes):
        buf = ctypes.create_string_buffer(data, len(data))
        return _BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf

    def protect(data: bytes) -> bytes:
        i, _k1 = _blob(data)
        e, _k2 = _blob(_ENTROPY)
        out = _BLOB()
        if not _crypt32.CryptProtectData(ctypes.byref(i), "LanChat", ctypes.byref(e), None, None,
                                         CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out)):
            raise OSError(ctypes.get_last_error(), "CryptProtectData failed")
        try:
            return ctypes.string_at(out.pbData, out.cbData)
        finally:
            _kernel32.LocalFree(out.pbData)

    def unprotect(data: bytes) -> bytes:
        i, _k1 = _blob(data)
        e, _k2 = _blob(_ENTROPY)
        out = _BLOB()
        if not _crypt32.CryptUnprotectData(ctypes.byref(i), None, ctypes.byref(e), None, None,
                                           CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out)):
            raise OSError(ctypes.get_last_error(), "CryptUnprotectData failed")
        try:
            return ctypes.string_at(out.pbData, out.cbData)
        finally:
            _kernel32.LocalFree(out.pbData)
else:
    def protect(data: bytes) -> bytes:
        return b"PLAIN" + data

    def unprotect(data: bytes) -> bytes:
        if not data.startswith(b"PLAIN"):
            raise OSError("unknown keystore format")
        return data[5:]


def write_secret(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(protect(data))
    if not IS_WINDOWS:
        os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def read_secret(path: Path) -> bytes | None:
    if not path.exists():
        return None
    return unprotect(path.read_bytes())
