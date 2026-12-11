import tempfile
import time
import unittest
from pathlib import Path

from lanchat.core import account, otp


class AccountTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "p"
        self.secret = otp.new_secret()

    def tearDown(self):
        self.tmp.cleanup()

    def _create(self):
        prof = account.Profile(self.root)
        step = otp.current_step() - 2
        recovery = prof.create("8986871234", "Asha", self.secret, step)
        return prof, recovery

    def test_create_and_reload(self):
        prof, recovery = self._create()
        self.assertEqual(len(recovery), 23)
        again = account.Profile(self.root)
        self.assertTrue(again.exists())
        self.assertEqual(again.mobile, "8986871234")
        self.assertEqual(again.identity().public, prof.identity().public)
        self.assertEqual(again.data_key(), prof.data_key())
        self.assertNotIn(self.secret.encode(), (self.root / "account.bin").read_bytes()
                         if account.keystore.IS_WINDOWS else b"")

    def test_rejects_bad_number(self):
        with self.assertRaises(ValueError):
            account.Profile(self.root).create("9876543210", "X", self.secret, 0)

    def test_login_once_per_code(self):
        prof, _ = self._create()
        now = time.time()
        code = otp.code_at(self.secret, otp.current_step(now))
        self.assertEqual(prof.verify_login("8986870000", code, now)[0], False)   # wrong number
        prof._state["fails"] = 0
        self.assertEqual(prof.verify_login("8986871234", code, now), (True, ""))
        ok, why = prof.verify_login("8986871234", code, now)                     # replay
        self.assertFalse(ok)
        self.assertIn("already used", why)

    def test_lockout(self):
        prof, _ = self._create()
        for _ in range(account.MAX_FREE_TRIES):
            prof.verify_login("8986871234", "000000")
        self.assertGreater(prof.lockout_remaining(), 0)
        good = otp.code_at(self.secret, otp.current_step())
        ok, why = prof.verify_login("8986871234", good)
        self.assertFalse(ok)
        self.assertIn("Too many", why)

    def test_recovery_and_relink(self):
        prof, recovery = self._create()
        self.assertFalse(prof.check_recovery("AAAAA-BBBBB-CCCCC-DDDDD"))
        self.assertTrue(prof.check_recovery(recovery.lower().replace("-", " ")))
        new = otp.new_secret()
        prof.relink(new, otp.current_step() - 5)
        ok, _ = prof.verify_login("8986871234", otp.code_at(new, otp.current_step()))
        self.assertTrue(ok)


if __name__ == "__main__":
    unittest.main()
