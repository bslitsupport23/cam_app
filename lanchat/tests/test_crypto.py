import socket
import threading
import unittest

from lanchat.core import crypto
from lanchat.core import protocol as P
from lanchat.core.identity import Identity, fingerprint, verify


def handshake(a: Identity, b: Identity, expect=None, tamper=None):
    """Run client(a) <-> server(b) over a socket pair. Returns (client_sess, server_sess, errors)."""
    s1, s2 = socket.socketpair()
    s1.settimeout(5)
    s2.settimeout(5)
    out = {}

    def server():
        try:
            out["server"] = crypto.server_handshake(s2, b, "B")
        except Exception as e:      # noqa: BLE001 - recorded for the test
            out["server_err"] = e
            s2.close()

    t = threading.Thread(target=server)
    t.start()
    try:
        out["client"] = crypto.client_handshake(s1 if tamper is None else tamper(s1), a, "A", expect)
    except Exception as e:          # noqa: BLE001
        out["client_err"] = e
        s1.close()
    t.join(5)
    return out, s1, s2


class IdentityTests(unittest.TestCase):
    def test_sign_verify(self):
        me = Identity.generate("8986870001")
        sig = me.sign(b"hello")
        self.assertTrue(verify(me.public, sig, b"hello"))
        self.assertFalse(verify(me.public, sig, b"hellO"))
        self.assertFalse(verify(Identity.generate("8986870002").public, sig, b"hello"))
        self.assertFalse(verify(b"short", sig, b"hello"))

    def test_roundtrip_private_key(self):
        me = Identity.generate("8986870001")
        again = Identity.from_bytes(me.mobile, me.private_bytes())
        self.assertEqual(again.public, me.public)

    def test_fingerprint(self):
        me = Identity.generate("8986870001")
        fp = fingerprint(me.public)
        groups = fp.split()
        self.assertEqual(len(groups), 12)
        self.assertTrue(all(len(g) == 5 and g.isdigit() for g in groups))
        self.assertEqual(fp, me.fingerprint)
        self.assertNotEqual(fp, Identity.generate("8986870001").fingerprint)


class HandshakeTests(unittest.TestCase):
    def setUp(self):
        self.a = Identity.generate("8986870001")
        self.b = Identity.generate("8986870002")

    def test_mutual_auth_and_keys(self):
        out, s1, s2 = handshake(self.a, self.b, expect="8986870002")
        c, s = out["client"], out["server"]
        self.assertEqual(c.peer["mobile"], "8986870002")
        self.assertEqual(s.peer["mobile"], "8986870001")
        self.assertEqual(c.peer["pub"], self.b.public)
        self.assertEqual(s.peer["pub"], self.a.public)
        self.assertEqual(c.transcript, s.transcript)
        self.assertEqual(c.export_key(b"x"), s.export_key(b"x"))
        # both directions work and are different keys
        m = {"t": P.MSG, "text": "hi"}
        self.assertEqual(s.open(c.seal(m)), m)
        self.assertEqual(c.open(s.seal(m)), m)
        self.assertNotEqual(c.seal(m), s.seal(m))
        s1.close()
        s2.close()

    def test_ciphertext_hides_plaintext_and_detects_tampering(self):
        out, s1, s2 = handshake(self.a, self.b)
        c, s = out["client"], out["server"]
        ct = c.seal({"t": P.MSG, "text": "secret salary list"})
        self.assertNotIn(b"secret", ct)
        bad = bytearray(ct)
        bad[5] ^= 1
        with self.assertRaises(P.ProtocolError):
            s.open(bytes(bad))
        s1.close()
        s2.close()

    def test_replay_and_reorder_rejected(self):
        out, s1, s2 = handshake(self.a, self.b)
        c, s = out["client"], out["server"]
        f1 = c.seal({"t": "ping"})
        f2 = c.seal({"t": "ping"})
        with self.assertRaises(P.ProtocolError):
            s.open(f2)                          # out of order
        s.rx.counter = 0
        s.open(f1)
        with self.assertRaises(P.ProtocolError):
            s.open(f1)                          # replay
        s1.close()
        s2.close()

    def test_wrong_expected_peer(self):
        out, s1, s2 = handshake(self.a, self.b, expect="8986870003")
        self.assertIsInstance(out.get("client_err"), crypto.HandshakeError)
        s2.close()

    def test_disallowed_mobile_rejected(self):
        evil = Identity.generate("9999999999")
        out, s1, s2 = handshake(evil, self.b)
        self.assertIsInstance(out.get("server_err"), crypto.HandshakeError)
        s1.close()

    def test_impersonation_fails(self):
        """A peer that sends someone else's public key cannot produce the proof."""
        mallory = Identity.generate("8986870001")
        mallory.public = self.a.public          # claims A's key, but signs with its own
        out, s1, s2 = handshake(mallory, self.b)
        self.assertIsInstance(out.get("server_err"), crypto.HandshakeError)
        s1.close()

    def test_sealer(self):
        sealer = crypto.Sealer(b"k" * 32)
        blob = sealer.seal(b"data", b"slot1")
        self.assertEqual(sealer.open(blob, b"slot1"), b"data")
        with self.assertRaises(P.ProtocolError):
            sealer.open(blob, b"slot2")
        with self.assertRaises(ValueError):
            crypto.Sealer(b"short")


if __name__ == "__main__":
    unittest.main()
