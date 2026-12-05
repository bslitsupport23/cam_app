"""MeetingRecorder - Offline Windows webcam meeting auto-recorder.

Launch with: python main.py
Or build with: pyinstaller main.spec (after running install.bat)
"""
from __future__ import annotations

import logging
import sys
from pathlib import Path

# Configure logging FIRST (before any imports)
from app.config import LOG_DIR
LOG_DIR.mkdir(parents=True, exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.FileHandler(LOG_DIR / "app.log", encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ]
)

log = logging.getLogger(__name__)

# SECURITY: Enforce offline mode BEFORE any other imports
# This blocks all network access at the socket level
from app.offline_guard import enforce_offline_mode

# Comment out the next line if you need to download models (run download_models.bat instead)
# For production builds, ALWAYS keep this enabled
OFFLINE_MODE = True  # Set to False only during development if needed

if OFFLINE_MODE:
    try:
        enforce_offline_mode()
        log.info("🔒 OFFLINE MODE ACTIVE - No network access allowed")
    except Exception as e:
        log.error("Failed to enforce offline mode: %s", e)


def main():
    log.info("=" * 60)
    log.info("MeetingRecorder starting")
    log.info("=" * 60)

    from PySide6.QtWidgets import QApplication
    from app.app_state import AppState
    from app.ui import MainWindow
    from app import autostart

    app = QApplication(sys.argv)
    app.setApplicationName("MeetingRecorder")
    app.setOrganizationName("MeetingRecorder")

    state = AppState()
    state.start()

    # Apply autostart setting
    if state.s["start_with_windows"]:
        if not autostart.is_enabled():
            autostart.enable()
    else:
        if autostart.is_enabled():
            autostart.disable()

    window = MainWindow(state)
    if not state.s["start_minimized"]:
        window.show()

    # Also step the session manager from the main thread so session state updates
    from PySide6.QtCore import QTimer
    sm_timer = QTimer()
    sm_timer.timeout.connect(state.sm.step)
    sm_timer.start(50)  # 20 Hz

    exit_code = app.exec()
    state.shutdown()
    log.info("MeetingRecorder exiting")
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
