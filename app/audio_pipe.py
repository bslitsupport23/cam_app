"""Private one-shot pipe that carries live microphone audio into ffmpeg.

Windows: a named pipe with a random 128-bit name, a DACL that admits only
         the current user, a single instance, PIPE_REJECT_REMOTE_CLIENTS (no
         access over the network), and a check that the connected client is
         exactly our ffmpeg process.
POSIX:   a FIFO inside a private 0700 temp folder (used by the test-suite).
"""
from __future__ import annotations

import errno
import os
import secrets
import shutil
import tempfile
import time

from .security import winapi


class PipeSecurityError(Exception):
    pass


class _WinPipe:
    PIPE_ACCESS_OUTBOUND = 0x00000002
    FILE_FLAG_FIRST_PIPE_INSTANCE = 0x00080000
    PIPE_TYPE_BYTE = 0x0
    PIPE_WAIT = 0x0
    PIPE_REJECT_REMOTE_CLIENTS = 0x00000008
    ERROR_PIPE_CONNECTED = 535

    def __init__(self):
        import _winapi
        self._w = _winapi
        self.path = r"\\.\pipe\MeetingRecorder-" + secrets.token_hex(16)
        self._h = winapi.create_private_pipe(
            self.path,
            self.PIPE_ACCESS_OUTBOUND | self.FILE_FLAG_FIRST_PIPE_INSTANCE,
            self.PIPE_TYPE_BYTE | self.PIPE_WAIT | self.PIPE_REJECT_REMOTE_CLIENTS,
            1 << 20)
        self._connected = False
        self._closed = False

    def accept(self, expected_pid: int | None):
        try:
            self._w.ConnectNamedPipe(self._h, False)
        except OSError as e:
            if getattr(e, "winerror", None) != self.ERROR_PIPE_CONNECTED:
                raise
        if self._closed:
            raise PipeSecurityError("pipe closed before ffmpeg connected")
        self._connected = True
        pid = winapi.pipe_client_pid(self._h)
        if expected_pid is not None and pid != expected_pid:
            self.close()
            raise PipeSecurityError(f"unexpected process (pid {pid}) connected to the audio pipe")

    def write(self, data: bytes):
        view = memoryview(data)
        while len(view):
            n, err = self._w.WriteFile(self._h, view.tobytes())
            if err:
                raise BrokenPipeError(err)
            view = view[n:]

    def close(self):
        if self._closed:
            return
        self._closed = True
        if not self._connected:
            # unblock a thread still waiting in ConnectNamedPipe
            try:
                h = self._w.CreateFile(self.path, self._w.GENERIC_READ, 0, self._w.NULL,
                                       self._w.OPEN_EXISTING, 0, self._w.NULL)
                self._w.CloseHandle(h)
            except OSError:
                pass
        else:
            winapi.flush_handle(self._h)  # wait until ffmpeg has read everything
        try:
            self._w.CloseHandle(self._h)
        except OSError:
            pass


class _FifoPipe:
    def __init__(self):
        self._dir = tempfile.mkdtemp(prefix="mr-")
        os.chmod(self._dir, 0o700)
        self.path = os.path.join(self._dir, "audio.fifo")
        os.mkfifo(self.path, 0o600)
        self._fd = None
        self._closed = False

    def accept(self, expected_pid: int | None, timeout: float = 20.0):
        deadline = time.monotonic() + timeout
        while True:
            if self._closed:
                raise PipeSecurityError("pipe closed before ffmpeg connected")
            try:
                fd = os.open(self.path, os.O_WRONLY | os.O_NONBLOCK)
                break
            except OSError as e:
                if e.errno != errno.ENXIO or time.monotonic() > deadline:
                    raise
                time.sleep(0.02)
        os.set_blocking(fd, True)
        self._fd = fd

    def write(self, data: bytes):
        view = memoryview(data)
        while len(view):
            n = os.write(self._fd, view)
            view = view[n:]

    def close(self):
        if self._closed:
            return
        self._closed = True
        if self._fd is not None:
            try:
                os.close(self._fd)
            except OSError:
                pass
        shutil.rmtree(self._dir, ignore_errors=True)


def create():
    return _WinPipe() if winapi.IS_WINDOWS else _FifoPipe()
