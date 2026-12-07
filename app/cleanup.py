"""Retention policy (runs hourly): compress old meetings, securely delete
expired ones, and keep the vault under the storage limit. Starred meetings
are never deleted automatically (when protect_starred is on).
"""
from __future__ import annotations

import logging
import threading
import time

log = logging.getLogger(__name__)


class CleanupService(threading.Thread):
    def __init__(self, settings, library, store, audit):
        super().__init__(daemon=True, name="Cleanup")
        self.s, self.lib, self.store, self.audit = settings, library, store, audit
        self._stop = threading.Event()

    def run(self):
        if self._stop.wait(120):      # let the app settle first
            return
        while not self._stop.is_set():
            if self.s["cleanup_enabled"]:
                try:
                    self.run_policy()
                except Exception:
                    log.exception("cleanup failed")
            if self._stop.wait(3600):
                return

    def stop(self):
        self._stop.set()

    def _delete(self, m, reason: str):
        self.store.shred(m.id, m.root)
        self.lib.remove(m.id)
        self.audit.append("meeting_deleted", meeting=m.id, reason=reason, secure=True)

    def run_policy(self):
        now = time.time()
        protect = bool(self.s["protect_starred"])
        compress_days = int(self.s["compress_after_days"])
        delete_days = int(self.s["delete_after_days"])

        if compress_days > 0:
            for m in self.lib.all():
                if self._stop.is_set():
                    return
                if m.status == "compressed" or now - m.started_at < compress_days * 86400:
                    continue
                if m.video_size < 50e6:
                    continue
                try:
                    before = m.video_size
                    sha, size = self.store.compress(m.id, int(self.s["compress_crf"]),
                                                    int(self.s["compress_max_height"]), m.root)
                    self.lib.set_video_info(m.id, sha, size)
                    self.lib.set_status(m.id, "compressed")
                    self.audit.append("meeting_compressed", meeting=m.id, before=before, after=size)
                except Exception as e:
                    log.warning("compressing %s failed: %s", m.id, e)

        if delete_days > 0:
            for m in self.lib.all():
                if protect and m.starred:
                    continue
                if now - m.started_at > delete_days * 86400:
                    self._delete(m, "retention")

        max_bytes = float(self.s["max_storage_gb"]) * 1e9
        if max_bytes > 0:
            total = self.lib.total_size()
            for m in self.lib.oldest_unstarred(limit=1000) if protect else \
                    sorted(self.lib.all(), key=lambda x: x.started_at):
                if total <= max_bytes:
                    break
                total -= m.video_size
                self._delete(m, "storage_limit")
