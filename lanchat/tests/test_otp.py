import base64
import unittest

from lanchat.core import otp


class MobileNumberTests(unittest.TestCase):
    def test_valid_numbers(self):
        for s in ("8986871234", "898 687 1234", "+918986871234", "918986871234", "08986871234",
                  "898-687-1234"):
            self.assertIsNone(otp.mobile_problem(s), s)
            self.assertEqual(otp.normalize_mobile(s), "8986871234")

    def test_invalid_numbers(self):
        for s in ("", "898687123", "89868712345", "9986871234", "8986881234", "89868712ab",
                  "1234567890", "+12025550100"):
            self.assertIsNotNone(otp.mobile_problem(s), s)

    def test_prefix_message(self):
        self.assertIn("898687", otp.mobile_problem("9876543210"))

    def test_mask(self):
        self.assertEqual(otp.mask_mobile("8986871234"), "89xxxxxx34")


class TotpTests(unittest.TestCase):
    # RFC 6238 appendix B, SHA-1 seed "12345678901234567890" (last 6 of the 8-digit codes)
    SECRET = base64.b32encode(b"12345678901234567890").decode()
    VECTORS = [(59, "287082"), (1111111109, "081804"), (1111111111, "050471"),
               (1234567890, "005924"), (2000000000, "279037"), (20000000000, "353130")]

    def test_rfc6238_vectors(self):
        for t, code in self.VECTORS:
            self.assertEqual(otp.code_at(self.SECRET, otp.current_step(t)), code, t)

    def test_match_window(self):
        t = 1234567890
        code = otp.code_at(self.SECRET, otp.current_step(t))
        self.assertEqual(otp.match_step(self.SECRET, code, t), otp.current_step(t))
        self.assertEqual(otp.match_step(self.SECRET, code, t + 30), otp.current_step(t))   # drift
        self.assertIsNone(otp.match_step(self.SECRET, code, t + 120))
        self.assertIsNone(otp.match_step(self.SECRET, "12345", t))
        self.assertIsNone(otp.match_step(self.SECRET, "abcdef", t))

    def test_secret_and_uri(self):
        s = otp.new_secret()
        self.assertEqual(len(s), 32)
        uri = otp.provisioning_uri(s, "8986871234")
        self.assertTrue(uri.startswith("otpauth://totp/LAN%20Chat%3A8986871234?"))
        self.assertIn(f"secret={s}", uri)
        self.assertIn("digits=6", uri)
        self.assertIn("period=30", uri)


if __name__ == "__main__":
    unittest.main()
