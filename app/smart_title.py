"""Offline smart title suggestion for a meeting.

Picks a short, human-friendly title (3-7 words) from the transcript. Order of
preference:

1. The most informative sentence's noun-ish phrase (first 5-7 content words)
2. The top-N keywords strung together as a fallback
3. A date-based label when there is no transcript text

Never fabricates words - the title is always drawn from what was actually
said. The function returns a plain string; the caller decides whether to
auto-apply it to meetings that have no user-chosen title.
"""
from __future__ import annotations

import re
from collections import Counter

_WORD = re.compile(r"[\wऀ-ॿ]+", re.UNICODE)
_SENT_SPLIT = re.compile(r"(?<=[.!?।])\s+|\n+")
_STOP = set("""
a an the and or but if then so to of in on at for with from by as is are was were be been being am
i you he she it we they me him her us them my your his its our their this that these those there here
do does did done will would can could should may might must shall not no yes ok okay just also very
really about into over than too only what which who whom when where why how all any some such more
most other own same up down out off again once now well like get got go going know think yeah um uh
hai hain tha thi the ho hoga hogi kar karo karna kiya ki ka ke ko se me mein par aur ya bhi to toh
nahi nahin na haan ji kya kyun kaise ye yeh wo woh is us inhe unhe hum tum aap main mai
है हैं था थी थे हो होगा कर करो करना किया की का के को से में पर और या भी तो नहीं ना हाँ जी क्या
good morning afternoon evening thanks thank hello hi hey everyone everybody
""".split())

_SMALL_FILLERS = re.compile(r"\b(?:um|uh|hmm|okay|yeah|basically|actually|you\s+know)\b",
                            re.IGNORECASE)
_OPENERS = re.compile(r"^\s*(?:ok(?:ay)?|hi|hey|hello|so|um|uh|good\s+(?:morning|afternoon|evening))[,.\s]+",
                      re.IGNORECASE)


def _tokens(text: str) -> list[str]:
    return [w for w in _WORD.findall(text.lower())
            if len(w) >= 3 and w not in _STOP and not w.isdigit()]


def _sentences(segments: list[dict]) -> list[str]:
    out = []
    for seg in segments or []:
        text = (seg.get("text") or "").strip()
        if not text:
            continue
        for p in _SENT_SPLIT.split(text):
            p = _SMALL_FILLERS.sub("", p or "")
            p = _OPENERS.sub("", p).strip()
            if len(_WORD.findall(p)) >= 4:
                out.append(p)
    return out


def _best_sentence(sents: list[str], freq: Counter) -> str | None:
    if not sents or not freq:
        return None
    top_n = freq.most_common(1)[0][1]

    def score(s: str) -> float:
        ws = _tokens(s)
        if not ws:
            return 0.0
        hits = [freq[w] / top_n for w in ws if w in freq]
        length = max(1, len(ws))
        return sum(hits) / (length ** 0.5)

    best = max(sents, key=score)
    return best


def _condense(sentence: str, max_words: int = 7) -> str:
    """Trim sentence to a short title keeping only content words in order."""
    parts = _WORD.findall(sentence)
    picks = []
    for w in parts:
        low = w.lower()
        if low in _STOP or low.isdigit() or len(low) < 3:
            continue
        picks.append(w)
        if len(picks) >= max_words:
            break
    if len(picks) < 3:
        picks = parts[:max_words]
    out = " ".join(picks).strip()
    if out.isascii():
        out = _smart_case(out)
    return out[:80]


_MINOR = {"of", "in", "on", "for", "to", "the", "a", "an", "and", "or"}


def _smart_case(text: str) -> str:
    words = text.split()
    titled = []
    for i, w in enumerate(words):
        if 0 < i < len(words) - 1 and w.lower() in _MINOR:
            titled.append(w.lower())
        elif len(w) > 1:
            titled.append(w[:1].upper() + w[1:].lower())
        else:
            titled.append(w.upper())
    return " ".join(titled)


def suggest_title(segments: list[dict], *, max_words: int = 6) -> str:
    """Return a suggested title string, or "" when the transcript is too thin."""
    sents = _sentences(segments)
    toks = [t for s in sents for t in _tokens(s)]
    if not toks:
        return ""
    freq = Counter(toks)
    best = _best_sentence(sents, freq)
    if best:
        title = _condense(best, max_words=max_words)
        if len(title.split()) >= 3:
            return title
    # fallback - join the top keywords
    top = [w for w, _c in freq.most_common(max_words)]
    if top:
        text = " ".join(top)
        return _smart_case(text) if text.isascii() else text
    return ""
