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


# Characters that give Markdown its meaning. These come from the transcript or
# the pattern-based insight fields and MUST be neutralised before being
# interpolated into a rendered .md document - otherwise a transcript segment
# like "[Alice](http://evil)" would become a clickable link.
_MD_ESCAPE = str.maketrans({c: "\\" + c for c in "\\`*_{}[]()#+-.!|<>"})


def _md_escape(text) -> str:
    if text is None:
        return ""
    s = str(text)
    # strip CR/LF/TAB first so attacker text cannot break out of a list item
    s = s.replace("\r", " ").replace("\n", " ").replace("\t", " ")
    return s.translate(_MD_ESCAPE)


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
    summ = transcript.get("summary") or {}
    # Escape the title too — it comes from a user-editable field in the
    # library and must not slip HTML/Markdown metacharacters into the
    # document heading of the shared export.
    out = [f"# {_md_escape(title)}", "", f"_Language: {_md_escape(lang)}_", ""]

    # -------- summary block (if present) --------
    stats = summ.get("stats") or {}
    if stats:
        out.append("## Snapshot")
        out.append("")
        parts = []
        if stats.get("talk_ratio") is not None:
            parts.append(f"talk {int(stats['talk_ratio'] * 100)}%")
        if stats.get("wpm"):
            parts.append(f"{stats['wpm']:.0f} wpm")
        if stats.get("words"):
            parts.append(f"{stats['words']} words")
        if stats.get("engagement") is not None:
            parts.append(f"engagement {stats['engagement']}")
        if parts:
            out.append("- " + " · ".join(parts))
            out.append("")

    def _bullet_block(heading, items, body):
        if not items:
            return
        out.append(f"## {_md_escape(heading)}")
        out.append("")
        for it in items:
            out.append(f"- {body(it)}")
        out.append("")

    if summ.get("points"):
        _bullet_block("Key points", summ["points"],
                      lambda p: f"`[{_fmt_time_md(p.get('t', 0))}]`  {_md_escape((p.get('text') or '').strip())}")

    if summ.get("actions"):
        _bullet_block("Action items", summ["actions"],
                      lambda p: f"`[{_fmt_time_md(p.get('t', 0))}]`  {_md_escape((p.get('text') or '').strip())}")

    if summ.get("decisions"):
        _bullet_block("Decisions", summ["decisions"],
                      lambda p: f"`[{_fmt_time_md(p.get('t', 0))}]`  {_md_escape((p.get('text') or '').strip())}")

    if summ.get("questions"):
        _bullet_block("Open questions", summ["questions"],
                      lambda p: f"`[{_fmt_time_md(p.get('t', 0))}]`  {_md_escape((p.get('text') or '').strip())}")

    if summ.get("names"):
        out.append("## People mentioned")
        out.append("")
        out.append("- " + ", ".join(
            f"{_md_escape(n.get('name'))} ({int(n.get('count') or 0)}×)"
            for n in summ["names"]))
        out.append("")

    if summ.get("dates"):
        out.append("## Dates & times")
        out.append("")
        for d in summ["dates"]:
            out.append(f"- `[{_fmt_time_md(d.get('t', 0))}]`  "
                       f"**{_md_escape(d.get('phrase'))}** — {_md_escape(d.get('context'))}")
        out.append("")

    if summ.get("numbers"):
        out.append("## Numbers mentioned")
        out.append("")
        out.append("- " + ", ".join(_md_escape(n.get("value")) for n in summ["numbers"]))
        out.append("")

    if summ.get("chapters"):
        out.append("## Chapters")
        out.append("")
        for ch in summ["chapters"]:
            kw = ch.get("keywords") or []
            tail = f" — {', '.join(_md_escape(k) for k in kw)}" if kw else ""
            out.append(f"- `[{_fmt_time_md(ch.get('start', 0))} - {_fmt_time_md(ch.get('end', 0))}]`  "
                       f"**{_md_escape(ch.get('title') or 'Discussion')}**{tail}")
        out.append("")

    if summ.get("keywords"):
        out.append("## Topics")
        out.append("")
        out.append(", ".join(_md_escape(k) for k in summ["keywords"]))
        out.append("")

    # -------- transcript --------
    out.append("## Transcript")
    out.append("")
    if not segs:
        # Same Markdown-escape as the per-segment branch — an imported legacy
        # transcript.json may have a crafted `full_text` field containing a
        # clickable `[Click](https://evil.example)` or raw <script> that
        # would become active HTML when the exported .md is opened/shared.
        out.append(_md_escape((transcript.get("full_text") or "").strip()))
        return "\n".join(out)
    for seg in segs:
        text = (seg.get("text") or "").strip()
        if not text:
            continue
        ts = _fmt_time_md(seg.get("start", 0))
        speaker = seg.get("speaker")
        # Escape both speaker and body — the whole point of _md_escape is to
        # neutralise attacker-influenced characters in the transcript section
        # (migrate_legacy can import a transcript.json with crafted bodies).
        safe_body = _md_escape(text)
        if speaker:
            out.append(f"**{_md_escape(speaker)}** `[{ts}]`  {safe_body}")
        else:
            out.append(f"`[{ts}]`  {safe_body}")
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
