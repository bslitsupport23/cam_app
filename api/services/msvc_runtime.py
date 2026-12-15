"""
Load the venv's Microsoft C++ runtime before any native extension needs it.

pymeshlab (and other wheels) are built with a recent MSVC. On Windows the DLL
search order puts System32 ahead of the venv, so on a PC with an old
``msvcp140.dll`` (e.g. 14.27 from 2020) importing pymeshlab dies with an
access violation. The ``msvc-runtime`` package (requirements.txt) puts current
copies in ``sys.prefix``; loading them by full path first makes every later
import reuse them instead of the System32 ones.
"""
from __future__ import annotations

import os
import sys

_DLLS = (
    "vcruntime140.dll",
    "vcruntime140_1.dll",
    "msvcp140.dll",
    "msvcp140_1.dll",
    "msvcp140_2.dll",
    "msvcp140_atomic_wait.dll",
    "msvcp140_codecvt_ids.dll",
    "concrt140.dll",
)

_done = False


def preload() -> list[str]:
    """Loads the runtime DLLs found in sys.prefix. Returns the loaded paths."""
    global _done
    if _done or sys.platform != "win32":
        return []
    _done = True
    import ctypes

    loaded: list[str] = []
    for name in _DLLS:
        path = os.path.join(sys.prefix, name)
        if not os.path.isfile(path):
            continue
        try:
            ctypes.WinDLL(path)
            loaded.append(path)
        except OSError:
            pass
    return loaded
