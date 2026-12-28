"""One decision for the lamps of a room (contract, section 7). Pure: time, people, light and lamps come in, commands and log lines go out.

Every call: the time first, then the input into the memory, then the table of 7.5 once (``_rules``), then the outputs. ``RoomLight`` holds what
belongs to lamps and to wishes of people (holds, ``wish``, ``quiet``, alarms); people are in ``roompresence``, light in ``roomdark``, and who
switched a lamp in ``origin``.
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass
from typing import Optional, Sequence, Union

from . import origin as G
from .roomdark import RoomDark
from .roompresence import E_ARRIVAL, E_AWAKE, E_DEPARTED, E_EMPTY, E_EXPIRED, E_SLEEPER, Presence
from .roomtypes import (ACTIVE, ALARM_KEEP_MS, AWAY_AFTER_OFF_MS, AWAY_MS, BED_LIKELY_MS, BEDTIME_SEC, BLIND_OFF_MS, CEILING, CONFIRM_MS, CORNICE, FADE_LIGHT_MS,
                        FADE_NOW_MS, FADE_PLACE_MS, FOREIGN, HABIT_MS, K_ARRIVAL, K_PATH, K_SOFT, K_STANDBY, K_WORK, KINDS, LABEL_KINDS, LABEL_MS, LEVEL_NOISE, LEVEL_TOL,
                        MORNING_SEC, NOON_SEC, O_ALARM, O_HA_USER, O_UNKNOWN, O_ZONE_LIST, ORIGINS, PLACES, QUIET_DESK_MS, REST_MS,
                        RETRY_MS, ROLES, ROUND_TOL, RULES, SCONCE, SLEPT_MS, STEP_LABEL, WISH_MS, WISH_SEEN_MS, Areas, Command, CoreView, HaMark, Halt, LabelSeen, LampCfg, LampState, LampView,
                        LightReading, LogLine, Now, Out, Result, RoomSettings, SaveState, Sight, SunReading)

DAY_MS = 86_400_000
AWAY_MAX_MS = 7 * DAY_MS                 # an age grows by at most this while the app was not running
CONFLICT_MS = DAY_MS
BUSY_ARRIVALS, HOUR_MS = 30, 3_600_000
FAULT_SHOWN_MS = 30_000
EARLY_OFF_MS = 500
FLOOR_MAX = 25.0                         # a lamp that cannot be made fainter than this counts as faint all the same
STEP_LOG_MS = 10_000                     # further steps of somebody else's fade are not logged

NAMES = {CEILING: "ceiling light", SCONCE: "sconce", CORNICE: "cornice"}
WHO = {"wall": "at the wall switch", "wave": "with a wave at the panel", "voice": "by voice", "alarm": "by the light alarm", "panel": "at the panel",
       O_HA_USER: "in Home Assistant", O_UNKNOWN: "by hand or by something unknown", O_ZONE_LIST: "by a list of actions of a zone"}


def _took(ms: int) -> str:
    s = max(0, ms) // 1000
    return f"{s} s" if s < 120 else f"{s // 60} min" if s < 7200 else f"{s // 3600} h"


def _clock(sec: int) -> str:
    return "%02d:%02d" % (sec // 3600 % 24, sec // 60 % 60)


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:]


@dataclass(slots=True)
class _Hold:
    mono: int
    origin: str
    name: str
    sec: int                             # time of day, for the page


@dataclass(slots=True)
class _Way:
    """A command that was not seen done yet: what was lit before it, and where it leads."""
    was: tuple                           # (on, level, kind, changed_w) before it
    start: float
    on: bool
    level: Optional[int]
    kind: Optional[str]
    rule: str

    def place(self, on: bool, level: Optional[float]) -> str:
        """Of a lamp nobody has watched meanwhile: "done", "way" (between the start and the target, or not begun), or "" = somebody else."""
        if on == self.on and (not on or level is None or self.level is None or abs(level - self.level) <= LEVEL_TOL):
            return "done"
        if not on:
            return "" if self.was[0] else "way"
        if level is None:
            return "way" if self.was[0] else ""
        ends = [self.start, float(self.level or 0) if self.on else 0.0] + ([self.was[1]] if self.was[0] and self.was[1] is not None else [])
        return "way" if min(ends) - LEVEL_TOL <= level <= max(ends) + LEVEL_TOL else ""


class _Lamp:
    def __init__(self, role: str, cfg: LampCfg, w: int, mono: int) -> None:
        self.role, self.name, self.entity = role, NAMES[role], cfg.entity_id
        self.born = mono
        self.known = self.avail = self.on = False
        self.level: Optional[float] = None
        self.kind: Optional[str] = None          # why the app lit it
        self.expect: Optional[tuple] = None      # after a restart: (on, level) the restored kind belongs to
        self.would: Optional[tuple] = None       # "show": (on, level)
        self.hold: Optional[_Hold] = None
        self.rest: Optional[int] = None          # until; an automation switched it
        self.rest_why = ""
        self.wait: Optional[int] = None          # until; it did not obey
        self.fails = 0
        self.failed = ""                         # why, while it counts as not obeying
        self.sent: list = []
        self.way: Optional[_Way] = None          # of the last command, until it is done
        self.again = False                       # it was too bright for this lamp, and it did not go off
        self.label_used = -LABEL_MS              # labels up to here belong to a change that was seen
        self.changed_w = w                       # the last change, watched time
        self.lit_mono: Optional[int] = None      # the arrival light came on
        self.alarm: Optional[int] = None         # a light alarm runs since
        self.off_mono: Optional[int] = None      # switched off by hand
        self.step_log: tuple = ("", 0)           # (origin, mono) of the last logged change
        self.conflict: Optional[tuple] = None    # (until, text)
        self.why = ""                            # of the last thing the app did with it

    @property
    def run(self) -> Optional[G.Sent]:
        """The command that is on its way."""
        s = self.sent[-1] if self.sent else None
        return s if s is not None and not s.halted else None

    def busy(self, mono: int) -> bool:
        s = self.run
        return s is not None and (not s.done or mono < s.end)

    def now(self, mono: int) -> tuple:
        """(on, level) as the rules see it: what it does, will do at the end of a fade, or would do."""
        if not self.avail:
            return False, None
        if self.would is not None:
            return self.would
        s = self.run
        if s is not None and self.busy(mono):
            return s.cmd.on, float(s.cmd.level) if s.cmd.on and s.cmd.level is not None else None
        return self.on, self.level

    def at_level(self, mono: int) -> float:
        """Where a fade starts now."""
        if self.would is not None:
            return (self.would[1] or 100.0) if self.would[0] else 0.0
        s = self.run
        if s is not None and mono < s.end and s.cmd.fade_ms:
            to = float(s.cmd.level or 100) if s.cmd.on else 0.0
            return round(s.cmd.from_level + (to - s.cmd.from_level) * (mono - s.mono) / s.cmd.fade_ms, 1)
        on, level = (s.cmd.on, s.cmd.level) if s is not None and not s.done else (self.on, self.level)
        return 0.0 if not on else float(level) if level is not None else 100.0


class _Undo:
    """The effects of a change nobody could name yet: a label may come up to LABEL_MS later (7.6)."""

    def __init__(self, state: LampState, mono: int, wall: int, before: tuple) -> None:
        self.state, self.mono, self.wall, self.before = state, mono, wall, before       # before = (on, level, kind) of the lamp
        self.who, self.fresh = "", False
        self.rows: list = []

    def set(self, obj: object, **values: object) -> None:
        for name, value in values.items():
            self.rows.append((obj, name, getattr(obj, name), value))
            setattr(obj, name, value)

    def back(self) -> None:
        """Only what nobody has changed since."""
        for obj, name, old, new in reversed(self.rows):
            now = getattr(obj, name)
            if now is new or now == new:
                setattr(obj, name, old)


class RoomLight:
    def __init__(self, state: Optional[dict], now: Now) -> None:
        self._settings: Optional[RoomSettings] = None
        self.active = "off"
        self._ids = 0
        self._fresh(now)
        self._restored = dict(state) if isinstance(state, dict) else {}

    def _fresh(self, now: Now) -> None:
        """Everything the core remembers."""
        self.t = now
        self.pres = Presence(now)
        self.light = RoomDark(now.mono)
        self.origins = G.Origins()
        self.lamps = {r: _Lamp(r, LampCfg(), 0, now.mono) for r in ROLES}
        self.wish: Optional[int] = None          # P11: since
        self.wished: Optional[int] = None        # the same, until it is known whether he has left or stayed
        self.slept: Optional[int] = None         # a lamp switched on by hand ended ``sleeper`` then
        self.quiet = False
        self.quiet_day = 0                       # the "day from 05:00 to 05:00" in which it began
        self.lights_out = False                  # P13 was done for this time in bed
        self.bed_day = self.declined_day = 0
        self.busy_log: Optional[int] = None
        self.arrivals: deque = deque()
        self._undo: dict = {}
        self._problems: dict = {}                # as logged
        self._saved: Optional[tuple] = None
        self._need_before = False
        self._out: list = []
        self._restored: dict = {}

    # ------------------------------------------------------------ the port
    def configure(self, settings: RoomSettings, areas: Areas, active: str, now: Now) -> Sequence[Out]:
        active = active if active in ACTIVE else "off"
        if active == "off":
            if self._settings is None:                       # the app has just started: the settings that count may still come
                return ()
            out = self._stop_all(now)
            self._fresh(now)
            self._settings, self.active = None, "off"
            return out
        first, before = self._settings is None, self.active
        if first:
            restored = self._restored
            self._fresh(now)
            self._restored = restored
        self._settings = settings
        self._begin(now)
        self.pres.configure(areas, settings.empty_min * 60_000)
        self.light.configure(settings.light_entity, settings.dark_below_lx)
        for role in ROLES:
            if self.lamps[role].entity != settings.lamp(role).entity_id:
                if self.lamps[role].busy(now.mono):
                    self._put(Halt(role))
                self.lamps[role] = _Lamp(role, settings.lamp(role), self.pres.w, now.mono)
                self._undo.pop(role, None)
        if self._restored:
            self._restore(now)
        if active != before:
            for lamp in self.lamps.values():
                if active != "control":
                    self._halt(lamp)
                if active == "control" and lamp.would is not None:
                    lamp.would, lamp.kind = None, None       # it was never lit
        self.active = active
        if first:
            self._saved = self._signature()
        return self._end()

    def on_sights(self, sights: Sequence[Sight], now: Now) -> Sequence[Out]:
        if not self._begin(now):
            return ()
        self.pres.sights(sights)
        return self._end()

    def on_lamp(self, state: LampState, now: Now) -> Sequence[Out]:
        if not self._begin(now):
            return ()
        lamp = self.lamps.get(state.role)
        if lamp is not None and lamp.entity is not None:
            self._lamp_state(lamp, state)
        return self._end()

    def on_light(self, reading: Union[LightReading, SunReading], now: Now) -> Sequence[Out]:
        if not self._begin(now):
            return ()
        if isinstance(reading, SunReading):
            self.light.sun(reading.elevation)
        else:
            self.light.reading(reading.lux, now.mono)
        return self._end()

    def on_mark(self, mark: HaMark, now: Now) -> Sequence[Out]:
        if not self._begin(now):
            return ()
        self.origins.mark(mark.kind, mark.name, mark.ctx, mark.roles, now.mono)
        return self._end()

    def on_label(self, label: LabelSeen, now: Now) -> Sequence[Out]:
        if not self._begin(now):
            return ()
        lamp = self.lamps.get(label.role)
        if lamp is not None and lamp.entity is not None and label.kind in LABEL_KINDS:
            self.origins.label(label.role, label.kind, now.mono)
            if self._undo.get(label.role) is not None:
                lamp.label_used = now.mono
            self._fix(lamp)
        return self._end()

    def on_result(self, result: Result, now: Now) -> Sequence[Out]:
        if not self._begin(now):
            return ()
        if not result.ok:
            for lamp in self.lamps.values():
                s = lamp.run
                if s is not None and s.cmd.id == result.command and not s.done:
                    self._disobeyed(lamp, result.text)
        return self._end()

    def tick(self, sensors: str, now: Now) -> Sequence[Out]:
        if not self._begin(now):
            return ()
        self.pres.set_sensors(sensors)
        return self._end()

    def release(self, role: Optional[str], now: Now) -> Sequence[Out]:
        if not self._begin(now):
            return ()
        lamps = [lamp for r, lamp in self.lamps.items() if role in (None, r) and lamp.entity is not None]
        for lamp in lamps:
            lamp.hold = lamp.rest = lamp.wait = None
        self.wish = self.wished = None
        self._end_quiet("")
        if lamps:
            what = "The lamps are" if role is None else f"The {NAMES[role]} is"
            self._log("memory", f"{what} left to the app again.", "The button 'Give back to auto' was used.", role=role)
        return self._end()

    # ------------------------------------------------------------ frame of every call
    def _begin(self, now: Now) -> bool:
        if self._settings is None:                           # not configured, or switched off
            return False
        self.t = now
        self._out = []
        self.pres.advance(now)
        self._memory()
        self.pres.advance(now)                   # the end of a wish may have shortened the time to "left"
        self._events()
        return True

    def _end(self) -> list:
        self._memory()
        if self.active in ("show", "control") and not self.origins.lost and self._all_known():
            self._rules()
            self._bedtime()
        self._watch_problems()
        sign = self._signature()
        if sign != self._saved:
            self._saved = sign
            self._put(SaveState())
        out, self._out = self._out, []
        return out

    def _all_known(self) -> bool:
        """Not while the first state of a lamp is still to come: it could be the ceiling light, and on."""
        return all(lamp.known or lamp.entity is None or self.t.mono - lamp.born >= CONFIRM_MS for lamp in self.lamps.values())

    def _put(self, out: Out) -> None:
        self._out.append(out)

    def _log(self, kind: str, text: str, why: str = "", **more: object) -> None:
        lux = self.light.lux
        self._put(LogLine(self.t.wall, kind, text, why, lux=None if lux is None else round(lux, 1), **more))

    # ------------------------------------------------------------ the memory
    def _events(self) -> None:
        pres = self.pres
        while pres.events:
            e = pres.events.pop(0)
            if e == E_ARRIVAL:
                self._arrived()
            elif e == E_EXPIRED:
                self._no_sconce(self._why_not())
            elif e == E_SLEEPER:
                self.lights_out = False
                if self.t.sec >= BEDTIME_SEC:
                    self.bed_day = self.t.day
                self._log("memory", "Somebody is in bed.", f"{pres.sleep_why} The sconce stays off until he has got up.")
            elif e == E_AWAKE:
                self.lights_out = False
                self._log("memory", "Nobody is taken to be in bed any more.")
            elif e == E_DEPARTED:
                self._end_quiet("Everybody has left.")
                self._left()
                self._end_rests()
            elif e == E_EMPTY:
                self.wished = None
                if pres.lay and (self.light.need or self.light.dark):        # the radar has lost him before he counted as a sleeper
                    pres.fall_asleep("The last sighting was in the bed, and it is dark.")
                if not pres.sleeper:
                    self._end_quiet("The room is empty.")
                self._end_rests()
                self._log("memory", "The room is empty.", f"Nobody has been seen for {_took(pres.unseen)}.")

    def _arrived(self) -> None:
        mono = self.t.mono
        while self.arrivals and mono - self.arrivals[0] >= HOUR_MS:
            self.arrivals.popleft()
        self.arrivals.append(mono)
        if len(self.arrivals) > BUSY_ARRIVALS and (self.busy_log is None or mono - self.busy_log >= HOUR_MS):
            self.busy_log = mono
            self._log("problem", f"Somebody seemed to come in {len(self.arrivals)} times within an hour.",
                      "The radar probably loses somebody who is there, or sees something that is nobody.")

    def _end_rests(self) -> None:
        for lamp in self.lamps.values():
            lamp.rest = None

    def _end_quiet(self, why: str) -> None:
        if self.quiet:
            self.quiet = False
            if why:
                self._log("memory", "The wish to keep it dark has ended.", why)

    def _set_quiet(self, why: str) -> None:
        if not self.quiet:
            self.quiet, self.quiet_day = True, self._from_five()
            self._log("memory", "It is kept dark.", why)

    def _from_five(self) -> int:
        """The day, counted from 05:00 to 05:00."""
        return (self.t.day * 86400 + self.t.sec - MORNING_SEC) // 86400

    def _end_hold(self, lamp: _Lamp, why: str) -> None:
        if lamp.hold is not None:
            lamp.hold = None
            self._log("memory", f"The {lamp.name} is left to the app again.", why, role=lamp.role)

    def _memory(self) -> None:
        """What the time and the last input change, apart from the lamps themselves."""
        t, pres = self.t, self.pres
        self._events()
        for lamp in self.lamps.values():
            if lamp.alarm is not None and t.mono - lamp.alarm >= ALARM_KEEP_MS:
                lamp.alarm = None
            if lamp.rest is not None and t.mono >= lamp.rest:
                lamp.rest = None
            if lamp.wait is not None and t.mono >= lamp.wait:
                lamp.wait = None
            if lamp.hold is not None and pres.empty and t.mono - lamp.hold.mono >= pres.empty_ms:
                self._end_hold(lamp, f"The room has been empty for {_took(pres.unseen)}.")
            if self._undo.get(lamp.role) is not None and t.mono - self._undo[lamp.role].mono > LABEL_MS:
                del self._undo[lamp.role]
            self._overdue(lamp)
        self.light.step(t.mono, self._lit())
        standby = self.lamps[CORNICE].kind == K_STANDBY and self.lamps[CORNICE].now(t.mono)[0]
        self.light.standby(standby, t.mono)
        self._wish_over()
        self._still_asleep()
        pres.away_ms = self._away()
        if self.quiet:
            if self._need_before and not self.light.need:
                self._end_quiet("It is light enough.")
            elif pres.desk.settled and pres.desk.since_ms(pres.w) >= QUIET_DESK_MS and self._from_five() > self.quiet_day:
                self._end_quiet("Somebody has been at the desk for 5 min, and it is a new day.")
        self._need_before = self.light.need
        if pres.arrival_mono is not None:
            if self.light.dark is False:
                self._close_arrival("It is light enough" + self._lux() + ".")
            elif pres.desk.settled or pres.bed.settled:
                self._close_arrival("Somebody has settled at the desk." if pres.desk.settled else "Somebody has gone to bed.")
            elif self.light.dark:
                self.light.arrived()
        self._events()

    def _close_arrival(self, why: Optional[str]) -> None:
        """None: a rule used it and has said so."""
        if self.pres.arrival_mono is not None:
            self.pres.arrival_mono = None
            if why is not None:
                self._no_sconce(why)

    def _no_sconce(self, why: str) -> None:
        if self.active in ("show", "control") and self.lamps[SCONCE].entity is not None:
            self._log("decision", "Somebody came in; the sconce was not switched on.", why, role=SCONCE, rule="S4")

    def _wish_over(self) -> None:
        """P11. Whether he has left is known only when ``departed`` comes: until then it is kept dark."""
        pres = self.pres
        seen = pres.seen_mono
        if self.wished is not None and seen is not None and seen > self.wished + WISH_MS:
            self.wished = None                               # he has stayed
        if self.wish is None or self.t.mono - self.wish < WISH_MS:
            return
        start, self.wish = self.wish, None
        if self.light.dark:
            if pres.last_place == "bed" and (pres.lain or (seen is not None and seen > start + WISH_SEEN_MS)):
                pres.fall_asleep("The last lamp was switched off by hand, and he was last seen in the bed.")
            self._set_quiet("The last lamp was switched off by hand.")

    def _left(self) -> None:
        """Everybody has left. Was it the one who switched the last lamp off, within the minute?"""
        start, self.wished = self.wished, None
        for lamp in self.lamps.values() if start is not None else ():
            # also the lamps he switched off on the way to the last one
            if lamp.hold is not None and lamp.off_mono is not None and lamp.off_mono >= start - WISH_MS and not lamp.now(self.t.mono)[0]:
                self._end_hold(lamp, "It was switched off by somebody who then left.")

    def _away(self) -> int:
        """How long nobody must be seen to count as gone. Somebody who wants it dark and sits still must not get the sconce."""
        long = self.wish is not None or self.wished is not None or (self.quiet and not self.pres.sleeper)
        return AWAY_AFTER_OFF_MS if long else AWAY_MS

    def _still_asleep(self) -> None:
        """A lamp switched on by hand had ended ``sleeper``; it is off again soon, and nobody was seen to leave the bed."""
        if self.slept is None:
            return
        left = self.pres.left_mono
        if self.pres.sleeper or self.t.mono - self.slept > SLEPT_MS or (left is not None and left > self.slept) or not self.pres.areas.bed:
            self.slept = None
        elif not self._lit() and all(lamp.avail or lamp.entity is None for lamp in self.lamps.values()):      # seen to be off
            self.slept = None
            self.pres.fall_asleep("The lamp that was switched on by hand is off again, and nobody was seen to leave the bed.")

    def _bedtime(self) -> None:
        """P13. Also for somebody who read in bed after ``sleeper`` had ended by a hand ON: lights out in bed is going to sleep."""
        pres = self.pres
        if self._lit() or self.wish is not None or not (pres.sleeper or (pres.bed.settled and pres.exit_w is None)):
            self.lights_out = False
            return
        if self.lights_out or not self.light.dark:
            return
        pres.fall_asleep()
        self._events()
        self.lights_out = True
        for lamp in self.lamps.values():
            if not lamp.now(self.t.mono)[0]:
                self._end_hold(lamp, "Somebody has gone to bed; the faint path light must work at night.")
        self._set_quiet("Somebody is in bed and no lamp is lit.")

    # ------------------------------------------------------------ lamps
    def _is_on(self, role: str) -> bool:
        return self.lamps[role].now(self.t.mono)[0]

    def _lit(self, faint: tuple = (K_STANDBY,)) -> bool:
        """Is a lamp lit? The cornice does not count when its light is one of ``faint``."""
        return self._is_on(CEILING) or self._is_on(SCONCE) or (self._is_on(CORNICE) and self.lamps[CORNICE].kind not in faint)

    def _halt(self, lamp: _Lamp) -> None:
        if lamp.busy(self.t.mono):
            self._end_command(lamp)
            self._put(Halt(lamp.role))

    def _end_command(self, lamp: _Lamp) -> None:
        """The newest command ends before its time; what is under way may still be told."""
        lamp.sent[-1].halted = True
        lamp.sent[-1].replaced = self.t.mono
        self.light.halted(self.t.mono)
        self._cut_short(lamp)

    def _cut_short(self, lamp: _Lamp) -> None:
        """A command was not carried out to its end: ``kind`` is again why the lamp is lit as it is, so that the same rule applies again."""
        way = lamp.way
        if way is None:
            return
        was_on, was_level, was_kind, changed = way.was
        place = way.place(lamp.on, lamp.level)
        lamp.lit_mono = None
        if not lamp.on:
            lamp.kind = None
        elif place == "done":
            lamp.kind = way.kind
        elif not was_on:
            lamp.kind = K_SOFT if way.kind == K_WORK else way.kind
        else:
            moved = was_level is not None and lamp.level is not None and abs(lamp.level - was_level) > LEVEL_NOISE
            lamp.kind = K_SOFT if way.kind == K_WORK and moved else was_kind
        if place != "done":
            lamp.changed_w = changed                         # nobody else has changed it: an empty room need not wait again
            lamp.again = way.rule in ("C3", "S3") and lamp.on

    def _done(self, lamp: _Lamp) -> None:
        """The lamp does what it was told."""
        if lamp.run is None:
            self._cut_short(lamp)
        lamp.way, lamp.again = None, False
        lamp.fails, lamp.failed = 0, ""

    def _stop_all(self, now: Now) -> list:
        self.t, self._out = now, []
        for lamp in self.lamps.values():
            self._halt(lamp)
        return self._out

    def _lamp_state(self, lamp: _Lamp, state: LampState) -> None:
        mono = self.t.mono
        level = state.level if state.on and state.level is not None and math.isfinite(state.level) else None
        if state.level is not None and level is None:
            state = LampState(state.role, state.available, state.on, None, state.ctx, state.resync)
        first, was_away = not lamp.known, not lamp.avail
        lamp.known = True
        if not state.available:
            if lamp.avail:
                self._halt(lamp)                             # the rules decide again when it is back
                lamp.avail = False
                lamp.sent = [s for s in lamp.sent if s.halted]           # what it does when it comes back is seen then
            return
        lamp.avail = True
        if first or was_away:
            self._taken(lamp, state, first)
            return
        if not G.differs(lamp.on, lamp.level, state):
            if not self._own(lamp, state) and lamp.level is None:      # else the old one stays: slow steps by hand add up to a change
                lamp.level = level
            return
        if self._own(lamp, state) or self._unwatched(lamp, state):
            if lamp.way is None or lamp.run is not None:
                lamp.changed_w = self.pres.w
            self.light.lamp_changed(mono, 0, True)
            return
        self._foreign(lamp, state)

    def _taken(self, lamp: _Lamp, state: LampState, first: bool) -> None:
        """The first state of a lamp, or the first after it was away: no change, nobody's doing."""
        old, lamp.expect = lamp.expect if first else (lamp.on, lamp.level), None
        same = old is not None and not G.differs(old[0], old[1], state)
        differs = old is not None and not same
        lamp.on, lamp.level = state.on, state.level
        place = lamp.way.place(state.on, state.level) if lamp.way is not None else ""
        if place:                                            # a fade of the app was interrupted
            self._cut_short(lamp)
            if place == "done":
                self._done(lamp)
            if differs:
                self.light.lamp_changed(self.t.mono, 0, True)
            return
        lamp.way, lamp.again = None, False
        if differs or not state.on:
            lamp.kind = None
        if differs:
            lamp.would = None
            lamp.changed_w = self.pres.w
            self.light.lamp_changed(self.t.mono)
            if first and self.active == "control":
                self._rest(lamp, "It was switched while the app was not running")

    def _own(self, lamp: _Lamp, state: LampState) -> bool:
        """O2. Notes what the state says about the command, and takes the state."""
        mono = self.t.mono
        s = G.own(lamp.sent, state, mono)
        if s is None or self._somebody(lamp, state, s):
            return False
        news = G.differs(lamp.on, lamp.level, state)
        was_on, lamp.on, lamp.level = lamp.on, state.on, state.level if state.on else None
        if s.cut:
            lamp.sent.remove(s)                              # only one can have been on its way
            if not was_on and self.active == "control":
                self._command(lamp, False, None, 0.0, 0, s.cmd.rule)
                self._log("switch", f"The {lamp.name} is switched off again.", "A step of the app's own fade was already on its way when it was switched off.",
                          role=lamp.role, rule=s.cmd.rule, on=False)
            return True
        if s.cmd.fade_ms and not s.done and not s.moved and mono < s.end - EARLY_OFF_MS and s.reached(state.on, state.level):
            s.told = True
        s.moved = s.moved or news
        if state.on and state.level is not None and not s.told:
            s.seen = state.level
        if s is lamp.sent[-1]:
            if not s.matched and s.cmd.on and lamp.kind in (K_ARRIVAL, K_PATH, K_SOFT) and lamp.lit_mono is not None:
                lamp.lit_mono = self.t.mono
            s.matched = True
            if s.reached(state.on, state.level):
                if not s.done and state.ctx.user and not state.ctx.parent:
                    self.origins.users[state.ctx.user] += 1
                s.done = True
                self._done(lamp)
                if not state.on and s.cmd.fade_ms and not s.halted and mono < s.end - EARLY_OFF_MS:
                    self._put(Halt(lamp.role))               # off before the fade is over: no further step may switch it on again
                    if not s.told:                           # told: maybe the lamp's own fade, which a halt leaves alone
                        s.halted = s.cut = True
                        s.replaced = mono
                        self.light.halted(mono)
        return True

    def _somebody(self, lamp: _Lamp, state: LampState, s: G.Sent) -> bool:
        """The level could be a step of the app's fade, but it is known to be somebody else's."""
        if self.origins.stranger(state.ctx):
            return True
        if s.cut:                                            # a hand has just been there: its next change is told on the topic too
            return self.origins.labelled(lamp.role, lamp.label_used, self.t.mono)
        if not s.cmd.fade_ms or state.level is None or s.reached(state.on, state.level):
            return False
        # near its place it stays the app's: the topic may be one that the app's own calls use too
        return abs(state.level - s.expected(self.t.mono)) > STEP_LABEL and self.origins.labelled(lamp.role, lamp.label_used, self.t.mono)

    def _unwatched(self, lamp: _Lamp, state: LampState) -> bool:
        """A step of the app's fade that is told only after a gap in the stream or a start of Home Assistant."""
        if lamp.way is None or not (state.resync or self.origins.in_grace(self.t.mono)) or self.origins.stranger(state.ctx):
            return False
        if lamp.way.on and not state.on:
            return False                                     # it was seen lit, so this is not "not begun": somebody has switched it off
        run, place = lamp.run, lamp.way.place(state.on, state.level)
        if not place or (place == "way" and run is not None and state.level is not None and not run.in_time(state.level, self.t.mono)):
            return False
        lamp.on, lamp.level = state.on, state.level if state.on else None
        if place == "done":
            if lamp.run is not None:
                lamp.run.done = True
            self._done(lamp)
        elif lamp.run is None:
            self._cut_short(lamp)
        return True

    def _rest(self, lamp: _Lamp, why: str) -> None:
        lamp.rest, lamp.rest_why = self.t.mono + REST_MS, why

    # ------------------------------------------------------------ a change that is not the app's (7.6)
    def _foreign(self, lamp: _Lamp, state: LampState) -> None:
        t, mono = self.t, self.t.mono
        grace = self.origins.in_grace(mono)
        newest = lamp.sent[-1] if lamp.sent and not lamp.sent[-1].cut else None
        fresh = newest is not None and mono <= newest.end + CONFIRM_MS and newest.cmd.on != state.on
        who, name = (G.O_GRACE, "") if grace else self.origins.foreign(lamp.role, state, mono, lamp.alarm)
        undo = _Undo(state, mono, t.wall, (lamp.on, lamp.level, lamp.kind))
        steps, lit_mono = lamp.busy(mono) and lamp.sent[-1].cmd.fade_ms > 0, lamp.lit_mono
        self._halt(lamp)
        if lamp.sent and not lamp.sent[-1].halted:
            self._put(Halt(lamp.role))                       # done for the core, but the drive may still wait for its second try
        lamp.sent = lamp.sent[-1:] if steps else []
        if steps:
            lamp.sent[-1].cut = True
        lamp.way, lamp.again, lamp.lit_mono, lamp.label_used = None, False, lit_mono, mono
        lamp.on, lamp.level, lamp.would = state.on, state.level, None
        lamp.changed_w = self.pres.w
        lamp.fails, lamp.failed = 0, ""
        self.light.lamp_changed(mono)
        if grace:
            lamp.kind = None
            if self.active == "control":
                self._rest(lamp, "It was switched while Home Assistant or the app was starting")
            self._log_change(lamp, state, "", "", "It happened while Home Assistant or the app was starting, so nobody is taken to have done it.")
            return
        undo.who, undo.fresh = who, fresh
        self._effects(lamp, undo, who, name, fresh)
        if who not in ("wall", O_ALARM):
            self._undo[lamp.role] = undo

    def _effects(self, lamp: _Lamp, undo: _Undo, who: str, name: str, fresh: bool, fixes: Optional[int] = None) -> None:
        """H1 to H7 and F1. ``undo`` remembers every effect."""
        state, mono, pres = undo.state, undo.mono, self.pres
        was_on, _, kind = undo.before
        lit_mono = lamp.lit_mono
        undo.set(lamp, kind=None, lit_mono=None)
        if who in FOREIGN and not fresh:                                                 # F1
            self._conflict(lamp, state, who, name, undo, fixes)
            return
        self._log_change(lamp, state, who, name, "", fixes)
        turned_on, turned_off = state.on, was_on and not state.on
        if who == O_ALARM:
            if turned_on:                                                                # H5
                undo.set(lamp, hold=_Hold(mono, who, name, self.t.sec), alarm=lamp.alarm if lamp.alarm is not None else mono)
            else:                                                                        # H6
                undo.set(lamp, hold=None, alarm=None)
            return
        if turned_off:
            undo.set(lamp, alarm=None)
            if kind == K_STANDBY and pres.empty:                                         # H7
                undo.set(self, declined_day=self.t.day)
                return
            if lit_mono is not None and mono - lit_mono <= HABIT_MS and who not in FOREIGN:              # H2
                self._close_arrival(None)
                return
        undo.set(lamp, hold=_Hold(mono, who, name, self.t.sec))                          # H1
        if pres.arrival_mono is not None:
            self._close_arrival("Somebody has just used a lamp by hand.")
        if turned_on:                                                                    # H3
            if (pres.sleeper or self.quiet) and fixes is None:
                self._log("memory", "Nobody is taken to be in bed any more, and it need not be dark." if pres.sleeper else
                          "The wish to keep it dark has ended.", "Somebody has switched a lamp on.")
            if pres.sleeper:
                undo.set(self, slept=mono)
            undo.set(self, wish=None, wished=None, quiet=False)
            undo.set(pres, sleeper=False, exit_w=None)
            undo.set(self, lights_out=False)
        else:
            undo.set(lamp, off_mono=mono)
            undo.set(pres, up=False)
            if not self._lit():                                                        # H4
                undo.set(self, wish=mono, wished=mono)

    def _conflict(self, lamp: _Lamp, state: LampState, who: str, name: str, undo: _Undo, fixes: Optional[int]) -> None:
        if self.active == "control":
            undo.set(lamp, rest=self.t.mono + REST_MS, rest_why=f"It was switched by {self._foreigner(who, name)}")
        text = f"{_cap(lamp.name)}: also switched by {self._foreigner(who, name)}."
        undo.set(lamp, conflict=(self.t.mono + CONFLICT_MS, text))
        if self._new_step(lamp, who):
            place = "from the list of that zone" if who == O_ZONE_LIST else "from that automation"
            self._log("conflict", f"The {lamp.name} was {self._did(state)} by {self._foreigner(who, name)}.",
                      f"Two things control one lamp. Remove the {lamp.name} {place}, or from this page.", role=lamp.role, origin=who, name=name,
                      on=state.on, level=self._whole(state.level), fixes=fixes)

    @staticmethod
    def _foreigner(who: str, name: str) -> str:
        return "a list of actions of a zone" if who == O_ZONE_LIST else f"the automation {name}" if name else "an automation of Home Assistant"

    @staticmethod
    def _whole(level: Optional[float]) -> Optional[int]:
        return None if level is None else int(round(level))

    def _did(self, state: LampState) -> str:
        return "switched off" if not state.on else "switched on" if state.level is None else f"set to {self._whole(state.level)} %"

    def _new_step(self, lamp: _Lamp, who: str) -> bool:
        """False for a further step of a fade that somebody else makes."""
        key = f"{who} {lamp.on}"
        old, lamp.step_log = lamp.step_log, (key, self.t.mono)
        return old[0] != key or self.t.mono - old[1] > STEP_LOG_MS

    def _log_change(self, lamp: _Lamp, state: LampState, who: str, name: str, why: str, fixes: Optional[int] = None) -> None:
        if self._new_step(lamp, who) or fixes is not None:
            by = f" {WHO[who]}" if who in WHO else f" by {self._foreigner(who, name)}" if who else ""
            self._log("change", f"The {lamp.name} was {self._did(state)}{by}.", why, role=lamp.role, origin=who or O_UNKNOWN, name=name, on=state.on,
                      level=self._whole(state.level), fixes=fixes)

    def _fix(self, lamp: _Lamp) -> None:
        """A label came after its change."""
        undo = self._undo.pop(lamp.role, None)
        if undo is None or self.t.mono - undo.mono > LABEL_MS or (lamp.on, lamp.level) != (undo.state.on, undo.state.level):
            return
        who, name = self.origins.foreign(lamp.role, undo.state, undo.mono, lamp.alarm if lamp.alarm != undo.mono else None)
        if who == undo.who:
            return
        undo.back()
        again = _Undo(undo.state, undo.mono, undo.wall, undo.before)
        self._effects(lamp, again, who, name, undo.fresh, undo.wall)

    # ------------------------------------------------------------ commands
    def _send(self, rule: str, role: str, on: bool, level: Optional[int], kind: Optional[str], fade: int, why: str) -> None:
        lamp, mono = self.lamps[role], self.t.mono
        level = level if on and role == CORNICE else None
        start = lamp.at_level(mono) if role == CORNICE else 0.0
        if self.active == "control":
            self._cut_short(lamp)                            # one that is still on its way ends here
            was = (lamp.on, lamp.level, lamp.kind, lamp.changed_w)
            lamp.way, lamp.again = _Way(was, start, on, level, kind, rule), False
        lamp.kind, lamp.why = kind, why
        lamp.lit_mono = mono if rule in ("S4", "C4", "C5") else None
        lamp.changed_w = self.pres.w
        what = "switched off" if not on else "switched on" if level is None else f"set to {level} %"
        if self.active == "control":
            if lamp.sent:
                lamp.sent[-1].replaced = mono
            lamp.sent = [s for s in lamp.sent if s.usable(mono)][-3:]
            self._command(lamp, on, level, start, fade, rule)
            text = f"The {lamp.name} is {what}."
        else:
            lamp.would = (on, None if level is None else float(level))
            if not on and not lamp.on:
                lamp.would = None
            text = f"The {lamp.name} would be {what}."
        self.light.lamp_changed(mono, fade, True)
        self._log("switch", text, why, role=role, rule=rule, on=on, level=level)

    def _command(self, lamp: _Lamp, on: bool, level: Optional[int], start: float, fade: int, rule: str, tries: int = 1) -> None:
        self._ids += 1
        cmd = Command(self._ids, lamp.role, lamp.entity, on, level, start, fade, rule)
        # a slow lamp may still be behind the place where this fade starts
        seen = (lamp.level if lamp.level is not None else 100.0) if lamp.on else 0.0
        seen = min(start, seen) if (level or 0) > start else max(start, seen)
        lamp.sent.append(G.Sent(cmd, self.t.mono, tries, seen=seen))
        self._put(cmd)

    def _overdue(self, lamp: _Lamp) -> None:
        """No state has come within the fade and CONFIRM_MS: once more, then the lamp does not obey."""
        s = lamp.run
        if s is None or s.done or not lamp.avail or self.origins.lost or self.active != "control" or self.t.mono < s.end + CONFIRM_MS:
            return
        near = lamp.on == s.cmd.on and (lamp.level is None or s.cmd.level is None or abs(lamp.level - s.cmd.level) <= ROUND_TOL)
        if s.reached(lamp.on, lamp.level) or (s.matched and near) or self._at_its_floor(lamp, s):      # it was so already, or it rounds its brightness
            s.done = True
            self._done(lamp)
        elif s.tries == 1:
            s.replaced = self.t.mono
            start = 0.0 if not lamp.on else lamp.level if lamp.level is not None else 100.0
            self._command(lamp, s.cmd.on, s.cmd.level, start, s.cmd.fade_ms, s.cmd.rule, 2)
        else:
            self._disobeyed(lamp, "")

    @staticmethod
    def _at_its_floor(lamp: _Lamp, s: G.Sent) -> bool:
        """Told twice to be faint, it went down and stays above that: it cannot go lower. Only for faint light: a brighter lamp may have got stuck."""
        way = lamp.way
        if s.tries < 2 or way is None or way.kind not in (K_PATH, K_STANDBY) or not (lamp.on and s.cmd.on and way.was[0]) or None in (lamp.level, way.was[1]):
            return False
        return s.cmd.level < lamp.level <= FLOOR_MAX and lamp.level < way.was[1] - LEVEL_NOISE and abs(lamp.level - s.cmd.from_level) <= LEVEL_NOISE

    def _disobeyed(self, lamp: _Lamp, text: str) -> None:
        self._end_command(lamp)
        self._put(Halt(lamp.role))                           # the drive may still be trying
        lamp.wait = self.t.mono + RETRY_MS[min(lamp.fails, len(RETRY_MS) - 1)]
        lamp.fails += 1
        lamp.failed = text or "It was asked twice, and its state did not change."

    # ------------------------------------------------------------ the table (7.5)
    def _may(self, lamp: _Lamp, held: bool = False) -> bool:
        """``held``: also a held or a resting lamp (only in an empty room)."""
        return lamp.entity is not None and lamp.avail and lamp.wait is None and (held or (lamp.hold is None and lamp.rest is None))

    def _night(self) -> bool:
        a, b, m = self._settings.night_from, self._settings.night_to, self.t.sec // 60
        return a <= m < b if a < b else m >= a or m < b

    def _lux(self) -> str:
        return f" ({self.light.words()})"

    def _rules(self) -> None:
        pres, light, s, t = self.pres, self.light, self._settings, self.t
        cor, sco, cei = self.lamps[CORNICE], self.lamps[SCONCE], self.lamps[CEILING]
        c_on, s_on, k_on = (self._is_on(r) for r in (CORNICE, SCONCE, CEILING))
        if pres.sensors != "live":                                                       # nobody watches
            if pres.off_mono is not None and t.mono - pres.off_mono >= BLIND_OFF_MS:
                why = "The radar has been switched off for an hour, and the app had lit this lamp."
                for rule, lamp, on in (("C1", cor, c_on), ("S1", sco, s_on)):
                    if on and lamp.kind is not None and self._may(lamp):
                        self._send(rule, lamp.role, False, None, None, FADE_LIGHT_MS, why)
            return
        # one snapshot for all three
        kind = cor.kind if c_on else None
        lit = k_on or s_on or (c_on and kind != K_STANDBY)
        strong = k_on or s_on or (c_on and kind not in (K_STANDBY, K_PATH))
        night, free, dark, out = self._night(), not k_on and self.wish is None, light.dark is True, pres.out
        quiet, need = self.quiet, light.need
        if need:
            cor.again = sco.again = False
        desk, bed = pres.desk.settled, pres.bed.settled
        dim = night or pres.sleeper or pres.bed_now or not pres.certain
        old = {r: pres.w - lamp.changed_w >= pres.empty_ms and lamp.alarm is None for r, lamp in self.lamps.items()}
        going = {r: pres.empty and old[r] and self._may(self.lamps[r], True) for r in ROLES}
        due = (s.standby and NOON_SEC <= t.sec < s.standby_until * 60 and need and not quiet and self.wish is None and not pres.sleeper and not bed
               and t.day not in (self.bed_day, self.declined_day) and (not k_on or going[CEILING]) and (not s_on or going[SCONCE]))
        comes = pres.arrival_mono is not None and out and dark and free
        level, dark_words = s.levels, "it is dark" + self._lux()
        gone = f"Nobody has been seen for {_took(pres.unseen)}"
        todo = []

        # ---- cornice
        if pres.empty and c_on and kind != K_STANDBY and going[CORNICE]:
            if due:
                todo.append(("C2", CORNICE, True, level.standby, K_STANDBY, FADE_PLACE_MS, f"{gone}; the standby light stays on in the evening."))
            else:
                todo.append(("C2", CORNICE, False, None, None, FADE_PLACE_MS, f"{gone}."))
        elif self._may(cor):
            up = pres.up and pres.arrival_mono is None and out and (night or quiet or pres.sleeper) and dark and free and not lit
            if (light.bright or cor.again) and kind is not None:
                todo.append(("C3", CORNICE, False, None, None, FADE_LIGHT_MS, f"It has been bright for 15 min{self._lux()}."))
            elif comes and dim and not lit:
                todo.append(("C4", CORNICE, True, level.path, K_PATH, FADE_NOW_MS, f"Somebody came in and {dark_words}. {self._why_dim(night)}"))
            elif comes and not dim and not strong and not (sco.entity is not None and sco.avail):
                todo.append(("C5", CORNICE, True, level.bed, K_SOFT, FADE_NOW_MS, f"Somebody came in, {dark_words}, and there is no sconce to switch on."))
            elif desk and need and not quiet and free and not (night and (pres.sleeper or pres.bed_now)) and (
                    not c_on or kind in (K_STANDBY, K_PATH, K_SOFT)):
                dusk = light.need_mono > (pres.desk.settled_mono or 0)
                todo.append(("C6", CORNICE, True, level.desk, K_WORK, FADE_LIGHT_MS if dusk else FADE_PLACE_MS,
                             f"Somebody has been at the desk for {_took(pres.desk.since_ms(pres.w))} and "
                             + (f"{dark_words}." if dark else "it was dark before a lamp came on.")))
            elif up:
                todo.append(("C7", CORNICE, True, level.path, K_PATH, FADE_NOW_MS, f"Somebody has got up and {dark_words}."))
            elif bed and not desk and kind == K_WORK:
                todo.append(("C8", CORNICE, True, level.bed, K_SOFT, FADE_PLACE_MS,
                             f"Somebody has been in bed for {_took(pres.bed.since_ms(pres.w))} and nobody is at the desk."))
            elif kind == K_PATH and pres.out60:
                if pres.empty and due:
                    todo.append(("C9", CORNICE, True, level.standby, K_STANDBY, FADE_PLACE_MS, f"{gone}; the standby light stays on in the evening."))
                else:
                    todo.append(("C9", CORNICE, False, None, None, FADE_PLACE_MS, "Nobody has been seen outside the bed for 1 min."))
            elif kind == K_STANDBY and (not due if pres.empty else self.wish is not None or quiet or pres.sleeper or bed or not need):
                todo.append(("C10", CORNICE, False, None, None, FADE_PLACE_MS, self._why_no_standby(need, bed)))
            elif pres.empty and due and not c_on and not lit:
                todo.append(("C11", CORNICE, True, level.standby, K_STANDBY, FADE_PLACE_MS, "The room is empty, and it is dark in the evening."))
        # ---- sconce
        if pres.empty and s_on and going[SCONCE]:
            todo.append(("S2", SCONCE, False, None, None, FADE_NOW_MS, f"{gone}."))
        elif self._may(sco):
            if (light.bright or sco.again) and s_on and sco.kind == K_ARRIVAL:
                todo.append(("S3", SCONCE, False, None, None, FADE_NOW_MS, f"It has been bright for 15 min{self._lux()}."))
            elif comes and not dim and not s_on and not strong:
                todo.append(("S4", SCONCE, True, None, K_ARRIVAL, FADE_NOW_MS, f"Somebody came in and {dark_words}."))
        # ---- ceiling light
        if pres.empty and k_on and going[CEILING]:
            todo.append(("K1", CEILING, False, None, None, FADE_NOW_MS, f"{gone}."))

        why_not = self._why_not() if pres.arrival_mono is not None else ""
        for row in todo:
            self._send(*row)
        rules = {row[0] for row in todo}
        if "S4" in rules:
            self._close_arrival(None)
        elif rules & {"C4", "C5"}:
            self._close_arrival(why_not)

    # ------------------------------------------------------------ reasons
    def _why_dim(self, night: bool) -> str:
        if night:
            return "At night only the faint path light comes on."
        if self.pres.sleeper or self.pres.bed_now:
            return "Somebody is in bed, so only the faint path light comes on."
        return "It is not certain that the room was empty before, so only the faint path light comes on."

    def _why_no_standby(self, need: bool, bed: bool) -> str:
        if not need:
            return "It is light enough without the standby light."
        if self.pres.sleeper or bed:
            return "Somebody is in bed."
        if self.quiet or self.wish is not None:
            return "Somebody wants it dark."
        return "The time of the standby light is over."

    def _why_not(self) -> str:
        """Why an arrival does not switch the sconce on."""
        pres, sco, mono = self.pres, self.lamps[SCONCE], self.t.mono
        if self.light.dark is None:
            return "It could not be said whether it is dark, because the light had just changed or there is no reading."
        if not self.light.dark:
            return f"It is light enough{self._lux()}."
        if not sco.avail:
            return "The sconce cannot be reached."
        if self._is_on(CEILING):
            return "The ceiling light is on."
        if self.wish is not None:
            return "The last lamp was switched off by hand less than a minute ago."
        if self._night():
            return "It is night."
        if pres.sleeper or pres.bed_now:
            return "Somebody is in bed."
        if not pres.certain:
            return "It is not certain that the room was empty before."
        if sco.hold is not None:
            return self._held_why(sco)
        if sco.rest is not None:
            return f"{sco.rest_why}; it is left alone until {self._at(sco.rest)}."
        if sco.wait is not None:
            return "The sconce did not obey a moment ago."
        if sco.now(mono)[0]:
            return "The sconce is on already."
        if self._lit((K_STANDBY, K_PATH)):
            return "Another lamp is lit."
        return "Nobody has been seen outside the bed."

    def _at(self, mono: int) -> str:
        return _clock(self.t.sec + max(0, mono - self.t.mono) // 1000)

    def _held_why(self, lamp: _Lamp) -> str:
        h = lamp.hold
        by = WHO.get(h.origin) or "by " + self._foreigner(h.origin, h.name)
        return f"Switched {by} at {_clock(h.sec)}; the app leaves it alone until the room has been empty for {self.pres.empty_ms // 60_000} min."

    # ------------------------------------------------------------ what the page sees
    def _watch_problems(self) -> None:
        now = {pid: (text, why) for pid, text, why in self._list_problems()}
        for pid, (text, why) in now.items():
            if pid not in self._problems and not pid.startswith("conflict-"):            # a conflict has a line of its own
                self._log("problem", text, why)
        for pid, (text, _) in self._problems.items():
            if pid not in now and not pid.startswith("conflict-"):
                self._log("problem", f"No longer: {text}")
        self._problems = now

    def _list_problems(self) -> list:
        out = []
        for lamp in self.lamps.values():
            if lamp.entity is None:
                continue
            if lamp.known and not lamp.avail:
                out.append((f"lamp-{lamp.role}", f"The {lamp.name} cannot be reached.", "Home Assistant says that it is unavailable."))
            elif lamp.failed:
                out.append((f"lamp-{lamp.role}", f"The {lamp.name} does not obey.", lamp.failed))
            if lamp.conflict is not None and self.t.mono < lamp.conflict[0]:
                out.append((f"conflict-{lamp.role}", lamp.conflict[1],
                            f"Two things control one lamp. Remove the {lamp.name} from there, or from this page."))
        light = self.light
        if light.entity is not None and light.fallback:
            out.append(("light_sensor", "The light sensor is not used.", light.why))
        if light.fallback and light.elevation is None:
            out.append(("no_sun", "It is not known whether it is dark.", "There is neither a light sensor nor the position of the sun, so no lamp is "
                                                                         "switched on because of the dark."))
        if self.pres.fault_mono is not None and self.t.mono - self.pres.fault_mono >= FAULT_SHOWN_MS:
            out.append(("radar", "The radar does not see the room.", "Until it does, the lamps stay as they are."))
        return out

    def _place(self) -> str:
        pres = self.pres
        if pres.sensors != "live":
            return "unknown"
        now = {t.place for t in pres.tracks.values() if pres.fresh(t.mono)}
        desk, bed = pres.desk.settled or "desk" in now, pres.bed.settled or pres.sleeper or "bed" in now
        if desk and bed:
            return "desk_bed"
        if desk or bed:
            return "desk" if desk else "bed"
        if pres.empty or pres.departed or pres.seen_mono is None:
            return "nobody"
        return "room"

    def _lamp_view(self, lamp: _Lamp, now: Now) -> LampView:
        if lamp.entity is None:
            return LampView(lamp.role, text="Not chosen.")
        if not lamp.avail:
            return LampView(lamp.role, held=lamp.hold is not None, held_why=self._held_why(lamp) if lamp.hold else "",
                            text="It cannot be reached." if lamp.known else "Its state is not known yet.")
        on, level = lamp.now(now.mono)
        would = lamp.would is not None
        state = "Off" if not on else "On" if level is None else f"{self._whole(level)} %"
        text = f"Would be {'off' if not on else 'on' if level is None else f'at {self._whole(level)} %'}." if would else state + "."
        if lamp.hold is not None:
            text += " Left alone after a change by hand."
        elif lamp.rest is not None:
            text += f" {lamp.rest_why}; left alone until {self._at(lamp.rest)}."
        elif lamp.wait is not None:
            text += f" It did not obey; the next try is not before {self._at(lamp.wait)}."
        elif lamp.kind is not None:
            text += " By the app."
        return LampView(lamp.role, True, on, self._whole(level), lamp.kind if on else None, lamp.hold is not None,
                        self._held_why(lamp) if lamp.hold else "", would, text, lamp.rest is not None or lamp.wait is not None)

    def _sentence(self, now: Now) -> tuple:
        """("Now: ...", "because ...")."""
        used = [lamp for lamp in self.lamps.values() if lamp.entity is not None and lamp.avail]
        if not used:
            return "No lamp can be seen.", "No lamp is chosen, or Home Assistant has not told their state."
        on = [(lamp, *lamp.now(now.mono)) for lamp in used]
        on = [(lamp, level) for lamp, is_on, level in on if is_on]
        pres = self.pres
        if on:
            word = "would be" if any(lamp.would is not None for lamp, _ in on) else "is"
            text = " ".join(f"The {lamp.name} {word} {'on' if level is None else f'at {self._whole(level)} %'}." for lamp, level in on)
            own = [lamp for lamp, _ in on if lamp.kind is not None and lamp.why]
            if own:
                return text, " ".join(dict.fromkeys(lamp.why for lamp in own))
            held = [lamp for lamp, _ in on if lamp.hold is not None]
            return text, self._held_why(held[0]) if held else "The app did not switch it on."
        text = "All lamps would be off." if any(lamp.would is not None for lamp in used) else "All lamps are off."
        if pres.sensors != "live":
            return text, "The radar is switched off." if pres.sensors == "off" else "The radar does not see the room now."
        if pres.empty or pres.departed:
            return text, f"Nobody has been seen for {_took(pres.unseen)}."
        if self.quiet or self.wish is not None:
            return text, "The last lamp was switched off by hand, or somebody is in bed; it is kept dark."
        if self.light.dark is False:
            return text, f"It is light enough{self._lux()}."
        if self.light.dark is None:
            return text, "It is not known yet whether it is dark."
        return text, f"It is dark{self._lux()}, but nothing that switches a lamp on has happened."

    def view(self, now: Now) -> CoreView:
        text, why = self._sentence(now)
        pres, light = self.pres, self.light
        return CoreView(text, why, self._place(), pres.sleeper, self.quiet, pres.empty, light.dark, light.source, light.why, light.lux,
                        tuple(self._lamp_view(self.lamps[r], now) for r in ROLES), tuple(self._list_problems()))

    # ------------------------------------------------------------ what survives a restart (4.2)
    def _signature(self) -> tuple:
        pres = self.pres
        return (tuple((lamp.hold.mono if lamp.hold else None, lamp.kind, lamp.alarm) for lamp in self.lamps.values()), pres.sleeper, self.quiet,
                pres.departed, pres.empty, self.light.need, self.bed_day, self.declined_day, self.lights_out, self.slept is not None,
                tuple(lamp.way is None for lamp in self.lamps.values()))

    def export(self, now: Now) -> dict:
        """Ages in milliseconds and "wall", from which the next start knows how long the app was not running."""
        if self._restored:                                   # not in force yet: what the file said goes back into it
            return dict(self._restored)
        pres, mono = self.pres, now.mono
        lamps = {}
        for r, lamp in self.lamps.items():
            if lamp.entity is None:
                continue
            known = lamp.known and lamp.avail
            on, level = (lamp.on, lamp.level) if lamp.would is not None or not lamp.busy(mono) else lamp.now(mono)
            if not lamp.known and lamp.expect is not None:       # the app was stopped before the first states came
                known, (on, level) = True, lamp.expect
            lamps[r] = {"entity": lamp.entity, "known": known, "on": on, "level": level,
                        "kind": lamp.kind if lamp.would is None else None, "changed": pres.w - lamp.changed_w,
                        "hold": {"age": mono - lamp.hold.mono, "origin": lamp.hold.origin, "name": lamp.hold.name, "sec": lamp.hold.sec}
                        if lamp.hold else None, "alarm": None if lamp.alarm is None else mono - lamp.alarm,
                        "way": self._way_out(lamp.way),
                        "off": None if lamp.off_mono is None else min(DAY_MS, mono - lamp.off_mono)}
        return {"wall": now.wall, "lamps": lamps, "sleeper": pres.sleeper, "bed_age": pres.w - pres.bed.last_w if pres.bed.last_w is not None else None,
                "bed_acc": min(BED_LIKELY_MS, pres.bed.acc) if pres.lain else 0, "up": pres.up, "unseen": pres.unseen, "last_place": pres.last_place, "empty": pres.empty,
                "blind": 0 if pres.blind_mono is None else mono - pres.blind_mono, "wish": None if self.wish is None else mono - self.wish,
                "wished": None if self.wished is None else mono - self.wished, "slept": None if self.slept is None else mono - self.slept,
                "quiet": self.quiet, "quiet_day": self.quiet_day, "lights_out": self.lights_out, "need_light": self.light.need, "light_age": min(DAY_MS, max(0, mono - self.light.changed)),
                "bed_day": self.bed_day, "declined_day": self.declined_day}

    def _way_out(self, way: Optional[_Way]) -> Optional[dict]:
        if way is None:
            return None
        on, level, kind, changed = way.was
        return {"was_on": on, "was_level": level, "was_kind": kind, "changed": self.pres.w - changed, "start": way.start, "on": way.on, "level": way.level,
                "kind": way.kind, "rule": way.rule}

    def _way_in(self, raw: object, num) -> Optional[_Way]:
        if not isinstance(raw, dict) or not isinstance(raw.get("was_on"), bool) or not isinstance(raw.get("on"), bool) or raw.get("rule") not in RULES:
            return None

        def percent(key: str) -> Optional[float]:
            v = raw.get(key)
            return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 100 else None

        def kind(key: str) -> Optional[str]:
            return raw[key] if raw.get(key) in KINDS else None
        level = percent("level")
        return _Way((raw["was_on"], percent("was_level"), kind("was_kind"), self.pres.w - num(raw, "changed", 0)), percent("start") or 0.0, raw["on"],
                    None if level is None else int(level), kind("kind"), raw["rule"])

    def _restore(self, now: Now) -> None:
        """Every field on its own: a wrong or missing one starts fresh."""
        raw, self._restored = self._restored, {}

        def num(src: dict, key: str, default: Optional[int] = None) -> Optional[int]:
            v = src.get(key)
            return v if type(v) is int and 0 <= v <= 10 * 365 * DAY_MS else default

        def flag(key: str) -> bool:
            return raw.get(key) is True
        wall = raw.get("wall")
        down = max(0, min(AWAY_MAX_MS, now.wall - wall)) if type(wall) is int else 0
        mono, pres = now.mono, self.pres
        place = raw.get("last_place") if raw.get("last_place") in PLACES else ""
        unseen = num(raw, "unseen", 0)
        sleeper = flag("sleeper")
        self.quiet, self.lights_out = flag("quiet"), flag("lights_out") and sleeper
        self.quiet_day = num(raw, "quiet_day", self._from_five())
        self.bed_day, self.declined_day = num(raw, "bed_day", 0), num(raw, "declined_day", 0)
        if flag("need_light"):
            self.light.need = True
        if num(raw, "light_age") is not None:
            self.light.changed = mono - raw["light_age"] - down
        for key in ("wish", "wished", "slept"):
            age = num(raw, key)
            setattr(self, key, mono - age - down if age is not None else None)
        pres.sleeper = sleeper                               # ``_away`` asks
        pres.restore(unseen, place, flag("empty"), sleeper, num(raw, "bed_age"), min(BED_LIKELY_MS, num(raw, "bed_acc", 0)),
                     num(raw, "blind", AWAY_MAX_MS) + down, flag("up"), self._away(), now)
        lamps = raw.get("lamps")
        for role, lamp in self.lamps.items():
            row = lamps.get(role) if isinstance(lamps, dict) else None
            if not isinstance(row, dict) or lamp.entity is None or row.get("entity") != lamp.entity:
                continue
            level = row.get("level")
            level = float(level) if isinstance(level, (int, float)) and not isinstance(level, bool) and 0 <= level <= 100 else None
            if row.get("known") is True and isinstance(row.get("on"), bool):
                lamp.expect = (row["on"], level if row["on"] else None)
                if row["on"] and row.get("kind") in KINDS:
                    lamp.kind = row["kind"]
                lamp.changed_w = pres.w - num(row, "changed", 0)
                lamp.way = self._way_in(row.get("way"), num)
            hold = row.get("hold")
            if isinstance(hold, dict) and num(hold, "age") is not None and hold.get("origin") in ORIGINS and isinstance(hold.get("name"), str):
                lamp.hold = _Hold(mono - hold["age"] - down, hold["origin"], hold["name"][:200], min(86399, num(hold, "sec", 0)))
            for key, name in (("alarm", "alarm"), ("off", "off_mono")):
                age = num(row, key)
                if age is not None:
                    setattr(lamp, name, mono - age - down)
