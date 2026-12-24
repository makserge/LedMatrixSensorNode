"""Suggested zones from where people stayed. Pure; runs on a page thread, only when the page asks. It changes nothing.

The evidence is the *stays* of ``behaviours`` (20 s or more within half a metre: walking through is none), which exist from the first day of the
app, long before there is a map. Every stay is laid on the map through the pose of its radar; the stays of all radars are put together, and what
two of them saw in the same five minutes counts once.

The rules are deliberately loose, because the owner looks at every suggestion and nothing happens by itself. In particular a second sensor of the
board that saw nobody does not rule a place out until it says so for most of the time: it loses people who are close to the board.
"""
from __future__ import annotations

import math
import re
from typing import Optional, Sequence

from .mapgeom import to_map
from .maptypes import NODE_PREFIX_RE

CELL = 20.0                          # cm
BLUR_CM = 25.0
JOIN = 0.6                           # two peaks are one place when it does not get emptier than this between them
EDGE = 0.12                          # of the peak: the rim of a place
MIN_DAYS = 3                         # watched, and with somebody at the place
MIN_S = 20 * 60                      # of staying at the place
LONG_S, LONG_SHARE = 60, 0.25        # so much of the time must be stays of a minute or more, else it only flickers
ALONE_MAX = 0.67                     # the board's second sensor saw nobody for this share of the time: a reflection
SURE_GHOST_MAX = 0.2                 # frozen echoes, or somebody seen while nobody was at home
OFF_FLOOR_CM = 40.0                  # as in ``source_ld2454``
PAD_CM, SIDE_MIN_CM, SIDE_MAX_CM = 30.0, 80.0, 300.0
MAX_OUT = 8
SAME_M = 0.6                         # a place somebody said no to
PART_SHARE = 0.6
PARTS = ((6, 12, "in the morning"), (12, 18, "in the afternoon"), (18, 23, "in the evening"), (23, 30, "at night"))
SLOT_S = 300                         # the times of the stays are rounded to this
WATCHED_S = 3600                     # a day counts as watched from here on


def about(secs: float) -> str:
    m = secs / 60.0
    if m < 90:
        n = int(5 * round(m / 5.0)) if m >= 10 else max(1, int(round(m)))
        return "%d minute%s" % (n, "" if n == 1 else "s")
    return "%d h" % int(round(m / 60.0)) if m >= 570 else ("%.1f" % (round(m / 30.0) / 2.0)).replace(".0", "") + " h"


def _days(n: int) -> str:
    return "%d day%s" % (n, "" if n == 1 else "s")


class Evidence:
    """What one radar has seen. ``stays``: [(t0 s, seconds, x m, y m)], ``ghosts``: [(t0 s, seconds, x m, y m, why)], ``watched``: the day
    numbers it was on for an hour or more, ``ignore``: [(x m, y m, r m)]. ``key`` stays the same when the map is made anew."""
    __slots__ = ("key", "name", "pose", "stays", "ghosts", "watched", "ignore")

    def __init__(self, key: str, name: str, pose: dict, stays: Sequence, ghosts: Sequence, watched, ignore: Sequence = ()) -> None:
        self.key, self.name, self.pose, self.stays, self.ghosts = key, name, pose, stays, ghosts
        self.watched, self.ignore = frozenset(watched), tuple(ignore)


def _places(weight: dict) -> dict:
    """cell -> place number. A place is a peak of the blurred time with its slopes; peaks with no real dip between them are one."""
    r = int(math.ceil(2 * BLUR_CM / CELL))
    kernel = [(i, j, math.exp(-0.5 * ((i * i + j * j) * (CELL / BLUR_CM) ** 2))) for i in range(-r, r + 1) for j in range(-r, r + 1)]
    dens: dict = {}
    for (i, j), w in weight.items():
        for di, dj, k in kernel:
            c = (i + di, j + dj)
            dens[c] = dens.get(c, 0.0) + w * k
    up: dict = {}                    # place -> the place it was joined to
    peak: dict = {}
    of: dict = {}

    def root(p):
        while up[p] != p:
            p = up[p]
        return p
    for c in sorted(dens, key=lambda c: (-dens[c], c)):
        near = {root(of[n]) for di in (-1, 0, 1) for dj in (-1, 0, 1) for n in ((c[0] + di, c[1] + dj),) if n in of}
        if not near:
            up[c], peak[c], of[c] = c, dens[c], c
            continue
        first, *rest = sorted(near, key=lambda p: (-peak[p], p))
        of[c] = first
        for p in rest:
            if dens[c] >= JOIN * peak[p]:
                up[p] = first
    return {c: root(p) for c, p in of.items() if dens[c] >= EDGE * peak[root(p)]}


def _quantile(vals: list, total: float, q: float) -> float:
    s = 0.0
    for v, w in vals:
        s += w
        if s >= q * total:
            return v
    return vals[-1][0]


def _span(vals: list, room: Optional[tuple], size: float) -> tuple:
    """(from, to) along one axis: where nine tenths of the time were spent, with room for a body."""
    vals.sort()
    total = sum(w for _, w in vals)
    lo, mid, hi = (_quantile(vals, total, q) for q in (0.05, 0.5, 0.95))
    lo, hi = lo - PAD_CM, hi + PAD_CM
    if hi - lo < SIDE_MIN_CM:
        lo, hi = (lo + hi - SIDE_MIN_CM) / 2, (lo + hi + SIDE_MIN_CM) / 2
    lo, hi = max(lo, mid - SIDE_MAX_CM / 2), min(hi, mid + SIDE_MAX_CM / 2)
    a, b = max(lo, 0.0), min(hi, size)
    if room is not None and min(b, room[1]) - max(a, room[0]) >= SIDE_MIN_CM / 2:      # not into the next room
        a, b = max(a, room[0]), min(b, room[1])
    return a, b


class _Place:
    def __init__(self) -> None:
        self.slots: dict = {}        # (slot, radar) -> seconds
        self.long = self.ghost = self.sure = self.raw = 0.0
        self.days: set = set()
        self.parts = [0.0] * 24
        self.xs: list = []
        self.ys: list = []
        self.at: dict = {}           # radar -> [weight, x, y] in its own metres

    def seconds(self) -> float:
        most: dict = {}
        for (slot, _), s in self.slots.items():
            most[slot] = max(most.get(slot, 0.0), s)
        return sum(most.values())


def _overlap(a: list, b: list) -> float:
    """The common part of two upright rectangles, as a share of the smaller one."""
    (ax0, ay0), (ax1, ay1), (bx0, by0), (bx1, by1) = a[0], a[2], b[0], b[2]
    both = max(0, min(ax1, bx1) - max(ax0, bx0)) * max(0, min(ay1, by1) - max(ay0, by0))
    return both / max(1, min((ax1 - ax0) * (ay1 - ay0), (bx1 - bx0) * (by1 - by0)))


def _when(p: _Place) -> str:
    total = sum(p.parts)
    for a, b, words in PARTS:
        if sum(p.parts[h % 24] for h in range(a, b)) >= PART_SHARE * total:
            return words
    return ""


def suggest(evidence: Sequence[Evidence], floor, size_cm: tuple, rooms_cm: Sequence, dismissed: Sequence, local) -> dict:
    """``rooms_cm``: [[x0, y0, x1, y1]], ``dismissed``: [{"at": {radar key: [x m, y m]}}], ``local``: epoch ms -> ``LocalTime``.

    {"places": [{"id", "poly_cm", "why", "minutes", "days", "at"}], "watched_days", "stayed_s", "need_days", "left_out": [text], "text"}."""
    watched = set().union(*(e.watched for e in evidence)) if evidence else set()
    clock: dict = {}

    def when(t: int) -> tuple:
        k = t // 900                 # nowhere does the hour change within a quarter of an hour
        if k not in clock:
            lt = local(k * 900_000)
            clock[k] = (lt.date_ord, lt.sec_of_day // 3600)
        return clock[k]

    weight: dict = {}
    rows, ghosts, outside = [], [], 0.0
    for n, e in enumerate(evidence):
        memo: dict = {}              # stays come again and again to the same spots

        def lay(x: float, y: float):
            k = (round(x * 20), round(y * 20))
            if k not in memo:
                mx, my = to_map(e.pose, x, y)
                ok = not any(math.hypot(x - ax, y - ay) <= r for ax, ay, r in e.ignore) and (
                    floor.distance_cm(mx, my) <= OFF_FLOOR_CM if floor is not None else 0 <= mx <= size_cm[0] and 0 <= my <= size_cm[1])
                memo[k] = (mx, my) if ok else None
            return memo[k]
        for t, secs, x, y in e.stays:
            m = lay(x, y)
            if m is None:
                outside += secs
                continue
            c = (math.floor(m[0] / CELL), math.floor(m[1] / CELL))
            weight[c] = weight.get(c, 0.0) + secs
            rows.append((n, t, secs, x, y, m, c))
        for _, secs, x, y, why in e.ghosts:
            m = lay(x, y)
            if m is not None:
                ghosts.append((secs, why, (math.floor(m[0] / CELL), math.floor(m[1] / CELL))))
    of = _places(weight)
    got: dict = {}
    for n, t, secs, x, y, m, c in rows:
        if c not in of:
            continue
        p = got.setdefault(of[c], _Place())
        day, _ = when(t)
        p.days.add(day)
        rest, u = secs, t
        while rest > 0 and u < t + 86400:
            part = min(rest, SLOT_S)
            k = (u // SLOT_S, n)
            p.slots[k] = p.slots.get(k, 0.0) + part
            p.parts[when(u)[1]] += part
            rest, u = rest - part, u + SLOT_S
        p.raw += secs
        p.long += secs if secs >= LONG_S else 0.0
        p.xs.append((m[0], secs))
        p.ys.append((m[1], secs))
        a = p.at.setdefault(evidence[n].key, [0.0, 0.0, 0.0])
        a[0], a[1], a[2] = a[0] + secs, a[1] + secs * x, a[2] + secs * y
    alone_at: dict = {}
    for secs, why, c in ghosts:
        if c in of and of[c] in got:
            p = got[of[c]]
            p.ghost += secs
            p.sure += secs if why != "ld_off" else 0.0
        else:
            alone_at[c] = alone_at.get(c, 0.0) + secs
    where = _places(alone_at)
    unseen: dict = {}                # places that only the radar knows
    for c, secs in alone_at.items():
        unseen[where.get(c)] = unseen.get(where.get(c), 0.0) + secs
    watched |= {d for p in got.values() for d in p.days}
    out, flicker, seldom, no = [], 0, 0, 0
    doubt = sum(1 for k, secs in unseen.items() if k is not None and secs >= MIN_S)
    for key, p in got.items():
        secs = p.seconds()
        if secs < MIN_S or len(p.days) < MIN_DAYS:
            seldom += secs >= MIN_S / 4
            continue
        alone = p.ghost / (p.ghost + p.raw)
        if alone > ALONE_MAX or p.sure > SURE_GHOST_MAX * (p.ghost + p.raw):
            doubt += 1
            continue
        if p.long < LONG_SHARE * p.raw:
            flicker += 1
            continue
        at = {k: [round(a[1] / a[0], 2), round(a[2] / a[0], 2)] for k, a in p.at.items()}
        if any(said_no(at, d) for d in dismissed):
            no += 1
            continue
        cx, cy = sum(v * w for v, w in p.xs) / p.raw, sum(v * w for v, w in p.ys) / p.raw
        room = next((r for r in rooms_cm if r[0] <= cx <= r[2] and r[1] <= cy <= r[3]), None)
        x0, x1 = _span(p.xs, (room[0], room[2]) if room else None, size_cm[0])
        y0, y1 = _span(p.ys, (room[1], room[3]) if room else None, size_cm[1])
        poly = [[int(round(x)), int(round(y))] for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
        part = _when(p)
        why = "Somebody was seen staying here for about %s in all, on %d of %s%s." % (
            about(secs), len(p.days), _days(len(watched)) + " watched", ", mostly " + part if part else "")
        nobody = (p.ghost - p.sure) / (p.ghost + p.raw)      # said of the second sensor only what it said
        if nobody > 0.25:
            why += " The board's second sensor saw nobody for about %d %% of the time, so part of it may be a reflection." % (10 * round(10 * nobody))
        out.append({"id": "%d_%d" % (round(cx / 10), round(cy / 10)), "poly_cm": poly, "why": why, "minutes": int(round(secs / 60)),
                    "days": len(p.days), "at": at})
    out.sort(key=lambda s: (-s["minutes"], s["id"]))
    keep: list = []
    for s in out:                    # two radars that disagree by some decimetres: one place
        if not any(_overlap(s["poly_cm"], k["poly_cm"]) > 0.5 for k in keep):
            keep.append(s)
    out = keep
    stayed = sum(p.seconds() for p in got.values())
    left = []
    if doubt:
        left.append("%s left out: the radar saw something there that is probably a reflection, not a person." % ("1 place was" if doubt == 1 else "%d places were" % doubt))
    if flicker:
        left.append("%s left out: something was seen there for seconds only." % ("1 place was" if flicker == 1 else "%d places were" % flicker))
    if seldom:
        left.append("%s left out: less than %d minutes or fewer than %d days so far." % (
            "1 place was" if seldom == 1 else "%d places were" % seldom, MIN_S // 60, MIN_DAYS))
    if outside >= MIN_S:
        left.append("About %s of staying lies outside the floor of the map or in ignored spots." % about(outside))
    return {"places": out[:MAX_OUT], "watched_days": len(watched), "stayed_s": int(stayed), "need_days": MIN_DAYS, "left_out": left,
            "text": _text(out, evidence, watched, stayed, no)}


def _text(out: list, evidence, watched: set, stayed: float, no: int) -> str:
    """Why there is nothing to suggest; '' when there is."""
    if out:
        return ""
    if not evidence:
        return "Place a sensor on the map first."
    so_far = "%s watched, %s" % (_days(len(watched)), "somebody seen staying for about %s in all" % about(stayed) if stayed else "nobody seen staying")
    if len(watched) < MIN_DAYS:
        return "Not enough data yet: %s. Suggestions need at least %d days. Until then draw zones by hand." % (so_far, MIN_DAYS)
    if no:
        return "Nothing new to suggest (%s)." % so_far
    return "No place stands out yet: %s. A place is suggested after %d minutes of staying on %d different days." % (so_far, MIN_S // 60, MIN_DAYS)


def said_no(at: dict, dismissed: dict) -> bool:
    """Is this the place somebody said no to? Compared where the radar sees it, so that a corrected direction does not bring it back."""
    return any(k in at and math.dist(at[k], xy) <= SAME_M for k, xy in dismissed["at"].items())


NO_ID_RE = re.compile(r"^n[0-9]{1,9}\Z")
KEYS_MAX = 16


def clean_at(at: object) -> Optional[dict]:
    """{radar key: [x m, y m]} as ``places[].at`` has it, or None when it is anything else."""
    if not isinstance(at, dict) or not 1 <= len(at) <= KEYS_MAX:
        return None
    out = {}
    for k, v in at.items():
        if not NODE_PREFIX_RE.match(k) or not isinstance(v, list) or len(v) != 2 or not all(
                isinstance(n, (int, float)) and not isinstance(n, bool) and abs(n) <= 100 for n in v):
            return None
        out[k] = [round(float(n), 2) for n in v]
    return out


def clean_no(data: dict) -> tuple:
    """The stored refusals; what cannot be read is left out."""
    rows = data.get("no")
    out = []
    for d in rows if isinstance(rows, list) else ():
        at = clean_at(d.get("at")) if isinstance(d, dict) else None
        if at is not None and isinstance(d.get("id"), str) and NO_ID_RE.match(d["id"]) and type(d.get("ms")) is int:
            out.append({"id": d["id"], "ms": d["ms"], "at": at})
    return tuple(out)


def watched_days(coverage: dict, first: Optional[int]) -> list:
    """The days a radar watched, from day ``first`` on. ``coverage``: ``Observation.coverage``."""
    return [d for d, row in coverage.items() if sum(row) >= WATCHED_S and (first is None or d >= first)]


__all__ = ["Evidence", "suggest", "said_no", "watched_days", "clean_at", "clean_no"]
