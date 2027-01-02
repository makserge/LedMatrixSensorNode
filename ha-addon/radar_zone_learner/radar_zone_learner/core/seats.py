"""Who sits where (0.16.0). Pure. For zones with ``leave.stay_min``: a radar loses people who sit still, but sees them come and go.

Whoever stays in one place of such a zone for ``SIT_MS`` takes a *seat* there. The zone is on while it has a seat, whether somebody is seen or
not. A seat is freed only by its own person: outside the zone and ``AWAY_CM`` from the seat, or sitting down in another zone. Its own person is
the track that sat there, or one that begins within ``SPOT_CM`` of it while nobody is tracked on it. Anybody else, passing, standing beside it
or leaving, frees nothing. A seat nobody was seen on for ``stay_min`` minutes is dropped.

Somebody who is lost inside the zone has sat down too, if they were in it for ``IN_MS`` and nobody begins within walking distance for
``LOST_MS`` (0.16.2: a radar may lose them on a sofa before they were still for ``SIT_MS``). Until then the zone waits for them.

The direction somebody walks in is not used: a passer first seen near a sitter who is lost looks just like the sitter leaving.

A walk the radar cuts in two goes on only if the lost point was walking: with a second point beside it at that moment, or with a new one
within walking distance. A point that stood still does not jump to somebody who passes.
"""
from __future__ import annotations

import math
from collections import deque
from typing import Callable, Optional, Sequence

SIT_MS, STILL_CM = 5_000, 45.0
AWAY_CM, SPOT_CM = 120.0, 70.0
PAIR_CM, LINK_MS, LINK_MAX_CM = 80.0, 10_000, 300.0
WALK_MS, WALK_CM = 3_000, 80.0
IN_MS, LOST_MS = 2_000, 10_000


def _reach(ms: int) -> float:
    """How far from where they were lost somebody may begin again after so long."""
    return min(LINK_MAX_CM, 100.0 + ms / 10.0)


class Seat:
    __slots__ = ("zone", "at", "seen", "source")

    def __init__(self, zone: str, at: tuple, seen: int, source: str) -> None:
        self.zone, self.at, self.seen, self.source = zone, at, seen, source


class _Track:
    __slots__ = ("way", "born", "seen", "real", "walks", "seat", "zone", "since")

    def __init__(self, at: tuple, seen: int) -> None:
        self.way: deque = deque([(seen, at)])
        self.born = self.real = self.seen = seen             # wall ms; ``real``: of the last point that was not the same as before
        self.walks = False
        self.seat: Optional[Seat] = None
        self.zone: Optional[str] = None                      # the one it is in, and since when
        self.since = seen

    @property
    def at(self) -> tuple:
        return self.way[-1][1]

    def add(self, at: tuple, seen: int) -> None:
        moved = math.dist(at, self.at) > 0.5
        self.way.append((seen, at))
        self.seen = seen
        while len(self.way) > 1 and seen - self.way[1][0] >= SIT_MS:
            self.way.popleft()
        if moved:
            self.real = seen
            self.walks = max(math.dist(q, at) for ms, q in self.way if ms >= seen - WALK_MS) >= WALK_CM
        if self.still:
            self.walks = False

    @property
    def still(self) -> bool:
        return self.seen - self.born >= SIT_MS and all(math.dist(q, self.at) <= STILL_CM for _, q in self.way)


class Seats:
    def __init__(self) -> None:
        self.seats: list = []
        self._tracks: dict = {}              # (source, track) -> _Track
        self._lost: list = []                # (source, _Track) that ended a moment ago
        self._gone: list = []                # (source, _Track) lost in a zone without a seat

    def drop(self, zone: str) -> None:
        self.seats = [q for q in self.seats if q.zone != zone]
        self._gone = [(s, t) for s, t in self._gone if t.zone != zone]

    def waits(self, zone: str) -> bool:
        """Somebody was lost in it a moment ago."""
        return any(t.zone == zone for _, t in self._gone)

    def of(self, zone: str) -> list:
        return [q for q in self.seats if q.zone == zone]

    def _owned(self, seat: Seat, source: Optional[str] = None) -> bool:
        return any(t.seat is seat and (source is None or s == source) for (s, _), t in self._tracks.items())

    def step(self, now_ms: int, trails: Sequence[tuple], where: Callable[[float, float], Optional[str]], inside: Callable[[float, float, str], bool]) -> set:
        """``trails``: ``Source.trails`` of all sources. ``where``: the zone of a point, None: none of these zones. ``inside``: is a point in
        that zone. The zones whose last seat was freed by somebody who left it."""
        there, freed = {t[0] for t in trails}, set()
        for key in [k for k in self._tracks if k not in there]:
            self._end(key[0], self._tracks.pop(key))
        newest = max([t[-1] for t in trails], default=None)
        if newest is not None:
            self._lost = [(s, t) for s, t in self._lost if newest - t.real <= LINK_MS]
        now = []
        for key, x, y, x0, y0, seen in trails:
            t = self._tracks.get(key)
            if t is None:
                t = _Track((x, y), seen)
                self._begin(key[0], t, (x0, y0))
                self._again(key[0], t, (x0, y0))
                self._tracks[key] = t
            elif seen > t.seen:
                t.add((x, y), seen)
            else:
                continue                                     # not seen since the last time
            now.append((key[0], t))
        for source, t in now:
            if t.seat is not None and t.seat not in self.seats:
                t.seat = None
            zone, seat = where(*t.at), t.seat
            if zone != t.zone:
                t.zone, t.since = zone, t.seen
            if t.still and zone is not None:
                if seat is None or seat.zone != zone:
                    if seat is not None:
                        freed |= self._free(t)
                    t.seat = seat = self._shared(source, zone, t.at)
                    if seat is None:
                        t.seat = seat = Seat(zone, t.at, t.seen, source)
                        self.seats.append(seat)
                seat.at, seat.seen = t.at, max(seat.seen, t.seen)
            elif seat is not None:
                if inside(*t.at, seat.zone):
                    seat.seen = max(seat.seen, t.seen)
                elif math.dist(t.at, seat.at) >= AWAY_CM:
                    freed |= self._free(t)
        for source, t in [q for q in self._gone if now_ms - q[1].real >= LOST_MS]:
            self._gone.remove((source, t))
            if all(q.zone != t.zone or math.dist(q.at, t.at) > SPOT_CM for q in self.seats):
                self.seats.append(Seat(t.zone, t.at, t.seen, source))
        return freed

    def _free(self, t: _Track) -> set:
        """Its person has left the seat of ``t``. Another radar may still see them on it."""
        seat, t.seat = t.seat, None
        if self._owned(seat):
            return set()
        self.seats.remove(seat)
        return set() if self.of(seat.zone) else {seat.zone}

    def _shared(self, source: str, zone: str, at: tuple) -> Optional[Seat]:
        """Two radars, one person."""
        return next((q for q in self.seats if q.zone == zone and math.dist(q.at, at) <= PAIR_CM and self._owned(q) and not self._owned(q, source)), None)

    def _end(self, source: str, t: _Track) -> None:
        if t.seat is not None and t.seat in self.seats and t.walks:
            for (s, _), u in self._tracks.items():           # one body seen as two points
                if s == source and u.seat is None and any(abs(ms - t.seen) <= 1000 and math.dist(p, t.at) <= PAIR_CM for ms, p in u.way):
                    u.seat, t.seat = t.seat, None
                    return
        if t.seat is not None:
            self._lost.append((source, t))
        elif t.zone is not None and t.seen - t.since >= IN_MS and not self._beside(source, t):
            self._gone.append((source, t))

    def _beside(self, source: str, t: _Track) -> bool:
        """Another point of the radar was next to it at the end: nobody is lost."""
        return any(s == source and any(abs(ms - t.seen) <= 1000 and math.dist(p, t.at) <= PAIR_CM for ms, p in u.way) for (s, _), u in self._tracks.items())

    def _again(self, source: str, t: _Track, born: tuple) -> None:
        """Whoever was lost nearby is this one."""
        near = [(math.dist(born, u.at), i) for i, (s, u) in enumerate(self._gone) if s == source and math.dist(born, u.at) <= _reach(t.seen - u.real)]
        if near:
            self._gone.pop(min(near)[1])

    def _begin(self, source: str, t: _Track, born: tuple) -> None:
        free = [(math.dist(born, q.at), i) for i, q in enumerate(self.seats) if not self._owned(q, source)]
        if free and min(free)[0] <= SPOT_CM:
            t.seat = self.seats[min(free)[1]]
            for _, u in self._lost:
                if u.seat is t.seat:
                    u.seat = None
            return
        ways = [(math.dist(born, u.at), i) for i, (s, u) in enumerate(self._lost) if s == source and u.walks and u.seat in self.seats
                and not self._owned(u.seat, source) and math.dist(born, u.at) <= _reach(t.seen - u.real)]
        if ways:
            u = self._lost[min(ways)[1]][1]
            t.seat, u.seat = u.seat, None


__all__ = ["Seat", "Seats"]
