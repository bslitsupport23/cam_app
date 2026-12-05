"""Locate a local ffmpeg binary (fully offline)."""
from __future__ import annotations

import os
import shutil
import subprocess
from functools import lru_cache

from .config import APP_DIR

# hide console windows spawned by ffmpeg on Windows
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


@lru_cache(maxsize=1)
def ffmpeg_path() -> str | None:
    local = APP_DIR / "bin" / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    if local.exists():
        return str(local)
    try:
        import imageio_ffmpeg  # bundles a static ffmpeg build inside the pip package
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        pass
    return shutil.which("ffmpeg")


def has_encoder(name: str) -> bool:
    exe = ffmpeg_path()
    if not exe:
        return False
    try:
        out = subprocess.run([exe, "-hide_banner", "-encoders"], capture_output=True, text=True,
                             timeout=15, creationflags=CREATE_NO_WINDOW).stdout
        return f" {name} " in out
    except Exception:
        return False


def run(args: list[str], timeout: float | None = None) -> subprocess.CompletedProcess:
    exe = ffmpeg_path()
    if not exe:
        raise RuntimeError("ffmpeg not found - run install.bat (installs imageio-ffmpeg) or put ffmpeg.exe in bin/")
    return subprocess.run([exe, "-hide_banner", "-loglevel", "error", "-y", *args],
                          capture_output=True, text=True, timeout=timeout,
                          creationflags=CREATE_NO_WINDOW)
