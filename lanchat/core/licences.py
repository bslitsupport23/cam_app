"""Third-party licence notice (shown under the "Licences" menu, shipped next to the exe).

LGPL-3.0 (Qt / PySide6) asks that users are told which LGPL libraries are used,
get the licence text, and can replace those libraries with their own build. The
build (`build_lanchat.py`) writes the full licence texts of every bundled
package to THIRD_PARTY_LICENSES.txt; this module shows that file, or the
summary below when running from source.
"""
from __future__ import annotations

import sys
from pathlib import Path

FILE_NAME = "THIRD_PARTY_LICENSES.txt"

SUMMARY = """\
LAN Chat uses these open-source components:

  Python 3.11            PSF License                https://www.python.org/
  Qt 6 / PySide6         LGPL-3.0 (Qt for Python)   https://www.qt.io/qt-for-python
                         Source: https://code.qt.io/  (pyside-setup, qtbase, qtmultimedia)
  FFmpeg (in Qt          LGPL-2.1+                  https://ffmpeg.org/
  Multimedia)
  cryptography           Apache-2.0 OR BSD-3-Clause https://github.com/pyca/cryptography
  OpenSSL (in            Apache-2.0                 https://www.openssl.org/
  cryptography)
  qrcode                 BSD-3-Clause               https://github.com/lincolnloop/python-qrcode
  PyInstaller bootloader GPL-2.0 with the bootloader exception (allows any licence for the app)

LGPL notice: Qt, PySide6 and FFmpeg are used unmodified, under the LGPL. You
may replace them with your own build: run LAN Chat from its source code
(`python lanchat/main.py`) with your own PySide6 installed, or rebuild the exe
with `python lanchat/build_lanchat.py`. The LAN Chat source is available from
the office IT cell that supplied this program.

The full licence texts of the exact versions bundled are in
THIRD_PARTY_LICENSES.txt next to LanChat.exe.
"""


def _bundled() -> Path | None:
    bases = [Path(__file__).resolve().parent.parent]          # lanchat/ (source tree)
    if getattr(sys, "_MEIPASS", None):                         # one-file exe: unpacked data
        bases.insert(0, Path(sys._MEIPASS) / "lanchat")
    for b in bases:
        p = b / FILE_NAME
        if p.is_file():
            return p
    return None


def notice_text() -> str:
    p = _bundled()
    if p is None:
        return SUMMARY
    try:
        return p.read_text(encoding="utf-8", errors="replace")     # starts with SUMMARY itself
    except OSError:
        return SUMMARY
