"""A function call from another thread, done on the worker thread (FROZEN). The worker owns every core object; this is the only way in.

``Service.step`` runs a ``WorkerCall`` it finds in its queue. The function must be quick (no network).
"""
from __future__ import annotations

import queue
import threading
from typing import Callable


class WorkerBusy(Exception):
    """The worker did not answer in time; the router makes 503 of it."""


class WorkerCall:
    def __init__(self, fn: Callable, args: tuple) -> None:
        self._fn = fn
        self._args = args
        self._done = threading.Event()
        self._lock = threading.Lock()
        self._state = "waiting"                      # -> "running" -> "done", or "given_up"
        self._result = None
        self._error = None

    def run(self) -> None:
        """On the worker. An exception goes to the caller, not to the worker's loop."""
        with self._lock:
            if self._state != "waiting":
                return                               # nobody waits for it any more: do not change anything behind their back
            self._state = "running"
        try:
            self._result = self._fn(*self._args)
        except Exception as exc:
            self._error = exc
        self._state = "done"
        self._done.set()

    def wait(self, timeout_s: float):
        if not self._done.wait(timeout_s):
            with self._lock:
                if self._state == "waiting":
                    self._state = "given_up"
                    raise WorkerBusy("the app is busy, nothing was changed")
            if not self._done.wait(timeout_s):       # it has begun: the answer must say what happened
                raise WorkerBusy("the app is busy, the change may still be made")
        if self._error is not None:
            raise self._error
        return self._result


class WorkerCaller:
    def __init__(self, events: "queue.Queue", timeout_s: float = 5.0) -> None:
        self.events = events
        self.timeout_s = timeout_s

    def __call__(self, fn: Callable, *args):
        c = WorkerCall(fn, args)
        try:
            self.events.put(c, timeout=self.timeout_s)
        except queue.Full:
            raise WorkerBusy("the app is busy, nothing was changed") from None
        return c.wait(self.timeout_s)
