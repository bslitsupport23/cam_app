"""Live tab: camera preview + detection boxes + recording status + controls."""
from __future__ import annotations

import time

import cv2
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel,
                               QPushButton, QGroupBox, QGridLayout,
                               QProgressBar)


class LiveTab(QWidget):
    BADGE_STYLES = {
        "IDLE":      ("IDLE",          "background:#5a6473;color:white;"),
        "WARMING":   ("WARMING",       "background:#d49a00;color:white;"),
        "RECORDING": ("● REC",         "background:#c0392b;color:white;"),
        "COOLDOWN":  ("COOLDOWN",      "background:#2c7fb8;color:white;"),
    }

    def __init__(self, app_state):
        super().__init__()
        self.app = app_state
        self._last_frame_ts = 0.0
        self._last_vu_band = None
        layout = QVBoxLayout()

        # Top row: REC badge
        self.badge = QLabel("IDLE")
        self.badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.badge.setFixedHeight(28)
        self.badge.setMinimumWidth(130)
        self.badge.setStyleSheet(
            "QLabel{background:#5a6473;color:white;font-weight:bold;"
            "border-radius:14px;padding:4px 14px;}"
        )
        top_row = QHBoxLayout()
        top_row.addWidget(self.badge)
        self.lbl_secure = QLabel("🔒 Encrypted while recording · offline")
        self.lbl_secure.setStyleSheet("color:#2ecc71;font-weight:600;")
        top_row.addWidget(self.lbl_secure)
        top_row.addStretch()
        self.lbl_error = QLabel("")
        self.lbl_error.setStyleSheet("color:#e74c3c;")
        self.lbl_error.setWordWrap(True)
        top_row.addWidget(self.lbl_error)
        layout.addLayout(top_row)

        # Preview
        self.preview = QLabel("Starting camera...")
        self.preview.setMinimumSize(640, 480)
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setStyleSheet(
            "QLabel{background:#000;color:#aaa;border:1px solid #444;"
            "border-radius:6px;font-size:13px;}"
        )
        layout.addWidget(self.preview)

        # Status
        status_box = QGroupBox("Status")
        status_layout = QGridLayout()
        self.lbl_state = QLabel("Idle")
        self.lbl_people = QLabel("0")
        self.bar_voice = QProgressBar()
        self.bar_voice.setRange(0, 100)
        self.bar_voice.setFixedHeight(12)
        self.bar_voice.setTextVisible(False)
        self._apply_vu_style("quiet")
        self.lbl_duration = QLabel("0:00")
        self.lbl_fps = QLabel("0")
        self.lbl_voices = QLabel("0")
        self.lbl_rule = QLabel("—")

        for lbl in (self.lbl_state, self.lbl_people, self.lbl_duration, self.lbl_fps):
            lbl.setMinimumWidth(100)
            lbl.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        def cap(t):
            l = QLabel(t)
            l.setStyleSheet("color:#8a94a6;")
            return l
        for col, items in ((0, (("State", self.lbl_state), ("People in view", self.lbl_people),
                                 ("Different voices", self.lbl_voices))),
                           (2, (("Duration", self.lbl_duration), ("Camera FPS", self.lbl_fps),
                                ("Auto-record", self.lbl_rule)))):
            for row, (name, w) in enumerate(items):
                status_layout.addWidget(cap(name), row, col)
                status_layout.addWidget(w, row, col + 1)
        status_layout.addWidget(cap("Voice level"), 3, 0)
        status_layout.addWidget(self.bar_voice, 3, 1, 1, 3)
        status_layout.setColumnStretch(1, 1)
        status_layout.setColumnStretch(3, 2)
        status_layout.setHorizontalSpacing(18)
        status_box.setLayout(status_layout)
        layout.addWidget(status_box)

        # Controls
        controls = QHBoxLayout()
        self.btn_start = QPushButton("Start Recording")
        self.btn_start.setToolTip("Start Recording (F9)")
        self.btn_start.clicked.connect(self._manual_start)
        self.btn_start.setStyleSheet(
            "QPushButton{background:#0a84ff;color:white;padding:8px 18px;"
            "border:none;border-radius:6px;font-weight:600;}"
            "QPushButton:hover{background:#0969d9;}"
            "QPushButton:disabled{background:#2c3038;color:#777;}"
        )
        self.btn_stop = QPushButton("Stop Recording")
        self.btn_stop.setToolTip("Stop Recording (F9)")
        self.btn_stop.clicked.connect(self._manual_stop)
        self.btn_stop.setEnabled(False)
        self.btn_stop.setStyleSheet(
            "QPushButton{background:#c0392b;color:white;padding:8px 18px;"
            "border:none;border-radius:6px;font-weight:600;}"
            "QPushButton:hover{background:#a93226;}"
            "QPushButton:disabled{background:#2c3038;color:#777;}"
        )
        controls.addWidget(self.btn_start)
        controls.addWidget(self.btn_stop)
        controls.addStretch()
        layout.addLayout(controls)

        self.setLayout(layout)

    def _apply_vu_style(self, band: str):
        if band == self._last_vu_band:
            return
        self._last_vu_band = band
        color = {"quiet": "#2ecc71", "mid": "#f1c40f", "loud": "#e74c3c"}[band]
        self.bar_voice.setStyleSheet(
            "QProgressBar{background:#1a1d22;border:1px solid #333;"
            "border-radius:6px;}"
            f"QProgressBar::chunk{{background:{color};border-radius:5px;}}"
        )

    def update_ui(self):
        # Camera frame + detection boxes.
        # CRITICAL: copy the frame before drawing. Camera.latest() returns
        # the underlying ndarray by reference, and SessionManager.step()
        # feeds that same array to recorder.write() 50 ms later - without
        # .copy() the detection rectangles end up baked into the saved MP4.
        frame, _ = self.app.cam.latest()
        if frame is not None:
            self._last_frame_ts = time.monotonic()
            frame = frame.copy()
            det = self.app.det.get()
            for (x, y, w, h) in det.boxes:
                cv2.rectangle(frame, (x, y), (x + w, y + h), (0, 255, 0), 2)
            if det.speaker is not None:
                x, y, w, h = det.speaker
                cv2.rectangle(frame, (x, y), (x + w, y + h), (0, 165, 255), 4)
                cv2.putText(frame, "speaking", (x, max(18, y - 8)), cv2.FONT_HERSHEY_SIMPLEX, 0.7,
                            (0, 165, 255), 2, cv2.LINE_AA)
            if self.app.sm.framer and self.app.sm.framer.zoom:
                H, W = frame.shape[:2]
                cx, cy, cw = self.app.sm.framer._cur or (W / 2, H / 2, float(W))
                ch = cw / (W / H)
                x1, y1 = int(cx - cw / 2), int(cy - ch / 2)
                x2, y2 = int(cx + cw / 2), int(cy + ch / 2)
                cv2.rectangle(frame, (x1, y1), (x2, y2), (255, 255, 0), 2)
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            h, w, ch = rgb.shape
            img = QImage(rgb.data, w, h, ch * w, QImage.Format.Format_RGB888)
            pw = self.preview.width()
            ph = self.preview.height()
            self.preview.setPixmap(QPixmap.fromImage(img).scaled(
                pw, ph, Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation))
        elif self._last_frame_ts and (time.monotonic() - self._last_frame_ts) > 2.0:
            self.preview.setPixmap(QPixmap())
            self.preview.setText("Camera unavailable — check Settings → Camera")

        # State badge
        state_name = self.app.sm.state.name
        text, style = self.BADGE_STYLES.get(state_name, ("IDLE", "background:#5a6473;color:white;"))
        self.badge.setText(text)
        self.badge.setStyleSheet(
            f"QLabel{{{style}font-weight:bold;border-radius:14px;padding:4px 14px;}}"
        )
        self.lbl_state.setText(state_name.capitalize())

        self.lbl_people.setText(str(self.app.det.get().people))

        # VU meter
        v_ratio = self.app.aud.voice_ratio if self.app.aud else 0.0
        vpct = max(0, min(100, int(v_ratio * 100)))
        self.bar_voice.setValue(vpct)
        band = "loud" if vpct >= 75 else "mid" if vpct >= 40 else "quiet"
        self._apply_vu_style(band)

        # Duration HH:MM:SS (or MM:SS below 1 hr)
        dur = self.app.sm.current_duration()
        hrs = int(dur // 3600)
        mins = int((dur % 3600) // 60)
        secs = int(dur % 60)
        self.lbl_duration.setText(
            f"{hrs}:{mins:02d}:{secs:02d}" if hrs > 0 else f"{mins}:{secs:02d}"
        )
        self.lbl_fps.setText(f"{self.app.cam.fps_measured:.1f}")
        self.lbl_voices.setText(f"{getattr(self.app.aud, 'voices', 0)}  (experimental)")
        why = self.app.sm.blocked_reason()
        if why:
            self.lbl_rule.setText(f"⏸ {why}")
            self.lbl_rule.setStyleSheet("color:#f39c12;")
        else:
            mode = "speaker zoom" if self.app.s["framing_mode"] == "speaker" else "group view"
            self.lbl_rule.setText(f"armed · ≥{self.app.s['min_people']} people"
                                  f"{' · voice' if self.app.s['require_voice'] else ''}"
                                  f"{' · ≥%d voices' % self.app.s['min_voices'] if int(self.app.s['min_voices']) > 1 else ''}"
                                  f" · {mode}")
            self.lbl_rule.setStyleSheet("color:#2ecc71;")

        err = self.app.sm.last_error or ""
        self.lbl_error.setText(("⚠ " + err[:140]) if err else "")

        # Buttons
        is_rec = self.app.sm.is_recording()
        self.btn_start.setEnabled(not is_rec)
        self.btn_stop.setEnabled(is_rec)

    def _manual_start(self):
        self.app.sm.manual_start()

    def _manual_stop(self):
        self.app.sm.manual_stop()

    def toggle_record(self):
        """F9 shortcut: toggle recording from any tab."""
        if self.app.sm.is_recording():
            self._manual_stop()
        else:
            self._manual_start()
