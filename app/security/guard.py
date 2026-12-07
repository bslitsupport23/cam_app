"""In-process network and process guard.

Installed as the very first thing in main.py using a CPython *audit hook*
(sys.addaudithook). Audit hooks cannot be removed once installed, and they
fire for every socket / DNS / subprocess call made by ANY Python code in the
process, including third-party libraries.

Blocked:
  * creating IPv4/IPv6 sockets, connect, bind, sendto, DNS lookups
  * urllib requests
  * os.system / exec / spawn
  * subprocess launches of anything except an allow-list
    (the verified ffmpeg copy, and netsh / icacls / whoami from System32)
  * _winapi.CreateProcess (direct or via multiprocessing) outside the allow-list
  * ctypes loading of network DLLs (ws2_32, winhttp, wininet, urlmon, ...)
  * os.startfile on anything except media files in the app's private tmp folder

Limits (stated plainly): this guards Python code and the libraries the app
uses. It is not a sandbox against hostile code already running inside the
process (such code could call native APIs directly), and native code in a DLL
could open a socket without going through Python - that is what the optional
Windows Firewall rule (Security tab) is for.
"""
from __future__ import annotations

import logging
import os
import socket
import sys
import threading

log = logging.getLogger(__name__)

_NET_EVENTS = {
    "socket.connect", "socket.bind", "socket.sendto", "socket.sendmsg",
    "socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr",
    "socket.getnameinfo", "socket.getservbyname", "urllib.Request",
    "ftplib.connect", "http.client.connect", "smtplib.connect",
    "poplib.connect", "imaplib.open", "nntplib.connect", "telnetlib.Telnet.open",
}
_PROC_BLOCK = {"os.system", "os.exec", "os.spawn", "os.posix_spawn", "pty.spawn"}
_INET = {getattr(socket, "AF_INET", 2), getattr(socket, "AF_INET6", 23)}
# DLLs that only exist to talk to the network - never loaded through ctypes
_NET_DLLS = ("ws2_32", "wsock32", "winhttp", "wininet", "urlmon", "mswsock", "dnsapi",
             "iphlpapi", "wsnmp32", "rasapi32", "libcurl", "libssl")

_installed = False
_allowed_exes: set[str] = set()
_startfile_dirs: set[str] = set()
_MEDIA_EXT = (".mp4", ".mkv", ".m4a", ".wav")
_local = threading.local()
stats = {"network_blocked": 0, "process_blocked": 0, "last": None}
_on_block = None


def _norm(path) -> str:
    try:
        return os.path.normcase(os.path.realpath(os.fspath(path)))
    except Exception:
        return str(path)


_allowed_paths: list[str] = []


def allow_executable(path):
    _allowed_exes.add(_norm(path))
    _allowed_paths.append(os.fspath(path))


def _is_allowed(exe) -> bool:
    """Exact normalised match, or the same file on disk (Windows can spell one
    path many ways: 8.3 short names, junctions, \\?\ prefixes, case)."""
    if exe is None:
        return False
    exe = str(exe).strip().strip('"')
    if _norm(exe) in _allowed_exes:
        return True
    try:
        st = os.stat(exe)
    except OSError:
        return False
    for p in _allowed_paths:
        try:
            if os.path.samestat(st, os.stat(p)):
                return True
        except OSError:
            continue
    return False


def allow_startfile_dir(folder):
    """os.startfile is only permitted for media files inside these folders."""
    _startfile_dirs.add(_norm(folder))


def set_block_callback(cb):
    """cb(kind, detail) is called (outside the hook's recursion) on every block."""
    global _on_block
    _on_block = cb


def _first_arg(args):
    if isinstance(args, (list, tuple)):
        return args[0] if args else None
    if isinstance(args, (str, bytes)):
        s = args.decode() if isinstance(args, bytes) else args
        s = s.strip()
        if s.startswith('"'):
            return s[1:].split('"', 1)[0]
        return s.split(" ", 1)[0]
    return args


def _report(kind: str, detail: str):
    stats["network_blocked" if kind == "network" else "process_blocked"] += 1
    stats["last"] = f"{kind}: {detail}"
    log.warning("BLOCKED %s: %s", kind, detail)
    cb = _on_block
    if cb is not None:
        try:
            cb(kind, detail)
        except Exception:
            pass


def _hook(event: str, args):
    if getattr(_local, "busy", False):
        return
    blocked = None
    if event in _NET_EVENTS:
        blocked = ("network", f"{event} {_short(args)}")
    elif event == "socket.__new__":
        try:
            family = args[1]
        except Exception:
            family = None
        if family in _INET:
            blocked = ("network", "socket() for internet family")
    elif event == "subprocess.Popen":
        exe = args[0] if args and args[0] else _first_arg(args[1] if len(args) > 1 else None)
        if not _is_allowed(exe):
            blocked = ("process", f"launch of {exe!r}")
    elif event == "_winapi.CreateProcess":
        # Raised by subprocess on Windows AND by direct _winapi / multiprocessing use.
        # A NULL application name is reported as a junk control-character string,
        # so only treat it as a real program when it looks like one. If it IS
        # real, Windows runs it (not the command line), so it must be allowed too.
        app = args[0] if args else None
        if not isinstance(app, str) or not app or any(ord(c) < 32 for c in app):
            app = None
        cmd_exe = _first_arg(args[1] if len(args) > 1 else None)
        targets = [t for t in (app, cmd_exe) if t]
        if not targets or not all(_is_allowed(t) for t in targets):
            blocked = ("process", f"CreateProcess {(app or cmd_exe)!r}")
    elif event == "ctypes.dlopen":
        name = str(args[0] if args else "").lower()
        if any(d in name for d in _NET_DLLS):
            blocked = ("network", f"ctypes load of {name[:80]}")
    elif event in _PROC_BLOCK:
        blocked = ("process", f"{event} {_short(args)}")
    elif event == "os.startfile":
        target = str(args[0]) if args else ""
        n = _norm(target)
        inside = any(n.startswith(d + os.sep) for d in _startfile_dirs)
        if not (inside and n.lower().endswith(_MEDIA_EXT)):
            blocked = ("process", f"startfile {target[:80]}")
    if blocked:
        _local.busy = True
        try:
            _report(*blocked)
        finally:
            _local.busy = False
        raise PermissionError(f"Blocked by MeetingRecorder offline guard: {blocked[1]}")


def _short(args) -> str:
    try:
        s = repr(args)
    except Exception:
        s = "?"
    return s[:120]


def install():
    """Install once, before importing third-party libraries."""
    global _installed
    if _installed:
        return
    # Tell ML libraries never to look for downloads.
    for var in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_DATASETS_OFFLINE",
                "HF_HUB_DISABLE_TELEMETRY", "DO_NOT_TRACK"):
        os.environ[var] = "1"
    os.environ.pop("HTTP_PROXY", None)
    os.environ.pop("HTTPS_PROXY", None)
    sys.addaudithook(_hook)
    _installed = True
    log.info("Offline guard installed (network + process allow-list)")


def is_installed() -> bool:
    return _installed
