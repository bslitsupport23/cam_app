"""Encrypted meeting store (the "vault" folder).

Layout - folder names are random ids, so even the meeting dates are not
visible to someone browsing the disk:

    <recordings dir>/
        .mrvault                  marker (vault fingerprint)
        3fa9c0d1e2b4a6f8/
            video.mrv             encrypted Matroska (H.264 + AAC, denoised)
            speech.mrv            encrypted 16 kHz mono PCM (for transcription,
                                  shredded once the transcript exists)
            meta.mrv              encrypted JSON metadata
            transcript.mrv        encrypted JSON transcript
            thumb0..2.mrv         encrypted JPEG thumbnails

Every file's encryption label includes the meeting id, so files cannot be
moved between meetings without failing authentication.
Plaintext only ever exists (a) in RAM, (b) in the app's private tmp folder
while a recording is being played in the app (shredded afterwards), or (c)
where the user explicitly exports.
"""
from __future__ import annotations

import json
import logging
import os
import re
import secrets
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable, Iterable, Iterator

import cv2
import numpy as np

from .ffmpeg_util import LOCAL_ONLY, TrustedFFmpeg, video_codec_args
from .security import crypto, shred

log = logging.getLogger(__name__)

VIDEO, SPEECH, META, TRANSCRIPT = "video.mrv", "speech.mrv", "meta.mrv", "transcript.mrv"
_ID_RE = re.compile(r"^[0-9a-f]{16}$")
SPEECH_SR = 16000


def valid_id(mid: str) -> bool:
    return bool(_ID_RE.match(mid or ""))


def kind(name: str, mid: str) -> str:
    return f"{name}:{mid}"


class StoreError(Exception):
    pass


class MeetingStore:
    MARKER_NAME = ".mrvault"

    def __init__(self, root: Path, kek: bytes, ff: TrustedFFmpeg, tmp_dir: Path,
                 fingerprint: str = "", mac_fn=None):
        self.root = Path(root)
        self.kek = kek
        self.ff = ff
        self.tmp_dir = Path(tmp_dir)
        self.fingerprint = fingerprint
        self._mac_fn = mac_fn  # callable(bytes) -> hex str (vault.manifest_mac)
        # Set BEFORE the marker is written so callers (AppState) can read
        # it and emit a tamper audit event before any legitimate overwrite.
        self.marker_tamper: str | None = None
        self.root.mkdir(parents=True, exist_ok=True)
        self._write_marker()

    # ------------------------------------------------------------- marker
    def _marker_body(self, fingerprint: str) -> str:
        return f"MeetingRecorder encrypted vault\nfingerprint {fingerprint}\n"

    def _write_marker(self) -> None:
        marker = self.root / self.MARKER_NAME
        body = self._marker_body(self.fingerprint)
        expected_mac = ""
        if self._mac_fn is not None:
            try:
                expected_mac = self._mac_fn(body.encode("ascii"))
            except Exception:
                expected_mac = ""
        # Before overwriting, compare what is ON DISK to what we are about
        # to write.  If an attacker rewrote .mrvault to point at a foreign
        # fingerprint (or forged a MAC without the manifest key), surface
        # the fact to the caller via self.marker_tamper so the audit log
        # fires — otherwise the legitimate rewrite silently destroys the
        # forensic evidence.
        try:
            existing = marker.read_text(encoding="ascii", errors="ignore")
        except OSError:
            existing = ""
        if existing:
            import hmac as _hmac
            got_fp, got_mac = "", ""
            for line in existing.splitlines():
                line = line.strip()
                if line.startswith("fingerprint "):
                    got_fp = line[len("fingerprint "):].strip()
                elif line.startswith("mac "):
                    got_mac = line[len("mac "):].strip()
            if got_fp:
                if got_fp != self.fingerprint:
                    self.marker_tamper = (
                        f".mrvault fingerprint was {got_fp!r} on disk but the "
                        f"opened vault is {self.fingerprint!r}")
                elif expected_mac and got_mac and not _hmac.compare_digest(got_mac, expected_mac):
                    self.marker_tamper = (
                        ".mrvault MAC does not verify under this vault's manifest "
                        "key (marker was edited or signed with a different key)")
                elif expected_mac and not got_mac:
                    # Legacy unsigned marker from a pre-fix release; upgrade
                    # silently (no tamper event).
                    pass
        # Write (or overwrite) so an unsigned legacy marker gets upgraded in
        # place the first time this vault opens on this binary.  The MAC is
        # over the first two lines; subsequent lines after "mac " are
        # ignored by the verifier.
        payload = body + f"mac {expected_mac}\n"
        try:
            marker.write_text(payload, encoding="ascii")
        except OSError:
            log.exception("could not write .mrvault marker")

    @classmethod
    def read_marker(cls, root: Path) -> tuple[str, str] | None:
        """Return (fingerprint, mac) read from the marker file, or None if the
        marker is missing / malformed.  Callers must verify the MAC themselves
        — the raw mac bytes are returned alongside so the HMAC key stays here.
        """
        p = Path(root) / cls.MARKER_NAME
        try:
            text = p.read_text(encoding="ascii", errors="ignore")
        except OSError:
            return None
        fp = ""
        mac = ""
        for line in text.splitlines():
            line = line.strip()
            if line.startswith("fingerprint "):
                fp = line[len("fingerprint "):].strip()
            elif line.startswith("mac "):
                mac = line[len("mac "):].strip()
        if not fp:
            return None
        return fp, mac

    @staticmethod
    def marker_body_for(fingerprint: str) -> bytes:
        """The exact bytes MAC'd into the marker — exposed so callers can
        compute HMAC(manifest_key, body) and compare to the stored MAC
        without owning a MeetingStore instance (needed before the store is
        fully wired, e.g. at recovery-key confirm time)."""
        return f"MeetingRecorder encrypted vault\nfingerprint {fingerprint}\n".encode("ascii")

    # ------------------------------------------------------------- paths
    def dir(self, mid: str, root: Path | str | None = None) -> Path:
        if not valid_id(mid):
            raise StoreError(f"invalid meeting id {mid!r}")
        return Path(root or self.root) / mid

    def new_meeting(self) -> tuple[str, Path]:
        for _ in range(10):
            mid = secrets.token_hex(8)
            d = self.root / mid
            try:
                d.mkdir(parents=False, exist_ok=False)
                return mid, d
            except FileExistsError:
                continue
        raise StoreError("could not allocate a meeting id")

    def list_ids(self, root: Path | None = None) -> list[str]:
        r = Path(root or self.root)
        if not r.exists():
            return []
        return sorted(p.name for p in r.iterdir() if p.is_dir() and valid_id(p.name))

    def incomplete(self, root: Path | None = None) -> list[str]:
        """Meetings with a video but no metadata = the app/PC crashed while recording."""
        out = []
        for mid in self.list_ids(root):
            d = self.dir(mid, root)
            if (d / VIDEO).exists() and not (d / META).exists():
                out.append(mid)
        return out

    # ------------------------------------------------------------- small encrypted docs
    def save_json(self, mid: str, name: str, obj, root=None):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        crypto.write_encrypted_file(self.dir(mid, root) / name, self.kek, data, kind(name, mid))

    def load_json(self, mid: str, name: str, root=None):
        p = self.dir(mid, root) / name
        if not p.exists():
            return None
        return json.loads(crypto.read_encrypted_file(p, self.kek, kind(name, mid)).decode("utf-8"))

    def save_thumbs(self, mid: str, jpegs: list[bytes], root=None):
        for i, jpg in enumerate(jpegs[:3]):
            name = f"thumb{i}.mrv"
            crypto.write_encrypted_file(self.dir(mid, root) / name, self.kek, jpg, kind(name, mid))

    def load_thumb(self, mid: str, i: int = 1, root=None) -> bytes | None:
        for idx in (i, 0, 2):
            name = f"thumb{idx}.mrv"
            p = self.dir(mid, root) / name
            if p.exists():
                try:
                    return crypto.read_encrypted_file(p, self.kek, kind(name, mid))
                except crypto.IntegrityError as e:
                    log.warning("thumbnail failed verification: %s", e)
                    return None
        return None

    # ------------------------------------------------------------- streams
    def video_writer(self, mid: str, root=None) -> crypto.EncryptedWriter:
        return crypto.EncryptedWriter(self.dir(mid, root) / VIDEO, self.kek, kind(VIDEO, mid))

    def speech_writer(self, mid: str, root=None) -> crypto.EncryptedWriter:
        return crypto.EncryptedWriter(self.dir(mid, root) / SPEECH, self.kek, kind(SPEECH, mid))

    def iter_file(self, mid: str, name: str, root=None, allow_truncated=False) -> Iterator[bytes]:
        r = crypto.EncryptedReader(self.dir(mid, root) / name, self.kek, kind(name, mid))
        return r.chunks(allow_truncated=allow_truncated)

    def has(self, mid: str, name: str, root=None) -> bool:
        return (self.dir(mid, root) / name).exists()

    def video_info(self, mid: str, root=None) -> tuple[str, int]:
        p = self.dir(mid, root) / VIDEO
        return crypto.file_sha256(p), p.stat().st_size

    def size(self, mid: str, root=None) -> int:
        d = self.dir(mid, root)
        return sum(f.stat().st_size for f in d.iterdir() if f.is_file()) if d.exists() else 0

    # ------------------------------------------------------------- integrity
    def verify(self, mid: str, expected_sha: str | None, root=None) -> tuple[bool, str]:
        d = self.dir(mid, root)
        if not (d / VIDEO).exists():
            return False, "video file is missing"
        if expected_sha:
            sha, _ = self.video_info(mid, root)
            if sha != expected_sha:
                return False, "video file changed since it was recorded (SHA-256 mismatch)"
        try:
            for _ in self.iter_file(mid, VIDEO, root):
                pass
            for name in (META, TRANSCRIPT, "thumb0.mrv", "thumb1.mrv", "thumb2.mrv", SPEECH):
                if (d / name).exists():
                    for _ in self.iter_file(mid, name, root):
                        pass
        except crypto.IntegrityError as e:
            return False, str(e)
        return True, "verified"

    # ------------------------------------------------------------- ffmpeg helpers
    def _run_ffmpeg(self, in_args: list[str], out_args: list[str], feed: Iterable[bytes] | None,
                    on_stdout: Callable[[bytes], None] | None = None, timeout: float = 6 * 3600) -> str:
        proc = self.ff.popen(in_args + out_args,
                             stdin=subprocess.PIPE if feed is not None else subprocess.DEVNULL,
                             stdout=subprocess.PIPE if on_stdout else subprocess.DEVNULL,
                             stderr=subprocess.PIPE)
        err: list[bytes] = []
        t_err = threading.Thread(target=lambda: err.append(proc.stderr.read()), daemon=True)
        t_err.start()
        t_out = None
        if on_stdout:
            def _pump():
                for block in iter(lambda: proc.stdout.read1(1 << 16), b""):
                    on_stdout(block)
            t_out = threading.Thread(target=_pump, daemon=True)
            t_out.start()
        feed_error = None
        if feed is not None:
            try:
                for block in feed:
                    proc.stdin.write(block)
            except (BrokenPipeError, OSError):
                pass
            except Exception as e:  # IntegrityError while decrypting
                feed_error = e
                proc.kill()
            finally:
                try:
                    proc.stdin.close()
                except OSError:
                    pass
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            raise StoreError("ffmpeg timed out")
        if t_out:
            t_out.join()
        t_err.join(timeout=5)
        for stream in (proc.stdout, proc.stderr):
            if stream:
                stream.close()
        stderr = b"".join(err).decode("utf-8", "replace")
        if feed_error:
            raise feed_error
        if proc.returncode != 0:
            raise StoreError(f"ffmpeg failed ({proc.returncode}): {stderr.strip()[-400:]}")
        return stderr

    def decrypt_to_mp4(self, mid: str, out_path: Path, root=None):
        """Decrypt + remux (no re-encode) to a normal MP4 that any player opens."""
        out_path = Path(out_path)
        self._run_ffmpeg(LOCAL_ONLY + ["-f", "matroska", "-i", "pipe:0"],
                         ["-map", "0", "-c", "copy", "-movflags", "+faststart", "-y", str(out_path)],
                         self.iter_file(mid, VIDEO, root))

    def iter_audio16k(self, mid: str, root=None):
        """Decrypt the video and stream its audio as 16 kHz mono s16le PCM
        (RAM only - used to re-transcribe after the speech track was shredded)."""
        proc = self.ff.popen(LOCAL_ONLY + ["-f", "matroska", "-i", "pipe:0", "-map", "0:a:0",
                                           "-ac", "1", "-ar", str(SPEECH_SR), "-f", "s16le", "pipe:1"],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        err: list = []

        def feed():
            try:
                for block in self.iter_file(mid, VIDEO, root):
                    proc.stdin.write(block)
            except (BrokenPipeError, OSError):
                pass
            except Exception as e:
                err.append(e)
                proc.kill()
            finally:
                try:
                    proc.stdin.close()
                except OSError:
                    pass
        t = threading.Thread(target=feed, daemon=True, name="AudioDecode")
        t.start()
        try:
            for chunk in iter(lambda: proc.stdout.read1(1 << 16), b""):
                yield chunk
        finally:
            proc.stdout.close()
            proc.wait(timeout=60)
            t.join(timeout=10)
        if err:
            raise err[0]

    def new_tmp_path(self, suffix=".mp4") -> Path:
        self.tmp_dir.mkdir(parents=True, exist_ok=True)
        return self.tmp_dir / f"{secrets.token_hex(12)}{suffix}"

    def probe_duration(self, mid: str, root=None, allow_truncated=False) -> float:
        stderr = self._run_ffmpeg(
            ["-progress", "pipe:2"] + LOCAL_ONLY + ["-f", "matroska", "-i", "pipe:0"],
            ["-map", "0:v:0?", "-c", "copy", "-f", "null", "-"],
            self.iter_file(mid, VIDEO, root, allow_truncated=allow_truncated))
        vals = re.findall(r"out_time_us=(\d+)", stderr)
        return int(vals[-1]) / 1e6 if vals else 0.0

    def _reencrypt(self, mid: str, name: str, root=None):
        """Rewrite a crash-truncated file as a clean, properly terminated one."""
        d = self.dir(mid, root)
        src = d / name
        tmp = d / (name + ".clean")
        w = crypto.EncryptedWriter(tmp, self.kek, kind(name, mid))
        try:
            for block in self.iter_file(mid, name, root, allow_truncated=True):
                w.write(block)
            w.close()
        except Exception:
            w.abort()
            shred.shred_file(tmp)
            raise
        old = d / (name + ".old")
        os.replace(src, old)
        os.replace(tmp, src)
        shred.shred_file(old)

    def recover(self, mid: str, root=None) -> dict:
        d = self.dir(mid, root)
        if not any(True for _ in self.iter_file(mid, VIDEO, root, allow_truncated=True)):
            raise StoreError("nothing recoverable (the recording stopped within its first seconds)")
        self._reencrypt(mid, VIDEO, root)
        if (d / SPEECH).exists():
            self._reencrypt(mid, SPEECH, root)
        duration = self.probe_duration(mid, root)
        sha, size = self.video_info(mid, root)
        started = (d / VIDEO).stat().st_mtime - duration
        meta = {"id": mid, "started_at": started, "ended_at": started + duration,
                "duration": duration, "status": "recovered", "trigger": "unknown",
                "peak_people": 0, "video_sha256": sha, "video_size": size}
        self.save_json(mid, META, meta, root)
        return meta

    def compress(self, mid: str, crf: int, max_height: int, root=None) -> tuple[str, int]:
        d = self.dir(mid, root)
        tmp = d / (VIDEO + ".small")
        w = crypto.EncryptedWriter(tmp, self.kek, kind(VIDEO, mid))
        try:
            self._run_ffmpeg(LOCAL_ONLY + ["-f", "matroska", "-i", "pipe:0"],
                             ["-map", "0:v:0", "-map", "0:a?",
                              "-vf", f"scale=-2:'min({int(max_height)},ih)'"]
                             + video_codec_args("libx264", crf, 15, "medium")
                             + ["-c:a", "aac", "-b:a", "96k", "-f", "matroska", "pipe:1"],
                             self.iter_file(mid, VIDEO, root), on_stdout=w.write)
            w.close()
        except Exception:
            w.abort()
            shred.shred_file(tmp)
            raise
        old = d / (VIDEO + ".old")
        os.replace(d / VIDEO, old)
        os.replace(tmp, d / VIDEO)
        shred.shred_file(old)
        return self.video_info(mid, root)

    def shred(self, mid: str, root=None) -> bool:
        return shred.shred_tree(self.dir(mid, root))

    # ------------------------------------------------------------- legacy (v1, unencrypted)
    def find_legacy(self, folders: list[Path]) -> list[Path]:
        found = []
        for base in folders:
            base = Path(base)
            if not base.exists():
                continue
            for d in base.rglob("Meeting_*"):
                if d.is_dir() and any((d / n).exists() for n in
                                      ("meeting.mp4", "raw/video.mkv", "raw/video.avi", "video.mkv")):
                    found.append(d)
        return sorted(set(found))

    def migrate_legacy(self, folder: Path) -> dict:
        folder = Path(folder)
        video = next((folder / n for n in ("meeting.mp4", "raw/video.mkv", "raw/video.avi", "video.mkv")
                      if (folder / n).exists()), None)
        if video is None:
            raise StoreError("no video in legacy folder")
        audio = next((folder / n for n in ("raw/audio.wav", "audio.wav") if (folder / n).exists()), None)
        if video.name == "meeting.mp4":
            audio = None
        old = {}
        for n in ("session.json", "raw/session.json"):
            if (folder / n).exists():
                try:
                    old = json.loads((folder / n).read_text(encoding="utf-8"))
                except ValueError:
                    pass
        thumbs = _grab_thumbs(video)
        mid, d = self.new_meeting()
        w = self.video_writer(mid)
        try:
            in_args = LOCAL_ONLY + ["-i", str(video)]
            if audio:
                in_args += LOCAL_ONLY + ["-i", str(audio)]
            out = ["-map", "0:v:0"] + (["-map", "1:a:0"] if audio else ["-map", "0:a?"])
            out += video_codec_args("libx264", 23, 30, "veryfast")
            out += ["-c:a", "aac", "-b:a", "128k", "-f", "matroska", "pipe:1"]
            self._run_ffmpeg(in_args, out, None, on_stdout=w.write)
            w.close()
        except Exception:
            w.abort()
            shred.shred_tree(d)
            raise
        duration = self.probe_duration(mid)
        started = float(old.get("started_at") or _stamp_from_name(folder.name) or video.stat().st_mtime)
        sha, size = self.video_info(mid)
        meta = {"id": mid, "started_at": started, "ended_at": started + duration, "duration": duration,
                "status": "imported", "trigger": "legacy", "peak_people": int(old.get("peak_people", 0)),
                "video_sha256": sha, "video_size": size}
        self.save_json(mid, META, meta)
        if thumbs:
            self.save_thumbs(mid, thumbs)
        tr = folder / "transcript.json"
        if tr.exists():
            try:
                self.save_json(mid, TRANSCRIPT, json.loads(tr.read_text(encoding="utf-8")))
                meta["transcript_imported"] = True
            except ValueError:
                pass
        shred.shred_tree(folder)
        return meta


def _stamp_from_name(name: str) -> float | None:
    m = re.search(r"(\d{4}-\d{2}-\d{2})_(\d{2}-\d{2}-\d{2})", name)
    if not m:
        return None
    try:
        return time.mktime(time.strptime(f"{m.group(1)} {m.group(2)}", "%Y-%m-%d %H-%M-%S"))
    except ValueError:
        return None


def _grab_thumbs(video: Path) -> list[bytes]:
    cap = cv2.VideoCapture(str(video))
    out = []
    try:
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        for r in (0.1, 0.5, 0.9):
            if total > 0:
                cap.set(cv2.CAP_PROP_POS_FRAMES, int(total * r))
            ok, frame = cap.read()
            if ok and frame is not None:
                out.append(encode_thumb(frame))
    finally:
        cap.release()
    return out


def encode_thumb(frame: np.ndarray, width: int = 480) -> bytes:
    h, w = frame.shape[:2]
    small = cv2.resize(frame, (width, max(1, int(h * width / w))), interpolation=cv2.INTER_AREA)
    ok, jpg = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 82])
    return jpg.tobytes() if ok else b""
