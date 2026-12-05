"""Settings tab: all configuration options grouped logically."""
from __future__ import annotations

from PySide6.QtWidgets import (QWidget, QVBoxLayout, QFormLayout, QSpinBox,
                               QDoubleSpinBox, QCheckBox, QComboBox, QPushButton,
                               QLineEdit, QFileDialog, QGroupBox, QScrollArea, QMessageBox)


class SettingsTab(QWidget):
    def __init__(self, app_state, parent):
        super().__init__()
        self.app = app_state
        self.parent_win = parent
        self.controls = {}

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
        det_box = QGroupBox("Detection & Auto-Recording")
        det_layout = QFormLayout()
        self._add_check(det_layout, "auto_record", "Auto-Record (Enable Detection)")
        self._add_combo(det_layout, "detector", "Detector", ["auto", "mediapipe", "opencv"])
        self._add_spin(det_layout, "min_people", "Min People to Trigger", 1, 10)
        self._add_check(det_layout, "require_voice", "Require Voice Activity")
        self._add_spin(det_layout, "start_after_seconds", "Start After (seconds)", 1, 60)
        self._add_spin(det_layout, "stop_after_idle_minutes", "Stop After Idle (minutes)", 1, 30)
        self._add_spin(det_layout, "preroll_seconds", "Pre-roll (seconds)", 0, 30)
        self._add_spin(det_layout, "min_meeting_seconds", "Min Meeting Duration (seconds)", 10, 600)
        det_box.setLayout(det_layout)
        layout.addWidget(det_box)

        # Framing
        frame_box = QGroupBox("Auto Framing")
        frame_layout = QFormLayout()
        self._add_check(frame_layout, "auto_framing", "Enable Auto Framing")
        self._add_dspin(frame_layout, "framing_max_zoom", "Max Zoom", 1.0, 3.0, 0.1)
        self._add_dspin(frame_layout, "framing_smoothness", "Smoothness", 0.01, 0.5, 0.01)
        self._add_check(frame_layout, "record_framed", "Record Framed View")
        frame_box.setLayout(frame_layout)
        layout.addWidget(frame_box)

        # Output
        out_box = QGroupBox("Output")
        out_layout = QFormLayout()
        path_row = QWidget()
        path_layout = QVBoxLayout()
        path_layout.setContentsMargins(0, 0, 0, 0)
        self.txt_recordings_dir = QLineEdit(self.app.s["recordings_dir"])
        btn_browse = QPushButton("Browse...")
        btn_browse.clicked.connect(self._browse_folder)
        path_layout.addWidget(self.txt_recordings_dir)
        path_layout.addWidget(btn_browse)
        path_row.setLayout(path_layout)
        out_layout.addRow("Recordings Folder:", path_row)
        self._add_spin(out_layout, "video_crf", "Video CRF (lower=better)", 18, 32)
        self._add_combo(out_layout, "video_preset", "Video Preset", ["ultrafast", "veryfast", "fast", "medium", "slow"])
        self._add_check(out_layout, "keep_raw_files", "Keep Raw Files")
        out_box.setLayout(out_layout)
        layout.addWidget(out_box)

        # Transcription
        trans_box = QGroupBox("Transcription (Whisper)")
        trans_layout = QFormLayout()
        self._add_check(trans_layout, "transcribe", "Enable Transcription")
        self._add_combo(trans_layout, "whisper_model", "Model", ["tiny", "base", "small", "medium", "large-v3"])
        self._add_combo(trans_layout, "whisper_language", "Language", ["auto", "en", "hi"])
        self._add_combo(trans_layout, "whisper_device", "Device", ["auto", "cpu", "cuda"])
        trans_box.setLayout(trans_layout)
        layout.addWidget(trans_box)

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
        self._add_check(app_layout, "start_minimized", "Start Minimized")
        self._add_check(app_layout, "start_with_windows", "Start with Windows")
        app_box.setLayout(app_layout)
        layout.addWidget(app_box)

        # Save button
        btn_save = QPushButton("Save Settings")
        btn_save.clicked.connect(self._save)
        layout.addWidget(btn_save)

        layout.addStretch()
        content.setLayout(layout)
        scroll.setWidget(content)

        main_layout = QVBoxLayout()
        main_layout.addWidget(scroll)
        self.setLayout(main_layout)

    def _add_spin(self, layout, key, label, min_val, max_val, step=1):
        w = QSpinBox()
        w.setRange(min_val, max_val)
        w.setSingleStep(step)
        w.setValue(int(self.app.s[key]))
        self.controls[key] = w
        layout.addRow(label + ":", w)

    def _add_dspin(self, layout, key, label, min_val, max_val, step):
        w = QDoubleSpinBox()
        w.setRange(min_val, max_val)
        w.setSingleStep(step)
        w.setValue(float(self.app.s[key]))
        self.controls[key] = w
        layout.addRow(label + ":", w)

    def _add_check(self, layout, key, label):
        w = QCheckBox(label)
        w.setChecked(bool(self.app.s[key]))
        self.controls[key] = w
        layout.addRow(w)

    def _add_combo(self, layout, key, label, options):
        w = QComboBox()
        w.addItems(options)
        w.setCurrentText(str(self.app.s[key]))
        self.controls[key] = w
        layout.addRow(label + ":", w)

    def _browse_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Select Recordings Folder")
        if folder:
            self.txt_recordings_dir.setText(folder)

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
                updates[key] = widget.currentText()
        updates["recordings_dir"] = self.txt_recordings_dir.text()
        self.app.s.update(updates)

        # Apply changes that need a restart
        if self.app.cam:
            self.app.cam.restart()
        if self.app.aud:
            self.app.aud.restart()

        QMessageBox.information(self, "Settings Saved", "Settings have been saved and applied.")
