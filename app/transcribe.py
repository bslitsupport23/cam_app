"""Offline speech-to-text (faster-whisper) from the encrypted speech track.

* The model is loaded from a local folder only (bundled in the exe, or
  %LOCALAPPDATA%\\MeetingRecorder\\models) with local_files_only=True; the
  offline guard additionally blocks any network attempt.
* Audio is decrypted into RAM in 10-minute windows - never to disk.
* The transcript is stored encrypted; after success the speech track is
  shredded (configurable).
"""
from __future__ import annotations

import logging
import queue
import threading
import time
from pathlib import Path

import numpy as np

from .paths import MODEL_DIRS
from .store import SPEECH, SPEECH_SR, TRANSCRIPT, MeetingStore
from .security import shred

log = logging.getLogger(__name__)
WINDOW_S = 600


def find_model_dir(name: str) -> Path | None:
    for base in MODEL_DIRS:
        for cand in (base / f"faster-whisper-{name}", base / name):
            if (cand / "model.bin").exists():
                return cand
    return None


def available_models() -> list[str]:
    found = []
    for name in ("tiny", "base", "small", "medium", "large-v3"):
        if find_model_dir(name):
            found.append(name)
    return found


class Transcriber(threading.Thread):
    def __init__(self, settings, store: MeetingStore, library, audit):
        super().__init__(daemon=True, name="Transcriber")
        self.s, self.store, self.lib, self.audit = settings, store, library, audit
        self._q: queue.Queue = queue.Queue()
        self._model = None
        self._model_name = None
        self.current: str | None = None
        self.progress = 0.0
        self.unavailable: str | None = None
        self.on_done = None   # callback(mid, transcript_doc)

    def enqueue(self, mid: str):
        self._q.put(mid)

    @property
    def pending(self) -> int:
        return self._q.qsize() + (1 if self.current else 0)

    def run(self):
        while True:
            mid = self._q.get()
            if mid is None:
                return
            self.current, self.progress = mid, 0.0
            try:
                self._process(mid)
            except Exception as e:
                log.exception("transcription of %s failed", mid)
                self.lib.set_status(mid, "ready", note=f"transcription failed: {e}")
            finally:
                self.current = None

    def stop(self):
        self._q.put(None)

    def _load(self):
        name = self.s["whisper_model"]
        if self._model is not None and self._model_name == name:
            return
        path = find_model_dir(name)
        if path is None:
            others = available_models()
            if others:
                name, path = others[0], find_model_dir(others[0])
            else:
                raise FileNotFoundError("no speech model is bundled with this build")
        from faster_whisper import WhisperModel
        device = self.s["whisper_device"]
        if device == "auto":
            device = "cpu"
            try:
                import ctranslate2
                if ctranslate2.get_cuda_device_count() > 0:
                    device = "cuda"
            except Exception:
                pass
        log.info("Loading speech model %s on %s", name, device)
        self._model = WhisperModel(str(path), device=device,
                                   compute_type="int8" if device == "cpu" else "float16",
                                   local_files_only=True)
        self._model_name = name

    def _process(self, mid: str):
        m = self.lib.get(mid)
        if m is None or not self.store.has(mid, SPEECH, m.root):
            return
        if not self.s["transcribe"]:
            return
        try:
            self._load()
        except Exception as e:
            self.unavailable = str(e)
            self.lib.set_status(mid, "ready", note="no transcript: " + str(e))
            return
        self.lib.set_status(mid, "transcribing")
        lang = None if self.s["whisper_language"] == "auto" else self.s["whisper_language"]
        task = "translate" if self.s["transcribe_translate_to_english"] else "transcribe"
        segments, detected = [], None
        t0 = time.time()
        offset = 0.0
        total = max(1.0, m.duration)
        for window in self._windows(mid, m.root):
            audio = window.astype(np.float32) / 32768.0
            try:
                segs, info = self._model.transcribe(audio, language=lang, task=task, beam_size=5,
                                                    vad_filter=True, condition_on_previous_text=False)
                segs = list(segs)
            except Exception as e:  # VAD model missing in some builds
                log.warning("VAD transcription failed (%s) - retrying without VAD", e)
                segs, info = self._model.transcribe(audio, language=lang, task=task, beam_size=5)
                segs = list(segs)
            detected = detected or getattr(info, "language", None)
            for s in segs:
                text = s.text.strip()
                if text:
                    segments.append({"start": round(offset + s.start, 2),
                                     "end": round(offset + s.end, 2), "text": text})
            offset += len(window) / SPEECH_SR
            self.progress = min(1.0, offset / total)
        full = " ".join(s["text"] for s in segments)
        from .summarize import summarize
        doc = {"language": detected, "model": self._model_name, "segments": segments,
               "full_text": full, "created": time.time(), "summary": summarize(segments)}
        self.store.save_json(mid, TRANSCRIPT, doc, m.root)
        self.lib.set_transcript(mid, full, detected)
        if self.on_done:
            try:
                self.on_done(mid, doc)
            except Exception:
                log.exception("transcript callback failed")
        self.audit.append("transcript_created", meeting=mid, segments=len(segments),
                          seconds=round(time.time() - t0, 1))
        if not self.s["keep_speech_track"]:
            shred.shred_file(self.store.dir(mid, m.root) / SPEECH)

    def _windows(self, mid: str, root):
        need = WINDOW_S * SPEECH_SR * 2
        buf = bytearray()
        for block in self.store.iter_file(mid, SPEECH, root):
            buf += block
            while len(buf) >= need:
                yield np.frombuffer(bytes(buf[:need]), dtype="<i2")
                del buf[:need]
        if len(buf) >= 2 * SPEECH_SR // 2:   # at least half a second left
            n = len(buf) // 2 * 2
            yield np.frombuffer(bytes(buf[:n]), dtype="<i2")
