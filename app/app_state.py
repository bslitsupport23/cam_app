"""Application state: glue that holds all services together."""
from __future__ import annotations

import logging

from .audio import AudioEngine
from .camera import Camera
from .cleanup import CleanupService
from .config import Settings, ensure_dirs
from .detection import Detector
from .library import Library
from .postprocess import PostProcessor
from .session_manager import SessionManager
from .transcribe import Transcriber

log = logging.getLogger(__name__)


class AppState:
    def __init__(self):
        ensure_dirs()
        self.s = Settings()
        self.lib = Library()

        self.cam = Camera(self.s)
        self.aud = AudioEngine(self.s)
        self.det = Detector(self.cam, self.s)

        self.pp = PostProcessor(self.s)
        self.trans = Transcriber(self.s)
        self.cleanup = CleanupService(self.s, self.lib)

        self.sm = SessionManager(self.cam, self.det, self.aud, self.s, on_session_done=self._on_session_done)

    def start(self):
        log.info("Starting services")
        self.cam.start()
        self.aud.start()
        self.det.start()
        self.cleanup.start()

    def _on_session_done(self, meta: dict):
        """Called when a recording finishes."""
        log.info("Session completed: %s", meta["dir"])
        self.pp.enqueue(meta)
        self.trans.enqueue(meta)
        # index immediately so it shows in the library
        self.lib.index_session(meta)

    def shutdown(self):
        log.info("Shutting down")
        if self.sm.is_recording():
            self.sm.manual_stop()
        self.cam.stop()
        self.aud.stop()
        self.det.stop()
        self.cleanup.stop()
