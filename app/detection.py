"""Offline person / face detection + motion measurement.

Backends (picked automatically), all running locally inside OpenCV:
  * YuNet face detector - small (~230 KB) CNN bundled with the app, accurate
  * OpenCV Haar (frontal + profile faces) + HOG full-body detector - ships inside opencv-python
  * motion-only fallback if neither loads
Detection runs at ~5 fps on a downscaled frame so it stays light on CPU.
"""
from __future__ import annotations

import logging
import threading
import time
from collections import deque
from dataclasses import dataclass, field

import cv2
import numpy as np

log = logging.getLogger(__name__)


@dataclass
class DetectionState:
    people: int = 0                    # temporally smoothed head count
    boxes: list = field(default_factory=list)  # [(x, y, w, h)] in full-frame pixels
    motion: float = 0.0                # 0..1 fraction of changed pixels
    backend: str = "-"
    ts: float = 0.0
    activity: list = field(default_factory=list)   # mouth-movement score per box (same order)
    speaker: tuple | None = None                   # box of the person who appears to be talking


class _YuNetBackend:
    name = "yunet"

    def __init__(self):
        path = _find_yunet()
        if path is None:
            raise FileNotFoundError("YuNet model not bundled")
        # Reject anything that doesn't match the shipped SHA-256 pin before
        # OpenCV's ONNX parser touches it.  See app/model_pins.py.
        from . import model_pins
        from .paths import FROZEN
        try:
            model_pins.verify_file(path, required=FROZEN)
        except model_pins.ModelHashError as e:
            raise FileNotFoundError(f"YuNet integrity check failed: {e}") from None
        self._det = cv2.FaceDetectorYN.create(str(path), "", (320, 320), 0.7, 0.3, 5000)
        self._size = None

    def detect(self, bgr):
        h, w = bgr.shape[:2]
        if self._size != (w, h):
            self._det.setInputSize((w, h))
            self._size = (w, h)
        _ok, faces = self._det.detect(bgr)
        if faces is None:
            return []
        return [tuple(int(v) for v in f[:4]) for f in faces]


def _find_yunet():
    from .paths import MODEL_DIRS
    for base in MODEL_DIRS:
        if base.exists():
            hits = sorted(base.glob("face_detection_yunet*.onnx"))
            if hits:
                return hits[-1]
    return None


class _OpenCVBackend:
    name = "opencv"

    def __init__(self):
        base = cv2.data.haarcascades
        self.front = cv2.CascadeClassifier(base + "haarcascade_frontalface_default.xml")
        self.profile = cv2.CascadeClassifier(base + "haarcascade_profileface.xml")
        self.hog = cv2.HOGDescriptor()
        self.hog.setSVMDetector(cv2.HOGDescriptor_getDefaultPeopleDetector())
        self._tick = 0

    def detect(self, bgr):
        gray = cv2.equalizeHist(cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY))
        faces = list(self.front.detectMultiScale(gray, 1.1, 6, minSize=(24, 24)))
        prof = list(self.profile.detectMultiScale(gray, 1.1, 6, minSize=(24, 24)))
        flipped = cv2.flip(gray, 1)
        w = gray.shape[1]
        for (x, y, fw, fh) in self.profile.detectMultiScale(flipped, 1.1, 6, minSize=(24, 24)):
            prof.append((w - x - fw, y, fw, fh))
        boxes = _nms([tuple(map(int, b)) for b in faces + prof])
        # HOG body detection is slower - run every 3rd call, catches people facing away
        self._tick += 1
        if self._tick % 3 == 0:
            bodies, weights = self.hog.detectMultiScale(bgr, winStride=(8, 8), padding=(8, 8), scale=1.05)
            for (b, wt) in zip(bodies, np.ravel(weights) if len(bodies) else []):
                if wt > 0.6:
                    x, y, bw, bh = map(int, b)
                    # approximate head region of the body so framing stays face-centred
                    head = (x + bw // 4, y, bw // 2, bh // 4)
                    if not any(_iou(head, f) > 0.1 or _contains(b, f) for f in boxes):
                        boxes.append(head)
        return boxes


def _iou(a, b):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    ix = max(0, min(ax + aw, bx + bw) - max(ax, bx))
    iy = max(0, min(ay + ah, by + bh) - max(ay, by))
    inter = ix * iy
    union = aw * ah + bw * bh - inter
    return inter / union if union else 0.0


def _contains(outer, inner):
    ox, oy, ow, oh = outer
    ix, iy, iw, ih = inner
    cx, cy = ix + iw / 2, iy + ih / 2
    return ox <= cx <= ox + ow and oy <= cy <= oy + oh


def _nms(boxes, thr=0.3):
    boxes = sorted(boxes, key=lambda b: b[2] * b[3], reverse=True)
    keep = []
    for b in boxes:
        if all(_iou(b, k) < thr for k in keep):
            keep.append(b)
    return keep


def make_backend(pref: str):
    if pref in ("auto", "yunet", "mediapipe"):
        try:
            be = _YuNetBackend()
            log.info("Detector: YuNet")
            return be
        except Exception as e:
            log.info("YuNet unavailable (%s) - using OpenCV Haar/HOG", e)
    try:
        be = _OpenCVBackend()
        log.info("Detector: OpenCV Haar+HOG")
        return be
    except Exception as e:
        log.error("No person detector available (%s) - auto-record will use voice + motion only", e)
        return _NullBackend()


class _NullBackend:
    """Fallback when no detector loads: reports one 'person' whenever the
    picture is moving, so voice-triggered auto-record still works."""
    name = "motion-only"

    def detect(self, bgr):
        return []


class Detector(threading.Thread):
    PROC_WIDTH = 640

    def __init__(self, camera, settings, hz: float = 5.0):
        super().__init__(daemon=True, name="Detector")
        self.cam = camera
        self.s = settings
        self.period = 1.0 / hz
        self.state = DetectionState()
        self._lock = threading.Lock()
        self._running = threading.Event()
        self._counts = deque(maxlen=10)
        self._track = []          # boxes persisted across frames (reduces flicker)
        self._prev_gray = None
        self.backend = None

    def run(self):
        self._running.set()
        self.backend = make_backend(self.s["detector"])
        last_ts = 0.0
        while self._running.is_set():
            t0 = time.time()
            frame, ts = self.cam.latest()
            if frame is None or ts == last_ts:
                time.sleep(0.05)
                continue
            last_ts = ts
            try:
                self._step(frame)
            except Exception:
                log.exception("detection step failed")
            time.sleep(max(0.0, self.period - (time.time() - t0)))

    SPEAK_MIN = 2.0      # mean abs pixel change (0-255) in the mouth area that counts as talking

    def _step(self, frame):
        H, W = frame.shape[:2]
        scale = self.PROC_WIDTH / W
        small = cv2.resize(frame, (self.PROC_WIDTH, int(H * scale)))
        gray = cv2.GaussianBlur(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), (3, 3), 0)
        raw = self.backend.detect(small)
        boxes = [(int(x / scale), int(y / scale), int(w / scale), int(h / scale)) for (x, y, w, h) in raw]
        tracks = self._stabilise(boxes)

        # mouth movement per face: change in the lower third of the face minus
        # change in the upper part (cancels whole-head movement)
        prev_full = getattr(self, "_prev_full", None)
        for t in tracks:
            act = 0.0
            if prev_full is not None and prev_full.shape == gray.shape:
                x, y, w, h = (int(v * scale) for v in t["box"])
                mouth = (slice(max(0, y + int(0.62 * h)), max(0, y + h)),
                         slice(max(0, x + int(0.2 * w)), max(0, x + int(0.8 * w))))
                upper = (slice(max(0, y + int(0.1 * h)), max(0, y + int(0.45 * h))),
                         slice(max(0, x + int(0.2 * w)), max(0, x + int(0.8 * w))))
                dm = cv2.absdiff(gray[mouth], prev_full[mouth])
                du = cv2.absdiff(gray[upper], prev_full[upper])
                if dm.size and du.size:
                    act = max(0.0, float(dm.mean()) - float(du.mean()))
            t["act"] = 0.6 * t.get("act", 0.0) + 0.4 * act
        self._prev_full = gray

        shown = [t for t in tracks if t["age"] >= 2]
        boxes = [t["box"] for t in shown]
        activity = [round(t["act"], 2) for t in shown]
        speaker = None
        if shown:
            best = max(shown, key=lambda t: t["act"])
            others = sorted(t["act"] for t in shown if t is not best)
            if best["act"] >= self.SPEAK_MIN and (not others or best["act"] >= 1.4 * others[-1]):
                speaker = best["box"]

        # motion: fraction of pixels that changed noticeably
        g = cv2.resize(gray, (160, 90))
        motion = 0.0
        if self._prev_gray is not None:
            diff = cv2.absdiff(g, self._prev_gray)
            motion = float((diff > 18).mean())
        self._prev_gray = g

        n = len(boxes)
        if isinstance(self.backend, _NullBackend) and motion > 0.01:
            n = 1  # no detector: treat visible movement as presence
        self._counts.append(n)
        people = int(np.median(self._counts)) if self._counts else 0
        with self._lock:
            self.state = DetectionState(people=people, boxes=boxes, motion=motion,
                                        backend=self.backend.name, ts=time.time(),
                                        activity=activity, speaker=speaker)

    def _stabilise(self, boxes):
        """Simple tracker: keep a face alive for a few misses, smooth its position,
        and carry per-person state (mouth activity) across frames."""
        new_track = []
        used = set()
        for t in self._track:
            best, bi = 0.0, -1
            for i, b in enumerate(boxes):
                if i in used:
                    continue
                v = _iou(t["box"], b)
                if v > best:
                    best, bi = v, i
            if bi >= 0 and best > 0.2:
                used.add(bi)
                sm = tuple(int(0.6 * p + 0.4 * q) for p, q in zip(t["box"], boxes[bi]))
                new_track.append({**t, "box": sm, "age": t["age"] + 1, "miss": 0})
            elif t["miss"] < 6:
                new_track.append({**t, "miss": t["miss"] + 1})
        for i, b in enumerate(boxes):
            if i not in used:
                new_track.append({"box": b, "age": 1, "miss": 0, "act": 0.0})
        self._track = new_track
        # only faces seen at least twice are reported (kills single-frame false positives)
        return [t for t in self._track if t["miss"] == 0 or t["age"] >= 2]

    def get(self) -> DetectionState:
        with self._lock:
            return self.state

    def stop(self):
        self._running.clear()
