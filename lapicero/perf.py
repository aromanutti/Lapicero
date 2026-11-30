"""Opt-in log of slow Qt events, for finding lag on a real machine and tablet.

Set LAPICERO_PERF_LOG to a file path before starting Lapicero; every event that
takes longer than SLOW_MS to handle is appended there with its type, receiver
and duration. Without the variable nothing is measured.
"""

import os
import time

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication

SLOW_MS = 8.0  # Above half a 60 Hz frame.


class TimedApplication(QApplication):
    """QApplication that logs events slower than SLOW_MS to a file."""

    def __init__(self, argv, log_path):
        super().__init__(argv)
        self._log = open(log_path, "a", encoding="utf-8", buffering=1)
        self._depth = 0
        self._log.write(f"--- Lapicero started {time.strftime('%Y-%m-%d %H:%M:%S')}\n")

    def notify(self, receiver, event):
        self._depth += 1
        start = time.perf_counter()
        try:
            return super().notify(receiver, event)
        finally:
            self._depth -= 1
            elapsed = (time.perf_counter() - start) * 1000
            if elapsed >= SLOW_MS:
                try:
                    kind = QEvent.Type(event.type()).name
                except ValueError:
                    kind = str(int(event.type()))
                name = receiver.objectName() if hasattr(receiver, "objectName") else ""
                self._log.write(f"{time.strftime('%H:%M:%S')} {elapsed:7.1f} ms depth={self._depth} "
                                f"{kind} -> {type(receiver).__name__}{f' ({name})' if name else ''}\n")


def create_application(argv):
    """A plain QApplication, or a TimedApplication when LAPICERO_PERF_LOG is set."""
    path = os.environ.get("LAPICERO_PERF_LOG")
    return TimedApplication(argv, path) if path else QApplication(argv)
