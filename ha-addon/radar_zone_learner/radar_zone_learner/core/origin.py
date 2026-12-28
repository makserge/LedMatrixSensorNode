"""Who switched a lamp, for the room light (contract 7.6, O1 to O8). Pure.

``Sent`` is a command of the app that may still explain a state; ``Origins`` keeps what Home Assistant and the labels have said.
"""
from __future__ import annotations

from collections import Counter, deque
from dataclasses import dataclass
from typing import Optional, Sequence

from .roomtypes import (ALARM_FADE_MS, CONFIRM_MS, HA_GRACE_MS, LABEL_MS, LATE_STEP, LATE_STEP_MS, LEVEL_NOISE, LEVEL_TOL, O_ALARM, O_AUTOMATION, O_HA_USER, O_UNKNOWN,
                        O_WALL, O_ZONE_LIST, STEP_AHEAD, STEP_BACK, SUPERSEDED_MS, Command, Ctx, LampState)

O_GRACE = ""                             # O1: Home Assistant or the app has just started; it is nobody's
MARKS = 200
SURE_USER = 2                            # so many commands carried this user: anybody else is not the app


@dataclass(slots=True)
class Sent:
    """A command on its way, or done not long ago."""
    cmd: Command
    mono: int                            # when it was sent
    tries: int = 1
    matched: bool = False                # a state on its way was seen
    done: bool = False                   # its target was seen
    replaced: Optional[int] = None       # a newer command came
    halted: bool = False
    cut: bool = False                    # somebody else changed the lamp in the middle of the fade: one more step may be on its way
    seen: Optional[float] = None         # the last level of the lamp on this way; None = not known
    moved: bool = False                  # a level on the way was seen before the target
    told: bool = False                   # the lamp makes the fade itself and has told the target first: the levels of the way still come

    @property
    def end(self) -> int:
        return self.mono + self.cmd.fade_ms

    def usable(self, mono: int) -> bool:
        """Can it still explain a state?"""
        return mono <= self.end + CONFIRM_MS and (self.replaced is None or mono - self.replaced <= SUPERSEDED_MS)

    def reached(self, on: bool, level: Optional[float]) -> bool:
        if on != self.cmd.on:
            return False
        return not on or level is None or self.cmd.level is None or abs(level - self.cmd.level) <= LEVEL_TOL

    def expected(self, mono: int) -> float:
        """Where the fade should be now."""
        to = float(self.cmd.level or 100) if self.cmd.on else 0.0
        return self.cmd.from_level + (to - self.cmd.from_level) * (min(1.0, (mono - self.mono) / self.cmd.fade_ms) if self.cmd.fade_ms else 1.0)

    def in_time(self, level: float, mono: int) -> bool:
        """Not against the direction of the fade and not far ahead of it. Behind it is a slow lamp."""
        if not self.cmd.fade_ms or self.told:
            return True
        up = 1 if (self.cmd.level or 0) > self.cmd.from_level else -1
        if self.seen is not None and (self.seen - level) * up > STEP_BACK:
            return False
        return (level - self.expected(mono)) * up <= STEP_AHEAD

    def _next_step(self, level: Optional[float], mono: int) -> bool:
        """After ``cut``: the step that was already on its way. The level it had before is somebody who switches it on again."""
        up = 1 if (self.cmd.level or 0) > self.cmd.from_level else -1
        return (level is not None and self.seen is not None and self.replaced is not None and mono - self.replaced <= LATE_STEP_MS
                and 0.5 < (level - self.seen) * up <= LATE_STEP and self.in_time(level, mono))

    def explains(self, state: LampState, mono: int) -> bool:
        """On the way from the start to the target?"""
        if self.cut:
            return state.on and self._next_step(state.level, mono)
        if self.done and mono > self.end + SUPERSEDED_MS:
            return self.reached(state.on, state.level)       # the way is over
        if self.cmd.on:
            if not state.on:
                return False
            if state.level is None or self.cmd.level is None:
                return True
            lo, hi = sorted((self.cmd.from_level, float(self.cmd.level)))
            return lo - LEVEL_TOL <= state.level <= hi + LEVEL_TOL and (self.reached(True, state.level) or self.in_time(state.level, mono))
        if not state.on:
            return True
        return 0 < self.cmd.fade_ms and mono <= self.end + SUPERSEDED_MS and (
            state.level is None or (state.level <= self.cmd.from_level + LEVEL_TOL and self.in_time(state.level, mono)))


def differs(on: bool, level: Optional[float], state: LampState) -> bool:
    """Is this state a change?"""
    if on != state.on:
        return True
    return on and level is not None and state.level is not None and abs(level - state.level) > LEVEL_NOISE


def own(sent: Sequence[Sent], state: LampState, mono: int) -> Optional[Sent]:
    """O2: the command this state belongs to; ``sent`` is in the order of sending."""
    if not sent:
        return None
    newest = sent[-1]
    if state.resync and not newest.done and not newest.halted and newest.reached(state.on, state.level):
        return newest                                        # told only after a gap in the stream
    if newest.usable(mono) and state.on != newest.cmd.on and not newest.explains(state, mono):
        return None                                          # against the newest command: somebody else
    return next((s for s in reversed(sent) if s.usable(mono) and s.explains(state, mono)), None)


class Origins:
    def __init__(self) -> None:
        self.marks: deque = deque(maxlen=MARKS)              # (kind, name, context id)
        self.zone_marks: dict = {}                           # role -> mono
        self.labels: dict = {}                               # role -> [(kind, mono)]
        self.users: Counter = Counter()                      # user -> how many commands of the app he was seen to carry out
        self.lost = True                                     # nothing is known of Home Assistant yet
        self.restarted = False
        self.grace: Optional[int] = None                     # until

    # ------------------------------------------------------------ input
    def mark(self, kind: str, name: str, ctx: Ctx, roles: tuple, mono: int) -> None:
        if kind in ("automation", "script"):
            self.marks.append((kind, name, ctx.id))
        elif kind == "zone_list":
            self.zone_marks.update((r, mono) for r in roles)
        elif kind == "restarted":
            self.restarted = self.lost = True
        elif kind == "lost":
            self.lost = True
        elif kind == "back":
            self.lost = False
            if self.restarted:
                self.restarted, self.grace = False, mono + HA_GRACE_MS

    def label(self, role: str, kind: str, mono: int) -> None:
        self.labels[role] = [(k, t) for k, t in self.labels.get(role, ()) if mono - t <= LABEL_MS] + [(kind, mono)]

    def in_grace(self, mono: int) -> bool:
        return self.restarted or (self.grace is not None and mono < self.grace)

    @property
    def own_user(self) -> str:
        """The user the app's own calls carry, "" = not known."""
        return self.users.most_common(1)[0][0] if self.users else ""

    def stranger(self, ctx: Ctx) -> bool:
        """Surely somebody in Home Assistant, whatever the level says."""
        own_user = self.own_user
        return bool(ctx.user) and not ctx.parent and self.users[own_user] >= SURE_USER and ctx.user != own_user

    def labelled(self, role: str, after: int, mono: int) -> bool:
        """A label that no change before ``after`` has used up."""
        return any(t > after and abs(mono - t) <= LABEL_MS for _, t in self.labels.get(role, ()))

    # ------------------------------------------------------------ O3 to O8
    def foreign(self, role: str, state: LampState, mono: int, alarm: Optional[int]) -> tuple:
        """(origin, name) of a change that is not the app's. ``alarm``: when a light alarm began on this lamp."""
        labels = [k for k, t in reversed(self.labels.get(role, ())) if abs(mono - t) <= LABEL_MS]
        if O_WALL in labels:
            return O_WALL, ""
        zone, ctx = self.zone_marks.get(role), state.ctx
        if zone is not None and 0 <= mono - zone <= CONFIRM_MS:
            return O_ZONE_LIST, ""
        for _, name, cid in reversed(self.marks):
            if cid and cid in (ctx.id, ctx.parent):
                return O_AUTOMATION, name
        if ctx.parent and not ctx.user:
            return O_AUTOMATION, ""
        if ctx.user and ctx.user != self.own_user:
            return O_HA_USER, ""
        if labels:
            return labels[0], ""
        if alarm is not None and state.on and mono - alarm <= ALARM_FADE_MS:
            return O_ALARM, ""
        return O_UNKNOWN, ""
