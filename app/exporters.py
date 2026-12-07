"""Transcript exporters: SRT / VTT / Markdown / plain text.

All exporters take a transcript dict loaded from transcript.json which is
expected to have:
  - "full_text": str
  - "segments": list of {start: float, end: float, text: str, speaker?: str}
  - "language": str (optional)
"""
from __future__ import annotations


def _fmt_time_srt(t: float) -> str:
    h = int(t // 3600)
    m = int((t % 3600) // 60)
    s = int(t % 60)
    ms = int(round((t - int(t)) * 1000))
    if ms == 1000:
        ms = 999
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _fmt_time_vtt(t: float) -> str:
    h = int(t // 3600)
    m = int((t % 3600) // 60)
    s = int(t % 60)
    ms = int(round((t - int(t)) * 1000))
    if ms == 1000:
        ms = 999
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def _fmt_time_md(t: float) -> str:
    h = int(t // 3600)
    m = int((t % 3600) // 60)
    s = int(t % 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def to_srt(transcript: dict) -> str:
    segs = transcript.get("segments") or []
    lines = []
    for i, seg in enumerate(segs, start=1):
        text = (seg.get("text") or "").strip()
        if not text:
            continue
        lines.append(str(i))
        lines.append(f"{_fmt_time_srt(seg.get('start', 0))} --> {_fmt_time_srt(seg.get('end', 0))}")
        lines.append(text)
        lines.append("")
    if not lines:
        full = (transcript.get("full_text") or "").strip()
        return f"1\n00:00:00,000 --> 00:00:05,000\n{full}\n"
    return "\n".join(lines)


def to_vtt(transcript: dict) -> str:
    segs = transcript.get("segments") or []
    out = ["WEBVTT", ""]
    for seg in segs:
        text = (seg.get("text") or "").strip()
        if not text:
            continue
        out.append(f"{_fmt_time_vtt(seg.get('start', 0))} --> {_fmt_time_vtt(seg.get('end', 0))}")
        out.append(text)
        out.append("")
    if len(out) == 2:
        full = (transcript.get("full_text") or "").strip()
        out.append("00:00:00.000 --> 00:00:05.000")
        out.append(full)
        out.append("")
    return "\n".join(out)


def to_markdown(transcript: dict, title: str = "Meeting") -> str:
    segs = transcript.get("segments") or []
    lang = transcript.get("language") or "auto"
    out = [f"# {title}", "", f"_Language: {lang}_", ""]
    if not segs:
        out.append((transcript.get("full_text") or "").strip())
        return "\n".join(out)
    for seg in segs:
        text = (seg.get("text") or "").strip()
        if not text:
            continue
        ts = _fmt_time_md(seg.get("start", 0))
        speaker = seg.get("speaker")
        if speaker:
            out.append(f"**{speaker}** `[{ts}]`  {text}")
        else:
            out.append(f"`[{ts}]`  {text}")
        out.append("")
    return "\n".join(out)


def to_text(transcript: dict) -> str:
    full = (transcript.get("full_text") or "").strip()
    if full:
        return full
    segs = transcript.get("segments") or []
    return "\n".join((s.get("text") or "").strip() for s in segs if s.get("text"))


def render(transcript: dict, fmt: str, title: str = "Meeting") -> str:
    fmt = fmt.lower()
    if fmt == "srt":
        return to_srt(transcript)
    if fmt == "vtt":
        return to_vtt(transcript)
    if fmt == "md":
        return to_markdown(transcript, title=title)
    if fmt == "txt":
        return to_text(transcript)
    raise ValueError(f"Unknown export format: {fmt}")
