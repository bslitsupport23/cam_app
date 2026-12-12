"""Build the single-file LanChat.exe (run on the build server, from the repo root).

    python lanchat/build_lanchat.py

Separate from MeetingRecorder's build_app.py on purpose: LAN Chat uses the
network, MeetingRecorder must stay fully offline, so they never share an exe.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def _multimedia_binaries() -> list[str]:
    """Qt Multimedia needs its backend plugin (ffmpegmediaplugin) and the FFmpeg DLLs for the
    camera; some PyInstaller hook versions miss them. Add them explicitly if present."""
    try:
        import PySide6
    except ImportError:
        return []
    base = Path(PySide6.__file__).resolve().parent
    out = []
    for dll in sorted((base / "plugins" / "multimedia").glob("*.dll")):
        out += ["--add-binary", f"{dll}{os.pathsep}PySide6/plugins/multimedia"]
    for pattern in ("avcodec*.dll", "avformat*.dll", "avutil*.dll", "swresample*.dll", "swscale*.dll"):
        for dll in sorted(base.glob(pattern)):
            out += ["--add-binary", f"{dll}{os.pathsep}PySide6"]
    return out


BUNDLED = ("PySide6", "PySide6_Essentials", "PySide6_Addons", "shiboken6", "cryptography", "cffi",
           "pycparser", "qrcode", "pyinstaller")
_LICENCE_NAMES = ("license", "licence", "copying", "notice", "authors")
_CODE = {".py", ".pyc", ".pyd", ".pyi", ".dll", ".so", ".exe", ".lib", ".h"}   # LICENSE.APACHE etc. are kept


def write_licences(out: Path) -> Path:
    """Full licence texts of every bundled package (exact installed versions), for the
    LGPL / Apache / BSD notice obligations. Shipped inside the exe and next to it."""
    from importlib import metadata

    from lanchat.core.licences import SUMMARY
    parts = [SUMMARY, "=" * 70, ""]
    for name in BUNDLED:
        try:
            dist = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            continue
        meta = dist.metadata
        lic = meta.get("License-Expression") or meta.get("License") or ""
        lic = lic if len(lic) < 200 else lic[:200] + "..."
        parts += [f"### {meta['Name']} {dist.version}",
                  f"Licence: {lic or 'see below'}",
                  f"Home: {meta.get('Home-page') or meta.get('Project-URL') or ''}", ""]
        found = False
        for f in dist.files or []:
            base = f.name.lower()
            if any(base.startswith(n) for n in _LICENCE_NAMES) and f.suffix.lower() not in _CODE:
                try:
                    text = Path(dist.locate_file(f)).read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                parts += [f"--- {f} ---", text.strip(), ""]
                found = True
        if not found:
            parts += ["(no licence file in the installed package; see the licence named above)", ""]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(parts) + "\n", encoding="utf-8")
    return out


def main() -> int:
    sys.path.insert(0, str(ROOT))
    lic = write_licences(ROOT / "build-lanchat-notice" / "THIRD_PARTY_LICENSES.txt")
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
        *_multimedia_binaries(),
        "--add-data", f"{lic}{os.pathsep}lanchat",       # shown under the Licences menu
        str(HERE / "main.py"),
    ]
    shutil.rmtree(ROOT / "dist-lanchat", ignore_errors=True)
    print("[build]", " ".join(args))
    rc = subprocess.call(args, cwd=str(ROOT))
    exe = ROOT / "dist-lanchat" / "LanChat.exe"
    if rc == 0 and not exe.exists():
        print("[build] ERROR: LanChat.exe was not produced")
        return 1
    if rc == 0:
        shutil.copy2(lic, ROOT / "dist-lanchat" / lic.name)   # licence texts next to the exe
    return rc


if __name__ == "__main__":
    sys.exit(main())
