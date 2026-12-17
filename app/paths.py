"""Filesystem locations.

The app is shipped as a PyInstaller one-file exe. In that mode `__file__`
points into a temporary extraction folder (_MEIxxxx) that is DELETED when the
app exits, so nothing persistent may ever be written next to the code.

  BUNDLE_DIR  read-only files shipped inside the exe (models, ffmpeg)
  DATA_DIR    per-user persistent state: %LOCALAPPDATA%\\MeetingRecorder
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "MeetingRecorder"
APP_VERSION = "2.3.0"
FROZEN = bool(getattr(sys, "frozen", False))
IS_WINDOWS = os.name == "nt"

if FROZEN:
    BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
else:
    BUNDLE_DIR = Path(__file__).resolve().parent.parent


def _known_folder(guid_str: str) -> Path | None:
    """Resolve a Windows Known Folder by GUID using SHGetKnownFolderPath.
    Returns None on any failure — callers must provide a fallback."""
    try:
        import ctypes
        import uuid
        from ctypes import wintypes

        class GUID(ctypes.Structure):
            _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                        ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]
        u = uuid.UUID(guid_str)
        g = GUID(u.time_low, u.time_mid, u.time_hi_version,
                 (ctypes.c_ubyte * 8).from_buffer_copy(u.bytes[8:]))
        out = ctypes.c_wchar_p()
        shell32 = ctypes.WinDLL("shell32")
        shell32.SHGetKnownFolderPath.argtypes = [ctypes.POINTER(GUID), wintypes.DWORD,
                                                  wintypes.HANDLE, ctypes.POINTER(ctypes.c_wchar_p)]
        if shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(out)) == 0:
            path = out.value
            ctypes.windll.ole32.CoTaskMemFree(out)
            return Path(path)
    except Exception:
        pass
    return None


def _local_appdata() -> Path:
    """Ask Windows (Known Folder API) instead of trusting %LOCALAPPDATA%,
    which any process could point at another location.

    If SHGetKnownFolderPath succeeds we use its answer and never consult the
    environment.  When the Known Folder API genuinely fails (very old CI
    sandbox, misconfigured System32), we fall back to the HOME-based default
    rather than LOCALAPPDATA — the environment variable can be set by any
    process that spawned us and would redirect every writable vault file to
    an attacker-controlled directory on first run.
    """
    p = _known_folder("F1B32785-6FBA-4FCF-9D55-7B8E7F157091")  # FOLDERID_LocalAppData
    if p:
        return p
    # Deliberate: do NOT consult %LOCALAPPDATA% here.  See docstring.
    import logging as _logging
    _logging.getLogger(__name__).warning(
        "SHGetKnownFolderPath failed; falling back to HOME-based AppData path")
    return Path.home() / "AppData" / "Local"


def _videos_dir() -> Path:
    """Return the user's real Videos folder via Known Folder API (handles OneDrive
    redirection).  Falls back to Documents, then home, so the app always starts."""
    if IS_WINDOWS:
        p = _known_folder("18989B1D-99B5-455B-841C-AB7C74E4DDFC")  # FOLDERID_Videos
        if p:
            return p
        # Videos may be redirected to OneDrive; Documents is a safer fallback.
        p = _known_folder("FDD39AD0-238F-46AF-ADB4-6C85480369C7")  # FOLDERID_Documents
        if p:
            return p
    return Path.home()


def _data_root() -> Path:
    override = None if FROZEN else os.environ.get("MR_DATA_DIR")  # test-suite only, ignored in the exe
    if override:
        return Path(override)
    if IS_WINDOWS:
        return _local_appdata() / APP_NAME
    return Path.home() / ".local" / "share" / APP_NAME


DATA_DIR = _data_root()
LOG_DIR = DATA_DIR / "logs"
TMP_DIR = DATA_DIR / "tmp"            # short-lived decrypted files (playback/export staging)
BIN_DIR = DATA_DIR / "bin"            # verified copy of ffmpeg (stable path for firewall rule)
SETTINGS_FILE = DATA_DIR / "settings.json"
KEY_FILE = DATA_DIR / "vault.key"     # master key, DPAPI-protected
STATE_FILE = DATA_DIR / "state.mrs"   # PIN hash, lockout, audit anchor (encrypted)
AUDIT_FILE = DATA_DIR / "audit.log"   # HMAC hash-chained audit log
LIBRARY_FILE = DATA_DIR / "library.mrdb"  # encrypted SQLite image
RUNNING_MARKER = DATA_DIR / ".running"
# OAEP ciphertext of a per-machine random seed that only the TPM's private
# key can decrypt.  Reading its plaintext requires the TPM; copying this
# file to another PC leaks nothing beyond opaque bytes.
TPM_SEAL_FILE = DATA_DIR / "tpm_seal.bin"

MODEL_DIRS = [BUNDLE_DIR / "models", DATA_DIR / "models"]

DEFAULT_RECORDINGS_DIR = _videos_dir() / "MeetingRecorder Vault"


def ensure_dirs():
    for d in (DATA_DIR, LOG_DIR, TMP_DIR, BIN_DIR):
        d.mkdir(parents=True, exist_ok=True)
