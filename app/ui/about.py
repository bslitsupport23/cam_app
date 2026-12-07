"""Splash screen, About dialog and built-in user guide."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPixmap
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QSplashScreen, QTextBrowser,
                               QVBoxLayout)

from .. import branding


def make_splash() -> QSplashScreen:
    w, h = 560, 300
    pm = QPixmap(w, h)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    g = QLinearGradient(0, 0, 0, h)
    g.setColorAt(0, QColor("#123f96"))
    g.setColorAt(1, QColor("#061e52"))
    p.fillRect(pm.rect(), g)
    icon = QPixmap(str(branding.ICON_PNG))
    if not icon.isNull():
        p.drawPixmap(36, 70, icon.scaled(128, 128, Qt.AspectRatioMode.KeepAspectRatio,
                                         Qt.TransformationMode.SmoothTransformation))
    p.setPen(QColor("white"))
    f = QFont("Segoe UI", 24, QFont.Weight.Bold)
    p.setFont(f)
    p.drawText(190, 115, branding.PRODUCT)
    p.setFont(QFont("Segoe UI", 11))
    p.setPen(QColor("#c9d8f5"))
    p.drawText(192, 145, branding.PUBLISHER)
    p.drawText(192, 170, branding.version_line())
    p.setPen(QColor("#8fb0e8"))
    p.setFont(QFont("Segoe UI", 9))
    p.drawText(192, 205, "🔒  Encrypted · 100% offline · on-device transcription")
    p.end()
    s = QSplashScreen(pm, Qt.WindowType.WindowStaysOnTopHint)
    s.setFont(QFont("Segoe UI", 9))
    return s


def splash_message(splash, text: str):
    if splash is not None:
        splash.showMessage("   " + text, Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignLeft, QColor("#c9d8f5"))


class AboutDialog(QDialog):
    def __init__(self, app_state, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"About {branding.PRODUCT}")
        self.setMinimumWidth(520)
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        ic = QLabel()
        ic.setPixmap(QPixmap(str(branding.ICON_PNG)).scaled(88, 88, Qt.AspectRatioMode.KeepAspectRatio,
                                                            Qt.TransformationMode.SmoothTransformation))
        top.addWidget(ic)
        a = app_state
        txt = QLabel(
            f"<h2 style='margin:0'>{branding.PRODUCT}</h2>"
            f"<div>{branding.PUBLISHER}</div>"
            f"<div style='color:#888'>{branding.version_line()}"
            f"{' · built ' + branding.BUILD_DATE if branding.BUILD_DATE else ''}</div><br>"
            f"<b>Vault fingerprint:</b> {a.vault.fingerprint}<br>"
            f"<b>Video encoder:</b> {a.ff.encoder} · <b>Detector:</b> {getattr(a.det.backend, 'name', '-')}<br>"
            f"<b>Recordings:</b> {len(a.lib.all())} · <b>Vault folder:</b> {a.store.root}")
        txt.setWordWrap(True)
        txt.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        top.addWidget(txt, 1)
        lay.addLayout(top)
        info = QLabel(
            "<p>Records meetings from the webcam automatically, encrypts everything with AES-256 "
            "and never connects to the internet.</p>"
            "<p style='color:#888'>Built with Python, Qt (PySide6, LGPL), OpenCV (Apache-2.0), FFmpeg (LGPL), "
            "faster-whisper / CTranslate2 (MIT), cryptography (Apache-2.0/BSD).<br>"
            f"{branding.COPYRIGHT}</p>")
        info.setWordWrap(True)
        lay.addWidget(info)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bb.rejected.connect(self.reject)
        bb.accepted.connect(self.accept)
        lay.addWidget(bb)


HELP_HTML = """
<h2>Meeting Recorder - user guide</h2>

<h3>1. How it works</h3>
<p>The app runs in the <b>system tray</b> and starts with Windows. When the room shows activity that matches your
rules (Settings &rarr; <i>Auto-recording rules</i>), recording starts on its own and stops after the room has been
quiet for a while. You get a notification when a recording starts, when it is saved (click it to watch), and when the
summary is ready.</p>

<h3>2. Auto-recording rules</h3>
<ul>
<li><b>Minimum people in view</b> - e.g. 2 = only record when at least two people are visible.</li>
<li><b>Require voice</b> - someone must be talking as well.</li>
<li><b>Minimum distinct voices</b> <i>(experimental)</i> - only record a real conversation (2+ different voices).</li>
<li><b>Schedule</b> - only auto-record on chosen days and hours (e.g. Mon-Fri 09:00-18:00).</li>
<li><b>Pause</b> - tray menu &rarr; Pause auto-record for 15 min / 1 h / until tomorrow.</li>
</ul>

<h3>3. Camera framing</h3>
<p><b>Group</b> keeps everyone in the picture. <b>Active speaker</b> zooms in on the person who is talking
(detected from mouth movement while voice is heard) and returns to the group view when nobody speaks.</p>

<h3>4. Library</h3>
<p>Search titles, notes and transcripts. Double-click a meeting to play it inside the app. <i>Export</i> creates an
<b>unencrypted</b> copy - this is logged. <i>Verify</i> proves the recording was not modified.
<i>Secure delete</i> destroys the file's key and overwrites it.</p>

<h3>5. Security</h3>
<ul>
<li>Everything is encrypted (AES-256-GCM); the key is tied to your Windows account.</li>
<li>The PIN locks the app; recording continues in the background while locked.</li>
<li><b>Export a recovery key</b> (Security tab) and keep it offline - without it, a Windows reinstall or password
reset makes recordings unreadable.</li>
<li>Optional: <i>Add firewall block rule</i> for an extra OS-level network block.</li>
</ul>

<h3>6. Keyboard shortcuts</h3>
<table cellpadding='3'>
<tr><td><b>F9</b></td><td>Start / stop recording</td></tr>
<tr><td><b>Ctrl+L</b></td><td>Lock now</td></tr>
<tr><td><b>Ctrl+1..4</b></td><td>Switch section</td></tr>
<tr><td><b>Ctrl+F</b></td><td>Search the library</td></tr>
<tr><td><b>F1</b></td><td>This guide</td></tr>
</table>

<h3>7. Troubleshooting</h3>
<ul>
<li><b>Camera unavailable</b> - close other apps using the webcam; check Settings &rarr; Camera index.</li>
<li><b>No sound</b> - Windows Settings &rarr; Privacy &rarr; Microphone must allow desktop apps.</li>
<li><b>Something else</b> - Help &rarr; <i>Export support report</i> and send the zip to IT. It contains logs and
system information only - never recordings, transcripts or keys.</li>
</ul>
"""


class HelpDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"{branding.PRODUCT} - Help")
        self.resize(720, 640)
        lay = QVBoxLayout(self)
        b = QTextBrowser()
        b.setOpenExternalLinks(False)
        b.setHtml(HELP_HTML)
        lay.addWidget(b)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
