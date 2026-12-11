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

Integrity comes from the channel AEAD (every frame authenticated) plus the whole-file
SHA-256 from the offer. The per-chunk SHA-256 is set by the same sender in the same frame,
so it only catches local bugs, not attacks. A partial file on disk is NOT re-verified
chunk by chunk on resume; corruption there is caught by the final hash, after which the
download restarts (at most 3 times).

Received files are untrusted: names are sanitised (safe_name), types that run code get
".unsafe" appended, and every file is tagged with Mark-of-the-Web (Zone 3).
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import threading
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


_BAD = re.compile(r'[<>:"/\|?*\x00-\x1f\x7f]')
_RESERVED = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$", "CLOCK$",
             *(f"COM{i}" for i in "123456789¹²³"), *(f"LPT{i}" for i in "123456789¹²³")}
# Types that run code or make Windows contact another machine (NTLM leak) when opened
# or even when the folder is browsed. They are saved with ".unsafe" appended.
DANGEROUS_EXT = {
    ".exe", ".com", ".scr", ".pif", ".bat", ".cmd", ".ps1", ".psm1", ".psd1", ".vbs", ".vbe",
    ".js", ".jse", ".wsf", ".wsh", ".hta", ".msi", ".msp", ".mst", ".cpl", ".jar", ".reg",
    ".lnk", ".url", ".scf", ".library-ms", ".searchconnector-ms", ".search-ms", ".appref-ms",
    ".application", ".gadget", ".inf", ".ins", ".isp", ".msc", ".dll", ".sys", ".drv", ".ocx",
    ".chm", ".hlp", ".iso", ".img", ".vhd", ".vhdx", ".appx", ".msix", ".appxbundle",
    ".msixbundle", ".diagcab", ".settingcontent-ms", ".theme", ".themepack", ".xll", ".wll",
    ".docm", ".dotm", ".xlsm", ".xltm", ".xlam", ".pptm", ".potm", ".ppam", ".ppsm", ".sldm",
}
MAX_NAME_LEN = 150

# Office policy: only pictures, PDF and Word / Excel / PowerPoint can be shared.
# No macro-enabled types (.docm, .xlsm, .pptm ...), no SVG (can carry script).
# Each type must also START with the right bytes (see _MAGIC), so a renamed .exe
# is refused even if it is called "report.pdf".
_OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"   # old Office (.doc/.xls/.ppt)
_ZIP = b"PK\x03\x04"                         # Office Open XML (.docx/.xlsx/.pptx)
_MAGIC = {
    ".jpg": (b"\xff\xd8\xff",), ".jpeg": (b"\xff\xd8\xff",),
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".gif": (b"GIF87a", b"GIF89a"),
    ".bmp": (b"BM",),
    ".webp": (b"RIFF",),                     # + "WEBP" at offset 8, checked below
    ".tif": (b"II*\x00", b"MM\x00*"), ".tiff": (b"II*\x00", b"MM\x00*"),
    ".pdf": (b"%PDF-",),
    ".doc": (_OLE,), ".xls": (_OLE,), ".ppt": (_OLE,), ".pps": (_OLE,),
    ".docx": (_ZIP,), ".xlsx": (_ZIP,), ".pptx": (_ZIP,), ".ppsx": (_ZIP,),
}
ALLOWED_EXT = frozenset(_MAGIC)
ALLOWED_TEXT = "pictures (JPG, PNG, GIF, BMP, WEBP, TIFF), PDF, Word, Excel and PowerPoint"


class BlockedType(ValueError):
    """The file type is not on the office allowlist (or its content does not match)."""


def ext_of(name: str) -> str:
    return os.path.splitext(name if isinstance(name, str) else "")[1].lower()


def is_allowed(name: str) -> bool:
    return ext_of(name) in ALLOWED_EXT


def content_matches(path: Path | str, name: str) -> bool:
    """Do the first bytes of the file fit its extension?"""
    sigs = _MAGIC.get(ext_of(name))
    if not sigs:
        return False
    with open(path, "rb") as f:
        head = f.read(16)
    if not any(head.startswith(s) for s in sigs):
        return False
    if ext_of(name) == ".webp" and head[8:12] != b"WEBP":
        return False
    return True


def check_type(path: Path | str, name: str) -> None:
    if not is_allowed(name):
        raise BlockedType(f"Only {ALLOWED_TEXT} files can be shared.")
    if not content_matches(path, name):
        raise BlockedType(f"\"{name}\" is not really a {ext_of(name)[1:].upper()} file, so it was blocked.")


def safe_name(name: str) -> str:
    """A file name that cannot escape the downloads folder, hit a device name, hide its
    real extension (right-to-left override etc.) or run code by being opened."""
    name = name if isinstance(name, str) else ""
    name = name.replace("\\", "/").split("/")[-1]
    name = _BAD.sub("_", name)                 # before clean_name, which would turn < > into look-alikes
    name = P.clean_name(name, 1000).strip(" .")
    if not name:
        name = "file"
    stem = name.split(".")[0].rstrip(" ").upper()
    if stem in _RESERVED:
        name = "_" + name
    root, ext = os.path.splitext(name)
    if len(ext) > 20:                          # "a.bbbb...": not a real extension
        root, ext = name, ""
    if ext.lower() in DANGEROUS_EXT:
        ext += ".unsafe"
    root = root[:MAX_NAME_LEN - len(ext)].rstrip(" .") or "file"
    return root + ext


def is_dangerous(name: str) -> bool:
    return name.lower().endswith(".unsafe")


def unique_path(folder: Path, name: str) -> Path:
    """Reserve a free name atomically (O_EXCL), so nothing existing is ever overwritten."""
    root, ext = os.path.splitext(name)
    for i in range(10_000):
        p = folder / (name if i == 0 else f"{root} ({i}){ext}")
        try:
            fd = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            continue
        os.close(fd)
        return p
    raise OSError("no free file name")


def mark_of_the_web(path: Path, peer: str = "") -> None:
    """Tag a received file like a browser download (Zone 3 = Internet), so SmartScreen and
    Office Protected View treat it as untrusted. NTFS only; silently skipped elsewhere."""
    if os.name != "nt":
        return
    try:
        with open(str(path) + ":Zone.Identifier", "w", encoding="ascii") as f:
            f.write("[ZoneTransfer]\r\nZoneId=3\r\n")
            if peer:
                f.write(f"ReferrerUrl=lanchat://{peer}\r\n")
    except OSError:
        pass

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
    def __init__(self, offer: dict, partial_dir: Path, downloads: Path, key: str | None = None,
                 peer: str = "", strict: bool = False):
        """`key` names the partial file; the node passes a value bound to the sending
        peer, so two peers offering the same fid can never write into one file."""
        check_offer(offer)
        self.lock = threading.RLock()
        self.strict = strict            # office allowlist + content check before saving
        self.peer = peer
        self.finished = False
        self.offer = offer
        self.fid = offer["fid"]
        self.size = offer["size"]
        self.chunk = offer["chunk"]
        self.count = chunk_count(self.size, self.chunk)
        self.downloads = Path(downloads)
        self.part = Path(partial_dir) / f"{key or self.fid}.part"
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
        with self.lock:
            return self._accept(frame)

    def _accept(self, frame: dict) -> bool:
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
        """Verify the whole file and move it to the downloads folder (once)."""
        with self.lock:
            if self.finished:
                raise IntegrityError("already finished")
            dest = self._finish()
            self.finished = True
            return dest

    def _finish(self) -> Path:
        if not self.complete:
            raise IntegrityError("file is not complete")
        if sha256_file(self.part) != self.offer["sha256"]:
            self.part.unlink(missing_ok=True)
            raise IntegrityError("file failed the integrity check and was discarded")
        if self.strict:
            try:
                check_type(self.part, safe_name(self.offer["name"]))
            except BlockedType:
                self.part.unlink(missing_ok=True)
                raise
        self.downloads.mkdir(parents=True, exist_ok=True)
        dest = unique_path(self.downloads, safe_name(self.offer["name"]))   # reserved, empty
        try:
            os.replace(self.part, dest)
        except OSError:                     # downloads on another drive
            shutil.copyfile(self.part, dest)
            self.part.unlink(missing_ok=True)
        mark_of_the_web(dest, self.peer)
        return dest

    def discard(self):
        self.part.unlink(missing_ok=True)
