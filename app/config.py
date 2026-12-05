"""Settings management. All settings are stored in a local JSON file (no cloud)."""
from __future__ import annotations

import json
import os
import threading
from copy import deepcopy
from pathlib import Path

APP_NAME = "MeetingRecorder"
APP_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = APP_DIR / "data"
MODELS_DIR = APP_DIR / "models"
LOG_DIR = DATA_DIR / "logs"
SETTINGS_FILE = DATA_DIR / "settings.json"
DB_FILE = DATA_DIR / "library.db"

DEFAULTS: dict = {
    # ---- Camera ----
    "camera_index": 0,
    "camera_width": 1280,
    "camera_height": 720,
    "camera_fps": 30,
    "camera_backend": "dshow",          # dshow | msmf | any
    "camera_autofocus": True,
    "software_autofocus": True,         # hill-climb focus when the driver supports manual focus
    "low_light_enhance": True,          # CLAHE brightness boost in dark rooms
    "denoise_video": False,             # light temporal denoise (costs CPU)

    # ---- Audio ----
    "mic_device": None,                 # None = Windows default input
    "sample_rate": 48000,
    "channels": 1,
    "vad_aggressiveness": 2,            # 0..3 (webrtcvad), higher = stricter speech detection
    "noise_reduction": True,            # post-process noise reduction
    "noise_reduction_strength": 0.85,   # 0..1
    "loudness_normalize": True,

    # ---- Detection / auto session ----
    "auto_record": True,
    "detector": "auto",                 # auto | mediapipe | opencv
    "min_people": 1,
    "require_voice": True,              # trigger = people AND voice
    "start_after_seconds": 8,           # activity must persist this long to start
    "stop_after_idle_minutes": 3,       # no people+voice for this long -> stop
    "preroll_seconds": 5,               # keep N seconds before trigger
    "min_meeting_seconds": 30,          # shorter sessions are discarded
    "max_meeting_minutes": 240,         # safety split
    "voice_ratio_threshold": 0.15,      # fraction of recent audio frames that are speech

    # ---- Framing ----
    "auto_framing": True,
    "framing_max_zoom": 2.0,
    "framing_smoothness": 0.08,         # 0..1, lower = smoother/slower camera movement
    "record_framed": True,              # record the framed view (else full frame)

    # ---- Output / processing ----
    "recordings_dir": str(Path.home() / "Videos" / "MeetingRecorder"),
    "video_crf": 23,                    # x264 quality (lower = better/bigger)
    "video_preset": "medium",
    "audio_bitrate": "128k",
    "keep_raw_files": False,

    # ---- Transcription ----
    "transcribe": True,
    "whisper_model": "small",           # tiny | base | small | medium | large-v3
    "whisper_language": "auto",         # auto | hi | en
    "whisper_device": "auto",           # auto | cpu | cuda
    "transcribe_translate_to_english": False,

    # ---- Cleanup ----
    "cleanup_enabled": True,
    "compress_after_days": 30,          # re-encode smaller after N days (0 = never)
    "compress_crf": 30,
    "compress_max_height": 480,
    "delete_after_days": 180,           # 0 = never
    "max_storage_gb": 100,              # oldest deleted first when exceeded (0 = no limit)
    "protect_starred": True,            # starred meetings are never auto-deleted

    # ---- App ----
    "start_minimized": False,
    "start_with_windows": False,
    "show_preview": True,
}


class Settings:
    """Thread-safe settings store backed by data/settings.json."""

    def __init__(self, path: Path = SETTINGS_FILE):
        self.path = path
        self._lock = threading.RLock()
        self._data = deepcopy(DEFAULTS)
        self._listeners = []
        self.load()

    def load(self):
        with self._lock:
            if self.path.exists():
                try:
                    stored = json.loads(self.path.read_text(encoding="utf-8"))
                    for k, v in stored.items():
                        if k in DEFAULTS:
                            self._data[k] = v
                except (OSError, ValueError):
                    pass  # corrupt file -> keep defaults

    def save(self):
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._data, indent=2), encoding="utf-8")
            os.replace(tmp, self.path)
        for cb in list(self._listeners):
            try:
                cb()
            except Exception:
                pass

    def get(self, key, default=None):
        with self._lock:
            return self._data.get(key, DEFAULTS.get(key, default))

    def __getitem__(self, key):
        return self.get(key)

    def update(self, values: dict):
        with self._lock:
            for k, v in values.items():
                if k in DEFAULTS:
                    self._data[k] = v
        self.save()

    def as_dict(self) -> dict:
        with self._lock:
            return deepcopy(self._data)

    def on_change(self, cb):
        self._listeners.append(cb)

    @property
    def recordings_dir(self) -> Path:
        p = Path(self.get("recordings_dir"))
        p.mkdir(parents=True, exist_ok=True)
        return p


def ensure_dirs():
    for d in (DATA_DIR, MODELS_DIR, LOG_DIR):
        d.mkdir(parents=True, exist_ok=True)
