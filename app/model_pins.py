"""Model-file integrity verification.

tools/fetch_models.py writes `models/MODELS-SHA256.txt` at build time with a
line-per-file "<sha256>  <relative-path>" manifest.  That file is shipped
read-only inside the PyInstaller bundle alongside the models themselves.

At load time, Whisper (`faster-whisper`) and YuNet are passed a path we
pick via MODEL_DIRS = [BUNDLE_DIR / "models", DATA_DIR / "models"].  The
DATA_DIR copy is user-writable — malware under the same user could drop a
crafted `model.bin` that triggers a memory-safety bug in ctranslate2 or
onnxruntime.  Before handing a model path to those parsers we re-verify its
SHA-256 against the shipped manifest.  A mismatch is a load-time refusal.

The manifest itself is co-located with the models.  When the whole bundle
is mounted from a trusted (read-only) location, that's sufficient; when
BUNDLE_DIR is the user-writable DATA_DIR, the manifest is tied to the EXE
hash via tamper.TRUSTED_EXE_SHA256 (an attacker who swaps models under the
real EXE would also have to find a hash collision against that pin).
"""
from __future__ import annotations

import hashlib
import logging
import threading
from pathlib import Path

from .paths import MODEL_DIRS

log = logging.getLogger(__name__)

_MANIFEST_NAME = "MODELS-SHA256.txt"
_lock = threading.Lock()
_cache: dict[Path, dict[Path, str]] = {}


class ModelHashError(Exception):
    """Raised when a model file does not match its SHIPPED pinned hash."""


def _load_manifest(models_root: Path) -> dict[Path, str]:
    """Return {absolute_path: sha256_hex} for every file listed under models_root."""
    with _lock:
        if models_root in _cache:
            return _cache[models_root]
        out: dict[Path, str] = {}
        f = models_root / _MANIFEST_NAME
        try:
            text = f.read_text(encoding="ascii")
        except OSError:
            _cache[models_root] = out
            return out
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            # Each line: "<64 hex>  <path>"
            try:
                hexdigest, rel = line.split(None, 1)
            except ValueError:
                continue
            if len(hexdigest) != 64:
                continue
            # Only accept paths under models_root (no "..", no absolute).
            rel = rel.strip().strip('"')
            if ".." in Path(rel).parts or Path(rel).is_absolute():
                continue
            out[(models_root / rel).resolve()] = hexdigest.lower()
        _cache[models_root] = out
        return out


def pinned_hash(path: Path) -> str | None:
    """Return the pinned SHA-256 for `path` under the first MODEL_DIRS root
    that lists it, or None if the file is not pinned anywhere."""
    try:
        abs_path = Path(path).resolve()
    except OSError:
        return None
    for root in MODEL_DIRS:
        try:
            resolved_root = root.resolve()
        except OSError:
            continue
        pins = _load_manifest(resolved_root)
        if abs_path in pins:
            return pins[abs_path]
    return None


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fp:
        for block in iter(lambda: fp.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest().lower()


def verify_file(path: Path, *, required: bool = True) -> None:
    """Raise ModelHashError if the file's SHA-256 does not match the pin.

    `required=True`: missing pins also raise (safe default for production).
    `required=False`: missing pins are a warning (dev builds where the
                      manifest hasn't been generated yet).
    """
    want = pinned_hash(path)
    if want is None:
        msg = f"no pinned hash for {path} in MODELS-SHA256.txt"
        if required:
            raise ModelHashError(msg)
        log.warning(msg)
        return
    got = _file_sha256(Path(path))
    if got != want:
        raise ModelHashError(f"{path.name}: SHA-256 {got[:12]}… does not match pin {want[:12]}…")


def _is_bookkeeping_file(path: Path) -> bool:
    """Skip huggingface_hub-generated bookkeeping files that are not model
    inputs: they ship inside PyInstaller bundles alongside the real model
    weights but are not referenced by either ctranslate2 or onnxruntime,
    so pinning them would both break on every HF update and fail every
    properly-built release.
    """
    parts = {p.lower() for p in path.parts}
    if ".cache" in parts or ".huggingface" in parts:
        return True
    # Hidden files HF writes at the local_dir root (e.g. ".gitattributes").
    name = path.name.lower()
    if name.startswith(".") and name not in (".", ".."):
        return True
    # The manifest itself does not pin itself.
    if name == _MANIFEST_NAME.lower():
        return True
    return False


def verify_dir(dir_path: Path, *, required: bool = True) -> None:
    """Verify every file under `dir_path` that appears in a manifest.

    Files not present in any manifest raise iff required=True; this catches
    a case where an attacker drops an EXTRA file next to the pinned model
    files that the loader might pick up.

    Bookkeeping files produced by huggingface_hub (`.cache/*`,
    `.gitattributes`, …) are deliberately skipped — they are written as a
    side effect of snapshot_download and contain no executable content, so
    pinning them would merely make every frozen build fail with
    FileNotFoundError on startup.
    """
    dir_path = Path(dir_path)
    for p in sorted(dir_path.rglob("*")):
        if not p.is_file():
            continue
        if _is_bookkeeping_file(p):
            continue
        verify_file(p, required=required)


__all__ = ["ModelHashError", "pinned_hash", "verify_file", "verify_dir"]
