"""Experimental: estimate how many different voices spoke recently.

Every ~2 s of speech is summarised as (median pitch, long-term spectral
shape). Summaries close to an existing voice are merged into it; distant
ones start a new voice. Voices not heard for 90 s are forgotten.

This is a heuristic (no speaker-recognition model): it separates clearly
different voices (e.g. male/female, deep/high) well, but two similar voices
may be counted as one. The camera head-count is more reliable; this rule is
best used together with it.
"""
from __future__ import annotations

import time

import numpy as np

_SR = 16000
_BANDS = np.geomspace(150, 4000, 13)


def _pitch(x: np.ndarray) -> float | None:
    """Autocorrelation F0 (70-400 Hz) of a ~30 ms frame at 16 kHz."""
    x = x - x.mean()
    if np.sqrt(np.mean(x * x)) < 0.01:
        return None
    ac = np.correlate(x, x, mode="full")[len(x) - 1:]
    lo, hi = int(_SR / 400), int(_SR / 70)
    if hi >= len(ac):
        return None
    seg = ac[lo:hi]
    k = int(np.argmax(seg)) + lo
    if ac[0] <= 0 or ac[k] / ac[0] < 0.35:   # not clearly voiced
        return None
    return _SR / k


def _envelope(x: np.ndarray) -> np.ndarray:
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x)))) ** 2
    freqs = np.fft.rfftfreq(len(x), 1 / _SR)
    e = [spec[(freqs >= a) & (freqs < b)].sum() + 1e-9 for a, b in zip(_BANDS[:-1], _BANDS[1:])]
    v = np.log(np.asarray(e))
    return v - v.mean()


class VoiceCounter:
    WINDOW = 2.0        # seconds of speech per summary
    FORGET = 90.0       # seconds
    NEW_VOICE = 1.0     # distance threshold

    def __init__(self):
        self._pitches: list[float] = []
        self._envs: list[np.ndarray] = []
        self._speech_s = 0.0
        self.voices: list[dict] = []   # {"f0", "env", "n", "last"}

    def feed(self, mono16k: np.ndarray, is_speech: bool):
        """mono float32 audio at 16 kHz (any block length), plus the VAD decision."""
        if not is_speech or mono16k.size < 256:
            return
        x = mono16k.astype(np.float32)
        p = _pitch(x[:480] if x.size > 480 else x)
        if p:
            self._pitches.append(p)
        self._envs.append(_envelope(x))
        self._speech_s += x.size / _SR
        if self._speech_s >= self.WINDOW:
            self._commit()

    def _commit(self):
        if len(self._pitches) >= 5:
            f0 = float(np.median(self._pitches))
            env = np.mean(self._envs, axis=0)
            self._assign(f0, env)
        self._pitches, self._envs, self._speech_s = [], [], 0.0

    def _assign(self, f0: float, env: np.ndarray):
        now = time.time()
        best, dist = None, 1e9
        for v in self.voices:
            d = abs(np.log2(f0 / v["f0"])) / 0.25 + np.linalg.norm(env - v["env"]) / (2.0 * np.sqrt(len(env)))
            if d < dist:
                best, dist = v, d
        if best is not None and dist < self.NEW_VOICE:
            w = 1.0 / (best["n"] + 1)
            best["f0"] = best["f0"] * (1 - w) + f0 * w
            best["env"] = best["env"] * (1 - w) + env * w
            best["n"] += 1
            best["last"] = now
        else:
            self.voices.append({"f0": f0, "env": env, "n": 1, "last": now})

    @property
    def count(self) -> int:
        now = time.time()
        self.voices = [v for v in self.voices if now - v["last"] < self.FORGET]
        # a voice must have been heard at least twice to count (filters one-off noises)
        return sum(1 for v in self.voices if v["n"] >= 2)
