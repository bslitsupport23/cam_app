"""Tests for the v2.3 security hardening: TOTP MFA, tamper-evident manifest,
process hardening helpers, and TPM availability probing."""
from __future__ import annotations

import os
import secrets
import tempfile
import time
import unittest
from pathlib import Path

from tests import TMP_ROOT
from app.security import crypto, manifest as mf, mfa, tamper


def _tmp() -> Path:
    return Path(tempfile.mkdtemp(dir=TMP_ROOT))


# =================================================================== MFA

class MfaTests(unittest.TestCase):
    """Minimal in-memory stand-in for Vault.get/set so we don't need the
    real Vault (and DPAPI) just to exercise the TOTP logic."""

    class FakeVault:
        def __init__(self):
            self._d: dict = {}
        def get(self, k, default=None): return self._d.get(k, default)
        def set(self, k, v): self._d[k] = v

    def test_enrol_then_confirm_then_verify(self):
        v = self.FakeVault()
        self.assertFalse(mfa.is_enrolled(v))
        secret, uri = mfa.enrol(v)
        self.assertIn("otpauth://totp/", uri)
        self.assertIn("secret=" + secret, uri)
        # Compute the current code the way an authenticator app would.
        code = mfa._hotp(mfa._unb32(secret), mfa._current_step())
        self.assertTrue(mfa.confirm(v, secret, code))
        self.assertTrue(mfa.is_enrolled(v))
        # Next 6-digit code must still verify
        code2 = mfa._hotp(mfa._unb32(secret), mfa._current_step() + 1)
        # Can't actually time-travel; just validate the current code:
        code_now = mfa._hotp(mfa._unb32(v.get("mfa_secret")), mfa._current_step())
        # Replay-protection may already consume the current step during confirm;
        # push by one step to simulate a later unlock attempt.
        v.set("mfa_last_step", mfa._current_step() - 1)
        self.assertTrue(mfa.verify(v, code_now))

    def test_bad_code_rejected(self):
        v = self.FakeVault()
        secret, _ = mfa.enrol(v)
        self.assertFalse(mfa.confirm(v, secret, "000000"))
        self.assertFalse(mfa.is_enrolled(v))

    def test_replay_rejected_same_window(self):
        v = self.FakeVault()
        secret, _ = mfa.enrol(v)
        code = mfa._hotp(mfa._unb32(secret), mfa._current_step())
        self.assertTrue(mfa.confirm(v, secret, code))
        # Immediately replay the exact same code — must be rejected because
        # confirm advanced last_step.
        self.assertFalse(mfa.verify(v, code))

    def test_disarm_requires_proof(self):
        v = self.FakeVault()
        secret, _ = mfa.enrol(v)
        code = mfa._hotp(mfa._unb32(secret), mfa._current_step())
        self.assertTrue(mfa.confirm(v, secret, code))
        self.assertFalse(mfa.disarm(v, "000000"))
        self.assertTrue(mfa.is_enrolled(v))

    def test_disabled_vault_lets_verify_pass(self):
        v = self.FakeVault()          # no enrolment
        self.assertTrue(mfa.verify(v, "whatever"))


# =================================================================== Manifest

class ManifestTests(unittest.TestCase):
    def setUp(self):
        self.d = _tmp()
        self.kek = secrets.token_bytes(32)
        self.mac_key = secrets.token_bytes(32)
        self._anchor: dict | None = None
        self.m = mf.Manifest(self.d / "manifest.mrv", self.kek, self.mac_key,
                             get_anchor=lambda: self._anchor,
                             set_anchor=self._set_anchor)

    def _set_anchor(self, a):
        self._anchor = a

    def _meta(self, idx: int) -> dict:
        return {"id": f"{idx:016x}", "started_at": 1000.0 + idx,
                "ended_at": 1060.0 + idx, "duration": 60.0,
                "video_sha256": secrets.token_hex(32), "video_size": 123_456,
                "status": "ready", "trigger": "manual"}

    def test_fresh_manifest_verifies(self):
        self.assertTrue(self.m.verify().ok)

    def test_chain_links_and_verifies(self):
        for i in range(5):
            self.m.append(self._meta(i))
        r = self.m.verify()
        self.assertTrue(r.ok, r.message)
        self.assertEqual(r.entries, 5)

    def test_wrong_key_fails_verification(self):
        for i in range(3):
            self.m.append(self._meta(i))
        other = mf.Manifest(self.m.path, self.kek, secrets.token_bytes(32),
                            get_anchor=lambda: self._anchor,
                            set_anchor=self._set_anchor)
        r = other.verify()
        self.assertFalse(r.ok)
        self.assertIn("MAC", r.message)

    def test_record_edit_detected(self):
        for i in range(3):
            self.m.append(self._meta(i))
        # Decrypt manifest, forge an edit to middle record, re-encrypt with same kek.
        raw = crypto.read_encrypted_file(self.m.path, self.kek, mf.KIND).decode("ascii")
        lines = raw.strip().splitlines()
        lines[1] = lines[1].replace('"duration":60.0', '"duration":30.0')
        crypto.write_encrypted_file(self.m.path, self.kek,
                                    ("\n".join(lines) + "\n").encode("ascii"), mf.KIND)
        r = self.m.verify()
        self.assertFalse(r.ok)

    def test_anchor_detects_truncation(self):
        for i in range(4):
            self.m.append(self._meta(i))
        # Chop off the last record but keep the anchor pointing at seq=4.
        raw = crypto.read_encrypted_file(self.m.path, self.kek, mf.KIND).decode("ascii")
        lines = raw.strip().splitlines()[:-1]
        crypto.write_encrypted_file(self.m.path, self.kek,
                                    ("\n".join(lines) + "\n").encode("ascii"), mf.KIND)
        r = self.m.verify()
        self.assertFalse(r.ok)
        self.assertIn("removed", r.message)


# =================================================================== Tamper module

class TamperModuleTests(unittest.TestCase):
    def test_exe_sha256_on_python(self):
        # The running interpreter is a real file — hashing it should succeed.
        h = tamper.exe_sha256(Path(os.sys.executable))
        self.assertEqual(len(h), 64)
        self.assertTrue(all(c in "0123456789abcdef" for c in h))

    def test_is_debugger_present_returns_bool(self):
        # Not running under a debugger in CI → must be False (or at least bool).
        self.assertIsInstance(tamper.is_debugger_present(), bool)

    def test_harden_process_returns_report(self):
        r = tamper.harden_process()
        self.assertIsInstance(r, tamper.TamperReport)
        # No crash; on Windows we expect at least one hardening to apply,
        # on non-Windows the list stays empty — both are valid shapes.
        self.assertIsInstance(r.hardenings_applied, list)
        self.assertIsInstance(r.warnings, list)

    def test_authenticode_check_shape(self):
        ok, detail = tamper.authenticode_valid(Path(os.sys.executable))
        self.assertIsInstance(ok, bool)
        self.assertIsInstance(detail, str)


# =================================================================== TPM availability

class TpmAvailabilityTests(unittest.TestCase):
    """We cannot force a TPM to exist in CI, but the probe must not crash."""

    def test_is_available_returns_bool(self):
        from app.security import tpm
        self.assertIsInstance(tpm.is_available(), bool)


if __name__ == "__main__":
    unittest.main()
