"""Subprocess pipes with bounded waits on Windows and POSIX."""

import os
import selectors
import time
from concurrent.futures import Future
from queue import SimpleQueue
from threading import Thread

if os.name == "nt":
    import ctypes
    import msvcrt
    from ctypes import wintypes

    _peek_pipe = ctypes.WinDLL("kernel32", use_last_error=True).PeekNamedPipe
    _peek_pipe.argtypes = (
        wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD,
        wintypes.LPDWORD, wintypes.LPDWORD, wintypes.LPDWORD,
    )
    _peek_pipe.restype = wintypes.BOOL


class TimedPipeReader:
    def __init__(self, stream):
        self.fd = stream.fileno()
        self.selector = None
        if os.name == "nt":
            self.handle = msvcrt.get_osfhandle(self.fd)
        else:
            self.selector = selectors.DefaultSelector()
            self.selector.register(stream, selectors.EVENT_READ)

    def read(self, size: int, timeout: float) -> bytes | None:
        """Return bytes, b'' at EOF, or None on timeout."""
        if self.selector is not None:
            if self.selector.select(timeout):
                return os.read(self.fd, size)
            return None

        # Windows selectors support sockets only. Read bytes already available
        # in the pipe so the read itself cannot block past the deadline.
        deadline = time.monotonic() + timeout
        available = wintypes.DWORD()
        while True:
            if not _peek_pipe(self.handle, None, 0, None, ctypes.byref(available), None):
                error = ctypes.get_last_error()
                if error in (38, 109, 232, 233):  # EOF, broken or disconnected pipe
                    return b""
                raise ctypes.WinError(error)
            if available.value:
                return os.read(self.fd, min(size, available.value))
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            time.sleep(min(0.001, remaining))

    def close(self):
        if self.selector is not None:
            self.selector.close()


class TimedPipeWriter:
    """Bound the wait for a child that stops consuming its stdin."""

    def __init__(self, stream):
        self.fd = stream.fileno()
        self.requests = SimpleQueue()
        self.thread = Thread(target=self._run, daemon=True, name="bot-stdin")
        self.thread.start()

    def _run(self):
        while (request := self.requests.get()) is not None:
            payload, result = request
            try:
                while payload:
                    written = os.write(self.fd, payload)
                    if not written:
                        raise BrokenPipeError("Child stdin accepted no bytes.")
                    payload = payload[written:]
                result.set_result(None)
            except OSError as exc:
                result.set_exception(exc)

    def write(self, payload: bytes, timeout: float):
        result = Future()
        self.requests.put((memoryview(payload), result))
        result.result(timeout=timeout)

    def close(self):
        self.requests.put(None)
        self.thread.join(timeout=0.3)

