"""Build the single-file LanChat.exe (run on the build server, from the repo root).

    python lanchat/build_lanchat.py

Separate from MeetingRecorder's build_app.py on purpose: LAN Chat uses the
network, MeetingRecorder must stay fully offline, so they never share an exe.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def main() -> int:
    args = [
        sys.executable, "-m", "PyInstaller",
        "--clean", "--noconfirm", "--onefile", "--windowed",
        "--name", "LanChat",
        "--paths", str(ROOT),
        "--collect-submodules", "lanchat",
        "--hidden-import", "qrcode", "--hidden-import", "PySide6.QtMultimedia",
        "--distpath", str(ROOT / "dist-lanchat"),
        "--workpath", str(ROOT / "build-lanchat"),
        "--specpath", str(ROOT / "build-lanchat"),
        # never needed: keep size and attack surface down
        "--exclude-module", "tkinter", "--exclude-module", "matplotlib",
        "--exclude-module", "numpy", "--exclude-module", "cv2",
        "--exclude-module", "PySide6.QtWebEngineCore",   # QtMultimedia is needed for meetings
        "--exclude-module", "lanchat.tests",
        str(HERE / "main.py"),
    ]
    shutil.rmtree(ROOT / "dist-lanchat", ignore_errors=True)
    print("[build]", " ".join(args))
    rc = subprocess.call(args, cwd=str(ROOT))
    exe = ROOT / "dist-lanchat" / "LanChat.exe"
    if rc == 0 and not exe.exists():
        print("[build] ERROR: LanChat.exe was not produced")
        return 1
    return rc


if __name__ == "__main__":
    sys.exit(main())
