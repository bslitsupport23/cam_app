"""Meeting library - an in-memory SQLite database, persisted only as an
encrypted image (library.mrdb). Titles, notes, tags and transcript text are
never written to disk unencrypted.

If the library file is lost or damaged it can be rebuilt from the encrypted
metadata stored next to every recording (stars/notes are kept only here).
"""
from __future__ import annotations

import logging
import os
import sqlite3
import threading
import time
from dataclasses import dataclass, fields
from pathlib import Path

from .security import crypto

log = logging.getLogger(__name__)
KIND = "library"

_COLUMNS = ("id", "root", "started_at", "ended_at", "duration", "peak_people", "trigger", "status",
            "note", "language", "starred", "notes", "tags", "transcript_text", "video_sha256",
            "video_size", "encoder", "title")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meetings (
    id TEXT PRIMARY KEY, root TEXT NOT NULL, started_at REAL NOT NULL, ended_at REAL,
    duration REAL NOT NULL DEFAULT 0, peak_people INTEGER DEFAULT 0, trigger TEXT DEFAULT '',
    status TEXT DEFAULT 'ready', note TEXT DEFAULT '', language TEXT, starred INTEGER DEFAULT 0,
    notes TEXT DEFAULT '', tags TEXT DEFAULT '', transcript_text TEXT, video_sha256 TEXT,
    video_size INTEGER DEFAULT 0, encoder TEXT DEFAULT '', title TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_started ON meetings(started_at);
"""


@dataclass
class Meeting:
    id: str
    root: str
    started_at: float
    ended_at: float | None
    duration: float
    peak_people: int
    trigger: str
    status: str
    note: str
    language: str | None
    starred: bool
    notes: str
    tags: str
    transcript_text: str | None
    video_sha256: str | None
    video_size: int
    encoder: str
    title: str

    @property
    def stamp(self) -> str:
        if self.title:
            return self.title
        return time.strftime("%Y-%m-%d  %H:%M", time.localtime(self.started_at))


class Library:
    def __init__(self, path: Path, kek: bytes,
                 get_gen_anchor=None, set_gen_anchor=None):
        self.path = Path(path)
        self._kek = kek
        self._lock = threading.RLock()
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.db.execute("PRAGMA temp_store=MEMORY")   # never spill to %TEMP%
        self.load_error: str | None = None
        self.rolled_back = False
        # Freshness anchor kept in the vault's rollback-protected state so a
        # replay of library.mrdb (or a swap-in of the .bak) is detected.
        self._get_gen = get_gen_anchor
        self._set_gen = set_gen_anchor
        self._gen = 0
        self._load()
        self.db.executescript(_SCHEMA)

    # ------------------------------------------------------------ persistence
    def _read_blob_and_gen(self, p: Path) -> tuple[bytes, int] | None:
        """Read an encrypted library image and return (blob, gen), or None on
        integrity failure.  The 8-byte big-endian gen prefix is covered by
        AES-GCM so any tamper breaks AEAD before we ever parse it."""
        try:
            raw = crypto.read_encrypted_file(p, self._kek, KIND)
        except crypto.IntegrityError as e:
            self.load_error = f"{p.name}: {e}"
            log.error("library file failed verification: %s", e)
            return None
        if len(raw) < 8:
            self.load_error = f"{p.name}: library payload truncated"
            return None
        gen = int.from_bytes(raw[:8], "big")
        return raw[8:], gen

    def _load(self):
        anchor = int((self._get_gen() or 0) if self._get_gen is not None else 0)
        # Seed self._gen from the anchor so a later _save() cannot overwrite
        # a previously-higher anchor with a smaller value — otherwise a
        # legitimate crash or an attacker-wiped library.mrdb+bak would let
        # the anchor roll backward and defeat replay protection.
        self._gen = anchor
        loaded = False
        for p in (self.path, self.path.with_suffix(".bak")):
            if not p.exists():
                continue
            got = self._read_blob_and_gen(p)
            if got is None:
                continue
            blob, gen = got
            if self._get_gen is not None and gen < anchor:
                self.rolled_back = True
                self.load_error = (f"{p.name}: library was replaced by an older copy "
                                    f"(gen {gen} < anchor {anchor}) — discarded")
                log.warning(self.load_error)
                continue
            self._restore(blob)
            self.db.execute("PRAGMA temp_store=MEMORY")
            self._gen = gen
            if p != self.path:
                self.load_error = "main library file was damaged - restored the previous copy"
                # The .bak rescued us; the rollback_back flag set while
                # inspecting the main file above is no longer accurate
                # for the vault's overall state — the loaded content is
                # fresh (gen >= anchor).  Clearing the flag keeps the audit
                # event internally consistent with the human-readable
                # detail string.
                self.rolled_back = False
            loaded = True
            return
        if not loaded and anchor > 0 and not self.load_error:
            # Neither the main file nor the .bak is present, but the vault
            # thinks a library once existed: that is a wipe (OS crash race,
            # AV quarantine, attacker delete).  Surface it so AppState can
            # emit a library_integrity_problem audit event; otherwise the
            # first subsequent _save() would silently overwrite the anchor.
            self.rolled_back = True
            self.load_error = (
                f"Library files are missing but the anchor expects gen>={anchor}. "
                "Both library.mrdb and library.mrdb.bak are absent.")
            log.warning(self.load_error)

    def _restore(self, blob: bytes):
        if hasattr(self.db, "deserialize") and blob[:16] == b"SQLite format 3\x00":
            self.db.deserialize(blob)
        else:
            self.db.executescript(blob.decode("utf-8"))

    def _dump(self) -> bytes:
        if hasattr(self.db, "serialize"):
            return self.db.serialize()
        return "\n".join(self.db.iterdump()).encode("utf-8")

    def _save(self):
        # Never let the on-disk gen go backward relative to the external
        # anchor — if files were wiped, anchor may already be higher than
        # self._gen even after _load() tried to seed it.
        if self._get_gen is not None:
            try:
                live_anchor = int(self._get_gen() or 0)
                if live_anchor > self._gen:
                    self._gen = live_anchor
            except Exception:
                log.exception("library anchor read failed before save")
        new_gen = int(self._gen) + 1
        blob = new_gen.to_bytes(8, "big") + self._dump()
        # Move the previous main file aside BEFORE writing, so a write
        # failure leaves either the untouched main (if replace failed) or
        # the .bak (if replace succeeded but the new write failed).  Either
        # way, the on-disk pair is never ahead of the external anchor.
        bak = self.path.with_suffix(".bak")
        rotated = False
        if self.path.exists():
            try:
                os.replace(self.path, bak)
                rotated = True
            except OSError:
                pass
        try:
            crypto.write_encrypted_file(self.path, self._kek, blob, KIND)
        except Exception:
            # Try to roll the rotation back so the user is not left without a
            # main file; if that fails too the .bak still carries the
            # previous gen, which the anti-rollback check accepts.
            if rotated:
                try:
                    os.replace(bak, self.path)
                except OSError:
                    pass
            raise
        self._gen = new_gen
        # Advance the external anchor ONLY after a successful file write so a
        # crash between the two cannot produce anchor=N+1 with the newest
        # file still at N — which would make the .bak permanently rejected
        # as rolled-back.
        if self._set_gen is not None:
            try:
                self._set_gen(new_gen)
            except Exception:
                log.exception("library freshness anchor write failed")

    # ------------------------------------------------------------ rows
    def _rows(self, sql: str, params=()) -> list[Meeting]:
        cur = self.db.execute(f"SELECT {', '.join(_COLUMNS)} FROM meetings " + sql, params)
        out = []
        for r in cur.fetchall():
            d = dict(zip(_COLUMNS, r))
            d["starred"] = bool(d["starred"])
            d["video_size"] = int(d["video_size"] or 0)
            out.append(Meeting(**d))
        return out

    def upsert(self, meta: dict, root: str):
        row = {
            "id": meta["id"], "root": str(root), "started_at": float(meta["started_at"]),
            "ended_at": meta.get("ended_at"), "duration": float(meta.get("duration", 0)),
            "peak_people": int(meta.get("peak_people", 0)), "trigger": meta.get("trigger", ""),
            "status": meta.get("status", "ready"), "note": meta.get("note", ""),
            "video_sha256": meta.get("video_sha256"), "video_size": int(meta.get("video_size", 0)),
            "encoder": meta.get("encoder", ""),
        }
        cols = ", ".join(row)
        ph = ", ".join("?" for _ in row)
        upd = ", ".join(f"{k}=excluded.{k}" for k in row if k != "id")
        with self._lock:
            self.db.execute(f"INSERT INTO meetings ({cols}) VALUES ({ph}) "
                            f"ON CONFLICT(id) DO UPDATE SET {upd}", tuple(row.values()))
            self.db.commit()
            self._save()

    def _update(self, mid: str, **vals):
        sets = ", ".join(f"{k}=?" for k in vals)
        with self._lock:
            self.db.execute(f"UPDATE meetings SET {sets} WHERE id=?", (*vals.values(), mid))
            self.db.commit()
            self._save()

    def star(self, mid: str, starred: bool):
        self._update(mid, starred=1 if starred else 0)

    def set_notes(self, mid: str, notes: str):
        self._update(mid, notes=notes)

    def set_tags(self, mid: str, tags: str):
        self._update(mid, tags=tags)

    def set_title(self, mid: str, title: str):
        self._update(mid, title=title.strip()[:120])

    def set_title_if_empty(self, mid: str, title: str) -> bool:
        """Set the title only if no user-chosen title exists yet. Atomic:
        the read+write happens under a single lock acquisition so a user
        rename cannot race with the auto-title suggestion.

        Returns True if the row was updated, False otherwise."""
        t = (title or "").strip()[:120]
        if not t:
            return False
        with self._lock:
            cur = self.db.execute(
                "UPDATE meetings SET title=? WHERE id=? "
                "AND (title IS NULL OR title='')",
                (t, mid))
            self.db.commit()
            if cur.rowcount:
                self._save()
                return True
            return False

    def set_status(self, mid: str, status: str, note: str | None = None):
        if note is None:
            self._update(mid, status=status)
        else:
            self._update(mid, status=status, note=note)

    def set_transcript(self, mid: str, text: str, language: str | None):
        self._update(mid, transcript_text=text, language=language, status="ready")

    def set_video_info(self, mid: str, sha: str, size: int):
        self._update(mid, video_sha256=sha, video_size=int(size))

    def remove(self, mid: str):
        with self._lock:
            self.db.execute("DELETE FROM meetings WHERE id=?", (mid,))
            self.db.commit()
            self._save()

    # ------------------------------------------------------------ queries
    def get(self, mid: str) -> Meeting | None:
        with self._lock:
            r = self._rows("WHERE id=?", (mid,))
            return r[0] if r else None

    def all(self) -> list[Meeting]:
        with self._lock:
            return self._rows("ORDER BY started_at DESC")

    def ids(self) -> set[str]:
        with self._lock:
            return {r[0] for r in self.db.execute("SELECT id FROM meetings")}

    def search(self, query: str = "", starred_only: bool = False, limit: int = 500) -> list[Meeting]:
        """Every word must appear in the title, notes, tags or transcript (case-insensitive)."""
        where, params = [], []
        for word in query.lower().split():
            esc = word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            like = f"%{esc}%"
            where.append("(lower(coalesce(transcript_text,'')) LIKE ? ESCAPE '\\' OR "
                         "lower(coalesce(notes,'')) LIKE ? ESCAPE '\\' OR "
                         "lower(coalesce(tags,'')) LIKE ? ESCAPE '\\' OR "
                         "lower(coalesce(title,'')) LIKE ? ESCAPE '\\')")
            params += [like] * 4
        if starred_only:
            where.append("starred = 1")
        sql = ("WHERE " + " AND ".join(where) + " " if where else "") + "ORDER BY started_at DESC LIMIT ?"
        with self._lock:
            return self._rows(sql, (*params, int(limit)))

    def oldest_unstarred(self, limit: int = 100) -> list[Meeting]:
        with self._lock:
            return self._rows("WHERE starred = 0 ORDER BY started_at ASC LIMIT ?", (limit,))

    def total_size(self) -> int:
        with self._lock:
            return int(self.db.execute("SELECT coalesce(sum(video_size),0) FROM meetings").fetchone()[0])
