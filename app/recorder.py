"""Secure live recorder - nothing unencrypted ever touches the disk.

                         +---------------- ffmpeg (verified copy) ----------------+
 camera -> CFR clock --> | stdin  : raw BGR frames  --\                            |
                         |                            >-- H.264 + AAC (denoised) --+--> stdout
 mic ----> feeder -----> | pipe   : s16le PCM       --/   in a Matroska stream     |      |
             |           +---------------------------------------------------------+      v
             '--> 16 kHz mono --> AES-GCM --> speech.mrv          AES-GCM chunks --> video.mrv

Timing
  * Video: a dedicated clock thread emits exactly `fps` frames per second of
    wall-clock time (duplicating the latest camera frame when the camera is
    slower), so the file plays at real speed.
  * Audio: every captured block carries its capture timestamp. The feeder
    keeps the number of samples written equal to elapsed wall-clock time
    (pads silence over dropouts, trims if the sound card runs fast), so audio
    stays in sync with the video for meetings of any length.
  * At stop, audio is padded/trimmed to exactly the video duration.
"""
from __future__ import annotations

import bisect
import logging
import queue
import subprocess
import threading
import time
from collections import deque

import cv2
import numpy as np

from . import audio_pipe
from .ffmpeg_util import LOCAL_ONLY, TrustedFFmpeg, video_codec_args
from .resample import StreamResampler
from .store import META, MeetingStore, SPEECH_SR, encode_thumb
from .security import crypto

log = logging.getLogger(__name__)

STALL_PAD_LAG = 0.5      # seconds behind wall-clock before silence is inserted
DRIFT_TOL = 0.08         # seconds of A/V drift tolerated before correcting
MAX_GAP = 5.0            # larger gaps (e.g. PC sleep) end the session


class SecureRecorder:
    def __init__(self, *, store: MeetingStore, ff: TrustedFFmpeg, settings, audio_engine,
                 frame_source, preroll, size, fps: int, trigger: str = "auto"):
        self.store = store
        self.ff = ff
        self.s = settings
        self.fps = int(fps)
        self.w, self.h = int(size[0]) // 2 * 2, int(size[1]) // 2 * 2
        self.frame_source = frame_source
        self.trigger = trigger
        self.encoder = ff.probe_encoders()
        self.failed: str | None = None
        self.frames = 0
        self.peak_people = 0
        self._people_sum = 0.0
        self._voice_sum = 0.0
        self._stats_n = 0
        self._thumbs: list[bytes] = []
        self._next_thumb = 3.0
        self._stderr = deque(maxlen=40)

        self.mid, self.dir = store.new_meeting()
        self.video_w = store.video_writer(self.mid)
        self.speech_w = None

        # ---- alignment origin = first pre-roll frame (or now)
        self._preroll = sorted(preroll or [], key=lambda x: x[0])
        self.t0 = self._preroll[0][0] if self._preroll else time.time()
        self.started_at = self.t0

        # ---- audio
        self.aud = audio_engine if (audio_engine is not None and getattr(audio_engine, "stream", None)) else None
        self._q: queue.Queue = queue.Queue(maxsize=6000)
        self.pipe = None
        if self.aud is not None:
            self.sr, self.ch = int(self.aud.sr), int(self.aud.channels)
            self.pipe = audio_pipe.create()
            self.speech_w = store.speech_writer(self.mid)
            self._resampler = StreamResampler(self.sr, SPEECH_SR)
        self._audio_target: int | None = None
        self._audio_written = 0

        # ---- ffmpeg
        self.proc = ff.popen(self._ffmpeg_args(), stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self._stop_video = threading.Event()
        self._stop_ts: float | None = None
        self._t_out = threading.Thread(target=self._pump_stdout, daemon=True, name="RecOut")
        self._t_err = threading.Thread(target=self._pump_stderr, daemon=True, name="RecErr")
        self._t_video = threading.Thread(target=self._video_clock, daemon=True, name="RecVideo")
        self._t_audio = threading.Thread(target=self._audio_feeder, daemon=True, name="RecAudio")
        self._t_out.start()
        self._t_err.start()
        if self.aud is not None:
            self.aud.attach_sink(self._q, include_preroll=True)
            self._t_audio.start()
        self._t_video.start()
        log.info("Recording %s started (encoder=%s, %dx%d@%d, audio=%s)",
                 self.mid, self.encoder, self.w, self.h, self.fps, self.aud is not None)

    # ------------------------------------------------------------ ffmpeg command
    def _ffmpeg_args(self) -> list[str]:
        a = LOCAL_ONLY + ["-thread_queue_size", "64", "-f", "rawvideo", "-pix_fmt", "bgr24",
                          "-s", f"{self.w}x{self.h}", "-r", str(self.fps), "-i", "pipe:0"]
        if self.aud is not None:
            a += LOCAL_ONLY + ["-thread_queue_size", "1024", "-f", "s16le", "-ar", str(self.sr),
                               "-ac", str(self.ch), "-i", self.pipe.path]
        a += ["-map", "0:v:0"] + (["-map", "1:a:0"] if self.aud is not None else [])
        a += video_codec_args(self.encoder, int(self.s["video_crf"]), self.fps,
                              str(self.s.get("live_preset", "veryfast")))
        if self.aud is not None:
            af = ["highpass=f=80"]
            if self.s["noise_reduction"]:
                nr = 6 + 14 * float(self.s["noise_reduction_strength"])
                af.append(f"afftdn=nr={nr:.1f}:nf=-35:tn=1")
            if self.s["loudness_normalize"]:
                # short window = ~150 ms latency. A long look-ahead window makes
                # ffmpeg hold back video while it waits for audio to interleave.
                af.append("dynaudnorm=f=100:g=3:p=0.9:m=8")
            a += ["-af", ",".join(af), "-c:a", "aac", "-b:a", str(self.s["audio_bitrate"])]
        # flush every packet + close a Matroska cluster at least every 2 s, so a
        # crash or power cut loses at most a few seconds of the meeting
        a += ["-max_muxing_queue_size", "2048", "-flush_packets", "1",
              "-f", "matroska", "-cluster_time_limit", "2000", "pipe:1"]
        return a

    # ------------------------------------------------------------ threads
    def _pump_stdout(self):
        try:
            for block in iter(lambda: self.proc.stdout.read1(1 << 16), b""):
                self.video_w.write(block)
        except Exception as e:
            self.failed = f"output error: {e}"
            log.exception("recorder output pump failed")

    def _pump_stderr(self):
        for line in iter(self.proc.stderr.readline, b""):
            txt = line.decode("utf-8", "replace").rstrip()
            if txt:
                self._stderr.append(txt)
                log.warning("ffmpeg: %s", txt[:300])

    def _write_frame(self, frame: np.ndarray) -> bool:
        if frame.shape[1] != self.w or frame.shape[0] != self.h:
            frame = cv2.resize(frame, (self.w, self.h), interpolation=cv2.INTER_AREA)
        try:
            self.proc.stdin.write(np.ascontiguousarray(frame).tobytes())
        except (BrokenPipeError, OSError, ValueError):
            if not self._stop_video.is_set():
                self.failed = "video encoder stopped: " + (" | ".join(self._stderr) or "no details")
            return False
        self.frames += 1
        t = self.frames / self.fps
        if t >= self._next_thumb:
            self._thumbs.append(encode_thumb(frame))
            self._next_thumb += 20.0
            if len(self._thumbs) > 120:
                self._thumbs = self._thumbs[::2]
        return True

    def _video_clock(self):
        blank = np.zeros((self.h, self.w, 3), np.uint8)
        last = blank
        # 1) pre-roll, resampled to constant frame rate
        if self._preroll:
            times = [t for t, _ in self._preroll]
            live_start = time.time()
            cache = {}
            while not self._stop_video.is_set():
                t = self.t0 + self.frames / self.fps
                if t >= live_start:
                    break
                i = max(0, bisect.bisect_right(times, t) - 1)
                if i not in cache:
                    img = cv2.imdecode(np.frombuffer(self._preroll[i][1], np.uint8), cv2.IMREAD_COLOR)
                    cache = {i: img if img is not None else last}
                last = cache[i]
                if not self._write_frame(last):
                    return
            self._preroll = []
        # 2) live, paced by the wall clock
        while not self._stop_video.is_set():
            due = self.t0 + self.frames / self.fps
            now = time.time()
            if due > now:
                time.sleep(min(due - now, 0.05))
                continue
            if now - due > MAX_GAP:
                self.failed = self.failed or "recording paused for too long (PC asleep?)"
                log.warning("recorder fell %.1fs behind - ending session", now - due)
                return
            frame = self.frame_source()
            if frame is not None:
                last = frame
            if not self._write_frame(last):
                return
        # 3) stop requested: if encoder back-pressure left us behind, top up to the
        #    stop instant so video length == wall-clock length == audio length
        if self._stop_ts is not None:
            target = int((self._stop_ts - self.t0) * self.fps)
            limit = self.frames + int(MAX_GAP * self.fps)
            while self.frames < min(target, limit):
                if not self._write_frame(last):
                    return

    def _audio_feeder(self):
        sr, ch = self.sr, self.ch
        try:
            self.pipe.accept(expected_pid=self.proc.pid)
        except Exception as e:
            self.failed = f"audio pipe: {e}"
            log.error("audio pipe failed: %s", e)
            self._drain_queue()
            return
        pipe_ok = True
        started = False

        def emit(arr: np.ndarray):
            nonlocal pipe_ok
            if self._audio_target is not None:
                room = self._audio_target - self._audio_written
                if room <= 0:
                    return
                arr = arr[:room]
            if pipe_ok:
                try:
                    self.pipe.write(np.ascontiguousarray(arr, dtype="<i2").tobytes())
                except (BrokenPipeError, OSError):
                    pipe_ok = False
            self._audio_written += len(arr)
            mono = arr.mean(axis=1) if arr.ndim == 2 and arr.shape[1] > 1 else arr.reshape(len(arr), -1)[:, 0]
            y = self._resampler.process(mono.astype(np.float32) / 32768.0)
            if y.size:
                self.speech_w.write((np.clip(y, -1.0, 1.0) * 32767).astype("<i2").tobytes())

        def silence(n: int):
            n = int(n)
            while n > 0:
                k = min(n, sr)
                emit(np.zeros((k, ch), np.int16))
                n -= k

        while True:
            try:
                item = self._q.get(timeout=0.25)
            except queue.Empty:
                if self._audio_target is not None:
                    break
                # microphone silent/unplugged: keep the audio track flowing so
                # ffmpeg never stalls waiting for it
                lag_target = (time.time() - STALL_PAD_LAG - self.t0) * sr
                if self._audio_written < lag_target:
                    silence(min(lag_target - self._audio_written, 2 * sr))
                    started = True
                continue
            if item is None:
                break
            ts, block = item
            block = np.asarray(block, dtype=np.int16).reshape(-1, ch)
            start = (ts - len(block) / sr - self.t0) * sr  # where this block belongs on the timeline
            if not started:
                started = True
                if start > 0:
                    silence(min(start, MAX_GAP * sr))
                elif start < 0:
                    block = block[int(-start):]
            else:
                drift = self._audio_written - start
                if drift > DRIFT_TOL * sr:
                    block = block[int(min(len(block), drift - 0.02 * sr)):]
                elif drift < -DRIFT_TOL * sr:
                    silence(min(-drift - 0.02 * sr, MAX_GAP * sr))
            if len(block):
                emit(block)
        # final length == video length
        if self._audio_target is not None and self._audio_written < self._audio_target:
            silence(min(self._audio_target - self._audio_written, 10 * sr))
        try:
            self.pipe.close()
        except Exception:
            pass

    def _drain_queue(self):
        while True:
            try:
                if self._q.get(timeout=0.5) is None:
                    return
            except queue.Empty:
                if self._audio_target is not None:
                    return

    # ------------------------------------------------------------ public
    def note_stats(self, people: int, voice: float):
        self.peak_people = max(self.peak_people, int(people))
        self._people_sum += people
        self._voice_sum += voice
        self._stats_n += 1

    @property
    def duration(self) -> float:
        return self.frames / self.fps

    def _stop_streams(self):
        self._stop_ts = time.time()
        self._stop_video.set()
        self._t_video.join(timeout=10)
        if self.aud is not None:
            self.aud.detach_sink()
            self._audio_target = int(round(self.frames / self.fps * self.sr))
            self._q.put(None)
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        if self.aud is not None:
            self._t_audio.join(timeout=30)
            if self._t_audio.is_alive():
                self.pipe.close()

    def finish(self) -> dict:
        self._stop_streams()
        try:
            self.proc.wait(timeout=180)
        except subprocess.TimeoutExpired:
            log.error("encoder did not finish in time - killing")
            self.proc.kill()
            self.proc.wait(timeout=10)
        self._t_out.join(timeout=60)
        self._t_err.join(timeout=5)
        for stream in (self.proc.stdout, self.proc.stderr):
            try:
                stream.close()
            except Exception:
                pass
        self.video_w.close()
        if self.speech_w:
            self.speech_w.close()
        if self.proc.returncode not in (0, None) and not self.failed:
            self.failed = "encoder exited with code %s: %s" % (self.proc.returncode, " | ".join(self._stderr))
        if self.failed and "encoder" in self.failed:
            self.ff.mark_encoder_broken()

        thumbs = self._thumbs or []
        if len(thumbs) > 3:
            thumbs = [thumbs[int(len(thumbs) * r)] for r in (0.1, 0.5, 0.9)]
        if thumbs:
            self.store.save_thumbs(self.mid, thumbs)
        sha, size = self.store.video_info(self.mid)
        n = max(1, self._stats_n)
        meta = {
            "id": self.mid, "started_at": self.started_at, "ended_at": self.started_at + self.duration,
            "duration": self.duration, "fps": self.fps, "width": self.w, "height": self.h,
            "encoder": self.encoder, "audio": self.aud is not None, "trigger": self.trigger,
            "peak_people": self.peak_people, "avg_people": self._people_sum / n,
            "voice_activity": self._voice_sum / n, "video_sha256": sha, "video_size": size,
            "status": "ready" if not self.failed else "partial", "note": self.failed or "",
            "root": str(self.store.root),
        }
        self.store.save_json(self.mid, META, meta)
        log.info("Recording %s finished: %.0fs, %.1f MB%s", self.mid, self.duration, size / 1e6,
                 f" ({self.failed})" if self.failed else "")
        return meta

    def discard(self):
        self._stop_video.set()
        if self.aud is not None:
            self.aud.detach_sink()
            self._audio_target = 0
            self._q.put(None)
        try:
            self.proc.kill()
        except Exception:
            pass
        for t in (self._t_video, self._t_audio, self._t_out):
            if t.is_alive():
                t.join(timeout=5)
        if self.pipe:
            self.pipe.close()
        self.video_w.abort()
        if self.speech_w:
            self.speech_w.abort()
        self.store.shred(self.mid)
        log.info("Recording %s discarded", self.mid)
