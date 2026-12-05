"""Meeting library: SQLite database with full-text search.

Indexes all completed meetings, their metadata, and transcript text.
Supports search, starring, notes, tagging, and retention policies.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from .config import DB_FILE

log = logging.getLogger(__name__)


@dataclass
class Meeting:
    id: int
    path: str
    stamp: str
    started_at: float
    duration: float
    peak_people: int
    language: str | None
    starred: bool
    notes: str
    tags: str
    transcript_text: str | None


class Library:
    def __init__(self):
        self.db = None
        self._lock = threading.Lock()
        self._init_db()

    def _init_db(self):
        DB_FILE.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(DB_FILE), check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("""
            CREATE TABLE IF NOT EXISTS meetings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                path TEXT UNIQUE NOT NULL,
                stamp TEXT NOT NULL,
                started_at REAL NOT NULL,
                duration REAL NOT NULL,
                peak_people INTEGER DEFAULT 0,
                language TEXT,
                starred INTEGER DEFAULT 0,
                notes TEXT DEFAULT '',
                tags TEXT DEFAULT '',
                transcript_text TEXT,
                indexed_at REAL NOT NULL
            )
        """)
        self.db.execute("""
            CREATE VIRTUAL TABLE IF NOT EXISTS meetings_fts USING fts5(
                transcript_text, notes, tags, content='meetings', content_rowid='id'
            )
        """)
        self.db.execute("""
            CREATE TRIGGER IF NOT EXISTS meetings_ai AFTER INSERT ON meetings BEGIN
                INSERT INTO meetings_fts(rowid, transcript_text, notes, tags)
                VALUES (new.id, new.transcript_text, new.notes, new.tags);
            END
        """)
        self.db.execute("""
            CREATE TRIGGER IF NOT EXISTS meetings_ad AFTER DELETE ON meetings BEGIN
                DELETE FROM meetings_fts WHERE rowid = old.id;
            END
        """)
        self.db.execute("""
            CREATE TRIGGER IF NOT EXISTS meetings_au AFTER UPDATE ON meetings BEGIN
                UPDATE meetings_fts SET transcript_text=new.transcript_text, notes=new.notes, tags=new.tags
                WHERE rowid=new.id;
            END
        """)
        self.db.commit()

    def index_session(self, session_meta: dict):
        """Add or update a meeting in the library."""
        with self._lock:
            p = Path(session_meta["dir"])
            meta_file = p / "session.json"
            if meta_file.exists():
                session_meta = json.loads(meta_file.read_text(encoding="utf-8"))

            transcript_text = None
            trans_file = p / "transcript.json"
            if trans_file.exists():
                try:
                    t = json.loads(trans_file.read_text(encoding="utf-8"))
                    transcript_text = t.get("full_text")
                except Exception:
                    pass

            lang = session_meta.get("language")
            self.db.execute("""
                INSERT INTO meetings (path, stamp, started_at, duration, peak_people, language, transcript_text, indexed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(path) DO UPDATE SET
                    duration=excluded.duration, peak_people=excluded.peak_people,
                    language=excluded.language, transcript_text=excluded.transcript_text, indexed_at=excluded.indexed_at
            """, (str(p), session_meta["stamp"], session_meta["started_at"], session_meta["duration"],
                  session_meta.get("peak_people", 0), lang, transcript_text, time.time()))
            self.db.commit()
            log.info("Indexed: %s", p)

    def search(self, query: str = "", starred_only: bool = False, limit: int = 100) -> list[Meeting]:
        """Search meetings by transcript/notes/tags (FTS) or list all."""
        with self._lock:
            if query:
                sql = """
                    SELECT m.* FROM meetings m
                    JOIN meetings_fts fts ON m.id = fts.rowid
                    WHERE meetings_fts MATCH ?
                """
                params = [query]
                if starred_only:
                    sql += " AND m.starred = 1"
                sql += " ORDER BY m.started_at DESC LIMIT ?"
                params.append(limit)
            else:
                sql = "SELECT * FROM meetings"
                params = []
                if starred_only:
                    sql += " WHERE starred = 1"
                sql += " ORDER BY started_at DESC LIMIT ?"
                params.append(limit)

            rows = self.db.execute(sql, params).fetchall()
            return [Meeting(*r) for r in rows]

    def get(self, meeting_id: int) -> Meeting | None:
        with self._lock:
            r = self.db.execute("SELECT * FROM meetings WHERE id=?", (meeting_id,)).fetchone()
            return Meeting(*r) if r else None

    def star(self, meeting_id: int, starred: bool):
        with self._lock:
            self.db.execute("UPDATE meetings SET starred=? WHERE id=?", (1 if starred else 0, meeting_id))
            self.db.commit()

    def set_notes(self, meeting_id: int, notes: str):
        with self._lock:
            self.db.execute("UPDATE meetings SET notes=? WHERE id=?", (notes, meeting_id))
            self.db.commit()

    def set_tags(self, meeting_id: int, tags: str):
        with self._lock:
            self.db.execute("UPDATE meetings SET tags=? WHERE id=?", (tags, meeting_id))
            self.db.commit()

    def delete(self, meeting_id: int):
        """Remove from library AND delete files."""
        with self._lock:
            m = self.get(meeting_id)
            if m is None:
                return
            self.db.execute("DELETE FROM meetings WHERE id=?", (meeting_id,))
            self.db.commit()
            try:
                import shutil
                shutil.rmtree(m.path)
                log.info("Deleted: %s", m.path)
            except OSError as e:
                log.error("Failed to delete files: %s", e)

    def total_size_mb(self) -> float:
        """Sum of all meeting.mp4 files."""
        total = 0
        with self._lock:
            for (p,) in self.db.execute("SELECT path FROM meetings"):
                mp4 = Path(p) / "meeting.mp4"
                if mp4.exists():
                    total += mp4.stat().st_size
        return total / 1e6

    def oldest_unstarred(self, limit: int = 100) -> list[Meeting]:
        """Return oldest meetings (starred excluded) for cleanup."""
        with self._lock:
            rows = self.db.execute("""
                SELECT * FROM meetings WHERE starred = 0 ORDER BY started_at ASC LIMIT ?
            """, (limit,)).fetchall()
            return [Meeting(*r) for r in rows]
