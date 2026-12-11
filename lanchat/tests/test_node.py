"""Two (or three) real nodes talking over TCP on 127.0.0.1 (loopback explicitly allowed)."""
import os
import tempfile
import time
import unittest
from pathlib import Path

from lanchat.core import netfilter
from lanchat.core import protocol as P
from lanchat.core.identity import Identity
from lanchat.core.node import Node, group_conv
from lanchat.core.store import Store

A, B, C = "8986870001", "8986870002", "8986870003"


def wait(cond, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


class Peer:
    def __init__(self, base: Path, mobile: str, name: str, ident: Identity | None = None):
        self.dir = base / mobile
        self.dir.mkdir(parents=True, exist_ok=True)
        self.ident = ident or Identity.generate(mobile)
        self.key = os.urandom(32)
        self.name = name
        self.node = None
        self.store = None

    def start(self):
        self.store = Store(self.dir / "h.db", self.key)
        self.node = Node(self.ident, self.name, self.store, self.dir, self.dir / "downloads",
                         tcp_port=0, bind_host="127.0.0.1", allow_loopback=True, discovery=False)
        self.node.start()
        return self.node

    def stop(self):
        self.node.stop()
        time.sleep(0.2)
        self.store.close()


class NodeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.peers = []

    def tearDown(self):
        for p in self.peers:
            try:
                p.stop()
            except Exception:
                pass
        time.sleep(0.2)
        self.tmp.cleanup()

    def peer(self, mobile, name, start=True):
        p = Peer(self.base, mobile, name)
        self.peers.append(p)
        if start:
            p.start()
        return p

    def link(self, x: Peer, y: Peer):
        x.node.connect_ip("127.0.0.1", y.node.tcp_port)
        self.assertTrue(wait(lambda: x.node.is_online(y.ident.mobile) and y.node.is_online(x.ident.mobile)))

    def test_direct_chat_and_receipts(self):
        a, b = self.peer(A, "Asha"), self.peer(B, "Bharat")
        self.link(a, b)
        sent = a.node.send_text(B, "namaste")
        self.assertTrue(wait(lambda: [m["text"] for m in b.node.history(A)] == ["namaste"]))
        self.assertTrue(wait(lambda: a.store.get_message(sent["id"])["status"] == "delivered"))
        self.assertEqual(b.node.peer_name(A), "Asha")
        self.assertEqual(b.node.contact(A)["pub"], P.b64e(a.ident.public))
        b.node.send_text(A, "hello ji")
        self.assertTrue(wait(lambda: len(a.node.history(B)) == 2))
        conv = [c for c in b.node.conversations() if c["id"] == A][0]
        self.assertEqual(conv["unread"], 1)

    def test_offline_queue_delivered_on_reconnect(self):
        a, b = self.peer(A, "Asha"), self.peer(B, "Bharat")
        self.link(a, b)
        b.stop()
        self.assertTrue(wait(lambda: not a.node.is_online(B)))
        m1 = a.node.send_text(B, "while you were away 1")
        a.node.send_text(B, "while you were away 2")
        self.assertEqual(a.store.get_message(m1["id"])["status"], "queued")
        self.assertEqual(len(a.store.pending(B)), 2)
        b.start()                                 # comes back with the same identity + history
        b.node.connect_ip("127.0.0.1", a.node.tcp_port)
        self.assertTrue(wait(lambda: len(b.node.history(A)) == 2))
        self.assertEqual([m["text"] for m in b.node.history(A)],
                         ["while you were away 1", "while you were away 2"])
        self.assertTrue(wait(lambda: a.store.pending(B) == []))

    def test_groups(self):
        a, b, c = self.peer(A, "Asha"), self.peer(B, "Bharat"), self.peer(C, "Chitra")
        self.link(a, b)
        self.link(a, c)
        self.link(b, c)
        g = a.node.create_group("Shift team", [B, C])
        gid = g["id"]
        self.assertTrue(wait(lambda: (b.node.group(gid) or {}).get("name") == "Shift team"
                             and (c.node.group(gid) or {}).get("version") == 1))
        msg = b.node.send_text(group_conv(gid), "chai break?")
        self.assertTrue(wait(lambda: len([m for m in c.node.history(group_conv(gid)) if m["dir"] == "in"]) == 1))
        self.assertTrue(wait(lambda: b.store.get_message(msg["id"])["status"] == "delivered"))
        a.node.rename_group(gid, "Night shift")
        self.assertTrue(wait(lambda: c.node.group(gid)["name"] == "Night shift"))
        with self.assertRaises(ValueError):
            b.node.rename_group(gid, "hijack")             # only the admin
        a.node.remove_members(gid, [C])
        self.assertTrue(wait(lambda: c.node.group(gid).get("left") is True))
        self.assertTrue(wait(lambda: C not in b.node.group(gid)["members"]))
        with self.assertRaises(ValueError):
            c.node.send_text(group_conv(gid), "still here?")
        b.node.send_text(group_conv(gid), "after removal")
        self.assertTrue(wait(lambda: any(m.get("text") == "after removal" for m in a.node.history(group_conv(gid)))))
        time.sleep(0.3)
        self.assertFalse(any(m.get("text") == "after removal" for m in c.node.history(group_conv(gid))))
        a.node.add_members(gid, [C])
        self.assertTrue(wait(lambda: not c.node.group(gid).get("left")))
        sys_notes = [m["text"] for m in c.node.history(group_conv(gid)) if m["kind"] == "system"]
        self.assertTrue(any("renamed" in s for s in sys_notes), sys_notes)

    def test_forged_group_update_ignored(self):
        a, b, c = self.peer(A, "Asha"), self.peer(B, "Bharat"), self.peer(C, "Chitra")
        self.link(a, b)
        self.link(b, c)
        g = a.node.create_group("Team", [B, C])
        self.assertTrue(wait(lambda: b.node.group(g["id"]) is not None))
        # C (not admin) pushes a fake state to B
        fake = {"t": "group", "id": "f" * 32, "group": dict(id=g["id"], name="pwned", admin=C,
                                                             members=[A, B, C], version=99)}
        c.node._send_now(B, fake)
        time.sleep(0.5)
        self.assertEqual(b.node.group(g["id"])["name"], "Team")

    def test_file_transfer_with_resume(self):
        a, b = self.peer(A, "Asha"), self.peer(B, "Bharat")
        src = self.base / "plan.pdf"
        data = b"%PDF-1.7 " + os.urandom(3 * 1024 * 1024 + 77)
        src.write_bytes(data)
        self.link(a, b)
        # make B drop the link after its first chunks arrive, then reconnect
        orig = b.node._on_file_chunk
        state = {"n": 0}

        def flaky(conn, ch):
            orig(conn, ch)
            state["n"] += 1
            if state["n"] == 3:
                conn.close()
        b.node._on_file_chunk = flaky
        msg = a.node.send_file(B, src)
        self.assertTrue(wait(lambda: state["n"] >= 3))
        self.assertTrue(wait(lambda: not b.node.is_online(A) and not a.node.is_online(B)))
        b.node._on_file_chunk = orig
        b.node.connect_ip("127.0.0.1", a.node.tcp_port)
        def rx():
            return next((m for m in b.node.history(A) if m["kind"] == "file"), {})
        self.assertTrue(wait(lambda: rx().get("status") == "received", 20))
        path = Path(rx()["file"]["path"])
        self.assertEqual(path.read_bytes(), data)
        self.assertEqual(path.parent, b.dir / "downloads")
        self.assertTrue(wait(lambda: a.store.get_message(msg["id"])["status"] == "downloaded"))

    def test_changed_key_is_refused(self):
        a, b = self.peer(A, "Asha"), self.peer(B, "Bharat")
        self.link(a, b)
        events = []
        a.node.on_event = lambda k, d: events.append((k, d))
        b.stop()
        impostor = Peer(self.base / "evil", B, "Bharat")          # same number, new key
        self.peers.append(impostor)
        impostor.start()
        impostor.node.connect_ip("127.0.0.1", a.node.tcp_port)
        self.assertTrue(wait(lambda: any(k == "key_changed" for k, _ in events)))
        time.sleep(0.3)
        self.assertFalse(a.node.is_online(B))
        self.assertEqual(a.node.pending_keys(B), [impostor.ident.public])
        with self.assertRaises(ValueError):
            a.node.accept_new_key(B, os.urandom(32))              # only the key that was shown
        a.node.accept_new_key(B, impostor.ident.public)           # user compared fingerprints
        impostor.node.connect_ip("127.0.0.1", a.node.tcp_port)
        self.assertTrue(wait(lambda: a.node.is_online(B)))

    def test_public_ip_refused(self):
        a = self.peer(A, "Asha")
        for ip in ("8.8.8.8", "52.95.110.1", "100.64.1.1"):
            with self.assertRaises(netfilter.NotLanError):
                a.node.connect_ip(ip, 47800)


if __name__ == "__main__":
    unittest.main()
