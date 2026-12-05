"""Main window: tabbed UI with Live / Library / Settings."""
from __future__ import annotations

import logging

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QCloseEvent, QIcon
from PySide6.QtWidgets import (QApplication, QMainWindow, QSystemTrayIcon,
                               QTabWidget, QMenu, QMessageBox)

from .live_tab import LiveTab
from .library_tab import LibraryTab
from .settings_tab import SettingsTab

log = logging.getLogger(__name__)


class MainWindow(QMainWindow):
    def __init__(self, app_state):
        super().__init__()
        self.app = app_state
        self.setWindowTitle("Meeting Recorder")
        self.resize(1100, 700)

        # Tabs
        self.tabs = QTabWidget()
        self.live_tab = LiveTab(app_state)
        self.library_tab = LibraryTab(app_state)
        self.settings_tab = SettingsTab(app_state, self)

        self.tabs.addTab(self.live_tab, "Live")
        self.tabs.addTab(self.library_tab, "Library")
        self.tabs.addTab(self.settings_tab, "Settings")
        self.setCentralWidget(self.tabs)

        # System tray
        self.tray = None
        self._setup_tray()

        # Periodic UI refresh
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._update)
        self.timer.start(100)  # 10 Hz

        # Restore window position
        if self.app.s["start_minimized"]:
            self.hide()

    def _setup_tray(self):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(QIcon(), self)  # TODO: add icon
        menu = QMenu()
        show_action = QAction("Show", self)
        show_action.triggered.connect(self.show)
        menu.addAction(show_action)
        quit_action = QAction("Quit", self)
        quit_action.triggered.connect(self._quit_app)
        menu.addAction(quit_action)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._tray_clicked)
        self.tray.show()

    def _tray_clicked(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            if self.isVisible():
                self.hide()
            else:
                self.show()
                self.activateWindow()

    def _update(self):
        self.live_tab.update_ui()

    def closeEvent(self, event: QCloseEvent):
        if self.tray and self.tray.isVisible():
            self.hide()
            event.ignore()
        else:
            self._quit_app()

    def _quit_app(self):
        reply = QMessageBox.question(self, "Quit", "Stop all recordings and quit?",
                                     QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if reply == QMessageBox.StandardButton.Yes:
            self.app.shutdown()
            QApplication.quit()
