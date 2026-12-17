"""Settings tab: all configuration options grouped logically."""
from __future__ import annotations

import os
from copy import deepcopy

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QLabel, QWidget, QVBoxLayout, QHBoxLayout, QFormLayout,
                               QSpinBox, QDoubleSpinBox, QCheckBox, QComboBox,
                               QPushButton, QLineEdit, QFileDialog, QGroupBox,
                               QScrollArea, QMessageBox, QApplication)

from ..config import DEFAULTS, recordings_dir_problem
from ..transcribe import available_models


WHISPER_MODEL_HINTS = {
    "tiny":     "tiny (~75 MB — fastest, OK quality)",
    "base":     "base (~140 MB — fast, good balance)",
    "small":    "small (~460 MB — recommended)",
    "medium":   "medium (~1.4 GB — high accuracy, slow)",
    "large-v3": "large-v3 (~2.9 GB — best, very slow on CPU)",
}

TOOLTIPS = {
    "video_crf": "Quality: 18 = visually lossless, 23 = default, 32 = small file",
    "live_preset": "CPU encoder speed (only used when no GPU encoder is found). Faster = less CPU, bigger files",
    "vad_aggressiveness": "0 = permissive (catches more), 3 = strict (fewer false positives)",
    "noise_reduction_strength": "0 = off, 1 = heavy denoise; 0.85 is a good default",
    "framing_smoothness": "Lower = snappier camera moves, higher = calmer",
    "framing_max_zoom": "Maximum digital zoom (2.0 = 2× in)",
    "camera_backend": "dshow = DirectShow (most webcams), msmf = Media Foundation, any = auto",
    "preroll_seconds": "Seconds of buffered video kept before the trigger (never miss the first words)",
    "start_after_seconds": "Activity must persist this long before auto-record starts",
    "stop_after_idle_minutes": "No activity for this long → stop recording",
    "min_meeting_seconds": "Meetings shorter than this are discarded",
    "compress_after_days": "Re-encode to smaller file after N days (0 = never)",
    "delete_after_days": "Auto-delete meetings older than N days (0 = never)",
    "max_storage_gb": "Delete oldest when total exceeds this (0 = no limit)",
    "whisper_model": "Bigger model = better transcript, slower, more disk",
    "theme": "Light / dark / follow system (changes apply instantly)",
}


class SettingsTab(QWidget):
    def __init__(self, app_state, parent):
        super().__init__()
        self.app = app_state
        self.parent_win = parent
        self.controls: dict = {}

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        layout = QVBoxLayout()

        # Camera
        cam_box = QGroupBox("Camera")
        cam_layout = QFormLayout()
        self._add_spin(cam_layout, "camera_index", "Camera Index", 0, 10)
        self._add_spin(cam_layout, "camera_width", "Width", 320, 1920)
        self._add_spin(cam_layout, "camera_height", "Height", 240, 1080)
        self._add_spin(cam_layout, "camera_fps", "FPS", 10, 60)
        self._add_combo(cam_layout, "camera_backend", "Backend", ["dshow", "msmf", "any"])
        self._add_check(cam_layout, "camera_autofocus", "Hardware Autofocus")
        self._add_check(cam_layout, "software_autofocus", "Software Autofocus Assist")
        self._add_check(cam_layout, "low_light_enhance", "Low-Light Enhancement")
        self._add_check(cam_layout, "denoise_video", "Video Denoise (CPU intensive)")
        cam_box.setLayout(cam_layout)
        layout.addWidget(cam_box)

        # Audio
        aud_box = QGroupBox("Audio")
        aud_layout = QFormLayout()
        self._add_spin(aud_layout, "sample_rate", "Sample Rate (Hz)", 16000, 48000, step=1000)
        self._add_spin(aud_layout, "vad_aggressiveness", "VAD Aggressiveness", 0, 3)
        self._add_check(aud_layout, "noise_reduction", "Noise Reduction")
        self._add_dspin(aud_layout, "noise_reduction_strength", "NR Strength", 0.0, 1.0, 0.05)
        self._add_check(aud_layout, "loudness_normalize", "Loudness Normalisation")
        aud_box.setLayout(aud_layout)
        layout.addWidget(aud_box)

        # Detection / Auto-record
        det_box = QGroupBox("Auto-recording rules")
        det_layout = QFormLayout()
        self._add_check(det_layout, "auto_record", "Record meetings automatically")
        self._add_combo(det_layout, "detector", "Face detector", ["auto", "yunet", "opencv"])
        self._add_spin(det_layout, "min_people", "Minimum people in view (2 = never for one person alone)", 1, 10)
        self._add_check(det_layout, "require_voice", "Someone must be talking")
        self._add_spin(det_layout, "min_voices", "Minimum different voices (experimental, 1 = off)", 1, 6)
        self._add_spin(det_layout, "start_after_seconds", "Start After (seconds)", 1, 60)
        self._add_spin(det_layout, "stop_after_idle_minutes", "Stop After Idle (minutes)", 1, 30)
        self._add_spin(det_layout, "preroll_seconds", "Pre-roll (seconds)", 0, 30)
        self._add_spin(det_layout, "min_meeting_seconds", "Min Meeting Duration (seconds)", 10, 600)
        det_box.setLayout(det_layout)
        layout.addWidget(det_box)

        # Schedule
        from PySide6.QtCore import QTime
        from PySide6.QtWidgets import QTimeEdit
        sch_box = QGroupBox("Recording schedule (auto-record only - manual recording always works)")
        sch = QFormLayout()
        self._add_check(sch, "schedule_enabled", "Only auto-record on these days and hours")
        days_row = QWidget()
        dl = QHBoxLayout(days_row)
        dl.setContentsMargins(0, 0, 0, 0)
        on = {d.strip()[:3].lower() for d in str(self.app.s["schedule_days"]).split(",")}
        self.day_checks = {}
        for d in ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"):
            c = QCheckBox(d)
            c.setChecked(d.lower() in on)
            self.day_checks[d] = c
            dl.addWidget(c)
        dl.addStretch()
        sch.addRow("Days:", days_row)
        self.t_start, self.t_end = QTimeEdit(), QTimeEdit()
        for w, key in ((self.t_start, "schedule_start"), (self.t_end, "schedule_end")):
            w.setDisplayFormat("HH:mm")
            hh, mm = (int(v) for v in str(self.app.s[key]).split(":"))
            w.setTime(QTime(hh, mm))
        times = QWidget()
        tl = QHBoxLayout(times)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.addWidget(self.t_start)
        tl.addWidget(QLabel("to"))
        tl.addWidget(self.t_end)
        tl.addStretch()
        sch.addRow("Hours:", times)
        sch_box.setLayout(sch)
        layout.addWidget(sch_box)

        # Framing
        frame_box = QGroupBox("Auto Framing")
        frame_layout = QFormLayout()
        self._add_check(frame_layout, "auto_framing", "Enable Auto Framing")
        self._add_combo(frame_layout, "framing_mode", "Framing style", ["speaker", "group"],
                        display=["Active speaker - zoom on whoever is talking", "Group - keep everyone in view"])
        self._add_dspin(frame_layout, "framing_max_zoom", "Max Zoom", 1.0, 3.0, 0.1)
        self._add_dspin(frame_layout, "framing_smoothness", "Smoothness", 0.01, 0.5, 0.01)
        self._add_check(frame_layout, "record_framed", "Record Framed View")
        frame_box.setLayout(frame_layout)
        layout.addWidget(frame_box)

        # Output
        out_box = QGroupBox("Output (always encrypted)")
        out_layout = QFormLayout()
        path_row = QWidget()
        path_layout = QHBoxLayout()
        path_layout.setContentsMargins(0, 0, 0, 0)
        self.txt_recordings_dir = QLineEdit(self.app.s["recordings_dir"])
        btn_browse = QPushButton("Browse…")
        btn_browse.clicked.connect(self._browse_folder)
        path_layout.addWidget(self.txt_recordings_dir)
        path_layout.addWidget(btn_browse)
        path_row.setLayout(path_layout)
        out_layout.addRow("Recordings Folder:", path_row)
        self._add_spin(out_layout, "video_crf", "Video quality (CRF, lower = better)", 18, 32)
        self._add_combo(out_layout, "live_preset", "CPU encoder speed",
                        ["ultrafast", "superfast", "veryfast", "faster", "fast"])
        out_box.setLayout(out_layout)
        layout.addWidget(out_box)

        # Transcription
        trans_box = QGroupBox("Transcription (Whisper)")
        trans_layout = QFormLayout()
        self._add_check(trans_layout, "transcribe", "Enable Transcription")
        have = set(available_models())
        self._add_combo(trans_layout, "whisper_model", "Model",
                        list(WHISPER_MODEL_HINTS.keys()),
                        display=[v + ("" if k in have else "  - not included in this build")
                                 for k, v in WHISPER_MODEL_HINTS.items()])
        self._add_combo(trans_layout, "whisper_language", "Language", ["auto", "hi", "en"],
                        display=["Auto - Hindi or English", "Hindi / Hinglish", "English"])
        self._add_combo(trans_layout, "whisper_device", "Device", ["auto", "cpu", "cuda"])
        self._add_check(trans_layout, "keep_speech_track", "Keep the encrypted speech track after transcribing")
        trans_box.setLayout(trans_layout)
        layout.addWidget(trans_box)

        # Smart insights (all offline, pattern-based)
        smart_box = QGroupBox("Smart Insights (offline, no AI service)")
        smart_layout = QFormLayout()
        self._add_check(smart_layout, "auto_title", "Suggest a title from the transcript for untitled meetings")
        self._add_check(smart_layout, "detect_action_items", "Detect action items (will do / karna hai / कर देंगे)")
        self._add_check(smart_layout, "detect_decisions", "Detect decisions (decided / final hai / तय हुआ)")
        self._add_check(smart_layout, "detect_chapters", "Split long recordings into chapters")
        self._add_check(smart_layout, "cross_meeting_insights",
                        "Cross-meeting dashboard: top topics, recent actions, similar meetings")
        hint = QLabel("These features never leave the PC. They use pattern matching on the "
                      "encrypted transcripts already stored in the vault.")
        hint.setStyleSheet("color:#888;font-size:11px;")
        hint.setWordWrap(True)
        smart_layout.addRow(hint)
        smart_box.setLayout(smart_layout)
        layout.addWidget(smart_box)

        # Cleanup
        clean_box = QGroupBox("Automatic Cleanup")
        clean_layout = QFormLayout()
        self._add_check(clean_layout, "cleanup_enabled", "Enable Cleanup")
        self._add_spin(clean_layout, "compress_after_days", "Compress After (days, 0=never)", 0, 365)
        self._add_spin(clean_layout, "delete_after_days", "Delete After (days, 0=never)", 0, 365)
        self._add_spin(clean_layout, "max_storage_gb", "Max Storage (GB, 0=unlimited)", 0, 1000)
        self._add_check(clean_layout, "protect_starred", "Protect Starred Meetings")
        clean_box.setLayout(clean_layout)
        layout.addWidget(clean_box)

        # App
        app_box = QGroupBox("Application")
        app_layout = QFormLayout()
        self._add_combo(app_layout, "theme", "Theme", ["system", "light", "dark"])
        self._add_check(app_layout, "start_minimized", "Start Minimized")
        self._add_check(app_layout, "start_with_windows", "Start with Windows (silently, in the tray)")
        self._add_check(app_layout, "notifications", "Show notifications (recording started / saved / summary ready)")
        self._add_check(app_layout, "notify_show_summary",
                        "Include summary text in notifications (Windows stores notification history unencrypted)")
        app_box.setLayout(app_layout)
        layout.addWidget(app_box)

        layout.addStretch()
        content.setLayout(layout)
        for form in content.findChildren(QFormLayout):
            form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.FieldsStayAtSizeHint)
            form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        for kind in (QSpinBox, QDoubleSpinBox, QComboBox):
            for w in content.findChildren(kind):
                w.setMinimumWidth(180)
        self.txt_recordings_dir.setMinimumWidth(420)
        scroll.setWidget(content)

        # Sticky footer (outside scroll area)
        footer = QHBoxLayout()
        btn_reset = QPushButton("Reset to Defaults")
        btn_reset.clicked.connect(self._reset_defaults)
        btn_save = QPushButton("Save Settings")
        btn_save.setStyleSheet(
            "QPushButton{background:#0a84ff;color:white;padding:8px 18px;"
            "border:none;border-radius:5px;font-weight:600;}"
            "QPushButton:hover{background:#0969d9;}"
        )
        btn_save.clicked.connect(self._save)
        footer.addWidget(btn_reset)
        footer.addStretch()
        footer.addWidget(btn_save)

        main_layout = QVBoxLayout()
        main_layout.addWidget(scroll)
        main_layout.addLayout(footer)
        self.setLayout(main_layout)

    # ----------------- control helpers -----------------

    def _apply_tooltip(self, key, widget):
        tip = TOOLTIPS.get(key)
        if tip:
            widget.setToolTip(tip)

    def _add_spin(self, layout, key, label, min_val, max_val, step=1):
        w = QSpinBox()
        w.setRange(min_val, max_val)
        w.setSingleStep(step)
        w.setValue(int(self.app.s[key]))
        self._apply_tooltip(key, w)
        self.controls[key] = w
        layout.addRow(label + ":", w)

    def _add_dspin(self, layout, key, label, min_val, max_val, step):
        w = QDoubleSpinBox()
        w.setRange(min_val, max_val)
        w.setSingleStep(step)
        w.setValue(float(self.app.s[key]))
        self._apply_tooltip(key, w)
        self.controls[key] = w
        layout.addRow(label + ":", w)

    def _add_check(self, layout, key, label):
        w = QCheckBox(label)
        w.setChecked(bool(self.app.s[key]))
        self._apply_tooltip(key, w)
        self.controls[key] = w
        layout.addRow(w)

    def _add_combo(self, layout, key, label, options, display=None):
        w = QComboBox()
        # store the raw value in UserRole, show display text in the item
        for i, opt in enumerate(options):
            w.addItem(display[i] if display else opt, opt)
        current = str(self.app.s[key])
        idx = options.index(current) if current in options else 0
        w.setCurrentIndex(idx)
        self._apply_tooltip(key, w)
        self.controls[key] = w
        layout.addRow(label + ":", w)

    def _combo_value(self, w: QComboBox):
        data = w.currentData()
        return data if data is not None else w.currentText()

    # ----------------- actions -----------------

    def _browse_folder(self):
        folder = QFileDialog.getExistingDirectory(
            self, "Select Recordings Folder", self.txt_recordings_dir.text()
        )
        if not folder:
            return
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError as e:
            QMessageBox.warning(self, "Folder error", f"Could not create folder:\n{e}")
            return
        if not os.access(folder, os.W_OK):
            QMessageBox.warning(self, "Folder not writable",
                                "The selected folder is not writable. Pick another location.")
            return
        problem = recordings_dir_problem(folder)
        if problem:
            QMessageBox.warning(self, "Folder not allowed", problem)
            return
        # Never take over an existing personal folder: use a dedicated sub-folder
        if any(os.scandir(folder)) and not os.path.exists(os.path.join(folder, ".mrvault")):
            folder = os.path.join(folder, "MeetingRecorder Vault")
        self.txt_recordings_dir.setText(folder)

    def _reset_defaults(self):
        if QMessageBox.question(
            self, "Reset to defaults",
            "Restore every setting to its default value?\n(Your recordings and notes are kept.)",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return
        for key, w in self.controls.items():
            if key not in DEFAULTS:
                continue
            v = DEFAULTS[key]
            if isinstance(w, QSpinBox):
                w.setValue(int(v))
            elif isinstance(w, QDoubleSpinBox):
                w.setValue(float(v))
            elif isinstance(w, QCheckBox):
                w.setChecked(bool(v))
            elif isinstance(w, QComboBox):
                idx = w.findData(v)
                if idx < 0:
                    idx = w.findText(str(v))
                if idx >= 0:
                    w.setCurrentIndex(idx)
        self.txt_recordings_dir.setText(str(DEFAULTS["recordings_dir"]))

    def _save(self):
        updates = {}
        for key, widget in self.controls.items():
            if isinstance(widget, QSpinBox):
                updates[key] = widget.value()
            elif isinstance(widget, QDoubleSpinBox):
                updates[key] = widget.value()
            elif isinstance(widget, QCheckBox):
                updates[key] = widget.isChecked()
            elif isinstance(widget, QComboBox):
                updates[key] = self._combo_value(widget)
        updates["recordings_dir"] = self.txt_recordings_dir.text()
        updates["schedule_days"] = ",".join(d for d, c in self.day_checks.items() if c.isChecked())
        updates["schedule_start"] = self.t_start.time().toString("HH:mm")
        updates["schedule_end"] = self.t_end.time().toString("HH:mm")
        if updates.get("camera_fps", 0) <= 0:
            updates["camera_fps"] = DEFAULTS["camera_fps"]
        if updates.get("sample_rate", 0) <= 0:
            updates["sample_rate"] = DEFAULTS["sample_rate"]

        old_theme = self.app.s.get("theme", "system")
        # Snapshot BEFORE applying so we can record old→new for every
        # security-relevant toggle in the audit record.  Audit entries
        # already live in a tamper-evident hash chain, so recording the
        # exact policy regression (lock=5→30 min, autostart=on→off) in each
        # settings_changed event gives operators a usable trail.
        before = self.app.s.as_dict()
        try:
            changed = self.app.s.update(updates)
        except ValueError as e:
            QMessageBox.warning(self, "Not saved", str(e))
            return
        if changed:
            sec = self.app.s.security_relevant(changed)
            diff = {k: {"old": before.get(k), "new": updates.get(k)} for k in sec}
            self.app.audit.append("settings_changed", keys=",".join(sorted(changed)),
                                  security=",".join(sec),
                                  security_diff=diff)

        if updates.get("theme", old_theme) != old_theme:
            try:
                from .theme import apply_theme
                apply_theme(QApplication.instance(), updates["theme"])
            except Exception:
                pass

        msgs = ["Settings saved."]
        if "start_with_windows" in changed:
            from .. import autostart
            try:
                autostart.enable() if updates["start_with_windows"] else autostart.disable()
            except Exception as e:
                msgs.append(f"Could not update Windows startup: {e}")
        cam_keys = {k for k in changed if k.startswith("camera_") or k in ("low_light_enhance", "denoise_video",
                                                                         "software_autofocus")}
        mic_keys = {k for k in changed if k in ("mic_device", "sample_rate", "channels", "vad_aggressiveness")}
        if (cam_keys or mic_keys) and self.app.sm.is_recording():
            msgs.append("Camera/microphone changes will apply after the current recording.")
        else:
            if cam_keys:
                self.app.cam.restart()
            if mic_keys:
                self.app.aud.restart()
        if "recordings_dir" in changed:
            msgs.append("New recordings will be saved to the new folder after you restart the app. "
                        "Existing recordings stay where they are and remain in the library.")
        QMessageBox.information(self, "Settings", "\n\n".join(msgs))
