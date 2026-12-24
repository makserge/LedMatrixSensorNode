"""The everyday quality counters (0.7.3): counts per local day and per confirmed zone, derived from what the zone evaluator
already says. Owner: CORE. Pure (no clock of its own: the caller passes the local date ordinal).

Why: a hand test of the radar was too hard (a person who sits still is dropped by the radar, hand tasks could not be scored), so
the quality of the zones is read from everyday behaviour: how often a zone turns on and off, how many of the periods are very
short, how often it flips back on within seconds, how it was left, how often a person vanished inside it and how long it was
occupied. Counts only: no position, no name, no time of day.

The source is the evaluator's own ``ZoneEvent`` stream (enter, leave with its ``via``) and its passive notes (``ZoneEval``
``drain_notes``: a member that vanished, a vanished member that came back). The evaluator is not changed by this module and does
not read it.

Per zone and per local day (``KEYS``):

``enters``        on transitions (``enter`` events)
``periods``       occupancy periods: on-to-off cycles (``leave`` events), counted on the day of the leave
``short_periods`` periods shorter than ``SHORT_S`` (10 s)
``flips``         ons that came within ``FLIP_MS`` (30 s, device time) after an off of the same zone: that off was a flip
``edge_leaves``   leaves by an outside detection (``via`` edge), ``hold_leaves`` by an expired hold (``hold_expired``),
``door_leaves``   by a moving death at a door (``door_death``), ``early_leaves`` by the early clear of an LD2412-reliable zone
``gaps``          times a member track vanished (no detection for 2 s while inside)
``gap_max_s``     the longest vanish that ended with the person coming back, seconds
``occ_s``         occupied seconds (the dwell of every period, counted on the day of the leave)

``today`` and ``yesterday`` live in the ``zone7`` container (``qt``, ``qy``) so a restart keeps them. The snapshot of a day is
frozen when the local date changes. A snapshot is only stored once a zone had something to count, so a learner without zone
events keeps exactly the state it had before.
"""
from __future__ import annotations

from datetime import date
from typing import Optional

from .p7state import Q_KEYS as KEYS, Q_ZONES_MAX, Q_COUNT_MAX, default_q

SHORT_S = 10
FLIP_MS = 30000
ATTR_ZONES_MAX = 20                  # zones in one status attribute (the busiest ones; a zone with nothing counted is left out)
_VIA = {"edge": "edge_leaves", "hold_expired": "hold_leaves", "door_death": "door_leaves", "early": "early_leaves"}
POOL_MAX_KEYS = ("gap_max_s",)       # pooled over zones (and over nights) by the maximum, every other counter by the sum


def iso(date_ord: int) -> str:
    return date.fromordinal(date_ord).isoformat()


def _bump(row: dict, key: str, n: int = 1) -> None:
    row[key] = min(Q_COUNT_MAX, row[key] + n)


class Quality:
    """Reads ``zone7.qt`` and ``zone7.qy`` (the learner's ``Zone7``); ``last_off`` is RAM only (the flip rule)."""

    def __init__(self, zone7) -> None:
        self.z7 = zone7
        self.last_off: dict = {}          # zid -> device ms of its last leave

    # ------------------------------------------------------------ the day
    def roll(self, today: int) -> None:
        """Freezes the day in progress when the local date changed: today's snapshot becomes yesterday's when it is the day
        before, else it is dropped (the app was not running that day)."""
        z7 = self.z7
        qt = z7.qt
        if qt is not None and qt["d"] != today:
            if qt["d"] > today:
                return                                    # the clock went back: nothing is frozen, nothing is lost
            z7.qy = qt if qt["d"] == today - 1 else None
            z7.qt = None
        qy = z7.qy
        if qy is not None and qy["d"] < today - 1:
            z7.qy = None

    def _row(self, zid: str, today: int) -> Optional[dict]:
        z7 = self.z7
        if z7.qt is None:
            z7.qt = {"d": today, "z": {}}
        zones = z7.qt["z"]
        row = zones.get(zid)
        if row is None:
            if len(zones) >= Q_ZONES_MAX:
                return None
            row = zones[zid] = default_q()
        return row

    # ------------------------------------------------------------ feeding
    def feed(self, events, notes, today: int) -> None:
        """The ``ZoneEvent`` list and the evaluator's notes drained at one step, counted on ``today`` (the local date of the
        step: an event within a second of midnight may land on the next day)."""
        self.roll(today)
        for ev in events:
            row = self._row(ev.id, today)
            if row is None:
                continue
            if ev.kind == "enter":
                _bump(row, "enters")
                off = self.last_off.pop(ev.id, None)
                if off is not None and 0 <= ev.t_dev_ms - off <= FLIP_MS:
                    _bump(row, "flips")
            elif ev.kind == "leave":
                _bump(row, "periods")
                if ev.dwell_s < SHORT_S:
                    _bump(row, "short_periods")
                key = _VIA.get(ev.via)
                if key is not None:
                    _bump(row, key)
                _bump(row, "occ_s", max(0, int(ev.dwell_s)))
                self.last_off[ev.id] = ev.t_dev_ms
        for note in notes:
            row = self._row(note[1], today)
            if row is None:
                continue
            if note[0] == "gap":
                _bump(row, "gaps")
            elif note[0] == "gap_end":
                row["gap_max_s"] = min(Q_COUNT_MAX, max(row["gap_max_s"], int(note[2])))

    # ------------------------------------------------------------ views
    def today_snapshot(self, today: int) -> dict:
        qt = self.z7.qt
        return qt if qt is not None and qt["d"] == today else {"d": today, "z": {}}

    def yesterday_snapshot(self, today: int) -> dict:
        qy = self.z7.qy
        return qy if qy is not None and qy["d"] == today - 1 else {"d": today - 1, "z": {}}

    @staticmethod
    def attr(snap: dict) -> dict:
        """The status attribute of a snapshot: ``{"date": "YYYY-MM-DD", "zones": {zid: {counter: int}}}``, at most
        ``ATTR_ZONES_MAX`` zones (the ones with most periods, then enters, then id), a zone with every counter 0 left out."""
        rows = [(zid, row) for zid, row in snap["z"].items() if any(row.values())]
        rows.sort(key=lambda r: (-r[1]["periods"], -r[1]["enters"], r[0]))
        return {"date": iso(snap["d"]), "zones": {zid: dict(row) for zid, row in sorted(rows[:ATTR_ZONES_MAX])}}

    @staticmethod
    def pooled(snap: dict) -> dict:
        """The counters of a snapshot summed over its zones (``gap_max_s`` by the maximum): no id, no date."""
        out = default_q()
        for row in snap["z"].values():
            for k in KEYS:
                out[k] = max(out[k], row[k]) if k in POOL_MAX_KEYS else min(Q_COUNT_MAX, out[k] + row[k])
        return out

    def yesterday_pooled(self, today: int) -> Optional[dict]:
        """The pooled counters of yesterday for the nightly line, or ``None`` when no zone had anything to count."""
        snap = self.yesterday_snapshot(today)
        if not any(any(row.values()) for row in snap["z"].values()):
            return None
        return self.pooled(snap)
