"""Offscreen smoke test: build every window/dialog and feed it real node events."""
import os
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication
except ImportError:          # pragma: no cover
    QApplication = None

from lanchat.core import otp
from lanchat.core.account import Profile
from lanchat.core.identity import Identity
from lanchat.core.node import Node, group_conv
from lanchat.core.store import Store

from .test_node import wait


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class UiSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.profile = Profile(base / "prof")
        self.profile.create("8986870001", "Asha", otp.new_secret(), otp.current_step())
        self.sa = Store(base / "a.db", self.profile.data_key())
        self.a = Node(self.profile.identity(), "Asha", self.sa, base / "a", base / "a" / "dl",
                      tcp_port=0, bind_host="127.0.0.1", allow_loopback=True, discovery=False)
        self.sb = Store(base / "b.db", os.urandom(32))
        self.b = Node(Identity.generate("8986870002"), "Bharat", self.sb, base / "b", base / "b" / "dl",
                      tcp_port=0, bind_host="127.0.0.1", allow_loopback=True, discovery=False)

    def tearDown(self):
        self.a.stop()
        self.b.stop()
        time.sleep(0.2)
        self.sa.close()
        self.sb.close()
        self.tmp.cleanup()

    def pump(self, cond, timeout=10):
        def check():
            self.app.processEvents()
            return cond()
        return wait(check, timeout)

    def test_main_window_flow(self):
        from lanchat.ui.groups import GroupDialog
        from lanchat.ui.login import LoginDialog, SetupDialog
        from lanchat.ui.main_window import KeyDialog, MainWindow

        win = MainWindow(self.a, self.profile)
        win.show()
        self.a.start()
        self.b.start()
        self.b.connect_ip("127.0.0.1", self.a.tcp_port)
        self.assertTrue(self.pump(lambda: self.a.is_online("8986870002")))
        win.refresh_lists()
        self.assertEqual(win.contacts.count(), 1)
        win.open_conv("8986870002")
        win.input.setPlainText("hello from the UI")
        win.send_text()
        self.assertTrue(self.pump(lambda: len(self.b.history("8986870001")) == 1))
        self.b.send_text("8986870001", "reply")
        self.assertTrue(self.pump(lambda: win.messages.count() == 2))
        src = Path(self.tmp.name) / "doc.pdf"
        src.write_bytes(b"%PDF-1.7 " + b"x" * 300_000)
        self.b.send_file("8986870001", src)
        self.assertTrue(self.pump(lambda: any(m.get("status") == "received"
                                              for m in self.a.history("8986870002"))))
        self.assertTrue(self.pump(lambda: win.messages.count() == 3))
        g = self.a.create_group("Team", ["8986870002"])
        win.open_conv(group_conv(g["id"]))
        self.assertIn("Team", win.title.text())
        for dlg in (GroupDialog(self.a, None, win), GroupDialog(self.a, g["id"], win),
                    KeyDialog(self.a, "8986870002", win), KeyDialog(self.a, None, win),
                    LoginDialog(self.profile), SetupDialog(self.profile, relink=True)):
            dlg.show()
            self.app.processEvents()
            dlg.close()
        from lanchat.core import sysuser
        setup = SetupDialog(Profile(Path(self.tmp.name) / "new"))
        self.assertTrue(setup.name.isReadOnly())                 # name comes from Windows
        self.assertEqual(setup.name.text(), sysuser.system_name())
        setup.close()
        # meeting window without real devices (CI has no camera / microphone)
        from PySide6.QtGui import QImage
        from lanchat.ui import meeting as mui
        info = self.a.meetings.start("8986870002")
        win._open_meeting(info, devices=False)
        mw = win.meeting_win
        self.assertIsNotNone(mw)
        img = QImage(64, 48, QImage.Format.Format_RGB32)
        img.fill(0x336699)
        mw._on_media("8986870001", "v", mui.jpeg(img, 50))           # no tile/flag for it: ignored
        mw.update_roster({**info, "participants": {"8986870001": {"mic": True},
                                                   "8986870002": {"cam": True, "screen": True}}})
        mw._on_media("8986870002", "v", mui.jpeg(img, 50))
        mw._on_media("8986870002", "s", mui.jpeg(img, 50))
        mw._on_media("8986870002", "a", b"\x00" * mui.FRAME_BYTES)
        self.assertEqual(len(mw.tiles), 2)
        self.assertEqual(len(mui.mix([b"\x01\x00" * 640, b"\x01\x00" * 640])), 1280)
        mw.toggle_screen()                                           # someone else shares: refused
        self.assertFalse(mw.screen_on)
        self.app.processEvents()
        mw.close()
        self.assertIsNone(win.meeting_win)
        self.assertIsNone(self.a.meetings.current)
        win._on_event("transfer", {"fid": "f", "msg_id": "x", "conv": "c", "done": 1, "size": 2, "dir": "in"})
        win._on_event("status", {"text": "hi"})
        win.close()


if __name__ == "__main__":
    unittest.main()
