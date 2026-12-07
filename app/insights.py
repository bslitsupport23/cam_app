"""Offline smart insights extraction (no AI service, nothing leaves the PC).

Scans the transcript segments and pulls out, by pattern matching only:

* **Action items**   - commitments like "we'll send", "Rajesh will prepare", "karna hai", "कर देंगे"
* **Decisions**      - "we decided", "final hai", "approved", "तय हुआ"
* **Questions**      - interrogatives (?, kya, क्या, how/why/when/what/where)
* **Entities**       - person-name candidates (capitalized sequences, excluding sentence starts)
* **Dates / times**  - "by Friday", "next Monday", "15 December", "कल", "kal tak"
* **Numbers**        - rupee / percent / crore / lakh amounts, counts, numeric mentions

Pure Python (re / Counter / collections) + optional numpy. Works for English,
Hindi (Devanagari) and Hinglish (romanized Hindi). Every match keeps the
segment timestamp so a user can jump straight to it in the player.

Heuristic by design — the point is to surface candidates that a human can
skim and confirm, not to be a gold-standard IE system.
"""
from __future__ import annotations

import re
from collections import Counter
from typing import Iterable

# --------------------------------------------------------------------------- helpers

_WORD = re.compile(r"[\wऀ-ॿ]+", re.UNICODE)
_SENT_SPLIT = re.compile(r"(?<=[.!?।])\s+|\n+")
_HAS_LETTER = re.compile(r"[A-Za-zऀ-ॿ]")

_STOP = set("""
a an the and or but if then so to of in on at for with from by as is are was were be been being am
i you he she it we they me him her us them my your his its our their this that these those there here
do does did done have has had will would can could should may might must shall not no yes ok okay
just also very really about into over than too only what which who whom when where why how all any
some such more most other own same up down out off again once now well like get got go going know
think yeah um uh hmm right actually basically one two three four five six seven eight nine ten
hai hain tha thi the ho hoga hogi kar karo karna kiya ki ka ke ko se me mein par aur ya bhi to toh
nahi nahin na haan ji kya kyun kaise ye yeh wo woh is us inhe unhe hum tum aap main mai mera meri
tera teri apna apni ek do bas abhi phir fir jo jab tab sab kuch koi lekin magar matlab achha accha
है हैं था थी थे हो होगा कर करो करना किया की का के को से में पर और या भी तो नहीं ना हाँ जी क्या
क्यों कैसे ये यह वो वह इस उस हम तुम आप मैं मेरा मेरी अपना अपनी एक दो बस अभी फिर जो जब तब सब कुछ
कोई लेकिन मतलब अच्छा
""".split())

# ---- action-item cues (case-insensitive)
_ACTION_PATTERNS = [
    r"\b(?:i|we|he|she|they|you)\s+(?:will|shall|'ll|would|'d)\s+\w+",
    r"\b(?:let's|lets|let\s+us)\s+\w+",
    r"\b(?:we|you|they|i)\s+(?:need|needs|have|has)\s+to\s+\w+",
    r"\b(?:please|kindly)\s+(?:make\s+sure|ensure|send|share|prepare|draft|review|update|check|confirm|arrange|schedule|follow\s+up)",
    r"\b(?:action\s*item|action\s*point|follow\s*-?\s*up|to\s*-?\s*do|todo|assigned?\s+to)\b",
    r"\b(?:deadline|due\s+(?:by|on)|before|by)\s+(?:tomorrow|monday|tuesday|wednesday|thursday|friday|saturday|sunday|eod|end\s+of\s+(?:day|week)|next\s+week|kal|parso|aaj)\b",
    r"\b(?:owner|responsible|assigned?)\s*[:=]\s*\w+",
    # hinglish cues
    r"\b(?:karna|karna\s+hai|karenge|karein|karna\s+hoga|karna\s+padega|kar\s+do|kar\s+denge|kar\s+dena|kar\s+du|kar\s+lunga|kar\s+lenge|bhejna|bhej\s+do|bhej\s+dena|bhej\s+denge|share\s+karna|prepare\s+karna|check\s+karna|dekh\s+lunga)\b",
    r"\b(?:ensure\s+karna|follow\s*-?\s*up\s+karna|update\s+karna|arrange\s+karna|schedule\s+karna)\b",
    r"\b(?:tum|aap|main|hum|mai)\s+(?:kar|bhej|share|prepare|check|update|draft|review|arrange)\w*",
    # Devanagari cues
    r"(?:करना\s*है|करेंगे|कर\s*देंगे|कर\s*दीजिए|भेज\s*देंगे|तैयार\s*कर|भेजना\s*है|देखना\s*है|follow\s*-?\s*up)",
]
_ACTION_RE = re.compile("|".join(_ACTION_PATTERNS), re.IGNORECASE | re.UNICODE)

# Case-sensitive: "Rajesh will prepare", "Priya should share" - caught separately
# so pronoun patterns above can stay case-insensitive.
_NAME_ACTION_RE = re.compile(
    r"\b[A-Z][a-z]{2,}\s+(?:will|shall|would|should|'ll|needs?\s+to|has\s+to|is\s+going\s+to)\s+\w+",
    re.UNICODE)

# ---- decision cues
_DECISION_PATTERNS = [
    r"\b(?:we|team|management)\s+(?:decided|agreed|concluded|resolved|confirmed|finalized|finalised|approved)\b",
    r"\b(?:decision|decided|agreed|approved|rejected|signed\s+off|green\s*-?\s*lit)\s*[:\-–]",
    r"\b(?:final\s+call|final\s+decision|final\s+hai|conclusion\s+is|verdict\s+is|going\s+ahead\s+with)\b",
    r"\b(?:it\s+(?:is|was)\s+(?:decided|agreed|approved|finalized|finalised))\b",
    # hinglish / devanagari
    r"\b(?:final\s+hai|decide\s+(?:ho\s+gaya|kar\s+liya|kar\s+diya)|tay\s+(?:hua|ho\s+gaya|kar\s+liya)|mujhe\s+manzoor|approved\s+hai)\b",
    r"(?:तय\s*(?:हुआ|किया|हो\s*गया)|फैसला\s*हुआ|मंज़ूरी|स्वीकृत|अंतिम\s*निर्णय|तय\s*है)",
]
_DECISION_RE = re.compile("|".join(_DECISION_PATTERNS), re.IGNORECASE | re.UNICODE)

# ---- question cues (apart from "?")
_QUESTION_WORDS = re.compile(
    r"\b(?:who|what|when|where|why|how|which|whom|whose|can|could|should|would|will|do|does|did|is|are|was|were|has|have|had|may|might|shall)\b.*",
    re.IGNORECASE)
_HINGLISH_QUESTION = re.compile(
    r"\b(?:kaun|kya|kyun|kyon|kaise|kahan|kab|kitna|kitne|kitni|kaisa|kaisi)\b", re.IGNORECASE)
_HINDI_QUESTION = re.compile(r"(?:कौन|क्या|क्यों|कैसे|कहाँ|कहां|कब|कितना|कितने|कितनी|कैसा|कैसी)")

# ---- date / time cues
_WEEKDAYS = "monday|tuesday|wednesday|thursday|friday|saturday|sunday"
_HI_WEEKDAYS = "somvar|mangalvar|budhvar|guruvar|shukravar|shanivar|ravivar|सोमवार|मंगलवार|बुधवार|गुरुवार|शुक्रवार|शनिवार|रविवार"
_MONTHS = "january|february|march|april|may|june|july|august|september|october|november|december|jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec"
_DATE_PATTERNS = [
    rf"\b(?:{_WEEKDAYS})\b",
    rf"\b(?:{_HI_WEEKDAYS})\b",
    rf"\b\d{{1,2}}(?:st|nd|rd|th)?\s+(?:{_MONTHS})(?:\s+\d{{2,4}})?\b",
    rf"\b(?:{_MONTHS})\s+\d{{1,2}}(?:st|nd|rd|th)?(?:,?\s+\d{{2,4}})?\b",
    r"\b\d{1,2}[/\-\.]\d{1,2}(?:[/\-\.]\d{2,4})?\b",
    r"\b(?:today|tomorrow|yesterday|day\s+after\s+tomorrow|next\s+week|this\s+week|next\s+month|this\s+month|next\s+(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday))\b",
    r"\b(?:aaj|kal|parso|aane\s+wale|agle\s+(?:haftey?|hafte|mahine|mahiney?))\b",
    r"(?:आज|कल|परसों|अगले\s*(?:हफ्ते|महीने|सप्ताह))",
    r"\b(?:eod|eow|cob|q[1-4]|fy\d{2,4})\b",
    r"\b\d{1,2}:\d{2}\s*(?:am|pm|AM|PM|बजे)?\b",
]
_DATE_RE = re.compile("|".join(_DATE_PATTERNS), re.IGNORECASE | re.UNICODE)

# ---- numeric amounts (money, percent, count)
_NUMBER_RE = re.compile(
    r"(?:(?:rs\.?|inr|₹|usd|\$|€|£|¥)\s*\d[\d,]*(?:\.\d+)?)"
    r"|(?:\d[\d,]*(?:\.\d+)?\s*(?:rupees?|rupaye|rupaiya|crores?|lakhs?|million|billion|thousand|hazaar|k|m|b|%|percent))"
    r"|(?:\b\d[\d,]*(?:\.\d+)?\s*(?:kg|tonnes?|tons?|units|pieces|pcs|mt|mw|kw|kwh|हज़ार|लाख|करोड़)\b)",
    re.IGNORECASE | re.UNICODE)

# ---- person-name candidates: 1-3 capitalised words. We DON'T reject sentence-
# initial matches (that would miss real names like "Rajesh will prepare..."),
# instead we filter by a conservative stop-list of common English sentence
# starters that aren't names.
_NAME_RE = re.compile(r"\b([A-Z][a-z]{2,}(?:\s+[A-Z][a-z]{1,}){0,2})\b", re.UNICODE)
_NOT_NAMES = {
    "The", "This", "That", "These", "Those", "Today", "Tomorrow", "Yesterday",
    "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday",
    "January", "February", "March", "April", "May", "June", "July", "August",
    "September", "October", "November", "December",
    "India", "Indian", "Hindi", "English", "America", "Europe", "China", "Japan",
    "Bokaro", "Delhi", "Mumbai", "Chennai", "Kolkata", "Hyderabad", "Bangalore",
    "Ok", "Okay", "Yes", "No", "Hi", "Hello", "Hey", "Thanks", "Thank", "Please",
    "Great", "Excellent", "Perfect", "Alright", "Sure", "Absolutely",
    "First", "Second", "Third", "Next", "Finally", "Lastly",
    "Basically", "Essentially", "Actually", "Really", "Honestly", "Frankly",
    "However", "Moreover", "Meanwhile", "Nevertheless", "Therefore",
    "Everyone", "Everybody", "Someone", "Somebody", "Anyone", "Anybody",
    "Good", "Bad", "Yeah", "Yep", "Nope", "Well", "Right", "Sorry",
    "What", "When", "Where", "Why", "How", "Who", "Which", "Whose",
    "Did", "Does", "Done", "Can", "Could", "Should", "Would",
    "Boss", "Sir", "Madam", "Ma'am", "Mr", "Mrs", "Ms", "Dr",
    "Meeting", "Call", "Team", "Office", "Report",
}


def _sentences(segments: list[dict]) -> list[tuple[float, float, str]]:
    """Returns (start_s, end_s, sentence) across all segments, keeping timestamps."""
    out = []
    for seg in segments:
        text = (seg.get("text") or "").strip()
        if not text:
            continue
        start = float(seg.get("start", 0.0))
        end = float(seg.get("end", start))
        if end < start:
            end = start
        parts = [p.strip() for p in _SENT_SPLIT.split(text) if p.strip()]
        if not parts:
            continue
        # distribute timestamps proportionally across split sentences; clamp the
        # cumulative end so sub-sentence timestamps never run past the segment's
        # own end (0.1 s minimum step would otherwise accumulate past `end`).
        total = max(1, sum(len(p) for p in parts))
        cursor = start
        for p in parts:
            frac = len(p) / total
            step = max(0.1, (end - start) * frac)
            seg_end = min(end, cursor + step)
            if seg_end <= cursor:
                seg_end = end
            if _HAS_LETTER.search(p):
                out.append((round(cursor, 2), round(seg_end, 2), p))
            cursor = seg_end
    return out


def _is_question(sentence: str) -> bool:
    s = sentence.strip()
    if s.endswith("?"):
        return True
    low = s.lower()
    if _HINDI_QUESTION.search(s) or _HINGLISH_QUESTION.search(low):
        # Needs a verbal interrogative shape - checks that the kw appears inside a short sentence.
        return len(s.split()) <= 24
    if _QUESTION_WORDS.match(low) and len(s.split()) <= 24:
        return True
    return False


def _extract_actions(sentences: list[tuple[float, float, str]], max_items: int) -> list[dict]:
    hits = []
    seen = set()
    for start, _end, s in sentences:
        m = _ACTION_RE.search(s) or _NAME_ACTION_RE.search(s)
        if not m:
            continue
        clipped = s[:300].strip()
        key = clipped.lower()[:80]
        if key in seen:
            continue
        seen.add(key)
        hits.append({"t": round(start, 1), "text": clipped, "cue": m.group(0)[:40]})
        if len(hits) >= max_items:
            break
    return hits


def _extract_decisions(sentences: list[tuple[float, float, str]], max_items: int) -> list[dict]:
    hits = []
    seen = set()
    for start, _end, s in sentences:
        if not _DECISION_RE.search(s):
            continue
        clipped = s[:300].strip()
        key = clipped.lower()[:80]
        if key in seen:
            continue
        seen.add(key)
        hits.append({"t": round(start, 1), "text": clipped})
        if len(hits) >= max_items:
            break
    return hits


def _extract_questions(sentences: list[tuple[float, float, str]], max_items: int) -> list[dict]:
    hits = []
    seen = set()
    for start, _end, s in sentences:
        if not _is_question(s):
            continue
        clipped = s[:280].strip()
        key = clipped.lower()[:80]
        if key in seen:
            continue
        seen.add(key)
        hits.append({"t": round(start, 1), "text": clipped})
        if len(hits) >= max_items:
            break
    return hits


def _extract_names(sentences: list[tuple[float, float, str]], max_items: int) -> list[dict]:
    # Memory cap: a hostile transcript can contain millions of unique
    # capitalized tokens. Once the distinct-name set hits DISTINCT_CAP we
    # stop recording new keys and only increment existing ones, so Counter /
    # first_t cannot grow unboundedly.
    DISTINCT_CAP = max(200, max_items * 50)
    counts: Counter = Counter()
    first_t: dict[str, float] = {}
    for start, _end, s in sentences:
        for m in _NAME_RE.finditer(s):
            nm = m.group(1).strip()
            first_word = nm.split()[0]
            if first_word in _NOT_NAMES:
                continue
            if len(first_word) < 3:
                continue
            if nm in counts:
                counts[nm] += 1
            elif len(counts) < DISTINCT_CAP:
                counts[nm] = 1
                first_t[nm] = start
            # else: cap reached — new names past the cap are dropped silently
    out = []
    for nm, c in counts.most_common(max_items * 2):
        # multi-word names kept always; single-word names need either a repeat
        # or a reasonably long form (>=4 chars) to pass the noise filter.
        if " " in nm or c >= 2 or len(nm) >= 4:
            out.append({"name": nm, "count": c, "first_t": round(first_t.get(nm, 0.0), 1)})
        if len(out) >= max_items:
            break
    return out


def _extract_dates(sentences: list[tuple[float, float, str]], max_items: int) -> list[dict]:
    hits = []
    seen = set()
    for start, _end, s in sentences:
        for m in _DATE_RE.finditer(s):
            phrase = m.group(0).strip()
            key = phrase.lower()
            if key in seen:
                continue
            seen.add(key)
            # attach a short bit of surrounding context for readability
            ctx_start = max(0, m.start() - 40)
            ctx_end = min(len(s), m.end() + 40)
            ctx = s[ctx_start:ctx_end].strip()
            hits.append({"t": round(start, 1), "phrase": phrase, "context": ctx})
            if len(hits) >= max_items:
                return hits
    return hits


def _extract_numbers(sentences: list[tuple[float, float, str]], max_items: int) -> list[dict]:
    hits = []
    for start, _end, s in sentences:
        for m in _NUMBER_RE.finditer(s):
            hits.append({"t": round(start, 1), "value": m.group(0).strip()})
            if len(hits) >= max_items:
                return hits
    return hits


def _top_keywords(sentences: Iterable[tuple[float, float, str]], top_n: int = 10) -> list[str]:
    freq: Counter = Counter()
    for _s, _e, text in sentences:
        for w in _WORD.findall(text.lower()):
            if w in _STOP or w.isdigit() or len(w) < 3:
                continue
            freq[w] += 1
    return [w for w, _ in freq.most_common(top_n)]


def extract_insights(segments: list[dict], *,
                     max_actions: int = 12,
                     max_decisions: int = 8,
                     max_questions: int = 10,
                     max_names: int = 8,
                     max_dates: int = 10,
                     max_numbers: int = 12) -> dict:
    """Return a dict of all insight categories. Safe on empty input."""
    sents = _sentences(segments or [])
    if not sents:
        return {"actions": [], "decisions": [], "questions": [],
                "names": [], "dates": [], "numbers": [], "keywords": [],
                "sentence_count": 0}
    return {
        "actions":   _extract_actions(sents, max_actions),
        "decisions": _extract_decisions(sents, max_decisions),
        "questions": _extract_questions(sents, max_questions),
        "names":     _extract_names(sents, max_names),
        "dates":     _extract_dates(sents, max_dates),
        "numbers":   _extract_numbers(sents, max_numbers),
        "keywords":  _top_keywords(sents, top_n=12),
        "sentence_count": len(sents),
    }


def insights_counts(ins: dict | None) -> dict:
    """Small summary used in list views / library columns."""
    ins = ins or {}
    return {
        "actions":   len(ins.get("actions") or []),
        "decisions": len(ins.get("decisions") or []),
        "questions": len(ins.get("questions") or []),
        "people":    len(ins.get("names") or []),
    }
