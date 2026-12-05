"""Library tab: search meetings, view details, play recordings."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLineEdit,
                               QPushButton, QListWidget, QListWidgetItem,
                               QLabel, QTextEdit, QCheckBox, QMessageBox, QSplitter)


class LibraryTab(QWidget):
    def __init__(self, app_state):
        super().__init__()
        self.app = app_state
        layout = QVBoxLayout()

        # Search bar
        search_bar = QHBoxLayout()
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Search transcript, notes, tags...")
        self.search_input.returnPressed.connect(self._search)
        self.btn_search = QPushButton("Search")
        self.btn_search.clicked.connect(self._search)
        self.chk_starred = QCheckBox("Starred only")
        self.chk_starred.stateChanged.connect(self._search)
        search_bar.addWidget(self.search_input)
        search_bar.addWidget(self.btn_search)
        search_bar.addWidget(self.chk_starred)
        layout.addLayout(search_bar)

        # Splitter: list + details
        splitter = QSplitter(Qt.Orientation.Horizontal)

        # Meeting list
        self.list = QListWidget()
        self.list.itemClicked.connect(self._show_details)
        splitter.addWidget(self.list)

        # Details panel
        details_pane = QWidget()
        details_layout = QVBoxLayout()
        self.lbl_title = QLabel("Select a meeting")
        self.lbl_title.setStyleSheet("font-size: 14pt; font-weight: bold;")
        details_layout.addWidget(self.lbl_title)

        self.lbl_info = QLabel()
        details_layout.addWidget(self.lbl_info)

        self.thumbnail = QLabel()
        self.thumbnail.setMaximumHeight(180)
        self.thumbnail.setAlignment(Qt.AlignmentFlag.AlignCenter)
        details_layout.addWidget(self.thumbnail)

        self.txt_transcript = QTextEdit()
        self.txt_transcript.setReadOnly(True)
        self.txt_transcript.setPlaceholderText("Transcript will appear here...")
        details_layout.addWidget(self.txt_transcript)

        self.txt_notes = QTextEdit()
        self.txt_notes.setPlaceholderText("Add notes...")
        self.txt_notes.setMaximumHeight(80)
        details_layout.addWidget(QLabel("Notes:"))
        details_layout.addWidget(self.txt_notes)

        btn_row = QHBoxLayout()
        self.btn_star = QPushButton("⭐ Star")
        self.btn_star.clicked.connect(self._toggle_star)
        self.btn_play = QPushButton("▶ Play")
        self.btn_play.clicked.connect(self._play)
        self.btn_folder = QPushButton("📁 Open Folder")
        self.btn_folder.clicked.connect(self._open_folder)
        self.btn_delete = QPushButton("🗑 Delete")
        self.btn_delete.clicked.connect(self._delete)
        btn_row.addWidget(self.btn_star)
        btn_row.addWidget(self.btn_play)
        btn_row.addWidget(self.btn_folder)
        btn_row.addWidget(self.btn_delete)
        details_layout.addLayout(btn_row)

        details_pane.setLayout(details_layout)
        splitter.addWidget(details_pane)
        splitter.setSizes([350, 650])

        layout.addWidget(splitter)
        self.setLayout(layout)

        self.selected_meeting = None
        self._search()

    def _search(self):
        query = self.search_input.text().strip()
        starred = self.chk_starred.isChecked()
        meetings = self.app.lib.search(query, starred_only=starred, limit=200)
        self.list.clear()
        for m in meetings:
            dur_min = int(m.duration // 60)
            dur_sec = int(m.duration % 60)
            text = f"{m.stamp}  |  {dur_min}:{dur_sec:02d}  |  {m.peak_people} people"
            if m.starred:
                text = "⭐ " + text
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, m.id)
            self.list.addItem(item)

    def _show_details(self, item):
        mid = item.data(Qt.ItemDataRole.UserRole)
        m = self.app.lib.get(mid)
        if m is None:
            return
        self.selected_meeting = m
        dur_min = int(m.duration // 60)
        dur_sec = int(m.duration % 60)
        self.lbl_title.setText(m.stamp)
        self.lbl_info.setText(
            f"Duration: {dur_min}:{dur_sec:02d} | People: {m.peak_people} | "
            f"Language: {m.language or 'N/A'}")

        # Load thumbnail
        thumb_path = Path(m.path) / "thumb_1.jpg"
        if thumb_path.exists():
            pm = QPixmap(str(thumb_path))
            self.thumbnail.setPixmap(pm.scaledToHeight(180, Qt.TransformationMode.SmoothTransformation))
        else:
            self.thumbnail.clear()

        # Load transcript
        trans_path = Path(m.path) / "transcript.json"
        if trans_path.exists():
            import json
            t = json.loads(trans_path.read_text(encoding="utf-8"))
            self.txt_transcript.setPlainText(t.get("full_text", ""))
        else:
            self.txt_transcript.setPlainText("(Transcription not available)")

        self.txt_notes.setPlainText(m.notes)
        self.btn_star.setText("⭐ Unstar" if m.starred else "⭐ Star")

    def _toggle_star(self):
        if self.selected_meeting:
            new_state = not self.selected_meeting.starred
            self.app.lib.star(self.selected_meeting.id, new_state)
            self.selected_meeting.starred = new_state
            self.btn_star.setText("⭐ Unstar" if new_state else "⭐ Star")
            self._search()

    def _play(self):
        if self.selected_meeting:
            video = Path(self.selected_meeting.path) / "meeting.mp4"
            if video.exists():
                os.startfile(str(video))

    def _open_folder(self):
        if self.selected_meeting:
            os.startfile(self.selected_meeting.path)

    def _delete(self):
        if self.selected_meeting:
            reply = QMessageBox.question(self, "Delete", f"Delete meeting {self.selected_meeting.stamp}?",
                                         QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if reply == QMessageBox.StandardButton.Yes:
                self.app.lib.delete(self.selected_meeting.id)
                self.selected_meeting = None
                self._search()
