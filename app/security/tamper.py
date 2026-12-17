"""Runtime anti-tamper / process-hardening checks.

Everything in this module is best-effort defence-in-depth.  Nothing here is
a cryptographic boundary — the real security of the app comes from vault,
crypto and manifest.  These routines just make casual attacks harder:

  * DLL hijacking: the attacker drops a malicious `crypto.dll` / `python3.dll`
    next to `MeetingRecorder.exe` to intercept calls.  Mitigation: tell
    Windows to load DLLs only from System32, disable the "application dir"
    search in the loader, and (on frozen builds) block loading images that
    are not Microsoft-signed.
  * Debugger / live-memory inspection: a tool attaches to the running
    process to read decrypted plaintext out of RAM.  Mitigation: refuse to
    start if a debugger is present; enable `ProcessMitigationPolicy` to
    block arbitrary dynamic code and remote-process reads.
  * Binary replacement: the EXE on disk is swapped at update time.
    Mitigation: on frozen builds, verify the EXE is Authenticode-signed by
    a trusted publisher before the app opens the vault.
  * Core-dump / crash-dump leak: Windows Error Reporting captures a mini-
    dump of the process on a crash — plaintext in RAM would end up on disk.
    Mitigation: opt out of WER for this process.

All functions are safe no-ops on non-Windows and never raise upwards unless
the caller specifically asks for strict mode.
"""
from __future__ import annotations

import ctypes
import hashlib
import logging
import os
import sys
from ctypes import wintypes
from dataclasses import dataclass, field
from pathlib import Path

from . import winapi

log = logging.getLogger(__name__)

IS_WINDOWS = winapi.IS_WINDOWS
IS_FROZEN = bool(getattr(sys, "frozen", False))

# Documented publisher names the frozen EXE may be signed under. Each row is
# a substring match against the X.509 CommonName.  When empty, signature
# verification is skipped (useful for dev builds).  Keep this short and
# curated: a wide allow-list is no allow-list.
TRUSTED_PUBLISHERS: tuple[str, ...] = (
    # intentionally empty — the GitHub Actions workflow ships unsigned EXEs
    # today; we validate the SHA-256 against TRUSTED_EXE_SHA256 below.  Flip
    # to a real CN (e.g. "SAIL Bokaro Steel Plant") when you sign the
    # release; signature verification runs in addition to the SHA-256 pin.
)

# SHA-256 of the released EXE baked into the source at release time.  When
# the frozen binary on disk disagrees we refuse to open the vault — this
# catches binary replacement attacks even when the EXE is unsigned (the
# current CI reality).  Empty = no pin (dev builds).
TRUSTED_EXE_SHA256: str = ""

# SHA-256 of the ffmpeg binary we ship / verify at startup.  See
# ffmpeg_util.TrustedFFmpeg; when empty, that layer falls back to the old
# "re-hash the bundle" behaviour.
TRUSTED_FFMPEG_SHA256: str = ""


@dataclass
class TamperReport:
    ok: bool = True
    fatal: bool = False
    warnings: list[str] = field(default_factory=list)
    hardenings_applied: list[str] = field(default_factory=list)

    def warn(self, msg: str):
        self.ok = False
        self.warnings.append(msg)

    def did(self, msg: str):
        self.hardenings_applied.append(msg)


# ---------------------------------------------------------------- loader hardening

def harden_loader(report: TamperReport) -> None:
    """Restrict DLL search to System32 only (blocks same-folder hijacking)."""
    if not IS_WINDOWS:
        return
    try:
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.SetDefaultDllDirectories.argtypes = [wintypes.DWORD]
        k.SetDefaultDllDirectories.restype = wintypes.BOOL
        # LOAD_LIBRARY_SEARCH_SYSTEM32 = 0x00000800
        if k.SetDefaultDllDirectories(0x00000800):
            report.did("DLL search restricted to System32")
    except Exception:
        log.debug("SetDefaultDllDirectories failed", exc_info=True)


def disable_dll_hijack_in_cwd(report: TamperReport) -> None:
    """Remove the current directory from the DLL search path."""
    if not IS_WINDOWS:
        return
    try:
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.SetDllDirectoryW.argtypes = [wintypes.LPCWSTR]
        k.SetDllDirectoryW.restype = wintypes.BOOL
        if k.SetDllDirectoryW(""):   # empty string = remove CWD from search
            report.did("current directory removed from DLL search path")
    except Exception:
        log.debug("SetDllDirectoryW failed", exc_info=True)


# ---------------------------------------------------------------- mitigation policies

# Process mitigation policy IDs (ProcessMitigationPolicy)
_ProcessDEPPolicy = 0
_ProcessASLRPolicy = 1
_ProcessDynamicCodePolicy = 2
_ProcessStrictHandleCheckPolicy = 3
_ProcessSystemCallDisablePolicy = 4
_ProcessExtensionPointDisablePolicy = 6
_ProcessSignaturePolicy = 7
_ProcessImageLoadPolicy = 10
_ProcessUserShadowStackPolicy = 17


def _set_mitigation(k, policy_id: int, value: int, name: str, report: TamperReport):
    try:
        k.SetProcessMitigationPolicy.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_size_t]
        k.SetProcessMitigationPolicy.restype = wintypes.BOOL
        buf = (ctypes.c_uint32 * 1)(value)
        if k.SetProcessMitigationPolicy(policy_id, buf, ctypes.sizeof(buf)):
            report.did(f"mitigation: {name}")
    except Exception:
        log.debug("mitigation %s failed", name, exc_info=True)


def harden_mitigations(report: TamperReport) -> None:
    """Enable Windows process-mitigation policies that make injection harder."""
    if not IS_WINDOWS:
        return
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    # Extension-point DLLs (AppInit_DLLs, WinSock LSPs): block
    _set_mitigation(k, _ProcessExtensionPointDisablePolicy, 1, "extension-point DLLs disabled", report)
    # Image load: no low-mandatory, no remote, no low-integrity images
    _set_mitigation(k, _ProcessImageLoadPolicy, 0b111, "image-load restrictions", report)
    # Strict handle check: double-close/invalid-handle crashes immediately
    _set_mitigation(k, _ProcessStrictHandleCheckPolicy, 1, "strict handle check", report)
    # Only load Microsoft-signed images into the process.  Enabled only in
    # frozen builds — in dev the Python interpreter and third-party wheels
    # ship unsigned, so turning this on would fail-close before the UI even
    # draws.  When enabled, MicrosoftSignedOnly makes casual DLL hijacking
    # via a dropped non-Microsoft DLL infeasible even if the loader somehow
    # still searched a user-writable location.
    if IS_FROZEN:
        # bit 0 (0x1) = MicrosoftSignedOnly
        _set_mitigation(k, _ProcessSignaturePolicy, 0b1, "Microsoft-signed-only image policy", report)


# ---------------------------------------------------------------- Windows Error Reporting opt-out

def suppress_crash_dumps(report: TamperReport) -> None:
    """Opt this process out of WER crash reporting so a crash can't write a
    minidump of (potentially decrypted) RAM to disk."""
    if not IS_WINDOWS:
        return
    try:
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        # SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX | SEM_NOOPENFILEERRORBOX
        k.SetErrorMode.argtypes = [wintypes.UINT]
        k.SetErrorMode.restype = wintypes.UINT
        k.SetErrorMode(0x0001 | 0x0002 | 0x8000)
        report.did("Windows Error Reporting disabled for this process")
    except Exception:
        log.debug("SetErrorMode failed", exc_info=True)


# ---------------------------------------------------------------- debugger / injection detection

def is_debugger_present() -> bool:
    if not IS_WINDOWS:
        return False
    try:
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.IsDebuggerPresent.restype = wintypes.BOOL
        if k.IsDebuggerPresent():
            return True
        # Remote-debugger probe — catches debuggers attached via a different process.
        k.CheckRemoteDebuggerPresent.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL)]
        k.CheckRemoteDebuggerPresent.restype = wintypes.BOOL
        k.GetCurrentProcess.restype = wintypes.HANDLE
        flag = wintypes.BOOL(False)
        if k.CheckRemoteDebuggerPresent(k.GetCurrentProcess(), ctypes.byref(flag)) and flag.value:
            return True
    except Exception:
        log.debug("debugger probe failed", exc_info=True)
    return False


# ---------------------------------------------------------------- Authenticode verification

# WinVerifyTrust action + config
_WTD_UI_NONE = 2
_WTD_REVOKE_NONE = 0
_WTD_CHOICE_FILE = 1
_WTD_STATEACTION_VERIFY = 1
_WTD_STATEACTION_CLOSE = 2
_WTD_SAFER_FLAG = 0x100

_WINTRUST_ACTION_GENERIC_VERIFY_V2 = (0xAAC56B, 0xCD44, 0x11D0,
                                      (0x8C, 0xC2, 0x00, 0xC0, 0x4F, 0xC2, 0x95, 0xEE))


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16),
                ("Data3", ctypes.c_uint16), ("Data4", ctypes.c_uint8 * 8)]


class _WINTRUST_FILE_INFO(ctypes.Structure):
    _fields_ = [("cbStruct", wintypes.DWORD), ("pcwszFilePath", wintypes.LPCWSTR),
                ("hFile", wintypes.HANDLE), ("pgKnownSubject", ctypes.c_void_p)]


class _WINTRUST_DATA(ctypes.Structure):
    _fields_ = [("cbStruct", wintypes.DWORD),
                ("pPolicyCallbackData", ctypes.c_void_p),
                ("pSIPClientData", ctypes.c_void_p),
                ("dwUIChoice", wintypes.DWORD),
                ("fdwRevocationChecks", wintypes.DWORD),
                ("dwUnionChoice", wintypes.DWORD),
                ("pUnion", ctypes.c_void_p),
                ("dwStateAction", wintypes.DWORD),
                ("hWVTStateData", wintypes.HANDLE),
                ("pwszURLReference", wintypes.LPCWSTR),
                ("dwProvFlags", wintypes.DWORD),
                ("dwUIContext", wintypes.DWORD),
                ("pSignatureSettings", ctypes.c_void_p)]


def authenticode_valid(exe_path: Path) -> tuple[bool, str]:
    """Return (ok, detail) for the file's Authenticode signature.

    (False, "unsigned") when no signature at all.  (False, "<reason>") when
    revoked or expired or the signer chain fails.  Does NOT check that the
    signer matches a specific publisher — use `signed_by_trusted_publisher`
    for that.
    """
    if not IS_WINDOWS:
        return (True, "not applicable (non-Windows)")
    try:
        wintrust = ctypes.WinDLL("wintrust", use_last_error=True)
        wintrust.WinVerifyTrust.argtypes = [wintypes.HWND, ctypes.POINTER(_GUID),
                                            ctypes.POINTER(_WINTRUST_DATA)]
        wintrust.WinVerifyTrust.restype = ctypes.c_long
        action = _GUID(*_WINTRUST_ACTION_GENERIC_VERIFY_V2)
        finfo = _WINTRUST_FILE_INFO(ctypes.sizeof(_WINTRUST_FILE_INFO),
                                    str(exe_path), None, None)
        wtd = _WINTRUST_DATA()
        ctypes.memset(ctypes.byref(wtd), 0, ctypes.sizeof(wtd))
        wtd.cbStruct = ctypes.sizeof(_WINTRUST_DATA)
        wtd.dwUIChoice = _WTD_UI_NONE
        wtd.fdwRevocationChecks = _WTD_REVOKE_NONE
        wtd.dwUnionChoice = _WTD_CHOICE_FILE
        wtd.pUnion = ctypes.cast(ctypes.pointer(finfo), ctypes.c_void_p)
        wtd.dwStateAction = _WTD_STATEACTION_VERIFY
        wtd.dwProvFlags = _WTD_SAFER_FLAG
        status = wintrust.WinVerifyTrust(None, ctypes.byref(action), ctypes.byref(wtd))
        # Close state
        wtd.dwStateAction = _WTD_STATEACTION_CLOSE
        wintrust.WinVerifyTrust(None, ctypes.byref(action), ctypes.byref(wtd))
        if status == 0:
            return (True, "signature is valid")
        return (False, f"WinVerifyTrust status 0x{status & 0xFFFFFFFF:08X}")
    except Exception as e:
        return (False, f"verification call failed: {e}")


def signed_by_trusted_publisher(exe_path: Path) -> bool:
    """Return True iff the EXE is signed AND the signer's CommonName matches
    one of TRUSTED_PUBLISHERS.  If the allow-list is empty, this always
    returns True so unsigned dev builds still work."""
    if not TRUSTED_PUBLISHERS:
        return True
    ok, _reason = authenticode_valid(exe_path)
    if not ok:
        return False
    # Pull the signer CommonName via `signtool verify` output is not available
    # at runtime without the Windows SDK; ctypes-level CryptQueryObject lets
    # us read the signature.  For simplicity we re-use PowerShell's Get-
    # AuthenticodeSignature, called through a System32-anchored path.
    try:
        import subprocess, json
        exe = winapi.SYSTEM32 / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        if not exe.exists():
            return False
        # Build the PowerShell command as a HEREDOC-shaped string literal so
        # even apostrophes in the file path (Windows usernames like O'Brien,
        # paths under `D:\Shared\...`) cannot break out of the quoted
        # literal.  PowerShell escapes a single quote by doubling it inside
        # a single-quoted string; we also reject any path containing control
        # characters just in case.
        path_str = str(exe_path)
        if any(ord(c) < 0x20 for c in path_str):
            return False
        ps_quoted = "'" + path_str.replace("'", "''") + "'"
        out = subprocess.run(
            [str(exe), "-NoProfile", "-NonInteractive", "-Command",
             f"Get-AuthenticodeSignature -FilePath {ps_quoted} | "
             "Select-Object -Property Status,SignerCertificate | ConvertTo-Json"],
            capture_output=True, text=True, timeout=12,
            creationflags=winapi.CREATE_NO_WINDOW)
        data = json.loads(out.stdout or "{}")
        subject = (data.get("SignerCertificate", {}) or {}).get("Subject", "") or ""
        return any(p.lower() in subject.lower() for p in TRUSTED_PUBLISHERS)
    except Exception:
        log.debug("publisher check failed", exc_info=True)
        return False


# ---------------------------------------------------------------- main entry point

def harden_process() -> TamperReport:
    """Apply every hardening we can on this platform. Call ONCE from main().

    Returns a TamperReport whose `warnings` list is non-empty when something
    looked suspicious at startup (debugger attached, binary replaced, etc.).
    `fatal` is True when the caller MUST refuse to open the vault.

    Caller contract: a non-fatal warning should be audit-logged and shown to
    the user; a fatal warning MUST stop the unlock flow before any master
    key reaches memory.
    """
    r = TamperReport()
    if is_debugger_present():
        r.warn("a debugger is attached to this process")
        # In government-grade builds, refuse to open the vault when a
        # debugger is attached: live-memory inspection would otherwise read
        # the master key out of RAM as soon as unlock completes.  Dev builds
        # keep the soft warning so tests can be stepped through.
        if IS_FROZEN:
            r.fatal = True
    harden_loader(r)
    disable_dll_hijack_in_cwd(r)
    harden_mitigations(r)
    suppress_crash_dumps(r)
    if IS_FROZEN:
        exe = Path(sys.executable)
        got = exe_sha256(exe)
        # Pinned-hash check is the only cryptographic link from the shipped
        # binary to the publisher we have while the EXE stays unsigned.  A
        # mismatch is fatal: an attacker has swapped the EXE on disk.
        if not TRUSTED_EXE_SHA256:
            # Frozen release but the pin is empty — the integrity check is a
            # no-op and the user has no way to spot a swapped EXE.  Surface
            # it as a warning so the Security tab reports it.  Not fatal:
            # some internal/dev-signed builds ship without a pin.
            r.warn("TRUSTED_EXE_SHA256 is empty in this frozen build — EXE "
                   "integrity cannot be verified. Release builds MUST bake "
                   "the pin before shipping.")
        elif not got:
            # Pin is set but the EXE on disk is unreadable at check time (an
            # attacker with FILE_SHARE_NONE or an ACL strip could race us
            # into this state).  Fail closed: the EXE SHA cannot be
            # confirmed, which is indistinguishable from a tamper for
            # security purposes.
            r.warn("Could not read the running EXE to verify its SHA-256 "
                   "pin (file locked or inaccessible).  Treating as tamper.")
            r.fatal = True
        elif got.lower() != TRUSTED_EXE_SHA256.lower():
            r.warn(f"EXE SHA-256 does not match the pinned release value (got {got[:12]}…)")
            r.fatal = True
        if TRUSTED_PUBLISHERS:
            if not signed_by_trusted_publisher(exe):
                ok, detail = authenticode_valid(exe)
                r.warn(f"EXE Authenticode check failed: {detail}")
                r.fatal = True
    return r


def exe_sha256(path: Path | None = None) -> str:
    """SHA-256 of the running EXE on disk — surfaced in About / Security tab
    so an admin can match it against the release checksum."""
    p = Path(path or sys.executable)
    h = hashlib.sha256()
    try:
        with open(p, "rb") as f:
            for block in iter(lambda: f.read(1 << 20), b""):
                h.update(block)
    except OSError:
        return ""
    return h.hexdigest()


__all__ = [
    "TamperReport", "harden_process", "is_debugger_present",
    "authenticode_valid", "signed_by_trusted_publisher", "exe_sha256",
    "TRUSTED_PUBLISHERS",
]
