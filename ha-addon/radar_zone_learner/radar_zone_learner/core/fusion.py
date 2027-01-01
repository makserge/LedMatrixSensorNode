"""Votes of the sources -> one state per map zone (part A). Pure; design section 4.

A zone is occupied while any of its live sensors says so. A sensor that goes silent while it held a zone leaves a *carry*: the zone stays
on until that sensor's last sighting plus the leave delay, so a silent sensor neither clears a zone nor holds it for ever.

A sector on the map knows no walls. A sensor that has never seen anybody in a zone where others have (``sure``) cannot say on its own that
the zone is empty: when all of those are silent the zone is "unavailable", as if that sensor did not cover it.

``leave.stay_min`` (0.15.0, off when the key is missing): a radar loses people who sit still, but sees them walk. Such a zone stays on after
the last sighting until somebody *walks away from it* (then the leave delay runs, and a new sighting inside stops it) or ``stay_min`` minutes
are over. Away from it: outside now, and the walk began inside or within ``STAY_NEAR_CM``; somebody who only passes by comes from farther
away and changes nothing. Somebody who was seen walking out leaves it as in every other zone.

Who walks away matters (0.15.5). A track that comes in from outside while the zone is on already is a *guest*: somebody else may sit there
unseen, so the guest's leaving ends nothing. So is the second one of two whom one radar sees in the zone at the same time. A guest who walked and is lost inside has *joined* those who sit there; then the next one who leaves is
taken for one of two, and the zone stays on for the other. At worst, when somebody left unseen before, it stays on until ``stay_min``.
"""
from __future__ import annotations

import math
from typing import Mapping, Optional, Sequence

from .mapgeom import outside_by
from .maptypes import STAY_NEAR_CM, MapZoneEvent, ZoneNow

COVER_MIN = 0.30                     # a source covers a zone when its sector holds at least this share of it
MERGE_M = 0.8                        # two radars see the same person within this distance; never two tracks of one radar
JOINED_MAX = 2                       # an LD2454 sees three persons
LEFT_MS = 10_000                     # a vote that says "walked out" is about a track that went out at most this long ago
START_MS = 30_000                    # a zone nobody has said anything about yet is "starting" for this long, then "unavailable"


class _Zone:
    __slots__ = ("key", "since", "state", "occ", "votes", "carry", "born", "delay", "covering", "sure",
                 "poly", "margin", "stay", "seen", "out", "by", "dark", "tracks", "joined", "left")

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
        self.seen = None                     # wall ms of the last sighting while the rule may keep the zone, else None
        self.out = None                      # wall ms at which the delay after a walk away from it is over
        self.by: tuple = ()                  # the sources of that sighting
        self.dark = None                     # wall ms since when no sensor says anything
        self.tracks: dict = {}               # track -> [is it a guest, is it inside, has it walked] of those that have been inside
        self.joined: set = set()             # guests lost inside: they sit there too
        self.left: dict = {}                 # is it a guest -> wall ms at which such a track was last seen going out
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
            n.poly, n.margin = z["poly_cm"], z["margin_cm"]
            n.stay = 60_000 * int(z.get("leave", {}).get("stay_min") or 0)
            if not n.stay:
                n.seen = n.out = None
            n.covering = tuple(covering.get(z["id"], ()))
            n.sure = (n.sure | set(seen.get(z["id"], ())) | (set(z["sources"]) if z.get("sources", "auto") != "auto" else set())) & set(n.covering)
        self.zones = out

    def seen(self) -> dict:
        """zone id -> the sources that have proved to see it."""
        return {zid: sorted(z.sure) for zid, z in self.zones.items() if z.sure}

    def is_free(self, zid: str) -> bool:
        """Known to be empty, as of the last ``step``."""
        z = self.zones.get(zid)
        return z is not None and z.occ is False

    def forget(self, source: str) -> None:
        """It hangs somewhere else now."""
        for z in self.zones.values():
            z.sure.discard(source)

    def step(self, now_ms: int, votes: Mapping[str, Mapping[str, object]], movers: Sequence[tuple] = (),
             trails: Sequence[tuple] = ()) -> tuple:
        """``votes``: source id -> zone id -> ZoneVote; ``movers``, ``trails``: those of all sources. Returns ([MapZoneEvent], {zone id: ZoneNow}). No event is ever made from
        time nobody observed: unavailable -> anything and anything -> unavailable are states without an event."""
        events, out = [], {}
        for zid, z in self.zones.items():
            ev, out[zid] = self._zone(zid, z, now_ms, votes, movers, trails)
            if ev is not None:
                events.append(ev)
        return events, out

    @staticmethod
    def _zone(zid: str, z: _Zone, now: int, votes, movers, trails) -> tuple:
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
            z.carry, z.occ, z.since, z.state, z.seen, z.out = {}, None, None, "no_sensor", None, None
            return None, ZoneNow(zid, "no_sensor", None, delay_s=z.delay)
        blind = z.sure and not z.sure & set(valid) and not any(v.occ for v in valid.values())       # only sensors that never saw anybody here
        if (not valid or blind) and not z.carry:
            if not (z.state == "starting" and now - z.born < START_MS):
                z.state = "unavailable"
            z.occ = z.since = None
            z.dark = now if z.dark is None else z.dark
            return None, ZoneNow(zid, z.state, None, delay_s=z.delay)

        on = [s for s, v in valid.items() if v.occ]
        seeing = [s for s in on if not valid[s].held]
        dark, z.dark = z.dark, None
        if dark is not None and now - dark > z.delay * 1000:       # nobody watched for too long: they may have walked out unseen
            z.seen = z.out = None
            _forget_tracks(z)
        if z.stay:
            _guests(z, now, trails)
        kept = _stay(z, now, before, valid, on, seeing, movers) if z.stay else None
        occ = bool(on or z.carry) if kept is None else kept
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
                    if z.stay and z.seen is not None and kept is False:
                        via = "moved" if z.out is not None and z.out <= now else "limit"
                        last = [s for s in z.by if s in z.covering]
                    waited = via in ("hold_expired", "moved", "limit")                                         # somebody left just now: the delay starts now
                    event = MapZoneEvent(zid, "leave", now, now if waited else now + z.delay * 1000, 0, via, tuple(last or ended))
            z.occ, z.since = occ, now
        if not occ:
            z.seen = z.out = None
            _forget_tracks(z)
        z.state = "free" if not occ else "occupied" if seeing else "held"
        left = None
        if z.state == "held":
            left = max([0] + [valid[s].left_s for s in on if valid[s].left_s is not None] + [(u - now + 999) // 1000 for u in z.carry.values()])
        if z.state == "held" and kept:
            left = max(0, (min(z.seen + z.stay, z.seen + z.stay if z.out is None else z.out) - now + 999) // 1000)
        who = seeing or on or [s for s in z.covering if s in z.carry] or list(z.by) if occ else list(valid)
        return event, ZoneNow(zid, z.state, z.since, people, left, tuple(who), z.delay, "", z.seen if z.state == "held" and kept else None,
                              bool(kept and z.state == "held" and z.out is not None))


def _forget_tracks(z: _Zone) -> None:
    z.tracks, z.joined, z.left = {}, set(), {}


def _guests(z: _Zone, now: int, trails) -> None:
    """Keeps account of who came into a zone that was on already, and of who went out."""
    there = {t[0] for t in trails}
    for who, x, y, x0, y0, walked, others in trails:
        inside = not outside_by(x, y, z.poly, z.margin)
        t = z.tracks.get(who)
        if t is None:
            if inside:
                known = who in z.joined                          # lost for a while, and here again
                z.joined.discard(who)
                second = any(math.dist(o, (x0, y0)) > MERGE_M * 100.0 and not outside_by(*o, z.poly, z.margin) for o in others)
                z.tracks[who] = [known or second or bool(z.occ and z.out is None and outside_by(x0, y0, z.poly, z.margin)), True, walked]
            continue
        if t[1] and not inside:
            stays = next((o for w, o in z.tracks.items() if o[0] and o[1] and o[2] and w in there), None)
            if not t[0] and (stays or z.joined):                 # one of two who are there: the other one is the one who stays now
                if stays:
                    stays[0] = False
                else:
                    z.joined.pop()
                t[0] = True
            z.left[t[0]] = now
        t[1:] = inside, walked
    for who in [w for w in z.tracks if w not in there]:
        guest, inside, walked = z.tracks.pop(who)
        if guest and inside and walked and len(z.joined) < JOINED_MAX:
            z.joined.add(who)


def _stay(z: _Zone, now: int, before: dict, valid: dict, on: list, seeing: list, movers) -> Optional[bool]:
    """``leave.stay_min``: is the zone on? None: the rule has nothing to say (nobody was seen inside, or they were seen walking out)."""
    if seeing:
        z.seen, z.out = max([valid[s].last_seen_ms for s in seeing if valid[s].last_seen_ms is not None] or [now]), None
        z.by = tuple(seeing)
        return True
    if z.seen is None:
        return None
    gone = any(v.occ and s in valid and not valid[s].occ and valid[s].via in ("edge", "door") for s, v in before.items())
    guest, other = (z.left.get(k, now - LEFT_MS) > now - LEFT_MS for k in (True, False))
    if gone and guest and not other:
        gone = False                                         # it was the guest
    if gone and not on and not z.carry:
        z.seen = z.out = None
        return None
    if z.out is None and (gone or any(seen > z.seen and outside_by(x, y, z.poly, z.margin) and not outside_by(x0, y0, z.poly, STAY_NEAR_CM)
                                      for x, y, seen, x0, y0, *who in movers if not (who and z.tracks.get(who[0], (False,))[0]))):
        z.out = now + z.delay * 1000
    return bool(on or z.carry) or (now < z.seen + z.stay and (z.out is None or now < z.out))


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
