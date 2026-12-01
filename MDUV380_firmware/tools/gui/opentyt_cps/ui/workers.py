# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
"""Running work off the UI thread.

All serial, USB and subprocess work goes through a Jobs instance: `jobs.radio(...)` queues radio work on one
thread (so two commands never interleave on the port), `jobs.process(...)` runs long tasks (builds, flashes)
on another, and `jobs.background(...)` is for quick polls. Results come back to the UI thread through signals.
"""
import threading
import traceback

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal


class LogBus(QObject):
    """One log for the whole app. `log()` may be called from any thread."""
    message = Signal(str, str)      # kind, text

    def log(self, kind, text):
        self.message.emit(kind, text)


class _Signals(QObject):
    done = Signal(object)
    failed = Signal(object)         # the exception
    finished = Signal()


class _Job(QRunnable):
    def __init__(self, fn, args, kwargs):
        super().__init__()
        self.fn, self.args, self.kwargs = fn, args, kwargs
        self.signals = _Signals()
        self.setAutoDelete(True)

    def run(self):
        try:
            result = self.fn(*self.args, **self.kwargs)
        except BaseException as e:   # noqa: BLE001 -- every failure must reach the UI, not kill the thread
            e.traceback_text = traceback.format_exc()
            self.signals.failed.emit(e)
        else:
            self.signals.done.emit(result)
        finally:
            self.signals.finished.emit()


class Jobs(QObject):
    busy_changed = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._radio = QThreadPool(self)
        self._radio.setMaxThreadCount(1)
        self._process = QThreadPool(self)
        self._process.setMaxThreadCount(1)
        self._background = QThreadPool(self)
        self._background.setMaxThreadCount(2)
        self._busy = 0
        self._lock = threading.Lock()
        self._keep = set()          # signal objects alive until their job ends

    def _submit(self, pool, fn, args, kwargs, on_done, on_error, counts):
        job = _Job(fn, args, kwargs)
        sig = job.signals
        self._keep.add(sig)
        if on_done:
            sig.done.connect(on_done)
        if on_error:
            sig.failed.connect(on_error)
        if counts:
            self._set_busy(+1)
            sig.finished.connect(lambda: self._set_busy(-1))
        sig.finished.connect(lambda: self._keep.discard(sig))
        pool.start(job)

    def _set_busy(self, delta):
        before = self._busy > 0
        self._busy += delta
        if (self._busy > 0) != before:
            self.busy_changed.emit(self._busy > 0)

    @property
    def busy(self):
        return self._busy > 0

    def radio(self, fn, *args, on_done=None, on_error=None, **kwargs):
        self._submit(self._radio, fn, args, kwargs, on_done, on_error, True)

    def process(self, fn, *args, on_done=None, on_error=None, **kwargs):
        self._submit(self._process, fn, args, kwargs, on_done, on_error, True)

    def background(self, fn, *args, on_done=None, on_error=None, **kwargs):
        self._submit(self._background, fn, args, kwargs, on_done, on_error, False)

    def wait(self, msecs=5000):
        for pool in (self._radio, self._process, self._background):
            pool.waitForDone(msecs)
