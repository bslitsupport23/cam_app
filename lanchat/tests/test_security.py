"""Regression tests for the findings in docs/SECURITY_REVIEW.md (one test per finding)."""
import json
import os
import socket
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path

from lanchat.core import crypto, files, netfilter, otp
from lanchat.core import protocol as P
from lanchat.core.identity import Identity
from lanchat.core.node import MAX_PLACEHOLDERS, NEW_IDS_PER_IP, Node, clamp_ts, group_conv, make_gid
from lanchat.core.store import Store

from .test_node import A, B, C, Peer, wait


class NumberFormTests(unittest.TestCase):
    """S-2: one number, one identity - no look-alike variants from the network."""

    def test_wire_numbers_exact_form_only(self):
        self.assertTrue(otp.is_wire_mobile("8986871234"))
        for bad in ("+918986871234", "08986871234", "898-687-1234", "8986871234 ", " 8986871234",
                    "8986871234\n", "898687١٢٣٤", "898687１２３４",
                    "8986871234 ", None, 8986871234, ""):
            self.assertFalse(otp.is_wire_mobile(bad), repr(bad))

    def test_typed_numbers_ascii_digits_only(self):
        self.assertIsNotNone(otp.mobile_problem("898687١٢٣٤"))
        self.assertIsNone(otp.mobile_problem("+91 89868 71234"))          # typed input is cleaned
        self.assertIsNone(otp.match_step(otp.new_secret(), "١٢٣٤٥٦"))

    def test_handshake_refuses_variant_number(self):
        evil = Identity.generate("+918986870002")
        s1, s2 = socket.socketpair()
        out = {}
        t = threading.Thread(target=lambda: out.update(
            err=self._catch(lambda: crypto.server_handshake(s2, Identity.generate(A), "x", 3))))
        t.start()
        try:
            crypto.client_handshake(s1, evil, "Asha", None, 3)
        except Exception:      # noqa: BLE001
            pass
        s1.close()
        t.join(5)
        s2.close()
        self.assertIsInstance(out.get("err"), crypto.HandshakeError)

    @staticmethod
    def _catch(fn):
        try:
            fn()
        except Exception as e:  # noqa: BLE001
            return e


class DiscoveryHardeningTests(unittest.TestCase):
    """S-1, S-6, S-14: hostile datagrams never raise; port and name rules."""

    def setUp(self):
        self.me = Identity.generate(A)

    def test_deep_nesting_never_raises(self):
        for data in (b"[" * 2000, b"{" + b'"a":[' * 1000, b"\xff" * 100, b"", b"{}" * 1000):
            self.assertIsNone(P.parse_announce(data))
        with self.assertRaises(P.ProtocolError):
            P.decode(b"[" * 100000)

    def test_low_port_refused(self):
        self.assertIsNone(P.parse_announce(P.make_announce(self.me, "Asha", 9100)))
        self.assertIsNotNone(P.parse_announce(P.make_announce(self.me, "Asha", 47800)))

    def test_names_are_cleaned(self):
        self.assertEqual(P.clean_name("Q3 report‮xcl.exe"), "Q3 reportxcl.exe")
        self.assertEqual(P.clean_name("Boss\n      8986870001"), "Boss 8986870001")
        self.assertNotIn("<", P.clean_name('<img src="file://10.0.0.5/x">'))
        self.assertEqual(P.clean_name("x" * 200), "x" * P.MAX_NAME)
        raw = json.loads(P.make_announce(self.me, "Asha", 47800))
        self.assertEqual(raw["name"], "Asha")

    def test_announce_signature_has_context(self):
        body = P.announce_body(A, "a|b", 47800, self.me.public, 1)
        self.assertTrue(body.startswith(b"lanchat/1 announce-sig\x00"))
        self.assertNotEqual(body, P.announce_body(A, "a", 47800, self.me.public, 1))


class HandshakeLimitsTests(unittest.TestCase):
    """S-7: a peer trickling bytes cannot hold a handshake open; big hellos refused."""

    def test_trickle_hits_deadline(self):
        s1, s2 = socket.socketpair()
        stop = threading.Event()

        def trickle():
            s1.sendall(b"\x00\x00\x01\x00")       # claims a 256-byte hello...
            while not stop.is_set():
                try:
                    s1.sendall(b"x")               # ...and sends one byte every 0.2 s
                except OSError:
                    return
                time.sleep(0.2)
        threading.Thread(target=trickle, daemon=True).start()
        t0 = time.monotonic()
        with self.assertRaises(OSError):
            crypto.server_handshake(s2, Identity.generate(B), "B", timeout=1.0)
        self.assertLess(time.monotonic() - t0, 3)
        stop.set()
        s1.close()
        s2.close()

    def test_oversized_hello_refused(self):
        s1, s2 = socket.socketpair()
        s1.sendall((P.MAX_HANDSHAKE_FRAME + 1).to_bytes(4, "big"))
        with self.assertRaises(P.ProtocolError):
            crypto.server_handshake(s2, Identity.generate(B), "B", timeout=2)
        s1.close()
        s2.close()


class ExporterTests(unittest.TestCase):
    """S-4: exported (future media) keys are secret, not derived from public data."""

    def test_export_key_not_from_transcript(self):
        a, b = Identity.generate(A), Identity.generate(B)
        s1, s2 = socket.socketpair()
        out = {}
        t = threading.Thread(target=lambda: out.update(s=crypto.server_handshake(s2, b, "B", 5)))
        t.start()
        c = crypto.client_handshake(s1, a, "A", B, 5)
        t.join(5)
        s = out["s"]
        self.assertEqual(c.export_key(b"media"), s.export_key(b"media"))
        public_guess = crypto.hkdf(c.transcript, b"lanchat/export/media")
        self.assertNotEqual(c.export_key(b"media"), public_guess)
        s1.close()
        s2.close()


class FileNameTests(unittest.TestCase):
    """S-5, S-12: received file names and types."""

    def test_dangerous_types_neutralised(self):
        for name in ("setup.exe", "invoice.LNK", "x.url", "a.library-ms", "m.docm", "s.hta", "r.ps1"):
            out = files.safe_name(name)
            self.assertTrue(out.endswith(".unsafe"), out)
            self.assertTrue(files.is_dangerous(out))
        self.assertEqual(files.safe_name("report.pdf"), "report.pdf")

    def test_bidi_and_reserved(self):
        self.assertEqual(files.safe_name("Q3 report‮xslx.exe"), "Q3 reportxslx.exe.unsafe")
        for name in ("CONIN$.txt", "con .txt", "COM¹.txt", "LPT3"):
            self.assertTrue(files.safe_name(name).startswith("_"), files.safe_name(name))

    def test_long_extension_does_not_overflow(self):
        out = files.safe_name("a." + "b" * 300)
        self.assertLessEqual(len(out), files.MAX_NAME_LEN)

    def test_unique_path_never_overwrites(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "x.txt").write_bytes(b"keep")
            p = files.unique_path(d, "x.txt")
            self.assertEqual(p.name, "x (1).txt")
            self.assertEqual((d / "x.txt").read_bytes(), b"keep")

    @unittest.skipUnless(os.name == "nt", "Mark-of-the-Web is an NTFS feature")
    def test_mark_of_the_web(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "a.bin"
            src.write_bytes(os.urandom(5000))
            offer = files.make_offer(src, P.new_id())
            inc = files.IncomingFile(offer, Path(d) / "p", Path(d) / "dl", peer=B)
            for fr in files.OutgoingFile(src, offer).chunk_frames(0, 4):
                inc.accept_chunk(fr)
            dest = inc.finish()
            with open(str(dest) + ":Zone.Identifier", encoding="ascii") as f:
                self.assertIn("ZoneId=3", f.read())
            with self.assertRaises(files.IntegrityError):
                inc.finish()                                    # never twice


class StoreBindingTests(unittest.TestCase):
    """S-11: rows cannot be moved between chats or re-dated; lengths padded."""

    def test_row_bound_to_conversation_and_time(self):
        with tempfile.TemporaryDirectory() as d:
            st = Store(Path(d) / "h.db", os.urandom(32))
            st.add_message({"id": "m1", "conv": B, "ts": 1000, "text": "hi"})
            other = st.tag("conv:" + C)
            with st._lock:
                st._db.execute("UPDATE messages SET conv=? WHERE id='m1'", (other,))
            with self.assertRaises(P.ProtocolError):
                st.history(C)
            with st._lock:
                st._db.execute("UPDATE messages SET conv=?, ts=5 WHERE id='m1'", (st.tag("conv:" + B),))
            with self.assertRaises(P.ProtocolError):
                st.get_message("m1")
            st.close()

    def test_body_padded(self):
        with tempfile.TemporaryDirectory() as d:
            st = Store(Path(d) / "h.db", os.urandom(32))
            st.add_message({"id": "a", "conv": B, "ts": 1, "text": "x"})
            st.add_message({"id": "b", "conv": B, "ts": 2, "text": "xxxxxxxxxx"})
            with st._lock:
                sizes = {len(r[0]) for r in st._db.execute("SELECT body FROM messages")}
            self.assertEqual(len(sizes), 1)
            st.close()


class OfficeSubnetTests(unittest.TestCase):
    """S-10: optional restriction to the office networks."""

    def tearDown(self):
        netfilter.set_office_subnets("")

    def test_subnets(self):
        netfilter.set_office_subnets("10.20.0.0/16, 192.168.5.0/24")
        self.assertTrue(netfilter.is_lan_ip("10.20.3.4"))
        self.assertTrue(netfilter.is_lan_ip("192.168.5.9"))
        self.assertFalse(netfilter.is_lan_ip("192.168.1.9"))          # e.g. home Wi-Fi
        self.assertFalse(netfilter.is_lan_ip("8.8.8.8"))
        with self.assertRaises(netfilter.NotLanError):
            netfilter.set_office_subnets("8.8.8.0/24")


class TimestampTests(unittest.TestCase):
    """S-15/21: hostile timestamps are clamped."""

    def test_clamp(self):
        now = P.now_ms()
        self.assertLessEqual(clamp_ts(now + 10 ** 12), P.now_ms() + 60_000)
        self.assertGreaterEqual(clamp_ts(-1000), now)
        self.assertGreaterEqual(clamp_ts(1), now)


class NodeSecurityTests(unittest.TestCase):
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

    def peer(self, mobile, name):
        p = Peer(self.base, mobile, name)
        self.peers.append(p)
        p.start()
        return p

    def link(self, x, y):
        x.node.connect_ip("127.0.0.1", y.node.tcp_port)
        self.assertTrue(wait(lambda: x.node.is_online(y.ident.mobile) and y.node.is_online(x.ident.mobile)))

    def test_group_id_bound_to_admin(self):
        """S-2 (node): a member cannot take over a group, even before the real state arrives."""
        a, b, c = self.peer(A, "Asha"), self.peer(B, "Bharat"), self.peer(C, "Chitra")
        self.link(a, b)
        self.link(b, c)
        g = a.node.create_group("Team", [B, C])            # C is not linked to A: no state yet
        self.assertTrue(wait(lambda: b.node.group(g["id"]) is not None))
        b.node.send_text(group_conv(g["id"]), "hello")      # creates a placeholder on C
        self.assertTrue(wait(lambda: c.node.group(g["id"]) is not None))
        self.assertTrue(c.node.group(g["id"]).get("placeholder"))
        fake = {"t": "group", "id": P.new_id(), "group": {
            "id": g["id"], "nonce": P.new_id(), "name": "pwned", "admin": B,
            "members": [A, B, C], "version": 2 ** 40}}
        b.node._send_now(C, fake)
        time.sleep(0.5)
        self.assertEqual(c.node.group(g["id"]).get("admin"), None)
        self.link(a, c)                                     # real state arrives
        self.assertTrue(wait(lambda: c.node.group(g["id"]).get("admin") == A))
        self.assertEqual(c.node.group(g["id"])["name"], "Team")
        self.assertEqual(g["id"], make_gid(A, a.ident.public, g["nonce"]))
        # the message that arrived early is still there
        self.assertTrue(any(m.get("text") == "hello" for m in c.node.history(group_conv(g["id"]))))

    def test_message_ids_scoped_to_sender(self):
        """S-9: another peer reusing a message id cannot shadow the real message."""
        a, b, c = self.peer(A, "Asha"), self.peer(B, "Bharat"), self.peer(C, "Chitra")
        self.link(a, c)
        self.link(b, c)
        wire = P.new_id()
        b.node._send_now(C, {"t": "msg", "id": wire, "ts": P.now_ms(), "text": "fake"})
        a.node._send_now(C, {"t": "msg", "id": wire, "ts": P.now_ms(), "text": "real"})
        self.assertTrue(wait(lambda: [m["text"] for m in c.node.history(A)] == ["real"]))
        self.assertTrue(wait(lambda: [m["text"] for m in c.node.history(B)] == ["fake"]))

    def test_new_identity_rate_limit(self):
        """S-3: one address cannot pin many numbers."""
        a = self.peer(A, "Asha")
        for i in range(NEW_IDS_PER_IP):
            self.assertTrue(a.node._allow_new_identity("10.0.0.9", f"89868790{i:02d}"))
        self.assertFalse(a.node._allow_new_identity("10.0.0.9", "8986879999"))
        self.assertTrue(a.node._allow_new_identity("10.0.0.9", "8986879000"))   # already seen
        self.assertTrue(a.node._allow_new_identity("10.0.0.10", "8986879999"))

    def test_announce_replay_and_key_mismatch_ignored(self):
        """S-6: replayed announces and announces with a foreign key change nothing."""
        a, b = self.peer(A, "Asha"), self.peer(B, "Bharat")
        self.link(a, b)
        ann = P.parse_announce(P.make_announce(b.ident, "Bharat", b.node.tcp_port))
        a.node._on_announce(ann, "127.0.0.1")
        moved = dict(ann)
        a.node._on_announce(moved, "10.9.9.9")                 # same ts again: replay
        self.assertNotEqual(a.node._peers[B]["addr"][0], "10.9.9.9")
        evil = Identity.generate(B)
        a.node._on_announce(P.parse_announce(P.make_announce(evil, "Bharat", 47800)), "10.9.9.9")
        self.assertEqual(a.node.pending_keys(B), [])           # announces never raise key warnings
        self.assertNotEqual(a.node._peers[B]["addr"][0], "10.9.9.9")

    def test_own_number_refused(self):
        a = self.peer(A, "Asha")
        clone = Peer(self.base / "clone", A, "Asha")
        self.peers.append(clone)
        clone.start()
        clone.node.connect_ip("127.0.0.1", a.node.tcp_port)
        time.sleep(1.0)
        self.assertIsNone(a.node.contact(A))
        self.assertFalse(a.node.is_online(A))

    def test_large_file_waits_for_user(self):
        """S-5: big files are not downloaded until the user clicks Download."""
        a, b = self.peer(A, "Asha"), self.peer(B, "Bharat")
        b.node.auto_download = 10_000
        src = self.base / "big.pdf"
        src.write_bytes(b"%PDF-1.7 " + os.urandom(50_000))
        self.link(a, b)
        a.node.send_file(B, src)

        def rx():
            return next((m for m in b.node.history(A) if m["kind"] == "file"), {})
        self.assertTrue(wait(lambda: rx().get("status") == "offered"))
        time.sleep(0.5)
        self.assertEqual(rx().get("status"), "offered")
        self.assertTrue(b.node.accept_file(rx()["id"]))
        self.assertTrue(wait(lambda: rx().get("status") == "received"))
        self.assertEqual(Path(rx()["file"]["path"]).read_bytes(), src.read_bytes())

    def test_removed_member_cannot_fetch_group_file(self):
        a, b = self.peer(A, "Asha"), self.peer(B, "Bharat")
        self.link(a, b)
        g = a.node.create_group("Team", [B])
        self.assertTrue(wait(lambda: b.node.group(g["id"]) is not None))
        src = self.base / "plan.pdf"
        src.write_bytes(b"%PDF-1.7 " + b"secret plan" * 1000)
        b.node.auto_download = 0                            # B does not fetch at once
        msg = a.node.send_file(group_conv(g["id"]), src)
        self.assertTrue(wait(lambda: any(m["kind"] == "file" for m in b.node.history(group_conv(g["id"])))))
        a.node.remove_members(g["id"], [B])
        self.assertTrue(wait(lambda: b.node.group(g["id"]).get("left")))
        fm = next(m for m in b.node.history(group_conv(g["id"])) if m["kind"] == "file")
        b.node.accept_file(fm["id"])
        time.sleep(1.0)
        fm = b.store.get_message(fm["id"])
        self.assertNotEqual(fm["status"], "received")
        self.assertNotEqual(a.store.get_message(msg["id"]).get("status"), "downloaded")

    def test_placeholder_cap(self):
        self.assertGreater(MAX_PLACEHOLDERS, 0)

    def test_bookkeeping_is_pruned(self):
        """Self-review: tables fed by (spoofable) network input do not grow forever."""
        a = self.peer(A, "Asha")
        now = time.monotonic()
        a.node._announce_ts[b"\x01" * 32] = P.now_ms() - 10 * 60_000     # long expired
        a.node._announce_ts[b"\x02" * 32] = P.now_ms()                   # fresh: kept for replay checks
        a.node._new_ids["10.0.0.7"] = [(now - 7200, "8986870077")]
        a.node._progress_at["old"] = now - 7200
        a.node._prune(now)
        self.assertNotIn(b"\x01" * 32, a.node._announce_ts)
        self.assertIn(b"\x02" * 32, a.node._announce_ts)
        self.assertNotIn("10.0.0.7", a.node._new_ids)
        self.assertNotIn("old", a.node._progress_at)

    def test_resume_when_file_complete_on_disk(self):
        """Self-review: crash after the last chunk but before the hash check -> finishes on reconnect."""
        a, b = self.peer(A, "Asha"), self.peer(B, "Bharat")
        b.node.auto_download = 0
        src = self.base / "done.pdf"
        src.write_bytes(b"%PDF-1.7 " + os.urandom(70_000))
        self.link(a, b)
        a.node.send_file(B, src)

        def rx():
            return next((m for m in b.node.history(A) if m["kind"] == "file"), {})
        self.assertTrue(wait(lambda: rx().get("status") == "offered"))
        key = b.node._xin_key(A, rx()["file"]["fid"])
        rec = b.store.get(key)
        b.node.partial_dir.mkdir(parents=True, exist_ok=True)
        (b.node.partial_dir / (b.store.tag("part:" + key) + ".part")).write_bytes(src.read_bytes())
        rec["accepted"] = True
        b.store.put(key, rec)
        b.node._on_connected(b.node._conn_for(A))              # what a reconnect does
        self.assertTrue(wait(lambda: rx().get("status") == "received"))
        self.assertEqual(Path(rx()["file"]["path"]).read_bytes(), src.read_bytes())


if __name__ == "__main__":
    unittest.main()
