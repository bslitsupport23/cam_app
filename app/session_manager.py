"""Auto-recording state machine (runs in its own thread, independent of the UI).

IDLE -> WARMING (activity seen) -> RECORDING -> COOLDOWN (activity stopped)
     -> RECORDING (activity resumed) or -> finished after the idle timeout.

Manual start/stop requests from the UI are queued and executed by this thread,
so the UI never blocks while ffmpeg flushes. Finishing a meeting happens in a
separate finalizer thread so a new meeting can start immediately.
"""
from __future__ import annotations

import logging
import threading
import time
from collections import deque
from enum import Enum

import cv2

from .framing import AutoFramer
from .recorder import SecureRecorder

log = logging.getLogger(__name__)


class State(Enum):
    IDLE = "idle"
    WARMING = "warming"
    RECORDING = "recording"
    COOLDOWN = "cooldown"


class SessionManager(threading.Thread):
    TICK = 0.05  # 20 Hz

    def __init__(self, camera, detector, audio, settings, store, ff, audit,
                 on_session_done=None, on_error=None, on_started=None):
        super().__init__(daemon=True, name="SessionManager")
        self.cam, self.det, self.aud, self.s = camera, detector, audio, settings
        self.store, self.ff, self.audit = store, ff, audit
        self.on_session_done = on_session_done
        self.on_error = on_error
        self.on_started = on_started
        self.state = State.IDLE
        self.recorder: SecureRecorder | None = None
        self.framer = AutoFramer(settings)
        self._since = time.time()
        self._preroll: deque = deque()
        self._last_preroll = 0.0
        self._cmd: deque = deque()
        self._running = threading.Event()
        self._finalizers: list[threading.Thread] = []
        self.last_error: str | None = None
        self.finalizing = 0

    # ------------------------------------------------------------ thread
    def run(self):
        self._running.set()
        while self._running.is_set():
            t0 = time.time()
            try:
                self._tick()
            except Exception as e:
                log.exception("session tick failed")
                self.last_error = str(e)
            time.sleep(max(0.0, self.TICK - (time.time() - t0)))
        if self.recorder is not None:
            self._finish("app_exit", wait=True)

    def stop(self, timeout: float = 120):
        self._running.clear()
        self.join(timeout=timeout)
        for t in list(self._finalizers):
            t.join(timeout=timeout)

    # ------------------------------------------------------------ UI API (thread-safe)
    def manual_start(self):
        self._cmd.append("start")

    def manual_stop(self):
        self._cmd.append("stop")

    def is_recording(self) -> bool:
        return self.state in (State.RECORDING, State.COOLDOWN)

    def current_duration(self) -> float:
        r = self.recorder
        return r.duration if r else 0.0

    # ------------------------------------------------------------ internals
    def _frame_for_recording(self):
        frame, _ = self.cam.latest()
        if frame is None:
            return None
        if self.s["auto_framing"] and self.s["record_framed"]:
            return self.framer.apply(frame, self.det.get().boxes)
        return frame.copy()

    def _is_active(self, people: int, voice: float) -> bool:
        if not self.s["auto_record"]:
            return False
        if people < int(self.s["min_people"]):
            return False
        if self.s["require_voice"] and voice < float(self.s["voice_ratio_threshold"]):
            return False
        return True

    def _keep_preroll(self, frame, now):
        secs = float(self.s["preroll_seconds"])
        if secs <= 0:
            self._preroll.clear()
            return
        if now - self._last_preroll < 1.0 / 15:     # 15 fps is plenty for a few seconds
            return
        self._last_preroll = now
        ok, jpg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
        if ok:
            self._preroll.append((now, jpg.tobytes()))   # RAM only, never written to disk
        while self._preroll and now - self._preroll[0][0] > secs:
            self._preroll.popleft()

    def _tick(self):
        now = time.time()
        frame, _ = self.cam.latest()
        d = self.det.get()
        voice = self.aud.voice_ratio if self.aud else 0.0
        active = self._is_active(d.people, voice)
        if frame is not None and not self.is_recording():
            self._keep_preroll(frame, now)

        while self._cmd:
            cmd = self._cmd.popleft()
            if cmd == "start" and not self.is_recording():
                self._start("manual")
            elif cmd == "stop" and self.is_recording():
                self._finish("manual")
                return

        rec = self.recorder
        if rec is not None:
            rec.note_stats(d.people, voice)
            if rec.failed:
                self.last_error = rec.failed
                self._finish("error")
                return
            if rec.duration >= float(self.s["max_meeting_minutes"]) * 60:
                self._finish("max_length")
                return

        elapsed = now - self._since
        if self.state == State.IDLE:
            if active:
                self._set(State.WARMING)
        elif self.state == State.WARMING:
            if not active and elapsed > 1.5:
                self._set(State.IDLE)
            elif elapsed >= float(self.s["start_after_seconds"]):
                self._start("auto")
        elif self.state == State.RECORDING:
            if not active and rec and rec.trigger == "auto":
                self._set(State.COOLDOWN)
        elif self.state == State.COOLDOWN:
            if active:
                self._set(State.RECORDING)
            elif elapsed >= float(self.s["stop_after_idle_minutes"]) * 60:
                self._finish("idle")

    def _set(self, st: State):
        if st != self.state:
            log.info("state %s -> %s", self.state.name, st.name)
        self.state = st
        self._since = time.time()

    def _start(self, trigger: str):
        if self.ff is None or not self.ff.ok:
            self.last_error = "ffmpeg unavailable - cannot record"
            self._set(State.IDLE)
            return
        w, h = self.cam.frame_size()
        preroll = list(self._preroll) if trigger == "auto" else []
        self._preroll.clear()
        try:
            self.framer.reset()
            self.recorder = SecureRecorder(
                store=self.store, ff=self.ff, settings=self.s, audio_engine=self.aud,
                frame_source=self._frame_for_recording, preroll=preroll, size=(w, h),
                fps=int(self.s["camera_fps"]), trigger=trigger)
        except Exception as e:
            log.exception("could not start recording")
            self.last_error = f"could not start recording: {e}"
            self.recorder = None
            self._set(State.IDLE)
            if self.on_error:
                self.on_error(self.last_error)
            return
        self.last_error = None
        self.audit.append("recording_started", meeting=self.recorder.mid, trigger=trigger)
        if self.on_started:
            try:
                self.on_started(self.recorder.mid, trigger)
            except Exception:
                log.exception("on_started callback failed")
        self._set(State.RECORDING)

    def _finish(self, reason: str, wait: bool = False):
        rec, self.recorder = self.recorder, None
        self._set(State.IDLE)
        if rec is None:
            return

        def work():
            self.finalizing += 1
            try:
                if rec.duration < float(self.s["min_meeting_seconds"]) and reason not in ("manual",):
                    rec.discard()
                    self.audit.append("recording_discarded", meeting=rec.mid, reason="too_short",
                                      seconds=round(rec.duration, 1))
                    return
                meta = rec.finish()
                self.audit.append("recording_saved", meeting=rec.mid, reason=reason,
                                  seconds=round(meta["duration"], 1), status=meta["status"])
                if self.on_session_done:
                    self.on_session_done(meta)
            except Exception as e:
                log.exception("finalizing %s failed", rec.mid)
                self.last_error = f"saving meeting failed: {e}"
                if self.on_error:
                    self.on_error(self.last_error)
            finally:
                self.finalizing -= 1

        t = threading.Thread(target=work, daemon=False, name=f"Finalize-{rec.mid}")
        self._finalizers = [x for x in self._finalizers if x.is_alive()] + [t]
        t.start()
        if wait:
            t.join()
