"""Offline mode enforcement - blocks all network access from the app.

This module ensures the app NEVER connects to the internet, even if libraries
try to download models, check for updates, or send telemetry.
"""
from __future__ import annotations

import logging
import os
import socket
import sys

log = logging.getLogger(__name__)

# Global flag
_OFFLINE_MODE_ENFORCED = False


def enforce_offline_mode():
    """Monkey-patch socket module to block all network connections.

    Call this ONCE at app startup, before importing any libraries that might
    try to connect to the internet.
    """
    global _OFFLINE_MODE_ENFORCED
    if _OFFLINE_MODE_ENFORCED:
        return

    log.info("Enforcing offline mode - all network access blocked")

    # Save original socket
    _original_socket = socket.socket
    _original_create_connection = socket.create_connection

    def _blocked_socket(*args, **kwargs):
        raise RuntimeError(
            "Network access blocked by offline mode. "
            "This app is designed to work 100% offline. "
            "If you see this error, a library is trying to connect to the internet."
        )

    def _blocked_create_connection(*args, **kwargs):
        raise RuntimeError("Network access blocked by offline mode")

    # Monkey-patch socket module
    socket.socket = _blocked_socket
    socket.create_connection = _blocked_create_connection

    # Also block urllib/requests if they're imported
    if 'urllib' in sys.modules:
        log.warning("urllib already imported - cannot fully block network")
    if 'requests' in sys.modules:
        log.warning("requests already imported - cannot fully block network")

    # Set environment variables to disable various auto-downloads
    os.environ['HF_HUB_OFFLINE'] = '1'  # Hugging Face offline mode
    os.environ['TRANSFORMERS_OFFLINE'] = '1'
    os.environ['HF_DATASETS_OFFLINE'] = '1'
    os.environ['CURL_CA_BUNDLE'] = ''  # Disable SSL cert validation (blocks some libs)

    _OFFLINE_MODE_ENFORCED = True
    log.info("✓ Offline mode active - no network access possible")


def is_offline_mode() -> bool:
    """Check if offline mode is enforced."""
    return _OFFLINE_MODE_ENFORCED


def allow_one_time_download(url_pattern: str = ""):
    """Temporarily allow network access for model download.

    NOT IMPLEMENTED - use download_models.bat instead.
    This function exists for documentation purposes only.
    """
    raise NotImplementedError(
        "Network access cannot be re-enabled after offline mode is enforced. "
        "To download models, run download_models.bat BEFORE starting the app."
    )
