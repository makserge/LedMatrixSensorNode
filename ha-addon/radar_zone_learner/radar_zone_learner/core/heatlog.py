"""Heat maps for somebody who looks for a better way to decide (0.17.0). Pure. Nothing is decided by them.

One day of local time at a time, in map centimetres: the seconds people were seen in each cell, where the radars first saw somebody
(``begin``) and where they lost them (``end``), each by the hour; what the zones said (``visits``); and where the sensors hung (``sensors``),
because a position is only as good as the place of its sensor on the map.

``export`` is what the file of a day holds: {"schema", "day", "cell_cm", "seen" | "begin" | "end": [[hour, x, y, n]], "visits": [[ms, zone,
"enter" | "leave", via, people]], "sensors": [[ms, source, pose]]}; x and y are the middle of the cell.
"""
from __future__ import annotations

import datetime as _dt
import math
import re
from typing import Iterable, Optional, Sequence

SCHEMA = 1
CELL_CM = 10
LAYERS = ("seen", "begin", "end")
KEEP_DAYS = 14
VISITS_MAX, SENSORS_MAX = 3000, 200
FAR_CM = 6000                                # the map is at most 50 m wide
NIGHT_H = (22, 7)                            # "night" of the page
DAY_RE = re.compile(r"^\d{4}-\d\d-\d\d\Z")
PARTS = ("all", "day", "night")


def day_name(date_ord: int) -> str:
    return _dt.date.fromordinal(date_ord).isoformat()


def _cell(v: float) -> int:
    return int(math.floor(v / CELL_CM)) * CELL_CM + CELL_CM // 2


class HeatLog:
    """The day that runs."""

    def __init__(self, day: str, data: Optional[dict] = None) -> None:
        self.day = day
        self.cells: dict = {k: {} for k in LAYERS}           # layer -> {(hour, x, y): n}
        self.visits: list = []
        self.sensors: list = []
        self.dirty = False
        self._there: dict = {}                               # track -> its last place
        self._last: Optional[int] = None
        data = clean(data)
        if data is not None and data["day"] == day:
            for k in LAYERS:
                self.cells[k] = {(h, x, y): n for h, x, y, n in data[k]}
            self.visits, self.sensors = data["visits"], data["sensors"]

    def _add(self, layer: str, hour: int, x: float, y: float, n: int = 1) -> None:
        if abs(x) <= FAR_CM and abs(y) <= FAR_CM:
            key, d = (hour, _cell(x), _cell(y)), self.cells[layer]
            d[key] = d.get(key, 0) + n
            self.dirty = True

    def step(self, now_ms: int, hour: int, people: Iterable[tuple], trails: Sequence[tuple], live: Iterable[str], poses: dict) -> None:
        """``people``: (x, y) of those seen now. ``trails``: ``Source.trails``. ``live``: the sources that work; one that fell silent has lost
        nobody. ``poses``: source id -> the pose in force."""
        ms = 1000 if self._last is None else now_ms - self._last
        if 0 <= ms < 1000:                                   # the zones are worked out more often than once a second
            return
        secs = ms // 1000 if 0 < ms < 3000 else 1            # after a gap, or a clock that was set, only what is seen now counts
        self._last = self._last + 1000 * secs if self._last is not None and 0 < ms < 3000 else now_ms
        for x, y in people:
            self._add("seen", hour, x, y, secs)
        there, live = {}, set(live)
        for key, x, y, x0, y0, _ in trails:
            if key not in self._there:
                self._add("begin", hour, x0, y0)
            there[key] = (x, y)
        for key, at in self._there.items():
            if key not in there and key[0] in live:
                self._add("end", hour, *at)
        self._there = there
        known = {s: p for _, s, p in self.sensors}
        for sid, pose in poses.items():
            if known.get(sid) != pose and len(self.sensors) < SENSORS_MAX:
                self.sensors.append([now_ms, sid, dict(pose)])
                self.dirty = True

    def note(self, events) -> None:
        """``MapZoneEvent``s."""
        for e in events:
            if len(self.visits) < VISITS_MAX:
                self.visits.append([e.at_ms, e.zone, e.kind, e.via, e.people])
                self.dirty = True

    def next_day(self, day: str) -> "HeatLog":
        """Whoever is there at midnight did not just come."""
        new = HeatLog(day)
        new._there, new._last = self._there, self._last
        return new

    def export(self) -> dict:
        return {"schema": SCHEMA, "day": self.day, "cell_cm": CELL_CM, **{k: [[*c, n] for c, n in sorted(self.cells[k].items())] for k in LAYERS},
                "visits": list(self.visits), "sensors": list(self.sensors)}


def _ints(row: object, n: int) -> bool:
    return isinstance(row, list) and len(row) == n and all(type(v) is int for v in row)


def clean(data: object) -> Optional[dict]:
    """The content of a file, None when it is not one of ours."""
    if not isinstance(data, dict) or data.get("schema") != SCHEMA or data.get("cell_cm") != CELL_CM or not isinstance(data.get("day"), str) \
            or not DAY_RE.match(data["day"]) or not all(isinstance(data.get(k), list) for k in (*LAYERS, "visits", "sensors")):
        return None
    if not all(_ints(r, 4) and 0 <= r[0] < 24 and r[3] > 0 for k in LAYERS for r in data[k]):
        return None
    if not all(isinstance(r, list) and len(r) == 5 and type(r[0]) is int for r in data["visits"]) \
            or not all(isinstance(r, list) and len(r) == 3 and type(r[0]) is int and isinstance(r[2], dict) for r in data["sensors"]):
        return None
    return data


def picture(days: Iterable[dict], layer: str, part: str = "all") -> list:
    """[[x, y, n]] of several days together."""
    out: dict = {}
    for d in days:
        for h, x, y, n in d[layer]:
            if part == "all" or (h >= NIGHT_H[0] or h < NIGHT_H[1]) == (part == "night"):
                out[(x, y)] = out.get((x, y), 0) + n
    return [[x, y, n] for (x, y), n in sorted(out.items())]


__all__ = ["CELL_CM", "DAY_RE", "HeatLog", "KEEP_DAYS", "LAYERS", "PARTS", "clean", "day_name", "picture"]
