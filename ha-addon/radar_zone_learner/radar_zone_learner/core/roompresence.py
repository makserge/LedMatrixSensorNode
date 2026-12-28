"""Who is in the room, for the room light (contract 7.2, P1 to P10). Pure.

Two clocks: ``mono`` of ``Now`` for "is seen now", and ``w``, *watched* milliseconds, which stand still while no sensor of the room watches.
``RoomLight`` owns the object, tells it the time first (``advance``) and reads ``events`` after every call.
"""
from __future__ import annotations

import math
from typing import Optional, Sequence

from .mapgeom import point_in_poly
from .roomtypes import (ARRIVAL_OPEN_MS, AWAY_MS, BED_CLEAR_MS, BED_EXIT_CM, BED_EXIT_MS, BED_LIKELY_MS, BED_SETTLE_MS, DESK_SETTLE_MS, FRESH_MS, PATH_OFF_MS,
                        PLACE_GAP_MS, PLACE_LEFT_MS, PLACE_LOST_MS, SENSOR_STATES, SIGHT_HITS, SLEEPER_MAX_MS, UNCERTAIN_MS, Area, Areas, Now, Sight)

FORGET_MS = 10_000                       # a track not seen for this long never comes back under its number
TOGETHER_MS = 1000                       # sightings this close to the last one count for "where was the last sighting"

# events
E_DEPARTED, E_EMPTY, E_SLEEPER, E_AWAKE, E_ARRIVAL, E_EXPIRED = "departed", "empty", "sleeper", "awake", "arrival", "expired"


def _edge_cm(x: float, y: float, poly: tuple) -> float:
    best = math.inf
    x0, y0 = poly[-1]
    for x1, y1 in poly:
        dx, dy = x1 - x0, y1 - y0
        n = dx * dx + dy * dy
        k = max(0.0, min(1.0, ((x - x0) * dx + (y - y0) * dy) / n)) if n else 0.0
        best = min(best, math.hypot(x - x0 - k * dx, y - y0 - k * dy))
        x0, y0 = x1, y1
    return best


def outside_cm(x: float, y: float, area: Area) -> float:
    """How far a point is outside an area grown by its margin; 0 or less = inside."""
    d = _edge_cm(x, y, area.poly_cm)
    return (-d if point_in_poly(x, y, area.poly_cm) else d) - area.margin_cm


class _Track:
    __slots__ = ("place", "mono", "w", "was_bed", "out_w", "left")

    def __init__(self) -> None:
        self.place = "other"
        self.mono = self.w = 0                   # the last sighting
        self.was_bed = False                     # seen in the bed since it last left it
        self.out_w: Optional[int] = None         # seen more than BED_EXIT_CM outside every bed since
        self.left: dict = {}                     # place it was seen at -> None, or the first sighting elsewhere after that


class _Place:
    """The desk or the bed: settled or not (P7)."""
    __slots__ = ("need", "last_w", "else_w", "acc", "settled_mono", "settled_w")

    def __init__(self, need: int) -> None:
        self.need = need
        self.last_w: Optional[int] = None
        self.else_w: Optional[int] = None        # somebody was seen elsewhere
        self.reset()

    def reset(self) -> None:
        self.acc = 0
        self.settled_mono: Optional[int] = None
        self.settled_w = 0

    @property
    def settled(self) -> bool:
        return self.settled_mono is not None

    def here(self, w: int, mono: int) -> bool:
        """A sighting there. True: settled from now on."""
        gap = w - self.last_w if self.last_w is not None else None
        if gap is None:
            self.acc = 0
        elif gap <= PLACE_GAP_MS:
            self.acc += gap
        elif self.else_w is not None and self.else_w > self.last_w:
            self.acc = 0
        self.last_w = w
        if not self.settled and self.acc >= self.need:
            self.settled_mono, self.settled_w = mono, w
            return True
        return False

    def since_ms(self, w: int) -> int:
        """How long somebody has been there, the settling included."""
        return w - self.settled_w + self.need if self.settled else self.acc


class Presence:
    def __init__(self, now: Now) -> None:
        self.areas = Areas()
        self.empty_ms = 900_000
        self.away_ms = AWAY_MS                   # longer while somebody has just switched the last lamp off
        self.mono = now.mono
        self.w = 0
        self.sensors = "fault"
        self.off_mono: Optional[int] = None      # the radar has been switched off since
        self.blind_mono: Optional[int] = now.mono - UNCERTAIN_MS     # nobody has watched since; None while somebody does
        self.fault_mono: Optional[int] = None    # the sensors have a fault since
        self.unsure = False                      # that was long: the next sighting may be somebody who was there all the time
        self.seen_w = 0                          # the last sighting of anybody; the start counts as one
        self.seen_mono: Optional[int] = None
        self.last_place = ""                     # "" = nobody was seen yet
        self.out_mono: Optional[int] = None      # the last sighting outside every bed
        self.out_w = 0
        self.departed = self.empty = False
        self.sleeper = self.up = False
        self.sleep_why = ""                      # of the last ``sleeper``
        self.lay = False                         # ``lain`` when the room became empty
        self.left_mono: Optional[int] = None     # somebody was seen to leave the bed
        self.exit_w: Optional[int] = None        # somebody left the bed, and nobody was seen in it since
        self.arrival_mono: Optional[int] = None
        self.certain = True
        self.tracks: dict = {}
        self.desk, self.bed = _Place(DESK_SETTLE_MS), _Place(BED_SETTLE_MS)
        self.events: list = []

    # ------------------------------------------------------------ settings and restart
    def configure(self, areas: Areas, empty_ms: int) -> None:
        self.empty_ms = empty_ms
        if areas != self.areas:
            self.areas = areas
            self.tracks = {}
            slept = self.bed.last_w
            self.desk, self.bed = _Place(DESK_SETTLE_MS), _Place(BED_SETTLE_MS)
            self.bed.last_w = slept
            if not areas.bed:
                self.sleeper = self.up = False

    def restore(self, unseen: int, last_place: str, empty: bool, sleeper: bool, bed_age: Optional[int], bed_acc: int, blind: int, up: bool,
                away_ms: int, now: Now) -> None:
        self.seen_w = self.w - unseen
        self.out_w = self.seen_w
        self.last_place = last_place
        self.empty, self.sleeper, self.up = empty, sleeper, up
        self.away_ms = away_ms
        self.departed = unseen >= away_ms and last_place == "other"
        self.blind_mono = now.mono - blind
        if bed_age is not None or sleeper:
            self.bed.last_w = self.w - (bed_age or 0)
        self.bed.acc = bed_acc

    # ------------------------------------------------------------ time
    def advance(self, now: Now) -> None:
        if now.mono > self.mono:
            if self.sensors == "live":
                self.w += now.mono - self.mono
            self.mono = now.mono
        self._edges()

    def set_sensors(self, sensors: str) -> None:
        sensors = sensors if sensors in SENSOR_STATES else "fault"
        if sensors == "live":
            if self.blind_mono is not None:
                self._long_blind()
                self.blind_mono = None
        elif self.blind_mono is None:
            self.blind_mono = self.mono
        self.off_mono = (self.off_mono if self.off_mono is not None else self.mono) if sensors == "off" else None
        self.fault_mono = (self.fault_mono if self.fault_mono is not None else self.mono) if sensors == "fault" else None
        self.sensors = sensors

    def _long_blind(self) -> None:
        """Nobody watched for long: the next sighting may be anybody, and who sat at the desk may have left."""
        if self.blind_mono is not None and self.mono - self.blind_mono >= UNCERTAIN_MS:
            self.unsure = True
            self.desk.reset()
            self.bed.reset()

    @property
    def unseen(self) -> int:
        return self.w - self.seen_w

    def fresh(self, mono: Optional[int]) -> bool:
        return mono is not None and self.mono - mono <= FRESH_MS

    def _edges(self) -> None:
        """What the time alone changes."""
        w = self.w
        for k in [k for k, t in self.tracks.items() if self.mono - t.mono > FORGET_MS]:
            del self.tracks[k]
        for name, place in (("desk", self.desk), ("bed", self.bed)):
            if place.settled and place.last_w is not None and w - place.last_w >= PLACE_LOST_MS and any(
                    t.place != name and self.fresh(t.mono) for t in self.tracks.values()):
                place.reset()
        if not self.departed and self.unseen >= self.away_ms and self.last_place == "other":
            self.departed = True
            self._gone(E_DEPARTED)
        if not self.empty and self.unseen >= self.empty_ms:
            self.empty = True
            self._gone(E_EMPTY)
        if self.sleeper:
            if self.exit_w is not None and w - self.exit_w >= BED_CLEAR_MS:
                self.wake()
            elif self.bed.last_w is not None and w - self.bed.last_w >= SLEEPER_MAX_MS:
                self.wake()
        if self.up and self.bed_now and not self.out:
            self.up = False
        if self.arrival_mono is not None and self.mono - self.arrival_mono >= ARRIVAL_OPEN_MS:
            self.events.append(E_EXPIRED)            # RoomLight closes it, with the reason
            self.arrival_mono = None

    @property
    def lain(self) -> bool:
        """The last sighting was in the bed, and he had not only walked past it."""
        return self.last_place == "bed" and (self.bed.settled or self.bed.acc >= BED_LIKELY_MS)

    def _gone(self, event: str) -> None:
        self.lay = self.lain
        self.desk.reset()
        self.bed.reset()
        self.up = False
        self.events.append(event)

    def wake(self) -> None:
        if self.sleeper:
            self.sleeper = False
            self.events.append(E_AWAKE)

    def fall_asleep(self, why: str = "Seen there for 3 min.") -> None:
        if not self.sleeper:
            self.sleep_why = why
            self.sleeper = True
            self.exit_w = None
            if self.bed.last_w is None:              # SLEEPER_MAX_MS counts from here
                self.bed.last_w = self.w
            self.events.append(E_SLEEPER)

    # ------------------------------------------------------------ sightings
    def place_of(self, x: float, y: float) -> tuple:
        """(place, centimetres outside the nearest bed)."""
        far = min((outside_cm(x, y, a) for a in self.areas.bed), default=math.inf)
        if far <= 0:
            return "bed", far
        return ("desk" if any(outside_cm(x, y, a) <= 0 for a in self.areas.desk) else "other"), far

    def sights(self, sights: Sequence[Sight]) -> None:
        """What one sensor has just seen; ``advance`` was called before."""
        got, quick = [], []
        for s in sights:
            key = (s.source, s.track)
            if s.age_ms > FRESH_MS or not (key in self.tracks or s.hits >= SIGHT_HITS):
                continue
            (quick if s.track < 0 else got).append((key, *self.place_of(s.x_cm, s.y_cm)))
        if not got and not quick:
            return
        w, mono = self.w, self.mono
        bed_before = self.bed_now or any(p == "bed" for _, p, _ in got + quick)
        self._long_blind()
        if self.departed or self.empty or self.unsure:
            self.arrival_mono = mono
            self.certain = self.departed or self.empty
            self.up = False
            self.events.append(E_ARRIVAL)
        arrived = self.arrival_mono == mono
        self.departed = self.empty = self.unsure = False
        if self.blind_mono is not None:
            self.blind_mono = mono                   # somebody watches after all; the tick is only late
        self.seen_w, self.seen_mono = w, mono
        new = []
        for key, place, far in got:
            t = self.tracks.get(key)
            if t is None:
                t = self.tracks[key] = _Track()
                new.append((place, far))
            t.place, t.mono, t.w = place, mono, w
        places = {p for _, p, _ in got + quick}
        if places - {"bed"}:
            self.out_mono, self.out_w = mono, w
        near = places | {t.place for t in self.tracks.values() if mono - t.mono <= TOGETHER_MS}
        self.last_place = "bed" if "bed" in near else "desk" if "desk" in near else "other"
        if not got:
            return
        self._settle({p for _, p, _ in got})
        for key, place, far in got:
            self._walk(self.tracks[key], place, far)
        if self.sleeper and not arrived and not bed_before and any(p != "bed" and far > BED_EXIT_CM for p, far in new):
            self.up = True
        if self.up and self.bed_now and not self.out:
            self.up = False

    def _settle(self, places: set) -> None:
        w, mono = self.w, self.mono
        for name, place in (("desk", self.desk), ("bed", self.bed)):
            if places - {name}:
                place.else_w = w
            if name in places and place.here(w, mono) and name == "bed":
                self.fall_asleep()
        if "bed" in places:
            self.exit_w = None

    def _walk(self, t: _Track, place: str, far: float) -> None:
        """One person: did he leave a place?"""
        w = self.w
        for name in list(t.left):
            if name == place:
                continue
            if t.left[name] is None:
                t.left[name] = w
            if w - t.left[name] >= PLACE_LEFT_MS:
                del t.left[name]
                spot = self.desk if name == "desk" else self.bed
                if spot.settled and not any(o.place == name and self.fresh(o.mono) for o in self.tracks.values()):
                    spot.reset()
        if place != "other":
            t.left[place] = None
        if place == "bed":
            t.was_bed, t.out_w = True, None
        elif t.was_bed and far > BED_EXIT_CM:
            if t.out_w is None:
                t.out_w = w
            elif w - t.out_w >= BED_EXIT_MS:
                t.was_bed, t.out_w = False, None
                self.left_mono = self.mono
                if self.sleeper or self.bed.settled:
                    self.up = True
                if self.sleeper and (self.bed.last_w is None or w > self.bed.last_w):
                    self.exit_w = w
        else:
            t.out_w = None

    # ------------------------------------------------------------ what the rules read
    @property
    def out(self) -> bool:
        return self.fresh(self.out_mono)

    @property
    def bed_now(self) -> bool:
        return any(t.place == "bed" and self.fresh(t.mono) for t in self.tracks.values())

    @property
    def out60(self) -> bool:
        return self.w - self.out_w >= PATH_OFF_MS
