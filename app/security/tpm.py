"""TPM (Trusted Platform Module) binding for the vault.

Uses the Windows CNG NCrypt API with the "Microsoft Platform Crypto Provider"
to create a persistent RSA-2048 key whose private part lives inside the TPM
chip and can NEVER be exported. We ask the TPM to decrypt a wrapped secret
on our behalf; the secret is mixed into the vault's protector so that even a
full-disk copy of the recordings + the Windows user's DPAPI key is useless
without this specific PC's TPM.

Threat covered:
  * Attacker extracts the vault folder AND the user's DPAPI master key
    (e.g. offline attack on a stolen SSD plus Windows password reset).
  * Attacker copies the whole \\Users\\<me> profile to another machine.

Threat NOT covered (recovery key still required):
  * The TPM is cleared, the motherboard changes, or Windows is reinstalled.
    In those cases unsealing fails loudly; the user restores from recovery.

API
    is_available()                → True if a TPM-backed key could be minted
    get_or_create_binding(name)   → bytes (32 B) deterministic per machine
    delete_binding(name)          → remove the persistent key

All ctypes calls go through ncrypt.dll which ships with Windows 8+.
"""
from __future__ import annotations

import ctypes
import logging
import os
import secrets
from ctypes import wintypes
from pathlib import Path

from . import winapi

log = logging.getLogger(__name__)


IS_WINDOWS = winapi.IS_WINDOWS
_MS_PLATFORM_CRYPTO_PROVIDER = "Microsoft Platform Crypto Provider"
_DEFAULT_KEY_NAME = "MeetingRecorder.VaultSeal.v1"

# NCrypt status codes (NTSTATUS-shaped)
_ERROR_SUCCESS = 0
_NTE_EXISTS = 0x8009000F
_NTE_BAD_KEYSET = 0x80090016
_NTE_NO_KEY = 0x8009000D
_NTE_BAD_KEY_STATE = 0x8009000B

# NCrypt flags
_NCRYPT_MACHINE_KEY_FLAG = 0x00000020   # not needed for per-user, kept for reference
_NCRYPT_OVERWRITE_KEY_FLAG = 0x00000080
_BCRYPT_PAD_OAEP = 0x00000004
_NCRYPT_LENGTH_PROPERTY = "Length"
_NCRYPT_EXPORT_POLICY_PROPERTY = "Export Policy"
_BCRYPT_RSAPUBLIC_BLOB = "RSAPUBLICBLOB"
_BCRYPT_RSAPUBLIC_MAGIC = 0x31415352   # "RSA1"

if IS_WINDOWS:
    _ncrypt = ctypes.WinDLL("ncrypt", use_last_error=True)
    _bcrypt = ctypes.WinDLL("bcrypt", use_last_error=True)

    _ncrypt.NCryptOpenStorageProvider.argtypes = [
        ctypes.POINTER(ctypes.c_void_p), wintypes.LPCWSTR, wintypes.DWORD]
    _ncrypt.NCryptOpenStorageProvider.restype = wintypes.DWORD

    _ncrypt.NCryptOpenKey.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p),
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
    _ncrypt.NCryptOpenKey.restype = wintypes.DWORD

    _ncrypt.NCryptCreatePersistedKey.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p),
        wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
    _ncrypt.NCryptCreatePersistedKey.restype = wintypes.DWORD

    _ncrypt.NCryptSetProperty.argtypes = [
        ctypes.c_void_p, wintypes.LPCWSTR, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD]
    _ncrypt.NCryptSetProperty.restype = wintypes.DWORD

    _ncrypt.NCryptFinalizeKey.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    _ncrypt.NCryptFinalizeKey.restype = wintypes.DWORD

    _ncrypt.NCryptEncrypt.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD,
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD), wintypes.DWORD]
    _ncrypt.NCryptEncrypt.restype = wintypes.DWORD

    _ncrypt.NCryptDecrypt.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD,
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD), wintypes.DWORD]
    _ncrypt.NCryptDecrypt.restype = wintypes.DWORD

    _ncrypt.NCryptDeleteKey.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    _ncrypt.NCryptDeleteKey.restype = wintypes.DWORD

    _ncrypt.NCryptExportKey.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p, wintypes.LPCWSTR, ctypes.c_void_p,
        ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.DWORD]
    _ncrypt.NCryptExportKey.restype = wintypes.DWORD

    _ncrypt.NCryptFreeObject.argtypes = [ctypes.c_void_p]
    _ncrypt.NCryptFreeObject.restype = wintypes.DWORD

    class _BCRYPT_OAEP_PADDING_INFO(ctypes.Structure):
        _fields_ = [
            ("pszAlgId", wintypes.LPCWSTR),
            ("pbLabel", ctypes.c_void_p),
            ("cbLabel", wintypes.DWORD),
        ]


class TpmUnavailable(Exception):
    """TPM provider could not be opened on this machine."""


class TpmError(Exception):
    """A TPM call failed unexpectedly (I/O-level problem, not 'absent')."""


def _fail(status: int, where: str) -> None:
    raise TpmError(f"{where} failed with NCrypt status 0x{status & 0xFFFFFFFF:08X}")


def _open_provider():
    if not IS_WINDOWS:
        raise TpmUnavailable("TPM provider is Windows-only")
    h = ctypes.c_void_p()
    status = _ncrypt.NCryptOpenStorageProvider(ctypes.byref(h), _MS_PLATFORM_CRYPTO_PROVIDER, 0)
    if status != _ERROR_SUCCESS or not h.value:
        raise TpmUnavailable(f"Platform Crypto Provider unavailable (0x{status & 0xFFFFFFFF:08X})")
    return h


def _open_or_create_key(provider, name: str):
    """Return an opened persisted TPM-backed RSA key handle (non-exportable).

    Opens the existing key if one is persisted under `name`; otherwise mints
    a fresh 2048-bit RSA key in the TPM and persists it with the same name.
    """
    h = ctypes.c_void_p()
    status = _ncrypt.NCryptOpenKey(provider, ctypes.byref(h), name, 0, 0)
    if status == _ERROR_SUCCESS and h.value:
        return h
    if (status & 0xFFFFFFFF) not in (_NTE_BAD_KEYSET, _NTE_NO_KEY):
        _fail(status, "NCryptOpenKey")
    # Create — RSA 2048, non-exportable.
    status = _ncrypt.NCryptCreatePersistedKey(provider, ctypes.byref(h), "RSA", name, 0, 0)
    if status != _ERROR_SUCCESS or not h.value:
        _fail(status, "NCryptCreatePersistedKey")
    length = wintypes.DWORD(2048)
    status = _ncrypt.NCryptSetProperty(
        h, _NCRYPT_LENGTH_PROPERTY,
        ctypes.cast(ctypes.byref(length), ctypes.c_void_p),
        ctypes.sizeof(length), 0)
    if status != _ERROR_SUCCESS:
        _fail(status, "NCryptSetProperty(Length)")
    # NCRYPT_ALLOW_EXPORT_FLAG=1 / PLAINTEXT_EXPORT=2. 0 = NON-EXPORTABLE.
    export_policy = wintypes.DWORD(0)
    status = _ncrypt.NCryptSetProperty(
        h, _NCRYPT_EXPORT_POLICY_PROPERTY,
        ctypes.cast(ctypes.byref(export_policy), ctypes.c_void_p),
        ctypes.sizeof(export_policy), 0)
    if status != _ERROR_SUCCESS:
        _fail(status, "NCryptSetProperty(ExportPolicy)")
    status = _ncrypt.NCryptFinalizeKey(h, 0)
    if status != _ERROR_SUCCESS:
        _fail(status, "NCryptFinalizeKey")
    return h


def _encrypt(key_h, plaintext: bytes) -> bytes:
    pad = _BCRYPT_OAEP_PADDING_INFO("SHA256", None, 0)
    # First call sizes the output buffer.
    out_len = wintypes.DWORD(0)
    buf_in = ctypes.create_string_buffer(plaintext, len(plaintext))
    status = _ncrypt.NCryptEncrypt(
        key_h, ctypes.cast(buf_in, ctypes.c_void_p), len(plaintext),
        ctypes.byref(pad), None, 0, ctypes.byref(out_len), _BCRYPT_PAD_OAEP)
    if status != _ERROR_SUCCESS:
        _fail(status, "NCryptEncrypt(size)")
    out = ctypes.create_string_buffer(out_len.value)
    actual = wintypes.DWORD(0)
    status = _ncrypt.NCryptEncrypt(
        key_h, ctypes.cast(buf_in, ctypes.c_void_p), len(plaintext),
        ctypes.byref(pad), ctypes.cast(out, ctypes.c_void_p),
        out_len.value, ctypes.byref(actual), _BCRYPT_PAD_OAEP)
    if status != _ERROR_SUCCESS:
        _fail(status, "NCryptEncrypt")
    return out.raw[:actual.value]


def _decrypt(key_h, ciphertext: bytes) -> bytes:
    pad = _BCRYPT_OAEP_PADDING_INFO("SHA256", None, 0)
    out_len = wintypes.DWORD(0)
    buf_in = ctypes.create_string_buffer(ciphertext, len(ciphertext))
    status = _ncrypt.NCryptDecrypt(
        key_h, ctypes.cast(buf_in, ctypes.c_void_p), len(ciphertext),
        ctypes.byref(pad), None, 0, ctypes.byref(out_len), _BCRYPT_PAD_OAEP)
    if status != _ERROR_SUCCESS:
        _fail(status, "NCryptDecrypt(size)")
    out = ctypes.create_string_buffer(out_len.value)
    actual = wintypes.DWORD(0)
    status = _ncrypt.NCryptDecrypt(
        key_h, ctypes.cast(buf_in, ctypes.c_void_p), len(ciphertext),
        ctypes.byref(pad), ctypes.cast(out, ctypes.c_void_p),
        out_len.value, ctypes.byref(actual), _BCRYPT_PAD_OAEP)
    if status != _ERROR_SUCCESS:
        _fail(status, "NCryptDecrypt")
    return out.raw[:actual.value]


def _free(h):
    if h and h.value:
        try:
            _ncrypt.NCryptFreeObject(h)
        except Exception:
            pass


def _export_public_blob(key_h) -> bytes:
    """Export the RSA public half (NCryptExportKey, BCRYPT_RSAPUBLIC_BLOB).

    The blob starts with a BCRYPT_RSAKEY_BLOB header (magic, bit length,
    cbPublicExp, cbModulus, 0, 0) followed by exponent||modulus bytes. The
    private half is NOT exportable — the TPM refuses — and the public half
    is cryptographically bound to the private key the TPM holds.
    """
    size = wintypes.DWORD(0)
    status = _ncrypt.NCryptExportKey(
        key_h, None, _BCRYPT_RSAPUBLIC_BLOB, None, None, 0, ctypes.byref(size), 0)
    if status != _ERROR_SUCCESS or not size.value:
        _fail(status, "NCryptExportKey(size)")
    buf = ctypes.create_string_buffer(size.value)
    actual = wintypes.DWORD(0)
    status = _ncrypt.NCryptExportKey(
        key_h, None, _BCRYPT_RSAPUBLIC_BLOB, None,
        ctypes.cast(buf, ctypes.c_void_p), size.value, ctypes.byref(actual), 0)
    if status != _ERROR_SUCCESS:
        _fail(status, "NCryptExportKey")
    blob = buf.raw[:actual.value]
    # Sanity-check the magic so we never hash arbitrary bytes if NCrypt returns
    # an unexpected shape.
    if len(blob) < 24 or int.from_bytes(blob[:4], "little") != _BCRYPT_RSAPUBLIC_MAGIC:
        raise TpmError("TPM returned an unexpected public-key blob")
    return blob


def is_available() -> bool:
    """Return True if the Platform Crypto Provider can be opened on this PC.

    False on: non-Windows, VMs with no vTPM, machines where TPM is disabled
    in firmware, or a corrupted/claimed TPM.
    """
    if not IS_WINDOWS:
        return False
    try:
        h = _open_provider()
    except TpmUnavailable:
        return False
    except Exception:
        log.exception("TPM availability check failed")
        return False
    else:
        _free(h)
        return True


def _default_seal_path() -> Path:
    from .. import paths as _paths
    return _paths.TPM_SEAL_FILE


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    with open(tmp, "xb") as f:
        f.write(data)
        f.flush()
        try:
            os.fsync(f.fileno())
        except OSError:
            pass
    os.replace(tmp, path)


def _read_or_create_seal(key_h, seal_path: Path, force_fresh: bool = False) -> bytes:
    """Return the OAEP ciphertext of a per-machine random seed.

    Normal call: if the file exists, return its contents; otherwise mint a
    fresh 48-byte seed, OAEP-encrypt it with the TPM's public key, persist
    the ciphertext.  The *plaintext* seed never touches disk; recovering
    it from the ciphertext requires the TPM-held private key and cannot
    be done on any other machine.

    force_fresh=True: delete any existing seal and mint a brand-new one.
    The caller (enable_tpm) uses this to prevent a pre-plant attack where
    an attacker with early write access to DATA_DIR drops an OAEP ct of a
    seed THEY know (the TPM public key is readable off-box, so the
    attacker could OAEP-encrypt a chosen seed without the TPM).
    """
    if seal_path.exists() and not force_fresh:
        try:
            return seal_path.read_bytes()
        except OSError as e:
            raise TpmError(f"could not read TPM seal file: {e}") from e
    if seal_path.exists() and force_fresh:
        try:
            seal_path.unlink()
        except OSError:
            log.exception("could not remove existing TPM seal before refresh")
            raise TpmError("could not remove existing TPM seal before refresh")
    seed = secrets.token_bytes(48)
    ct = _encrypt(key_h, seed)
    try:
        _atomic_write_bytes(seal_path, ct)
    except OSError as e:
        raise TpmError(f"could not persist TPM seal file: {e}") from e
    # Scrub the plaintext seed out of our address space before returning.
    # `seed` is a bytes object (immutable), but we at least drop the
    # reference so the GC can reclaim it.
    seed = b""  # noqa: F841
    return ct


def get_or_create_binding(name: str = _DEFAULT_KEY_NAME, size: int = 32,
                           seal_path: Path | None = None,
                           force_fresh_seal: bool = False) -> bytes:
    """Return a per-machine secret of `size` bytes, truly TPM-bound.

    Binding derivation (v3 — bound to TPM-private decrypt, NOT public key):

        ct        = (first call)  OAEP-encrypt(TPM.pub, random 48-byte seed)
                                  → persisted at `seal_path`
                  = (later)       load ct from seal_path
        plaintext = NCryptDecrypt(ct)       # requires THIS TPM's private key
        binding   = HKDF-SHA256(ikm=plaintext,
                                salt=b"mr-tpm-seal-v3",
                                info=b"mr/tpm/binding/v3",
                                length=size)

    What the attacker gets by stealing the disk:
        * `ct`         = opaque RSA-OAEP ciphertext (no information leak)
        * TPM pub key  = readable off-box (PCPKSP TPMKEY files + DPAPI reset)

    What they can NOT get: the TPM private key, which never leaves the chip.
    Without that private key, decrypting `ct` is as hard as breaking RSA-2048
    with the given oracle, i.e. computationally infeasible.

    Prior versions:
        v1  —  HKDF over compile-time constants. Reproducible from source.
        v2  —  HKDF keyed by TPM's exported RSA public blob.  The blob is
               also readable off-box, so the binding was still reproducible
               on a stolen disk.  v2 bindings are no longer returned from
               here; callers must migrate v2 vaults to v3.

    The returned bytes are suitable only as additional entropy mixed into
    the vault KEK — do NOT use them directly as a key.
    """
    if not IS_WINDOWS:
        raise TpmUnavailable("TPM is Windows-only")
    if size < 16 or size > 64:
        raise ValueError("size must be 16..64 bytes")
    seal_path = Path(seal_path) if seal_path is not None else _default_seal_path()
    provider = None
    key = None
    try:
        provider = _open_provider()
        key = _open_or_create_key(provider, name)
        ct = _read_or_create_seal(key, seal_path, force_fresh=force_fresh_seal)
        # The crucial step: the plaintext seed can only be recovered inside
        # the TPM — no code path, on any other machine, can reproduce it.
        plaintext = _decrypt(key, ct)
        if len(plaintext) < 32:
            raise TpmError("TPM-sealed seed is too short")
        from . import crypto as _crypto
        binding = _crypto.hkdf_extract_expand(
            ikm=plaintext,
            salt=b"mr-tpm-seal-v3",
            info=b"mr/tpm/binding/v3",
            length=size,
        )
        return binding
    finally:
        _free(key)
        _free(provider)


def legacy_v2_binding(name: str = _DEFAULT_KEY_NAME, size: int = 32) -> bytes:
    """Reconstruct the pass-1 v2 binding (public-key derived).

    Only used to UNWRAP MRK3 vaults so they can be re-sealed to MRK4.  Never
    used to protect new data.  Fails loudly when the TPM is unavailable —
    the old binding genuinely needed the TPM key to exist, even if the
    binding itself was derivable from the exported public half.
    """
    if not IS_WINDOWS:
        raise TpmUnavailable("TPM is Windows-only")
    if size < 16 or size > 64:
        raise ValueError("size must be 16..64 bytes")
    provider = None
    key = None
    try:
        provider = _open_provider()
        key = _open_or_create_key(provider, name)
        pub_blob = _export_public_blob(key)
        import hashlib
        from . import crypto as _crypto
        ikm = hashlib.sha256(b"MR/TPM/pubv2:" + name.encode("utf-8") + b"|" + pub_blob).digest()
        return _crypto.hkdf_extract_expand(
            ikm, salt=pub_blob, info=b"mr/tpm/binding/v2", length=size)
    finally:
        _free(key)
        _free(provider)


def delete_seal(seal_path: Path | None = None) -> bool:
    """Delete the TPM seal file. Returns True iff a file was removed.

    Call this from disable_tpm (together with delete_binding) so a later
    re-enable mints a fresh seed instead of resurrecting the old binding.
    """
    seal_path = Path(seal_path) if seal_path is not None else _default_seal_path()
    try:
        seal_path.unlink()
        return True
    except FileNotFoundError:
        return False
    except OSError:
        log.exception("could not delete TPM seal file")
        return False


def public_fingerprint(name: str = _DEFAULT_KEY_NAME) -> str | None:
    """Short, user-visible fingerprint of the TPM-held RSA public key.

    Surfaced on the Security tab so an admin can check that re-sealing
    actually used the same TPM key (same chip, same machine)."""
    if not IS_WINDOWS:
        return None
    provider = None
    key = None
    try:
        provider = _open_provider()
        key = _open_or_create_key(provider, name)
        pub_blob = _export_public_blob(key)
        import hashlib
        fp = hashlib.sha256(pub_blob).hexdigest()[:16].upper()
        return "-".join(fp[i:i + 4] for i in range(0, 16, 4))
    except (TpmUnavailable, TpmError):
        return None
    finally:
        _free(key)
        _free(provider)


def delete_binding(name: str = _DEFAULT_KEY_NAME) -> bool:
    """Remove the persisted TPM key. Returns True if the key was removed."""
    if not IS_WINDOWS:
        return False
    provider = None
    key = None
    try:
        provider = _open_provider()
        key = ctypes.c_void_p()
        status = _ncrypt.NCryptOpenKey(provider, ctypes.byref(key), name, 0, 0)
        if (status & 0xFFFFFFFF) in (_NTE_BAD_KEYSET, _NTE_NO_KEY):
            return False
        if status != _ERROR_SUCCESS:
            _fail(status, "NCryptOpenKey(for delete)")
        status = _ncrypt.NCryptDeleteKey(key, 0)
        key = None  # NCryptDeleteKey frees the handle on success
        if status != _ERROR_SUCCESS:
            _fail(status, "NCryptDeleteKey")
        return True
    except TpmUnavailable:
        return False
    finally:
        _free(key)
        _free(provider)


__all__ = ["TpmUnavailable", "TpmError",
           "is_available", "get_or_create_binding", "legacy_v2_binding",
           "public_fingerprint", "delete_binding", "delete_seal"]
