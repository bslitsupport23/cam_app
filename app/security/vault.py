"""Key vault: master key, PIN, lockout and recovery key.

Key hierarchy
    master key (256-bit random)  -- stored in vault.key, encrypted by Windows
                                     DPAPI for the current Windows user
      |- KEK       wraps the per-file data key of every encrypted file
      |- state     encrypts state.mrs (PIN hash, lockout counter, audit anchor)
      |- audit     HMAC key for the hash-chained audit log
      |- settings  HMAC key that detects edits to settings.json
      '- fp        public fingerprint shown in the UI / recovery file

What the PIN is (and is not): the PIN gates the app's UI. The master key has
to be usable without the PIN so that background auto-recording keeps working
while the app is locked. Protection of files at rest comes from AES + DPAPI:
copied files, a stolen disk or another Windows account cannot read them.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.exceptions import InvalidTag

from . import crypto, winapi

# Key-file magic:
#   MRK1  master key wrapped with DPAPI only (current-user)
#   MRK2  LEGACY TPM wrap, v1 binding (broken: hashed public constants only).
#         Auto-migrated to MRK4 on next unlock if the TPM is reachable.
#   MRK3  LEGACY TPM wrap, v2 binding (hashed TPM-exported RSA PUBLIC blob).
#         Also auto-migrated to MRK4: the public blob is readable off-box
#         from PCPKSP TPMKEY files, so v2 did not actually require the TPM
#         for decrypt, only for its presence. Use MRK4 for new vaults.
#   MRK4  Current TPM sealing. Binding = HKDF(NCryptDecrypt(persisted OAEP
#         ciphertext of a random seed)), which genuinely requires this TPM's
#         private key to compute. See tpm.get_or_create_binding docstring.
KEY_MAGIC = b"MRK1"
KEY_MAGIC_TPM_V1 = b"MRK2"  # retained ONLY for migration
KEY_MAGIC_TPM_V2 = b"MRK3"  # retained ONLY for migration
KEY_MAGIC_TPM = b"MRK4"
_DPAPI_ENTROPY = b"MeetingRecorder/vault/v1"
_TPM_AAD_V1 = b"MR-TPM-wrap-v1"
_TPM_AAD_V2 = b"MR-TPM-wrap-v2"
_TPM_AAD = b"MR-TPM-wrap-v3"
FREE_ATTEMPTS = 5
MAX_LOCKOUT = 3600
PIN_MIN, PIN_MAX = 6, 12
_SCRYPT = dict(n=2 ** 15, r=8, p=1)


class VaultError(Exception):
    pass


class KeyUnavailable(VaultError):
    """vault.key exists but cannot be decrypted on this Windows account."""


class StateMissing(VaultError):
    """state.mrs was deleted, damaged, or rolled back to an older copy."""


class RollbackCounter:
    """Monotonic generation number kept OUTSIDE the state file (HKCU registry,
    DPAPI-protected and HMAC-bound) so that restoring an old state.mrs - to
    reset the PIN lockout or roll back the audit anchor - is detected."""

    def __init__(self, protector, fallback_file: Path):
        self.protector = protector
        self.file = fallback_file
        self.key: bytes | None = None

    def _mac(self, gen: int) -> bytes:
        return hmac.new(self.key, b"gen" + gen.to_bytes(8, "big"), hashlib.sha256).digest()

    def _read_raw(self) -> bytes | None:
        if winapi.IS_WINDOWS:
            import winreg
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\MeetingRecorder") as k:
                    return bytes(winreg.QueryValueEx(k, "StateGen")[0])
            except OSError:
                return None
        return self.file.read_bytes() if self.file.exists() else None

    def _write_raw(self, blob: bytes):
        if winapi.IS_WINDOWS:
            import winreg
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\MeetingRecorder") as k:
                winreg.SetValueEx(k, "StateGen", 0, winreg.REG_BINARY, blob)
        else:
            _atomic_write(self.file, blob)

    def get(self) -> int | None:
        """Return the stored generation, or None IFF the counter was never
        set (fresh install).  Raises StateMissing when the counter is
        present but unreadable / corrupted — that's indistinguishable from
        an attacker having poisoned it to turn rollback detection off.
        """
        raw = self._read_raw()
        if not raw:
            return None
        try:
            data = self.protector.unprotect(raw)
        except Exception as e:
            raise StateMissing(
                "rollback counter is unreadable (DPAPI unprotect failed) — "
                "treating as tampered"
            ) from e
        if len(data) < 8 + 32:
            raise StateMissing("rollback counter payload is truncated")
        gen = int.from_bytes(data[:8], "big")
        if not hmac.compare_digest(data[8:], self._mac(gen)):
            raise StateMissing("rollback counter MAC does not match (tampered)")
        return gen

    def set(self, gen: int):
        self._write_raw(self.protector.protect(gen.to_bytes(8, "big") + self._mac(gen)))


# ------------------------------------------------------------ protectors

class DPAPIProtector:
    name = "Windows DPAPI (current user)"

    def protect(self, data: bytes) -> bytes:
        return winapi.dpapi_protect(data, _DPAPI_ENTROPY)

    def unprotect(self, data: bytes) -> bytes:
        return winapi.dpapi_unprotect(data, _DPAPI_ENTROPY)


class TpmDpapiProtector:
    """Extra defence-in-depth layer: AES-GCM wrap keyed by a TPM-bound secret.

    Wraps the DPAPI output so that an attacker who:
      - copies the whole user profile to another PC, or
      - resets the Windows password and reads DPAPI blobs
    still cannot unwrap the master key: the AES key comes from the TPM, whose
    private part never leaves this physical machine's chip.

    If the TPM is cleared / motherboard changes / machine is re-imaged, the
    unseal fails loudly and the user must restore from recovery key.
    """
    name = "TPM-sealed + Windows DPAPI"

    def __init__(self, inner, tpm_binding: bytes, aad: bytes = _TPM_AAD):
        self.inner = inner
        if len(tpm_binding) < 32:
            raise VaultError("TPM binding too short")
        # info string is versioned so v1/v2/v3 bindings derive different wrap
        # keys even if they ever accidentally produced the same 32 bytes.
        if aad == _TPM_AAD:
            info = b"mr/tpm-wrap/v3"
        elif aad == _TPM_AAD_V2:
            info = b"mr/tpm-wrap/v2"
        else:
            info = b"mr/tpm-wrap/v1"
        self._key = crypto.hkdf(tpm_binding, info, 32)
        self._aad = aad

    def protect(self, data: bytes) -> bytes:
        inner = self.inner.protect(data)
        nonce = secrets.token_bytes(12)
        ct = AESGCM(self._key).encrypt(nonce, inner, self._aad)
        return nonce + ct

    def unprotect(self, data: bytes) -> bytes:
        if len(data) < 12 + 16:
            raise VaultError("TPM-sealed key payload is damaged")
        nonce, ct = data[:12], data[12:]
        try:
            inner = AESGCM(self._key).decrypt(nonce, ct, self._aad)
        except InvalidTag:
            raise KeyUnavailable(
                "TPM unseal failed — the TPM was cleared, the motherboard changed, or the "
                "system was re-imaged.  Restore from recovery key to re-establish access."
            ) from None
        return self.inner.unprotect(inner)


class InsecureTestProtector:
    """Plain storage. ONLY for the automated tests on non-Windows machines."""
    name = "INSECURE test protector"

    def __init__(self):
        if os.environ.get("MR_ALLOW_INSECURE_KEYSTORE") != "1":
            raise VaultError("insecure key storage is disabled")

    def protect(self, data: bytes) -> bytes:
        return data

    def unprotect(self, data: bytes) -> bytes:
        return data


def default_protector():
    if winapi.IS_WINDOWS:
        return DPAPIProtector()
    return InsecureTestProtector()


# ------------------------------------------------------------ helpers

def _scrypt(secret: str, salt: bytes, n=_SCRYPT["n"], r=_SCRYPT["r"], p=_SCRYPT["p"]) -> bytes:
    return hashlib.scrypt(secret.encode("utf-8"), salt=salt, n=n, r=r, p=p,
                          maxmem=256 * 1024 * 1024, dklen=32)


def _atomic_write(path: Path, data: bytes):
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    with open(tmp, "xb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def pin_problem(pin: str) -> str | None:
    """Return a human reason if the PIN is unacceptable, else None."""
    if not pin.isdigit():
        return "PIN must contain digits only."
    if not (PIN_MIN <= len(pin) <= PIN_MAX):
        return f"PIN must be {PIN_MIN}-{PIN_MAX} digits."
    if len(set(pin)) == 1:
        return "PIN cannot be one repeated digit."
    seq = "01234567890123456789"
    if pin in seq or pin in seq[::-1]:
        return "PIN cannot be a simple sequence."
    if pin in ("123123", "121212", "112233", "696969", "101010"):
        return "That PIN is too common."
    return None


def fingerprint_of(master: bytes) -> str:
    fp = hashlib.sha256(crypto.hkdf(master, b"mr/fp/v1")).hexdigest()[:16].upper()
    return "-".join(fp[i:i + 4] for i in range(0, 16, 4))


# ------------------------------------------------------------ vault

class Vault:
    def __init__(self, key_file: Path, state_file: Path, protector=None):
        self.key_file = Path(key_file)
        self.state_file = Path(state_file)
        self.protector = protector or default_protector()
        self._lock = threading.RLock()
        self._master: bytes | None = None
        self._state: dict | None = None
        self.counter = RollbackCounter(self.protector, self.state_file.with_name(".stategen"))
        # Staged events that AppState bridges into the audit log once it
        # exists; populated by open()'s migration branch on failure.
        self._tpm_migration_failure: str | None = None

    # ---- lifecycle
    def exists(self) -> bool:
        return self.key_file.exists()

    def create(self) -> None:
        if self.exists():
            raise VaultError("vault already exists")
        self._install_master(secrets.token_bytes(32))
        self._state = {"created": time.time(), "pin": None, "fails": 0, "lock_until": 0.0,
                       "anchor": None, "recovery_exported": False, "warnings": []}
        self._save_state()

    def _install_master(self, master: bytes):
        # Only the current, cryptographically-sound TPM magic (MRK3) is ever
        # written out.  MRK2 vaults get re-wrapped to MRK3 the first time
        # they unlock on this PC (see open()).
        magic = KEY_MAGIC_TPM if isinstance(self.protector, TpmDpapiProtector) else KEY_MAGIC
        blob = magic + self.protector.protect(master)
        self.key_file.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write(self.key_file, blob)
        self._set_master(master)

    @staticmethod
    def _legacy_tpm_binding_v1(name: str = "MeetingRecorder.VaultSeal.v1",
                                size: int = 32) -> bytes:
        """Reconstruct the (publicly computable) v1 binding so MRK2 vaults
        created by earlier releases can be unwrapped and re-sealed to MRK3.

        This value was derivable from source alone — using it here only
        re-does what any attacker could already do, and only locally.
        """
        label = b"MR/TPM/binding/v1:" + name.encode("utf-8")
        h = hashlib.sha256(b"MR/TPM/mix/v1:" + name.encode("utf-8") + b"|" + label).digest()
        return h[:size]

    def _set_master(self, master: bytes):
        self._master = master
        self.kek = crypto.hkdf(master, b"mr/kek/v1")
        self.state_key = crypto.hkdf(master, b"mr/state/v1")
        self.audit_key = crypto.hkdf(master, b"mr/audit/v1")
        self.settings_key = crypto.hkdf(master, b"mr/settings/v1")
        self.manifest_key = crypto.hkdf(master, b"mr/manifest/v1")
        self.mfa_key = crypto.hkdf(master, b"mr/mfa/v1")
        self.fingerprint = fingerprint_of(master)
        self.counter.key = crypto.hkdf(master, b"mr/rollback/v1")

    def open(self) -> None:
        """Decrypt the master key and load the state store."""
        with self._lock:
            try:
                blob = self.key_file.read_bytes()
            except OSError as e:
                raise VaultError(f"cannot read key file: {e}") from e
            magic = blob[:4]
            migrate_from_legacy = False
            migrate_reason = ""
            if magic == KEY_MAGIC_TPM:
                # TPM-sealed vault (v3 binding — requires NCryptDecrypt).
                from . import tpm as _tpm_mod
                try:
                    binding = _tpm_mod.get_or_create_binding()
                except _tpm_mod.TpmUnavailable as e:
                    raise KeyUnavailable(
                        "This vault is TPM-sealed but the TPM is unavailable on this PC "
                        f"({e}).  Restore from recovery key to recreate the vault here."
                    ) from None
                except _tpm_mod.TpmError as e:
                    raise KeyUnavailable(f"TPM error: {e}") from None
                base = self.protector
                if not isinstance(base, TpmDpapiProtector):
                    self.protector = TpmDpapiProtector(base, binding, aad=_TPM_AAD)
            elif magic in (KEY_MAGIC_TPM_V1, KEY_MAGIC_TPM_V2):
                # Legacy TPM wraps. Either way the outer secret was computable
                # off-box, so this offers no real sealing — we unwrap with the
                # appropriate legacy binding and immediately re-seal to MRK4
                # below.  Fetching the legacy binding still fails if the TPM
                # itself is unreachable, which is correct (the old scheme at
                # least required the key to exist).
                from . import tpm as _tpm_mod
                base = self.protector
                if isinstance(base, TpmDpapiProtector):
                    base = base.inner
                try:
                    if magic == KEY_MAGIC_TPM_V1:
                        legacy = Vault._legacy_tpm_binding_v1()
                        legacy_aad = _TPM_AAD_V1
                    else:
                        legacy = _tpm_mod.legacy_v2_binding()
                        legacy_aad = _TPM_AAD_V2
                except _tpm_mod.TpmUnavailable as e:
                    raise KeyUnavailable(
                        "This vault is TPM-sealed but the TPM is unavailable on this PC "
                        f"({e}).  Restore from recovery key to recreate the vault here."
                    ) from None
                except _tpm_mod.TpmError as e:
                    raise KeyUnavailable(f"TPM error: {e}") from None
                self.protector = TpmDpapiProtector(base, legacy, aad=legacy_aad)
                migrate_from_legacy = True
                migrate_reason = "MRK2→MRK4" if magic == KEY_MAGIC_TPM_V1 else "MRK3→MRK4"
            elif magic != KEY_MAGIC:
                raise KeyUnavailable("key file is damaged")
            else:
                # DPAPI-only vault; if a TPM-wrapped protector is accidentally
                # set, peel it off so unprotect() matches the on-disk layout.
                if isinstance(self.protector, TpmDpapiProtector):
                    self.protector = self.protector.inner
            try:
                master = self.protector.unprotect(blob[4:])
            except OSError as e:
                raise KeyUnavailable(
                    "The vault key cannot be opened with this Windows account "
                    f"(copied from another PC/user, or the Windows password was reset). [{e}]") from e
            if len(master) != 32:
                raise KeyUnavailable("key file is damaged")
            self._set_master(master)
            self._state = self._load_state()
            if migrate_from_legacy:
                # Re-wrap the master with the current TPM binding and rewrite
                # the key file atomically.  If this fails, the user is still
                # open (the unwrap worked) but the vault stays on the legacy
                # (publicly-computable) binding; we loudly refuse to pretend
                # the vault is sealed in that case — the UI must see the
                # warning + audit event so the admin can retry.
                try:
                    from . import tpm as _tpm_mod
                    # force_fresh_seal=True to break any pre-plant: we are
                    # migrating from a legacy wrap that the attacker may
                    # have partly controlled.
                    real = _tpm_mod.get_or_create_binding(force_fresh_seal=True)
                    inner = self.protector.inner if isinstance(self.protector, TpmDpapiProtector) else self.protector
                    self.protector = TpmDpapiProtector(inner, real, aad=_TPM_AAD)
                    self._install_master(master)
                    # Bind the fresh seal to this master.
                    try:
                        self._write_seal_mac()
                    except Exception:
                        __import__("logging").getLogger(__name__).exception(
                            "could not write TPM seal MAC after migration")
                    # Successful migration — clear any prior DEGRADED warning
                    # left over from an earlier failed attempt so the UI
                    # stops showing a stale "sealing is DEGRADED" banner
                    # after the vault is now genuinely MRK4-sealed.
                    prior = list(self._state.get("warnings", []) or [])
                    pruned = [w for w in prior if "TPM re-sealing failed" not in str(w)]
                    if len(pruned) != len(prior):
                        self._state["warnings"] = pruned
                        try:
                            self._save_state()
                        except Exception:
                            __import__("logging").getLogger(__name__).exception(
                                "could not persist cleared DEGRADED warning")
                    self._tpm_migration_failure = None
                except Exception:
                    __import__("logging").getLogger(__name__).exception(
                        "%s TPM migration failed; vault stays on legacy wrap this session",
                        migrate_reason)
                    warn = (f"TPM re-sealing failed ({migrate_reason}). The vault is "
                            "open but sealing is DEGRADED — anyone with a copy of the "
                            "key file could re-open it without this TPM. Open "
                            "Security → Re-enable TPM sealing to retry.")
                    if warn not in (self._state.get("warnings", []) or []):
                        self._state.setdefault("warnings", []).append(warn)
                    try:
                        self._save_state()
                    except Exception:
                        __import__("logging").getLogger(__name__).exception(
                            "could not persist TPM-migration warning")
                    # Mark for AppState to bridge into the audit log — the
                    # AuditLog is not yet constructed at vault.open() time,
                    # so we stage the event here and let AppState emit it.
                    self._tpm_migration_failure = migrate_reason

    @property
    def is_open(self) -> bool:
        return self._master is not None

    # ---- state store (encrypted + authenticated with the state key)
    def _load_state(self) -> dict:
        try:
            data = crypto.read_encrypted_file(self.state_file, self.state_key, "state")
            state = json.loads(data.decode("utf-8"))
        except (OSError, crypto.IntegrityError, ValueError):
            raise StateMissing("security state is missing or was tampered with") from None
        # counter.get() raises StateMissing on corrupted/truncated/MAC-fail
        # values (fail-closed), or returns None IFF nothing was ever written
        # (fresh install).  The None branch no longer disables the check: if
        # the state file claims a non-zero gen but no counter exists, that is
        # itself rollback evidence (the previous registry entry was wiped).
        expected = self.counter.get()
        state_gen = int(state.get("gen", 0))
        if expected is None:
            if state_gen > 0:
                raise StateMissing(
                    "security state has a generation counter but the rollback "
                    "registry entry is missing (counter was wiped — treating as rollback)")
        elif state_gen < expected:
            raise StateMissing("security state was replaced by an older copy (rollback)")
        return state

    def _save_state(self):
        with self._lock:
            # writes are atomic (temp file + replace), so no backup copy is kept -
            # a stale backup would be a way to roll the lockout counter back
            self._state["gen"] = int(self._state.get("gen", 0)) + 1
            data = json.dumps(self._state, sort_keys=True).encode("utf-8")
            crypto.write_encrypted_file(self.state_file, self.state_key, data, "state")
            try:
                self.counter.set(self._state["gen"])
            except Exception:
                # Counter write failure would silently decouple the registry
                # generation from the file generation — a later rollback to a
                # state between the stale counter value and current gen would
                # pass the check.  Record a warning AND re-flush the file so
                # the warning survives a crash before any further vault.set
                # call amortises it; subsequent rollbacks are still blocked
                # by state.mrs' own tamper detection.
                __import__("logging").getLogger(__name__).exception(
                    "rollback counter write failed — anti-rollback partially degraded")
                warn = ("The anti-rollback counter could not be written. Restart "
                        "the app and, if the problem persists, use "
                        "'Security → Rebuild rollback counter'.")
                # Dedup — otherwise every _save_state (triggered by PIN
                # verify, settings save, library save, etc.) under a
                # persistently-broken counter accumulates identical entries
                # until state.mrs grows large; and the 'Acknowledge
                # warnings' button (vault.set('warnings', [])) immediately
                # re-triggers _save_state, which re-appends the warning,
                # making the banner unclearable.
                existing = self._state.setdefault("warnings", [])
                if warn not in existing:
                    existing.append(warn)
                # Rewrite state.mrs so the warning is persisted immediately —
                # otherwise the user never sees the tamper banner if the
                # process dies before the next set().  We bump gen a second
                # time so the on-disk file remains strictly monotone.  If the
                # counter write still fails we swallow (we already have the
                # warning on disk; nothing more to do without looping).
                try:
                    self._state["gen"] = int(self._state["gen"]) + 1
                    data = json.dumps(self._state, sort_keys=True).encode("utf-8")
                    crypto.write_encrypted_file(self.state_file, self.state_key, data, "state")
                    try:
                        self.counter.set(self._state["gen"])
                    except Exception:
                        pass
                except Exception:
                    __import__("logging").getLogger(__name__).exception(
                        "could not persist rollback-counter warning")

    def reset_state_with_master(self):
        """After recovery: rebuild a fresh state store (PIN must be set again).

        counter.get() fails CLOSED (raises StateMissing) whenever the stored
        rollback blob was HMAC'd under a different master or DPAPI-wrapped
        under a different Windows account — both of which are the default
        for the restore-from-recovery flow.  We treat that as "no counter
        yet" so recovery never aborts here; the next _save_state() mints a
        fresh counter value under the new master's key.
        """
        with self._lock:
            try:
                prior = int(self.counter.get() or 0)
            except StateMissing:
                __import__("logging").getLogger(__name__).info(
                    "rollback counter was unreadable under the new master; "
                    "treating as fresh for recovery")
                prior = 0
            self._state = {"created": time.time(), "pin": None, "fails": 0, "lock_until": 0.0,
                           "anchor": None, "recovery_exported": True,
                           "gen": prior,
                           "warnings": ["Security state was rebuilt from the recovery key."]}
            self._save_state()

    def get(self, key, default=None):
        with self._lock:
            return (self._state or {}).get(key, default)

    def set(self, key, value):
        with self._lock:
            self._state[key] = value
            self._save_state()

    # ---- PIN
    @property
    def has_pin(self) -> bool:
        return bool(self.get("pin"))

    def set_pin(self, pin: str):
        problem = pin_problem(pin)
        if problem:
            raise VaultError(problem)
        salt = secrets.token_bytes(16)
        rec = {"salt": salt.hex(), "hash": _scrypt(pin, salt).hex(), **_SCRYPT}
        with self._lock:
            self._state["pin"] = rec
            self._state["fails"] = 0
            self._state["lock_until"] = 0.0
            self._save_state()

    def lockout_remaining(self) -> float:
        return max(0.0, float(self.get("lock_until", 0.0)) - time.time())

    def verify_pin(self, pin: str) -> tuple[bool, str]:
        with self._lock:
            rec = self._state.get("pin")
            if not rec:
                return False, "No PIN is set."
            wait = self.lockout_remaining()
            if wait > 0:
                return False, f"Locked out. Try again in {int(wait) + 1} s."
            calc = _scrypt(pin, bytes.fromhex(rec["salt"]), rec["n"], rec["r"], rec["p"])
            if hmac.compare_digest(calc.hex(), rec["hash"]):
                self._state["fails"] = 0
                self._state["lock_until"] = 0.0
                self._save_state()
                return True, "ok"
            fails = int(self._state.get("fails", 0)) + 1
            self._state["fails"] = fails
            msg = "Wrong PIN."
            if fails >= FREE_ATTEMPTS:
                delay = min(MAX_LOCKOUT, 30 * 2 ** (fails - FREE_ATTEMPTS))
                self._state["lock_until"] = time.time() + delay
                msg = f"Wrong PIN. Locked for {delay} s."
            else:
                msg = f"Wrong PIN. {FREE_ATTEMPTS - fails} attempt(s) left before lockout."
            self._save_state()
            return False, msg

    @property
    def failed_attempts(self) -> int:
        return int(self.get("fails", 0))

    # ---- recovery key
    def export_recovery(self, path: Path, passphrase: str):
        if len(passphrase) < 12:
            raise VaultError("Recovery passphrase must be at least 12 characters.")
        salt = secrets.token_bytes(16)
        nonce = secrets.token_bytes(12)
        k = _scrypt(passphrase, salt, n=2 ** 17, r=8, p=1)
        ct = AESGCM(k).encrypt(nonce, self._master, b"MR-recovery-v1")
        doc = {"format": "MeetingRecorder recovery key v1", "fingerprint": self.fingerprint,
               "kdf": {"name": "scrypt", "n": 2 ** 17, "r": 8, "p": 1, "salt": salt.hex()},
               "nonce": nonce.hex(), "ciphertext": base64.b64encode(ct).decode("ascii"),
               "created": time.strftime("%Y-%m-%d %H:%M:%S")}
        _atomic_write(Path(path), json.dumps(doc, indent=2).encode("utf-8"))
        self.set("recovery_exported", True)

    # Hard limits for the KDF parameters an incoming recovery file may use.
    # The export path writes n=2**17, r=8, p=1 (≈128 MiB, ~1 s on a 2020-era
    # CPU) and is unchanged by this fix.  The import path accepts any
    # parameters up to the clamp below so a crafted `.mrkey` file cannot be
    # used to pin the CPU with absurd n/r/p before authentication finishes.
    _RECOVERY_MAX_N = 2 ** 20   # ~1 GiB with r=8, rejected by hashlib's maxmem
    _RECOVERY_MAX_R = 16
    _RECOVERY_MAX_P = 4

    @staticmethod
    def read_recovery(path: Path, passphrase: str) -> bytes:
        try:
            doc = json.loads(Path(path).read_text(encoding="utf-8"))
            kdf = doc["kdf"]
            n = int(kdf["n"])
            r = int(kdf["r"])
            p = int(kdf["p"])
            # Power-of-two + range check; reject "accidentally" huge values.
            if (n <= 0 or n & (n - 1) or n > Vault._RECOVERY_MAX_N
                    or r <= 0 or r > Vault._RECOVERY_MAX_R
                    or p <= 0 or p > Vault._RECOVERY_MAX_P):
                raise VaultError(
                    "Recovery file uses out-of-range KDF parameters. Expected "
                    f"n≤{Vault._RECOVERY_MAX_N}, r≤{Vault._RECOVERY_MAX_R}, "
                    f"p≤{Vault._RECOVERY_MAX_P}; got n={n}, r={r}, p={p}.")
            salt = bytes.fromhex(kdf["salt"])
            k = _scrypt(passphrase, salt, n, r, p)
            master = AESGCM(k).decrypt(bytes.fromhex(doc["nonce"]),
                                       base64.b64decode(doc["ciphertext"]), b"MR-recovery-v1")
        except InvalidTag:
            raise VaultError("Wrong passphrase for this recovery file.") from None
        except (OSError, ValueError, KeyError) as e:
            raise VaultError(f"Not a valid recovery file: {e}") from None
        if len(master) != 32:
            raise VaultError("Recovery file is damaged.")
        return master

    @classmethod
    def recovery_fingerprint(cls, path: Path, passphrase: str) -> str:
        return fingerprint_of(cls.read_recovery(path, passphrase))

    def restore_from_recovery(self, path: Path, passphrase: str):
        """Re-install the master key from a recovery file (new PC, reset password, deleted state)."""
        master = self.read_recovery(path, passphrase)
        with self._lock:
            # Same protector-peel as start_new_vault: if open() installed a
            # stale TpmDpapiProtector (legacy binding or current binding but
            # unprotect failed), leaving it in self.protector would cause
            # _install_master to write MRK3/MRK4 wrapped under the wrong
            # binding, bricking the restored vault on the next launch.
            # Falling back to MRK1 is correct; the user can re-enable TPM
            # sealing from Security tab once the vault is open.
            if isinstance(self.protector, TpmDpapiProtector):
                self.protector = self.protector.inner
            if self.key_file.exists():
                orphan = self.key_file.with_name(f"vault.key.replaced-{int(time.time())}")
                os.replace(self.key_file, orphan)
            self._install_master(master)
            self.reset_state_with_master()

    def matches_recovery(self, path: Path, passphrase: str) -> bool:
        return hmac.compare_digest(self.read_recovery(path, passphrase), self._master)

    def start_new_vault(self, companion_paths=()):
        """Abandon an unreadable vault and mint a fresh one.

        Orphans every file whose contents were encrypted/MAC'd under the old
        master so later components do not keep re-raising IntegrityError on
        them.  Callers must pass settings.json, library.mrdb (+ .bak), the
        manifest.mrv inside recordings_dir, the TPM seal, and anything else
        that is now orphaned under the old keys — any file we leave behind
        will fail AEAD/HMAC against the new master, permanently.
        """
        with self._lock:
            # CRITICAL: peel any TPM-wrapping protector left over from a
            # failed open().  The outer TpmDpapiProtector still holds the
            # old binding in memory; if we leave it in place, _install_master
            # would write MRK4 wrapped under the OLD (soon-to-be-orphaned)
            # TPM seed, and the vault we just created would be permanently
            # unopenable after the next launch because tpm_seal.bin was
            # also orphaned in companion_paths.  Falling back to MRK1 (DPAPI
            # only) is correct — the user can re-enable TPM sealing from
            # Security tab after the vault is up, which mints a fresh seal.
            if isinstance(self.protector, TpmDpapiProtector):
                self.protector = self.protector.inner
            paths = [self.key_file, self.state_file, *companion_paths]
            # Deduplicate while preserving order so renames below are stable.
            seen = set()
            unique: list[Path] = []
            for p in paths:
                try:
                    p = Path(p)
                except TypeError:
                    continue
                key = str(p)
                if key in seen:
                    continue
                seen.add(key)
                unique.append(p)
            stamp = int(time.time())
            for p in unique:
                if p.exists():
                    try:
                        os.replace(p, p.with_name(p.name + f".orphan-{stamp}"))
                    except OSError:
                        __import__("logging").getLogger(__name__).warning(
                            "could not orphan %s during start_new_vault", p, exc_info=True)
            self._master = None
            self.create()

    # ---- TPM sealing (defence-in-depth on top of DPAPI)
    def is_tpm_sealed(self) -> bool:
        try:
            return self.key_file.read_bytes()[:4] in (
                KEY_MAGIC_TPM, KEY_MAGIC_TPM_V1, KEY_MAGIC_TPM_V2)
        except OSError:
            return False

    def is_tpm_sealed_strict(self) -> bool:
        """True only when the vault is sealed under the current, genuinely
        TPM-private binding (MRK4).  Returns False for MRK2/MRK3 even though
        they technically require the TPM to be present — the UI shows a
        separate 'legacy' state for those."""
        try:
            return self.key_file.read_bytes()[:4] == KEY_MAGIC_TPM
        except OSError:
            return False

    @staticmethod
    def tpm_available() -> bool:
        if not winapi.IS_WINDOWS:
            return False
        try:
            from . import tpm
            return tpm.is_available()
        except Exception:
            return False

    def enable_tpm(self):
        """Re-seal the master key through the machine TPM. Requires an open vault."""
        if not self.is_open:
            raise VaultError("open the vault before enabling TPM sealing")
        # Early-return only for the CURRENT (MRK4) binding.  A vault on
        # MRK2/MRK3 is "sealed" by magic-byte check but NOT by the
        # cryptography we promise; re-enabling must upgrade it in place.
        if self.is_tpm_sealed_strict():
            return
        from . import tpm as _tpm_mod
        try:
            # force_fresh_seal=True discards any file that could have been
            # pre-planted by an attacker with earlier write access to
            # DATA_DIR (the TPM public key is readable off-box, so an
            # attacker could OAEP-encrypt a known seed and drop it at
            # TPM_SEAL_FILE before the user clicked 'Enable TPM sealing').
            # Minting fresh here breaks the pre-plant chain; later opens
            # read that fresh seal only.
            binding = _tpm_mod.get_or_create_binding(force_fresh_seal=True)
        except _tpm_mod.TpmUnavailable as e:
            raise VaultError(f"TPM not available on this PC: {e}") from None
        except _tpm_mod.TpmError as e:
            raise VaultError(f"TPM error: {e}") from None
        with self._lock:
            inner = self.protector if not isinstance(self.protector, TpmDpapiProtector) else self.protector.inner
            self.protector = TpmDpapiProtector(inner, binding, aad=_TPM_AAD)
            self._install_master(self._master)    # rewrap with TPM layer + rewrite file
            # Bind the seal ciphertext to this master via HMAC so any
            # later attempt to swap the seal file is caught at open time
            # (the swapped ct would unwrap to a different binding and the
            # vault.key AEAD would already fail — the HMAC mismatch is the
            # explicit forensic signal).
            try:
                self._write_seal_mac()
            except Exception:
                __import__("logging").getLogger(__name__).exception(
                    "could not write TPM seal MAC; continuing without it")
            # Clear any prior DEGRADED warning left over from a failed
            # attempt — the sealing is now actually MRK4.
            prior = list(self._state.get("warnings", []) or [])
            pruned = [w for w in prior if "TPM re-sealing failed" not in str(w)]
            if len(pruned) != len(prior):
                self._state["warnings"] = pruned
                try:
                    self._save_state()
                except Exception:
                    __import__("logging").getLogger(__name__).exception(
                        "could not persist cleared DEGRADED warning")

    def disable_tpm(self):
        """Peel off the TPM layer so the key file is DPAPI-only again."""
        if not self.is_open:
            raise VaultError("open the vault before disabling TPM sealing")
        if not self.is_tpm_sealed():
            return
        with self._lock:
            if isinstance(self.protector, TpmDpapiProtector):
                self.protector = self.protector.inner
            self._install_master(self._master)    # rewrite DPAPI-only
        try:
            from . import tpm as _tpm_mod
            # Delete the SEAL FILE first.  If deletion fails (AV lock, ACL
            # strip, I/O error) and we had already deleted the binding key,
            # a subsequent enable_tpm would mint a NEW RSA key and then
            # read the STALE seal ciphertext (encrypted under the old key)
            # — NCryptDecrypt would fail and re-enabling becomes impossible
            # without manual deletion of tpm_seal.bin.  Delete order:
            # seal first; only delete the binding key if the seal is gone,
            # so re-enable from any outcome remains idempotent.
            seal_gone = _tpm_mod.delete_seal()
            from .. import paths as _paths_mod
            # Also delete the companion MAC file so a later re-enable
            # cannot mix a fresh seal with a stale MAC.
            try:
                self._seal_mac_path().unlink()
            except FileNotFoundError:
                pass
            except OSError:
                __import__("logging").getLogger(__name__).exception(
                    "could not delete TPM seal MAC file")
            if seal_gone or not _paths_mod.TPM_SEAL_FILE.exists():
                _tpm_mod.delete_binding()
            else:
                __import__("logging").getLogger(__name__).warning(
                    "TPM seal file could not be deleted; keeping the TPM key "
                    "so a future re-enable can still decrypt the existing seal")
        except Exception:
            log_ = __import__("logging").getLogger(__name__)
            log_.warning("could not delete TPM binding key after disable", exc_info=True)

    # ---- settings integrity
    def settings_mac(self, payload: bytes) -> str:
        return hmac.new(self.settings_key, payload, hashlib.sha256).hexdigest()

    def marker_mac(self, payload: bytes) -> str:
        """HMAC used to sign the .mrvault marker file so an attacker cannot
        rewrite it to fake a different vault fingerprint during the 'install
        foreign recovery key' social-engineering attack."""
        return hmac.new(self.manifest_key, b"marker:" + payload, hashlib.sha256).hexdigest()

    @staticmethod
    def marker_mac_static(manifest_key: bytes, payload: bytes) -> str:
        return hmac.new(manifest_key, b"marker:" + payload, hashlib.sha256).hexdigest()

    # ---- TPM seal MAC (anti-plant / anti-swap)
    def _seal_mac_path(self) -> Path:
        from .. import paths as _paths_mod
        return _paths_mod.TPM_SEAL_FILE.with_name(_paths_mod.TPM_SEAL_FILE.name + ".mac")

    def _compute_seal_mac(self, seal_ct: bytes) -> str:
        """HMAC of the OAEP seal ciphertext under a master-derived key.
        An attacker who pre-plants a seal cannot forge this MAC without
        the master; an attacker who swaps the seal later cannot match the
        stored MAC without the master either."""
        key = crypto.hkdf(self._master, b"mr/tpm-seal-mac/v1")
        return hmac.new(key, b"tpm-seal-ct:" + seal_ct, hashlib.sha256).hexdigest()

    def _write_seal_mac(self) -> None:
        """Compute and persist the seal MAC.  Call after enable_tpm /
        successful MRK2|3→MRK4 migration — when the master is open AND the
        seal file is the one we trust."""
        from .. import paths as _paths_mod
        if not self.is_open:
            return
        try:
            seal_ct = _paths_mod.TPM_SEAL_FILE.read_bytes()
        except OSError:
            return
        mac = self._compute_seal_mac(seal_ct)
        _atomic_write(self._seal_mac_path(), mac.encode("ascii"))

    def verify_seal_mac(self) -> bool | None:
        """Return True if the on-disk seal's MAC verifies under this master,
        False if a MAC exists but does not verify (tamper / swap), None if
        no MAC file is present (pre-MAC vault or not yet enabled)."""
        from .. import paths as _paths_mod
        if not self.is_open:
            return None
        mac_path = self._seal_mac_path()
        if not mac_path.exists() or not _paths_mod.TPM_SEAL_FILE.exists():
            return None
        try:
            stored = mac_path.read_text(encoding="ascii", errors="ignore").strip()
            seal_ct = _paths_mod.TPM_SEAL_FILE.read_bytes()
        except OSError:
            return None
        return hmac.compare_digest(stored, self._compute_seal_mac(seal_ct))
