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
    def __init__(self, path: Path, kek: bytes):
        self.path = Path(path)
        self._kek = kek
        self._lock = threading.RLock()
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.db.execute("PRAGMA temp_store=MEMORY")   # never spill to %TEMP%
        self.load_error: str | None = None
        self._load()
        self.db.executescript(_SCHEMA)

    # ------------------------------------------------------------ persistence
    def _load(self):
        for p in (self.path, self.path.with_suffix(".bak")):
            if not p.exists():
                continue
            try:
                blob = crypto.read_encrypted_file(p, self._kek, KIND)
            except crypto.IntegrityError as e:
                self.load_error = f"{p.name}: {e}"
                log.error("library file failed verification: %s", e)
                continue
            self._restore(blob)
            self.db.execute("PRAGMA temp_store=MEMORY")
            if p != self.path:
                self.load_error = "main library file was damaged - restored the previous copy"
            return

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
        blob = self._dump()
        if self.path.exists():
            try:
                os.replace(self.path, self.path.with_suffix(".bak"))
            except OSError:
                pass
        crypto.write_encrypted_file(self.path, self._kek, blob, KIND)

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
