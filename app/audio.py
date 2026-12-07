"""Microphone capture + voice activity detection (offline).

* Captures with `sounddevice` (WASAPI/MME default input or chosen device)
* Voice activity via WebRTC VAD (if installed) with an adaptive energy VAD fallback
* Keeps a pre-roll ring buffer so the first words of a meeting are never lost
* Recording sink: a queue consumed by the recorder's writer thread (callback never touches disk)
"""
from __future__ import annotations

import logging
import queue
import threading
import time
from collections import deque

import numpy as np

log = logging.getLogger(__name__)

try:
    import sounddevice as sd
except Exception:  # pragma: no cover - allows tests without audio hardware
    sd = None

try:
    import webrtcvad
except Exception:
    webrtcvad = None


def list_input_devices():
    if sd is None:
        return []
    out = []
    for i, d in enumerate(sd.query_devices()):
        if d.get("max_input_channels", 0) > 0:
            out.append((i, d["name"]))
    return out


class EnergyVAD:
    """Fallback VAD: speech = energy well above a slowly adapting noise floor,
    restricted to the speech band (approx via first-difference high-pass)."""

    def __init__(self):
        self.floor = 1e-4

    def is_speech(self, x: np.ndarray) -> bool:
        hp = np.diff(x)
        e = float(np.mean(hp * hp)) + 1e-12
        if e < self.floor * 2:
            self.floor = 0.95 * self.floor + 0.05 * e
        else:
            self.floor = 0.999 * self.floor + 0.001 * e
        return e > self.floor * 6


class AudioEngine:
    BLOCK_MS = 30  # webrtcvad supports 10/20/30 ms frames

    def __init__(self, settings):
        self.s = settings
        self.sr = int(settings["sample_rate"])
        self.channels = int(settings["channels"])
        self.block = int(self.sr * self.BLOCK_MS / 1000)
        self.stream = None
        self.error = None
        self.level = 0.0                 # 0..1 RMS meter for UI
        self._speech_hist = deque(maxlen=int(3000 / self.BLOCK_MS))  # last 3 s
        self._preroll = deque()
        self._preroll_samples = 0
        self._sink: queue.Queue | None = None
        self._sink_lock = threading.Lock()
        self._analysis_q: queue.Queue = queue.Queue(maxsize=200)
        self._running = threading.Event()
        self._vad = None
        self._energy_vad = EnergyVAD()
        from .voices import VoiceCounter
        self.voice_counter = VoiceCounter()
        self._vc_resampler = None
        self.first_sample_time = None

    # ---------- lifecycle ----------
    def start(self):
        if sd is None:
            self.error = "sounddevice not installed"
            log.error(self.error)
            return False
        if webrtcvad is not None:
            self._vad = webrtcvad.Vad(int(self.s["vad_aggressiveness"]))
        try:
            self.stream = sd.InputStream(
                samplerate=self.sr, channels=self.channels, dtype="int16",
                blocksize=self.block, device=self.s["mic_device"], callback=self._callback)
            self.stream.start()
        except Exception as e:
            self.error = f"Microphone error: {e}"
            log.error(self.error)
            return False
        self._running.set()
        threading.Thread(target=self._analysis_loop, daemon=True, name="AudioVAD").start()
        log.info("Audio started @ %d Hz, VAD=%s", self.sr, "webrtc" if self._vad else "energy")
        self.error = None
        return True

    def stop(self):
        self._running.clear()
        if self.stream is not None:
            try:
                self.stream.stop()
                self.stream.close()
            except Exception:
                pass
            self.stream = None

    def restart(self):
        self.stop()
        self.sr = int(self.s["sample_rate"])
        self.channels = int(self.s["channels"])
        self.block = int(self.sr * self.BLOCK_MS / 1000)
        self._preroll.clear()
        self._preroll_samples = 0
        return self.start()

    # ---------- realtime path ----------
    def _callback(self, indata, frames, t, status):  # runs on PortAudio thread
        block = indata.copy()
        now = time.time()
        # pre-roll ring buffer
        self._preroll.append((now, block))
        self._preroll_samples += len(block)
        max_pre = int(self.sr * float(self.s["preroll_seconds"]))
        while self._preroll_samples > max_pre and self._preroll:
            _, old = self._preroll.popleft()
            self._preroll_samples -= len(old)
        with self._sink_lock:
            if self._sink is not None:
                try:
                    # (capture time of the END of the block, samples)
                    self._sink.put_nowait((now, block))
                except queue.Full:
                    log.warning("audio sink full - dropping block")
        try:
            self._analysis_q.put_nowait(block)
        except queue.Full:
            pass

    def _analysis_loop(self):
        while self._running.is_set():
            try:
                block = self._analysis_q.get(timeout=0.5)
            except queue.Empty:
                continue
            mono = block.mean(axis=1) if block.ndim == 2 else block
            x = mono.astype(np.float32) / 32768.0
            rms = float(np.sqrt(np.mean(x * x)) + 1e-9)
            self.level = 0.7 * self.level + 0.3 * min(1.0, rms * 8)
            speech = self._is_speech(mono)
            self._speech_hist.append(speech)
            try:
                if self._vc_resampler is None or self._vc_resampler.src != self.sr:
                    from .resample import StreamResampler
                    self._vc_resampler = StreamResampler(self.sr, 16000)
                self.voice_counter.feed(self._vc_resampler.process(x), speech)
            except Exception:
                pass

    def _is_speech(self, mono: np.ndarray) -> bool:
        if self._vad is not None:
            # webrtcvad needs 8/16/32/48 kHz mono int16
            if self.sr in (8000, 16000, 32000, 48000):
                try:
                    return self._vad.is_speech(mono.astype(np.int16).tobytes(), self.sr)
                except Exception:
                    pass
        return self._energy_vad.is_speech(mono.astype(np.float32) / 32768.0)

    # ---------- public ----------
    @property
    def voices(self) -> int:
        """Experimental estimate of distinct voices heard in the last ~90 s."""
        return self.voice_counter.count

    @property
    def voice_ratio(self) -> float:
        """Fraction of the last 3 s that contained speech."""
        h = self._speech_hist
        return (sum(h) / len(h)) if h else 0.0

    def attach_sink(self, q: queue.Queue, include_preroll: bool = True) -> float:
        """Start forwarding (timestamp, block) tuples to `q`, beginning with the
        pre-roll buffer. Returns the timestamp of the first forwarded sample."""
        with self._sink_lock:
            start_ts = time.time()
            if include_preroll and self._preroll:
                first_ts, first_b = self._preroll[0]
                start_ts = first_ts - len(first_b) / self.sr
                for ts, b in list(self._preroll):
                    q.put((ts, b))
            self._sink = q
        return start_ts

    def detach_sink(self):
        with self._sink_lock:
            self._sink = None
