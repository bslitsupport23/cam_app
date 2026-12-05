"""Offline speech-to-text using faster-whisper (CPU or CUDA).

Models are downloaded once to `models/` by download_models.py and stay local.
Supports Hindi, English, and auto-detection.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path

log = logging.getLogger(__name__)

try:
    from faster_whisper import WhisperModel
except Exception:
    WhisperModel = None


class Transcriber:
    def __init__(self, settings):
        self.s = settings
        self.model = None
        self.queue = []
        self.busy = False
        self.current = None
        self._lock = threading.Lock()
        self._worker = threading.Thread(target=self._loop, daemon=True, name="Transcriber")
        self._worker.start()

    def enqueue(self, session_meta: dict):
        """Add a completed meeting to the transcription queue."""
        with self._lock:
            self.queue.append(session_meta)

    def _loop(self):
        while True:
            with self._lock:
                if not self.queue:
                    self.busy = False
                    self.current = None
                else:
                    self.busy = True
                    self.current = self.queue.pop(0)
            if self.current:
                try:
                    self._transcribe(self.current)
                except Exception:
                    log.exception("Transcription failed for %s", self.current.get("dir"))
                self.current = None
            else:
                threading.Event().wait(2)

    def _transcribe(self, meta: dict):
        if not self.s["transcribe"]:
            return
        if WhisperModel is None:
            log.warning("faster-whisper not installed - skipping transcription")
            return
        final = Path(meta.get("final") or "")
        if not final.exists():
            log.warning("Meeting file missing: %s", final)
            return

        log.info("Transcribing: %s", meta["dir"])
        t0 = time.time()

        if self.model is None:
            self._load_model()

        lang = None if self.s["whisper_language"] == "auto" else self.s["whisper_language"]
        task = "translate" if self.s["transcribe_translate_to_english"] else "transcribe"

        segments, info = self.model.transcribe(
            str(final), language=lang, task=task, beam_size=5, vad_filter=True,
            vad_parameters={"threshold": 0.5, "min_speech_duration_ms": 250})

        transcript = []
        full_text = []
        for seg in segments:
            transcript.append({
                "start": round(seg.start, 2),
                "end": round(seg.end, 2),
                "text": seg.text.strip(),
            })
            full_text.append(seg.text.strip())

        out_path = Path(meta["dir"]) / "transcript.json"
        out_path.write_text(json.dumps({
            "language": info.language,
            "language_probability": round(info.language_probability, 3),
            "duration": round(info.duration, 2),
            "segments": transcript,
            "full_text": " ".join(full_text),
        }, ensure_ascii=False, indent=2), encoding="utf-8")

        elapsed = time.time() - t0
        log.info("Transcription complete (%.0fs, lang=%s): %s", elapsed, info.language, out_path)

        # update session meta
        meta_path = Path(meta["dir"]) / "session.json"
        if meta_path.exists():
            m = json.loads(meta_path.read_text(encoding="utf-8"))
            m["transcript"] = str(out_path)
            m["language"] = info.language
            meta_path.write_text(json.dumps(m, indent=2), encoding="utf-8")

    def _load_model(self):
        from .config import MODELS_DIR
        model_name = self.s["whisper_model"]
        device = self.s["whisper_device"]
        if device == "auto":
            try:
                import torch
                device = "cuda" if torch.cuda.is_available() else "cpu"
            except Exception:
                device = "cpu"

        # SECURITY: Check if model exists locally BEFORE loading
        # This prevents automatic internet download by faster-whisper
        model_path = MODELS_DIR / model_name
        if not model_path.exists():
            # Also check ctranslate2 format paths
            ct2_paths = [
                MODELS_DIR / f"faster-whisper-{model_name}",
                MODELS_DIR / f"{model_name}",
            ]
            found = any(p.exists() and (p / "model.bin").exists() for p in ct2_paths)
            if not found:
                raise FileNotFoundError(
                    f"Whisper model '{model_name}' not found in {MODELS_DIR}. "
                    f"Run download_models.bat first (requires internet once). "
                    f"Transcription will be disabled until model is downloaded."
                )

        log.info("Loading Whisper model: %s on %s (from local cache)", model_name, device)
        # local_files_only=True ensures NO internet connection is made
        self.model = WhisperModel(
            model_name,
            device=device,
            compute_type="int8" if device == "cpu" else "float16",
            download_root=str(MODELS_DIR),
            local_files_only=True  # CRITICAL: Prevents any network access
        )
