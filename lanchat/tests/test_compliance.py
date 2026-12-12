"""Government-deployment features: security log, retention, usage notice, licences."""
import json
import os
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from lanchat.core import account, audit, licences, notice, otp
from lanchat.core import protocol as P
from lanchat.core.store import Store

from .test_node import A, B, Peer, wait


def _lines(folder: Path) -> list[dict]:
    out = []
    for f in sorted(folder.glob("security-*.log")):
        out += [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines() if x.strip()]
    return out


class SecurityLogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name) / "logs"

    def tearDown(self):
        self.tmp.cleanup()

    @mock.patch("lanchat.core.audit.time.time", return_value=datetime(2026, 6, 15, tzinfo=timezone.utc).timestamp())
    def test_chain_and_tamper_detection(self, _clock):
        log = audit.SecurityLog(self.dir)
        log.who = A
        for i in range(5):
            log.event("test_event", n=i, text="line\nwith\x1bcontrol")
        files = list(self.dir.glob("security-*.log"))
        self.assertEqual(len(files), 1)
        ok, n, _ = audit.verify(files[0])
        self.assertTrue(ok)
        self.assertEqual(n, 5)
        recs = _lines(self.dir)
        self.assertEqual(recs[0]["user"], A)
        self.assertNotIn("\n", recs[0]["text"])            # control characters replaced
        # a new SecurityLog (app restart) continues the same chain
        audit.SecurityLog(self.dir).event("after_restart")
        self.assertTrue(audit.verify(files[0])[0])
        # removing a line in the middle breaks the chain
        lines = files[0].read_text(encoding="utf-8").splitlines(keepends=True)
        del lines[2]
        files[0].write_text("".join(lines), encoding="utf-8")
        ok, n, why = audit.verify(files[0])
        self.assertFalse(ok)
        self.assertEqual(n, 3)

    def test_throttle(self):
        log = audit.SecurityLog(self.dir)
        for _ in range(50):
            log.event("connection_refused", throttle_key="10.0.0.9", ip="10.0.0.9")
        log.event("connection_refused", throttle_key="10.0.0.8", ip="10.0.0.8")
        self.assertEqual(len(_lines(self.dir)), 2)
        with mock.patch("lanchat.core.audit.time.time", return_value=time.time() + 120):
            log.event("connection_refused", throttle_key="10.0.0.9", ip="10.0.0.9")
        self.assertEqual(_lines(self.dir)[-1]["suppressed"], 49)

    def test_expire_keeps_at_least_180_days(self):
        log = audit.SecurityLog(self.dir, keep_days=30)       # raised to the 180-day minimum
        self.assertEqual(log.keep_days, audit.MIN_KEEP_DAYS)
        now = datetime(2026, 12, 12, tzinfo=timezone.utc).timestamp()
        for name in ("security-2026-01.log", "security-2026-05.log", "security-2026-06.log",
                     "security-2026-12.log", "notes.txt"):
            (self.dir / name).write_text("{}\n", encoding="utf-8")
        log.keep_days = 190
        log.expire(now)
        left = sorted(p.name for p in self.dir.iterdir())
        # Jan ended 2026-02-01 (> 190 days ago), May ended 2026-06-01 (194 days): removed;
        # June ended 2026-07-01 (164 days): kept
        self.assertEqual(left, ["notes.txt", "security-2026-06.log", "security-2026-12.log"])

    def test_never_raises(self):
        log = audit.SecurityLog(self.dir)
        with mock.patch("builtins.open", side_effect=OSError("disk full")):
            log.event("x")
        self.assertFalse(log.ok)

    def test_keep_days_env(self):
        with mock.patch.dict(os.environ, {"LANCHAT_LOG_KEEP_DAYS": "400"}):
            self.assertEqual(audit.keep_days_from_env(), 400)
        with mock.patch.dict(os.environ, {"LANCHAT_LOG_KEEP_DAYS": "10"}):
            self.assertEqual(audit.keep_days_from_env(), 180)
        with mock.patch.dict(os.environ, {"LANCHAT_LOG_KEEP_DAYS": "abc"}):
            self.assertEqual(audit.keep_days_from_env(), audit.KEEP_DAYS)

    def test_login_events_never_contain_the_code(self):
        root = Path(self.tmp.name) / "p"
        secret = otp.new_secret()
        prof = account.Profile(root)
        prof.audit = audit.SecurityLog(self.dir)
        prof.create("8986871234", "Asha", secret, otp.current_step() - 2)
        good = otp.code_at(secret, otp.current_step())
        bad = "000000" if good != "000000" else "111111"
        self.assertFalse(prof.verify_login("8986871234", bad)[0])
        self.assertTrue(prof.verify_login("8986871234", good)[0])
        self.assertFalse(prof.check_recovery("AAAAA-BBBBB-CCCCC-DDDDD"))
        events = [r["event"] for r in _lines(self.dir)]
        self.assertEqual(events, ["profile_created", "login_failed", "login_ok", "recovery_key_failed"])
        raw = "".join(p.read_text(encoding="utf-8") for p in self.dir.glob("*.log"))
        self.assertNotIn(good, raw)
        self.assertNotIn(secret, raw)


class RetentionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_store_purge_keeps_group_state(self):
        s = Store(self.base / "h.db", os.urandom(32))
        old, new = P.now_ms() - 40 * 86_400_000, P.now_ms()
        s.add_message({"id": "m1", "conv": B, "ts": old, "text": "old"})
        s.add_message({"id": "m2", "conv": B, "ts": new, "text": "new"})
        s.queue(B, "m1", {"t": P.MSG, "id": "m1", "text": "old"}, old)
        s.queue(B, "g1", {"t": P.GROUP, "id": "g1"}, old)
        s.queue(B, "m3", {"t": P.MSG, "id": "m3", "text": "recent"}, new)
        self.assertEqual(s.purge_before(P.now_ms() - 30 * 86_400_000), (1, 1))
        self.assertEqual([m["id"] for m in s.history(B)], ["m2"])
        self.assertEqual(sorted(i for i, _ in s.pending(B)), ["g1", "m3"])
        s.close()

    def test_node_purge_and_log(self):
        p = Peer(self.base, A, "Asha")
        p.start()
        try:
            folder = self.base / "logs"
            p.node.audit = audit.SecurityLog(folder)
            p.node._purged_at = float("inf")            # keep the maintenance thread out of it
            p.node.retention_days = 30
            events = []
            p.node.on_event = lambda k, d: events.append((k, d))
            old = P.now_ms() - 31 * 86_400_000
            msg = {"id": "x1", "conv": B, "ts": old, "text": "secret plan", "dir": "in", "from": B}
            p.store.add_message(msg)
            p.node._touch_conv(B, msg, True)
            p.store.put("xin:" + B + ":f1", {"msg_id": "gone", "peer": B, "done": True})
            self.assertEqual(p.node.purge_old(), 1)
            self.assertEqual(p.node.history(B), [])
            conv = p.store.get("conv:" + B)
            self.assertEqual(conv["last_text"], "")
            self.assertIsNone(p.store.get("xin:" + B + ":f1"))
            self.assertTrue(any(k == "purged" for k, _ in events))
            rec = [r for r in _lines(folder) if r["event"] == "retention_purge"][0]
            self.assertEqual(rec["messages"], 1)
            self.assertNotIn("secret plan", json.dumps(_lines(folder)))
            p.node.retention_days = 0
            p.store.add_message(dict(msg, id="x2"))
            self.assertEqual(p.node.purge_old(), 0)                # 0 = keep everything
            self.assertEqual(len(p.node.history(B)), 1)
        finally:
            p.stop()

    def test_retention_days_option(self):
        from lanchat.main import retention_days
        self.assertEqual(retention_days("90"), 90)
        self.assertEqual(retention_days(""), 0)
        for bad in ("-1", "abc", "9999", "٩٠"):
            with self.assertRaises(ValueError):
                retention_days(bad)
        with mock.patch.dict(os.environ, {"LANCHAT_RETENTION_DAYS": "30"}):
            self.assertEqual(retention_days(""), 30)
            self.assertEqual(retention_days("7"), 7)              # the command line wins

    def test_log_folder(self):
        from lanchat.main import log_folder
        root = self.base / "root"
        with mock.patch.dict(os.environ, {"LANCHAT_LOG_DIR": ""}):
            self.assertEqual(log_folder(root, ""), root / "logs")
        with mock.patch.dict(os.environ, {"LANCHAT_LOG_DIR": str(self.base / "it"), "USERNAME": "a.b\\..x"}):
            p = log_folder(root, "")
            self.assertEqual(p.parent, self.base / "it")
            self.assertNotIn("\\", p.name)


class NodeLoggingTests(unittest.TestCase):
    def test_pin_and_file_events_logged(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        base = Path(tmp.name)
        a, b = Peer(base, A, "Asha"), Peer(base, B, "Bharat")
        a.start()
        b.start()
        try:
            folder = base / "logs"
            a.node.audit = audit.SecurityLog(folder)
            a.node.connect_ip("127.0.0.1", b.node.tcp_port)
            self.assertTrue(wait(lambda: a.node.is_online(B)))
            pdf = base / "r.pdf"
            pdf.write_bytes(b"%PDF-1.7 " + os.urandom(100))
            a.node.send_file(B, pdf)
            self.assertTrue(wait(lambda: any(m.get("status") == "received" for m in b.node.history(A))))
            events = [r["event"] for r in _lines(folder)]
            self.assertIn("manual_connect", events)
            self.assertIn("key_pinned", events)
            self.assertIn("file_sent", events)
            pinned = [r for r in _lines(folder) if r["event"] == "key_pinned"][0]
            self.assertEqual(pinned["mobile"], B)
            self.assertTrue(pinned["fingerprint"])
        finally:
            a.stop()
            b.stop()
            time.sleep(0.2)
            tmp.cleanup()


class NoticeTests(unittest.TestCase):
    def test_text_and_acceptance(self):
        tmp = tempfile.TemporaryDirectory()
        try:
            s = Store(Path(tmp.name) / "h.db", os.urandom(32))
            with mock.patch.dict(os.environ, {"LANCHAT_NOTICE_FILE": ""}):
                t0 = notice.notice_text(0, "C:\\logs")
                t90 = notice.notice_text(90, "C:\\logs")
            self.assertIn("UNCLASSIFIED", t0)
            self.assertIn("C:\\logs", t0)
            self.assertIn("90 days", t90)
            self.assertNotEqual(notice.notice_hash(t0), notice.notice_hash(t90))
            self.assertFalse(notice.accepted(s, t0))
            notice.mark_accepted(s, t0, P.now_ms())
            self.assertTrue(notice.accepted(s, t0))
            self.assertFalse(notice.accepted(s, t90))              # changed policy: ask again
            office = Path(tmp.name) / "office.txt"
            office.write_text("Office order {x} 123: keep {retention}", encoding="utf-8")
            with mock.patch.dict(os.environ, {"LANCHAT_NOTICE_FILE": str(office)}):
                t = notice.notice_text(30, "L")
            self.assertEqual(t, "Office order {x} 123: keep messages older than 30 days are deleted automatically.")
            with mock.patch.dict(os.environ, {"LANCHAT_NOTICE_FILE": str(office) + ".missing"}):
                self.assertIn("UNCLASSIFIED", notice.notice_text(0, "L"))   # falls back to default
            s.close()
        finally:
            tmp.cleanup()


class LicenceTests(unittest.TestCase):
    def test_summary_and_build_file(self):
        self.assertIn("LGPL", licences.notice_text())
        from lanchat.build_lanchat import write_licences
        tmp = tempfile.TemporaryDirectory()
        try:
            out = write_licences(Path(tmp.name) / "L.txt")
            text = out.read_text(encoding="utf-8")
            self.assertIn("LGPL", text)
            self.assertIn("### cryptography", text)
        finally:
            tmp.cleanup()


try:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
except ImportError:          # pragma: no cover
    QApplication = None


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class NoticeDialogTests(unittest.TestCase):
    def test_accept_needs_the_tick(self):
        app = QApplication.instance() or QApplication([])
        from lanchat.ui.notice import NoticeDialog
        dlg = NoticeDialog("rules", accept_needed=True)
        self.assertFalse(dlg.ok.isEnabled())
        dlg.check.setChecked(True)
        self.assertTrue(dlg.ok.isEnabled())
        NoticeDialog("rules", accept_needed=False).close()
        dlg.close()
        app.processEvents()


if __name__ == "__main__":
    unittest.main()
