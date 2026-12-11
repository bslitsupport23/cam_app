"""LAN-only address policy.

Every address the app sends to or accepts from goes through `is_lan_ip`.
Only private and link-local IPv4 ranges are allowed; any public address is
refused, so the messenger can never talk to the internet even if someone
spoofs a discovery packet or types an address.
"""
from __future__ import annotations

import ipaddress
import socket

LAN_NETWORKS = tuple(ipaddress.ip_network(n) for n in (
    "10.0.0.0/8",
    "172.16.0.0/12",
    "192.168.0.0/16",
    "169.254.0.0/16",       # link-local (APIPA)
))
LOOPBACK = ipaddress.ip_network("127.0.0.0/8")


class NotLanError(ValueError):
    """Raised when an address outside the private LAN ranges is used."""


def is_lan_ip(ip: str, allow_loopback: bool = False) -> bool:
    """True only for IPv4 addresses inside 10/8, 172.16/12, 192.168/16 or 169.254/16.

    Broadcast/network/multicast/unspecified addresses are not peers and are refused.
    `allow_loopback` exists for running two profiles on one PC (and for tests).
    """
    try:
        addr = ipaddress.ip_address((ip or "").strip())
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address):
        mapped = addr.ipv4_mapped
        if mapped is None:
            return False                  # IPv6 is not used at all
        addr = mapped
    if addr.is_unspecified or addr.is_multicast or str(addr) == "255.255.255.255":
        return False
    if addr in LOOPBACK:
        return allow_loopback
    return any(addr in net for net in LAN_NETWORKS)


def require_lan(ip: str, allow_loopback: bool = False) -> str:
    if not is_lan_ip(ip, allow_loopback):
        raise NotLanError(f"{ip!r} is not a private LAN address - refused")
    return ip


def local_lan_ips() -> list[str]:
    """IPv4 addresses of this PC that are inside the LAN ranges."""
    found: list[str] = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip not in found:
                found.append(ip)
    except OSError:
        pass
    # the default-route trick (no packet is sent for a UDP connect); only used to
    # learn which interface the OS prefers, the address itself must still be LAN
    for probe in ("10.254.254.254", "192.168.254.254", "172.30.254.254"):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                s.connect((probe, 9))
                ip = s.getsockname()[0]
            finally:
                s.close()
            if ip not in found:
                found.append(ip)
        except OSError:
            pass
    return [ip for ip in found if is_lan_ip(ip)]


def broadcast_targets(local_ip: str) -> list[str]:
    """Broadcast addresses to try from one local interface.

    We do not know the netmask without extra APIs, so send to the limited
    broadcast plus the /24 and /16 directed broadcasts of the interface.
    """
    parts = local_ip.split(".")
    out = ["255.255.255.255"]
    if len(parts) == 4:
        out.append(".".join(parts[:3] + ["255"]))
        out.append(".".join(parts[:2] + ["255", "255"]))
    return out
