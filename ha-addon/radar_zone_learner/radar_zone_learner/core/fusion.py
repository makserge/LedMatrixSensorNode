"""Votes of the sources -> one state per map zone (part A). Pure; design section 4.

A zone is occupied while any of its live sensors says so. A sensor that goes silent while it held a zone leaves a *carry*: the zone stays
on until that sensor's last sighting plus the leave delay, so a silent sensor neither clears a zone nor holds it for ever.

A sector on the map knows no walls. A sensor that has never seen anybody in a zone where others have (``sure``) cannot say on its own that
the zone is empty: when all of those are silent the zone is "unavailable", as if that sensor did not cover it.

``leave.stay_min`` (off when the key is missing): a radar loses people who sit still. Such a zone is on while somebody has a seat in it
(``seats.py``), and then until the leave delay after its person left is over. It goes on when somebody has been in it for ``ENTER_MS``, so
that a passer does not switch it on. Without a seat it ends like every other zone. ``leave.stay_night_min``: the limit of a seat during the
hours of the zone's night light; when they begin it counts from then on, so that nobody is dropped at that moment.
"""
from __future__ import annotations

import math
from typing import Mapping, Optional, Sequence

from .mapgeom import outside_by
from .maptypes import MapZoneEvent, ZoneNow
from .seats import Seats

COVER_MIN = 0.30                     # a source covers a zone when its sector holds at least this share of it
MERGE_M = 0.8                        # two radars see the same person within this distance; never two tracks of one radar
ENTER_MS = 2_000                     # ``leave.stay_min``: somebody is in the zone for this long before it goes on
BACK_MS = 10_000                     # nobody was seen in a zone for this long and nobody sits there: whoever is seen then has come back
START_MS = 30_000                    # a zone nobody has said anything about yet is "starting" for this long, then "unavailable"


class _Zone:
    __slots__ = ("key", "since", "state", "occ", "votes", "carry", "born", "delay", "covering", "sure",
                 "poly", "margin", "stay", "stay_night", "dusk", "come", "gone", "by", "dark")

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
        self.poly: list = []
        self.margin = 0
        self.stay = 0                        # ms of ``leave.stay_min``, 0: off
        self.stay_night = 0                  # ms of ``leave.stay_night_min``, 0: the same as by day
        self.dusk = None                     # wall ms since when that one counts
        self.come = None                     # wall ms since when somebody is seen inside
        self.gone = None                     # wall ms since when it is only held and nobody has a seat; not where people may sit unseen without seats
        self.by: tuple = ()                  # the sources of the last sighting or seat
        self.dark = None                     # wall ms since when no sensor says anything
        self.sure: set = set()               # source ids that have seen somebody in this zone, or were chosen for it by hand


class Fusion:
    def __init__(self, time_model=None) -> None:
        self.tm = time_model
        self.zones: dict = {}
        self.seats = Seats()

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
            n.poly, n.margin = z["poly_cm"], z["margin_cm"]
            n.stay = 60_000 * int(z.get("leave", {}).get("stay_min") or 0)
            n.stay_night = 60_000 * int(z.get("leave", {}).get("stay_night_min") or 0)
            if old is not n or not n.stay:
                self.seats.drop(z["id"])
            n.covering = tuple(covering.get(z["id"], ()))
            n.sure = (n.sure | set(seen.get(z["id"], ())) | (set(z["sources"]) if z.get("sources", "auto") != "auto" else set())) & set(n.covering)
        for zid in set(self.zones) - set(out):
            self.seats.drop(zid)
        self.zones = out

    def _where(self, x: float, y: float) -> Optional[str]:
        return next((zid for zid, z in self.zones.items() if z.stay and self._inside(x, y, zid)), None)

    def _inside(self, x: float, y: float, zid: str) -> bool:
        return not outside_by(x, y, self.zones[zid].poly, self.zones[zid].margin)

    def seen(self) -> dict:
        """zone id -> the sources that have proved to see it."""
        return {zid: sorted(z.sure) for zid, z in self.zones.items() if z.sure}

    def is_free(self, zid: str) -> bool:
        """Known to be empty, or only held for somebody who is gone, as of the last ``step``."""
        z = self.zones.get(zid)
        return z is not None and (z.occ is False or z.gone is not None)

    def forget(self, source: str) -> None:
        """It hangs somewhere else now."""
        for z in self.zones.values():
            z.sure.discard(source)

    def step(self, now_ms: int, votes: Mapping[str, Mapping[str, object]], trails: Sequence[tuple] = (),
             night: Sequence[str] = ()) -> tuple:
        """``votes``: source id -> zone id -> ZoneVote; ``trails``: those of all sources; ``night``: the zones whose night hours it is. Returns ([MapZoneEvent], {zone id: ZoneNow}). No
        event is ever made from time nobody observed: unavailable -> anything and anything -> unavailable are states without an event."""
        events, out = [], {}
        left = self.seats.step(now_ms, trails, self._where, self._inside)
        for zid, z in self.zones.items():
            z.dusk = (now_ms if z.dusk is None else z.dusk) if z.stay_night and zid in night else None
            ev, out[zid] = self._zone(zid, z, now_ms, votes, zid in left)
            if ev is not None:
                events.append(ev)
        return events, out

    @staticmethod
    def _ends(z: _Zone, seen: int) -> int:
        """Wall ms at which a seat somebody was last seen on is dropped."""
        return seen + z.stay if z.dusk is None else max(seen, z.dusk) + z.stay_night

    def _zone(self, zid: str, z: _Zone, now: int, votes, left_seat: bool) -> tuple:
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
            z.carry, z.occ, z.since, z.state, z.come = {}, None, None, "no_sensor", None
            return None, ZoneNow(zid, "no_sensor", None, delay_s=z.delay)
        blind = z.sure and not z.sure & set(valid) and not any(v.occ for v in valid.values())       # only sensors that never saw anybody here
        if (not valid or blind) and not z.carry:
            if not (z.state == "starting" and now - z.born < START_MS):
                z.state = "unavailable"
            z.occ = z.since = z.come = z.gone = None
            z.dark = now if z.dark is None else z.dark
            return None, ZoneNow(zid, z.state, None, delay_s=z.delay)

        on = [s for s, v in valid.items() if v.occ]
        seeing = [s for s in on if not valid[s].held]
        dark, z.dark = z.dark, None
        if dark is not None and now - dark > z.delay * 1000:       # nobody watched for too long: they may have walked out unseen
            self.seats.drop(zid)
        limit = False
        for q in [q for q in self.seats.of(zid) if now >= self._ends(z, q.seen)]:
            self.seats.seats.remove(q)
            limit = True
        seats = self.seats.of(zid)
        z.come = (now if z.come is None else z.come) if seeing else None
        occ = bool(on or z.carry)
        if z.stay:
            if seats or (z.occ and self.seats.waits(zid)):
                occ = True
            elif z.occ is False:
                occ = bool(seeing) and now - z.come >= ENTER_MS
            elif left_seat or limit:                         # a hold for the one who has left the seat would only say it again
                occ = bool(seeing)
            if seeing or seats:
                z.by = tuple(seeing) or tuple(dict.fromkeys(q.source for q in seats))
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
                    if z.stay and (left_seat or limit):
                        via, last = "moved" if left_seat else "limit", [s for s in z.by if s in z.covering]
                    waited = via in ("hold_expired", "limit")                                                  # somebody left just now: the delay starts now
                    event = MapZoneEvent(zid, "leave", now, now if waited else now + z.delay * 1000, 0, via, tuple(last or ended))
            z.occ, z.since = occ, now
        elif occ and z.gone is not None and seeing and now - z.come >= (ENTER_MS if z.stay else 0) and now - z.gone >= BACK_MS:
            event = MapZoneEvent(zid, "enter", now, now, people, "back", tuple(seeing))        # the actions look at the lamps again
        if not occ or seats or not (z.stay or z.key[2]) or (seeing and now - z.come >= (ENTER_MS if z.stay else 0)):
            z.gone = None
        elif z.gone is None and not seeing:
            z.gone = now
        z.state = "free" if not occ else "occupied" if seeing else "held"
        left = None
        if z.state == "held":
            left = max([0] + [valid[s].left_s for s in on if valid[s].left_s is not None] + [(u - now + 999) // 1000 for u in z.carry.values()])
        sat = max((q.seen for q in seats), default=None) if z.state == "held" else None
        if sat is not None:
            left = max(0, (self._ends(z, sat) - now + 999) // 1000)
        who = seeing or on or [s for s in z.covering if s in z.carry] or list(z.by) if occ else list(valid)
        return event, ZoneNow(zid, z.state, z.since, people, left, tuple(who), z.delay, "", sat)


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
