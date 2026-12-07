"""Smart recording controls: speaker detection, speaker framing, voice counting,
schedule and pause."""
import time
import unittest
from unittest import mock

import numpy as np

import tests  # noqa: F401  (isolated data dir)
from app import detection
from app.framing import AutoFramer
from app.session_manager import SessionManager
from app.voices import VoiceCounter


class S(dict):
    def get(self, k, d=None):
        return dict.get(self, k, d)

    def __getitem__(self, k):
        return dict.get(self, k)


BASE = S(framing_mode="speaker", framing_max_zoom=2.5, framing_smoothness=1.0, auto_record=True,
         schedule_enabled=False, schedule_days="Mon,Tue,Wed,Thu,Fri", schedule_start="09:00",
         schedule_end="18:00", min_people=1, require_voice=False, voice_ratio_threshold=0.15,
         min_voices=1)


class _FixedFaces:
    name = "test"

    def __init__(self, boxes):
        self.boxes = boxes

    def detect(self, bgr):
        return self.boxes


class SpeakerDetectionTests(unittest.TestCase):
    def test_talking_face_is_found(self):
        det = detection.Detector(camera=None, settings=S(detector="opencv"))
        a, b = (100, 100, 120, 120), (400, 100, 120, 120)
        det.backend = _FixedFaces([a, b])
        rng = np.random.default_rng(0)
        base = np.full((480, 640, 3), 90, np.uint8)
        for i in range(12):
            f = base.copy()
            # only face A's mouth area changes between frames
            f[180:215, 125:195] = rng.integers(0, 255, (35, 70, 3), dtype=np.uint8)
            det._step(f)
        st = det.get()
        self.assertEqual(len(st.boxes), 2)
        self.assertIsNotNone(st.speaker)
        self.assertLess(abs(st.speaker[0] - a[0]), 15)

    def test_head_movement_is_not_talking(self):
        det = detection.Detector(camera=None, settings=S(detector="opencv"))
        a = (100, 100, 120, 120)
        det.backend = _FixedFaces([a])
        rng = np.random.default_rng(1)
        for i in range(12):
            f = np.full((480, 640, 3), 90, np.uint8)
            f[100:220, 100:220] = rng.integers(0, 255, (120, 120, 3), dtype=np.uint8)  # whole face changes
            det._step(f)
        self.assertIsNone(det.get().speaker)


class SpeakerFramingTests(unittest.TestCase):
    def test_zooms_on_speaker_and_holds(self):
        fr = AutoFramer(BASE)
        frame = np.zeros((720, 1280, 3), np.uint8)
        a, b = (150, 200, 100, 100), (1000, 200, 100, 100)
        t = [1000.0]
        with mock.patch("app.framing.time.time", side_effect=lambda: t[0]):
            fr.apply(frame, [a, b], speaker=a, voice=True)
            self.assertEqual(fr.mode_now, "speaker")
            self.assertLess(fr._cur[0], 640)                    # crop centred on the left person
            t[0] += 1.0
            fr.apply(frame, [a, b], speaker=b, voice=True)        # new speaker too soon -> hold
            self.assertLess(fr._cur[0], 640)
            t[0] += 2.0
            fr.apply(frame, [a, b], speaker=b, voice=True)        # after hold time -> switch
            self.assertGreater(fr._target[0], 640)
            t[0] += 5.0
            fr.apply(frame, [a, b], speaker=None, voice=False)    # silence -> group view
            self.assertEqual(fr.mode_now, "group")

    def test_group_mode_ignores_speaker(self):
        fr = AutoFramer(S(BASE, framing_mode="group"))
        fr.apply(np.zeros((720, 1280, 3), np.uint8), [(150, 200, 100, 100), (1000, 200, 100, 100)],
                 speaker=(150, 200, 100, 100), voice=True)
        self.assertEqual(fr.mode_now, "group")


class VoiceCounterTests(unittest.TestCase):
    @staticmethod
    def _voice(f0, formants, secs):
        sr = 16000
        t = np.arange(int(sr * secs)) / sr
        ph = 2 * np.pi * np.cumsum(f0 * (1 + 0.03 * np.sin(2 * np.pi * 5 * t))) / sr
        x = sum((1 / k) * np.sin(k * ph) * sum(np.exp(-((k * f0 - F) / 180) ** 2) for F in formants)
                for k in range(1, 30))
        return (x / np.max(np.abs(x)) * 0.3).astype(np.float32)

    def _count(self, clips):
        vc = VoiceCounter()
        for c in clips:
            for i in range(0, len(c), 480):
                vc.feed(c[i:i + 480], True)
        return vc.count

    def test_one_vs_two_voices(self):
        m = lambda s: self._voice(115, [600, 1200, 2500], s)
        f = lambda s: self._voice(215, [800, 1700, 2900], s)
        self.assertEqual(self._count([m(12)]), 1)
        self.assertEqual(self._count([m(3), f(3), m(3), f(3)]), 2)
        self.assertEqual(self._count([np.zeros(16000 * 4, np.float32)]), 0)


class ScheduleAndPauseTests(unittest.TestCase):
    def _sm(self, **over):
        return SessionManager(None, None, None, S(BASE, **over), None, None, None)

    def test_schedule_window(self):
        sm = self._sm(schedule_enabled=True)
        wed_10 = time.mktime((2026, 12, 9, 10, 0, 0, 0, 0, -1))   # Wednesday
        wed_20 = time.mktime((2026, 12, 9, 20, 0, 0, 0, 0, -1))
        sun_10 = time.mktime((2026, 12, 13, 10, 0, 0, 0, 0, -1))  # Sunday
        self.assertTrue(sm.in_schedule(wed_10))
        self.assertFalse(sm.in_schedule(wed_20))
        self.assertFalse(sm.in_schedule(sun_10))
        night = self._sm(schedule_enabled=True, schedule_start="22:00", schedule_end="06:00",
                         schedule_days="Mon,Tue,Wed,Thu,Fri,Sat,Sun")
        self.assertTrue(night.in_schedule(time.mktime((2026, 12, 9, 23, 0, 0, 0, 0, -1))))
        self.assertFalse(night.in_schedule(time.mktime((2026, 12, 9, 12, 0, 0, 0, 0, -1))))

    def test_pause_blocks_auto_record(self):
        sm = self._sm()
        self.assertTrue(sm._is_active(2, 0.5))
        sm.pause(600)
        self.assertTrue(sm.paused)
        self.assertFalse(sm._is_active(2, 0.5))
        self.assertIn("paused", sm.blocked_reason())
        sm.pause(None)
        self.assertTrue(sm._is_active(2, 0.5))

    def test_default_ignores_one_person_alone(self):
        from app.config import DEFAULTS
        sm = self._sm(min_people=DEFAULTS["min_people"])
        self.assertFalse(sm._is_active(1, 0.9))      # one person talking alone: no recording
        self.assertTrue(sm._is_active(2, 0.9))

    def test_min_people(self):
        sm = self._sm(min_people=2)
        self.assertFalse(sm._is_active(1, 0.5))
        self.assertTrue(sm._is_active(2, 0.5))


if __name__ == "__main__":
    unittest.main()
