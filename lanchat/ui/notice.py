"""Usage rules / privacy notice dialog (text from core/notice.py)."""
from __future__ import annotations

from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QPlainTextEdit, QPushButton,
                               QVBoxLayout)

from .. import APP_NAME


class NoticeDialog(QDialog):
    """accept_needed=True: the user must tick the box and press Accept, or the app closes.
    accept_needed=False: read-only view (menu "Rules & privacy")."""

    def __init__(self, text: str, accept_needed: bool = True, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"{APP_NAME} - usage rules and privacy notice")
        self.resize(720, 620)
        lay = QVBoxLayout(self)
        view = QPlainTextEdit()                  # plain text: the office file is never rendered as HTML
        view.setReadOnly(True)
        view.setPlainText(text)
        f = QFont("Nirmala UI")                  # Latin + Devanagari on Windows
        f.setPointSize(10)
        view.setFont(f)
        lay.addWidget(view, 1)
        if accept_needed:
            self.check = QCheckBox("I have read these rules and the privacy notice, and I will follow them.")
            lay.addWidget(self.check)
            box = QDialogButtonBox()
            self.ok = QPushButton("Accept")
            self.ok.setEnabled(False)
            box.addButton(self.ok, QDialogButtonBox.ButtonRole.AcceptRole)
            box.addButton("Decline and quit", QDialogButtonBox.ButtonRole.RejectRole)
            self.check.toggled.connect(self.ok.setEnabled)
            box.accepted.connect(self.accept)
            box.rejected.connect(self.reject)
        else:
            box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
            box.rejected.connect(self.reject)
        lay.addWidget(box)
