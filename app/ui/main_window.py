"""Main window: Live / Library / Settings / Security, with PIN lock."""
from __future__ import annotations

import logging
import shutil
import threading
import time
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QCloseEvent, QColor, QIcon, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (QApplication, QDialog, QLabel, QMainWindow, QMenu, QMessageBox, QStyle,
                               QSystemTrayIcon, QTabWidget)

from ..security import winapi
from .insights_tab import InsightsTab
from .library_tab import LibraryTab
from .live_tab import LiveTab
from .lock_dialog import UnlockDialog
from .security_tab import SecurityTab
from .nav import SideNav
from .. import branding
from .settings_tab import SettingsTab

log = logging.getLogger(__name__)


def _tray_pixmap(recording: bool, locked: bool = False) -> QPixmap:
    """Brand icon + live state: red dot while recording, lock badge while locked."""
    size = 64
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    base = QPixmap(str(branding.ICON_PNG))
    if not base.isNull():
        p.drawPixmap(0, 0, base.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio,
                                       Qt.TransformationMode.SmoothTransformation))
    else:
        p.setBrush(QColor("#1e5bd8"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(2, 2, size - 4, size - 4, 12, 12)
    if recording:
        p.setPen(QColor("white"))
        p.setBrush(QColor("#e02424"))
        p.drawEllipse(34, 34, 28, 28)
    if locked:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#111827"))
        p.drawRoundedRect(2, 36, 24, 26, 5, 5)
        p.setBrush(QColor("#f3f4f6"))
        p.drawRect(7, 46, 14, 11)
        p.setPen(QColor("#f3f4f6"))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(8, 38, 12, 14, 0, 180 * 16)
    p.end()
    return pm


class _ActivityFilter(QObject):
    """Counts any keyboard/mouse input in the app as activity (for auto-lock)."""

    def __init__(self, win):
        super().__init__()
        self.win = win

    def eventFilter(self, obj, ev):
        if ev.type() in (QEvent.Type.KeyPress, QEvent.Type.MouseButtonPress,
                         QEvent.Type.MouseMove, QEvent.Type.Wheel):
            self.win.last_activity = time.monotonic()
        return False


class _Sig(QObject):
    migrated = Signal(int, int)


class MainWindow(QMainWindow):
    def __init__(self, app_state):
        super().__init__()
        self.app = app_state
        self._base_title = "Meeting Recorder"
        self._was_recording = False
        self._tray_key = None
        self._tray_hint_shown = False
        self.locked = True                  # unlocked explicitly after PIN entry
        self._unlocking = False
        self._legacy_checked = False
        self.last_activity = time.monotonic()
        self._sig = _Sig()
        self._sig.migrated.connect(self._migrated)

        self.setWindowTitle(self._base_title)
        self.setWindowIcon(branding.app_icon())
        self.resize(1180, 760)

        self.tabs = SideNav()
        self.live_tab = LiveTab(app_state)
        self.library_tab = LibraryTab(app_state)
        self.insights_tab = InsightsTab(app_state)
        self.settings_tab = SettingsTab(app_state, self)
        self.security_tab = SecurityTab(app_state, self)
        st = self.style()
        self.tabs.addTab(self.live_tab, st.standardIcon(QStyle.StandardPixmap.SP_MediaPlay), "Live")
        self.tabs.addTab(self.library_tab, st.standardIcon(QStyle.StandardPixmap.SP_DirIcon), "Library")
        self.tabs.addTab(self.insights_tab,
                         st.standardIcon(QStyle.StandardPixmap.SP_FileDialogContentsView), "Insights")
        self.tabs.addTab(self.settings_tab, st.standardIcon(QStyle.StandardPixmap.SP_FileDialogDetailedView),
                         "Settings")
        shield = st.standardIcon(QStyle.StandardPixmap.SP_VistaShield)
        if shield.isNull() or not shield.availableSizes():
            shield = st.standardIcon(QStyle.StandardPixmap.SP_DialogApplyButton)
        self.tabs.addTab(self.security_tab, shield, "Security")
        self.setCentralWidget(self.tabs)
        SP = QStyle.StandardPixmap
        self.tabs.add_footer_button("Help  (F1)", self.show_help, icon=st.standardIcon(SP.SP_DialogHelpButton))
        self.tabs.add_footer_button("About", self.show_about, icon=st.standardIcon(SP.SP_MessageBoxInformation))
        self.tabs.add_footer_button("Support report…", self.export_support_report,
                                    "Logs + system info for IT - never recordings or keys",
                                    icon=st.standardIcon(SP.SP_FileDialogContentsView))
        self.tabs.add_footer_button("Lock  (Ctrl+L)", lambda: self.lock("manual"),
                                    icon=QIcon(_tray_pixmap(False, True)))

        self._setup_statusbar()
        self.tray = None
        self._setup_tray()
        self._setup_shortcuts()

        self._filter = _ActivityFilter(self)
        QApplication.instance().installEventFilter(self._filter)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._update)
        self.timer.start(100)
        self.lock_timer = QTimer(self)
        self.lock_timer.timeout.connect(self._check_idle)
        self.lock_timer.start(10_000)
        self._sb_tick = 0

    # ================================================================= locking
    def lock(self, reason: str = "manual"):
        if self.locked:
            return
        self.locked = True
        for dlg in self.findChildren(QDialog):
            if dlg.isVisible() and not isinstance(dlg, UnlockDialog):
                dlg.reject()
        self.hide()
        self.app.audit.append("app_locked", reason=reason)
        self._refresh_tray()
        if self.tray and reason == "idle":
            self.tray.showMessage("Meeting Recorder", "Locked after inactivity. Recording continues.",
                                  QSystemTrayIcon.MessageIcon.Information, 3000)

    def unlock(self, reason: str = "") -> bool:
        if not self.locked:
            return True
        if self._unlocking:
            return False
        self._unlocking = True
        try:
            dlg = UnlockDialog(self.app.vault, self.app.audit, None, reason)
            if dlg.exec() != QDialog.DialogCode.Accepted:
                return False
            self.locked = False
            self.last_activity = time.monotonic()
            self._refresh_tray()
            self.schedule_legacy_check()
            return True
        finally:
            self._unlocking = False

    def show_unlocked(self, reason: str = "") -> bool:
        if not self.unlock(reason):
            return False
        self.show()
        self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.raise_()
        self.activateWindow()
        self.apply_capture_block()
        return True

    def _check_idle(self):
        mins = int(self.app.s["auto_lock_minutes"])
        if not self.locked and mins > 0 and time.monotonic() - self.last_activity > mins * 60:
            self.lock("idle")

    def apply_capture_block(self):
        try:
            winapi.exclude_from_capture(int(self.winId()), bool(self.app.s["block_screen_capture"]))
        except Exception:
            pass

    def showEvent(self, e):
        super().showEvent(e)
        if self.locked:                    # never show content while locked
            QTimer.singleShot(0, self.hide)
            return
        self.apply_capture_block()

    def changeEvent(self, e):
        if e.type() == QEvent.Type.WindowStateChange and self.isMinimized() \
                and self.app.s["lock_on_hide"] and self.tray is not None:
            QTimer.singleShot(0, lambda: self.lock("minimised"))
        super().changeEvent(e)

    # ================================================================= status bar
    def _setup_statusbar(self):
        self.sb_state = QLabel("● Idle")
        self.sb_cam = QLabel("● Cam —")
        self.sb_mic = QLabel("● Mic —")
        self.sb_disk = QLabel("● Disk —")
        self.sb_sec = QLabel("🔒 Encrypted · Offline")
        self.sb_sec.setStyleSheet("color:#2ecc71;")
        self.sb_sec.setToolTip("All recordings are encrypted with AES-256. Network access is blocked.")
        bar = self.statusBar()
        bar.addWidget(self.sb_state)
        bar.addPermanentWidget(self.sb_cam)
        bar.addPermanentWidget(self.sb_mic)
        bar.addPermanentWidget(self.sb_disk)
        bar.addPermanentWidget(self.sb_sec)

    def _update_statusbar(self):
        frame, _ = self.app.cam.latest()
        fps = getattr(self.app.cam, "fps_measured", 0.0)
        ok = frame is not None and fps >= 1.0
        self.sb_cam.setText(f"● Cam {fps:.1f} fps" if ok else "● Cam —")
        self.sb_cam.setStyleSheet("color:#2ecc71;" if ok else "color:#e74c3c;")
        mic = getattr(self.app.aud, "stream", None) is not None
        self.sb_mic.setText(f"● Mic {int(self.app.aud.voice_ratio * 100)}%" if mic else "● Mic —")
        self.sb_mic.setStyleSheet("color:#2ecc71;" if mic else "color:#e74c3c;")
        if self._sb_tick % 20 == 0:
            try:
                free_gb = shutil.disk_usage(str(self.app.store.root)).free / 1e9
                self.sb_disk.setText(f"● Disk {free_gb:.1f} GB free")
                self.sb_disk.setStyleSheet("color:%s;" % ("#e74c3c" if free_gb < 2 else
                                                          "#f39c12" if free_gb < 10 else "#2ecc71"))
            except OSError:
                self.sb_disk.setText("● Disk ?")
        stn = self.app.sm.state.name
        colors = {"IDLE": "#888", "WARMING": "#f39c12", "RECORDING": "#e74c3c", "COOLDOWN": "#3498db"}
        extra = ""
        if self.app.sm.finalizing:
            extra = "  · saving…"
        elif self.app.trans.current:
            extra = f"  · transcribing {int(self.app.trans.progress * 100)}%"
        self.sb_state.setText(f"● {stn.capitalize()}{extra}")
        self.sb_state.setStyleSheet(f"color:{colors.get(stn, '#888')};")

    # ================================================================= tray
    def _setup_tray(self):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(QIcon(_tray_pixmap(False, True)), self)
        self.tray.setToolTip(branding.PRODUCT)
        menu = QMenu()
        a_show = QAction("Open (PIN)", self)
        a_show.triggered.connect(lambda: self.show_unlocked())
        a_rec = QAction("Start / stop recording (F9)", self)
        a_rec.triggered.connect(self._tray_toggle)
        a_lock = QAction("Lock now", self)
        a_lock.triggered.connect(lambda: self.lock("manual"))
        pause = QMenu("Pause auto-record", menu)
        for label, secs in (("15 minutes", 900), ("1 hour", 3600), ("Until tomorrow 06:00", -1)):
            act = QAction(label, self)
            act.triggered.connect(lambda _=False, s=secs: self._pause(s))
            pause.addAction(act)
        pause.addSeparator()
        resume = QAction("Resume now", self)
        resume.triggered.connect(lambda: self._pause(None))
        pause.addAction(resume)
        a_quit = QAction("Quit", self)
        a_quit.triggered.connect(self._quit_app)
        for a in (a_show, a_rec, a_lock):
            menu.addAction(a)
        menu.addMenu(pause)
        menu.addSeparator()
        menu.addAction(a_quit)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._tray_clicked)
        self.tray.messageClicked.connect(self._notification_clicked)
        self._notify_target: tuple[str, str] | None = None
        self.tray.show()
        self._refresh_tray()

    def _tray_clicked(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            if self.isVisible() and not self.locked:
                self.hide_to_tray()
            else:
                self.show_unlocked()

    def _pause(self, seconds):
        if not self.unlock("Unlock to change auto-recording"):
            return
        if seconds == -1:
            t = time.localtime()
            tomorrow6 = time.mktime((t.tm_year, t.tm_mon, t.tm_mday + 1, 6, 0, 0, 0, 0, -1))
            seconds = max(60, tomorrow6 - time.time())
        self.app.sm.pause(seconds)
        self.app.audit.append("auto_record_paused" if seconds else "auto_record_resumed",
                              minutes=round((seconds or 0) / 60))
        if self.tray:
            msg = ("Auto-record paused until " + time.strftime("%H:%M", time.localtime(self.app.sm.paused_until))
                   if seconds else "Auto-record resumed.")
            self.tray.showMessage("Meeting Recorder", msg, QSystemTrayIcon.MessageIcon.Information, 3000)

    def show_help(self):
        from .about import HelpDialog
        HelpDialog(self).exec()

    def show_about(self):
        from .about import AboutDialog
        AboutDialog(self.app, self).exec()

    def export_support_report(self):
        from PySide6.QtWidgets import QFileDialog
        from .. import diagnostics
        from ..config import network_path_problem
        name = time.strftime("MeetingRecorder-support-%Y%m%d-%H%M.zip")
        path, _ = QFileDialog.getSaveFileName(self, "Save support report", str(Path.home() / "Desktop" / name),
                                              "Zip (*.zip)")
        if not path:
            return
        if network_path_problem(path):
            QMessageBox.warning(self, "Support report", network_path_problem(path))
            return
        try:
            diagnostics.export(self.app, Path(path))
            QMessageBox.information(self, "Support report",
                                    f"Saved:\n{path}\n\nIt contains logs and system information only - "
                                    "no recordings, transcripts or keys.")
        except Exception as e:
            QMessageBox.warning(self, "Support report", f"Could not create the report: {e}")

    def _tray_toggle(self):
        if self.unlock("Unlock to start or stop recording"):
            self.live_tab.toggle_record()

    def _refresh_tray(self):
        if self.tray is None:
            return
        rec = self.app.sm.is_recording()
        key = (rec, self.locked)
        if key == self._tray_key:
            return
        self._tray_key = key
        self.tray.setIcon(QIcon(_tray_pixmap(rec, self.locked)))
        self.tray.setToolTip("Meeting Recorder - " + ("RECORDING" if rec else "idle") +
                             (" (locked)" if self.locked else ""))

    def hide_to_tray(self):
        self.hide()
        if self.app.s["lock_on_hide"]:
            self.lock("hidden")

    # ================================================================= shortcuts
    def _setup_shortcuts(self):
        def sc(keys, fn):
            s = QShortcut(QKeySequence(keys), self)
            s.activated.connect(fn)
        for i in range(5):
            sc(f"Ctrl+{i + 1}", lambda i=i: self.tabs.setCurrentIndex(i))
        sc("Ctrl+,", lambda: self.tabs.setCurrentWidget(self.settings_tab))
        sc("Ctrl+L", lambda: self.lock("manual"))
        sc("F1", self.show_help)
        sc("Ctrl+Q", self._quit_app)
        sc("Esc", lambda: self.hide_to_tray() if self.tray else None)
        f9 = QShortcut(QKeySequence("F9"), self)
        f9.setContext(Qt.ShortcutContext.ApplicationShortcut)
        f9.activated.connect(lambda: None if self.locked else self.live_tab.toggle_record())

    # ================================================================= periodic
    def _update(self):
        self._sb_tick += 1
        if self.isVisible() and not self.locked:
            self.live_tab.update_ui()
            self._update_statusbar()
            if self._sb_tick % 30 == 0:
                self.library_tab.maybe_refresh()
        is_rec = self.app.sm.is_recording()
        if is_rec:
            d = int(self.app.sm.current_duration())
            t = f"{d // 3600}:{d % 3600 // 60:02d}:{d % 60:02d}" if d >= 3600 else f"{d // 60:02d}:{d % 60:02d}"
            self.setWindowTitle(f"● REC {t} - {self._base_title}")
        elif self._was_recording:
            self.setWindowTitle(self._base_title)
        self._was_recording = is_rec
        self._refresh_tray()
        if self._sb_tick % 5 == 0:
            for ev in self.app.pop_events():
                self._notify(ev)
        if self._sb_tick % 10 == 0:
            for text in self.app.pop_notices():
                if self.tray:
                    self.tray.showMessage("Meeting Recorder", text, QSystemTrayIcon.MessageIcon.Information, 5000)
                else:
                    self.statusBar().showMessage(text, 8000)

    # ================================================================= notifications
    def _notify(self, ev: dict):
        if self.tray is None or not self.app.s["notifications"]:
            return
        kind, mid = ev["kind"], ev["mid"]
        info = QSystemTrayIcon.MessageIcon.Information
        if kind == "started":
            how = "automatically" if ev.get("trigger") == "auto" else "manually"
            title, text, target = "● Recording started", f"Meeting recording started {how}. Encrypted while recording.", None
        elif kind == "saved":
            d = int(ev.get("duration", 0))
            dur = f"{d // 3600}:{d % 3600 // 60:02d}:{d % 60:02d}" if d >= 3600 else f"{d // 60}:{d % 60:02d}"
            text = f"{dur} · up to {ev.get('people', 0)} people · encrypted.\nClick to watch."
            if ev.get("transcribing"):
                text += " Transcript + summary will follow."
            if ev.get("problem"):
                info = QSystemTrayIcon.MessageIcon.Warning
                text = "Saved with a problem: " + ev["problem"][:90] + "\nClick to open."
            title, target = "■ Meeting saved", (mid, "play")
        elif kind == "transcript":
            text = f"{ev.get('words', 0):,} words transcribed offline."
            if self.app.s["notify_show_summary"] and ev.get("point"):
                text += "\n“" + ev["point"][:120] + "”"
            text += "\nClick to see the summary."
            title, target = "📝 Summary ready", (mid, "summary")
        else:
            return
        self._notify_target = target
        self.tray.showMessage(title, text, info, 7000)

    def _notification_clicked(self):
        target, self._notify_target = self._notify_target, None
        if not target or not self.show_unlocked("Unlock to open the meeting"):
            return
        mid, action = target
        self.tabs.setCurrentWidget(self.library_tab)
        self.library_tab.open_meeting(mid, play=(action == "play"))

    def show_tab(self, widget):
        """Switch the main area to the given tab widget (used by Insights)."""
        self.tabs.setCurrentWidget(widget)

    # ================================================================= legacy migration
    def schedule_legacy_check(self):
        if not self._legacy_checked:
            self._legacy_checked = True
            QTimer.singleShot(1500, self.check_legacy)

    def check_legacy(self):
        old_default = Path.home() / "Videos" / "MeetingRecorder"
        folders = {old_default, self.app.store.root}
        found = self.app.store.find_legacy(list(folders))
        if not found:
            return
        r = QMessageBox.question(
            self, "Unencrypted recordings found",
            f"{len(found)} recording(s) from the previous version are stored WITHOUT encryption.\n\n"
            "Encrypt them into the vault now? The unencrypted originals will be securely deleted.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if r != QMessageBox.StandardButton.Yes:
            self.app.audit.append("legacy_migration_declined", count=len(found))
            return

        def work():
            ok = 0
            for folder in found:
                try:
                    meta = self.app.store.migrate_legacy(folder)
                    self.app.lib.upsert(meta, str(self.app.store.root))
                    tr = self.app.store.load_json(meta["id"], "transcript.mrv")
                    if tr:
                        self.app.lib.set_transcript(meta["id"], tr.get("full_text", ""), tr.get("language"))
                    self.app.audit.append("legacy_recording_encrypted", meeting=meta["id"])
                    ok += 1
                except Exception as e:
                    log.error("migration of %s failed: %s", folder.name, e)
            self._sig.migrated.emit(ok, len(found))

        threading.Thread(target=work, daemon=True, name="Migrate").start()
        self.statusBar().showMessage("Encrypting old recordings in the background…", 10000)

    def _migrated(self, ok: int, total: int):
        self.library_tab.refresh()
        QMessageBox.information(self, "Old recordings",
                                f"{ok} of {total} old recording(s) were encrypted into the vault."
                                + ("" if ok == total else "\nSee the log for the ones that failed."))

    # ================================================================= lifecycle
    def closeEvent(self, event: QCloseEvent):
        if self.tray and self.tray.isVisible():
            event.ignore()
            self.hide_to_tray()
            if not self._tray_hint_shown:
                self.tray.showMessage("Meeting Recorder",
                                      "Still running in the tray (auto-record stays on). "
                                      "Right-click the icon to quit.",
                                      QSystemTrayIcon.MessageIcon.Information, 4000)
                self._tray_hint_shown = True
        else:
            event.ignore()
            self._quit_app()

    def _quit_app(self):
        if not self.unlock("Unlock to quit"):
            return
        if self.app.sm.is_recording():
            if QMessageBox.question(self, "Quit", "A recording is in progress. Save it and quit?",
                                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
                                    ) != QMessageBox.StandardButton.Yes:
                return
        self.library_tab.flush()
        QApplication.quit()
