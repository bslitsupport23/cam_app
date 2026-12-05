"""Webcam capture with driver auto-focus/exposure, software focus assist and
low-light enhancement. Runs in its own thread and always exposes the latest frame."""
from __future__ import annotations

import logging
import threading
import time

import cv2
import numpy as np

log = logging.getLogger(__name__)

BACKENDS = {"dshow": cv2.CAP_DSHOW, "msmf": cv2.CAP_MSMF, "any": cv2.CAP_ANY}


def list_cameras(max_index: int = 6, backend: str = "dshow") -> list[int]:
    """Probe camera indexes (used by settings screen)."""
    found = []
    api = BACKENDS.get(backend, cv2.CAP_ANY)
    for i in range(max_index):
        cap = cv2.VideoCapture(i, api)
        if cap is not None and cap.isOpened():
            ok, _ = cap.read()
            if ok:
                found.append(i)
        cap.release()
    return found


def sharpness(gray: np.ndarray) -> float:
    """Variance of Laplacian - standard focus measure (higher = sharper)."""
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


class LowLightEnhancer:
    """Adaptive brightness/contrast boost using CLAHE on the L channel.
    Only kicks in when the scene is dark, so normal scenes are untouched."""

    def __init__(self):
        self.clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        self._gain = 0.0

    def __call__(self, frame: np.ndarray) -> np.ndarray:
        small = cv2.resize(frame, (160, 90))
        mean = float(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY).mean())
        target = 1.0 if mean < 70 else (0.5 if mean < 95 else 0.0)
        self._gain += (target - self._gain) * 0.05  # smooth to avoid flicker
        if self._gain < 0.05:
            return frame
        lab = cv2.cvtColor(frame, cv2.COLOR_BGR2LAB)
        l, a, b = cv2.split(lab)
        l2 = self.clahe.apply(l)
        l = cv2.addWeighted(l2, self._gain, l, 1.0 - self._gain, 0)
        return cv2.cvtColor(cv2.merge((l, a, b)), cv2.COLOR_LAB2BGR)


class SoftwareAutofocus:
    """Hill-climbing focus search for webcams that expose CAP_PROP_FOCUS but
    whose built-in autofocus is poor/absent. Triggered on demand or when
    sharpness drops significantly for a sustained period."""

    def __init__(self, cap: cv2.VideoCapture):
        self.cap = cap
        self.supported = False
        self.baseline = None
        self._low_since = None
        self.busy = False
        try:
            v = cap.get(cv2.CAP_PROP_FOCUS)
            # probe: if setting focus is accepted the camera supports manual focus
            self.supported = cap.set(cv2.CAP_PROP_FOCUS, v if v >= 0 else 0)
        except Exception:
            self.supported = False

    def observe(self, s: float) -> bool:
        """Feed sharpness each frame. Returns True if a refocus should run."""
        if not self.supported or self.busy:
            return False
        if self.baseline is None:
            self.baseline = s
            return False
        self.baseline = 0.98 * self.baseline + 0.02 * s
        if s < self.baseline * 0.55:
            self._low_since = self._low_since or time.time()
            if time.time() - self._low_since > 4.0:
                self._low_since = None
                return True
        else:
            self._low_since = None
        return False

    def run(self, grab_gray):
        """grab_gray() -> grayscale frame. Coarse sweep then fine sweep."""
        if not self.supported:
            return
        self.busy = True
        try:
            self.cap.set(cv2.CAP_PROP_AUTOFOCUS, 0)

            def score_at(pos):
                self.cap.set(cv2.CAP_PROP_FOCUS, pos)
                time.sleep(0.12)
                vals = []
                for _ in range(3):
                    g = grab_gray()
                    if g is not None:
                        vals.append(sharpness(g))
                return max(vals) if vals else 0.0

            coarse = list(range(0, 256, 25))
            scores = [(score_at(p), p) for p in coarse]
            best_s, best_p = max(scores)
            fine = range(max(0, best_p - 20), min(255, best_p + 20) + 1, 5)
            for p in fine:
                s = score_at(p)
                if s > best_s:
                    best_s, best_p = s, p
            self.cap.set(cv2.CAP_PROP_FOCUS, best_p)
            self.baseline = best_s
            log.info("Software autofocus locked at %s (sharpness %.1f)", best_p, best_s)
        finally:
            self.busy = False


class Camera(threading.Thread):
    def __init__(self, settings):
        super().__init__(daemon=True, name="Camera")
        self.s = settings
        self._lock = threading.Lock()
        self._frame = None
        self._frame_ts = 0.0
        self._running = threading.Event()
        self.cap = None
        self.af = None
        self.enhancer = LowLightEnhancer()
        self.fps_measured = 0.0
        self.sharpness = 0.0
        self.error = None
        self._refocus_requested = False
        self._reopen = False
        self._prev = None

    # ---------- lifecycle ----------
    def open(self) -> bool:
        api = BACKENDS.get(self.s["camera_backend"], cv2.CAP_ANY)
        cap = cv2.VideoCapture(int(self.s["camera_index"]), api)
        if not cap.isOpened():
            self.error = f"Camera {self.s['camera_index']} could not be opened"
            log.error(self.error)
            return False
        # MJPG lets most USB webcams deliver 720p/1080p at 30 fps
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, int(self.s["camera_width"]))
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, int(self.s["camera_height"]))
        cap.set(cv2.CAP_PROP_FPS, int(self.s["camera_fps"]))
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        if self.s["camera_autofocus"]:
            cap.set(cv2.CAP_PROP_AUTOFOCUS, 1)
        # Auto exposure: DirectShow uses 0.75 / MSMF uses 1 / 3 on some drivers
        for v in (0.75, 1, 3):
            if cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, v):
                break
        cap.set(cv2.CAP_PROP_AUTO_WB, 1)
        self.cap = cap
        self.af = SoftwareAutofocus(cap) if self.s["software_autofocus"] else None
        if self.af and self.s["camera_autofocus"]:
            cap.set(cv2.CAP_PROP_AUTOFOCUS, 1)  # keep hardware AF active until a refocus is needed
        w = cap.get(cv2.CAP_PROP_FRAME_WIDTH)
        h = cap.get(cv2.CAP_PROP_FRAME_HEIGHT)
        log.info("Camera opened %dx%d, manual focus support=%s", w, h, bool(self.af and self.af.supported))
        self.error = None
        return True

    def run(self):
        self._running.set()
        while self._running.is_set():
            if self.cap is None and not self.open():
                time.sleep(3)  # retry (camera unplugged / busy)
                continue
            self._loop()
            if self.cap is not None:
                self.cap.release()
                self.cap = None

    def _loop(self):
        n, t0 = 0, time.time()
        fails = 0
        while self._running.is_set():
            if self._reopen:
                self._reopen = False
                return
            ok, frame = self.cap.read()
            if not ok or frame is None:
                fails += 1
                if fails > 30:
                    self.error = "Camera stopped delivering frames - reconnecting"
                    log.warning(self.error)
                    return
                time.sleep(0.02)
                continue
            fails = 0
            frame = self._process(frame)
            with self._lock:
                self._frame = frame
                self._frame_ts = time.time()
            n += 1
            if n % 15 == 0:
                gray = cv2.cvtColor(cv2.resize(frame, (640, 360)), cv2.COLOR_BGR2GRAY)
                self.sharpness = sharpness(gray)
                need = self.af.observe(self.sharpness) if self.af else False
                if (need or self._refocus_requested) and self.af and self.af.supported:
                    self._refocus_requested = False
                    self.af.run(self._grab_gray)
            dt = time.time() - t0
            if dt >= 2.0:
                self.fps_measured = n / dt
                n, t0 = 0, time.time()

    def _grab_gray(self):
        ok, f = self.cap.read()
        if not ok:
            return None
        with self._lock:
            self._frame = self._process(f)
            self._frame_ts = time.time()
        return cv2.cvtColor(cv2.resize(f, (640, 360)), cv2.COLOR_BGR2GRAY)

    def _process(self, frame):
        if self.s["low_light_enhance"]:
            frame = self.enhancer(frame)
        if self.s["denoise_video"]:
            if self._prev is not None and self._prev.shape == frame.shape:
                frame = cv2.addWeighted(frame, 0.7, self._prev, 0.3, 0)
            self._prev = frame
        return frame

    # ---------- public API ----------
    def latest(self):
        with self._lock:
            return (None if self._frame is None else self._frame), self._frame_ts

    def request_refocus(self):
        self._refocus_requested = True

    def open_driver_settings(self):
        """Opens the native DirectShow camera property dialog (focus, exposure, etc.)."""
        if self.cap is not None:
            self.cap.set(cv2.CAP_PROP_SETTINGS, 1)

    def frame_size(self):
        f, _ = self.latest()
        if f is None:
            return int(self.s["camera_width"]), int(self.s["camera_height"])
        return f.shape[1], f.shape[0]

    def stop(self):
        self._running.clear()

    def restart(self):
        """Re-open the device with new settings (handled inside the capture thread)."""
        self._reopen = True
