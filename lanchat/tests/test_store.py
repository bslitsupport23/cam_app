import os
import tempfile
import unittest
from pathlib import Path

from lanchat.core import protocol as P
from lanchat.core.store import Store


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "h.db"
        self.key = os.urandom(32)
        self.store = Store(self.path, self.key)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def _msg(self, text, conv="8986870002", ts=None):
        return {"id": P.new_id(), "conv": conv, "ts": ts or P.now_ms(), "text": text, "dir": "in"}

    def test_history_roundtrip_and_dedupe(self):
        m1, m2 = self._msg("first", ts=1000), self._msg("second", ts=2000)
        self.assertTrue(self.store.add_message(m2))
        self.assertTrue(self.store.add_message(m1))
        self.assertFalse(self.store.add_message(m1))           # duplicate delivery
        self.assertEqual([m["text"] for m in self.store.history("8986870002")], ["first", "second"])
        self.assertEqual(self.store.history("8986870003"), [])
        self.store.update_message(m1["id"], status="read")
        self.assertEqual(self.store.get_message(m1["id"])["status"], "read")

    def test_encrypted_at_rest(self):
        self.store.add_message(self._msg("TopSecretBudgetNumbers"))
        self.store.put("contact:8986870002", {"name": "Ravindra Kumar"})
        self.store.close()
        raw = b"".join(p.read_bytes() for p in Path(self.tmp.name).iterdir() if p.is_file())
        for needle in (b"TopSecretBudgetNumbers", b"Ravindra", b"8986870002"):
            self.assertNotIn(needle, raw)
        self.store = Store(self.path, self.key)
        self.assertEqual(self.store.history("8986870002")[0]["text"], "TopSecretBudgetNumbers")

    def test_wrong_key_cannot_read(self):
        self.store.add_message(self._msg("x"))
        self.store.close()
        self.store = Store(self.path, os.urandom(32))
        self.assertEqual(self.store.history("8986870002"), [])   # tags differ: nothing found
        other = Store(self.path, os.urandom(32))
        with other._lock:
            row = other._db.execute("SELECT id, body FROM messages").fetchone()
        with self.assertRaises(P.ProtocolError):
            other._open("messages", row[0], row[1])
        other.close()

    def test_kv(self):
        self.store.put("group:abc", {"name": "Team"})
        self.store.put("group:def", {"name": "Ops"})
        self.store.put("contact:1", {"x": 1})
        self.assertEqual(self.store.get("group:abc"), {"name": "Team"})
        self.assertEqual(set(self.store.items("group:")), {"group:abc", "group:def"})
        self.store.delete("group:abc")
        self.assertIsNone(self.store.get("group:abc"))

    def test_outbox(self):
        a, b = "8986870002", "8986870003"
        self.store.queue(a, "m1", {"t": "msg", "id": "m1"}, 1)
        self.store.queue(a, "m2", {"t": "msg", "id": "m2"}, 2)
        self.store.queue(b, "m1", {"t": "msg", "id": "m1"}, 1)       # same group msg, other member
        self.assertEqual([i for i, _ in self.store.pending(a)], ["m1", "m2"])
        self.assertTrue(self.store.unqueue(a, "m1"))
        self.assertFalse(self.store.unqueue(a, "m1"))
        self.assertEqual([i for i, _ in self.store.pending(a)], ["m2"])
        self.assertEqual([i for i, _ in self.store.pending(b)], ["m1"])
        self.assertEqual(self.store.pending_count(), 2)


if __name__ == "__main__":
    unittest.main()
