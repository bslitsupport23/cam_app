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

    def enqueue(self, mid: str, language: str | None = None):
        """language: None = use the setting; 'auto' | 'hi' | 'en' to override (re-transcribe)."""
        self._q.put((mid, language))

    @property
    def pending(self) -> int:
        return self._q.qsize() + (1 if self.current else 0)

    def run(self):
        while True:
            item = self._q.get()
            if item is None:
                return
            mid, language = item
            self.current, self.progress = mid, 0.0
            try:
                self._process(mid, language)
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

    # Whisper sometimes "detects" Czech/Russian/etc. for Hindi speech on short or
    # noisy audio. Meetings here are Hindi or English, so detection is limited
    # to those two (Urdu / other Indic guesses count as Hindi).
    _HINDI_LIKE = {"hi", "ur", "pa", "mr", "ne", "bn", "gu"}

    def _pick_language(self, audio: np.ndarray) -> str:
        probs = {}
        try:
            if hasattr(self._model, "detect_language"):
                _lang, _p, allp = self._model.detect_language(audio[:30 * SPEECH_SR])
            else:
                _segs, info = self._model.transcribe(audio[:30 * SPEECH_SR], language=None)
                allp = info.all_language_probs
            probs = dict(allp or [])
        except Exception as e:
            log.warning("language detection failed (%s) - assuming Hindi", e)
        hi = sum(p for code, p in probs.items() if code in self._HINDI_LIKE)
        en = probs.get("en", 0.0)
        return "en" if en > hi else "hi"

    @staticmethod
    def _good(seg) -> bool:
        """Drop hallucinated / garbage segments."""
        if getattr(seg, "no_speech_prob", 0) > 0.6 and getattr(seg, "avg_logprob", 0) < -0.8:
            return False
        if getattr(seg, "avg_logprob", 0) < -1.2:
            return False
        if getattr(seg, "compression_ratio", 1) > 2.6:     # repetitive loops
            return False
        return bool(seg.text.strip())

    def _process(self, mid: str, override: str | None = None):
        m = self.lib.get(mid)
        if m is None:
            return
        from_speech = self.store.has(mid, SPEECH, m.root)
        if not from_speech and override is None:
            return          # normal path needs the speech track; re-transcribe decodes the video
        if not self.s["transcribe"] and override is None:
            return
        try:
            self._load()
        except Exception as e:
            self.unavailable = str(e)
            self.lib.set_status(mid, "ready", note="no transcript: " + str(e))
            return
        self.lib.set_status(mid, "transcribing")
        setting = override or self.s["whisper_language"]
        task = "translate" if self.s["transcribe_translate_to_english"] else "transcribe"
        segments, langs = [], []
        t0 = time.time()
        offset = 0.0
        total = max(1.0, m.duration)
        source = self._windows(mid, m.root) if from_speech else self._windows_from_video(mid, m.root)
        for window in source:
            audio = window.astype(np.float32) / 32768.0
            lang = setting if setting in ("hi", "en") else self._pick_language(audio)
            langs.append(lang)
            kw = dict(language=lang, task=task, beam_size=5, condition_on_previous_text=False,
                      temperature=[0.0, 0.2, 0.4])
            try:
                segs, _info = self._model.transcribe(audio, vad_filter=True, **kw)
                segs = list(segs)
            except Exception as e:  # VAD model missing in some builds
                log.warning("VAD transcription failed (%s) - retrying without VAD", e)
                segs, _info = self._model.transcribe(audio, **kw)
                segs = list(segs)
            for sg in segs:
                if self._good(sg):
                    segments.append({"start": round(offset + sg.start, 2),
                                     "end": round(offset + sg.end, 2), "text": sg.text.strip(),
                                     "lang": lang})
            offset += len(window) / SPEECH_SR
            self.progress = min(1.0, offset / total)
        detected = max(set(langs), key=langs.count) if langs else None
        full = " ".join(sg["text"] for sg in segments)
        from .summarize import summarize
        summary = summarize(segments, duration_s=float(m.duration or 0.0))
        doc = {"language": detected, "model": self._model_name, "segments": segments,
               "full_text": full, "created": time.time(), "summary": summary}
        self.store.save_json(mid, TRANSCRIPT, doc, m.root)
        self.lib.set_transcript(mid, full, detected)
        # auto-title untitled meetings using the suggestion (user can still rename).
        # Atomic read-modify-write via set_title_if_empty so a title typed by
        # the user between the transcript finishing and this call is never
        # silently overwritten.
        if self.s.get("auto_title", True):
            try:
                suggested = (summary.get("suggested_title") or "").strip()
                if suggested:
                    self.lib.set_title_if_empty(mid, suggested)
            except Exception:
                log.exception("auto-title update failed")
        if self.on_done:
            try:
                self.on_done(mid, doc)
            except Exception:
                log.exception("transcript callback failed")
        self.audit.append("transcript_created", meeting=mid, segments=len(segments),
                          language=detected, seconds=round(time.time() - t0, 1),
                          redo=override is not None)
        if from_speech and not self.s["keep_speech_track"]:
            shred.shred_file(self.store.dir(mid, m.root) / SPEECH)

    def _windows_from_video(self, mid: str, root):
        yield from self._chunk(self.store.iter_audio16k(mid, root))

    def _windows(self, mid: str, root):
        yield from self._chunk(self.store.iter_file(mid, SPEECH, root))

    @staticmethod
    def _chunk(blocks):
        need = WINDOW_S * SPEECH_SR * 2
        buf = bytearray()
        for block in blocks:
            buf += block
            while len(buf) >= need:
                yield np.frombuffer(bytes(buf[:need]), dtype="<i2")
                del buf[:need]
        if len(buf) >= SPEECH_SR:   # at least half a second left
            n = len(buf) // 2 * 2
            yield np.frombuffer(bytes(buf[:n]), dtype="<i2")
