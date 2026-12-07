"""Build the single-file MeetingRecorder.exe (run on the build server)."""
from __future__ import annotations

import importlib.util
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def have(mod: str) -> bool:
    return importlib.util.find_spec(mod) is not None


def main() -> int:
    args = [
        "--clean", "--noconfirm", "--onefile", "--windowed",
        "--name", "MeetingRecorder",
        "--hidden-import", "PySide6.QtMultimedia",
        "--hidden-import", "PySide6.QtMultimediaWidgets",
        # never needed, keep the attack surface and size down
        "--exclude-module", "tkinter", "--exclude-module", "matplotlib",
        "--exclude-module", "IPython", "--exclude-module", "pytest",
        "--exclude-module", "PySide6.QtWebEngineCore",
    ]
    for pkg, how in (("imageio_ffmpeg", "--collect-data"), ("faster_whisper", "--collect-all"),
                     ("ctranslate2", "--collect-binaries"), ("onnxruntime", "--collect-binaries"),
                     ("webrtcvad", "--hidden-import"), ("sounddevice", "--collect-binaries")):
        if have(pkg):
            args += [how, pkg]
        else:
            print(f"[build] note: {pkg} not installed - skipped")
    models = ROOT / "models"
    if models.exists() and any(p.is_file() for p in models.rglob("*")):
        args += ["--add-data", f"{models}{os.pathsep}models"]
        print("[build] bundling offline models")
    else:
        print("[build] WARNING: no models folder - transcription will be unavailable")
    args.append(str(ROOT / "main.py"))

    for d in ("build", "dist"):
        shutil.rmtree(ROOT / d, ignore_errors=True)
    print("[build] pyinstaller " + " ".join(args))
    import PyInstaller.__main__
    PyInstaller.__main__.run(args)

    exe = ROOT / "dist" / ("MeetingRecorder.exe" if os.name == "nt" else "MeetingRecorder")
    if not exe.exists():
        print("[build] ERROR: exe was not produced")
        return 1
    print(f"[build] OK {exe.name} {exe.stat().st_size / 1e6:.0f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
