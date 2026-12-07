"""Updates dialog - strictly offline-safe.

The app itself NEVER checks the network. This dialog:

* Shows the current version, build and commit.
* Shows the one trusted release URL and copies it to the clipboard.
* Launches the default browser via ShellExecute on explicit user click
  (the parent app's offline guard is not bypassed; it one-time-allows the
  child process, which is the user's own browser, to be created).
* Walks the user through SHA-256 verification and the path to replace.

Node modules do not exist here (this is a Python project); Python packages
are frozen into the .exe at build time by PyInstaller. Updating anything
means replacing the whole .exe with a newer one, which Windows Update
*cannot* do (the exe is not an MSIX / signed Store package). The release
pipeline on GitHub Actions is the trusted source.
"""
from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QHBoxLayout, QLabel,
                               QLineEdit, QMessageBox, QPushButton, QVBoxLayout)

from .. import branding
from ..security import guard

RELEASES_URL = "https://github.com/bslitsupport23/cam_app/releases"
LATEST_URL = "https://github.com/bslitsupport23/cam_app/releases/latest"


class UpdateDialog(QDialog):
    def __init__(self, app_state, parent=None):
        super().__init__(parent)
        self.app = app_state
        self.setWindowTitle(f"{branding.PRODUCT} - Updates")
        self.setMinimumWidth(640)

        lay = QVBoxLayout(self)

        header = QLabel(f"<h2 style='margin:0'>Updates</h2>"
                        f"<div style='color:#888'>You are running "
                        f"<b>{branding.PRODUCT} {branding.VERSION}</b> "
                        f"(build {branding.BUILD_NUMBER}"
                        f"{' · ' + branding.BUILD_COMMIT[:7] if branding.BUILD_COMMIT != 'dev' else ''}).</div>")
        header.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(header)

        note = QLabel(
            "<p>This application <b>never</b> contacts the internet on its own. There is no "
            "background update check, no telemetry, no analytics. Updates are explicit:</p>"
            "<ol>"
            "<li>Visit the release page in your browser.</li>"
            "<li>Download the latest <code>MeetingRecorder.exe</code> and the "
            "<code>SHA256SUMS.txt</code> that is published next to it.</li>"
            "<li>Verify the hash locally:<br>"
            "<code>Get-FileHash .\\MeetingRecorder.exe -Algorithm SHA256</code><br>"
            "The output must match the line for MeetingRecorder.exe in SHA256SUMS.txt.</li>"
            "<li>Replace the current <code>MeetingRecorder.exe</code> at the path shown below.</li>"
            "<li>Restart. The new .exe bundles the latest Python packages "
            "(pip-audit is run during CI before each release).</li>"
            "</ol>")
        note.setWordWrap(True)
        note.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(note)

        # ---- release URL row
        url_row = QHBoxLayout()
        url_row.addWidget(QLabel("Release page:"))
        self.url_edit = QLineEdit(RELEASES_URL)
        self.url_edit.setReadOnly(True)
        self.url_edit.setToolTip("Copy and paste this in your browser if you prefer not to launch it from here.")
        url_row.addWidget(self.url_edit, 1)
        btn_copy_url = QPushButton("Copy")
        btn_copy_url.clicked.connect(self._copy_url)
        url_row.addWidget(btn_copy_url)
        btn_open = QPushButton("Open in browser")
        btn_open.setToolTip("Hands the URL off to your default browser via Windows. "
                            "The recorder itself still does not open any network socket.")
        btn_open.clicked.connect(self._open_in_browser)
        url_row.addWidget(btn_open)
        lay.addLayout(url_row)

        # ---- current exe path row
        path_row = QHBoxLayout()
        path_row.addWidget(QLabel("This .exe:"))
        exe_path = self._current_exe()
        self.path_edit = QLineEdit(exe_path)
        self.path_edit.setReadOnly(True)
        path_row.addWidget(self.path_edit, 1)
        btn_copy_path = QPushButton("Copy")
        btn_copy_path.clicked.connect(self._copy_path)
        path_row.addWidget(btn_copy_path)
        lay.addLayout(path_row)

        safe = QLabel(
            "<p style='color:#888;font-size:11px;'>"
            "Dependency updates are delivered as part of a new build. The CI workflow resolves the "
            "newest compatible versions, runs <code>pip-audit</code> and the full test suite on "
            "Windows, and publishes the exact version list used (<code>build-dependencies.txt</code>) "
            "next to every build. There is no runtime <code>pip install</code> — it would also be "
            "blocked by the offline guard."
            "</p>")
        safe.setWordWrap(True)
        safe.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(safe)

        self._status = QLabel("")
        self._status.setStyleSheet("color:#2ecc71;padding:4px;")
        lay.addWidget(self._status)

        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bb.rejected.connect(self.reject)
        bb.accepted.connect(self.accept)
        lay.addWidget(bb)

    def _current_exe(self) -> str:
        if getattr(sys, "frozen", False):
            return str(Path(sys.executable).resolve())
        return "(running from source, no .exe to replace)"

    def _copy_url(self):
        QApplication.clipboard().setText(RELEASES_URL)
        self._audit("update_url_copied")
        self._status.setText("Release URL copied to the clipboard.")

    def _copy_path(self):
        QApplication.clipboard().setText(self.path_edit.text())
        self._audit("update_exe_path_copied")
        self._status.setText("Path copied to the clipboard.")

    def _open_in_browser(self):
        # Pair allow_one_url_open() with clear_url_open_flag() in try/finally
        # so the carve-out never leaks past this single ShellExecute call.
        from ..security import winapi
        ok = False
        guard.allow_one_url_open()
        try:
            ok = winapi.open_url_in_browser(RELEASES_URL)
        except Exception:
            ok = False
        finally:
            guard.clear_url_open_flag()
        if not ok:
            QApplication.clipboard().setText(RELEASES_URL)
            QMessageBox.information(self, "Updates",
                                    "Could not launch the browser from here. The URL has been "
                                    "copied to the clipboard - paste it in your browser.")
            self._audit("update_url_copied", trigger="fallback")
            return
        self._audit("update_browser_launched", url=RELEASES_URL)
        self._status.setText("Opening your default browser…")

    def _audit(self, event: str, **extra):
        try:
            self.app.audit.append(event, version=branding.VERSION,
                                  build=branding.BUILD_NUMBER, **extra)
        except Exception:
            pass
