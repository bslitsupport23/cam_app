"""Auto framing: a smooth digital pan/zoom that keeps everyone in the room in shot.

Like the "auto framing" on conference cameras: computes a crop that contains all
detected heads (+ shoulders), keeps the output aspect ratio, limits zoom so quality
stays good, uses a dead-zone so tiny movements don't make the view wobble, and
eases the camera movement with exponential smoothing.
"""
from __future__ import annotations

import time

from .detection import _iou

import cv2
import numpy as np


class AutoFramer:
    def __init__(self, settings):
        self.s = settings
        self._cur = None        # current crop (cx, cy, w) as floats
        self._target = None
        self._last_seen = 0.0
        self._spk_box = None    # speaker currently framed
        self._spk_since = 0.0
        self._spk_last = 0.0
        self.mode_now = "group"

    SPEAKER_HOLD = 2.5   # s - minimum time on one speaker (no ping-pong)
    SPEAKER_IDLE = 3.0   # s of silence before returning to the group view

    def reset(self):
        self._cur = None
        self._target = None
        self._spk_box = None

    def _pick_boxes(self, boxes, speaker, voice: bool):
        """Return the boxes to frame: the active speaker, or everyone."""
        now = time.time()
        if self.s.get("framing_mode", "group") != "speaker" or not boxes:
            self.mode_now = "group"
            return boxes
        if speaker is not None and voice:
            if self._spk_box is None or now - self._spk_since >= self.SPEAKER_HOLD:
                if self._spk_box is None or _iou(speaker, self._spk_box) < 0.3:
                    self._spk_since = now
                self._spk_box = speaker
            self._spk_last = now
        if self._spk_box is not None and now - self._spk_last <= self.SPEAKER_IDLE:
            # follow the tracked face nearest to the held speaker
            near = max(boxes, key=lambda b: _iou(b, self._spk_box))
            if _iou(near, self._spk_box) > 0.1:
                self._spk_box = near
                self.mode_now = "speaker"
                return [near]
        self._spk_box = None
        self.mode_now = "group"
        return boxes

    def compute_target(self, W, H, boxes):
        aspect = W / H
        max_zoom = max(1.0, float(self.s["framing_max_zoom"]))
        min_w = W / max_zoom
        if not boxes:
            # nobody seen for 5 s -> slowly zoom out to the full room
            if time.time() - self._last_seen > 5.0:
                return (W / 2, H / 2, float(W))
            return self._target
        self._last_seen = time.time()
        x0 = min(b[0] for b in boxes)
        y0 = min(b[1] for b in boxes)
        x1 = max(b[0] + b[2] for b in boxes)
        y1 = max(b[1] + b[3] for b in boxes)
        fh = float(np.median([b[3] for b in boxes]))
        fw = float(np.median([b[2] for b in boxes]))
        # headroom above, shoulders/chest below, breathing room left/right
        if len(boxes) == 1 and self.mode_now == "speaker":   # head-and-shoulders close-up
            x0 -= 0.9 * fw
            x1 += 0.9 * fw
            y0 -= 0.6 * fh
            y1 += 1.6 * fh
        else:
            x0 -= 1.2 * fw
            x1 += 1.2 * fw
            y0 -= 0.7 * fh
            y1 += 2.2 * fh
        bw, bh = x1 - x0, y1 - y0
        cw = max(bw, bh * aspect, min_w)
        cw = min(cw, float(W))
        # Guarantee the face occupies at least 25 % of the frame height so a
        # small/distant face still gets a meaningful zoom instead of no zoom.
        face_coverage = fh / (cw / aspect)
        if face_coverage < 0.25 and cw > min_w:
            cw = max(fh / 0.25 * aspect, min_w)
            cw = min(cw, float(W))
        cx = (x0 + x1) / 2
        # bias the vertical centre so faces sit on the upper third line
        cy = y0 + (bh * 0.45)
        return (cx, cy, cw)

    def apply(self, frame, boxes, speaker=None, voice: bool = False):
        H, W = frame.shape[:2]
        boxes = self._pick_boxes(boxes, speaker, voice)
        tgt = self.compute_target(W, H, boxes)
        if tgt is None:
            tgt = (W / 2, H / 2, float(W))
        if self._target is None:
            self._target = tgt
        else:
            # dead-zone: only move if the target shifted meaningfully
            tcx, tcy, tw = self._target
            if (abs(tgt[0] - tcx) > 0.06 * tw or abs(tgt[1] - tcy) > 0.06 * tw
                    or abs(tgt[2] - tw) > 0.10 * tw):
                self._target = tgt
        if self._cur is None:
            self._cur = list(self._target)
        a = float(self.s["framing_smoothness"])
        for i in range(3):
            self._cur[i] += (self._target[i] - self._cur[i]) * a
        return self.crop(frame, *self._cur)

    @staticmethod
    def crop(frame, cx, cy, cw):
        H, W = frame.shape[:2]
        aspect = W / H
        cw = float(min(max(cw, 16), W))
        ch = cw / aspect
        x = int(round(min(max(cx - cw / 2, 0), W - cw)))
        y = int(round(min(max(cy - ch / 2, 0), H - ch)))
        cwi, chi = int(round(cw)), int(round(ch))
        if cwi >= W - 1:
            return frame
        roi = frame[y:y + chi, x:x + cwi]
        return cv2.resize(roi, (W, H), interpolation=cv2.INTER_CUBIC)

    @property
    def zoom(self):
        return None if self._cur is None else self._cur[2]
