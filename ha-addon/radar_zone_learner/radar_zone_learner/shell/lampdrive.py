"""The calls that switch the lamps of the room light (contract, section 6.3): one thread and one mailbox per lamp.

The newest command of a lamp wins, also in the middle of a fade; a slow or dead lamp delays no other. ``send`` and ``halt`` return at once.
A command that a newer one or ``halt`` replaced has no ``Result``.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Callable, Optional

from ..core.roomtypes import Command, Result
from .haapi import HaError

log = logging.getLogger("radar_zone_learner.room")

TRANSITION = 32                          # ``supported_features`` of a light
STEP_S = 0.5
MAX_CALLS = 40
RETRY_S = 2.0


def steps(cmd: Command) -> list:
    """[(seconds after the start, percent; 0 = off)] of a fade the lamp cannot make itself."""
    fade = max(0.0, cmd.fade_ms / 1000.0)
    begin, end = max(0.0, min(100.0, cmd.from_level)), cmd.level if cmd.on else 0
    room = min(MAX_CALLS, int(fade / STEP_S) + 1)
    if begin < 1 and end:                            # from off: the first call is 1 %
        n = max(1, min(room, end))
        return [(fade * i / (n - 1), round(1 + (end - 1) * i / (n - 1))) for i in range(n)] if n > 1 else [(0.0, end)]
    n = max(1, min(room, int(abs(end - begin))))
    out = []
    for i in range(n):
        level = end if i == n - 1 else round(begin + (end - begin) * (i + 1) / n)
        out.append((fade * i / (n - 1) if n > 1 else 0.0, level if i == n - 1 else max(1, level)))
    return out


class _Lamp:
    def __init__(self, drive: "LampDrive", role: str) -> None:
        self.drive = drive
        self.cond = threading.Condition()
        self.box: Optional[Command] = None
        self.serial = 0                              # changes with every command and halt
        self.thread = threading.Thread(target=self._run, name="rzl-room-" + role, daemon=True)
        self.thread.start()

    def put(self, cmd: Optional[Command]) -> None:
        with self.cond:
            self.serial += 1
            self.box = cmd
            self.cond.notify_all()

    def _run(self) -> None:
        while True:
            with self.cond:
                while self.box is None and not self.drive.stopped:
                    self.cond.wait()
                if self.drive.stopped:
                    return
                cmd, self.box, mine = self.box, None, self.serial
            try:
                result = self._do(cmd, mine)
            except Exception:                        # a bug here must not end the thread
                log.exception("error while switching a lamp")
                result = Result(cmd.id, False, "Something went wrong in the app; see its log.")
            with self.cond:
                current = self.serial == mine
            if result is not None and current and not self.drive.stopped:
                self.drive.done(result)

    def _pause(self, seconds: float, mine: int) -> bool:
        """False: something newer came, or the app stops."""
        if seconds > 0 and self.drive.sleep is not None:
            self.drive.sleep(seconds)
            seconds = 0
        with self.cond:
            return not self.cond.wait_for(lambda: self.serial != mine or self.drive.stopped, max(0.0, seconds))

    def _do(self, cmd: Command, mine: int) -> Optional[Result]:
        features = self.drive.features.get(cmd.role)
        light = cmd.entity_id.startswith("light.")
        try:
            if not light or cmd.fade_ms <= 0 or (cmd.on and cmd.level is None):
                if not self._call(cmd, mine, cmd.level if cmd.on else 0):
                    return None
            elif features is not None and features & TRANSITION:
                if not self._call(cmd, mine, cmd.level if cmd.on else 0, cmd.fade_ms / 1000.0):
                    return None
            elif not self._fade(cmd, mine):
                return None
        except HaError as exc:
            return Result(cmd.id, False, exc.text)
        return Result(cmd.id, True)

    def _fade(self, cmd: Command, mine: int) -> bool:
        clock = self.drive.monotonic
        plan, zero, sent = steps(cmd), clock(), None
        for i, (at, level) in enumerate(plan):
            if i + 1 < len(plan) and clock() - zero >= plan[i + 1][0]:
                continue                             # a slow call took the time of this step
            due = zero + at if sent is None else max(zero + at, sent + STEP_S)
            if not self._pause(due - clock(), mine):
                return False
            sent = clock()
            if not self._call(cmd, mine, level):
                return False
        return True

    def _call(self, cmd: Command, mine: int, level: Optional[int], transition_s: float = 0.0) -> bool:
        """``level``: 0 = off, None = just on. False: replaced meanwhile. ``HaError`` when it was not done."""
        light = cmd.entity_id.startswith("light.")
        service = ("light" if light else "switch") + (".turn_off" if level == 0 else ".turn_on")
        data = {"brightness_pct": level} if light and level else {}
        if transition_s:
            data["transition"] = round(transition_s, 1)
        for last in (False, True):
            if not self._pause(0, mine):
                return False
            try:
                self.drive.api.call(service, {"entity_id": cmd.entity_id}, data, watched=False)
                return True
            except HaError as exc:
                if exc.kind == "unsure":             # it may have been done: the state of the lamp decides
                    return True
                if exc.kind != "unreachable" or last:
                    raise
            if not self._pause(RETRY_S, mine):
                return False
        return False


class LampDrive:
    """``roomtypes.LampPort``. ``done`` is called on the threads of the lamps."""

    def __init__(self, api, done: Callable[[Result], None], *, monotonic: Callable[[], float] = time.monotonic,
                 sleep: Optional[Callable[[float], None]] = None) -> None:
        self.api = api
        self.done = done
        self.monotonic = monotonic
        self.sleep = sleep                           # tests only; None: a wait that a newer command ends
        self.features: dict = {}                     # role -> ``supported_features``
        self.stopped = True
        self._lamps: dict = {}

    def abilities(self, role: str, attributes: dict) -> None:
        """Any thread. A lamp that is unavailable does not say it: what was known stays."""
        v = attributes.get("supported_features")
        if isinstance(v, int) and not isinstance(v, bool):
            self.features[role] = v

    def start(self) -> None:
        self.stopped = False

    def halt_all(self) -> None:
        """Ends every thread without waiting for it."""
        self.stopped = True
        for lamp in self._lamps.values():
            lamp.put(None)

    def stop(self) -> None:
        self.halt_all()
        end = time.monotonic() + 2.0
        for lamp in self._lamps.values():            # one that waits for an answer of Home Assistant stays: it is a daemon
            lamp.thread.join(max(0.0, end - time.monotonic()))
        self._lamps = {}

    def send(self, command: Command) -> None:
        if self.stopped:
            return
        lamp = self._lamps.get(command.role)
        if lamp is None:
            lamp = self._lamps[command.role] = _Lamp(self, command.role)
        lamp.put(command)

    def halt(self, role: str) -> None:
        if role in self._lamps:
            self._lamps[role].put(None)


__all__ = ["LampDrive", "steps"]
