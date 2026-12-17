"""Windows Firewall rules that block ALL inbound and outbound traffic for the
app exe and its ffmpeg helper. Adding/removing needs one UAC prompt; checking
the status does not.
"""
from __future__ import annotations

import logging
import subprocess
from pathlib import Path

from . import winapi

log = logging.getLogger(__name__)
NETSH = winapi.SYSTEM32 / "netsh.exe"
CMD = winapi.SYSTEM32 / "cmd.exe"
PREFIX = "MeetingRecorder-Block"


def _rule_names(programs: list[Path]):
    for i, _ in enumerate(programs):
        for direction in ("out", "in"):
            yield f"{PREFIX}-{i}-{direction}", direction


def rule_status() -> dict[str, bool]:
    """{rule_name: present} - works without admin rights.

    `netsh advfirewall firewall show rule name=<missing>` returns exit code
    1 when the rule is absent and exit code 0 when it is present (regardless
    of Windows UI language).  The previous implementation substring-matched
    the English 'No rules match' string, which fails on Hindi/other-locale
    Windows installs and silently reported absent rules as present.  We now
    rely only on the return code; the stdout is only consulted to pass a
    sanity check that the output actually mentions the rule name (so a
    `netsh` that crashed with exit 0 is not accepted).
    """
    if not winapi.IS_WINDOWS:
        return {}
    out = {}
    for i in range(2):
        for d in ("out", "in"):
            name = f"{PREFIX}-{i}-{d}"
            try:
                r = subprocess.run([str(NETSH), "advfirewall", "firewall", "show", "rule", f"name={name}"],
                                   capture_output=True, text=True, timeout=20,
                                   creationflags=winapi.CREATE_NO_WINDOW)
                out[name] = (r.returncode == 0) and (name in (r.stdout or ""))
            except Exception:
                out[name] = False
    return out


def is_active() -> bool:
    st = rule_status()
    return bool(st) and all(st.values())


def _quote(p: Path) -> str:
    s = str(p)
    if any(c in s for c in '"&|^%<>!'):
        raise ValueError("unsafe characters in program path")
    return f'"{s}"'


def add_rules(programs: list[Path]) -> tuple[bool, str]:
    if not winapi.IS_WINDOWS:
        return False, "Windows only."
    cmds = []
    for (name, direction), prog in zip(_rule_names(programs), [p for p in programs for _ in (0, 1)]):
        cmds.append(f'{_quote(NETSH)} advfirewall firewall delete rule name="{name}" >nul 2>&1')
        cmds.append(f'{_quote(NETSH)} advfirewall firewall add rule name="{name}" dir={direction} '
                    f'action=block program={_quote(prog)} enable=yes profile=any')
    script = " & ".join(cmds)
    code = winapi.run_elevated(str(CMD), f'/s /c "{script}"')
    if code == -winapi.ERROR_CANCELLED:
        return False, "The administrator prompt was cancelled."
    ok = is_active()
    return ok, ("Firewall block rules are active." if ok else f"Rules were not created (exit code {code}).")


def remove_rules() -> tuple[bool, str]:
    if not winapi.IS_WINDOWS:
        return False, "Windows only."
    cmds = [f'{_quote(NETSH)} advfirewall firewall delete rule name="{PREFIX}-{i}-{d}" >nul 2>&1'
            for i in range(2) for d in ("out", "in")]
    code = winapi.run_elevated(str(CMD), '/s /c "' + " & ".join(cmds) + '"')
    if code == -winapi.ERROR_CANCELLED:
        return False, "The administrator prompt was cancelled."
    return (not any(rule_status().values())), "Firewall rules removed."
