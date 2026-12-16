"""Live tab: camera preview + face auto-zoom + recording status + controls."""
from __future__ import annotations

import time

import cv2
import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel,
                               QPushButton, QGroupBox, QGridLayout,
                               QProgressBar)

from ..framing import AutoFramer


def _draw_corners(img, x, y, w, h, color, thickness=2):
    """Modern camera-viewfinder corner brackets instead of full rectangles."""
    L = max(8, min(w, h) // 5)
    pts = [
        ((x, y + L), (x, y), (x + L, y)),
        ((x + w - L, y), (x + w, y), (x + w, y + L)),
        ((x, y + h - L), (x, y + h), (x + L, y + h)),
        ((x + w - L, y + h), (x + w, y + h), (x + w, y + h - L)),
    ]
    for p0, corner, p1 in pts:
        cv2.line(img, p0, corner, color, thickness, cv2.LINE_AA)
        cv2.line(img, corner, p1, color, thickness, cv2.LINE_AA)


def _overlay_text(img, text, x, y, font_scale=0.5, color=(220, 220, 220),
                  thickness=1, bg=(20, 20, 20), pad=5):
    """Text with semi-transparent dark pill background."""
    font = cv2.FONT_HERSHEY_SIMPLEX
    (tw, th), bl = cv2.getTextSize(text, font, font_scale, thickness)
    rx1, ry1 = x - pad, y - th - pad
    rx2, ry2 = x + tw + pad, y + bl + pad
    overlay = img.copy()
    cv2.rectangle(overlay, (rx1, ry1), (rx2, ry2), bg, -1, cv2.LINE_AA)
    cv2.addWeighted(overlay, 0.6, img, 0.4, 0, img)
    cv2.putText(img, text, (x, y), font, font_scale, color, thickness, cv2.LINE_AA)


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
        # Separate framer for the live preview (runs on UI thread only,
        # so no race conditions with the recording framer in SessionManager).
        self._preview_framer = AutoFramer(app_state.s)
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

    # ------------------------------------------------------------------ preview
    def _build_preview_frame(self, frame, det):
        """Return the frame to display in the preview widget.

        When auto-framing is ON  → apply face-zoom so the preview shows exactly
        what will be recorded (face centered & zoomed), plus subtle overlays.
        When auto-framing is OFF → raw frame with viewfinder corner-brackets.
        """
        # CRITICAL: frame is already a copy (see update_ui). Never annotate the
        # live Camera buffer — that would bake graphics into the recorded MP4.
        voice = (bool(self.app.aud) and
                 self.app.aud.voice_ratio >= float(self.app.s.get("voice_ratio_threshold", 0.15)))

        if self.app.s["auto_framing"]:
            # Apply the same face-zoom framing the recorder uses, but on a
            # dedicated preview framer (UI thread only → no lock needed).
            display = self._preview_framer.apply(frame, det.boxes, det.speaker, voice)
            H, W = display.shape[:2]

            # ---- REC dot (top-left) --------------------------------
            if self.app.sm.is_recording():
                _overlay_text(display, "● REC", 10, 26, 0.55,
                              color=(80, 80, 255), bg=(10, 10, 10))

            # ---- Framing mode + zoom level (top-right) -------------
            framer = self._preview_framer
            cw = framer.zoom  # crop width in pixels (None when not yet set)
            if cw is not None and cw > 0:
                zoom_ratio = W / cw
                mode_str = "SPEAKER" if framer.mode_now == "speaker" else "GROUP"
                label = f"AUTO {mode_str}  {zoom_ratio:.2f}x"
                (tw, _), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.48, 1)
                _overlay_text(display, label, W - tw - 14, 26, 0.48,
                              color=(200, 230, 200), bg=(10, 10, 10))

            # ---- Face / speaker count (bottom-left) ----------------
            n = len(det.boxes)
            if n:
                spk_label = "  🔊 speaking" if det.speaker is not None else ""
                _overlay_text(display, f"{n} face{'s' if n != 1 else ''}{spk_label}",
                              10, H - 12, 0.47, color=(200, 200, 200), bg=(10, 10, 10))
        else:
            # No auto-framing: draw viewfinder corner-brackets on the raw frame.
            display = frame
            H, W = display.shape[:2]
            for (x, y, w, h) in det.boxes:
                _draw_corners(display, x, y, w, h, (60, 220, 100), thickness=2)
            if det.speaker is not None:
                sx, sy, sw, sh = det.speaker
                _draw_corners(display, sx, sy, sw, sh, (50, 165, 255), thickness=3)
                _overlay_text(display, "speaking", sx, max(22, sy - 6), 0.55,
                              color=(50, 165, 255), bg=(10, 10, 10))

            # ---- REC dot -------------------------------------------
            if self.app.sm.is_recording():
                _overlay_text(display, "● REC", 10, 26, 0.55,
                              color=(80, 80, 255), bg=(10, 10, 10))

            # ---- Face count ----------------------------------------
            n = len(det.boxes)
            if n:
                _overlay_text(display, f"{n} face{'s' if n != 1 else ''}  |  framing OFF",
                              10, H - 12, 0.47, color=(160, 160, 160), bg=(10, 10, 10))

        return display

    # ------------------------------------------------------------------ update
    def update_ui(self):
        # CRITICAL: copy the frame before any drawing. Camera.latest() returns
        # the underlying ndarray by reference, and SessionManager feeds that
        # same array to recorder.write() 50 ms later — without .copy() any
        # drawn shapes get baked into the saved MP4.
        frame, _ = self.app.cam.latest()
        if frame is not None:
            self._last_frame_ts = time.monotonic()
            frame = frame.copy()
            det = self.app.det.get()
            display = self._build_preview_frame(frame, det)
            rgb = cv2.cvtColor(display, cv2.COLOR_BGR2RGB)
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
