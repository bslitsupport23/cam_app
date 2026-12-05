"""Auto-recording session state machine.

Monitors detection + audio -> starts/stops recording based on room activity.
Keeps a rolling pre-roll buffer (compressed JPEGs in RAM) so the first seconds
of a meeting are never lost.
"""
from __future__ import annotations

import logging
import time
from collections import deque
from enum import Enum

import cv2
import numpy as np

from .framing import AutoFramer
from .recorder import SessionRecorder

log = logging.getLogger(__name__)


class State(Enum):
    IDLE = "idle"
    WARMING = "warming"      # activity detected, waiting to confirm it's sustained
    RECORDING = "recording"
    COOLDOWN = "cooldown"    # recording paused, waiting to see if people return


class SessionManager:
    def __init__(self, camera, detector, audio, settings, on_session_done=None):
        self.cam = camera
        self.det = detector
        self.aud = audio
        self.s = settings
        self.on_session_done = on_session_done
        self.state = State.IDLE
        self.recorder: SessionRecorder | None = None
        self.framer = AutoFramer(settings) if settings["auto_framing"] else None
        self._state_since = time.time()
        self._preroll = deque(maxlen=300)  # 10 s @ 30 fps
        self._warmup_ts = []
        self._last_step = 0.0

    def step(self):
        """Call this every frame (from the main UI loop or a timer)."""
        now = time.time()
        if now - self._last_step < 0.015:  # 60 Hz max
            return
        self._last_step = now
        frame, _ = self.cam.latest()
        if frame is None:
            return
        d = self.det.get()
        voice = self.aud.voice_ratio if self.aud else 0.0
        active = self._is_active(d.people, voice)
        elapsed = now - self._state_since

        if self.state == State.IDLE:
            self._maintain_preroll(frame)
            if active:
                self._warmup_ts.append(now)
                self.state = State.WARMING
                self._state_since = now
                log.info("Activity detected - warming")

        elif self.state == State.WARMING:
            self._maintain_preroll(frame)
            self._warmup_ts = [t for t in self._warmup_ts if now - t < 2.0]
            if active:
                self._warmup_ts.append(now)
            if elapsed >= self.s["start_after_seconds"]:
                # activity sustained -> start recording
                self._start_recording()
                self.state = State.RECORDING
                self._state_since = now
            elif not active and elapsed > 1.5:
                self.state = State.IDLE
                self._state_since = now
                self._warmup_ts.clear()
                log.info("False alarm - back to idle")

        elif self.state == State.RECORDING:
            out_frame = self.framer.apply(frame, d.boxes) if self.framer and self.s["record_framed"] else frame
            self.recorder.write(out_frame, d.people, voice)
            self._maintain_preroll(frame)
            if not active:
                self.state = State.COOLDOWN
                self._state_since = now
                log.info("Activity stopped - cooldown")
            # safety split for extremely long meetings
            if self.recorder.duration >= self.s["max_meeting_minutes"] * 60:
                self._finish_recording()
                self.state = State.IDLE
                self._state_since = now
                log.info("Max duration reached - split")

        elif self.state == State.COOLDOWN:
            out_frame = self.framer.apply(frame, d.boxes) if self.framer and self.s["record_framed"] else frame
            self.recorder.write(out_frame, d.people, voice)
            self._maintain_preroll(frame)
            if active:
                self.state = State.RECORDING
                self._state_since = now
                log.info("Activity resumed")
            elif elapsed >= self.s["stop_after_idle_minutes"] * 60:
                self._finish_recording()
                self.state = State.IDLE
                self._state_since = now

    def _is_active(self, people: int, voice: float) -> bool:
        if not self.s["auto_record"]:
            return False
        if people < self.s["min_people"]:
            return False
        if self.s["require_voice"] and voice < self.s["voice_ratio_threshold"]:
            return False
        return True

    def _maintain_preroll(self, frame):
        # keep JPEG-compressed frames so pre-roll doesn't eat RAM
        _, jpg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
        self._preroll.append((time.time(), jpg.tobytes()))

    def _start_recording(self):
        w, h = self.cam.frame_size()
        fps = int(self.s["camera_fps"])
        # preroll: keep only the last N seconds
        pre_secs = float(self.s["preroll_seconds"])
        cutoff = time.time() - pre_secs
        preroll = [(t, j) for (t, j) in list(self._preroll) if t >= cutoff]
        self.recorder = SessionRecorder(self.s.recordings_dir, w, h, fps, self.aud, preroll)
        if self.framer:
            self.framer.reset()
        log.info("Meeting started")

    def _finish_recording(self):
        if self.recorder is None:
            return
        dur = self.recorder.duration
        if dur < self.s["min_meeting_seconds"]:
            self.recorder.discard()
            log.info("Session too short (%.0fs) - discarded", dur)
            self.recorder = None
            return
        meta = self.recorder.finish()
        self.recorder = None
        if self.on_session_done:
            try:
                self.on_session_done(meta)
            except Exception:
                log.exception("on_session_done callback failed")

    def manual_start(self):
        """UI button: force a recording to start."""
        if self.state in (State.RECORDING, State.COOLDOWN):
            return
        self._start_recording()
        self.state = State.RECORDING
        self._state_since = time.time()

    def manual_stop(self):
        """UI button: force the current recording to stop."""
        if self.state not in (State.RECORDING, State.COOLDOWN):
            return
        self._finish_recording()
        self.state = State.IDLE
        self._state_since = time.time()

    def is_recording(self) -> bool:
        return self.state in (State.RECORDING, State.COOLDOWN)

    def current_duration(self) -> float:
        return self.recorder.duration if self.recorder else 0.0
