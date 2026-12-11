import hashlib
import os
import tempfile
import unittest
from pathlib import Path

from lanchat.core import files
from lanchat.core import protocol as P


class FileTransferTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.src = self.dir / "report.bin"
        self.data = os.urandom(files.CHUNK * 5 + 12345)        # 6 chunks, last one partial
        self.src.write_bytes(self.data)
        self.offer = files.make_offer(self.src, P.new_id())
        self.out = files.OutgoingFile(self.src, self.offer)

    def tearDown(self):
        self.tmp.cleanup()

    def _incoming(self):
        return files.IncomingFile(self.offer, self.dir / "partial", self.dir / "downloads")

    def _pump(self, inc, limit=None):
        """Request/serve windows like the node does; stop after `limit` chunks."""
        n = 0
        while not inc.complete:
            req = inc.request(2)
            for frame in self.out.chunk_frames(req["idx"], req["n"]):
                self.assertTrue(inc.accept_chunk(frame))
                n += 1
                if limit is not None and n >= limit:
                    return

    def test_offer(self):
        self.assertEqual(self.offer["size"], len(self.data))
        self.assertEqual(self.offer["sha256"], hashlib.sha256(self.data).hexdigest())
        self.assertEqual(self.out.count, 6)
        files.check_offer(self.offer)

    def test_full_transfer(self):
        inc = self._incoming()
        self._pump(inc)
        dest = inc.finish()
        self.assertEqual(dest.read_bytes(), self.data)
        self.assertEqual(dest.name, "report.bin")
        self.assertFalse(inc.part.exists())

    def test_resume_after_interruption(self):
        inc = self._incoming()
        self._pump(inc, limit=3)
        self.assertEqual(inc.next_index(), 3)
        # simulate a crash in the middle of writing chunk 3: half a chunk on disk
        with open(inc.part, "ab") as f:
            f.write(self.data[3 * files.CHUNK:3 * files.CHUNK + 1000])
        inc2 = self._incoming()                  # app restarted
        self.assertEqual(inc2.next_index(), 3)   # partial chunk dropped
        self.assertEqual(inc2.received, 3 * files.CHUNK)
        req = inc2.request()
        self.assertEqual(req["idx"], 3)
        self._pump(inc2)
        self.assertEqual(inc2.finish().read_bytes(), self.data)

    def test_duplicate_and_out_of_order_chunks(self):
        inc = self._incoming()
        frames = list(self.out.chunk_frames(0, 6))
        self.assertFalse(inc.accept_chunk(frames[2]))   # gap: refused
        self.assertTrue(inc.accept_chunk(frames[0]))
        self.assertTrue(inc.accept_chunk(frames[0]))    # duplicate: ignored
        self.assertEqual(inc.next_index(), 1)

    def test_corrupt_chunk_rejected(self):
        inc = self._incoming()
        frame = next(self.out.chunk_frames(0, 1))
        data = bytearray(P.b64d(frame["data"]))
        data[0] ^= 0xFF
        self.assertFalse(inc.accept_chunk(dict(frame, data=P.b64e(bytes(data)))))
        self.assertFalse(inc.accept_chunk(dict(frame, data=P.b64e(bytes(data[:-1])),
                                               h=hashlib.sha256(bytes(data[:-1])).hexdigest())))
        self.assertEqual(inc.received, 0)

    def test_whole_file_hash_checked(self):
        bad_offer = dict(self.offer, sha256="0" * 64)
        inc = files.IncomingFile(bad_offer, self.dir / "partial", self.dir / "downloads")
        out = files.OutgoingFile(self.src, bad_offer)
        while not inc.complete:
            for fr in out.chunk_frames(inc.next_index(), 4):
                inc.accept_chunk(fr)
        with self.assertRaises(files.IntegrityError):
            inc.finish()
        self.assertFalse(inc.part.exists())

    def test_empty_file(self):
        empty = self.dir / "empty.txt"
        empty.write_bytes(b"")
        offer = files.make_offer(empty, P.new_id())
        inc = files.IncomingFile(offer, self.dir / "partial", self.dir / "downloads")
        self.assertTrue(inc.complete)
        self.assertEqual(inc.finish().read_bytes(), b"")

    def test_name_clash_gets_unique_name(self):
        (self.dir / "downloads").mkdir()
        (self.dir / "downloads" / "report.bin").write_bytes(b"old")
        inc = self._incoming()
        self._pump(inc)
        self.assertEqual(inc.finish().name, "report (1).bin")

    def test_safe_name(self):
        self.assertEqual(files.safe_name("..\\..\\Windows\\evil.exe"), "evil.exe.unsafe")
        self.assertEqual(files.safe_name("../../etc/passwd"), "passwd")
        self.assertEqual(files.safe_name("a<b>c:d.txt"), "a_b_c_d.txt")
        self.assertEqual(files.safe_name("CON.txt"), "_CON.txt")
        self.assertEqual(files.safe_name(""), "file")
        self.assertEqual(files.safe_name("..."), "file")
        self.assertLessEqual(len(files.safe_name("x" * 400 + ".pdf")), 150)
        self.assertTrue(files.safe_name("x" * 400 + ".pdf").endswith(".pdf"))

    def test_bad_offers_rejected(self):
        for change in ({"fid": "../x"}, {"sha256": "zz"}, {"size": -1}, {"chunk": 1},
                       {"name": 5}):
            with self.assertRaises(P.ProtocolError, msg=str(change)):
                files.check_offer(dict(self.offer, **change))

    def test_chunk_count(self):
        self.assertEqual(files.chunk_count(0), 0)
        self.assertEqual(files.chunk_count(1), 1)
        self.assertEqual(files.chunk_count(files.CHUNK), 1)
        self.assertEqual(files.chunk_count(files.CHUNK + 1), 2)


if __name__ == "__main__":
    unittest.main()
