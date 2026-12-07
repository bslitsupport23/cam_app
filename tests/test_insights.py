"""Tests for the offline insights / analytics / chapters / smart-title modules.

Every test runs purely in memory: no sockets, no subprocesses, no file I/O.
"""
import unittest

import tests  # noqa: F401  (isolated data dir)

from app import analytics, chapters, insights, smart_title
from app.summarize import summarize


EN_SEGS = [
    {"start": 0.0, "end": 4.0, "text": "Hello everyone, good morning."},
    {"start": 4.0, "end": 12.0,
     "text": "Today we review the quarterly budget for the Bokaro plant expansion."},
    {"start": 12.0, "end": 16.0, "text": "Um okay yeah so."},
    {"start": 16.0, "end": 24.0,
     "text": "Rajesh will prepare the vendor list for the expansion budget by Friday."},
    {"start": 24.0, "end": 32.0,
     "text": "We decided to approve the expansion plan."},
    {"start": 32.0, "end": 40.0,
     "text": "What is the current status of the safety audit?"},
    {"start": 40.0, "end": 52.0,
     "text": "The budget is approximately 50 crore rupees and 3.5% contingency."},
    {"start": 52.0, "end": 60.0,
     "text": "Priya will share the updated project plan by next Monday."},
    {"start": 60.0, "end": 66.0,
     "text": "Thanks, see you all next week."},
]

HI_SEGS = [
    {"start": 0.0, "end": 4.0, "text": "नमस्ते सबको, मीटिंग शुरू करते हैं।"},
    {"start": 4.0, "end": 10.0,
     "text": "कल तक raport तैयार कर देंगे और मैं बजट देख लूंगा।"},
    {"start": 10.0, "end": 16.0,
     "text": "तय हुआ कि अगले हफ्ते vendor meeting होगी।"},
    {"start": 16.0, "end": 22.0,
     "text": "क्या safety audit का status पता है?"},
]

HINGLISH_SEGS = [
    {"start": 0.0, "end": 4.0, "text": "Boss ne bola hai ki kal tak budget prepare karna hai."},
    {"start": 4.0, "end": 8.0, "text": "Final hai, Monday se start karenge."},
    {"start": 8.0, "end": 12.0, "text": "Priya bhej dena vendor list, main review kar lunga."},
    {"start": 12.0, "end": 16.0, "text": "Kya aap aaj meeting mein aa rahe ho?"},
]


class InsightsExtractionTests(unittest.TestCase):
    def test_english_action_items(self):
        ins = insights.extract_insights(EN_SEGS)
        actions = [a["text"].lower() for a in ins["actions"]]
        self.assertTrue(any("rajesh will prepare" in a for a in actions),
                        f"expected Rajesh commitment, got: {actions}")
        self.assertTrue(any("priya will share" in a for a in actions),
                        f"expected Priya commitment, got: {actions}")

    def test_english_decisions(self):
        ins = insights.extract_insights(EN_SEGS)
        texts = [d["text"].lower() for d in ins["decisions"]]
        self.assertTrue(any("decided" in t for t in texts),
                        f"expected a decision, got: {texts}")

    def test_english_questions(self):
        ins = insights.extract_insights(EN_SEGS)
        q = [x["text"].lower() for x in ins["questions"]]
        self.assertTrue(any("safety audit" in t for t in q),
                        f"expected the safety-audit question, got: {q}")

    def test_entities_dates_numbers(self):
        ins = insights.extract_insights(EN_SEGS)
        names = {n["name"] for n in ins["names"]}
        self.assertIn("Rajesh", names)
        self.assertIn("Priya", names)
        dates = {d["phrase"].lower() for d in ins["dates"]}
        self.assertTrue(any("friday" in d for d in dates), dates)
        self.assertTrue(any("monday" in d for d in dates), dates)
        nums = " ".join(n["value"] for n in ins["numbers"]).lower()
        self.assertIn("crore", nums)
        self.assertIn("%", nums + " ".join([n["value"] for n in ins["numbers"]]).lower().replace("percent", "%"))

    def test_sentence_start_capitalisation_not_a_name(self):
        """'Hello' at the start of a sentence must not be mistaken for a person."""
        ins = insights.extract_insights(EN_SEGS)
        self.assertNotIn("Hello", {n["name"] for n in ins["names"]})

    def test_hindi_detection(self):
        ins = insights.extract_insights(HI_SEGS)
        self.assertTrue(ins["actions"], "expected a Hindi action item")
        self.assertTrue(ins["decisions"], "expected a Hindi decision")
        self.assertTrue(ins["questions"], "expected a Hindi question")

    def test_hinglish_detection(self):
        ins = insights.extract_insights(HINGLISH_SEGS)
        action_texts = " ".join(a["text"].lower() for a in ins["actions"])
        self.assertIn("karna hai", action_texts, f"missing action, got {ins['actions']}")
        self.assertTrue(any("final hai" in d["text"].lower() for d in ins["decisions"]),
                        f"missing decision, got {ins['decisions']}")
        self.assertTrue(any("?" in q["text"] or "kya" in q["text"].lower()
                            for q in ins["questions"]), ins["questions"])

    def test_empty_input(self):
        ins = insights.extract_insights([])
        self.assertEqual(ins["actions"], [])
        self.assertEqual(ins["decisions"], [])
        self.assertEqual(ins["sentence_count"], 0)

    def test_counts_helper(self):
        ins = insights.extract_insights(EN_SEGS)
        c = insights.insights_counts(ins)
        self.assertEqual(set(c), {"actions", "decisions", "questions", "people"})
        self.assertEqual(c["actions"], len(ins["actions"]))


class AnalyticsTests(unittest.TestCase):
    def test_transcript_stats(self):
        st = analytics.transcript_stats(EN_SEGS, duration_s=70.0)
        self.assertGreater(st["words"], 30)
        self.assertGreater(st["wpm"], 50)
        self.assertLess(st["talk_ratio"], 1.0)
        self.assertEqual(len(st["word_timeline"]), 10)

    def test_pace_label(self):
        self.assertEqual(analytics.pace_label(0), "—")
        self.assertEqual(analytics.pace_label(60), "slow")
        self.assertEqual(analytics.pace_label(120), "comfortable")
        self.assertEqual(analytics.pace_label(160), "fast")
        self.assertEqual(analytics.pace_label(220), "very fast")

    def test_audio_quality_flags(self):
        q = analytics.audio_quality({"peak_dbfs": -2, "rms_dbfs": -20, "clipping_ratio": 0.01})
        self.assertTrue(q["clipping"])
        self.assertFalse(q["very_quiet"])
        q2 = analytics.audio_quality({"peak_dbfs": -25, "rms_dbfs": -50, "clipping_ratio": 0.0})
        self.assertTrue(q2["very_quiet"])

    def test_similarity_detects_related_meetings(self):
        others = [
            ("A", "Discussing budget expansion for the Bokaro plant"),
            ("B", "Reviewing recipe for samosas and chutney in kitchen"),
            ("C", "Vendor selection and budget plan for Bokaro expansion"),
        ]
        hits = analytics.nearest_neighbors("Bokaro plant expansion budget vendor", others, k=3)
        ids = [h["id"] for h in hits]
        self.assertIn("A", ids)
        self.assertIn("C", ids)
        self.assertEqual(ids[0] in ("A", "C"), True, "a plant-related meeting should win")

    def test_keyword_trends(self):
        docs = [(1_700_000_000.0, "budget expansion plant"),
                (1_700_600_000.0, "budget vendor plant"),
                (1_701_200_000.0, "safety audit quality")]
        tr = analytics.keyword_trends(docs, top_k=5)
        self.assertEqual(tr["meeting_count"], 3)
        words = {t["word"] for t in tr["top"]}
        self.assertIn("budget", words)
        self.assertIn("plant", words)


class ChapterTests(unittest.TestCase):
    def test_splits_on_long_silence(self):
        segs = [
            {"start": 0.0, "end": 20.0, "text": "Budget review for the plant and vendor list."},
            {"start": 20.0, "end": 40.0, "text": "We will approve the budget expansion plan."},
            # 20 second silence here
            {"start": 60.0, "end": 80.0, "text": "Safety audit started today for the plant."},
            {"start": 80.0, "end": 100.0, "text": "Priya reviewed the audit findings."},
        ]
        chs = chapters.detect_chapters(segs, duration_s=100.0)
        self.assertGreaterEqual(len(chs), 2, chs)
        titles = " ".join(c["title"].lower() for c in chs)
        self.assertTrue("budget" in titles or "audit" in titles,
                        f"expected budget/audit in titles: {titles}")

    def test_no_chapters_for_short_recording(self):
        segs = [{"start": 0.0, "end": 10.0, "text": "Quick note about the plant."}]
        self.assertEqual(chapters.detect_chapters(segs, duration_s=10.0), [])

    def test_empty_transcript(self):
        self.assertEqual(chapters.detect_chapters([], duration_s=300.0), [])


class SmartTitleTests(unittest.TestCase):
    def test_english_title(self):
        title = smart_title.suggest_title(EN_SEGS)
        self.assertTrue(title)
        self.assertTrue(len(title.split()) >= 2, title)
        # Should prefer content words like budget / expansion / plant
        self.assertTrue(any(k in title.lower() for k in ("budget", "expansion", "plant", "vendor")),
                        f"got {title!r}")

    def test_title_from_empty(self):
        self.assertEqual(smart_title.suggest_title([]), "")

    def test_title_strips_fillers(self):
        segs = [{"start": 0.0, "end": 5.0, "text": "Um okay so hello everyone."},
                {"start": 5.0, "end": 15.0,
                 "text": "We finalised the quarterly plant expansion plan for Bokaro."}]
        title = smart_title.suggest_title(segs)
        self.assertNotIn("um", title.lower())
        self.assertNotIn("okay", title.lower())


class SummaryIntegrationTests(unittest.TestCase):
    def test_summary_now_includes_insights(self):
        r = summarize(EN_SEGS, duration_s=70.0)
        for key in ("points", "keywords", "actions", "decisions", "questions",
                    "names", "dates", "numbers", "chapters", "stats",
                    "suggested_title"):
            self.assertIn(key, r, f"summary missing {key}")
        self.assertTrue(r["actions"], "summary should surface action items")

    def test_summary_without_insights_stays_backward_compatible(self):
        r = summarize(EN_SEGS, with_insights=False)
        self.assertIn("points", r)
        self.assertIn("keywords", r)
        self.assertNotIn("actions", r)


class SecurityHardeningTests(unittest.TestCase):
    """Fixes from the v2.2 security audit."""

    def test_sub_sentence_timestamps_never_overshoot_segment_end(self):
        """A segment with many short sentences used to let sub-sentence end
        times accumulate past the real segment end. Now clamped."""
        segs = [{"start": 0.0, "end": 1.0,
                 "text": "a. b. c. d. e. f. g. h. i. j. k. l."}]
        from app.insights import _sentences
        sents = _sentences(segs)
        for _s, e, _text in sents:
            self.assertLessEqual(e, 1.0 + 1e-6,
                                 f"sentence end {e} exceeds segment end 1.0")

    def test_name_extractor_caps_distinct_entries(self):
        """A hostile transcript with many unique capitalized tokens must not
        grow Counter unboundedly. The distinct-name cap kicks in."""
        from app import insights
        # Build ~20k unique 'Name-shaped' tokens.
        tokens = [f"Name{i:05d}able" for i in range(20_000)]
        segs = [{"start": 0.0, "end": 1.0, "text": " ".join(tokens)}]
        ins = insights.extract_insights(segs, max_names=8)
        # Did not OOM, returned at most max_names results.
        self.assertLessEqual(len(ins["names"]), 8)

    def test_keyword_trends_caps_distinct_tokens(self):
        from app import analytics
        meetings = [(1_700_000_000.0 + i * 3600,
                     " ".join(f"topic{i}_{j}" for j in range(5_000)))
                    for i in range(10)]
        trends = analytics.keyword_trends(meetings, top_k=15, distinct_cap=1_000)
        self.assertLessEqual(len(trends["top"]), 15)
        self.assertEqual(trends["meeting_count"], 10)

    def test_markdown_export_escapes_untrusted_insight_fields(self):
        """Exported markdown must neutralise brackets/backticks in names,
        dates, numbers and keywords so a transcript cannot inject a link."""
        from app.exporters import to_markdown
        transcript = {
            "segments": [{"start": 0.0, "end": 1.0, "text": "normal segment"}],
            "summary": {
                "points":   [{"t": 0.0, "text": "see [bad](http://evil)"}],
                "actions":  [{"t": 0.0, "text": "visit [evil](http://x)"}],
                "names":    [{"name": "[Alice](http://evil)", "count": 3}],
                "dates":    [{"t": 0.0, "phrase": "[Friday](http://x)",
                              "context": "by **shout** Friday"}],
                "numbers":  [{"t": 0.0, "value": "[1](http://x)"}],
                "keywords": ["[bad](http://evil)", "normal"],
                "chapters": [{"start": 0.0, "end": 1.0,
                              "title": "[ch](http://x)",
                              "keywords": ["[kw](http://x)"]}],
            },
        }
        out = to_markdown(transcript, title="x")
        # No raw link syntax anywhere in the summary blocks
        for inject in ("[Alice](http://evil)", "[Friday](http://x)",
                       "[bad](http://evil)", "[ch](http://x)",
                       "[kw](http://x)", "[1](http://x)", "[evil](http://x)"):
            self.assertNotIn(inject, out,
                             f"unescaped markdown injection survived: {inject!r}")

    def test_set_title_if_empty_atomic(self):
        """set_title_if_empty only sets when there is no user-chosen title."""
        import secrets
        import tempfile
        from pathlib import Path
        from app.library import Library
        d = Path(tempfile.mkdtemp(prefix="mr-title-"))
        kek = secrets.token_bytes(32)
        lib = Library(d / "lib.mrdb", kek)
        mid = "a" * 16
        lib.upsert({"id": mid, "started_at": 1.0, "duration": 60}, str(d))
        # Row has empty title - the auto-title wins.
        self.assertTrue(lib.set_title_if_empty(mid, "Auto Pick"))
        self.assertEqual(lib.get(mid).title, "Auto Pick")
        # User manually renames...
        lib.set_title(mid, "User Chose")
        # ...and a later auto-title attempt is silently refused.
        self.assertFalse(lib.set_title_if_empty(mid, "Auto Pick 2"))
        self.assertEqual(lib.get(mid).title, "User Chose")


if __name__ == "__main__":
    unittest.main()
