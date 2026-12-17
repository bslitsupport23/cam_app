"""Wires all services together once the vault is open."""
from __future__ import annotations

import logging
import threading
from pathlib import Path

from . import ffmpeg_util
from .audio import AudioEngine
from .camera import Camera
from .cleanup import CleanupService
from .config import Settings
from .detection import Detector
from .library import Library
from .paths import LIBRARY_FILE, SETTINGS_FILE, TMP_DIR
from .security import acl, guard, shred
from .security.manifest import Manifest
from .session_manager import SessionManager
from .store import META, SPEECH, TRANSCRIPT, VIDEO, MeetingStore
from .transcribe import Transcriber

log = logging.getLogger(__name__)


class AppState:
    def __init__(self, vault, audit, ff: ffmpeg_util.TrustedFFmpeg):
        self.vault, self.audit, self.ff = vault, audit, ff
        # Bridge vault.open()'s staged events into the audit log — AuditLog
        # does not exist at open() time, so the vault parks them.
        staged_tpm = getattr(vault, "_tpm_migration_failure", None)
        if staged_tpm:
            audit.append("tpm_migration_failed", reason=staged_tpm)
            vault._tpm_migration_failure = None
        # TPM seal tamper detection: the seal MAC is bound to the master
        # via HKDF.  If the MAC fails to verify, the seal file was swapped
        # between enable_tpm and now — audit it.
        try:
            seal_verdict = vault.verify_seal_mac()
        except Exception:
            seal_verdict = None
        if seal_verdict is False:
            audit.append("tpm_seal_mac_mismatch",
                          detail="TPM seal MAC does not verify under this master")
            try:
                warnings = list(vault.get("warnings", []) or [])
                warn = ("TPM seal file was modified since it was enrolled — "
                        "possible attacker-swapped seal. Verify the vault and "
                        "re-enable TPM sealing from Security tab.")
                if warn not in warnings:
                    warnings.append(warn)
                    vault.set("warnings", warnings)
            except Exception:
                pass
        self.s = Settings(SETTINGS_FILE, mac_fn=vault.settings_mac,
                          get_gen_anchor=lambda: vault.get("settings_gen"),
                          set_gen_anchor=lambda g: vault.set("settings_gen", g))
        if self.s.tampered:
            # rolled_back is a distinct subcase of tampered — record which
            # one so operators reviewing the audit log can tell a MAC forge
            # attempt (settings_tampered) from a freshness-check miss
            # (settings_rolled_back) apart.
            audit.append(
                "settings_tampered",
                action="defaults_restored",
                mode="rolled_back" if self.s.rolled_back else "mac_mismatch")
            # Save immediately so the new generation covers the file; any
            # later replay of the old copy is detected by the gen anchor.
            self.s.save()
        if self.s.rejected_dir:
            audit.append("recordings_dir_rejected", reason="not a local fixed drive")
            self.s.save()
        if not SETTINGS_FILE.exists():
            self.s.save()

        root = self.s.recordings_dir
        # Only lock down folders that belong to the vault - never a pre-existing
        # user folder that happens to be chosen as the recordings location.
        ours = (root / ".mrvault").exists() or not any(root.iterdir())
        self.store = MeetingStore(root, vault.kek, ff, TMP_DIR, vault.fingerprint,
                                   mac_fn=vault.marker_mac)
        # The store's __init__ compares the on-disk marker to what it is about
        # to write.  Emit the audit event BEFORE anything else overwrites the
        # evidence (the marker is already rewritten by now, but we captured
        # the mismatch in-memory).
        if self.store.marker_tamper:
            audit.append("vault_marker_tampered",
                         detail=self.store.marker_tamper[:200])
        if ours:
            acl.restrict_to_user(root)
        self.lib = Library(LIBRARY_FILE, vault.kek,
                           get_gen_anchor=lambda: vault.get("library_gen"),
                           set_gen_anchor=lambda g: vault.set("library_gen", g))
        if self.lib.load_error:
            audit.append("library_integrity_problem",
                         detail=self.lib.load_error[:200],
                         rolled_back=self.lib.rolled_back)

        # Tamper-evident hash-chained ledger of finished meetings.
        self.manifest = Manifest(
            path=root / "manifest.mrv",
            kek=vault.kek,
            mac_key=vault.manifest_key,
            get_anchor=lambda: vault.get("manifest_anchor"),
            set_anchor=lambda a: vault.set("manifest_anchor", a),
        )
        if self.manifest.startup_warning:
            r = self.manifest.startup_report
            audit.append("manifest_tamper_detected",
                         detail=self.manifest.startup_warning[:200],
                         found_entries=r.entries if r else 0,
                         broken_at=r.broken_at if r else None)

        self.cam = Camera(self.s)
        self.aud = AudioEngine(self.s)
        self.det = Detector(self.cam, self.s)
        self.trans = Transcriber(self.s, self.store, self.lib, audit)
        self.cleanup = CleanupService(self.s, self.lib, self.store, audit)
        self.sm = SessionManager(self.cam, self.det, self.aud, self.s, self.store, ff, audit,
                                 on_session_done=self._on_session_done,
                                 on_started=lambda mid, trig: self.event("started", mid, trigger=trig))
        self.trans.on_done = lambda mid, doc: self.event(
            "transcript", mid, words=(doc.get("summary") or {}).get("words", 0),
            point=((doc.get("summary") or {}).get("points") or [{}])[0].get("text", ""))
        self.events: list[dict] = []
        self.notices: list[str] = []
        self._notice_lock = threading.Lock()
        guard.set_block_callback(self._on_guard_block)
        self._blocked_logged = 0

    # ------------------------------------------------------------ lifecycle
    def start(self):
        shred.wipe_dir_contents(TMP_DIR)
        self.cam.start()
        if not self.aud.start():
            self.notice(self.aud.error or "Microphone unavailable - recording video only.")
        self.det.start()
        self.trans.start()
        self.cleanup.start()
        self.sm.start()
        threading.Thread(target=self._startup_maintenance, daemon=True, name="Startup").start()

    def _startup_maintenance(self):
        try:
            self.ff.probe_encoders()
        except Exception:
            pass
        known = self.lib.ids()
        roots = {Path(m.root) for m in self.lib.all()} | {self.store.root}
        for root in roots:
            # 1) crash recovery
            for mid in self.store.incomplete(root):
                try:
                    meta = self.store.recover(mid, root)
                    self.lib.upsert(meta, root)
                    self.audit.append("recording_recovered", meeting=mid, seconds=round(meta["duration"], 1))
                    self.notice("A recording interrupted by a crash or power loss was recovered.")
                    if self.store.has(mid, SPEECH, root):
                        self.trans.enqueue(mid)
                except Exception as e:
                    log.error("recovery of %s failed: %s", mid, e)
                    self.audit.append("recording_recovery_failed", meeting=mid)
            # 2) meetings present in the vault but missing from the library
            for mid in self.store.list_ids(root):
                if mid in known:
                    continue
                try:
                    meta = self.store.load_json(mid, META, root)
                    if meta:
                        self.lib.upsert(meta, root)
                        tr = self.store.load_json(mid, TRANSCRIPT, root)
                        if tr:
                            self.lib.set_transcript(mid, tr.get("full_text", ""), tr.get("language"))
                        self.audit.append("library_entry_rebuilt", meeting=mid)
                except Exception as e:
                    log.warning("could not re-index %s: %s", mid, e)
        # 3) unfinished transcriptions
        for m in self.lib.all():
            if self.store.has(m.id, SPEECH, m.root) and not m.transcript_text:
                self.trans.enqueue(m.id)

    def event(self, kind: str, mid: str, **info):
        """Queue a tray notification (shown by the UI thread)."""
        with self._notice_lock:
            self.events.append({"kind": kind, "mid": mid, **info})

    def pop_events(self) -> list[dict]:
        with self._notice_lock:
            out, self.events = self.events, []
            return out

    def _on_session_done(self, meta: dict):
        self.lib.upsert(meta, meta.get("root") or str(self.store.root))
        # Append to the tamper-evident meeting ledger (encrypted, HMAC-chained).
        try:
            video_root = Path(meta.get("root") or self.store.root)
            self.manifest.append(meta, video_path=video_root / meta["id"] / VIDEO)
        except Exception:
            log.exception("could not update tamper-evident manifest")
            self.audit.append("manifest_update_failed", meeting=meta.get("id"))
        self.event("saved", meta["id"], duration=meta.get("duration", 0),
                   people=meta.get("peak_people", 0), transcribing=bool(meta.get("audio")),
                   problem=meta.get("note", ""))
        if meta.get("audio"):
            self.trans.enqueue(meta["id"])
        if meta.get("note"):
            self.notice("Recording saved with a problem: " + meta["note"][:160])

    def _on_guard_block(self, kind: str, detail: str):
        self._blocked_logged += 1
        n = self._blocked_logged
        if n <= 20 or n % 100 == 0:
            self.audit.append("blocked_" + kind, detail=detail[:160], count=n)

    def notice(self, text: str):
        with self._notice_lock:
            self.notices.append(text)

    def pop_notices(self) -> list[str]:
        with self._notice_lock:
            out, self.notices = self.notices, []
            return out

    def shutdown(self):
        log.info("Shutting down")
        self.sm.stop()
        for svc in (self.cam, self.det):
            try:
                svc.stop()
            except Exception:
                pass
        self.aud.stop()
        self.cleanup.stop()
        self.trans.stop()
        shred.wipe_dir_contents(TMP_DIR)
        self.audit.append("app_exit")
