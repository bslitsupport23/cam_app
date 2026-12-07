"""Transcription language lock, garbage filter and re-transcribe from the video."""
import secrets
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from tests import TMP_ROOT
from tests import test_pipeline as tp   # module import: keeps its tests from being collected twice
from app.library import Library
from app.store import SPEECH, SPEECH_SR, TRANSCRIPT
from app.transcribe import Transcriber


class _NullAudit:
    def append(self, *a, **k):
        pass


class _FakeModel:
    """Pretends Whisper mis-detects Hindi as Czech (the reported bug)."""

    def __init__(self, probs):
        self.probs = probs
        self.used_languages = []

    def detect_language(self, audio):
        best = max(self.probs, key=self.probs.get)
        return best, self.probs[best], list(self.probs.items())

    def transcribe(self, audio, language=None, **kw):
        self.used_languages.append(language)
        good = SimpleNamespace(start=1.0, end=3.0, text=" नमस्ते, आज बजट पर बात करेंगे।",
                               no_speech_prob=0.05, avg_logprob=-0.3, compression_ratio=1.2)
        junk = SimpleNamespace(start=4.0, end=5.0, text=" Вега давай", no_speech_prob=0.9,
                               avg_logprob=-1.5, compression_ratio=1.0)
        return iter([good, junk]), SimpleNamespace(language=language)


class LanguageLockTests(unittest.TestCase):
    def _t(self, probs, setting="auto"):
        t = Transcriber(tp.FakeSettings(whisper_language=setting), None, None, _NullAudit())
        t._model = _FakeModel(probs)
        return t

    def test_czech_guess_becomes_hindi(self):
        t = self._t({"cs": 0.55, "hi": 0.25, "ru": 0.1, "en": 0.05})
        self.assertEqual(t._pick_language(np.zeros(16000, np.float32)), "hi")

    def test_urdu_counts_as_hindi(self):
        t = self._t({"ur": 0.4, "hi": 0.2, "en": 0.35})
        self.assertEqual(t._pick_language(np.zeros(16000, np.float32)), "hi")

    def test_english_still_detected(self):
        t = self._t({"en": 0.8, "hi": 0.1})
        self.assertEqual(t._pick_language(np.zeros(16000, np.float32)), "en")

    def test_garbage_filter(self):
        segs, _ = _FakeModel({}).transcribe(None)
        kept = [s.text for s in segs if Transcriber._good(s)]
        self.assertEqual(len(kept), 1)
        self.assertIn("बजट", kept[0])


class RetranscribeTests(unittest.TestCase):
    def test_retranscribe_from_video_after_speech_track_was_shredded(self):
        tp.PipelineTests.setUpClass()
        pt = tp.PipelineTests()
        meta = pt._record(3.0)
        store = tp.PipelineTests.store
        (store.dir(meta["id"]) / SPEECH).unlink()            # speech track already gone
        pcm = b"".join(store.iter_audio16k(meta["id"]))
        self.assertAlmostEqual(len(pcm) / 2 / SPEECH_SR, meta["duration"], delta=0.4)

        lib = Library(Path(tempfile.mkdtemp(dir=TMP_ROOT)) / "l.mrdb", secrets.token_bytes(32))
        lib.upsert(meta, str(store.root))
        s = tp.FakeSettings(whisper_language="auto", whisper_model="small", transcribe=True,
                         transcribe_translate_to_english=False, keep_speech_track=False)
        t = Transcriber(s, store, lib, _NullAudit())
        t._model = _FakeModel({"cs": 0.6, "hi": 0.3})
        t._model_name = "small"
        t._load = lambda: None
        t._process(meta["id"], "auto")
        doc = store.load_json(meta["id"], TRANSCRIPT)
        self.assertEqual(doc["language"], "hi")
        self.assertEqual(t._model.used_languages, ["hi"])
        self.assertNotIn("Вега", doc["full_text"])
        self.assertIn("बजट", lib.get(meta["id"]).transcript_text)


if __name__ == "__main__":
    unittest.main()
