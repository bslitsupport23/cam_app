"""Tamper-evident meeting manifest — hash-chained + HMAC-signed.

Every finished meeting appends one JSON record to the encrypted manifest
file.  Each record's MAC covers:

    prev_mac || canonical_json(seq, mid, started_at, duration, video_sha256,
                               meta_sha256, bytes, status, trigger, prev)

Because the chain is HMAC-ed with a key derived from the vault master, an
attacker who lacks the master cannot forge, insert or re-order records.
Even someone with disk access cannot:

  * silently delete a meeting (the next record's `prev` hash would not match)
  * replace a video file (video_sha256 verification fails)
  * forge a meeting the user never made (no HMAC)

The manifest is kept inside the encrypted store as `manifest.mrv`, so the
hash chain itself is also encrypted + authenticated at rest.  The last
(seq, mac) is cached in the vault state (`manifest_anchor`) so trimming
records off the end — "the meeting never happened" attack — is detected
at the next verification run.

Use
    m = Manifest(path, key)
    m.append(meeting_meta)              # after SecureRecorder.finish()
    m.verify()                          # returns ManifestReport

Public API intentionally narrow — all reads/writes go through the vault's
encrypted-file helpers so the file inherits the vault's confidentiality.
"""
from __future__ import annotations

import hashlib
import hmac
import io
import json
import logging
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from . import crypto

log = logging.getLogger(__name__)
GENESIS = "0" * 64
KIND = "manifest:chain"
_FIELDS = ("seq", "mid", "started_at", "ended_at", "duration",
           "video_sha256", "meta_sha256", "video_size", "status",
           "trigger", "prev")


def _canon(obj: dict) -> bytes:
    """Canonical JSON: sorted keys, no whitespace, ASCII-safe."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True).encode("ascii")


@dataclass
class ManifestReport:
    ok: bool
    entries: int
    message: str
    broken_at: int | None = None


def _video_sha(video_path: Path) -> str:
    """Hash the encrypted on-disk video blob exactly as it sits — any byte
    flip in the ciphertext is caught by `file_sha256` comparison without
    having to decrypt the whole video for verification."""
    return crypto.file_sha256(video_path)


def _meta_sha(meta: dict) -> str:
    return hashlib.sha256(_canon(meta)).hexdigest()


class Manifest:
    """Hash-chained, HMAC-signed meeting ledger.

    The chain file is encrypted on-disk through the vault (`kind=KIND`);
    callers hand us an already-opened reader/writer factory so every
    manifest change benefits from the vault's AES-GCM authenticity.
    """

    def __init__(self, path: Path, kek: bytes, mac_key: bytes,
                 get_anchor, set_anchor):
        self.path = Path(path)
        self._kek = kek
        self._mac_key = mac_key
        self._get_anchor = get_anchor
        self._set_anchor = set_anchor
        self._lock = threading.Lock()
        # Mirrors AuditLog: if the chain disagrees with the vault-held anchor
        # (truncated, replaced, or the file was wiped), surface it to callers
        # so they can emit a tamper audit record BEFORE any append() silently
        # rebases the chain back to seq=1.
        self.startup_warning: str | None = None
        self.startup_report: ManifestReport | None = None
        self._check_anchor()

    def _check_anchor(self) -> None:
        """Verify the chain at startup; record a human-readable warning when
        the on-disk file no longer matches the protected anchor.

        No audit event is emitted here (AuditLog may not exist yet); callers
        with access to the audit log pick `startup_warning` up and record
        `manifest_tamper_detected` themselves."""
        anchor = self._get_anchor() or {}
        anchor_seq = int(anchor.get("seq", 0)) if anchor else 0
        if not self.path.exists():
            if anchor_seq > 0:
                self.startup_warning = (
                    f"Manifest file is missing but the vault anchor expects #{anchor_seq}."
                )
                self.startup_report = ManifestReport(False, 0, self.startup_warning)
            return
        try:
            r = self.verify()
        except Exception as e:
            self.startup_warning = f"Manifest verification could not be completed: {e}"
            self.startup_report = ManifestReport(False, 0, self.startup_warning)
            return
        if not r.ok:
            self.startup_warning = "Manifest tampering detected: " + r.message
            self.startup_report = r

    # ---------------------------------------------------------------- internals
    def _mac(self, prev: str, body: dict) -> str:
        return hmac.new(self._mac_key, prev.encode("ascii") + _canon(body),
                        hashlib.sha256).hexdigest()

    def _read_all(self) -> list[dict]:
        if not self.path.exists():
            return []
        try:
            raw = crypto.read_encrypted_file(self.path, self._kek, KIND)
        except (crypto.IntegrityError, OSError) as e:
            raise RuntimeError(f"manifest unreadable: {e}") from e
        out = []
        for line in raw.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except ValueError:
                raise RuntimeError("manifest contains a malformed line") from None
        return out

    def _write_all(self, records: list[dict]):
        # Compact canonical JSON (no whitespace) matches the format MACs are
        # computed over, keeps the file small, and makes record-boundary
        # edits unambiguous for integrity checks.
        payload = ("\n".join(json.dumps(r, sort_keys=True, ensure_ascii=True,
                                        separators=(",", ":"))
                             for r in records) + "\n").encode("ascii")
        crypto.write_encrypted_file(self.path, self._kek, payload, KIND)

    # ---------------------------------------------------------------- API
    def append(self, meta: dict, video_path: Path | None = None) -> dict:
        """Append a record for a finished meeting. Returns the new record.

        Expects `meta` to contain at least: id, started_at, ended_at, duration,
        status, trigger, video_sha256, video_size.  (SecureRecorder.finish()
        already writes exactly that shape.)
        """
        with self._lock:
            records = self._read_all()
            # Refuse to rebase a wiped-and-restarted chain over an existing
            # anchor — that would silently erase prior meeting records.  The
            # vault must first clear/update the anchor via a tamper-recovery
            # flow.
            anchor = self._get_anchor() or {}
            if not records and int(anchor.get("seq", 0)) > 0:
                raise RuntimeError(
                    "manifest is empty but a non-zero anchor exists; refusing to rebase "
                    "the chain (prior meeting records are missing — run tamper recovery first)")
            prev = records[-1]["mac"] if records else GENESIS
            seq = (records[-1]["seq"] + 1) if records else 1
            body = {
                "seq": seq,
                "mid": meta["id"],
                "started_at": float(meta.get("started_at", 0.0)),
                "ended_at": float(meta.get("ended_at", 0.0)),
                "duration": float(meta.get("duration", 0.0)),
                "video_sha256": str(meta.get("video_sha256", "")),
                "meta_sha256": _meta_sha({k: meta[k] for k in sorted(meta) if k != "video_sha256"}),
                "video_size": int(meta.get("video_size", 0)),
                "status": str(meta.get("status", "ready")),
                "trigger": str(meta.get("trigger", "unknown")),
                "prev": prev,
            }
            if video_path is not None and Path(video_path).exists():
                # Belt-and-braces: re-compute the ciphertext hash ourselves.
                body["video_sha256"] = _video_sha(Path(video_path))
            mac = self._mac(prev, body)
            rec = dict(body, mac=mac)
            records.append(rec)
            self._write_all(records)
            try:
                self._set_anchor({"seq": seq, "mac": mac})
            except Exception:
                log.exception("could not update manifest anchor")
            return rec

    def verify(self, store=None) -> ManifestReport:
        """Walk the chain end-to-end and check every entry's MAC + prev link.

        If `store` is given (MeetingStore), each record's `video_sha256` is
        checked against the on-disk file so bit-rot or tampering is caught.
        """
        with self._lock:
            try:
                records = self._read_all()
            except RuntimeError as e:
                return ManifestReport(False, 0, str(e))
            prev = GENESIS
            for i, rec in enumerate(records, start=1):
                mac = rec.get("mac")
                body = {k: rec[k] for k in _FIELDS if k in rec}
                if rec.get("seq") != i or rec.get("prev") != prev:
                    return ManifestReport(False, i - 1,
                                          f"Chain broken at #{i} (insert/delete/reorder).", i)
                if not isinstance(mac, str) or not hmac.compare_digest(self._mac(prev, body), mac):
                    return ManifestReport(False, i - 1,
                                          f"Record #{i} MAC does not match (forgery or key mismatch).", i)
                if store is not None:
                    try:
                        from ..store import VIDEO
                        vp = store.dir(rec["mid"]) / VIDEO
                        if vp.exists():
                            got = crypto.file_sha256(vp)
                            if got != rec["video_sha256"]:
                                return ManifestReport(False, i - 1,
                                                      f"Meeting {rec['mid']} video was modified "
                                                      f"(SHA mismatch).", i)
                    except Exception:
                        log.exception("manifest verify: store lookup failed")
                prev = mac
            anchor = self._get_anchor() or {}
            if anchor:
                n = len(records)
                if n < int(anchor.get("seq", 0)):
                    return ManifestReport(False, n,
                                          f"Manifest ends at #{n} but anchor is #{anchor['seq']} "
                                          "(records removed from the end).")
                if n == int(anchor.get("seq", 0)) and not hmac.compare_digest(prev, anchor["mac"]):
                    return ManifestReport(False, n,
                                          "Last manifest entry does not match the protected anchor.")
            return ManifestReport(True, len(records),
                                  f"All {len(records)} meeting records verified.")

    def tail(self, count: int = 50) -> list[dict]:
        try:
            records = self._read_all()
        except RuntimeError:
            return []
        return records[-count:]

    def reset_anchor(self, confirm: str) -> None:
        """Clear the vault-held manifest anchor so append() can rebase the
        chain to seq=1.  Call this ONLY after confirming with the operator
        that manifest.mrv was legitimately lost (antivirus quarantine, disk
        corruption, user wipe) — this discards the tamper-evidence link to
        every prior record and starts a fresh chain.

        The `confirm` argument must be the literal "I ACCEPT MANIFEST RESET";
        this prevents an untyped UI button from accidentally destroying the
        evidence chain.  The pre-reset anchor is embedded in the first
        rebased record's audit context via the caller's audit log so an
        auditor can still see the gap.
        """
        if confirm != "I ACCEPT MANIFEST RESET":
            raise RuntimeError("manifest reset requires an explicit operator confirmation")
        with self._lock:
            try:
                self._set_anchor(None)
            except Exception:
                log.exception("could not clear manifest anchor")
                raise
            self.startup_warning = None
            self.startup_report = None
