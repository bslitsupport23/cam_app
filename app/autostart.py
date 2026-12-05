"""Windows startup auto-launch via registry."""
from __future__ import annotations

import os
import sys

try:
    import winreg
except ImportError:
    winreg = None

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP_NAME = "MeetingRecorder"


def is_enabled() -> bool:
    if winreg is None:
        return False
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ)
        value, _ = winreg.QueryValueEx(key, APP_NAME)
        winreg.CloseKey(key)
        return bool(value)
    except FileNotFoundError:
        return False


def enable():
    if winreg is None:
        return
    exe = sys.executable
    # if running from python: use pythonw.exe + script path
    if exe.endswith("python.exe"):
        exe = exe.replace("python.exe", "pythonw.exe")
        script = os.path.abspath(sys.argv[0])
        cmd = f'"{exe}" "{script}"'
    else:
        # running from frozen .exe
        cmd = f'"{exe}"'
    key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE)
    winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, cmd)
    winreg.CloseKey(key)


def disable():
    if winreg is None:
        return
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE)
        winreg.DeleteValue(key, APP_NAME)
        winreg.CloseKey(key)
    except FileNotFoundError:
        pass
