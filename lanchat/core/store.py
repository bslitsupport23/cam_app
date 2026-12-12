"""Encrypted local history (SQLite).

Every record body is AES-256-GCM encrypted with the profile's data key; the
only plaintext columns are random ids, timestamps and HMAC tags (so the
database file reveals neither who you talk to nor what was said). The AAD of
each record binds it to its table and id (messages: id + chat tag + time), so
rows cannot be swapped, moved to another chat or re-dated. Bodies are padded to
128 bytes so exact lengths do not show.

Tables
  messages  one row per chat message (sent or received)
  outbox    frames waiting for an offline peer, deleted when acknowledged
  kv        contacts, pinned keys, groups, file transfers, settings
"""
from __future__ import annotations

import hashlib
import hmac
import json
import sqlite3
import threading
from pathlib import Path

from .crypto import Sealer, hkdf


class Store:
    def __init__(self, path: Path | str, key: bytes):
        self._sealer = Sealer(hkdf(key, b"lanchat/store/records"))
        self._tag_key = hkdf(key, b"lanchat/store/tags")
        self._lock = threading.RLock()
        self._db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA secure_delete=ON")
        self._db.executescript("""
            CREATE TABLE IF NOT EXISTS messages (id TEXT PRIMARY KEY, conv TEXT NOT NULL,
                                                 ts INTEGER NOT NULL, body BLOB NOT NULL);
            CREATE INDEX IF NOT EXISTS messages_conv ON messages(conv, ts);
            CREATE TABLE IF NOT EXISTS outbox (id TEXT PRIMARY KEY, peer TEXT NOT NULL,
                                               ts INTEGER NOT NULL, body BLOB NOT NULL);
            CREATE INDEX IF NOT EXISTS outbox_peer ON outbox(peer, ts);
            CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, body BLOB NOT NULL);
        """)
        cols = [r[1] for r in self._db.execute("PRAGMA table_info(kv)")]
        if "grp" not in cols:                 # v1.0 databases: add the prefix index
            self._db.execute("ALTER TABLE kv ADD COLUMN grp TEXT")
            for kt, body in self._db.execute("SELECT k, body FROM kv").fetchall():
                rec = self._open("kv", kt, body)
                self._db.execute("UPDATE kv SET grp=? WHERE k=?", (self._grp(rec["k"]), kt))
        self._db.execute("CREATE INDEX IF NOT EXISTS kv_grp ON kv(grp)")

    def close(self):
        with self._lock:
            self._db.close()

    # ---- helpers
    def tag(self, value: str) -> str:
        return hmac.new(self._tag_key, value.encode("utf-8"), hashlib.sha256).hexdigest()[:32]

    def _grp(self, k: str) -> str:
        """Tag of the key prefix ("contact:", "group:" ...), so items() needs no full scan."""
        return self.tag("grp:" + k.split(":", 1)[0])

    def _seal(self, table: str, key: str, obj) -> bytes:
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        data += b" " * (-len(data) % 128)         # pad: hide exact message lengths
        return self._sealer.seal(data, f"{table}/{key}".encode("utf-8"))

    def _open(self, table: str, key: str, blob: bytes):
        return json.loads(self._sealer.open(blob, f"{table}/{key}".encode("utf-8")))

    # ---- key/value
    def put(self, k: str, obj) -> None:
        kt = self.tag("kv:" + k)
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO kv(k, body, grp) VALUES (?, ?, ?)",
                             (kt, self._seal("kv", kt, {"k": k, "v": obj}), self._grp(k)))

    def get(self, k: str, default=None):
        kt = self.tag("kv:" + k)
        with self._lock:
            row = self._db.execute("SELECT body FROM kv WHERE k=?", (kt,)).fetchone()
        if not row:
            return default
        return self._open("kv", kt, row[0])["v"]

    def delete(self, k: str) -> None:
        with self._lock:
            self._db.execute("DELETE FROM kv WHERE k=?", (self.tag("kv:" + k),))

    def items(self, prefix: str) -> dict:
        """All kv entries whose key starts with `prefix` (e.g. "contact:")."""
        out = {}
        with self._lock:
            rows = self._db.execute("SELECT k, body FROM kv WHERE grp=?", (self._grp(prefix),)).fetchall()
        for kt, body in rows:
            rec = self._open("kv", kt, body)
            if rec["k"].startswith(prefix):
                out[rec["k"]] = rec["v"]
        return out

    # ---- messages
    # AAD = id + conversation tag + timestamp: a row cannot be moved to another chat or
    # re-dated by editing the plaintext columns.
    @staticmethod
    def _mkey(msg_id: str, conv_tag: str, ts: int) -> str:
        return f"{msg_id}|{conv_tag}|{int(ts)}"

    def add_message(self, msg: dict) -> bool:
        """Store a message dict (needs id, conv, ts). Returns False if it was a duplicate."""
        conv = self.tag("conv:" + msg["conv"])
        ts = int(msg["ts"])
        with self._lock:
            cur = self._db.execute(
                "INSERT OR IGNORE INTO messages(id, conv, ts, body) VALUES (?,?,?,?)",
                (msg["id"], conv, ts, self._seal("messages", self._mkey(msg["id"], conv, ts), msg)))
            return cur.rowcount == 1

    def _row(self, msg_id: str):
        return self._db.execute("SELECT conv, ts, body FROM messages WHERE id=?", (msg_id,)).fetchone()

    def update_message(self, msg_id: str, **changes) -> dict | None:
        with self._lock:
            row = self._row(msg_id)
            if not row:
                return None
            conv, ts, body = row
            key = self._mkey(msg_id, conv, ts)
            msg = self._open("messages", key, body)
            msg.update(changes)
            self._db.execute("UPDATE messages SET body=? WHERE id=?",
                             (self._seal("messages", key, msg), msg_id))
            return msg

    def get_message(self, msg_id: str) -> dict | None:
        with self._lock:
            row = self._row(msg_id)
        if not row:
            return None
        conv, ts, body = row
        return self._open("messages", self._mkey(msg_id, conv, ts), body)

    def history(self, conv: str, limit: int = 500) -> list[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT id, conv, ts, body FROM messages WHERE conv=? ORDER BY ts DESC, rowid DESC LIMIT ?",
                (self.tag("conv:" + conv), limit)).fetchall()
        return [self._open("messages", self._mkey(i, c, t), b) for i, c, t, b in reversed(rows)]

    def purge_before(self, cutoff_ms: int, outbox_types=("msg", "file.offer")) -> tuple[int, int]:
        """Retention: delete messages older than cutoff_ms, and undelivered queued frames of
        `outbox_types` (chat content) older than it. Other queued frames (group state) stay,
        so a member who was away long still gets the current group.
        secure_delete=ON overwrites the freed pages. Returns (messages, queued) deleted."""
        cutoff_ms = int(cutoff_ms)
        with self._lock:
            m = self._db.execute("DELETE FROM messages WHERE ts < ?", (cutoff_ms,)).rowcount
            q = 0
            for qid, body in self._db.execute("SELECT id, body FROM outbox WHERE ts < ?",
                                              (cutoff_ms,)).fetchall():
                try:
                    t = self._open("outbox", qid, body)["frame"].get("t")
                except Exception:          # noqa: BLE001 - unreadable row: drop it
                    t = outbox_types[0] if outbox_types else None
                if t in outbox_types:
                    q += self._db.execute("DELETE FROM outbox WHERE id=?", (qid,)).rowcount
            if m or q:
                try:
                    self._db.execute("PRAGMA wal_checkpoint(TRUNCATE)")   # old pages out of the WAL too
                except sqlite3.Error:
                    pass
        return max(0, m), max(0, q)

    def last_message(self, conv: str) -> dict | None:
        h = self.history(conv, 1)
        return h[0] if h else None

    # ---- outbox (offline queue): one row per (peer, frame id)
    def _qid(self, peer: str, frame_id: str) -> str:
        return self.tag(f"q:{peer}:{frame_id}")

    def queue(self, peer: str, frame_id: str, frame: dict, ts: int) -> None:
        q = self._qid(peer, frame_id)
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO outbox(id, peer, ts, body) VALUES (?,?,?,?)",
                             (q, self.tag("peer:" + peer), ts,
                              self._seal("outbox", q, {"peer": peer, "id": frame_id, "frame": frame})))

    def pending(self, peer: str) -> list[tuple[str, dict]]:
        with self._lock:
            rows = self._db.execute("SELECT id, body FROM outbox WHERE peer=? ORDER BY ts, rowid",
                                    (self.tag("peer:" + peer),)).fetchall()
        out = []
        for q, b in rows:
            rec = self._open("outbox", q, b)
            out.append((rec["id"], rec["frame"]))
        return out

    def unqueue(self, peer: str, frame_id: str) -> bool:
        with self._lock:
            cur = self._db.execute("DELETE FROM outbox WHERE id=?", (self._qid(peer, frame_id),))
            return cur.rowcount > 0

    def pending_count(self) -> int:
        with self._lock:
            return self._db.execute("SELECT COUNT(*) FROM outbox").fetchone()[0]
