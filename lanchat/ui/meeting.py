"""Meeting window: video grid, screen share view, mic / camera / screen controls.

Capture and playback use Qt Multimedia (camera, microphone, speaker) and
QScreen.grabWindow (screen sharing). If a device is missing or blocked by Windows
privacy settings, that button is disabled and the meeting still works without it.

Everything network-side is in core/meeting.py.
"""
from __future__ import annotations

import array
import collections
import math
import threading
import time

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication, QImage, QPixmap
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton,
                               QSizePolicy, QVBoxLayout, QWidget)

import warnings

with warnings.catch_warnings():         # audioop: deprecated in 3.11+, removed in 3.13
    warnings.simplefilter("ignore", DeprecationWarning)
    try:
        import audioop                  # optional speed-up for mixing / level
    except ImportError:                 # pragma: no cover
        audioop = None

try:
    from PySide6.QtMultimedia import (QAudioFormat, QAudioSink, QAudioSource, QCamera,
                                      QMediaCaptureSession, QMediaDevices, QVideoSink)
    HAVE_MM = True
except ImportError:                     # pragma: no cover - Qt built without multimedia
    HAVE_MM = False

RATE = 16_000
FRAME_MS = 40
FRAME_BYTES = RATE * 2 * FRAME_MS // 1000        # 1280: 40 ms of 16-bit mono
VAD_LEVEL = 350                                   # RMS below this = silence (not sent)
VAD_HANG = 0.4                                    # keep sending this long after speech
CAM_FPS = 10
CAM_SIZE = (320, 240)
SCREEN_EVERY_MS = 500
SCREEN_MAX_W = 1440


def _device_error(obj) -> bool:
    """True if a Qt Multimedia object (QAudioSource/QAudioSink/QCamera) reports an error."""
    try:
        err = obj.error()
    except Exception:                   # noqa: BLE001
        return False
    return getattr(err, "value", err) not in (0, None)


def jpeg(img: QImage, quality: int) -> bytes:
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "JPEG", quality)
    buf.close()
    return bytes(ba.data())


def rms(chunk: bytes) -> float:
    if audioop:
        return audioop.rms(chunk, 2)
    a = array.array("h", chunk)
    return math.sqrt(sum(x * x for x in a) / max(1, len(a)))


def mix(chunks: list[bytes]) -> bytes:
    if len(chunks) == 1:
        return chunks[0]
    if audioop:
        out = chunks[0]
        for c in chunks[1:]:
            out = audioop.add(out, c, 2)             # saturating add
        return out
    acc = [0] * (len(chunks[0]) // 2)
    for c in chunks:
        for i, x in enumerate(array.array("h", c)):
            acc[i] += x
    return array.array("h", (max(-32768, min(32767, x)) for x in acc)).tobytes()


class MediaBridge(QObject):
    media = Signal(str, str, object)


class Tile(QFrame):
    def __init__(self, name: str):
        super().__init__()
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setStyleSheet("Tile{background:#202124; border-radius:8px; border:2px solid #202124;}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        self.video = QLabel()
        self.video.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.video.setMinimumSize(160, 120)
        self.video.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.video.setStyleSheet("color:#bbb; font-size:22pt;")
        self.label = QLabel()
        self.label.setTextFormat(Qt.TextFormat.PlainText)       # names come from the network
        self.label.setStyleSheet("color:white;")
        lay.addWidget(self.video, 1)
        lay.addWidget(self.label)
        self.name = name
        self.flags = {"mic": False, "cam": False, "screen": False}
        self.last_voice = 0.0
        self._pix: QPixmap | None = None
        self.set_flags(self.flags)

    def set_flags(self, flags: dict):
        self.flags = dict(flags)
        icons = ("" if flags.get("mic") else " 🔇") + (" 🖥" if flags.get("screen") else "")
        self.label.setText(self.name + icons)
        if not flags.get("cam"):
            self._pix = None
            self.video.setPixmap(QPixmap())
            self.video.setText((self.name[:1] or "?").upper())

    def show_frame(self, img: QImage):
        self._pix = QPixmap.fromImage(img)
        self._fit()

    def _fit(self):
        if self._pix is not None:
            self.video.setPixmap(self._pix.scaled(self.video.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                                  Qt.TransformationMode.SmoothTransformation))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit()

    def speaking(self, on: bool):
        if on == getattr(self, "_speaking", None):
            return                              # restyle only when it changes
        self._speaking = on
        color = "#34a853" if on else "#202124"
        self.setStyleSheet(f"Tile{{background:#202124; border-radius:8px; border:2px solid {color};}}")


class MeetingWindow(QWidget):
    def __init__(self, main, info: dict, devices: bool = True):
        super().__init__()
        self.main = main
        self.node = main.node
        self.mgr = self.node.meetings
        self.info = info
        self.setWindowTitle(f"Meeting - {info['title']}")
        self.resize(1100, 720)
        self.setStyleSheet("MeetingWindow{background:#111;}")
        self.tiles: dict[str, Tile] = {}
        self.mic_on, self.cam_on, self.screen_on = True, False, False
        self._closing = False

        lay = QVBoxLayout(self)
        self.share_title = QLabel()
        self.share_title.setTextFormat(Qt.TextFormat.PlainText)
        self.share_title.setStyleSheet("color:#ddd;")
        self.share = QLabel()
        self.share.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.share.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.share.setStyleSheet("background:#000;")
        self._share_src = None
        self._share_pix: QPixmap | None = None
        lay.addWidget(self.share_title)
        lay.addWidget(self.share, 3)
        self.grid_host = QWidget()
        self.grid = QGridLayout(self.grid_host)
        self.grid.setSpacing(6)
        lay.addWidget(self.grid_host, 2)

        bar = QHBoxLayout()
        self.mic_btn = QPushButton()
        self.cam_btn = QPushButton()
        self.scr_btn = QPushButton()
        self.inv_btn = QPushButton("📨 Invite again")
        self.end_btn = QPushButton("End meeting" if info["is_host"] else "Leave")
        self.end_btn.setStyleSheet("background:#d93025; color:white; padding:6px 14px;")
        for b in (self.mic_btn, self.cam_btn, self.scr_btn, self.inv_btn):
            b.setMinimumHeight(34)
        self.mic_btn.clicked.connect(self.toggle_mic)
        self.cam_btn.clicked.connect(self.toggle_cam)
        self.scr_btn.clicked.connect(self.toggle_screen)
        self.inv_btn.clicked.connect(self.mgr.invite_again)
        self.inv_btn.setVisible(info["is_host"])
        self.end_btn.clicked.connect(self.close)
        bar.addStretch()
        for b in (self.mic_btn, self.cam_btn, self.scr_btn, self.inv_btn, self.end_btn):
            bar.addWidget(b)
        bar.addStretch()
        lay.addLayout(bar)

        # network thread -> GUI thread. Video/screen: only the newest frame per sender
        # is kept, so a fast sender can never pile up frames in Qt's event queue.
        self._live = True
        self._pending: dict[tuple[str, str], bytes] = {}
        self._pending_lock = threading.Lock()
        self.bridge = MediaBridge(self)
        self.bridge.media.connect(self._on_media, Qt.ConnectionType.QueuedConnection)
        self.mgr.on_media = self._from_network

        # audio state
        self._jitter: dict[str, collections.deque] = {}
        self._playing: set[str] = set()
        self._mic_buf = b""
        self._voice_until = 0.0
        self._src = self._src_io = self._sink = self._sink_io = None
        self._camera = self._session = self._vsink = None
        self._last_cam = 0.0
        self._play_timer = QTimer(self)
        self._play_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._play_timer.timeout.connect(self._play)
        self._screen_timer = QTimer(self)
        self._screen_timer.timeout.connect(self._grab_screen)
        self._speak_timer = QTimer(self)
        self._speak_timer.timeout.connect(self._update_speaking)
        self._speak_timer.start(250)

        self.has_mic = self.has_cam = False
        if devices and HAVE_MM:
            self._start_audio()
        self.has_cam = devices and HAVE_MM and bool(QMediaDevices.videoInputs())
        self.cam_btn.setEnabled(self.has_cam)
        if not self.has_mic:
            self.mic_on = False
        self.mic_btn.setEnabled(self.has_mic)
        self._refresh_buttons()
        self._send_state()
        self.update_roster(info)

    # ------------------------------------------------------------------ roster / tiles
    def _name(self, mobile: str) -> str:
        return "You" if mobile == self.node.me.mobile else self.node.peer_name(mobile)

    def update_roster(self, info: dict):
        self.info = info
        parts = info.get("participants") or {}
        for mobile in [m for m in self.tiles if m not in parts]:
            t = self.tiles.pop(mobile)
            self.grid.removeWidget(t)
            t.deleteLater()
            self._jitter.pop(mobile, None)
            self._playing.discard(mobile)
        for mobile, flags in parts.items():
            t = self.tiles.get(mobile)
            if t is None:
                t = self.tiles[mobile] = Tile(self._name(mobile))
            if mobile != self.node.me.mobile:
                t.set_flags(flags)
            else:
                t.set_flags({"mic": self.mic_on, "cam": self.cam_on, "screen": self.screen_on})
        self._layout_tiles()
        sharer = next((m for m, f in parts.items() if f.get("screen")), None)
        if sharer != self._share_src:
            self._share_src = sharer
            self._share_pix = None
            self.share.setPixmap(QPixmap())
        if sharer:
            who = "You are" if sharer == self.node.me.mobile else f"{self._name(sharer)} is"
            self.share_title.setText(f"🖥 {who} sharing the screen")
        else:
            self.share_title.setText(f"{info['title']}  ·  {len(parts)} in the meeting")
        self.share.setVisible(bool(sharer) and sharer != self.node.me.mobile)

    def _layout_tiles(self):
        tiles = sorted(self.tiles.items(), key=lambda kv: kv[0] != self.node.me.mobile)
        for _, t in tiles:
            self.grid.removeWidget(t)
        cols = max(1, math.ceil(math.sqrt(len(tiles))))
        for i, (_, t) in enumerate(tiles):
            self.grid.addWidget(t, i // cols, i % cols)

    # ------------------------------------------------------------------ incoming media
    def _from_network(self, src: str, kind: str, data: bytes):
        """Called on a network thread: hand over to the GUI thread."""
        if not self._live:
            return
        if kind == "a":
            self.bridge.media.emit(src, kind, data)       # small, and rate-limited in core
            return
        with self._pending_lock:
            fresh = (src, kind) not in self._pending
            self._pending[(src, kind)] = data              # newer frame replaces an undrawn one
        if fresh:
            self.bridge.media.emit(src, kind, None)

    def _on_media(self, src: str, kind: str, data):
        if not self._live:
            return
        if data is None:
            with self._pending_lock:
                data = self._pending.pop((src, kind), None)
            if data is None:
                return
        if kind == "a":
            if len(data) != FRAME_BYTES or src not in self.tiles:
                return
            q = self._jitter.setdefault(src, collections.deque(maxlen=12))
            q.append(data)
            self.tiles[src].last_voice = time.monotonic()
            return
        img = QImage()
        if not img.loadFromData(data, "JPEG"):
            return
        if kind == "v" and src in self.tiles and self.tiles[src].flags.get("cam"):
            self.tiles[src].show_frame(img)
        elif kind == "s" and src == self._share_src:
            self._share_pix = QPixmap.fromImage(img)
            self._fit_share()

    def _fit_share(self):
        if self._share_pix is not None:
            self.share.setPixmap(self._share_pix.scaled(self.share.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                                        Qt.TransformationMode.SmoothTransformation))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit_share()

    def _update_speaking(self):
        now = time.monotonic()
        me = self.node.me.mobile
        for mobile, t in self.tiles.items():
            if mobile == me:
                t.speaking(self.mic_on and now < self._voice_until)
            else:
                t.speaking(now - t.last_voice < 0.4)

    # ------------------------------------------------------------------ audio
    def _fmt(self):
        f = QAudioFormat()
        f.setSampleRate(RATE)
        f.setChannelCount(1)
        f.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        return f

    def _say(self, text: str):
        """Non-modal notice (a modal box from a device callback could stack up)."""
        self.share_title.setText(text)
        self.main.statusBar().showMessage(text, 10000)

    def _start_audio(self):
        """Qt reports device problems through error()/stateChanged, not exceptions,
        so both are checked; a missing or blocked device just disables that part."""
        fmt = self._fmt()
        problems = []
        try:
            out_dev = QMediaDevices.defaultAudioOutput()
            if out_dev.isNull():
                problems.append("no speaker")
            elif not out_dev.isFormatSupported(fmt):
                problems.append("the speaker does not support 16 kHz mono")
            else:
                sink = QAudioSink(out_dev, fmt, self)
                sink.setBufferSize(FRAME_BYTES * 5)          # at most ~200 ms queued
                io = sink.start()
                if io is None or _device_error(sink):
                    problems.append("the speaker could not be opened")
                else:
                    self._sink, self._sink_io = sink, io
                    self._play_timer.start(FRAME_MS // 2)
            in_dev = QMediaDevices.defaultAudioInput()
            if in_dev.isNull():
                problems.append("no microphone")
            elif not in_dev.isFormatSupported(fmt):
                problems.append("the microphone does not support 16 kHz mono")
            else:
                src = QAudioSource(in_dev, fmt, self)
                io = src.start()
                if io is None or _device_error(src):
                    problems.append("the microphone is blocked (Windows privacy settings?)")
                else:
                    self._src, self._src_io = src, io
                    io.readyRead.connect(self._read_mic)
                    src.stateChanged.connect(self._mic_state)
                    self.has_mic = True
        except Exception as e:          # noqa: BLE001 - no audio: meeting still works
            problems.append(str(e))
        if problems:
            self._say("Audio: " + "; ".join(problems))

    def _mic_state(self, _state):
        if self._src is not None and _device_error(self._src):
            self.has_mic = False
            self.mic_on = False
            self.mic_btn.setEnabled(False)
            self._refresh_buttons()
            self._send_state()
            self._say("The microphone stopped (unplugged or blocked by Windows privacy settings).")

    def _read_mic(self):
        if self._src_io is None:
            return
        self._mic_buf += bytes(self._src_io.readAll().data())
        while len(self._mic_buf) >= FRAME_BYTES:
            chunk, self._mic_buf = self._mic_buf[:FRAME_BYTES], self._mic_buf[FRAME_BYTES:]
            if not self.mic_on:
                continue
            now = time.monotonic()
            if rms(chunk) >= VAD_LEVEL:
                self._voice_until = now + VAD_HANG
            if now < self._voice_until:             # silence is not sent: saves the LAN
                self.mgr.send_media("a", chunk)

    def _play(self):
        """Keep the speaker fed: write mixed 40 ms frames while it has room. A late
        timer tick is made up by writing several frames; a queue that grew during a
        stall is trimmed so the delay never builds up."""
        if self._sink_io is None:
            return
        for q in self._jitter.values():
            while len(q) > 4:                       # > 160 ms behind: skip ahead
                q.popleft()
        while self._sink.bytesFree() >= FRAME_BYTES:
            ready = []
            for src, q in list(self._jitter.items()):
                if src not in self._playing:
                    if len(q) >= 2:                 # 80 ms jitter buffer before starting
                        self._playing.add(src)
                    else:
                        continue
                if q:
                    ready.append(q.popleft())
                else:
                    self._playing.discard(src)      # ran dry: buffer again
            if not ready:
                return
            self._sink_io.write(mix(ready))

    # ------------------------------------------------------------------ camera
    def _start_camera(self) -> bool:
        try:
            dev = QMediaDevices.defaultVideoInput()
            self._camera = QCamera(dev, self)
            small = [f for f in dev.videoFormats() if 0 < f.resolution().width() <= 640]
            if small:                    # don't decode 1080p only to shrink it to 320x240
                self._camera.setCameraFormat(max(small, key=lambda f: f.resolution().width()))
            self._session = QMediaCaptureSession(self)
            self._vsink = QVideoSink(self)
            self._session.setCamera(self._camera)
            self._session.setVideoSink(self._vsink)
            self._vsink.videoFrameChanged.connect(self._on_cam_frame)
            self._camera.errorOccurred.connect(self._cam_error)
            self._camera.start()
            if _device_error(self._camera):
                raise RuntimeError(self._camera.errorString() or "camera error")
            return True
        except Exception as e:          # noqa: BLE001
            self._stop_camera()
            self._say(f"The camera could not be started: {e}")
            return False

    def _cam_error(self, *_args):
        """Camera busy (e.g. in Teams), unplugged or blocked by privacy settings."""
        text = self._camera.errorString() if self._camera is not None else ""
        self._stop_camera()
        if self.cam_on:
            self.cam_on = False
            self._refresh_buttons()
            self._send_state()
        self._say(f"Camera stopped: {text or 'not available'}")

    def _stop_camera(self):
        if self._camera is not None:
            try:
                self._camera.stop()
            except Exception:           # noqa: BLE001
                pass
        for obj in (self._camera, self._session, self._vsink):
            if obj is not None:
                obj.deleteLater()       # parented to the window: free them explicitly
        self._camera = self._session = self._vsink = None

    def _on_cam_frame(self, frame):
        now = time.monotonic()
        if not self.cam_on or now - self._last_cam < 1.0 / CAM_FPS:
            return
        self._last_cam = now
        img = frame.toImage()
        if img.isNull():
            return
        img = img.scaled(*CAM_SIZE, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation)
        mine = self.tiles.get(self.node.me.mobile)
        if mine:
            mine.show_frame(img)
        self.mgr.send_media("v", jpeg(img, 55))

    # ------------------------------------------------------------------ screen
    def _grab_screen(self):
        if not self.screen_on:
            return
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        img = screen.grabWindow(0).toImage()
        if img.width() > SCREEN_MAX_W:
            img = img.scaledToWidth(SCREEN_MAX_W, Qt.TransformationMode.SmoothTransformation)
        for q in (60, 45, 30):
            data = jpeg(img, q)
            if len(data) * 4 // 3 + 8 < 1_400_000:   # fits the frame limit (core.meeting.KINDS)
                self.mgr.send_media("s", data)
                return

    # ------------------------------------------------------------------ controls
    def _refresh_buttons(self):
        self.mic_btn.setText("🎤 Mute" if self.mic_on else "🔇 Unmute")
        self.cam_btn.setText("📷 Stop video" if self.cam_on else "📷 Start video")
        self.scr_btn.setText("🖥 Stop sharing" if self.screen_on else "🖥 Share screen")

    def _send_state(self):
        self.mgr.set_state(self.mic_on, self.cam_on, self.screen_on)

    def toggle_mic(self):
        self.mic_on = not self.mic_on and self.has_mic
        self._refresh_buttons()
        self._send_state()

    def toggle_cam(self):
        if not self.cam_on:
            if not self.has_cam or not self._start_camera():
                return
            self.cam_on = True
        else:
            self.cam_on = False
            self._stop_camera()
        self._refresh_buttons()
        self._send_state()

    def toggle_screen(self):
        parts = self.info.get("participants") or {}
        other = next((m for m, f in parts.items() if f.get("screen") and m != self.node.me.mobile), None)
        if not self.screen_on and other:                 # one screen at a time
            self.scr_btn.setToolTip(f"{self._name(other)} is sharing right now. Ask them to stop first.")
            self.share_title.setText(f"🖥 {self._name(other)} is sharing - ask them to stop first")
            return
        self.screen_on = not self.screen_on
        if self.screen_on:
            self._screen_timer.start(SCREEN_EVERY_MS)
        else:
            self._screen_timer.stop()
        self._refresh_buttons()
        self._send_state()

    # ------------------------------------------------------------------ end
    def meeting_ended(self):
        if self._closing:
            return
        self._closing = True
        self._shutdown()
        self.close()

    def _shutdown(self):
        self._live = False              # late frames from network threads are dropped
        with self._pending_lock:
            self._pending.clear()
        self._play_timer.stop()
        self._screen_timer.stop()
        self._speak_timer.stop()
        self._stop_camera()
        for dev in (self._src, self._sink):
            if dev is not None:
                try:
                    dev.stop()
                except Exception:       # noqa: BLE001
                    pass
        self._src = self._sink = self._src_io = self._sink_io = None
        self.mgr.on_media = None

    def closeEvent(self, e):
        if not self._closing:
            self._closing = True
            self._shutdown()
            self.mgr.leave()
        self.main.meeting_closed(self)
        super().closeEvent(e)
