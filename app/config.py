"""Settings (local JSON file, integrity-protected).

settings.json contains no secrets, but changing it could weaken the app
(e.g. turn auto-record off, or point recordings at a network share). It is
therefore signed with an HMAC derived from the vault key: if someone edits it
outside the app, the change is rejected, defaults are used, and the event is
written to the audit log.
"""
from __future__ import annotations

import hmac
import json
import os
import threading
from copy import deepcopy
from pathlib import Path

from .paths import DEFAULT_RECORDINGS_DIR, SETTINGS_FILE
from .security import winapi

DEFAULTS: dict = {
    # ---- Camera ----
    "camera_index": 0,
    "camera_width": 1280,
    "camera_height": 720,
    "camera_fps": 30,
    "camera_backend": "dshow",          # dshow | msmf | any
    "camera_autofocus": True,
    "software_autofocus": True,
    "low_light_enhance": True,
    "denoise_video": False,

    # ---- Audio ----
    "mic_device": None,
    "sample_rate": 48000,
    "channels": 1,
    "vad_aggressiveness": 2,
    "noise_reduction": True,
    "noise_reduction_strength": 0.85,
    "loudness_normalize": True,

    # ---- Detection / auto session ----
    "auto_record": True,
    "detector": "auto",                 # auto | yunet | opencv
    "min_people": 2,                    # a single person alone does not trigger auto-record
    "require_voice": True,
    "start_after_seconds": 8,
    "stop_after_idle_minutes": 3,
    "preroll_seconds": 5,
    "min_meeting_seconds": 30,
    "max_meeting_minutes": 240,
    "voice_ratio_threshold": 0.15,
    "min_voices": 1,                    # experimental: distinct voices needed (1 = off)
    "schedule_enabled": False,          # only AUTO-record inside the schedule (manual always works)
    "schedule_days": "Mon,Tue,Wed,Thu,Fri",
    "schedule_start": "09:00",
    "schedule_end": "18:00",

    # ---- Framing ----
    "auto_framing": True,
    "framing_mode": "speaker",          # speaker = zoom on whoever is talking | group = keep everyone
    "framing_max_zoom": 2.0,
    "framing_smoothness": 0.08,
    "record_framed": True,

    # ---- Output ----
    "recordings_dir": str(DEFAULT_RECORDINGS_DIR),
    "video_crf": 23,
    "live_preset": "veryfast",          # x264 speed when no GPU encoder is present
    "audio_bitrate": "128k",

    # ---- Transcription ----
    "transcribe": True,
    "whisper_model": "small",
    "whisper_language": "auto",         # auto = Hindi or English (never other languages) | hi | en
    "whisper_device": "auto",
    "transcribe_translate_to_english": False,
    "keep_speech_track": False,

    # ---- Smart insights (all offline, no network, pattern-based) ----
    "auto_title": True,                 # suggest a title from the transcript if none set
    "detect_action_items": True,        # action items pane in Library
    "detect_decisions": True,           # decisions pane in Library
    "detect_chapters": True,            # chapter jump-list
    "cross_meeting_insights": True,     # similar meetings + keyword trends tab

    # ---- Cleanup ----
    "cleanup_enabled": True,
    "compress_after_days": 30,
    "compress_crf": 30,
    "compress_max_height": 480,
    "delete_after_days": 180,
    "max_storage_gb": 100,
    "protect_starred": True,

    # ---- Security ----
    "auto_lock_minutes": 5,             # 0 = never
    "lock_on_hide": True,               # lock when minimised to the tray
    "block_screen_capture": True,       # hide the window from screenshots/recorders

    # ---- App ----
    "start_minimized": False,
    "start_with_windows": True,         # start silently in the tray at login
    "notifications": True,              # tray notifications: recording started / saved / transcript ready
    "notify_show_summary": False,       # put summary text in notifications (Windows keeps them in its
                                        # notification history, outside the encrypted vault)
    "theme": "system",
}

_SECURITY_RELEVANT = {"recordings_dir", "auto_record", "auto_lock_minutes", "lock_on_hide",
                      "block_screen_capture", "delete_after_days", "max_storage_gb", "protect_starred"}


def recordings_dir_problem(path: str) -> str | None:
    """Recordings must stay on a local fixed disk (never a network share)."""
    if not path:
        return "Choose a folder."
    raw = str(path).strip()
    if raw.startswith(("\\\\", "//")) or "://" in raw:
        return "Network folders are not allowed - recordings must stay on this PC."
    p = os.path.abspath(raw)
    if p.startswith(("\\\\", "//")):
        return "Network folders are not allowed - recordings must stay on this PC."
    try:
        real = os.path.realpath(p)
    except OSError:
        real = p
    if real.startswith(("\\\\", "//")):
        return "That folder links to a network location - not allowed."
    t = winapi.drive_type(real)
    if t == winapi.DRIVE_REMOTE:
        return "Mapped network drives are not allowed - recordings must stay on this PC."
    if t not in (winapi.DRIVE_FIXED,):
        return "Choose a folder on an internal (fixed) drive."
    return None


def network_path_problem(path: str) -> str | None:
    """Exports may go to local or USB drives, never to a network location."""
    raw = str(path).strip()
    if raw.startswith(("\\\\", "//")) or "://" in raw:
        return "Exporting to a network location is not allowed."
    try:
        real = os.path.realpath(os.path.abspath(raw))
    except OSError:
        real = raw
    if real.startswith(("\\\\", "//")) or winapi.drive_type(real) == winapi.DRIVE_REMOTE:
        return "Exporting to a network drive is not allowed."
    return None


def _canon(d: dict) -> bytes:
    return json.dumps(d, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


class Settings:
    def __init__(self, path: Path = SETTINGS_FILE, mac_fn=None):
        self.path = Path(path)
        self._mac = mac_fn
        self._lock = threading.RLock()
        self._data = deepcopy(DEFAULTS)
        self._listeners = []
        self.tampered = False
        self.rejected_dir: str | None = None
        self.load()

    def load(self):
        with self._lock:
            if not self.path.exists():
                return
            try:
                stored = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self.tampered = True
                return
            mac = stored.pop("_mac", None)
            if self._mac is not None:
                if mac is None or not hmac.compare_digest(str(mac), self._mac(_canon(stored))):
                    self.tampered = True
                    return
            for k, v in stored.items():
                if k in DEFAULTS:
                    self._data[k] = v
            problem = recordings_dir_problem(str(self._data["recordings_dir"]))
            if problem:
                self.rejected_dir = str(self._data["recordings_dir"])
                self._data["recordings_dir"] = DEFAULTS["recordings_dir"]

    def save(self):
        with self._lock:
            body = deepcopy(self._data)
            if self._mac is not None:
                body["_mac"] = self._mac(_canon(self._data))
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(body, indent=2), encoding="utf-8")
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

    def update(self, values: dict) -> list[str]:
        """Apply + save. Returns the keys that actually changed."""
        changed = []
        with self._lock:
            if "recordings_dir" in values:
                problem = recordings_dir_problem(str(values["recordings_dir"]))
                if problem:
                    raise ValueError(problem)
            for k, v in values.items():
                if k in DEFAULTS and self._data.get(k) != v:
                    self._data[k] = v
                    changed.append(k)
        self.save()
        return changed

    @staticmethod
    def security_relevant(keys) -> list[str]:
        return [k for k in keys if k in _SECURITY_RELEVANT]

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
