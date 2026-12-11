"""Office policy: allowed file types only; Windows login id shown, sent encrypted only."""
import os
import tempfile
import time
import unittest
from pathlib import Path

from lanchat.core import files
from lanchat.core import protocol as P
from lanchat.core.node import Node
from lanchat.core.store import Store

from .test_node import A, B, Peer, wait

PDF = b"%PDF-1.7 "
PNG = b"\x89PNG\r\n\x1a\n"
ZIP = b"PK\x03\x04"
OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


class FileTypeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, name, data):
        p = self.d / name
        p.write_bytes(data)
        return p

    def test_allowlist(self):
        for n in ("a.jpg", "a.JPEG", "a.png", "a.gif", "a.bmp", "a.webp", "a.tif", "a.pdf",
                  "a.doc", "a.docx", "a.xls", "a.xlsx", "a.ppt", "a.pptx", "a.ppsx"):
            self.assertTrue(files.is_allowed(n), n)
        for n in ("a.exe", "a.txt", "a.zip", "a.docm", "a.xlsm", "a.pptm", "a.svg", "a.html",
                  "a.csv", "a.pdf.exe", "a", "a.lnk", "a.js"):
            self.assertFalse(files.is_allowed(n), n)

    def test_real_files_pass(self):
        files.check_type(self.put("r.pdf", PDF + b"x" * 100), "r.pdf")
        files.check_type(self.put("p.png", PNG + b"x" * 100), "p.png")
        files.check_type(self.put("w.docx", ZIP + b"x" * 100), "w.docx")
        files.check_type(self.put("x.xls", OLE + b"x" * 100), "x.xls")
        files.check_type(self.put("j.jpg", b"\xff\xd8\xff\xe0" + b"x" * 100), "j.jpg")
        files.check_type(self.put("i.webp", b"RIFF\x00\x00\x00\x00WEBPVP8 "), "i.webp")

    def test_renamed_program_refused(self):
        exe = self.put("report.pdf", b"MZ\x90\x00" + os.urandom(500))
        with self.assertRaises(files.BlockedType):
            files.check_type(exe, "report.pdf")
        with self.assertRaises(files.BlockedType):
            files.check_type(self.put("fake.webp", b"RIFF\x00\x00\x00\x00WAVEfmt "), "fake.webp")
        with self.assertRaises(files.BlockedType):
            files.check_type(self.put("a.txt", b"hello"), "a.txt")

    def test_strict_incoming_refuses_mismatch(self):
        src = self.put("x.pdf", b"MZ" + os.urandom(9000))
        offer = files.make_offer(src, P.new_id())
        inc = files.IncomingFile(offer, self.d / "p", self.d / "dl", strict=True)
        for fr in files.OutgoingFile(src, offer).chunk_frames(0, 4):
            inc.accept_chunk(fr)
        with self.assertRaises(files.BlockedType):
            inc.finish()
        self.assertFalse((self.d / "dl").exists() and any((self.d / "dl").iterdir()))
        self.assertFalse(inc.part.exists())


class LoginIdTests(unittest.TestCase):
    def test_clean_login(self):
        self.assertEqual(P.clean_login("CORP\\asha.s"), "CORP\\asha.s")
        self.assertEqual(P.clean_login("asha.s@corp.local"), "asha.s@corp.local")
        self.assertEqual(P.clean_login("asha"), "asha")
        for bad in ("", None, 5, "CORP\\ásha", "a<b>", "CORP\\a\\b", "x" * 200, "CORP\\asha\n",
                    "CОRP\\asha"):                       # Cyrillic О
            self.assertEqual(P.clean_login(bad), "", repr(bad))


class NodePolicyTests(unittest.TestCase):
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

    def peer(self, mobile, name, login=""):
        p = Peer(self.base, mobile, name)
        self.peers.append(p)
        p.store = Store(p.dir / "h.db", p.key)
        p.node = Node(p.ident, name, p.store, p.dir, p.dir / "downloads", tcp_port=0,
                      bind_host="127.0.0.1", allow_loopback=True, discovery=False, login=login)
        p.node.start()
        return p

    def link(self, x, y):
        x.node.connect_ip("127.0.0.1", y.node.tcp_port)
        self.assertTrue(wait(lambda: x.node.is_online(y.ident.mobile) and y.node.is_online(x.ident.mobile)))

    def test_login_id_exchanged(self):
        a, b = self.peer(A, "Asha", "CORP\\asha.s"), self.peer(B, "Bharat", "CORP\\bharat.k")
        self.link(a, b)
        self.assertTrue(wait(lambda: (a.node.contact(B) or {}).get("login") == "CORP\\bharat.k"))
        self.assertTrue(wait(lambda: (b.node.contact(A) or {}).get("login") == "CORP\\asha.s"))

    def test_send_refuses_other_types(self):
        a, b = self.peer(A, "Asha"), self.peer(B, "Bharat")
        self.link(a, b)
        for name, data in (("tool.exe", b"MZ" + os.urandom(100)), ("notes.txt", b"hi"),
                           ("fake.pdf", b"MZ" + os.urandom(100))):
            src = self.base / name
            src.write_bytes(data)
            with self.assertRaises(files.BlockedType):
                a.node.send_file(B, src)
        self.assertEqual(b.node.history(A), [])

    def test_receiver_blocks_disallowed_offer(self):
        """A modified sender skips its own check: the receiver still blocks it."""
        a, b = self.peer(A, "Asha"), self.peer(B, "Bharat")
        self.link(a, b)
        src = self.base / "setup.exe"
        src.write_bytes(b"MZ" + os.urandom(5000))
        offer = files.make_offer(src, P.new_id())
        offer["ts"] = P.now_ms()
        a.store.put("xout:" + offer["fid"], {"path": str(src), "offer": offer, "recipients": [B],
                                             "msg_id": offer["id"], "conv": B})
        a.node._send_now(B, offer)
        self.assertTrue(wait(lambda: any(m.get("status") == "blocked" for m in b.node.history(A))))
        time.sleep(0.5)
        self.assertFalse((b.dir / "downloads").exists() and any((b.dir / "downloads").iterdir()))

    def test_receiver_blocks_renamed_program(self):
        a, b = self.peer(A, "Asha"), self.peer(B, "Bharat")
        self.link(a, b)
        src = self.base / "invoice.pdf"
        src.write_bytes(b"MZ" + os.urandom(5000))
        offer = files.make_offer(src, P.new_id())       # bypasses send_file's own check
        offer["ts"] = P.now_ms()
        a.store.put("xout:" + offer["fid"], {"path": str(src), "offer": offer, "recipients": [B],
                                             "msg_id": offer["id"], "conv": B})
        a.node._send_now(B, offer)
        self.assertTrue(wait(lambda: any(m.get("status") == "blocked" for m in b.node.history(A))))
        self.assertFalse((b.dir / "downloads").exists() and any((b.dir / "downloads").iterdir()))


if __name__ == "__main__":
    unittest.main()
