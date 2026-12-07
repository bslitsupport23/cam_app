"""Offline meeting analytics.

Computes talk / silence / pace / engagement scores from transcript segments,
and provides a pure-Python TF-IDF cosine similarity for "related meetings".

Nothing here needs any AI service. Pure math + stdlib. All inputs come from
transcripts already decrypted in RAM.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from typing import Iterable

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
""".split())


# --------------------------------------------------------------------------- per-meeting

def transcript_stats(segments: list[dict], duration_s: float) -> dict:
    """Pace, silence, segment count, engagement (0..1) for one transcript."""
    segs = segments or []
    duration_s = max(0.1, float(duration_s or 0))
    speaking = 0.0
    words = 0
    long_pauses = 0
    char_total = 0
    last_end = 0.0
    hist: list[int] = [0] * 10          # words per decile of the meeting
    for seg in segs:
        start = float(seg.get("start") or 0.0)
        end = float(seg.get("end") or start)
        text = (seg.get("text") or "").strip()
        if end < start:
            end = start
        gap = max(0.0, start - last_end)
        if gap >= 8.0:
            long_pauses += 1
        last_end = end
        speaking += max(0.0, end - start)
        w = len(_WORD.findall(text))
        words += w
        char_total += len(text)
        idx = min(9, max(0, int((start / duration_s) * 10)))
        hist[idx] += w

    talk_ratio = min(1.0, speaking / duration_s)
    silence_ratio = max(0.0, 1.0 - talk_ratio)
    wpm = (words / (speaking / 60.0)) if speaking > 2 else 0.0
    # engagement: closer to 1.0 when talk is dense and words are spread across the meeting
    present = sum(1 for n in hist if n > 2)
    spread = present / len(hist) if hist else 0.0
    density = min(1.0, (wpm / 140.0))   # 140 wpm is comfortable English conversation
    engagement = round(0.5 * density + 0.5 * spread, 2)
    return {
        "duration_s": round(duration_s, 1),
        "talk_s": round(speaking, 1),
        "talk_ratio": round(talk_ratio, 2),
        "silence_ratio": round(silence_ratio, 2),
        "words": words,
        "wpm": round(wpm, 1),
        "segments": len(segs),
        "long_pauses": long_pauses,
        "engagement": engagement,
        "word_timeline": hist,            # 10 buckets, words per decile
    }


def pace_label(wpm: float) -> str:
    if wpm <= 0:
        return "—"
    if wpm < 90:
        return "slow"
    if wpm < 140:
        return "comfortable"
    if wpm < 180:
        return "fast"
    return "very fast"


# --------------------------------------------------------------------------- audio quality

def audio_quality(stats: dict | None) -> dict:
    """Interpret recorder audio stats (if the recorder wrote any) into a human-
    readable snapshot. Any field may be missing; we just surface what is there."""
    stats = stats or {}
    out = {
        "rms_db": None,
        "peak_db": None,
        "clipping": False,
        "very_quiet": False,
        "notes": [],
    }
    peak = stats.get("peak_dbfs")
    rms = stats.get("rms_dbfs")
    clip = float(stats.get("clipping_ratio") or 0.0)
    if peak is not None:
        out["peak_db"] = float(peak)
    if rms is not None:
        out["rms_db"] = float(rms)
    if clip > 0.002:
        out["clipping"] = True
        out["notes"].append(f"{clip * 100:.1f}% of samples clipped")
    if rms is not None and rms < -42:
        out["very_quiet"] = True
        out["notes"].append(f"audio was quiet (RMS {rms:.0f} dBFS)")
    if peak is not None and peak < -12:
        out["notes"].append(f"low peak level (peak {peak:.0f} dBFS)")
    return out


# --------------------------------------------------------------------------- TF-IDF similarity

def _tokens(text: str) -> list[str]:
    return [w for w in _WORD.findall((text or "").lower())
            if len(w) >= 3 and w not in _STOP and not w.isdigit()]


def _tf(text: str) -> Counter:
    return Counter(_tokens(text))


def _idf(docs: list[Counter]) -> dict:
    n = max(1, len(docs))
    df: Counter = Counter()
    for d in docs:
        for term in d:
            df[term] += 1
    return {t: math.log((1 + n) / (1 + v)) + 1.0 for t, v in df.items()}


def _tfidf_vector(tf: Counter, idf: dict) -> dict:
    v = {t: (1 + math.log(c)) * idf.get(t, 1.0) for t, c in tf.items() if t in idf}
    norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
    return {t: x / norm for t, x in v.items()}


def _cosine(a: dict, b: dict) -> float:
    if len(a) > len(b):
        a, b = b, a
    return sum(w * b.get(t, 0.0) for t, w in a.items())


def similarity_matrix(texts: list[str]) -> list[list[float]]:
    """Dense NxN cosine-similarity matrix of meeting transcripts. N is tiny
    (a library of a few hundred meetings), so dense is fine."""
    docs = [_tf(t) for t in texts]
    idf = _idf(docs)
    vecs = [_tfidf_vector(d, idf) for d in docs]
    n = len(vecs)
    return [[_cosine(vecs[i], vecs[j]) if i != j else 1.0 for j in range(n)] for i in range(n)]


def nearest_neighbors(target_text: str, others: list[tuple[str, str]], k: int = 5) -> list[dict]:
    """Return the k meetings most similar to `target_text`.

    others: list of (identifier, text). Returns [{id, score}] sorted by score
    (highest first). IDs with no words in common with the target are dropped.
    """
    docs = [_tf(t) for _id, t in others] + [_tf(target_text)]
    idf = _idf(docs)
    tgt = _tfidf_vector(_tf(target_text), idf)
    if not tgt:
        return []
    scored = []
    for (oid, text), tf in zip(others, docs[:-1]):
        v = _tfidf_vector(tf, idf)
        if not v:
            continue
        sim = _cosine(tgt, v)
        if sim > 0.03:
            scored.append({"id": oid, "score": round(float(sim), 3)})
    scored.sort(key=lambda r: r["score"], reverse=True)
    return scored[:k]


# --------------------------------------------------------------------------- cross-meeting trends

def keyword_trends(meetings: list[tuple[float, str]], top_k: int = 15,
                   *, distinct_cap: int = 20_000) -> dict:
    """meetings: list of (unix_time, transcript_text). Returns:
       { "top": [{word, count}], "weekly": {"YYYY-Www": {word: count}} }

    Caps the distinct-term set at `distinct_cap` per bucket so a hostile or
    multilingual archive cannot grow Counters to arbitrary size. Terms past
    the cap keep incrementing if they are already present; truly new terms
    are dropped once the cap is reached.
    """
    import time
    total: Counter = Counter()
    weekly: dict = {}

    def _bounded_update(dst: Counter, toks):
        for t in toks:
            if t in dst:
                dst[t] += 1
            elif len(dst) < distinct_cap:
                dst[t] = 1

    for ts, text in meetings:
        toks = _tokens(text or "")
        _bounded_update(total, toks)
        try:
            lt = time.localtime(float(ts))
            key = time.strftime("%Y-W%W", lt)
        except (TypeError, ValueError, OSError):
            key = "unknown"
        wk = weekly.setdefault(key, Counter())
        _bounded_update(wk, toks)
    return {
        "top": [{"word": w, "count": c} for w, c in total.most_common(top_k)],
        "weekly": {k: dict(v.most_common(top_k)) for k, v in sorted(weekly.items())},
        "meeting_count": len(meetings),
        "total_words": sum(total.values()),
    }


def participation_from_detection(peak_people: int, voices: int | None = None) -> str:
    """Classify a meeting by headcount and (if known) voices heard."""
    if peak_people <= 0:
        return "no one in view"
    if peak_people == 1:
        return "one-person recording"
    if peak_people == 2:
        return "1-on-1"
    if peak_people <= 4:
        return "small group"
    if peak_people <= 8:
        return "team meeting"
    return "large meeting"
