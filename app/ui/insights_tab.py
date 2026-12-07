"""Insights tab - cross-meeting dashboard.

Shows top topics across every encrypted meeting, a short "related meetings"
block for the selected meeting, and a list of outstanding action items /
decisions mined offline from every transcript. Everything is decrypted in
memory only; nothing leaves the vault.
"""
from __future__ import annotations

import threading
import time
from collections import Counter

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QProgressBar,
                               QPushButton, QSizePolicy, QSplitter, QVBoxLayout, QWidget)

from .. import analytics
from ..store import TRANSCRIPT


class _Sig(QObject):
    loaded = Signal(dict)


def _fmt_dur(sec: float) -> str:
    s = int(sec)
    if s >= 3600:
        return f"{s // 3600}h {s % 3600 // 60}m"
    if s >= 60:
        return f"{s // 60}m {s % 60}s"
    return f"{s}s"


class InsightsTab(QWidget):
    REFRESH_MIN_S = 20.0

    def __init__(self, app_state):
        super().__init__()
        self.app = app_state
        self._sig = _Sig()
        self._sig.loaded.connect(self._render)
        self._state_lock = threading.Lock()
        self._loading = False
        self._last_load = 0.0
        self._cache: dict = {}

        lay = QVBoxLayout(self)
        head = QHBoxLayout()
        title = QLabel("Insights")
        f = title.font()
        f.setPointSize(f.pointSize() + 4)
        f.setBold(True)
        title.setFont(f)
        head.addWidget(title)
        head.addStretch()
        self.btn_refresh = QPushButton("Refresh")
        self.btn_refresh.clicked.connect(lambda: self.reload(force=True))
        head.addWidget(self.btn_refresh)
        lay.addLayout(head)

        self.lbl_status = QLabel("Loading insights from the encrypted vault…")
        self.lbl_status.setStyleSheet("color:#888;")
        lay.addWidget(self.lbl_status)

        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setVisible(False)
        lay.addWidget(self.progress)

        split = QSplitter(Qt.Orientation.Horizontal)

        # ---- left: trend panel
        left = QWidget()
        ll = QVBoxLayout(left)
        self.lbl_totals = QLabel("")
        self.lbl_totals.setStyleSheet("padding:6px;")
        ll.addWidget(self.lbl_totals)

        ll.addWidget(_section("Top topics across every meeting"))
        self.list_topics = QListWidget()
        self.list_topics.setAlternatingRowColors(True)
        ll.addWidget(self.list_topics, 1)

        ll.addWidget(_section("Most-mentioned people"))
        self.list_people = QListWidget()
        self.list_people.setAlternatingRowColors(True)
        self.list_people.setMaximumHeight(140)
        ll.addWidget(self.list_people)

        split.addWidget(left)

        # ---- right: actions / decisions / recent
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.addWidget(_section("Recent action items"))
        self.list_actions = QListWidget()
        self.list_actions.setAlternatingRowColors(True)
        self.list_actions.itemActivated.connect(self._open_from_item)
        rl.addWidget(self.list_actions, 1)

        rl.addWidget(_section("Recent decisions"))
        self.list_decisions = QListWidget()
        self.list_decisions.setAlternatingRowColors(True)
        self.list_decisions.itemActivated.connect(self._open_from_item)
        rl.addWidget(self.list_decisions, 1)

        rl.addWidget(_section("Open questions"))
        self.list_questions = QListWidget()
        self.list_questions.setAlternatingRowColors(True)
        self.list_questions.itemActivated.connect(self._open_from_item)
        rl.addWidget(self.list_questions)
        split.addWidget(right)
        split.setSizes([420, 740])
        lay.addWidget(split, 1)

        note = QLabel("All insights are computed on this PC from your encrypted transcripts. "
                      "No AI service is used, and nothing is ever sent anywhere.")
        note.setStyleSheet("color:#888;font-size:11px;padding:4px;")
        note.setWordWrap(True)
        lay.addWidget(note)

    def showEvent(self, e):
        super().showEvent(e)
        self.reload()

    def reload(self, force: bool = False):
        now = time.monotonic()
        with self._state_lock:
            if self._loading:
                return
            if not force and (now - self._last_load) < self.REFRESH_MIN_S and self._cache:
                cached = self._cache
                in_cache = True
            else:
                self._loading = True
                in_cache = False
        if in_cache:
            self._render(cached)
            return
        self.lbl_status.setText("Loading insights from the encrypted vault…")
        self.progress.setVisible(True)
        threading.Thread(target=self._worker, daemon=True, name="InsightsLoad").start()

    def _worker(self):
        try:
            data = self._collect()
        except Exception as e:
            data = {"error": str(e)}
        # Publish cache BEFORE releasing the loading flag so another reload()
        # can only see a consistent (new_cache, not_loading) state.
        with self._state_lock:
            self._cache = data
            self._last_load = time.monotonic()
            self._loading = False
        self._sig.loaded.emit(data)

    MAX_SCAN = 300          # hard cap on meetings scanned per refresh
    MAX_NAMES_PER_MEETING = 8

    @staticmethod
    def _safe_int(v, default=1, cap=1_000_000) -> int:
        """Convert possibly-untrusted `count`/`t` fields. Rejects anything that
        is not a small non-negative integer-ish value."""
        try:
            n = int(v)
        except (TypeError, ValueError):
            return default
        if n < 0:
            return default
        return min(n, cap)

    # ----- data gathering ---------------------------------------------------
    def _collect(self) -> dict:
        meetings = self.app.lib.all()
        total_meetings = len(meetings)
        scanned = meetings[:self.MAX_SCAN]
        truncated = total_meetings > self.MAX_SCAN
        texts: list[tuple[float, str]] = []
        actions: list[dict] = []
        decisions: list[dict] = []
        questions: list[dict] = []
        people_counts: Counter = Counter()
        durations = 0.0
        word_total = 0
        for m in scanned:
            try:
                doc = self.app.store.load_json(m.id, TRANSCRIPT, m.root)
            except Exception:
                continue
            if not doc:
                continue
            summary = doc.get("summary") or {}
            full_text = doc.get("full_text") or ""
            texts.append((m.started_at, full_text))
            stats_words = (summary.get("stats") or {}).get("words")
            word_total += self._safe_int(stats_words, default=len(full_text.split()), cap=10_000_000)
            durations += float(m.duration or 0.0)
            for a in (summary.get("actions") or [])[:4]:
                actions.append({"id": m.id, "stamp": m.stamp, "t": a.get("t"), "text": a.get("text")})
            for d in (summary.get("decisions") or [])[:3]:
                decisions.append({"id": m.id, "stamp": m.stamp, "t": d.get("t"), "text": d.get("text")})
            for q in (summary.get("questions") or [])[:3]:
                questions.append({"id": m.id, "stamp": m.stamp, "t": q.get("t"), "text": q.get("text")})
            # Cap names per meeting and validate the count so a tampered summary
            # cannot poison the cross-meeting Counter.
            for n in (summary.get("names") or [])[:self.MAX_NAMES_PER_MEETING]:
                name = n.get("name")
                if not isinstance(name, str) or not name.strip():
                    continue
                people_counts[name[:120]] += self._safe_int(n.get("count"), default=1, cap=10_000)
        trends = analytics.keyword_trends(texts, top_k=20) if texts else {"top": [], "meeting_count": 0}
        return {
            "meetings": total_meetings,
            "scanned": len(scanned),
            "truncated": truncated,
            "transcribed": len(texts),
            "duration_s": durations,
            "words_total": word_total,
            "topics": trends.get("top") or [],
            "actions": actions[:40],
            "decisions": decisions[:40],
            "questions": questions[:40],
            "people": people_counts.most_common(15),
        }

    # ----- render -----------------------------------------------------------
    def _render(self, data: dict):
        self.progress.setVisible(False)
        if data.get("error"):
            self.lbl_status.setText(f"Could not load insights: {data['error']}")
            return
        total_m = int(data.get("meetings", 0))
        scanned = int(data.get("scanned", total_m))
        totals = (
            f"<b>{total_m}</b> meetings · "
            f"<b>{data['transcribed']}</b> with transcripts · "
            f"<b>{_fmt_dur(data['duration_s'])}</b> recorded · "
            f"<b>{data['words_total']}</b> spoken words")
        if data.get("truncated"):
            totals += (f"<br><span style='color:#b36b00;'>Showing insights from the "
                       f"<b>{scanned}</b> most recent meetings out of <b>{total_m}</b> "
                       f"(older ones were skipped for performance).</span>")
        self.lbl_totals.setText(totals)
        self.lbl_status.setText("All computed on this PC. "
                                f"Last refreshed {time.strftime('%H:%M:%S')}.")

        self.list_topics.clear()
        peak = max((t.get("count") or 0) for t in data["topics"]) if data["topics"] else 1
        for t in data["topics"]:
            cnt = int(t.get("count") or 0)
            bar = "█" * max(1, int(16 * cnt / peak)) if peak else ""
            self.list_topics.addItem(f"{t.get('word', ''):<20} {bar}  {cnt}")

        self.list_people.clear()
        for name, count in data["people"]:
            self.list_people.addItem(f"{name:<24}  {count}×")

        self._fill(self.list_actions, data["actions"],
                   placeholder="No action items detected yet.")
        self._fill(self.list_decisions, data["decisions"],
                   placeholder="No decisions detected yet.")
        self._fill(self.list_questions, data["questions"],
                   placeholder="No open questions detected yet.")

    def _fill(self, widget: QListWidget, items: list[dict], placeholder: str):
        widget.clear()
        if not items:
            ph = QListWidgetItem(placeholder)
            ph.setFlags(Qt.ItemFlag.NoItemFlags)
            widget.addItem(ph)
            return
        for it in items:
            label = f"[{it.get('stamp')}  {int(it.get('t') or 0) // 60}:{int(it.get('t') or 0) % 60:02d}] " \
                    f"{(it.get('text') or '').strip()}"
            wi = QListWidgetItem(label[:400])
            wi.setData(Qt.ItemDataRole.UserRole, it.get("id"))
            widget.addItem(wi)

    def _open_from_item(self, item: QListWidgetItem):
        mid = item.data(Qt.ItemDataRole.UserRole)
        if not mid:
            return
        win = self.window()
        if hasattr(win, "library_tab") and hasattr(win, "show_tab"):
            win.show_tab(win.library_tab)
            win.library_tab.open_meeting(mid)


def _section(text: str) -> QLabel:
    lbl = QLabel(text)
    f = lbl.font()
    f.setBold(True)
    lbl.setFont(f)
    lbl.setStyleSheet("padding:6px 0 2px 0;")
    lbl.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
    return lbl
