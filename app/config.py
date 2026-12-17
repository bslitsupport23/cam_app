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
                      "block_screen_capture", "delete_after_days", "max_storage_gb", "protect_starred",
                      # Toggling these also changes what leaves the vault or
                      # how the app persists itself on this machine.
                      "notify_show_summary", "start_with_windows"}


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
    def __init__(self, path: Path = SETTINGS_FILE, mac_fn=None,
                 get_gen_anchor=None, set_gen_anchor=None):
        self.path = Path(path)
        self._mac = mac_fn
        self._lock = threading.RLock()
        self._data = deepcopy(DEFAULTS)
        self._listeners = []
        self.tampered = False
        self.rolled_back = False
        self.rejected_dir: str | None = None
        # Freshness anchor stored inside the vault's rollback-protected state.
        # None means the caller does not want freshness enforcement (tests).
        self._get_gen = get_gen_anchor
        self._set_gen = set_gen_anchor
        self._gen = 0
        self.load()

    def load(self):
        with self._lock:
            # Seed _gen from the anchor FIRST so a later save() cannot roll
            # the anchor backward even if the file is absent or unreadable.
            anchor = 0
            if self._get_gen is not None:
                try:
                    anchor = int(self._get_gen() or 0)
                except Exception:
                    __import__("logging").getLogger(__name__).exception(
                        "settings anchor read failed")
            self._gen = anchor
            if not self.path.exists():
                if anchor > 0:
                    # settings.json is gone but the vault remembers a prior
                    # save — an attacker (or malware) deleted the file.  Do
                    # NOT silently apply defaults; flag it so the audit log
                    # fires and the UI shows the tamper banner.
                    self.tampered = True
                    self.rolled_back = True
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
            # Freshness: _gen must not go backwards versus the anchor kept
            # in the vault state (which is itself rollback-protected). An
            # attacker who re-plays an older-but-MAC-valid settings.json
            # is caught here. gen is INSIDE the MACed payload.
            stored_gen = int(stored.pop("_gen", 0))
            if self._get_gen is not None:
                if stored_gen < anchor:
                    self.tampered = True
                    self.rolled_back = True
                    return
                self._gen = max(stored_gen, anchor)
            else:
                self._gen = stored_gen
            for k, v in stored.items():
                if k in DEFAULTS:
                    self._data[k] = v
            problem = recordings_dir_problem(str(self._data["recordings_dir"]))
            if problem:
                self.rejected_dir = str(self._data["recordings_dir"])
                self._data["recordings_dir"] = DEFAULTS["recordings_dir"]

    def save(self):
        with self._lock:
            # Re-read the live anchor so repeated save()s cannot regress it
            # (e.g. after a wipe + first save).  The anti-rollback promise is
            # that the anchor is monotone.
            if self._get_gen is not None:
                try:
                    live_anchor = int(self._get_gen() or 0)
                    if live_anchor > self._gen:
                        self._gen = live_anchor
                except Exception:
                    __import__("logging").getLogger(__name__).exception(
                        "settings anchor read failed before save")
            new_gen = int(self._gen) + 1
            body = deepcopy(self._data)
            body["_gen"] = new_gen
            if self._mac is not None:
                body["_mac"] = self._mac(_canon({**self._data, "_gen": new_gen}))
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(body, indent=2), encoding="utf-8")
            os.replace(tmp, self.path)
            self._gen = new_gen
            # Advance the external anchor ONLY after the file write succeeds
            # so a transient write failure cannot leave anchor=N+1 with the
            # on-disk file at N (which would make the file read as
            # rolled-back and wipe security-relevant settings to defaults).
            if self._set_gen is not None:
                try:
                    self._set_gen(new_gen)
                except Exception:
                    __import__("logging").getLogger(__name__).exception(
                        "settings freshness anchor write failed")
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
