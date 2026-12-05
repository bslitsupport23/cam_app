"""Raw session recorder.

Video: constant-frame-rate H.264 encoded live through an ffmpeg pipe into .mkv
       (MKV stays playable even if the PC crashes mid-meeting). Falls back to
       OpenCV MJPG .avi when ffmpeg is not available.
Audio: lossless 16-bit WAV written from a queue by a background thread.
Both streams carry their wall-clock start time so post-processing can align them.
"""
from __future__ import annotations

import json
import logging
import os
import queue
import subprocess
import threading
import time
from pathlib import Path

import cv2
import numpy as np

from .ffmpeg_util import CREATE_NO_WINDOW, ffmpeg_path

log = logging.getLogger(__name__)

try:
    import soundfile as sf
except Exception:  # pragma: no cover
    sf = None


class VideoWriter:
    def __init__(self, path: Path, w: int, h: int, fps: int, crf: int = 20):
        self.w, self.h, self.fps = w, h, fps
        self.frames = 0
        self._q: queue.Queue = queue.Queue(maxsize=90)
        self.proc = None
        self.cv_writer = None
        exe = ffmpeg_path()
        if exe:
            self.path = path.with_suffix(".mkv")
            cmd = [exe, "-hide_banner", "-loglevel", "error", "-y",
                   "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}", "-r", str(fps), "-i", "-",
                   "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf), "-tune", "film",
                   "-pix_fmt", "yuv420p", "-g", str(fps * 2), str(self.path)]
            self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                         creationflags=CREATE_NO_WINDOW)
        else:
            self.path = path.with_suffix(".avi")
            self.cv_writer = cv2.VideoWriter(str(self.path), cv2.VideoWriter_fourcc(*"MJPG"), fps, (w, h))
        self._t = threading.Thread(target=self._loop, daemon=True, name="VideoWriter")
        self._t.start()

    def write(self, frame: np.ndarray):
        if frame.shape[1] != self.w or frame.shape[0] != self.h:
            frame = cv2.resize(frame, (self.w, self.h))
        try:
            self._q.put(frame, timeout=2.0)   # block rather than drop -> keeps CFR timeline exact
            self.frames += 1
        except queue.Full:
            log.warning("video writer stalled, frame dropped")

    def _loop(self):
        while True:
            f = self._q.get()
            if f is None:
                break
            try:
                if self.proc:
                    self.proc.stdin.write(f.tobytes())
                else:
                    self.cv_writer.write(f)
            except (BrokenPipeError, OSError) as e:
                log.error("video encoder pipe error: %s", e)
                break

    def close(self):
        self._q.put(None)
        self._t.join(timeout=30)
        if self.proc:
            try:
                self.proc.stdin.close()
            except OSError:
                pass
            try:
                self.proc.wait(timeout=120)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        if self.cv_writer:
            self.cv_writer.release()


class AudioWriter:
    def __init__(self, path: Path, sr: int, channels: int):
        self.path = path.with_suffix(".wav")
        self.q: queue.Queue = queue.Queue(maxsize=2000)
        self.samples = 0
        self._f = sf.SoundFile(str(self.path), "w", samplerate=sr, channels=channels, subtype="PCM_16") if sf else None
        self._t = threading.Thread(target=self._loop, daemon=True, name="AudioWriter")
        self._t.start()

    def _loop(self):
        while True:
            b = self.q.get()
            if b is None:
                break
            if self._f is not None:
                self._f.write(b)
                self.samples += len(b)

    def close(self):
        self.q.put(None)
        self._t.join(timeout=30)
        if self._f is not None:
            self._f.close()


class SessionRecorder:
    """One meeting = one SessionRecorder. Produces raw files in a session folder."""

    def __init__(self, base_dir: Path, w: int, h: int, fps: int, audio_engine, preroll_frames):
        self.started = time.time()
        stamp = time.strftime("%Y-%m-%d_%H-%M-%S", time.localtime(self.started))
        self.dir = base_dir / time.strftime("%Y", time.localtime(self.started)) / \
            time.strftime("%m-%B", time.localtime(self.started)) / f"Meeting_{stamp}"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.raw_dir = self.dir / "raw"
        self.raw_dir.mkdir(exist_ok=True)
        self.fps = fps
        self.stamp = stamp
        self.video = VideoWriter(self.raw_dir / "video", w, h, fps)
        self.audio = None
        self.audio_engine = audio_engine
        self.peak_people = 0
        self.people_sum = 0.0
        self.people_n = 0
        self.voice_sum = 0.0

        # pre-roll video frames (JPEG-compressed in RAM) -> first frames of the file
        self.video_start_ts = time.time()
        if preroll_frames:
            self.video_start_ts = preroll_frames[0][0]
            for _, jpg in preroll_frames:
                f = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)
                if f is not None:
                    self.video.write(f)
        self.audio_start_ts = None
        if audio_engine is not None and audio_engine.stream is not None and sf is not None:
            self.audio = AudioWriter(self.raw_dir / "audio", audio_engine.sr, audio_engine.channels)
            self.audio_start_ts = audio_engine.attach_sink(self.audio.q, include_preroll=True)
        log.info("Recording started -> %s", self.dir)

    def write(self, frame, people: int, voice_ratio: float):
        self.video.write(frame)
        self.peak_people = max(self.peak_people, people)
        self.people_sum += people
        self.voice_sum += voice_ratio
        self.people_n += 1

    @property
    def duration(self) -> float:
        return self.video.frames / self.fps

    def finish(self) -> dict:
        if self.audio_engine is not None:
            self.audio_engine.detach_sink()
        self.video.close()
        if self.audio:
            self.audio.close()
        meta = {
            "stamp": self.stamp,
            "dir": str(self.dir),
            "video_raw": str(self.video.path),
            "audio_raw": str(self.audio.path) if self.audio else None,
            "fps": self.fps,
            "started_at": self.video_start_ts,
            "ended_at": time.time(),
            "duration": self.duration,
            # positive offset = audio started after video
            "audio_offset": (self.audio_start_ts - self.video_start_ts) if self.audio_start_ts else 0.0,
            "peak_people": self.peak_people,
            "avg_people": self.people_sum / self.people_n if self.people_n else 0.0,
            "voice_activity": self.voice_sum / self.people_n if self.people_n else 0.0,
        }
        (self.raw_dir / "session.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        log.info("Recording finished (%.0fs)", self.duration)
        return meta

    def discard(self):
        import shutil
        try:
            shutil.rmtree(self.dir)
        except OSError:
            pass
