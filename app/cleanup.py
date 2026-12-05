"""Automatic cleanup: compress and delete old meetings per retention policy.

Runs daily in the background. Policy from settings:
  * compress_after_days: re-encode to smaller CRF + resolution
  * delete_after_days: delete the entire meeting folder
  * max_storage_gb: delete oldest (unstarred) when total exceeds limit
  * protect_starred: starred meetings are never auto-deleted
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timedelta

from .library import Library
from .postprocess import compress_old_meeting

log = logging.getLogger(__name__)


class CleanupService:
    def __init__(self, settings, library: Library):
        self.s = settings
        self.lib = library
        self._running = threading.Event()
        self._worker = threading.Thread(target=self._loop, daemon=True, name="Cleanup")

    def start(self):
        self._running.set()
        self._worker.start()

    def stop(self):
        self._running.clear()

    def _loop(self):
        # run once an hour (or once at startup if disabled)
        while self._running.is_set():
            if self.s["cleanup_enabled"]:
                try:
                    self._run_policy()
                except Exception:
                    log.exception("Cleanup failed")
            self._running.wait(3600)

    def _run_policy(self):
        now = time.time()
        compress_age = self.s["compress_after_days"] * 86400
        delete_age = self.s["delete_after_days"] * 86400

        # 1. Compress old meetings
        if compress_age > 0:
            meetings = self.lib.search(limit=5000)
            for m in meetings:
                if now - m.started_at > compress_age:
                    from pathlib import Path
                    final = Path(m.path) / "meeting.mp4"
                    if final.exists() and final.stat().st_size > 50e6:  # only if > 50 MB
                        log.info("Compressing old meeting: %s", m.stamp)
                        compress_old_meeting(Path(m.path), self.s["compress_crf"], self.s["compress_max_height"])

        # 2. Delete expired meetings
        if delete_age > 0:
            meetings = self.lib.search(starred_only=False, limit=5000)
            for m in meetings:
                if self.s["protect_starred"] and m.starred:
                    continue
                if now - m.started_at > delete_age:
                    log.info("Deleting expired meeting: %s", m.stamp)
                    self.lib.delete(m.id)

        # 3. Enforce storage limit
        max_gb = self.s["max_storage_gb"]
        if max_gb > 0:
            total_mb = self.lib.total_size_mb()
            if total_mb > max_gb * 1000:
                log.info("Storage limit exceeded (%.1f / %d GB) - deleting oldest", total_mb / 1000, max_gb)
                oldest = self.lib.oldest_unstarred(limit=50)
                for m in oldest:
                    self.lib.delete(m.id)
                    total_mb = self.lib.total_size_mb()
                    if total_mb <= max_gb * 1000:
                        break
