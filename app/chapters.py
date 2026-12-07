"""Offline smart-chapter detection.

Splits a meeting transcript into topic chapters using two signals:

1. **Long silences** between segments (>= SILENCE_BREAK_S seconds) mark a
   natural boundary.
2. **Lexical shift** inside a running window: when the content words of a
   window differ strongly from the running meeting vocabulary, that is a
   topic change.

Each chapter gets a 2-4 word title drawn from its own top keywords - we never
fabricate text, only reuse what was said. Timestamps let the UI jump to the
start of a chapter.
"""
from __future__ import annotations

import re
from collections import Counter

_WORD = re.compile(r"[\wऀ-ॿ]+", re.UNICODE)
_STOP = set("""
a an the and or but if then so to of in on at for with from by as is are was were be been being am
i you he she it we they me him her us them my your his its our their this that these those there here
do does did done will would can could should may might must shall not no yes ok okay just also very
really about into over than too only what which who whom when where why how all any some such more
most other own same up down out off again once now well like get got go going know think
hai hain tha thi the ho hoga hogi kar karo karna kiya ki ka ke ko se me mein par aur ya bhi to toh
nahi nahin na haan ji kya kyun kaise ye yeh wo woh is us inhe unhe hum tum aap main mai
है हैं था थी थे हो होगा कर करो करना किया की का के को से में पर और या भी तो नहीं ना हाँ जी क्या
guys everyone everybody people team meeting folks
""".split())

SILENCE_BREAK_S = 8.0           # a pause of 8+ s between segments breaks a chapter
MIN_CHAPTER_S = 30.0            # don't call anything shorter than 30 s a chapter
MAX_CHAPTERS = 10               # cap for the UI
LEX_SHIFT_WINDOW = 6            # number of segments in the comparison window
LEX_SHIFT_THRESHOLD = 0.75      # 1 - jaccard >= this = new chapter


def _tokens(text: str) -> list[str]:
    return [w for w in _WORD.findall((text or "").lower())
            if len(w) >= 3 and w not in _STOP and not w.isdigit()]


def _jaccard(a: set, b: set) -> float:
    if not a and not b:
        return 1.0
    u = len(a | b)
    if not u:
        return 1.0
    return len(a & b) / u


def _title_from_words(freq: Counter, max_words: int = 4) -> str:
    """Pick the 2-4 most informative words as a chapter title. Prefer nouns-ish
    words (len>=4, shows up more than once)."""
    if not freq:
        return "Discussion"
    # take words whose frequency is at least a quarter of the top word's count
    top = freq.most_common(max_words * 2)
    threshold = max(1, top[0][1] // 4)
    picks = [w for w, c in top if c >= threshold and len(w) >= 3][:max_words]
    if not picks:
        picks = [w for w, _ in top[:max_words]]
    # title case for English, pass-through for other scripts
    titled = [w.title() if w.isascii() else w for w in picks]
    text = " ".join(titled)
    # cosmetic - don't shout
    return text.strip()[:60] or "Discussion"


def _merge_runs(breaks: list[int], n: int) -> list[tuple[int, int]]:
    """Convert a sorted list of break indices (points BEFORE which to split)
    into [(start, end_exclusive)] segment slices."""
    starts = [0] + [b for b in breaks if 0 < b < n]
    starts = sorted(set(starts))
    out = []
    for i, s in enumerate(starts):
        e = starts[i + 1] if i + 1 < len(starts) else n
        out.append((s, e))
    return out


def detect_chapters(segments: list[dict], duration_s: float = 0.0) -> list[dict]:
    """Returns list of {start, end, title, keywords, word_count}. Empty for
    very short recordings or empty transcripts."""
    segs = segments or []
    if len(segs) < 3:
        return []
    duration_s = float(duration_s or (float(segs[-1].get("end") or 0.0)))
    if duration_s < MIN_CHAPTER_S * 1.5:
        return []

    # ---- pass 1: silence breaks
    breaks = set()
    for i in range(1, len(segs)):
        prev_end = float(segs[i - 1].get("end") or segs[i - 1].get("start") or 0.0)
        cur_start = float(segs[i].get("start") or prev_end)
        if cur_start - prev_end >= SILENCE_BREAK_S:
            breaks.add(i)

    # ---- pass 2: lexical shift (sliding window)
    window: list[set] = []
    accum: set = set()
    for i, s in enumerate(segs):
        toks = set(_tokens(s.get("text") or ""))
        window.append(toks)
        accum |= toks
        if len(window) > LEX_SHIFT_WINDOW:
            window.pop(0)
        if len(window) == LEX_SHIFT_WINDOW:
            recent = set().union(*window)
            older = accum - recent
            if older:
                # shift measured against everything older than the window
                shift = 1.0 - _jaccard(older, recent)
                if shift >= LEX_SHIFT_THRESHOLD and i not in breaks:
                    breaks.add(i)

    # ---- group segments into chapters
    slices = _merge_runs(sorted(breaks), len(segs))
    chapters: list[dict] = []
    for a, b in slices:
        if a >= b:
            continue
        start = float(segs[a].get("start") or 0.0)
        end = float(segs[b - 1].get("end") or segs[b - 1].get("start") or start)
        if end - start < MIN_CHAPTER_S and chapters:
            # too short - merge into the previous chapter
            prev = chapters[-1]
            prev["end"] = round(end, 1)
            prev["_slice"] = (prev["_slice"][0], b)
            continue
        chapters.append({"start": round(start, 1), "end": round(end, 1),
                         "title": "", "keywords": [], "word_count": 0,
                         "_slice": (a, b)})

    # ---- title each chapter from its own content
    for ch in chapters:
        a, b = ch.pop("_slice")
        freq: Counter = Counter()
        wc = 0
        for seg in segs[a:b]:
            toks = _tokens(seg.get("text") or "")
            freq.update(toks)
            wc += len(toks)
        ch["title"] = _title_from_words(freq)
        ch["keywords"] = [w for w, _c in freq.most_common(6)]
        ch["word_count"] = wc

    # ---- cap for the UI, keeping the longest chapters
    if len(chapters) > MAX_CHAPTERS:
        chapters.sort(key=lambda c: c["end"] - c["start"], reverse=True)
        chapters = chapters[:MAX_CHAPTERS]
        chapters.sort(key=lambda c: c["start"])

    return chapters
