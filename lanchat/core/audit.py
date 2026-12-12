"""Local security log, for IT (CERT-In Directions 2022: keep ICT logs for 180 days).

What is logged: security events only. That means:
- logins, failed logins, lockouts
- key pinning and key changes
- refused connections and identities
- blocked and received files (name, size, SHA-256)
- meetings and screen sharing
- group changes and retention clean-ups
- app start and stop

What is NEVER logged: message text, file contents, OTP codes, keys or the
recovery key.

Format:
- one JSON object per line, in a file per month: `security-YYYY-MM.log`
- each line carries `h`, a SHA-256 hash chained over the previous line. So
  deleting or editing a line in the middle shows up (`verify()`)
- the chain restarts in each new file; a deleted *whole* file is visible as a
  missing month

Location:
- default: `<profile>/logs`
- IT can redirect it with the `LANCHAT_LOG_DIR` environment variable (e.g.
  set by GPO), as long as the folder is local or reachable

Files older than `KEEP_DAYS` (default 190 days, more than the required 180)
are deleted. `LANCHAT_LOG_KEEP_DAYS` changes it; the minimum is 180.

Noisy events (refused connections from a flood) are written at most once a
minute per (event, source), with a `suppressed` count.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

KEEP_DAYS = 190
MIN_KEEP_DAYS = 180
THROTTLE_S = 60.0
_FILE = re.compile(r"security-(\d{4})-(\d{2})\.log")
_MAX_FIELD = 300
_RESERVED = {"time", "local", "event", "user", "h", "suppressed"}


def _clean(v):
    """Keep the log readable and bounded: short strings, no control characters."""
    if isinstance(v, bool) or v is None or isinstance(v, (int, float)):
        return v
    if isinstance(v, (list, tuple)):
        return [_clean(x) for x in list(v)[:50]]
    s = str(v)
    s = "".join(ch if ch.isprintable() else "?" for ch in s)
    return s[:_MAX_FIELD]


def keep_days_from_env() -> int:
    try:
        days = int(os.environ.get("LANCHAT_LOG_KEEP_DAYS", "") or KEEP_DAYS)
    except ValueError:
        days = KEEP_DAYS
    return max(MIN_KEEP_DAYS, days)


class SecurityLog:
    def __init__(self, folder: Path | str, keep_days: int = KEEP_DAYS, who: str = ""):
        self.folder = Path(folder)
        self.keep_days = max(MIN_KEEP_DAYS, int(keep_days))
        self.who = who                       # set after login: our number
        self._lock = threading.Lock()
        self._throttle: dict[tuple, list] = {}
        self._prev: dict[str, str] = {}      # file name -> last line hash
        self.ok = True
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            self.expire()
        except OSError:
            self.ok = False

    # ---- writing
    def _path(self, now: float) -> Path:
        d = datetime.fromtimestamp(now, timezone.utc)
        return self.folder / f"security-{d.year:04d}-{d.month:02d}.log"

    def _last_hash(self, path: Path) -> str:
        if path.name in self._prev:
            return self._prev[path.name]
        h = ""
        try:
            with open(path, "rb") as f:
                f.seek(0, os.SEEK_END)
                f.seek(max(0, f.tell() - 4096))
                tail = f.read().splitlines()
            if tail:
                h = json.loads(tail[-1].decode("utf-8")).get("h", "")
        except (OSError, ValueError, AttributeError):
            pass
        return h

    def event(self, kind: str, throttle_key=None, **fields) -> None:
        """Write one event. Never raises: logging must not break the app."""
        try:
            now = time.time()
            with self._lock:
                suppressed = 0
                if throttle_key is not None:
                    tk = (kind, throttle_key)
                    t = self._throttle.get(tk)
                    if t and now - t[0] < THROTTLE_S:
                        t[1] += 1
                        return
                    suppressed = t[1] if t else 0
                    self._throttle[tk] = [now, 0]
                    if len(self._throttle) > 5000:
                        self._throttle = {k: v for k, v in self._throttle.items()
                                          if now - v[0] < THROTTLE_S}
                rec = {"time": datetime.fromtimestamp(now, timezone.utc).isoformat(timespec="seconds"),
                       "local": datetime.fromtimestamp(now).astimezone().isoformat(timespec="seconds"),
                       "event": _clean(kind)}
                if self.who:
                    rec["user"] = self.who
                for k, v in fields.items():
                    k = _clean(k)
                    if k in _RESERVED:
                        k = "f_" + k                 # never overwrite the record's own keys
                    rec[k] = _clean(v)
                if suppressed:
                    rec["suppressed"] = suppressed
                path = self._path(now)
                prev = self._last_hash(path)
                body = json.dumps(rec, ensure_ascii=False, sort_keys=True)
                rec["h"] = hashlib.sha256((prev + "\n" + body).encode("utf-8")).hexdigest()
                line = json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n"
                self.folder.mkdir(parents=True, exist_ok=True)
                with open(path, "a", encoding="utf-8") as f:
                    f.write(line)
                self._prev[path.name] = rec["h"]
                self.ok = True
        except Exception:                    # noqa: BLE001 - disk full, permissions ...
            self.ok = False

    # ---- housekeeping
    def expire(self, now: float | None = None) -> int:
        """Delete monthly files whose whole month ended more than keep_days ago."""
        now = time.time() if now is None else now
        removed = 0
        for p in self.folder.glob("security-*.log"):
            m = _FILE.fullmatch(p.name)
            if not m:
                continue
            year, month = int(m.group(1)), int(m.group(2))
            nxt = datetime(year + (month == 12), month % 12 + 1, 1, tzinfo=timezone.utc).timestamp()
            if now - nxt > self.keep_days * 86400:
                try:
                    p.unlink()
                    removed += 1
                except OSError:
                    pass
        return removed


def verify(path: Path | str) -> tuple[bool, int, str]:
    """Check the hash chain of one log file. Returns (ok, lines checked, problem)."""
    prev = ""
    n = 0
    try:
        with open(path, encoding="utf-8") as f:
            for n, line in enumerate(f, 1):
                rec = json.loads(line)
                h = rec.pop("h", "")
                body = json.dumps(rec, ensure_ascii=False, sort_keys=True)
                if hashlib.sha256((prev + "\n" + body).encode("utf-8")).hexdigest() != h:
                    return False, n, f"line {n} was changed, or a line before it was removed"
                prev = h
    except (OSError, ValueError) as e:
        return False, n, str(e)
    return True, n, ""


class NullLog:
    """Used when no log is wanted (tests, tools)."""
    ok = True
    who = ""

    def event(self, kind: str, throttle_key=None, **fields) -> None:
        pass

    def expire(self, now=None) -> int:
        return 0


if __name__ == "__main__":          # IT: python -m lanchat.core.audit security-2026-12.log ...
    import sys
    bad = 0
    for name in sys.argv[1:]:
        ok, n, why = verify(name)
        print(f"{name}: {'OK' if ok else 'BROKEN'} ({n} lines){'' if ok else ' - ' + why}")
        bad += not ok
    sys.exit(1 if bad else 0)
