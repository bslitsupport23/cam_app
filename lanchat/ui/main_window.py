"""Main window: chat list + contacts on the left, conversation on the right."""
from __future__ import annotations

import datetime
import html
import os
import subprocess
import threading
import time
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QDesktopServices, QKeyEvent
from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout,
                               QInputDialog, QLabel, QListWidget, QListWidgetItem, QMainWindow,
                               QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QSplitter,
                               QTabWidget, QTextBrowser, QVBoxLayout, QWidget)

from .. import APP_NAME, VERSION
from ..core import files
from ..core import identity as ident
from ..core import protocol as P
from ..core.node import Node, group_conv, is_group_conv
from .groups import GroupDialog

_STATUS_ICON = {"queued": "🕓", "sent": "✓", "delivered": "✓✓", "downloaded": "✓✓", "failed": "⚠"}


def _human(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return str(n)


def _time(ts_ms: int) -> str:
    try:
        d = datetime.datetime.fromtimestamp(ts_ms / 1000)
    except (OSError, OverflowError, ValueError):     # hostile timestamps must not break the view
        return "?"
    if d.date() == datetime.date.today():
        return d.strftime("%H:%M")
    return d.strftime("%d %b %H:%M")


class Bridge(QObject):
    """Moves node events (network threads) onto the GUI thread."""
    event = Signal(str, object)


class Composer(QPlainTextEdit):
    send = Signal()

    def keyPressEvent(self, e: QKeyEvent):
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (
                e.modifiers() & Qt.KeyboardModifier.ShiftModifier):
            self.send.emit()
            return
        super().keyPressEvent(e)


class MessageWidget(QWidget):
    def __init__(self, win: "MainWindow", msg: dict):
        super().__init__()
        self.win = win
        self.msg = msg
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 3, 8, 3)
        self.bubble = QWidget()
        self.bubble.setObjectName("bubble")
        b = QVBoxLayout(self.bubble)
        b.setContentsMargins(10, 6, 10, 6)
        b.setSpacing(3)
        self.text = QLabel()
        self.text.setWordWrap(True)
        self.text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse |
                                          Qt.TextInteractionFlag.LinksAccessibleByMouse)
        self.text.setOpenExternalLinks(False)
        self.text.linkActivated.connect(self._link)
        self.text.setMaximumWidth(520)
        b.addWidget(self.text)
        self.bar = QProgressBar()
        self.bar.setMaximumHeight(12)
        self.bar.setTextVisible(False)
        self.bar.setVisible(False)
        b.addWidget(self.bar)
        self.meta = QLabel()
        self.meta.setStyleSheet("color:#888; font-size:8pt;")
        b.addWidget(self.meta, alignment=Qt.AlignmentFlag.AlignRight)
        kind = msg.get("dir")
        if kind == "sys":
            lay.addStretch()
            lay.addWidget(self.bubble)
            lay.addStretch()
            self.bubble.setStyleSheet("#bubble{background:#eef1f5;border-radius:8px;}")
        elif kind == "out":
            lay.addStretch()
            lay.addWidget(self.bubble)
            self.bubble.setStyleSheet("#bubble{background:#d9fdd3;border-radius:8px;}")
        else:
            lay.addWidget(self.bubble)
            lay.addStretch()
            self.bubble.setStyleSheet("#bubble{background:#ffffff;border-radius:8px;"
                                      "border:1px solid #e3e3e3;}")
        self.update_msg(msg)

    def update_msg(self, msg: dict):
        self.msg = msg
        win, node = self.win, self.win.node
        parts = []
        if msg.get("dir") == "in" and is_group_conv(msg["conv"]):
            parts.append(f"<b style='color:#2a7ab0'>{html.escape(node.peer_name(msg['from']))}</b>")
        if msg.get("kind") == "file":
            f = msg.get("file") or {}
            line = f"📎 <b>{html.escape(f.get('name', 'file'))}</b> &nbsp;({_human(int(f.get('size', 0)))})"
            path = f.get("path")
            if path and (msg.get("dir") == "out" or msg.get("status") == "received"):
                line += " &nbsp;<a href='open'>Open</a> · <a href='folder'>Show in folder</a>"
            elif msg.get("dir") == "in" and msg.get("status") == "offered":
                line += " &nbsp;<a href='download'>Download</a>"
            parts.append(line)
            if msg.get("dir") == "in" and f.get("unsafe"):
                parts.append("<span style='color:#c0392b'>⚠ This type of file can run programs or "
                             "contact other computers. It was saved with \".unsafe\" added. Only open it "
                             "if you asked for it.</span>")
            if msg.get("status") == "blocked":
                parts.append("<span style='color:#c0392b'>⛔ Blocked: only pictures, PDF, Word, Excel and "
                             "PowerPoint files are allowed (and the content must match the type).</span>")
            elif msg.get("status") == "failed":
                parts.append("<span style='color:#c0392b'>Transfer failed the integrity check.</span>")
        else:
            text = html.escape(msg.get("text", "")).replace("\n", "<br>")
            parts.append(f"<i>{text}</i>" if msg.get("dir") == "sys" else text)
        self.text.setText("<br>".join(parts))
        meta = _time(msg["ts"])
        if msg.get("dir") == "out":
            st = msg.get("status", "")
            icon = _STATUS_ICON.get(st, "")
            if is_group_conv(msg["conv"]) and st != "delivered":
                n = len(msg.get("delivered_to", []))
                if n:
                    icon += f" {n}"
            if st == "downloaded":
                icon = "✓✓ ⬇"
            meta += "  " + icon
        self.meta.setText(meta)
        downloading = msg.get("kind") == "file" and msg.get("dir") == "in" and msg.get("status") == "downloading"
        if downloading:
            self.bar.setVisible(True)
        elif msg.get("dir") != "out":
            self.bar.setVisible(False)

    def progress(self, done: int, size: int):
        self.bar.setMaximum(max(1, size))
        self.bar.setValue(min(done, size))
        self.bar.setVisible(done < size)

    def _link(self, what: str):
        path = (self.msg.get("file") or {}).get("path")
        if what == "download":
            try:
                self.win.node.accept_file(self.msg["id"])
            except ValueError as e:
                QMessageBox.warning(self, APP_NAME, str(e))
            return
        if not path or not Path(path).exists():
            QMessageBox.information(self, APP_NAME, "The file is no longer there.")
            return
        if what == "open":
            if self.msg.get("dir") == "in":
                f = self.msg.get("file") or {}
                warn = ("This file type can run programs on your PC. " if f.get("unsafe") else "")
                if QMessageBox.question(
                        self, APP_NAME, f"{warn}Open \"{Path(path).name}\" from "
                        f"{self.win.node.peer_name(self.msg['from'])}?\n\nOnly open files you expected.",
                ) != QMessageBox.StandardButton.Yes:
                    return
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))
        elif os.name == "nt":
            subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(path).parent)))


class KeyDialog(QDialog):
    """Compare fingerprints (safety numbers) in person or over the phone."""

    def __init__(self, node: Node, mobile: str | None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Verify encryption key")
        lay = QVBoxLayout(self)
        fp_style = "font-family:Consolas,monospace; font-size:12pt;"
        mine = QLabel(f"<b>Your key</b> ({node.me.mobile})<br><span style='{fp_style}'>"
                      f"{self._fmt(node.me.fingerprint)}</span>")
        mine.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(mine)
        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        btns.rejected.connect(self.reject)
        if mobile:
            c = node.contact(mobile) or {}
            pub = P.b64d(c["pub"]) if c.get("pub") else None
            theirs = self._fmt(ident.fingerprint(pub)) if pub else "not connected yet"
            login = (", " + html.escape(c["login"])) if c.get("login") else ""
            other = QLabel(f"<br><b>{html.escape(node.peer_name(mobile))}</b> ({mobile}{login})<br>"
                           f"<span style='{fp_style}'>{theirs}</span>")
            other.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            lay.addWidget(other)
            for k in node.pending_keys(mobile):
                cand = QLabel(f"<br><b style='color:#c0392b'>⚠ A different key also tried to use this number:</b>"
                              f"<br><span style='{fp_style}'>{self._fmt(ident.fingerprint(k))}</span>")
                cand.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                lay.addWidget(cand)
            info = QLabel("Ask your colleague to open this screen and read their numbers out. If they "
                          "match, nobody is in the middle. Then mark the contact as verified.")
            info.setWordWrap(True)
            lay.addWidget(info)
            if pub:
                verified = c.get("verified")
                b = btns.addButton("Remove verification" if verified else "Mark as verified",
                                   QDialogButtonBox.ButtonRole.ActionRole)
                b.clicked.connect(lambda: (node.set_verified(mobile, not verified), self.accept()))
        lay.addWidget(btns)

    @staticmethod
    def _fmt(fp: str) -> str:
        g = fp.split()
        return "<br>".join(" ".join(g[i:i + 4]) for i in range(0, len(g), 4))


class MainWindow(QMainWindow):
    def __init__(self, node: Node, profile):
        super().__init__()
        self.node = node
        self.profile = profile
        self.current: str | None = None
        self._widgets: dict[str, tuple[QListWidgetItem, MessageWidget]] = {}
        self.setWindowTitle(f"{APP_NAME} - {profile.name}")
        self.resize(1000, 680)

        self.bridge = Bridge()
        self.bridge.event.connect(self._on_event, Qt.ConnectionType.QueuedConnection)
        node.on_event = lambda kind, data: self.bridge.event.emit(kind, data)

        split = QSplitter()
        self.setCentralWidget(split)

        # ---- left
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(6, 6, 6, 6)
        me = QLabel(f"<b>{html.escape(profile.name)}</b><br><span style='color:#888'>{node.me.mobile}</span>")
        top = QHBoxLayout()
        top.addWidget(me)
        top.addStretch()
        mykey = QPushButton("🔑")
        mykey.setToolTip("My encryption key")
        mykey.clicked.connect(lambda: KeyDialog(self.node, None, self).exec())
        top.addWidget(mykey)
        ll.addLayout(top)
        self.tabs = QTabWidget()
        self.chats = QListWidget()
        self.chats.itemClicked.connect(lambda it: self.open_conv(it.data(Qt.ItemDataRole.UserRole)))
        self.contacts = QListWidget()
        self.contacts.itemDoubleClicked.connect(lambda it: self.open_conv(it.data(Qt.ItemDataRole.UserRole)))
        self.contacts.itemClicked.connect(lambda it: self.open_conv(it.data(Qt.ItemDataRole.UserRole)))
        self.tabs.addTab(self.chats, "Chats")
        self.tabs.addTab(self.contacts, "Contacts")
        ll.addWidget(self.tabs)
        row = QHBoxLayout()
        newg = QPushButton("👥 New group")
        newg.clicked.connect(self.new_group)
        addip = QPushButton("Add by IP")
        addip.setToolTip("Connect to a colleague directly when the network blocks discovery")
        addip.clicked.connect(self.add_by_ip)
        row.addWidget(newg)
        row.addWidget(addip)
        ll.addLayout(row)
        split.addWidget(left)

        # ---- right
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        head = QHBoxLayout()
        head.setContentsMargins(10, 6, 10, 6)
        self.title = QLabel("")
        self.title.setTextFormat(Qt.TextFormat.PlainText)      # names come from the network
        self.title.setStyleSheet("font-size:12pt; font-weight:600;")
        self.subtitle = QLabel("")
        self.subtitle.setTextFormat(Qt.TextFormat.PlainText)
        self.subtitle.setStyleSheet("color:#888;")
        tl = QVBoxLayout()
        tl.addWidget(self.title)
        tl.addWidget(self.subtitle)
        head.addLayout(tl)
        head.addStretch()
        self.meet_btn = QPushButton("📹 Meeting")
        self.meet_btn.setToolTip("Start a video meeting with screen sharing in this chat")
        self.meet_btn.clicked.connect(self.start_meeting)
        head.addWidget(self.meet_btn)
        self.meeting_win = None
        self.info_btn = QPushButton("")
        self.info_btn.clicked.connect(self._info)
        head.addWidget(self.info_btn)
        rl.addLayout(head)
        self.messages = QListWidget()
        self.messages.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        self.messages.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.messages.setStyleSheet("QListWidget{background:#efeae2; border:none;}")
        rl.addWidget(self.messages, 1)
        self.empty = QTextBrowser()
        self.empty.setHtml(f"<div style='text-align:center; color:#888; margin-top:120px'>"
                           f"<h2>{APP_NAME}</h2><p>Messages stay on the office network and are "
                           f"end-to-end encrypted.<br>Pick a chat or a contact on the left.</p></div>")
        rl.addWidget(self.empty, 1)
        comp = QHBoxLayout()
        comp.setContentsMargins(8, 6, 8, 8)
        self.attach = QPushButton("📎")
        self.attach.setToolTip("Send a file")
        self.attach.clicked.connect(self.send_file)
        self.input = Composer()
        self.input.setPlaceholderText("Type a message (Enter to send, Shift+Enter for a new line)")
        self.input.setMaximumHeight(80)
        self.input.send.connect(self.send_text)
        self.send_btn = QPushButton("Send")
        self.send_btn.clicked.connect(self.send_text)
        comp.addWidget(self.attach)
        comp.addWidget(self.input, 1)
        comp.addWidget(self.send_btn)
        self.composer = QWidget()
        self.composer.setLayout(comp)
        rl.addWidget(self.composer)
        split.addWidget(right)
        split.setSizes([300, 700])

        self.statusBar().showMessage("Looking for colleagues on the LAN…")
        about = QAction("About", self)
        about.triggered.connect(self._about)
        self.menuBar().addAction(about)
        self.notice_text = ""                         # set by main.py (core/notice.py)
        rules = QAction("Rules && privacy", self)
        rules.triggered.connect(self._show_rules)
        self.menuBar().addAction(rules)
        licences = QAction("Licences", self)
        licences.triggered.connect(self._show_licences)
        self.menuBar().addAction(licences)

        self._set_conv_visible(False)
        self.refresh_lists()
        self._tick = QTimer(self)
        self._tick.timeout.connect(self.refresh_lists)
        self._tick.start(5000)
        self._last_input = time.monotonic()
        QApplication.instance().installEventFilter(self)
        self._idle = QTimer(self)
        self._idle.timeout.connect(self._check_idle)
        self._idle.start(15_000)
        lock_act = QAction("Lock", self)
        lock_act.triggered.connect(self.lock)
        self.menuBar().addAction(lock_act)

    # ------------------------------------------------------------------ lists
    def refresh_lists(self):
        convs = self.node.conversations()
        self.chats.clear()
        total_unread = 0
        for c in convs:
            unread = c.get("unread", 0)
            total_unread += unread
            dot = "👥" if c["group"] else ("🟢" if c.get("online") else "⚪")
            badge = f"   ({unread})" if unread else ""
            last = (c.get("last_text") or "").replace("\n", " ")
            if len(last) > 40:
                last = last[:40] + "…"
            it = QListWidgetItem(f"{dot} {c['title']}{badge}\n      {last}")
            it.setData(Qt.ItemDataRole.UserRole, c["id"])
            if unread:
                f = it.font()
                f.setBold(True)
                it.setFont(f)
            self.chats.addItem(it)
            if c["id"] == self.current:
                it.setSelected(True)
        self.contacts.clear()
        online = 0
        for c in self.node.contacts():
            online += c["online"]
            mark = " ✔" if c.get("verified") else ""
            warn = " ⚠ key changed" if c.get("pending") else ""
            it = QListWidgetItem(f"{'🟢' if c['online'] else '⚪'} {c.get('name') or c['mobile']}{mark}{warn}"
                                 f"\n      {c['mobile']}" + (f"  ·  {c['login']}" if c.get("login") else ""))
            it.setData(Qt.ItemDataRole.UserRole, c["mobile"])
            self.contacts.addItem(it)
        self.tabs.setTabText(1, f"Contacts ({online} online)")
        self.tabs.setTabText(0, f"Chats ({total_unread})" if total_unread else "Chats")
        self.setWindowTitle(f"({total_unread}) {APP_NAME} - {self.profile.name}" if total_unread
                            else f"{APP_NAME} - {self.profile.name}")
        self._update_header()

    # ------------------------------------------------------------------ conversation
    def _set_conv_visible(self, on: bool):
        self.messages.setVisible(on)
        self.composer.setVisible(on)
        self.title.setVisible(on)
        self.subtitle.setVisible(on)
        self.info_btn.setVisible(on)
        self.meet_btn.setVisible(on)
        self.empty.setVisible(not on)

    def open_conv(self, conv: str):
        if not conv:
            return
        self.current = conv
        self.node.active_conv = conv
        self.node.open_conv(conv)
        self.node.mark_read(conv)
        self._set_conv_visible(True)
        self.messages.clear()
        self._widgets.clear()
        for m in self.node.history(conv):
            self._add_message(m)
        self.messages.scrollToBottom()
        self._update_header()
        self.input.setFocus()

    def _update_header(self):
        conv = self.current
        if not conv:
            return
        if is_group_conv(conv):
            g = self.node.group(conv[2:]) or {"name": "Group", "members": []}
            self.title.setText("👥 " + g["name"])
            names = ["You" if m == self.node.me.mobile else self.node.peer_name(m) for m in g["members"]]
            on = sum(self.node.is_online(m) for m in g["members"] if m != self.node.me.mobile)
            self.subtitle.setText(f"{len(names)} members, {on} online: " + ", ".join(names[:8]) +
                                  ("…" if len(names) > 8 else ""))
            self.info_btn.setText("Group info")
            left = bool(g.get("left"))
            self.input.setEnabled(not left)
            self.send_btn.setEnabled(not left)
            self.attach.setEnabled(not left)
            self.meet_btn.setEnabled(not left)
            if left:
                self.input.setPlaceholderText("You are no longer a member of this group.")
        else:
            c = self.node.contact(conv) or {}
            self.title.setText(self.node.peer_name(conv))
            state = "online" if self.node.is_online(conv) else "offline - messages will be delivered later"
            ver = "verified ✔" if c.get("verified") else "not verified"
            login = f" · {c['login']}" if c.get("login") else ""
            self.subtitle.setText(f"{conv}{login} · {state} · key {ver}")
            self.info_btn.setText("Verify key")
            for w in (self.input, self.send_btn, self.attach, self.meet_btn):
                w.setEnabled(True)
            self.input.setPlaceholderText("Type a message (Enter to send, Shift+Enter for a new line)")

    def _add_message(self, m: dict):
        w = MessageWidget(self, m)
        it = QListWidgetItem()
        it.setSizeHint(w.sizeHint())
        self.messages.addItem(it)
        self.messages.setItemWidget(it, w)
        self._widgets[m["id"]] = (it, w)

    def _info(self):
        if not self.current:
            return
        if is_group_conv(self.current):
            dlg = GroupDialog(self.node, self.current[2:], self)
            dlg.exec()
        else:
            KeyDialog(self.node, self.current, self).exec()
        self.refresh_lists()

    def send_text(self):
        if not self.current:
            return
        text = self.input.toPlainText().strip()
        if not text:
            return
        try:
            self.node.send_text(self.current, text)
        except ValueError as e:
            QMessageBox.warning(self, APP_NAME, str(e))
            return
        self.input.clear()

    def send_file(self):
        if not self.current:
            return
        patterns = " ".join("*" + e for e in sorted(files.ALLOWED_EXT))
        path, _ = QFileDialog.getOpenFileName(self, "Send a file", "",
                                              f"Pictures, PDF and Office files ({patterns})")
        if not path:
            return
        conv, node = self.current, self.node
        self.statusBar().showMessage(f"Preparing {Path(path).name}…", 5000)

        def work():       # hashing a multi-GB file takes a while: keep the window responsive
            try:
                node.send_file(conv, path)
            except Exception as e:                   # noqa: BLE001 - always tell the user
                node._emit("status", text=f"Cannot send {Path(path).name}: {e}")
        threading.Thread(target=work, name="lc-send-file", daemon=True).start()

    def new_group(self):
        dlg = GroupDialog(self.node, None, self)
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.result_gid:
            self.refresh_lists()
            self.open_conv(group_conv(dlg.result_gid))

    def add_by_ip(self):
        text, ok = QInputDialog.getText(self, "Add by IP", "Colleague's PC address (e.g. 192.168.1.25 or "
                                        "192.168.1.25:47800):")
        if not ok or not text.strip():
            return
        host, _, port = text.strip().partition(":")
        try:
            self.node.connect_ip(host, int(port) if port else P.DEFAULT_TCP_PORT)
            self.statusBar().showMessage(f"Connecting to {host}…", 5000)
        except ValueError as e:
            QMessageBox.warning(self, APP_NAME, str(e))

    def _about(self):
        QMessageBox.about(self, APP_NAME,
                          f"<b>{APP_NAME} {VERSION}</b><br>Peer-to-peer office messenger.<br>"
                          f"Works only on the private LAN (10.x, 172.16-31.x, 192.168.x, 169.254.x); "
                          f"public addresses are refused.<br>Message content is end-to-end encrypted "
                          f"(X25519 + Ed25519 + ChaCha20-Poly1305); history is encrypted on disk.<br><br>"
                          f"Listening on TCP port {self.node.tcp_port}.")

    def _show_rules(self):
        from lanchat.core import notice
        from .notice import NoticeDialog
        text = self.notice_text or notice.notice_text(self.node.retention_days, "(see IT)")
        NoticeDialog(text, accept_needed=False, parent=self).exec()

    def _show_licences(self):
        from lanchat.core import licences
        from .notice import NoticeDialog
        dlg = NoticeDialog(licences.notice_text(), accept_needed=False, parent=self)
        dlg.setWindowTitle(f"{APP_NAME} - third-party licences")
        dlg.exec()

    # ------------------------------------------------------------------ events
    def _on_event(self, kind: str, data: dict):
        if kind == "message":
            m = data.get("msg")
            if not m:
                return
            if m["conv"] == self.current:
                if m["id"] in self._widgets:
                    it, w = self._widgets[m["id"]]
                    w.update_msg(m)
                    it.setSizeHint(w.sizeHint())
                else:
                    bar = self.messages.verticalScrollBar()
                    at_bottom = bar.value() >= bar.maximum() - 40
                    self._add_message(m)
                    if at_bottom or m.get("dir") == "out":
                        self.messages.scrollToBottom()
            if m.get("dir") == "in" and (m["conv"] != self.current or not self.isActiveWindow()):
                QApplication.alert(self)
            self._schedule_refresh()
        elif kind == "transfer":
            if data.get("conv") == self.current and data.get("msg_id") in self._widgets:
                it, w = self._widgets[data["msg_id"]]
                w.progress(int(data["done"]), int(data["size"]))
                it.setSizeHint(w.sizeHint())
            if data["done"] < data["size"]:
                self.statusBar().showMessage(
                    f"{'Sending' if data['dir'] == 'out' else 'Receiving'} file: "
                    f"{_human(int(data['done']))} / {_human(int(data['size']))}", 3000)
        elif kind == "key_changed":
            self._key_changed(data["mobile"])
        elif kind == "meeting":
            self._on_meeting(data.get("event"), data.get("meeting") or {})
        elif kind == "status":
            self.statusBar().showMessage(data.get("text", ""), 8000)
        elif kind == "purged":
            self.statusBar().showMessage(f"{data.get('count', 0)} old message(s) deleted "
                                         f"(retention {self.node.retention_days} days).", 10000)
            if self.current:                          # redraw only: no focus change, no mark-read
                self.messages.clear()
                self._widgets.clear()
                for m in self.node.history(self.current):
                    self._add_message(m)
            self._schedule_refresh()
        else:   # peer, conv, group
            self._schedule_refresh()

    def _schedule_refresh(self):
        if not getattr(self, "_refresh_pending", False):
            self._refresh_pending = True
            QTimer.singleShot(150, self._do_refresh)

    def _do_refresh(self):
        self._refresh_pending = False
        self.refresh_lists()

    def _key_changed(self, mobile: str):
        warned = getattr(self, "_warned", set())
        self._warned = warned
        if mobile in warned:
            return
        warned.add(mobile)
        name = self.node.peer_name(mobile)
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Security warning")
        box.setTextFormat(Qt.TextFormat.PlainText)            # never render network data as HTML
        cands = self.node.pending_keys(mobile)
        lines = [f"Someone using the number {mobile} (\"{name}\") connected with a DIFFERENT "
                 "encryption key than the one you trusted before.",
                 "",
                 "This happens when they reinstall LAN Chat or use a new PC, but it can also mean "
                 "someone else is pretending to be them. Nothing is sent to this number until you "
                 "accept a key.",
                 ""]
        if len(cands) > 1:
            lines += [f"WARNING: {len(cands)} different keys tried to use this number. At most one "
                      "of them is genuine.", ""]
        for i, k in enumerate(cands, 1):
            lines.append(f"New key {i}: {ident.fingerprint(k)}")
        lines += ["", "Ask your colleague to open the 🔑 screen on their PC and read out their key. "
                  "Accept only a key whose numbers match exactly."]
        box.setText("\n".join(lines))
        buttons = {}
        for i, k in enumerate(cands, 1):
            b = box.addButton(f"Numbers match key {i} - accept" if len(cands) > 1 else "Numbers match - accept",
                              QMessageBox.ButtonRole.DestructiveRole)
            buttons[b] = k
        box.addButton("Not now", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        chosen = buttons.get(box.clickedButton())
        if chosen is not None:
            try:
                self.node.accept_new_key(mobile, chosen)
            except ValueError as e:
                QMessageBox.warning(self, APP_NAME, str(e))
        warned.discard(mobile)
        self.refresh_lists()

    # ------------------------------------------------------------------ meetings
    def start_meeting(self):
        if not self.current:
            return
        if self.meeting_win is not None:
            self.meeting_win.raise_()
            self.meeting_win.activateWindow()
            return
        try:
            info = self.node.meetings.start(self.current)
        except ValueError as e:
            QMessageBox.warning(self, APP_NAME, str(e))
            return
        self._open_meeting(info)

    def _open_meeting(self, info: dict, devices: bool = True):
        from .meeting import MeetingWindow
        try:
            self.meeting_win = MeetingWindow(self, info, devices=devices)
        except Exception as e:                       # noqa: BLE001 - never stay "in a meeting"
            self.meeting_win = None
            self.node.meetings.leave()
            QMessageBox.warning(self, APP_NAME, f"The meeting window could not be opened:\n{e}")
            return
        self.meeting_win.show()

    def meeting_closed(self, win):
        if self.meeting_win is win:
            self.meeting_win = None
        # keep a reference until Qt has finished closing it (deleting a widget inside its
        # own closeEvent / clicked handler can crash PySide)
        self._closed_meeting = win
        QTimer.singleShot(0, lambda: setattr(self, "_closed_meeting", None))

    def _meeting_matches(self, info: dict) -> bool:
        w = self.meeting_win
        return w is not None and w.info.get("mid") == info.get("mid")

    def _on_meeting(self, event: str, info: dict):
        if event == "invite":
            self._on_invite(info)
        elif event == "roster" and self._meeting_matches(info):
            self.meeting_win.update_roster(info)
        elif event == "ended" and self._meeting_matches(info):
            if not info.get("is_host"):
                self.statusBar().showMessage("The meeting has ended.", 8000)
            self.meeting_win.meeting_ended()

    def _on_invite(self, info: dict):
        host = self.node.peer_name(info["host"])
        if self.meeting_win is not None or getattr(self, "_locked", False) or getattr(self, "_invite_open", False):
            # never stack prompts (a hostile member could flood them) and never over the lock
            self.statusBar().showMessage(f"{host} started a meeting ({info['title']}). "
                                         "Open the chat and press 📹 Meeting to join later.", 15000)
            return
        QApplication.alert(self)
        box = QMessageBox(self)
        box.setWindowTitle("Meeting")
        box.setTextFormat(Qt.TextFormat.PlainText)       # names come from the network
        box.setText(f"{host} started a meeting:\n{info['title']}\n\nJoin now?")
        join = box.addButton("📹 Join", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Not now", QMessageBox.ButtonRole.RejectRole)
        self._invite_open = True
        try:
            box.exec()
        finally:
            self._invite_open = False
        if box.clickedButton() is join:
            try:
                self._open_meeting(self.node.meetings.join(info["mid"]))
            except ValueError as e:
                QMessageBox.warning(self, APP_NAME, str(e))
        else:
            self.node.meetings.decline(info["mid"])

    # ------------------------------------------------------------------ idle lock
    IDLE_LOCK_MS = 10 * 60 * 1000

    def eventFilter(self, obj, ev):
        if ev.type() in (QEvent.Type.MouseButtonPress, QEvent.Type.KeyPress, QEvent.Type.Wheel):
            self._last_input = time.monotonic()
        return False

    def _check_idle(self):
        if getattr(self, "_locked", False):
            return
        if self.meeting_win is not None:            # watching / listening to a meeting is not idle
            self._last_input = time.monotonic()
            return
        if (time.monotonic() - getattr(self, "_last_input", time.monotonic())) * 1000 >= self.IDLE_LOCK_MS:
            self.lock()

    def lock(self):
        """Hide everything and ask for the OTP again (the network keeps running).

        A meeting is left first: camera, microphone and screen sharing must never keep
        running behind a locked window."""
        from .login import LoginDialog
        self._locked = True
        self.node.audit.event("app_locked")
        if self.meeting_win is not None:
            self.meeting_win.close()                 # leaves the meeting (or ends it, if host)
            self.statusBar().showMessage("You left the meeting because LAN Chat was locked.", 15000)
        self.centralWidget().setVisible(False)
        try:
            while True:
                dlg = LoginDialog(self.profile, self)
                dlg.setWindowTitle("LAN Chat - locked")
                if dlg.exec() == QDialog.DialogCode.Accepted:
                    break
                if QMessageBox.question(self, APP_NAME, "Quit LAN Chat?") == QMessageBox.StandardButton.Yes:
                    QApplication.quit()
                    return
        finally:
            self._locked = False
            self._last_input = time.monotonic()
        self.centralWidget().setVisible(True)

    def closeEvent(self, e):
        self.node.on_event = None
        if self.meeting_win is not None:
            self.meeting_win.close()
        super().closeEvent(e)
