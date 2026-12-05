"""Live tab: camera preview + detection boxes + recording status + controls."""
from __future__ import annotations

import cv2
import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel,
                               QPushButton, QGroupBox, QGridLayout)


class LiveTab(QWidget):
    def __init__(self, app_state):
        super().__init__()
        self.app = app_state
        layout = QVBoxLayout()

        # Preview
        self.preview = QLabel()
        self.preview.setMinimumSize(640, 480)
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setStyleSheet("QLabel { background: #000; border: 1px solid #444; }")
        layout.addWidget(self.preview)

        # Status
        status_box = QGroupBox("Status")
        status_layout = QGridLayout()
        self.lbl_state = QLabel("Idle")
        self.lbl_people = QLabel("0")
        self.lbl_voice = QLabel("0%")
        self.lbl_duration = QLabel("0:00")
        self.lbl_fps = QLabel("0")
        status_layout.addWidget(QLabel("State:"), 0, 0)
        status_layout.addWidget(self.lbl_state, 0, 1)
        status_layout.addWidget(QLabel("People:"), 1, 0)
        status_layout.addWidget(self.lbl_people, 1, 1)
        status_layout.addWidget(QLabel("Voice:"), 2, 0)
        status_layout.addWidget(self.lbl_voice, 2, 1)
        status_layout.addWidget(QLabel("Duration:"), 3, 0)
        status_layout.addWidget(self.lbl_duration, 3, 1)
        status_layout.addWidget(QLabel("FPS:"), 4, 0)
        status_layout.addWidget(self.lbl_fps, 4, 1)
        status_box.setLayout(status_layout)
        layout.addWidget(status_box)

        # Controls
        controls = QHBoxLayout()
        self.btn_start = QPushButton("Start Recording")
        self.btn_start.clicked.connect(self._manual_start)
        self.btn_stop = QPushButton("Stop Recording")
        self.btn_stop.clicked.connect(self._manual_stop)
        self.btn_stop.setEnabled(False)
        controls.addWidget(self.btn_start)
        controls.addWidget(self.btn_stop)
        controls.addStretch()
        layout.addLayout(controls)

        self.setLayout(layout)

    def update_ui(self):
        # Camera frame + detection boxes
        frame, _ = self.app.cam.latest()
        if frame is not None:
            det = self.app.det.get()
            # draw boxes
            for (x, y, w, h) in det.boxes:
                cv2.rectangle(frame, (x, y), (x + w, y + h), (0, 255, 0), 2)
            # draw framing crop if active
            if self.app.sm.framer and self.app.sm.framer.zoom:
                H, W = frame.shape[:2]
                cx, cy, cw = self.app.sm.framer._cur or (W / 2, H / 2, float(W))
                ch = cw / (W / H)
                x1, y1 = int(cx - cw / 2), int(cy - ch / 2)
                x2, y2 = int(cx + cw / 2), int(cy + ch / 2)
                cv2.rectangle(frame, (x1, y1), (x2, y2), (255, 255, 0), 2)
            # convert to QPixmap
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            h, w, ch = rgb.shape
            img = QImage(rgb.data, w, h, ch * w, QImage.Format.Format_RGB888)
            pw = self.preview.width()
            ph = self.preview.height()
            self.preview.setPixmap(QPixmap.fromImage(img).scaled(
                pw, ph, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))

        # Status
        state = self.app.sm.state.name.capitalize()
        if self.app.sm.is_recording():
            state += f" (Recording)"
        self.lbl_state.setText(state)
        self.lbl_people.setText(str(self.app.det.get().people))
        self.lbl_voice.setText(f"{int(self.app.aud.voice_ratio * 100)}%")
        dur = self.app.sm.current_duration()
        self.lbl_duration.setText(f"{int(dur // 60)}:{int(dur % 60):02d}")
        self.lbl_fps.setText(f"{self.app.cam.fps_measured:.1f}")

        # Buttons
        is_rec = self.app.sm.is_recording()
        self.btn_start.setEnabled(not is_rec)
        self.btn_stop.setEnabled(is_rec)

    def _manual_start(self):
        self.app.sm.manual_start()

    def _manual_stop(self):
        self.app.sm.manual_stop()
