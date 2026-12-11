import json
import unittest

from lanchat.core import protocol as P
from lanchat.core.identity import Identity


class FramingTests(unittest.TestCase):
    def test_roundtrip(self):
        m = {"t": P.MSG, "id": P.new_id(), "text": "namaste 🙏", "ts": 1}
        self.assertEqual(P.decode(P.encode(m)), m)

    def test_bad_messages(self):
        for raw in (b"\xff\xfe", b"[1,2]", b'{"x":1}', b'{"t":5}', b"not json"):
            with self.assertRaises(P.ProtocolError):
                P.decode(raw)
        with self.assertRaises(P.ProtocolError):
            P.encode({"no": "type"})

    def test_frame_buffer_handles_split_and_joined_frames(self):
        frames = [b"a", b"", b"x" * 70000, P.encode({"t": "ping"})]
        stream = b"".join(P.pack_frame(f) for f in frames)
        fb = P.FrameBuffer()
        got = []
        for i in range(0, len(stream), 7):          # dribble 7 bytes at a time
            got += fb.feed(stream[i:i + 7])
        self.assertEqual(got, frames)

    def test_oversized_frame_rejected(self):
        with self.assertRaises(P.ProtocolError):
            P.pack_frame(b"x" * (P.MAX_FRAME + 1))
        with self.assertRaises(P.ProtocolError):
            P.FrameBuffer().feed((P.MAX_FRAME + 1).to_bytes(4, "big"))

    def test_require(self):
        P.require({"t": "x", "n": 3, "s": "a"}, n=int, s=str)
        with self.assertRaises(P.ProtocolError):
            P.require({"t": "x", "n": True}, n=int)       # bool is not an int here
        with self.assertRaises(P.ProtocolError):
            P.require({"t": "x"}, n=int)

    def test_b64(self):
        self.assertEqual(P.b64d(P.b64e(b"\x00\x01")), b"\x00\x01")
        for bad in ("!!!", None, 5):
            with self.assertRaises(P.ProtocolError):
                P.b64d(bad)


class AnnounceTests(unittest.TestCase):
    def setUp(self):
        self.me = Identity.generate("8986870001")

    def test_signed_announce(self):
        a = P.parse_announce(P.make_announce(self.me, "Asha", 47800))
        self.assertEqual(a["mobile"], "8986870001")
        self.assertEqual(a["name"], "Asha")
        self.assertEqual(a["port"], 47800)
        self.assertEqual(a["pub"], self.me.public)

    def test_tampered_announce_rejected(self):
        raw = json.loads(P.make_announce(self.me, "Asha", 47800))
        for field, value in (("port", 47999), ("name", "Mallory"), ("mobile", "8986870002")):
            bad = dict(raw, **{field: value})
            self.assertIsNone(P.parse_announce(json.dumps(bad).encode()), field)

    def test_bad_number_or_stale_rejected(self):
        bad = Identity.generate("9999999999")
        self.assertIsNone(P.parse_announce(P.make_announce(bad, "x", 1)))
        raw = json.loads(P.make_announce(self.me, "Asha", 47800))
        raw["ts"] -= 10 * 60 * 1000
        self.assertIsNone(P.parse_announce(json.dumps(raw).encode()))
        self.assertIsNone(P.parse_announce(b"garbage"))
        self.assertIsNone(P.parse_announce(b"{}"))


if __name__ == "__main__":
    unittest.main()
