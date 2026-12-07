"""Offline extractive meeting summary (no AI service, nothing leaves the PC).

Picks the most informative sentences of the transcript: sentences are scored
by how many of the meeting's frequent content words they contain, and the
best few are returned in their original order with their timestamps.
Works for English, Hindi (Devanagari) and Hinglish.
"""
from __future__ import annotations

import re
from collections import Counter

_STOP = set("""
a an the and or but if then so to of in on at for with from by as is are was were be been being am
i you he she it we they me him her us them my your his its our their this that these those there here
do does did done have has had will would can could should may might must shall not no yes ok okay
just also very really about into over than too only what which who whom when where why how all any
some such more most other own same up down out off again once now well like get got go going know
think yeah um uh hmm right actually basically so one two
hai hain tha thi the ho hoga hogi kar karo karna kiya ki ka ke ko se me mein par aur ya bhi to toh
nahi nahin na haan ji kya kyun kaise ye yeh wo woh is us inhe unhe hum tum aap main mai mera meri
tera teri apna apni ek do bas abhi phir fir jo jab tab sab kuch koi lekin magar matlab achha accha
है हैं था थी थे हो होगा कर करो करना किया की का के को से में पर और या भी तो नहीं ना हाँ जी क्या
क्यों कैसे ये यह वो वह इस उस हम तुम आप मैं मेरा मेरी अपना अपनी एक दो बस अभी फिर जो जब तब सब कुछ
कोई लेकिन मतलब अच्छा
""".split())
_WORD = re.compile(r"[\wऀ-ॿ]+", re.UNICODE)


def _sentences(segments: list[dict]) -> list[tuple[float, str]]:
    out = []
    for seg in segments:
        text = (seg.get("text") or "").strip()
        if not text:
            continue
        parts = re.split(r"(?<=[.!?।])\s+", text)
        for p in parts:
            p = p.strip()
            if len(_WORD.findall(p)) >= 4:
                out.append((float(seg.get("start", 0.0)), p))
    return out


def summarize(segments: list[dict], max_points: int = 5) -> dict:
    sents = _sentences(segments)
    words = [w.lower() for _, s in sents for w in _WORD.findall(s)]
    content = [w for w in words if w not in _STOP and len(w) > 2 and not w.isdigit()]
    freq = Counter(content)
    if not sents or not freq:
        return {"points": [], "keywords": [], "words": len(words)}
    top = freq.most_common(1)[0][1]

    def score(s: str) -> float:
        ws = [w.lower() for w in _WORD.findall(s)]
        hits = [freq[w] / top for w in ws if w in freq]
        return sum(hits) / (len(ws) ** 0.5) if ws else 0.0

    n = max(1, min(max_points, len(sents) // 6 + 1))
    best = sorted(range(len(sents)), key=lambda i: score(sents[i][1]), reverse=True)[:n]
    points = [{"t": round(sents[i][0], 1), "text": sents[i][1][:300]} for i in sorted(best)]
    keywords = [w for w, _ in freq.most_common(8)]
    return {"points": points, "keywords": keywords, "words": len(words)}
