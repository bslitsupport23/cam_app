"""Refuse every network connection that is not to this machine.

On when MODLY_OFFLINE=1 (the packaged Windows app sets it for every Python it
starts). Self-contained on purpose: CI also copies this file into the bundled
Python as ``Lib/sitecustomize.py``, so the guard is active in every
interpreter started from it, including extension venvs, before any package
is imported.
"""
from __future__ import annotations

import ipaddress
import os
import socket

_installed = False
_originals: dict[str, object] = {}


class OfflineError(OSError):
    """Raised instead of opening a connection off this machine."""


def _is_local_host(host) -> bool:
    if host is None:
        return False
    if isinstance(host, bytes):
        host = host.decode("ascii", "ignore")
    host = str(host).strip("[]").lower()
    if host in ("localhost", ""):
        return host == "localhost"
    try:
        return ipaddress.ip_address(host.split("%", 1)[0]).is_loopback
    except ValueError:
        return False


def _check_address(family, address) -> None:
    unix = getattr(socket, "AF_UNIX", None)
    if unix is not None and family == unix:
        return
    if isinstance(address, tuple) and address and not _is_local_host(address[0]):
        raise OfflineError(f"Modly runs offline: connection to {address[0]} blocked")


def install(force: bool = False) -> bool:
    """Patch socket so only loopback works. Returns True when the guard is on."""
    global _installed
    if _installed:
        return True
    if not force and os.environ.get("MODLY_OFFLINE") != "1":
        return False

    original_connect = socket.socket.connect
    original_connect_ex = socket.socket.connect_ex
    original_getaddrinfo = socket.getaddrinfo
    original_sendto = socket.socket.sendto
    _originals.update(
        connect=original_connect,
        connect_ex=original_connect_ex,
        getaddrinfo=original_getaddrinfo,
        sendto=original_sendto,
    )

    def connect(self, address):
        _check_address(self.family, address)
        return original_connect(self, address)

    def connect_ex(self, address):
        _check_address(self.family, address)
        return original_connect_ex(self, address)

    def sendto(self, data, *args):
        address = args[-1] if args else None
        _check_address(self.family, address)
        return original_sendto(self, data, *args)

    def getaddrinfo(host, *args, **kwargs):
        # Names are never looked up (no DNS traffic); only loopback resolves.
        if host is not None and not _is_local_host(host):
            raise OfflineError(f"Modly runs offline: lookup of {host} blocked")
        return original_getaddrinfo(host, *args, **kwargs)

    socket.socket.connect = connect
    socket.socket.connect_ex = connect_ex
    socket.socket.sendto = sendto
    socket.getaddrinfo = getaddrinfo
    for name in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_DATASETS_OFFLINE"):
        os.environ.setdefault(name, "1")
    _installed = True
    return True


def uninstall() -> None:
    """Undo install() (tests only)."""
    global _installed
    if not _installed:
        return
    socket.socket.connect = _originals["connect"]
    socket.socket.connect_ex = _originals["connect_ex"]
    socket.socket.sendto = _originals["sendto"]
    socket.getaddrinfo = _originals["getaddrinfo"]
    _installed = False


def is_installed() -> bool:
    return _installed


install()
