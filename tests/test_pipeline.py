"""End-to-end: live recording -> encrypted vault -> decrypt -> check A/V sync.
On Windows this also exercises the named audio pipe and the client-PID check."""
import os
import re
import secrets
import tempfile
import threading
import time
import unittest
from pathlib import Path

import numpy as np

from tests import TMP_ROOT
from app import ffmpeg_util
from app.config import Settings, recordings_dir_problem
from app.library import Library
from app.resample import StreamResampler
from app.recorder import SecureRecorder
from app.security import crypto
from app.store import META, SPEECH, SPEECH_SR, MeetingStore


class FakeSettings(dict):
    def get(self, k, d=None):
        return dict.get(self, k, d)


class FakeAudio:
    """Emulates AudioEngine: 30 ms blocks of a 440 Hz tone, real time."""

    def __init__(self, sr=48000, ch=1):
        self.sr, self.channels, self.stream = sr, ch, object()
        self._sink = None
        self._stop = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        n, k, nxt = int(self.sr * 0.03), 0, time.time()
        while not self._stop.is_set():
            nxt += 0.03
            time.sleep(max(0.0, nxt - time.time()))
            t = (np.arange(n) + k * n) / self.sr
            k += 1
            blk = (0.3 * np.sin(2 * np.pi * 440 * t) * 32767).astype(np.int16).reshape(-1, 1)
            if self._sink is not None:
                self._sink.put((time.time(), blk))

    def attach_sink(self, q, include_preroll=True):
        self._sink = q
        return time.time()

    def detach_sink(self):
        self._sink = None

    def close(self):
        self._stop.set()


def _stream_seconds(ff, path: Path, sel: str) -> float:
    r = ff.run(["-progress", "pipe:1", "-i", str(path), "-map", sel, "-f", "null", "-"], timeout=120)
    vals = re.findall(rb"out_time_us=(\d+)", r.stdout + r.stderr)
    return int(vals[-1]) / 1e6 if vals else 0.0


class PipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ff = ffmpeg_util.TrustedFFmpeg()
        if not cls.ff.prepare():
            raise unittest.SkipTest("ffmpeg not available")
        cls.kek = secrets.token_bytes(32)
        cls.root = Path(tempfile.mkdtemp(dir=TMP_ROOT))
        cls.store = MeetingStore(cls.root / "vault", cls.kek, cls.ff, cls.root / "tmp")

    def _record(self, seconds: float, with_audio=True):
        s = FakeSettings(video_crf=30, live_preset="ultrafast", noise_reduction=True,
                         noise_reduction_strength=0.85, loudness_normalize=True, audio_bitrate="96k")
        aud = FakeAudio() if with_audio else None
        i = [0]

        def frames():
            i[0] += 1
            f = np.zeros((240, 320, 3), np.uint8)
            f[:, (i[0] * 3) % 320] = 255
            return f
        rec = SecureRecorder(store=self.store, ff=self.ff, settings=s, audio_engine=aud,
                             frame_source=frames, preroll=[], size=(320, 240), fps=25, trigger="test")
        time.sleep(seconds)
        meta = rec.finish()
        if aud:
            aud.close()
        return meta

    def test_recording_is_encrypted_in_sync_and_verifiable(self):
        meta = self._record(5.0)
        self.assertEqual(meta["status"], "ready", meta.get("note"))
        self.assertAlmostEqual(meta["duration"], 5.0, delta=0.4)
        d = self.store.dir(meta["id"])
        for f in d.iterdir():
            raw = f.read_bytes()
            self.assertEqual(raw[:4], b"MRV1", f.name)
            self.assertNotIn(b"\x1a\x45\xdf\xa3", raw, f"plaintext Matroska in {f.name}")
        ok, why = self.store.verify(meta["id"], meta["video_sha256"])
        self.assertTrue(ok, why)
        mp4 = self.store.new_tmp_path(".mp4")
        self.store.decrypt_to_mp4(meta["id"], mp4)
        v = _stream_seconds(self.ff, mp4, "0:v:0")
        a = _stream_seconds(self.ff, mp4, "0:a:0")
        self.assertAlmostEqual(v, meta["duration"], delta=0.15)
        self.assertAlmostEqual(a, v, delta=0.25, msg=f"A/V out of sync: video {v:.2f}s audio {a:.2f}s")
        speech = b"".join(self.store.iter_file(meta["id"], SPEECH))
        self.assertAlmostEqual(len(speech) / 2 / SPEECH_SR, meta["duration"], delta=0.3)
        mp4.unlink()

    def test_video_only_recording(self):
        meta = self._record(2.0, with_audio=False)
        self.assertEqual(meta["status"], "ready", meta.get("note"))
        self.assertTrue(self.store.verify(meta["id"], meta["video_sha256"])[0])

    def test_tampered_recording_fails_verification(self):
        meta = self._record(1.5, with_audio=False)
        p = self.store.dir(meta["id"]) / "video.mrv"
        b = bytearray(p.read_bytes())
        b[len(b) // 2] ^= 0xFF
        p.write_bytes(bytes(b))
        ok, _ = self.store.verify(meta["id"], meta["video_sha256"])
        self.assertFalse(ok)

    def test_crash_recovery(self):
        meta = self._record(7.0, with_audio=False)   # > flush interval, so earlier blocks exist
        d = self.store.dir(meta["id"])
        (d / META).unlink()                              # as if the app died before finishing
        raw = (d / "video.mrv").read_bytes()
        (d / "video.mrv").write_bytes(raw[:-200])        # and the final block never landed
        self.assertIn(meta["id"], self.store.incomplete())
        rec = self.store.recover(meta["id"])
        self.assertGreater(rec["duration"], 0.5)
        self.assertTrue(self.store.verify(meta["id"], rec["video_sha256"])[0])

    def test_secure_delete(self):
        meta = self._record(1.0, with_audio=False)
        self.assertTrue(self.store.shred(meta["id"]))
        self.assertFalse(self.store.dir(meta["id"]).exists())


class LibraryAndSettingsTests(unittest.TestCase):
    def test_library_encrypted_and_searchable(self):
        d = Path(tempfile.mkdtemp(dir=TMP_ROOT))
        kek = secrets.token_bytes(32)
        lib = Library(d / "lib.mrdb", kek)
        lib.upsert({"id": "a" * 16, "started_at": time.time(), "duration": 60}, str(d))
        lib.set_transcript("a" * 16, "Quarterly budget review with Rajesh", "en")
        lib.set_notes("a" * 16, "confidential 100% sure_thing")
        raw = (d / "lib.mrdb").read_bytes()
        self.assertNotIn(b"budget", raw)
        lib2 = Library(d / "lib.mrdb", kek)
        self.assertEqual([m.id for m in lib2.search("BUDGET rajesh")], ["a" * 16])
        self.assertEqual(lib2.search("budget nobody"), [])
        self.assertEqual(len(lib2.search("100%")), 1)          # LIKE wildcards escaped
        self.assertEqual(len(lib2.search("sure_thing")), 1)
        with self.assertRaises(crypto.IntegrityError):
            crypto.read_encrypted_file(d / "lib.mrdb", secrets.token_bytes(32), "library")

    def test_settings_tamper_and_network_folders(self):
        d = Path(tempfile.mkdtemp(dir=TMP_ROOT))
        mac = lambda b: __import__("hmac").new(b"k" * 32, b, "sha256").hexdigest()
        s = Settings(d / "settings.json", mac_fn=mac)
        s.update({"auto_record": False})
        self.assertFalse(Settings(d / "settings.json", mac_fn=mac).get("auto_record"))
        txt = (d / "settings.json").read_text().replace('"auto_record": false', '"auto_record": true')
        (d / "settings.json").write_text(txt)
        s3 = Settings(d / "settings.json", mac_fn=mac)
        self.assertTrue(s3.tampered)
        self.assertIsNotNone(recordings_dir_problem(r"\\server\share\rec"))
        self.assertIsNotNone(recordings_dir_problem("//server/share"))
        with self.assertRaises(ValueError):
            s.update({"recordings_dir": r"\\server\share"})


class SummaryTests(unittest.TestCase):
    def test_summary_picks_informative_sentences(self):
        from app.summarize import summarize
        segs = [{"start": i * 5.0, "text": t} for i, t in enumerate([
            "Hello everyone, good morning.",
            "Today we review the quarterly budget for the Bokaro plant expansion.",
            "Um okay yeah so.",
            "The budget for the plant expansion must be approved by Friday.",
            "Rajesh will prepare the vendor list for the expansion budget.",
            "Thanks, see you all next week.",
            "हम बजट पर अगले हफ्ते फिर बात करेंगे और विस्तार योजना देखेंगे।",
        ])]
        r = summarize(segs, max_points=3)
        self.assertTrue(r["points"])
        self.assertIn("budget", r["keywords"])
        self.assertTrue(any("budget" in p["text"].lower() for p in r["points"]))
        self.assertEqual(summarize([])["points"], [])


class ResamplerTests(unittest.TestCase):
    def test_48k_to_16k_keeps_tone_and_length(self):
        sr = 48000
        t = np.arange(sr * 2) / sr
        x = np.sin(2 * np.pi * 1000 * t).astype(np.float32)
        r = StreamResampler(sr, 16000)
        y = np.concatenate([r.process(x[i:i + 1440]) for i in range(0, len(x), 1440)])
        self.assertAlmostEqual(len(y), 32000, delta=3)
        spec = np.abs(np.fft.rfft(y[2000:18000]))
        peak = np.argmax(spec) * 16000 / 16000
        self.assertAlmostEqual(peak, 1000, delta=5)


if __name__ == "__main__":
    unittest.main()
