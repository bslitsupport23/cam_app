"""Offline person / face detection + motion measurement.

Backends (picked automatically):
  * MediaPipe face detection (if `mediapipe` is installed) - accurate, fast, model bundled in the package
  * OpenCV Haar (frontal + profile faces) + HOG full-body detector - ships inside opencv-python,
    zero downloads, always available as fallback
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


class _MediaPipeBackend:
    name = "mediapipe"

    def __init__(self):
        import mediapipe as mp  # noqa: WPS433
        self._fd = mp.solutions.face_detection.FaceDetection(model_selection=1, min_detection_confidence=0.5)

    def detect(self, bgr):
        h, w = bgr.shape[:2]
        res = self._fd.process(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
        out = []
        for d in (res.detections or []):
            bb = d.location_data.relative_bounding_box
            out.append((int(bb.xmin * w), int(bb.ymin * h), int(bb.width * w), int(bb.height * h)))
        return out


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
    if pref in ("auto", "mediapipe"):
        try:
            be = _MediaPipeBackend()
            log.info("Detector: MediaPipe")
            return be
        except Exception as e:  # not installed / new API without legacy solutions
            if pref == "mediapipe":
                log.warning("MediaPipe unavailable (%s) - falling back to OpenCV", e)
    log.info("Detector: OpenCV Haar+HOG")
    return _OpenCVBackend()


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

    def _step(self, frame):
        H, W = frame.shape[:2]
        scale = self.PROC_WIDTH / W
        small = cv2.resize(frame, (self.PROC_WIDTH, int(H * scale)))
        raw = self.backend.detect(small)
        boxes = [(int(x / scale), int(y / scale), int(w / scale), int(h / scale)) for (x, y, w, h) in raw]
        boxes = self._stabilise(boxes)

        # motion: fraction of pixels that changed noticeably
        g = cv2.GaussianBlur(cv2.cvtColor(cv2.resize(small, (160, 90)), cv2.COLOR_BGR2GRAY), (5, 5), 0)
        motion = 0.0
        if self._prev_gray is not None:
            diff = cv2.absdiff(g, self._prev_gray)
            motion = float((diff > 18).mean())
        self._prev_gray = g

        self._counts.append(len(boxes))
        people = int(np.median(self._counts)) if self._counts else 0
        with self._lock:
            self.state = DetectionState(people=people, boxes=boxes, motion=motion,
                                        backend=self.backend.name, ts=time.time())

    def _stabilise(self, boxes):
        """Simple tracker: keep a box alive for a few misses, smooth its position."""
        new_track = []
        used = set()
        for tb, age, miss in self._track:
            best, bi = 0.0, -1
            for i, b in enumerate(boxes):
                if i in used:
                    continue
                v = _iou(tb, b)
                if v > best:
                    best, bi = v, i
            if bi >= 0 and best > 0.2:
                used.add(bi)
                b = boxes[bi]
                sm = tuple(int(0.6 * p + 0.4 * q) for p, q in zip(tb, b))
                new_track.append((sm, age + 1, 0))
            elif miss < 6:
                new_track.append((tb, age, miss + 1))
        for i, b in enumerate(boxes):
            if i not in used:
                new_track.append((b, 1, 0))
        self._track = new_track
        # only report boxes seen at least twice (kills single-frame false positives)
        return [b for (b, age, miss) in self._track if age >= 2]

    def get(self) -> DetectionState:
        with self._lock:
            return self.state

    def stop(self):
        self._running.clear()
