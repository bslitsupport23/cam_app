"""One-click support report (zip) for IT.

Contains: version/build, Windows + hardware summary, camera/mic/encoder state,
protection status, library counts, settings, and the app's own log files.
Never contains: recordings, thumbnails, transcripts, notes, titles, keys,
the PIN or the audit-log contents.
"""
from __future__ import annotations

import ctypes
import json
import os
import shutil
import sys
import time
import zipfile
from collections import Counter
from pathlib import Path

from . import branding, paths
from .security import guard


def _memory_gb() -> float | None:
    if not paths.IS_WINDOWS:
        return None

    class MEMSTAT(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
    m = MEMSTAT()
    m.dwLength = ctypes.sizeof(MEMSTAT)
    if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
        return round(m.ullTotalPhys / 1e9, 1)
    return None


def collect(app) -> dict:
    s = app.s
    frame, _ = app.cam.latest()
    win = None
    if hasattr(sys, "getwindowsversion"):
        v = sys.getwindowsversion()
        win = f"{v.major}.{v.minor} build {v.build}"
    try:
        free = round(shutil.disk_usage(str(app.store.root)).free / 1e9, 1)
    except OSError:
        free = None
    audit = app.audit.verify()
    meetings = app.lib.all()
    return {
        "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
        "product": branding.PRODUCT, "publisher": branding.PUBLISHER,
        "version": branding.VERSION, "build": branding.BUILD_NUMBER, "commit": branding.BUILD_COMMIT,
        "frozen": paths.FROZEN, "python": sys.version.split()[0], "windows": win,
        "cpu_count": os.cpu_count(), "ram_gb": _memory_gb(), "vault_disk_free_gb": free,
        "camera": {"ok": frame is not None, "fps": round(getattr(app.cam, "fps_measured", 0.0), 1),
                   "resolution": list(frame.shape[1::-1]) if frame is not None else None,
                   "error": getattr(app.cam, "error", None)},
        "microphone": {"ok": getattr(app.aud, "stream", None) is not None,
                       "sample_rate": getattr(app.aud, "sr", None), "error": getattr(app.aud, "error", None)},
        "encoder": app.ff.encoder, "ffmpeg_verified": app.ff.verify_unchanged(),
        "detector": getattr(app.det.backend, "name", None),
        "session_state": app.sm.state.name, "last_error": app.sm.last_error,
        "transcriber": {"pending": app.trans.pending, "unavailable": app.trans.unavailable},
        "offline_guard": {"installed": guard.is_installed(), **{k: v for k, v in guard.stats.items()}},
        "audit_log": {"ok": audit.ok, "entries": audit.entries, "message": audit.message},
        "recovery_key_exported": bool(app.vault.get("recovery_exported")),
        "library": {"meetings": len(meetings), "by_status": dict(Counter(m.status for m in meetings)),
                    "total_mb": round(sum(m.video_size for m in meetings) / 1e6, 1)},
        "settings": s.as_dict(),
    }


def export(app, out_path: Path) -> Path:
    out_path = Path(out_path)
    info = collect(app)
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("report.json", json.dumps(info, indent=2, default=str))
        for log in sorted(paths.LOG_DIR.glob("app.log*")):
            z.write(log, f"logs/{log.name}")
        z.writestr("README.txt",
                   "Meeting Recorder support report.\n"
                   "Contains logs and system information only - no recordings, transcripts, notes or keys.\n")
    app.audit.append("support_report_exported")
    return out_path
