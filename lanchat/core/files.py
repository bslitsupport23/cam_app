"""Chunked, resumable, integrity-checked file transfer.

Sender
  * announces a file with file.offer {fid, name, size, sha256, chunk}
  * answers file.req {fid, idx, n} with up to n file.chunk frames

Receiver
  * appends verified chunks to <partial>/<fid>.part (only whole chunks count)
  * asks for the next window when the current one is done
  * after a crash / disconnect it resumes from the last whole chunk on disk
  * when all chunks are in, the SHA-256 of the whole file must match the offer,
    then the file is moved into the downloads folder

Each chunk carries its own SHA-256 (on top of the channel's AEAD), so a bad
chunk on disk or on the wire is detected and re-requested, never kept.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
from pathlib import Path

from . import protocol as P

CHUNK = 256 * 1024
WINDOW = 16                # chunks per request: 4 MiB in flight
MAX_FILE = 64 * 1024 ** 3  # 64 GiB sanity limit


class IntegrityError(Exception):
    pass


def sha256_file(path: Path | str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def chunk_count(size: int, chunk: int = CHUNK) -> int:
    return (size + chunk - 1) // chunk


_BAD = re.compile(r'[<>:"/\|?*\x00-\x1f]')
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
             *(f"LPT{i}" for i in range(1, 10))}


def safe_name(name: str) -> str:
    """A file name that cannot escape the downloads folder or hit a device name."""
    name = (name or "").replace("\\", "/").split("/")[-1]
    name = _BAD.sub("_", name).strip(" .")
    if not name:
        name = "file"
    stem = name.split(".")[0]
    if stem.upper() in _RESERVED:
        name = "_" + name
    if len(name) > 150:
        root, ext = os.path.splitext(name)
        name = root[:150 - len(ext)] + ext
    return name


def unique_path(folder: Path, name: str) -> Path:
    p = folder / name
    root, ext = os.path.splitext(name)
    i = 1
    while p.exists():
        p = folder / f"{root} ({i}){ext}"
        i += 1
    return p


# ---- sender ----------------------------------------------------------------

def make_offer(path: Path | str, msg_id: str, fid: str | None = None) -> dict:
    path = Path(path)
    size = path.stat().st_size
    if size > MAX_FILE:
        raise ValueError("file is too large")
    return {"t": P.FILE_OFFER, "id": msg_id, "fid": fid or P.new_id(), "name": safe_name(path.name),
            "size": size, "sha256": sha256_file(path), "chunk": CHUNK}


class OutgoingFile:
    def __init__(self, path: Path | str, offer: dict):
        self.path = Path(path)
        self.offer = offer
        self.count = chunk_count(offer["size"], offer["chunk"])

    def read_chunk(self, idx: int) -> bytes:
        if not 0 <= idx < self.count:
            raise IndexError("chunk index out of range")
        with open(self.path, "rb") as f:
            f.seek(idx * self.offer["chunk"])
            return f.read(self.offer["chunk"])

    def chunk_frames(self, idx: int, n: int):
        """Yield file.chunk frames for chunks idx .. idx+n-1 (clamped)."""
        n = max(1, min(int(n), WINDOW * 2))
        for i in range(max(0, idx), min(self.count, idx + n)):
            data = self.read_chunk(i)
            yield {"t": P.FILE_CHUNK, "fid": self.offer["fid"], "idx": i, "data": P.b64e(data),
                   "h": hashlib.sha256(data).hexdigest()}


# ---- receiver --------------------------------------------------------------

def check_offer(offer: dict) -> None:
    P.require(offer, id=str, fid=str, name=str, size=int, sha256=str, chunk=int)
    if not re.fullmatch(r"[0-9a-f]{32}", offer["fid"]):
        raise P.ProtocolError("bad file id")
    if not re.fullmatch(r"[0-9a-f]{64}", offer["sha256"]):
        raise P.ProtocolError("bad file hash")
    if not (0 <= offer["size"] <= MAX_FILE) or not (4096 <= offer["chunk"] <= 1024 * 1024):
        raise P.ProtocolError("bad file size")


class IncomingFile:
    def __init__(self, offer: dict, partial_dir: Path, downloads: Path):
        check_offer(offer)
        self.offer = offer
        self.fid = offer["fid"]
        self.size = offer["size"]
        self.chunk = offer["chunk"]
        self.count = chunk_count(self.size, self.chunk)
        self.downloads = Path(downloads)
        self.part = Path(partial_dir) / f"{self.fid}.part"
        self.part.parent.mkdir(parents=True, exist_ok=True)
        if not self.part.exists():
            self.part.touch()
        self._trim()

    def _trim(self):
        """Drop any partial chunk left by a crash: only whole, verified chunks count."""
        have = self.part.stat().st_size
        whole = min(self.size, (have // self.chunk) * self.chunk)
        if have == self.size:
            whole = have
        if whole != have:
            with open(self.part, "r+b") as f:
                f.truncate(whole)

    @property
    def received(self) -> int:
        return self.part.stat().st_size if self.part.exists() else 0

    def next_index(self) -> int:
        r = self.received
        return self.count if r >= self.size else r // self.chunk

    @property
    def complete(self) -> bool:
        return self.next_index() >= self.count

    def expected_len(self, idx: int) -> int:
        return min(self.chunk, self.size - idx * self.chunk)

    def request(self, n: int = WINDOW) -> dict:
        return {"t": P.FILE_REQ, "fid": self.fid, "idx": self.next_index(), "n": n}

    def accept_chunk(self, frame: dict) -> bool:
        """Append one chunk. Returns True if it was the next expected chunk and valid.

        A duplicate (already written) chunk is ignored; an out-of-order or corrupt
        chunk returns False, and the caller re-requests from next_index().
        """
        P.require(frame, idx=int, data=str, h=str)
        idx = frame["idx"]
        nxt = self.next_index()
        if idx < nxt:
            return True                         # duplicate after a resume: harmless
        if idx != nxt:
            return False
        data = P.b64d(frame["data"])
        if len(data) != self.expected_len(idx) or hashlib.sha256(data).hexdigest() != frame["h"]:
            return False
        with open(self.part, "ab") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        return True

    def finish(self) -> Path:
        """Verify the whole file and move it to the downloads folder."""
        if not self.complete:
            raise IntegrityError("file is not complete")
        if sha256_file(self.part) != self.offer["sha256"]:
            self.part.unlink(missing_ok=True)
            raise IntegrityError("file failed the integrity check and was discarded")
        self.downloads.mkdir(parents=True, exist_ok=True)
        dest = unique_path(self.downloads, safe_name(self.offer["name"]))
        shutil.move(str(self.part), str(dest))      # downloads may be on another drive
        return dest

    def discard(self):
        self.part.unlink(missing_ok=True)
