"""Files of the room light in ``<data>/map/`` (contract, section 4): ``room.json``, ``room_state.json``, ``room_log.jsonl``.

``room.json`` is written by the caller (small, and the answer to a save must know whether it worked); the other two by the thread
``rzl-room-files``. Nothing is written, and no folder made, before there is something to write.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections import deque
from pathlib import Path
from typing import Callable, Optional, Sequence

from ..core.roomtypes import LOG_ROUTE_MAX, ROOM_SCHEMA, LogLine
from .mapstore import MAP_DIR
from .persistence import atomic_write

log = logging.getLogger("radar_zone_learner.room")

SETTINGS, STATE, LOG, OLD_LOG = "room.json", "room_state.json", "room_log.jsonl", "room_log.1.jsonl"
LOG_BYTES = 1_000_000
WARN_S = 3600.0
WAITING_MAX = 1000                       # lines that wait for a slow disk
EMPTY_LINE = LogLine(0, "", "").json()


def _json(data: dict) -> bytes:
    return json.dumps(data, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")


def clean_line(raw: object) -> Optional[dict]:
    """A line of the file as ``LogLine.json`` makes it, or None."""
    if not isinstance(raw, dict) or type(raw.get("ms")) is not int or not isinstance(raw.get("kind"), str) or not isinstance(raw.get("text"), str):
        return None
    return {k: raw.get(k, v) for k, v in EMPTY_LINE.items()}


class RoomStore:
    def __init__(self, data_dir: Path) -> None:
        self.dir = Path(data_dir) / MAP_DIR
        self.damaged = False                         # ``room.json`` could not be read at the start
        self.failed = False                          # the last write of the thread did not work
        self._cond = threading.Condition()
        self._lines: deque = deque(maxlen=WAITING_MAX)
        self._state: Optional[dict] = None
        self._stopping = False
        self._thread: Optional[threading.Thread] = None
        self._recent: Optional[deque] = None         # the last lines, as JSON values
        self._warned: Optional[float] = None

    # ------------------------------------------------------------ settings
    def load_settings(self) -> Optional[dict]:
        path = self.dir / SETTINGS
        try:
            data = path.read_bytes()
        except FileNotFoundError:
            return None
        except OSError as exc:
            log.error("%s cannot be read: %s", SETTINGS, exc.__class__.__name__)
            self.damaged = True
            return None
        try:
            out = json.loads(data.decode("utf-8"))
        except (ValueError, RecursionError):
            out = None
        if not isinstance(out, dict):
            self.unusable()
            return None
        schema = out.get("schema")
        if isinstance(schema, int) and schema > ROOM_SCHEMA:
            log.warning("%s was written by a newer version of this app: it is kept as %s.newer", SETTINGS, SETTINGS)
            self._aside(lambda to: atomic_write(to, data), "newer")
        return out

    def unusable(self) -> None:
        """What is in ``room.json`` is no settings."""
        log.error("%s is damaged: the room light is off until it is set up again", SETTINGS)
        self.damaged = True
        self._aside(lambda to: (self.dir / SETTINGS).replace(to), "corrupt")

    def _aside(self, do: Callable[[Path], object], suffix: str) -> None:
        try:
            do(self.dir / (SETTINGS + "." + suffix))
        except OSError as exc:
            log.error("%s cannot be kept: %s", SETTINGS, exc.__class__.__name__)

    def save_settings(self, data: dict) -> None:
        """OSError when it cannot be written: the old file stays."""
        self.dir.mkdir(parents=True, exist_ok=True)
        atomic_write(self.dir / SETTINGS, _json(data))
        self.damaged = False

    # ------------------------------------------------------------ what must survive a restart
    def load_state(self) -> Optional[dict]:
        try:
            out = json.loads((self.dir / STATE).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError, RecursionError):
            log.warning("%s cannot be read: the room light starts afresh", STATE)
            return None
        return out if isinstance(out, dict) else None

    def put_state(self, make: Callable[[], dict]) -> None:
        """``make`` is called here, on the worker; the thread writes the newest."""
        data = make()
        with self._cond:
            self._state = data
            self._cond.notify()

    # ------------------------------------------------------------ the log
    def append(self, lines: Sequence[LogLine]) -> None:
        with self._cond:
            recent = self._load_recent()
            for line in lines:
                recent.append(line.json())
                self._lines.append(line.json())
            self._cond.notify()

    def tail(self, n: int) -> list:
        """At most ``LOG_ROUTE_MAX`` lines, the newest first."""
        with self._cond:
            recent = self._load_recent()
            return [recent[-i] for i in range(1, min(n, len(recent)) + 1)]

    def _load_recent(self) -> deque:
        if self._recent is None:
            self._recent = deque(maxlen=LOG_ROUTE_MAX)
            for name in (OLD_LOG, LOG):
                try:
                    with open(self.dir / name, encoding="utf-8", errors="replace") as f:
                        for text in f:
                            try:
                                line = clean_line(json.loads(text))
                            except (ValueError, RecursionError):
                                continue
                            if line is not None:
                                self._recent.append(line)
                except FileNotFoundError:
                    pass
                except OSError as exc:
                    log.warning("%s cannot be read: %s", name, exc.__class__.__name__)
        return self._recent

    # ------------------------------------------------------------ the thread
    def start(self) -> None:
        if self._thread is None:
            self._stopping = False
            self._thread = threading.Thread(target=self._run, name="rzl-room-files", daemon=True)
            self._thread.start()

    def stop(self, last_state: Optional[dict]) -> None:
        with self._cond:
            if last_state is not None:
                self._state = last_state
            self._stopping = True
            self._cond.notify()
        if self._thread is not None:
            self._thread.join(2.0)
            self._thread = None

    def _run(self) -> None:
        while True:
            with self._cond:
                while not self._lines and self._state is None and not self._stopping:
                    self._cond.wait()
                lines, state, last = list(self._lines), self._state, self._stopping
                self._lines.clear()
                self._state = None
            try:
                if lines or state is not None:
                    self.dir.mkdir(parents=True, exist_ok=True)
                    if lines:
                        self._write_lines(lines)
                    if state is not None:
                        atomic_write(self.dir / STATE, _json(state))
                    self.failed = False
            except (OSError, ValueError) as exc:         # ValueError: a value JSON cannot hold
                self.failed = True
                now = time.monotonic()
                if self._warned is None or now - self._warned >= WARN_S:
                    self._warned = now
                    log.warning("the state or the log of the room light cannot be written: %s", exc.__class__.__name__)
            if last:
                return

    def _write_lines(self, lines: list) -> None:
        path = self.dir / LOG
        data = b"".join(_json(line) + b"\n" for line in lines)
        try:
            with open(path, "rb") as f:                  # a line cut off by a power failure must not swallow the next one
                size = f.seek(0, os.SEEK_END)
                if size:
                    f.seek(size - 1)
                    data = data if f.read(1) == b"\n" else b"\n" + data
        except FileNotFoundError:
            size = 0
        if size and size + len(data) > LOG_BYTES:
            os.replace(path, self.dir / OLD_LOG)
        with open(path, "ab") as f:
            f.write(data)


__all__ = ["RoomStore"]
