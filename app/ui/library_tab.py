"""Library tab: search, details, in-app playback, export, verify, secure delete.

Thumbnails and transcripts are decrypted in memory only.
"""
from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QFileDialog, QHBoxLayout,
                               QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu,
                               QMessageBox, QPushButton, QSplitter, QTextEdit, QVBoxLayout, QWidget)

from .. import exporters
from ..config import network_path_problem
from ..store import TRANSCRIPT
from .player import PlayerDialog

_STATUS = {"ready": "", "transcribing": "  ⏳ transcribing", "partial": "  ⚠ partial",
           "recovered": "  ♻ recovered", "imported": "  ⇪ imported", "compressed": "  ▣ compressed"}
_DANGER = ("QPushButton{background:#c0392b;color:white;padding:6px 14px;border:none;border-radius:4px;}"
           "QPushButton:hover{background:#a93226;}QPushButton:disabled{background:#2c3038;color:#777;}")


class _Sig(QObject):
    done = Signal(str, str)   # (title, message)


def _fmt_dur(sec: float) -> str:
    s = int(sec)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


class LibraryTab(QWidget):
    NOTES_AUTOSAVE_MS = 800

    def __init__(self, app_state):
        super().__init__()
        self.app = app_state
        self.selected = None
        self._sig = _Sig()
        self._sig.done.connect(self._bg_done)
        self._signature = None
        self._notes_dirty: str | None = None
        self._notes_timer = QTimer(self, singleShot=True, interval=self.NOTES_AUTOSAVE_MS)
        self._notes_timer.timeout.connect(self._flush_notes)
        self._search_timer = QTimer(self, singleShot=True, interval=250)
        self._search_timer.timeout.connect(self.refresh)

        lay = QVBoxLayout(self)
        bar = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search titles, transcripts, notes, tags…  (Ctrl+F)")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _: self._search_timer.start())
        self.chk_star = QCheckBox("Starred only")
        self.chk_star.stateChanged.connect(self.refresh)
        bar.addWidget(self.search)
        bar.addWidget(self.chk_star)
        lay.addLayout(bar)

        split = QSplitter(Qt.Orientation.Horizontal)
        self.list = QListWidget()
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.list.currentItemChanged.connect(lambda cur, _prev: cur and self._show(cur))
        self.list.itemActivated.connect(lambda _: self._play())
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._context)
        split.addWidget(self.list)

        pane = QWidget()
        pl = QVBoxLayout(pane)
        self.lbl_title = QLabel("Select a meeting")
        self.lbl_title.setStyleSheet("font-size:14pt;font-weight:bold;")
        self.lbl_info = QLabel()
        self.lbl_info.setWordWrap(True)
        self.thumb = QLabel()
        self.thumb.setMaximumHeight(200)
        self.thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.txt = QTextEdit(readOnly=True)
        self.txt.setPlaceholderText("Transcript will appear here…")
        nrow = QHBoxLayout()
        nrow.addWidget(QLabel("Notes:"))
        self.lbl_status = QLabel("")
        self.lbl_status.setStyleSheet("color:#888;font-size:11px;")
        nrow.addStretch()
        nrow.addWidget(self.lbl_status)
        self.notes = QTextEdit()
        self.notes.setPlaceholderText("Add notes… (encrypted, saved automatically)")
        self.notes.setMaximumHeight(90)
        self.notes.textChanged.connect(self._notes_changed)
        self.notes.installEventFilter(self)
        for w in (self.lbl_title, self.lbl_info, self.thumb, self.txt):
            pl.addWidget(w)
        pl.addLayout(nrow)
        pl.addWidget(self.notes)

        row = QHBoxLayout()
        self.b_play = QPushButton("▶ Play")
        self.b_play.clicked.connect(self._play)
        self.b_star = QPushButton("★ Star")
        self.b_star.clicked.connect(self._star)
        self.b_rename = QPushButton("Rename…")
        self.b_rename.clicked.connect(self._rename)
        self.b_export = QPushButton("Export…")
        self.b_export.clicked.connect(self._export_menu)
        self.b_redo = QPushButton("Re-transcribe…")
        self.b_redo.setToolTip("Transcribe this meeting again (choose Hindi / English / Auto)")
        self.b_redo.clicked.connect(self._retranscribe_menu)
        self.b_verify = QPushButton("Verify")
        self.b_verify.setToolTip("Check that this recording has not been modified or corrupted")
        self.b_verify.clicked.connect(self._verify)
        self.b_del = QPushButton("Secure delete")
        self.b_del.setStyleSheet(_DANGER)
        self.b_del.clicked.connect(self._delete)
        self._buttons = (self.b_play, self.b_star, self.b_rename, self.b_export, self.b_redo,
                         self.b_verify, self.b_del)
        for b in self._buttons:
            row.addWidget(b)
        pl.addLayout(row)
        split.addWidget(pane)
        split.setSizes([380, 680])
        lay.addWidget(split)

        QShortcut(QKeySequence("Ctrl+F"), self, activated=self.search.setFocus)
        QShortcut(QKeySequence("Delete"), self.list, activated=self._delete)
        self._enable(False)
        self.refresh()

    # ------------------------------------------------------------ list
    def showEvent(self, e):
        super().showEvent(e)
        self.refresh()

    def _sig_now(self):
        return tuple((m.id, m.status, bool(m.transcript_text), m.starred, m.title) for m in self.app.lib.all())

    def maybe_refresh(self):
        if self.isVisible() and self._sig_now() != self._signature:
            self.refresh()

    def refresh(self):
        self._flush_notes()
        keep = self.selected.id if self.selected else None
        q = self.search.text().strip()
        items = self.app.lib.search(q, starred_only=self.chk_star.isChecked())
        self._signature = self._sig_now()
        self.list.blockSignals(True)
        self.list.clear()
        if not items:
            ph = QListWidgetItem("No meetings yet - recordings appear here automatically." if not q
                                 else f"No results for '{q}'")
            ph.setFlags(Qt.ItemFlag.NoItemFlags)
            self.list.addItem(ph)
        current = None
        for m in items:
            star = "★ " if m.starred else "   "
            lang = f" · {m.language}" if m.language else ""
            it = QListWidgetItem(f"{star}{m.stamp}   {_fmt_dur(m.duration)}   {m.peak_people}👤{lang}"
                                 f"{_STATUS.get(m.status, '')}")
            it.setData(Qt.ItemDataRole.UserRole, m.id)
            self.list.addItem(it)
            if m.id == keep:
                current = it
        self.list.blockSignals(False)
        if current is not None:
            self.list.setCurrentItem(current)
            self._show(current)
        elif keep is not None:
            self.selected = None
            self._clear_details()

    def _clear_details(self):
        self.lbl_title.setText("Select a meeting")
        self.lbl_info.clear()
        self.thumb.clear()
        self.txt.clear()
        self.notes.blockSignals(True)
        self.notes.clear()
        self.notes.blockSignals(False)
        self._enable(False)

    def _enable(self, on: bool):
        for b in self._buttons:
            b.setEnabled(on)

    def _show(self, item):
        mid = item.data(Qt.ItemDataRole.UserRole)
        if not mid:
            return
        self._flush_notes()
        m = self.app.lib.get(mid)
        if m is None:
            return
        self.selected = m
        self._enable(True)
        self.lbl_title.setText(m.stamp)
        info = (f"Duration {_fmt_dur(m.duration)}  ·  up to {m.peak_people} people  ·  "
                f"language {m.language or '—'}  ·  {m.video_size / 1e6:.0f} MB encrypted  ·  {m.trigger}")
        if m.note:
            info += f"\n⚠ {m.note}"
        self.lbl_info.setText(info)
        jpg = self.app.store.load_thumb(m.id, 1, m.root)
        pm = QPixmap()
        if jpg and pm.loadFromData(jpg):
            self.thumb.setPixmap(pm.scaledToHeight(200, Qt.TransformationMode.SmoothTransformation))
        else:
            self.thumb.setText("(no preview)")
        if m.transcript_text:
            self.txt.setHtml(self._transcript_html(m))
        elif m.status == "transcribing":
            self.txt.setPlainText("Transcribing… (runs offline in the background)")
        else:
            self.txt.setPlainText("(No transcript)")
        self.notes.blockSignals(True)
        self.notes.setPlainText(m.notes or "")
        self.notes.blockSignals(False)
        self.b_star.setText("★ Unstar" if m.starred else "★ Star")

    def _transcript_html(self, m) -> str:
        import html
        doc = None
        try:
            doc = self.app.store.load_json(m.id, TRANSCRIPT, m.root)
        except Exception:
            pass
        parts = []
        summ = (doc or {}).get("summary") or {}

        stats = summ.get("stats") or {}
        if stats:
            chips = []
            if stats.get("talk_ratio") is not None:
                chips.append(f"talk {int(stats['talk_ratio'] * 100)}%")
            if stats.get("wpm"):
                chips.append(f"{stats['wpm']:.0f} wpm")
            if stats.get("engagement") is not None:
                chips.append(f"engagement {stats['engagement']}")
            if stats.get("long_pauses"):
                chips.append(f"{stats['long_pauses']} long pauses")
            if chips:
                parts.append("<p style='color:#888;font-size:11px;margin:4px 0;'>"
                             + html.escape(" · ".join(chips)) + "</p>")

        def _ts(t: float) -> str:
            n = int(t)
            return f"{n // 60}:{n % 60:02d}"

        def _bullets(heading, items, body, color="#1e5bd8"):
            if not items:
                return
            parts.append(f"<h3 style='color:{color};margin-top:12px;'>{heading}</h3><ul>")
            for p in items:
                parts.append(f"<li><span style='color:#888'>[{_ts(p.get('t', 0))}]</span> "
                             f"{body(p)}</li>")
            parts.append("</ul>")

        if summ.get("points"):
            _bullets("Summary", summ["points"], lambda p: html.escape(p.get("text", "")))
        if summ.get("actions"):
            _bullets("Action items", summ["actions"],
                     lambda p: "<b>" + html.escape(p.get("text", "")) + "</b>", color="#b36b00")
        if summ.get("decisions"):
            _bullets("Decisions", summ["decisions"], lambda p: html.escape(p.get("text", "")),
                     color="#2d862d")
        if summ.get("questions"):
            _bullets("Open questions", summ["questions"], lambda p: html.escape(p.get("text", "")),
                     color="#7a1fa2")

        if summ.get("chapters"):
            parts.append("<h3 style='margin-top:12px;'>Chapters</h3><ul>")
            for ch in summ["chapters"]:
                kw = ch.get("keywords") or []
                extra = f" <span style='color:#888'>— {html.escape(', '.join(kw))}</span>" if kw else ""
                parts.append(f"<li><span style='color:#888'>[{_ts(ch.get('start', 0))}"
                             f" - {_ts(ch.get('end', 0))}]</span> "
                             f"<b>{html.escape(ch.get('title', 'Discussion'))}</b>{extra}</li>")
            parts.append("</ul>")

        if summ.get("names"):
            tags = ", ".join(f"{html.escape(n.get('name',''))} ({n.get('count',0)}×)"
                             for n in summ["names"])
            parts.append(f"<p><b>People:</b> {tags}</p>")
        if summ.get("dates"):
            dts = ", ".join(html.escape(d.get("phrase", "")) for d in summ["dates"])
            parts.append(f"<p><b>Dates / times:</b> {dts}</p>")
        if summ.get("numbers"):
            nums = ", ".join(html.escape(n.get("value", "")) for n in summ["numbers"])
            parts.append(f"<p><b>Numbers:</b> {nums}</p>")
        if summ.get("keywords"):
            parts.append("<p><b>Topics:</b> " + html.escape(", ".join(summ["keywords"])) + "</p>")

        parts.append("<h3 style='margin-top:12px;'>Transcript</h3>")
        parts.append("<p>" + html.escape(m.transcript_text or "").replace("\n", "<br>") + "</p>")
        return "".join(parts)

    def open_meeting(self, mid: str, play: bool = False):
        """Select a meeting (used when a notification is clicked)."""
        self.search.clear()
        self.chk_star.setChecked(False)
        self.refresh()
        for i in range(self.list.count()):
            it = self.list.item(i)
            if it.data(Qt.ItemDataRole.UserRole) == mid:
                self.list.setCurrentItem(it)
                self._show(it)
                if play:
                    self._play()
                return

    # ------------------------------------------------------------ notes
    def _notes_changed(self):
        if self.selected:
            self._notes_dirty = self.selected.id
            self.lbl_status.setText("Saving…")
            self._notes_timer.start()

    def _flush_notes(self):
        if not self._notes_dirty:
            return
        mid, self._notes_dirty = self._notes_dirty, None
        self.app.lib.set_notes(mid, self.notes.toPlainText())
        self.lbl_status.setText("Saved (encrypted) ✓")
        QTimer.singleShot(1500, lambda: self.lbl_status.setText(""))

    def flush(self):
        self._flush_notes()

    def eventFilter(self, obj, ev):
        if obj is self.notes and ev.type() == QEvent.Type.FocusOut:
            self._flush_notes()
        return super().eventFilter(obj, ev)

    # ------------------------------------------------------------ actions
    def _play(self):
        if self.selected:
            PlayerDialog(self.app, self.selected, self.window()).show()

    def _star(self):
        if self.selected:
            self.app.lib.star(self.selected.id, not self.selected.starred)
            self.refresh()

    def _rename(self):
        if not self.selected:
            return
        title, ok = QInputDialog.getText(self, "Rename meeting", "Title:", text=self.selected.title or "")
        if ok:
            self.app.lib.set_title(self.selected.id, title)
            self.refresh()

    def _retranscribe_menu(self):
        if not self.selected:
            return
        menu = QMenu(self)
        for label, lang in (("Hindi / Hinglish", "hi"), ("English", "en"), ("Auto (Hindi or English)", "auto")):
            menu.addAction(label, lambda l=lang: self._retranscribe(l))
        menu.exec(self.b_redo.mapToGlobal(self.b_redo.rect().bottomLeft()))

    def _retranscribe(self, lang: str):
        m = self.selected
        if not m:
            return
        self.app.lib.set_status(m.id, "transcribing")
        self.app.trans.enqueue(m.id, lang)
        self.app.audit.append("retranscribe_requested", meeting=m.id, language=lang)
        self.lbl_status.setText("Transcribing again in the background - you'll get a notification.")
        self.refresh()

    def _verify(self):
        m = self.selected
        if not m:
            return
        self.lbl_status.setText("Verifying…")

        def work():
            ok, why = self.app.store.verify(m.id, m.video_sha256, m.root)
            self.app.audit.append("meeting_verified", meeting=m.id, ok=ok)
            self._sig.done.emit("Verify", ("✔ " + m.stamp + ": unmodified and readable.") if ok
                                else ("✖ " + m.stamp + " FAILED: " + why))

        threading.Thread(target=work, daemon=True).start()

    def _delete(self):
        self._flush_notes()
        ids = [it.data(Qt.ItemDataRole.UserRole) for it in self.list.selectedItems()
               if it.data(Qt.ItemDataRole.UserRole)]
        if not ids and self.selected:
            ids = [self.selected.id]
        if not ids:
            return
        if QMessageBox.question(self, "Secure delete",
                                f"Permanently and securely delete {len(ids)} meeting(s)?\n"
                                "This cannot be undone.",
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
                                ) != QMessageBox.StandardButton.Yes:
            return
        metas = [self.app.lib.get(i) for i in ids]
        for m in metas:
            if m:
                self.app.lib.remove(m.id)
        self.selected = None
        self._clear_details()
        self.refresh()
        self.lbl_status.setText("Securely deleting…")

        def work():
            for m in metas:
                if m:
                    ok = self.app.store.shred(m.id, m.root)
                    self.app.audit.append("meeting_deleted", meeting=m.id, reason="user", secure=ok)
            self._sig.done.emit("", f"{len(metas)} meeting(s) securely deleted.")

        threading.Thread(target=work, daemon=True).start()

    def _export_menu(self):
        if not self.selected:
            return
        menu = QMenu(self)
        menu.addAction("Video as MP4 (unencrypted copy)…", self._export_video)
        menu.addSeparator()
        has_tr = bool(self.selected.transcript_text)
        for label, fmt in (("Transcript as Markdown (.md)…", "md"), ("Transcript as SubRip (.srt)…", "srt"),
                           ("Transcript as WebVTT (.vtt)…", "vtt"), ("Transcript as text (.txt)…", "txt")):
            a = menu.addAction(label, lambda f=fmt: self._export_transcript(f))
            a.setEnabled(has_tr)
        a = menu.addAction("Copy transcript to clipboard", self._copy_transcript)
        a.setEnabled(has_tr)
        menu.exec(self.b_export.mapToGlobal(self.b_export.rect().bottomLeft()))

    def _confirm_plain_export(self) -> bool:
        return QMessageBox.warning(
            self, "Export leaves the vault",
            "The exported file will NOT be encrypted. Anyone who can access that file can open it, "
            "and this export is recorded in the audit log.\n\nContinue?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes

    def _export_video(self):
        m = self.selected
        if not m or not self._confirm_plain_export():
            return
        name = "".join(c if c.isalnum() or c in " -_" else "_" for c in m.stamp).strip()
        path, _ = QFileDialog.getSaveFileName(self, "Export video", str(Path.home() / "Documents" / f"{name}.mp4"),
                                              "MP4 video (*.mp4)")
        if not path:
            return
        if network_path_problem(path):
            QMessageBox.warning(self, "Export", network_path_problem(path))
            return
        self.lbl_status.setText("Exporting…")

        def work():
            try:
                self.app.store.decrypt_to_mp4(m.id, Path(path), m.root)
                self.app.audit.append("meeting_exported", meeting=m.id, what="video")
                self._sig.done.emit("Export", f"Saved to {path}")
            except Exception as e:
                self._sig.done.emit("Export failed", str(e)[:400])

        threading.Thread(target=work, daemon=True).start()

    def _transcript(self):
        m = self.selected
        return self.app.store.load_json(m.id, TRANSCRIPT, m.root) if m else None

    def _export_transcript(self, fmt):
        m = self.selected
        t = self._transcript()
        if not t or not self._confirm_plain_export():
            return
        name = "".join(c if c.isalnum() or c in " -_" else "_" for c in m.stamp).strip()
        path, _ = QFileDialog.getSaveFileName(self, "Export transcript",
                                              str(Path.home() / "Documents" / f"{name}.{fmt}"))
        if not path:
            return
        if network_path_problem(path):
            QMessageBox.warning(self, "Export", network_path_problem(path))
            return
        Path(path).write_text(exporters.render(t, fmt, title=m.stamp), encoding="utf-8")
        self.app.audit.append("meeting_exported", meeting=m.id, what=f"transcript_{fmt}")
        self.lbl_status.setText("Exported ✓")

    _CLIPBOARD_TTL_MS = 30_000
    # Snapshots of any transcript still waiting for its auto-clear timer.
    # On app shutdown the Qt event loop stops and QTimer.singleShot callbacks
    # are discarded; we read this set from main/AppState shutdown to clear
    # the clipboard before the process exits so a transcript cannot linger
    # on a kiosk machine after the app closes.
    _pending_clipboard_snapshots: set[str] = set()

    def _copy_transcript(self):
        t = self._transcript()
        if not t:
            return
        text = exporters.to_text(t)
        cb = QApplication.clipboard()
        cb.setText(text)
        self.app.audit.append("transcript_copied", meeting=self.selected.id,
                              auto_clear_ms=self._CLIPBOARD_TTL_MS)
        self.lbl_status.setText("Copied — clipboard will auto-clear in 30 s")

        # Only clear if the clipboard still holds OUR text; the user may have
        # copied something else in the meantime and we must not stomp on it.
        snapshot = text
        LibraryTab._pending_clipboard_snapshots.add(snapshot)

        def _clear():
            try:
                if cb.text() == snapshot:
                    cb.clear()
                    self.lbl_status.setText("Clipboard cleared.")
            finally:
                LibraryTab._pending_clipboard_snapshots.discard(snapshot)
        QTimer.singleShot(self._CLIPBOARD_TTL_MS, _clear)

    @classmethod
    def clear_pending_clipboard_at_exit(cls) -> int:
        """If the Qt event loop quits inside the auto-clear window the pending
        singleShot timer is dropped and the transcript sits in the OS
        clipboard indefinitely.  main/AppState shutdown must call this to
        clear anything still outstanding.

        Returns the number of snapshots that were still pending.
        """
        snaps = set(cls._pending_clipboard_snapshots)
        cls._pending_clipboard_snapshots.clear()
        if not snaps:
            return 0
        try:
            cb = QApplication.clipboard()
            if cb is None:
                return len(snaps)
            try:
                current = cb.text()
            except Exception:
                current = ""
            if current and current in snaps:
                cb.clear()
        except Exception:
            __import__("logging").getLogger(__name__).exception(
                "could not clear transcript clipboard at exit")
        return len(snaps)

    def _bg_done(self, title: str, msg: str):
        self.lbl_status.setText("")
        if title:
            QMessageBox.information(self, title, msg)
        else:
            self.lbl_status.setText(msg)
        self.refresh()

    def _context(self, pos):
        it = self.list.itemAt(pos)
        if it is None or not it.data(Qt.ItemDataRole.UserRole):
            return
        self.list.setCurrentItem(it)
        menu = QMenu(self)
        menu.addAction("Play", self._play)
        menu.addAction("Rename…", self._rename)
        menu.addAction("Star / unstar", self._star)
        menu.addAction("Verify", self._verify)
        redo = menu.addMenu("Re-transcribe")
        for label, lang in (("Hindi / Hinglish", "hi"), ("English", "en"), ("Auto (Hindi or English)", "auto")):
            redo.addAction(label, lambda l=lang: self._retranscribe(l))
        menu.addAction("Export…", self._export_menu)
        menu.addSeparator()
        menu.addAction("Secure delete", self._delete)
        menu.exec(self.list.mapToGlobal(pos))
