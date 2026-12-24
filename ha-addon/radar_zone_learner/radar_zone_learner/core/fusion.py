"""Votes of the sources -> one state per map zone (part A). Pure; design section 4.

A zone is occupied while any of its live sensors says so. A sensor that goes silent while it held a zone leaves a *carry*: the zone stays
on until that sensor's last sighting plus the leave delay, so a silent sensor neither clears a zone nor holds it for ever.

A sector on the map knows no walls. A sensor that has never seen anybody in a zone where others have (``sure``) cannot say on its own that
the zone is empty: when all of those are silent the zone is "unavailable", as if that sensor did not cover it.
"""
from __future__ import annotations

import math
from typing import Mapping, Sequence

from .maptypes import MapZoneEvent, ZoneNow

COVER_MIN = 0.30                     # a source covers a zone when its sector holds at least this share of it
MERGE_M = 0.8                        # two radars see the same person within this distance; never two tracks of one radar
START_MS = 30_000                    # a zone nobody has said anything about yet is "starting" for this long, then "unavailable"


class _Zone:
    __slots__ = ("key", "since", "state", "occ", "votes", "carry", "born", "delay", "covering", "sure")

    def __init__(self, key) -> None:
        self.key = key
        self.state = "starting"
        self.since = None                    # wall ms of the last real change of ``occ``
        self.occ = None                      # None: not known (start, silence)
        self.votes: dict = {}                # source id -> its last vote, while it is valid
        self.carry: dict = {}                # source id -> wall ms until which its last sighting counts
        self.born = None
        self.delay = 0
        self.covering: tuple = ()
        self.sure: set = set()               # source ids that have seen somebody in this zone, or were chosen for it by hand


class Fusion:
    def __init__(self, time_model=None) -> None:
        self.tm = time_model
        self.zones: dict = {}

    def configure(self, zones: Sequence[dict], covering: Mapping[str, tuple], delays: Mapping[str, int],
                  seen: Mapping[str, Sequence] = {}) -> None:
        """``covering``: zone id -> source ids. A zone that did not change keeps its state. ``seen``: what ``seen()`` said before a
        restart."""
        out = {}
        for z in zones:
            key = (tuple(map(tuple, z["poly_cm"])), z["margin_cm"], z["count_passers"])
            old = self.zones.get(z["id"])
            n = out[z["id"]] = old if old is not None and old.key == key else _Zone(key)
            n.delay = int(delays[z["id"]])
            n.covering = tuple(covering.get(z["id"], ()))
            n.sure = (n.sure | set(seen.get(z["id"], ())) | (set(z["sources"]) if z.get("sources", "auto") != "auto" else set())) & set(n.covering)
        self.zones = out

    def seen(self) -> dict:
        """zone id -> the sources that have proved to see it."""
        return {zid: sorted(z.sure) for zid, z in self.zones.items() if z.sure}

    def forget(self, source: str) -> None:
        """It hangs somewhere else now."""
        for z in self.zones.values():
            z.sure.discard(source)

    def step(self, now_ms: int, votes: Mapping[str, Mapping[str, object]]) -> tuple:
        """``votes``: source id -> zone id -> ZoneVote. Returns ([MapZoneEvent], {zone id: ZoneNow}). No event is ever made from
        time nobody observed: unavailable -> anything and anything -> unavailable are states without an event."""
        events, out = [], {}
        for zid, z in self.zones.items():
            ev, out[zid] = self._zone(zid, z, now_ms, votes)
            if ev is not None:
                events.append(ev)
        return events, out

    @staticmethod
    def _zone(zid: str, z: _Zone, now: int, votes) -> tuple:
        if z.born is None:
            z.born = now
        valid = {}
        for s in z.covering:
            v = votes.get(s, {}).get(zid)
            if v is not None and v.valid:
                valid[s] = v
        before = z.votes
        for s, v in before.items():
            if s not in valid and v.occ:                      # it held the zone and says nothing now
                seen = v.last_seen_ms if v.last_seen_ms is not None else now
                z.carry[s] = max(z.carry.get(s, 0), min(seen, now) + z.delay * 1000)
        ended = [s for s, until in z.carry.items() if until <= now]
        for s in ended:
            del z.carry[s]
        for s, v in valid.items():
            if v.occ:                                         # it sees for itself again
                z.carry.pop(s, None)
                z.sure.add(s)
        z.votes = valid
        if not z.covering:
            z.carry, z.occ, z.since, z.state = {}, None, None, "no_sensor"
            return None, ZoneNow(zid, "no_sensor", None, delay_s=z.delay)
        blind = z.sure and not z.sure & set(valid) and not any(v.occ for v in valid.values())       # only sensors that never saw anybody here
        if (not valid or blind) and not z.carry:
            if not (z.state == "starting" and now - z.born < START_MS):
                z.state = "unavailable"
            z.occ = z.since = None
            return None, ZoneNow(zid, z.state, None, delay_s=z.delay)

        on = [s for s, v in valid.items() if v.occ]
        occ = bool(on or z.carry)
        seeing = [s for s in on if not valid[s].held]
        people = max(count_people([p for s in seeing for p in valid[s].people]), 1 if seeing else 0)
        event = None
        if occ != z.occ:
            if z.occ is not None:
                if occ:
                    event = MapZoneEvent(zid, "enter", now, now, people, "", tuple(on))
                else:
                    last = [s for s, v in before.items() if v.occ and s in valid]          # these cleared it just now
                    vias = [valid[s].via or "other" for s in last]
                    via = next((v for v in ("edge", "door", "other") if v in vias), "hold_expired")       # a hold or a carry ran out
                    waited = via == "hold_expired"                                         # somebody left just now: the delay starts now
                    event = MapZoneEvent(zid, "leave", now, now if waited else now + z.delay * 1000, 0, via, tuple(last or ended))
            z.occ, z.since = occ, now
        z.state = "free" if not occ else "occupied" if seeing else "held"
        left = None
        if z.state == "held":
            left = max([0] + [valid[s].left_s for s in on if valid[s].left_s is not None] + [(u - now + 999) // 1000 for u in z.carry.values()])
        who = seeing or on or [s for s in z.covering if s in z.carry] if occ else list(valid)
        return event, ZoneNow(zid, z.state, z.since, people, left, tuple(who), z.delay)


def clusters(people: Sequence) -> list:
    """PersonNow of several sources -> lists of those that are one person: the nearest pairs first, never two tracks of one source."""
    groups = [[p] for p in people]
    pairs = sorted((math.hypot(a.x_cm - b.x_cm, a.y_cm - b.y_cm), i, j) for i, a in enumerate(people) for j, b in enumerate(people)
                   if i < j and a.source != b.source)
    home = list(range(len(groups)))
    for d, i, j in pairs:
        if d > MERGE_M * 100.0:
            break
        a, b = home[i], home[j]
        if a == b or {p.source for p in groups[a]} & {p.source for p in groups[b]}:
            continue
        for k, h in enumerate(home):
            if h == b:
                home[k] = a
        groups[a] += groups[b]
        groups[b] = []
    return [g for g in groups if g]


def count_people(people: Sequence) -> int:
    """PersonNow of several sources -> how many persons (clusters of ``MERGE_M``)."""
    return len(clusters(people))
