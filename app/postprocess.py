"""Post-process raw session: denoise, mux, compress, thumbnail.

Runs in a background thread after a meeting ends so the UI stays responsive.
Produces a single .mp4 with clean audio and thumbnail frames for the library.
"""
from __future__ import annotations

import json
import logging
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

import cv2
import numpy as np

from . import ffmpeg_util

log = logging.getLogger(__name__)


class PostProcessor:
    def __init__(self, settings):
        self.s = settings
        self.queue = []
        self.busy = False
        self.current = None
        self._lock = threading.Lock()
        self._worker = threading.Thread(target=self._loop, daemon=True, name="PostProcessor")
        self._worker.start()

    def enqueue(self, session_meta: dict):
        with self._lock:
            self.queue.append(session_meta)

    def _loop(self):
        while True:
            with self._lock:
                if not self.queue:
                    self.busy = False
                    self.current = None
                else:
                    self.busy = True
                    self.current = self.queue.pop(0)
            if self.current:
                try:
                    self._process(self.current)
                except Exception:
                    log.exception("Post-processing failed for %s", self.current.get("dir"))
                self.current = None
            else:
                threading.Event().wait(2)

    def _process(self, meta: dict):
        raw = Path(meta["dir"]) / "raw"
        vid_raw = Path(meta["video_raw"])
        aud_raw = Path(meta["audio_raw"]) if meta.get("audio_raw") else None
        if not vid_raw.exists():
            log.warning("Raw video missing: %s", vid_raw)
            return
        log.info("Post-processing: %s", meta["dir"])
        final = Path(meta["dir"]) / "meeting.mp4"
        try:
            self._mux(vid_raw, aud_raw, meta["audio_offset"], final)
        except Exception as e:
            log.error("Mux failed: %s", e)
            return
        self._thumbnail(final, Path(meta["dir"]))
        if not self.s["keep_raw_files"]:
            try:
                shutil.rmtree(raw)
            except OSError:
                pass
        meta["final"] = str(final)
        (Path(meta["dir"]) / "session.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        log.info("Post-processing complete: %s", final)

    def _mux(self, vid: Path, aud: Path | None, offset: float, out: Path):
        """Merge video + audio with noise reduction, normalisation, and final encode."""
        exe = ffmpeg_util.ffmpeg_path()
        if not exe:
            raise RuntimeError("ffmpeg not found")

        # Build filter graph
        vf = []
        af = []

        # Video: no additional filters (already encoded in recorder)
        # Audio pipeline: denoise -> normalise
        if aud and aud.exists():
            if self.s["noise_reduction"]:
                # afftdn = adaptive FFT denoiser
                strength = float(self.s["noise_reduction_strength"])
                af.append(f"afftdn=nr={strength * 20}:nf=-25")
            if self.s["loudness_normalize"]:
                # EBU R128 loudness normalisation
                af.append("loudnorm=I=-16:TP=-1.5:LRA=11")

        # Input args
        args = ["-i", str(vid)]
        if aud and aud.exists():
            # apply audio offset (positive = audio starts after video)
            if abs(offset) > 0.01:
                args.extend(["-itsoffset", f"{offset:.3f}"])
            args.extend(["-i", str(aud)])

        # Map streams
        args.extend(["-map", "0:v:0"])
        if aud and aud.exists():
            args.extend(["-map", "1:a:0"])

        # Codec + filters
        args.extend(["-c:v", "libx264", "-preset", self.s["video_preset"],
                     "-crf", str(self.s["video_crf"]), "-pix_fmt", "yuv420p"])
        if vf:
            args.extend(["-vf", ",".join(vf)])

        if aud and aud.exists():
            args.extend(["-c:a", "aac", "-b:a", self.s["audio_bitrate"]])
            if af:
                args.extend(["-af", ",".join(af)])

        args.extend(["-movflags", "+faststart", str(out)])

        result = ffmpeg_util.run(args, timeout=3600)
        if result.returncode != 0:
            raise RuntimeError(f"ffmpeg mux failed: {result.stderr}")

    def _thumbnail(self, video: Path, out_dir: Path):
        """Extract 3 frames (start/mid/end) as thumbnails."""
        cap = cv2.VideoCapture(str(video))
        if not cap.isOpened():
            return
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        if total < 3:
            cap.release()
            return
        positions = [int(total * r) for r in (0.1, 0.5, 0.9)]
        thumbs = []
        for i, pos in enumerate(positions):
            cap.set(cv2.CAP_PROP_POS_FRAMES, pos)
            ok, frame = cap.read()
            if ok and frame is not None:
                h, w = frame.shape[:2]
                scale = 320 / w
                thumb = cv2.resize(frame, (320, int(h * scale)))
                p = out_dir / f"thumb_{i}.jpg"
                cv2.imwrite(str(p), thumb, [cv2.IMWRITE_JPEG_QUALITY, 85])
                thumbs.append(str(p))
        cap.release()
        # save thumb paths in session.json
        meta_path = out_dir / "session.json"
        if meta_path.exists():
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            meta["thumbnails"] = thumbs
            meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")


def compress_old_meeting(session_dir: Path, crf: int, max_height: int) -> bool:
    """Re-encode an old meeting to a smaller file (cleanup policy)."""
    final = session_dir / "meeting.mp4"
    if not final.exists():
        return False

    temp_out = session_dir / "meeting_compressed.mp4"
    try:
        args = ["-i", str(final),
                "-c:v", "libx264", "-preset", "fast", "-crf", str(crf),
                "-vf", f"scale=-2:'min({max_height},ih)'",
                "-c:a", "aac", "-b:a", "96k",
                "-movflags", "+faststart", str(temp_out)]
        result = ffmpeg_util.run(args, timeout=3600)
        if result.returncode != 0:
            log.error("Compression failed for %s: %s", session_dir, result.stderr)
            return False

        # replace original
        orig_size = final.stat().st_size
        new_size = temp_out.stat().st_size
        final.unlink()
        temp_out.rename(final)
        log.info("Compressed %s: %.1f MB -> %.1f MB", session_dir.name,
                 orig_size / 1e6, new_size / 1e6)
        return True
    except Exception as e:
        log.error("Compression error for %s: %s", session_dir, e)
        if temp_out.exists():
            temp_out.unlink()
        return False
