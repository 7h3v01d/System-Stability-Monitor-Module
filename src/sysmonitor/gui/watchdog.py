"""Logs any freeze of the window, with what it was doing at the time."""

import logging
import sys
import threading
import time
import traceback

from PySide6.QtCore import QTimer

log = logging.getLogger(__name__)


class StallWatchdog:
    LIMIT = 0.5  # seconds

    def __init__(self, parent):
        self._beat = time.monotonic()
        self._stack = ""
        self._main = threading.get_ident()
        self._stop = threading.Event()
        self._timer = QTimer(parent)
        self._timer.timeout.connect(self._on_beat)
        self._timer.start(100)
        threading.Thread(target=self._watch, daemon=True).start()

    def _on_beat(self):
        now = time.monotonic()
        gap, self._beat = now - self._beat, now
        if gap > self.LIMIT:
            log.warning("Window froze for %.1f s%s", gap, self._stack)
        self._stack = ""

    def _watch(self):
        while not self._stop.wait(0.1):
            if not self._stack and time.monotonic() - self._beat > self.LIMIT:
                frame = sys._current_frames().get(self._main)
                if frame:
                    self._stack = "\n" + "".join(traceback.format_stack(frame))

    def stop(self):
        self._stop.set()
        self._timer.stop()
