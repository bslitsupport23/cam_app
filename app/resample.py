"""Streaming resampler (anti-alias FIR + linear interpolation).

Used to keep a 16 kHz mono copy of the meeting audio for speech-to-text.
Quality is more than enough for speech recognition; state carries across
blocks so there are no clicks at block boundaries.
"""
from __future__ import annotations

import numpy as np


class StreamResampler:
    def __init__(self, src_sr: int, dst_sr: int, taps: int = 63):
        self.src, self.dst = int(src_sr), int(dst_sr)
        self.step = self.src / self.dst
        self.passthrough = self.src == self.dst
        if not self.passthrough:
            fc = 0.45 * min(self.src, self.dst) / self.src   # cycles/sample at src rate
            n = np.arange(taps) - (taps - 1) / 2
            h = 2 * fc * np.sinc(2 * fc * n) * np.hamming(taps)
            self.h = (h / h.sum()).astype(np.float32)
            self.hist = np.zeros(taps - 1, dtype=np.float32)
        self.prev = np.float32(0.0)
        self.pos = 1.0   # position of the next output sample in the [prev, filtered...] buffer

    def process(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float32).ravel()
        if self.passthrough or x.size == 0:
            return x.copy()
        buf = np.concatenate([self.hist, x])
        filt = np.convolve(buf, self.h, mode="valid").astype(np.float32)  # len == len(x)
        self.hist = buf[-(len(self.h) - 1):]
        fbuf = np.concatenate([[self.prev], filt])
        last = len(fbuf) - 1
        if self.pos > last:
            self.pos -= len(filt)
            self.prev = fbuf[-1]
            return np.zeros(0, dtype=np.float32)
        count = int(np.floor((last - self.pos) / self.step)) + 1
        p = self.pos + np.arange(count) * self.step
        y = np.interp(p, np.arange(len(fbuf)), fbuf).astype(np.float32)
        self.pos = p[-1] + self.step - len(filt)
        self.prev = fbuf[-1]
        return y
