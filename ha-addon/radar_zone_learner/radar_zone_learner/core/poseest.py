"""Direction and mirroring from where people walked (part A). Pure; design section 3.

People walk on floor. For every direction and both mirror settings the walking a radar has seen is laid on the map; the right one
puts it on the floor. The weight of a cell is the logarithm of its seconds, so that one busy corridor does not decide alone.
"""
from __future__ import annotations

import math
from typing import Optional, Sequence

from .maptypes import Adjustment, PoseEstimate

STEP_DEG = 2
MIN_WALK_S = 30 * 60
MIN_CELLS = 40
MIN_SHARE = 0.85                     # the design says 75 %; that lets the direction of a wrong position pass too easily in an open room
MIN_LEAD = 0.05
OTHER_DEG = 20
APPLY_DEG = 3
JUMP_DEG = 20                        # a later change larger than this needs two nights in a row
PLATEAU = 0.01                       # directions this close to the best one are the same answer: the middle of them is taken
NEAR_CM = 15.0                       # half a grid cell and the noise of the radar: this close to the floor counts as on it
TAP_OFF_CM = (80.0, 100.0)           # a finger on the map is this wrong at times: left and right must still be told apart then
TAP_LEAD, TAP_STEP, TAP_CELLS = 0.04, 3, 200
ONE_SIDE, ONE_SIDE_LEAD = 0.85, 0.08  # so much of the walking on one side of the sensor's axis: that fits both ways from many a wrong spot
MAX_CELLS = 400                      # the busiest cells; more change nothing and cost time on a small computer
MIN_CELL_S = 2.0
HEADINGS = tuple(range(0, 360, STEP_DEG))
MAX_LOG = 20


def turn(a: float, b: float) -> float:
    """The angle between two directions, 0..180."""
    return abs((a - b + 180.0) % 360.0 - 180.0)


def first_heading(x_cm: float, y_cm: float, floor) -> int:
    """Before any data: from the tapped point towards the largest open floor."""
    if floor is None:
        return 0
    reach = []
    for a in range(0, 360, 10):
        s, c = math.sin(math.radians(a)), math.cos(math.radians(a))
        open_cm, off, r = 0.0, 0.0, 10.0
        while r <= 600.0 and off <= (60.0 if not open_cm else 20.0):       # the sensor hangs on a wall: the floor may begin a little later
            if floor.at(x_cm + r * s, y_cm - r * c):
                open_cm, off = r, 0.0
            else:
                off += 10.0
            r += 10.0
        reach.append((open_cm / 100.0) ** 2)
    n = len(reach)
    if not any(reach):
        return 0
    sums = [sum(reach[(k + d) % n] for d in range(-5, 6)) for k in range(n)]
    top = max(sums)
    sx = sum(math.sin(math.radians(10 * k)) * (v / top) ** 8 for k, v in enumerate(sums))
    sy = sum(math.cos(math.radians(10 * k)) * (v / top) ** 8 for k, v in enumerate(sums))
    if math.hypot(sx, sy) < 1e-6:
        return 10 * sums.index(top)
    return int(round(math.degrees(math.atan2(sx, sy)))) % 360


def _near_mask(floor) -> tuple:
    """(cells within ``NEAR_CM`` of the floor as a set, cell size, width): the look-ups are made 100 000 times."""
    k = int(math.ceil(NEAR_CM / floor.cell))
    near = [(di, dj) for dj in range(-k, k + 1) for di in range(-k, k + 1) if math.hypot(di, dj) * floor.cell <= NEAR_CM]
    out = set()
    w = floor.w + 2 * k
    for j in range(floor.h):
        for i in range(floor.w):
            if floor.at((i + 0.5) * floor.cell, (j + 0.5) * floor.cell):
                out.update((j + dj + k) * w + i + di + k for di, dj in near)
    return out, floor.cell, w, floor.h + 2 * k, k


def _shares(cells: list, near: tuple, x_cm: float, y_cm: float, mirrors: tuple, headings: Sequence = HEADINGS) -> dict:
    """mirror -> the share for every direction of ``headings``. ``near``: ``_near_mask(floor)``."""
    mask, size, w, h, k = near
    total = sum(c[2] for c in cells)
    out = {}
    for m in mirrors:
        pts = [((-x if m else x), y, v) for x, y, v in cells]
        res = []
        for a in headings:
            s, c = math.sin(math.radians(a)) / size, math.cos(math.radians(a)) / size
            ox, oy = x_cm / size + k, y_cm / size + k
            hit = 0.0
            for x, y, v in pts:
                i, j = math.floor(ox - x * c + y * s), math.floor(oy - x * s - y * c)
                if 0 <= i < w and 0 <= j < h and j * w + i in mask:
                    hit += v
            res.append(hit / total)
        out[m] = res
    return out


def _top(shares: list) -> tuple:
    """(share, direction) of the best direction: the middle of its plateau."""
    n = len(shares)
    k = max(range(n), key=lambda i: shares[i])
    lim = shares[k] - PLATEAU
    lo = hi = 0
    while hi < n // 2 and shares[(k + hi + 1) % n] >= lim:
        hi += 1
    while lo < n // 2 and shares[(k - lo - 1) % n] >= lim:
        lo += 1
    return shares[k], int(round(HEADINGS[k] + (hi - lo) / 2.0 * STEP_DEG)) % 360


def _side_is_sure(cells: list, near: tuple, x_cm: float, y_cm: float, mirror: bool) -> bool:
    """Does ``mirror`` fit clearly better than its opposite, also when the sensor hangs a little beside the tapped spot? From a wrong
    spot the wrong side can fit best."""
    best = {False: 0.0, True: 0.0}
    for r, a in ((0.0, 0.0), *((d, math.radians(45 * k)) for d in TAP_OFF_CM for k in range(8))):
        for m, v in _shares(cells[:TAP_CELLS], near, x_cm + r * math.cos(a), y_cm + r * math.sin(a), (False, True), HEADINGS[::TAP_STEP]).items():
            best[m] = max(best[m], max(v))
    right = sum(v for x, _, v in cells if x > 0) / sum(v for _, _, v in cells)
    return best[mirror] - best[not mirror] >= (ONE_SIDE_LEAD if max(right, 1.0 - right) >= ONE_SIDE else TAP_LEAD)


def _hours(s: float) -> str:
    m = int(round(s / 60.0))
    return "%d minute%s" % (m, "" if m == 1 else "s") if m < 120 else "%d h" % int(round(m / 60.0))


def estimate(walk: Sequence, floor, x_cm: float, y_cm: float, now_ms: int, mirror: Optional[bool] = None) -> PoseEstimate:
    """``walk``: [[x_cm, y_cm, seconds], ...] in radar centimetres (``Source.heat("walk")``). ``mirror``: known (set by hand), else
    both are tried."""
    walk_s = int(sum(c[2] for c in walk))
    cells = sorted((c for c in walk if c[2] >= MIN_CELL_S), key=lambda c: -c[2])

    def out(status: str, text: str, **kw) -> PoseEstimate:
        return PoseEstimate(status, walk_s=walk_s, need_s=MIN_WALK_S, at_ms=now_ms, text=text, **kw)

    if floor is None or not floor.count():
        return out("no_floor", "The picture has no floor area, so the direction cannot be checked. Set it by hand.")
    if walk_s < MIN_WALK_S or len(cells) < MIN_CELLS:
        what = ("Only %s of walking seen; %d are needed." % (_hours(walk_s), MIN_WALK_S // 60) if walk_s < MIN_WALK_S else
                "Walking was seen in %d places only; %d are needed." % (len(cells), MIN_CELLS))
        return out("too_little", what + " It will be checked by itself, nothing to do.")
    use = [(x, y, math.log1p(s)) for x, y, s in cells[:MAX_CELLS]]
    near = _near_mask(floor)
    shares = _shares(use, near, x_cm, y_cm, (mirror,) if mirror is not None else (False, True))
    tops = {m: _top(v) for m, v in shares.items()}
    m = max(sorted(tops), key=lambda q: tops[q][0])
    share, deg = tops[m]
    nxt, other = max((v, a) for q in shares.values() for a, v in zip(HEADINGS, q) if turn(a, deg) > OTHER_DEG)
    kw = {"share": share, "next_share": nxt}
    pct = int(round(100 * share))
    if share < MIN_SHARE:
        return out("no_fit", "In no direction does the walking fit the map: at best %d %% of it falls on the floor. Check the sensor's "
                             "position and the sizes of the rooms." % pct, **kw)
    if share - nxt < MIN_LEAD:
        return out("two_fit", "Two directions fit equally well, %d\u00b0 and %d\u00b0 (%d and %d %% on the floor). Choose the right one by "
                              "hand, or wait for more walking." % (deg, other, pct, int(round(100 * nxt))), other_deg=other, heading_deg=deg,
                   **kw)
    swapped = [v for q, s in shares.items() if q != m for a, v in zip(HEADINGS, s) if turn(a, deg) <= OTHER_DEG]
    if swapped and share - max(swapped) < MIN_LEAD:
        return out("mirror_unclear", "The direction is %d\u00b0, but left and right look the same so far: the walking is symmetric about "
                                     "the sensor's axis. If people appear on the wrong side, swap left and right by hand." % deg,
                   heading_deg=deg, **kw)
    if mirror is None and not _side_is_sure(use, near, x_cm, y_cm, m):
        return out("mirror_unclear", "The direction is %d\u00b0. Left and right cannot be told apart for sure: if the sensor hangs a little "
                                     "beside the spot on the map, the other side fits as well. If people appear on the wrong side, swap left "
                                     "and right by hand." % deg, heading_deg=deg, **kw)
    return out("found", "%d %% of %s of walking falls on the floor of the map; the next best direction gives %d %%."
               % (pct, _hours(walk_s), int(round(100 * nxt))), heading_deg=deg, mirror=m, **kw)


class PoseTracker:
    """Per source: the estimate, the pose in force, the two-nights rule, undone estimates. Persisted in ``sources.json``."""

    def __init__(self, data: Optional[dict] = None) -> None:
        self.s: dict = {}                    # source id -> {"applied", "pending", "undone", "spot", "est"}
        self.log: list = []                  # the adjustments, the oldest first: dicts
        self.n = 0
        if isinstance(data, dict):
            self._load(data)

    # ------------------------------------------------------------ persistence
    def export(self) -> dict:
        return {"n": self.n, "sources": self.s, "log": self.log}

    def _load(self, data: dict) -> None:
        try:
            for sid, e in data["sources"].items():
                PoseEstimate(**e["est"]) if e["est"] is not None else None
                self.s[sid] = {"applied": self._pose(e["applied"]), "pending": self._pose(e["pending"]),
                               "undone": [self._pose(u) for u in e["undone"]], "spot": e["spot"], "est": e["est"]}
            self.log = [{**a, "id": str(a["id"]), "ms": int(a["ms"]), "text": str(a["text"]), "why": str(a["why"]),
                         "source": str(a["source"]), "before": self._pose(a["before"]), "after": self._pose(a["after"]),
                         "undone": bool(a["undone"])} for a in data["log"]][-MAX_LOG:]
            self.n = int(data["n"])
        except (KeyError, TypeError, ValueError, AttributeError):
            self.s, self.log, self.n = {}, [], 0

    @staticmethod
    def _pose(p: Optional[dict]) -> Optional[dict]:
        return None if p is None else {"heading_deg": None if p["heading_deg"] is None else int(p["heading_deg"]) % 360,
                                       "mirror": None if p["mirror"] is None else bool(p["mirror"])}

    # ------------------------------------------------------------ reading
    def _of(self, sid: str) -> dict:
        return self.s.setdefault(sid, {"applied": None, "pending": None, "undone": [], "spot": None, "est": None})

    def estimate_of(self, sid: str) -> Optional[PoseEstimate]:
        est = self.s.get(sid, {}).get("est")
        return PoseEstimate(**est) if est is not None else None

    def keep(self, sids) -> None:
        """Sources that are gone lose what was learned about them."""
        self.s = {k: v for k, v in self.s.items() if k in sids}
        self.log = [a for a in self.log if a["source"] in sids]

    def in_force(self, sid: str, pose: dict) -> dict:
        """The drawn pose with ``heading_deg`` / ``mirror`` replaced where their mode is "auto" and an estimate is applied."""
        out = dict(pose)
        a = (self.s.get(sid) or {}).get("applied")
        if a is not None:
            if pose["heading_mode"] == "auto" and a["heading_deg"] is not None:
                out["heading_deg"] = a["heading_deg"]
            if pose["mirror_mode"] == "auto" and a["mirror"] is not None \
                    and (a["heading_deg"] is None or turn(a["heading_deg"], out["heading_deg"]) <= OTHER_DEG):
                out["mirror"] = a["mirror"]                 # left and right were judged for that direction only
        return out

    def adjustments(self) -> tuple:
        return tuple(Adjustment(a["id"], a["ms"], a["text"], a["why"], None, a["source"], a["undone"], not a["undone"]) for a in self.log)

    # ------------------------------------------------------------ changes
    def update(self, sid: str, est: PoseEstimate, pose: dict, now_ms: int, nightly: bool, name: str = "", spot=None) -> Optional[Adjustment]:
        """The ``Adjustment`` (id "pose:...") when the pose in force changed. ``spot``: position and floor the estimate was made
        with; when they changed, it is a new question and not a sensor that was turned."""
        e = self._of(sid)
        e["est"] = est.json() | {"share": est.share, "next_share": est.next_share}
        same_spot = e["spot"] == spot
        e["spot"] = spot
        if not same_spot and e["applied"] is not None:       # left and right were judged from the old spot
            e["applied"] = {**e["applied"], "mirror": None} if e["applied"]["heading_deg"] is not None else None
        if est.status not in ("found", "mirror_unclear"):
            e["pending"] = None
            return None
        want = {"heading_deg": est.heading_deg if pose["heading_mode"] == "auto" else None,
                "mirror": est.mirror if pose["mirror_mode"] == "auto" else None}
        cur = self.in_force(sid, pose)
        heading = want["heading_deg"] if want["heading_deg"] is not None else cur["heading_deg"]
        if want["mirror"] is not None and turn(est.heading_deg, heading) > OTHER_DEG:
            want["mirror"] = None                           # the direction set by hand is another one: this says nothing about left and right
        mirror = want["mirror"] if want["mirror"] is not None else cur["mirror"]
        by = turn(heading, cur["heading_deg"])
        if (by <= APPLY_DEG and mirror == cur["mirror"]) or any(
                turn(u["heading_deg"], heading) <= OTHER_DEG and u["mirror"] == mirror for u in e["undone"]):
            e["pending"] = None
            if e["applied"] is None and any(v is not None for v in want.values()) and by <= APPLY_DEG and mirror == cur["mirror"]:
                # confirmed as drawn: a later change is a turned sensor
                e["applied"] = {"heading_deg": cur["heading_deg"] if want["heading_deg"] is not None else None,
                                "mirror": cur["mirror"] if want["mirror"] is not None else None}
            return None
        jump = e["applied"] is not None and same_spot and (by > JUMP_DEG or mirror != cur["mirror"])
        if jump:
            p = e["pending"]
            if not nightly:
                return None
            if p is None or turn(p["heading_deg"], heading) > OTHER_DEG / 2 or p["mirror"] != mirror:
                e["pending"] = {"heading_deg": heading, "mirror": mirror}
                return None
        before = e["applied"]
        e["applied"] = {"heading_deg": heading if want["heading_deg"] is not None else (before or {}).get("heading_deg"), "mirror": want["mirror"]
                        if want["mirror"] is not None else (before or {}).get("mirror")}
        e["pending"] = None
        self.n += 1
        what = []
        if by > APPLY_DEG:
            what.append("direction %d\u00b0 to %d\u00b0" % (cur["heading_deg"], heading))
        if mirror != cur["mirror"]:
            what.append("left and right swapped")
        text = "%s: %s" % (name or "Sensor", ", ".join(what))
        why = est.text
        if jump:
            why = "The sensor seems to have been turned: two nights in a row say the same. " + why
        self.log.append({"id": "pose:%s:%d" % (sid, self.n), "ms": now_ms, "text": text, "why": why, "source": sid, "before": before,
                         "after": {"heading_deg": heading, "mirror": mirror}, "undone": False, "turned": jump})
        del self.log[:-MAX_LOG]
        return self.adjustments()[-1]

    def turned(self, adjustment_id: str) -> bool:
        """The adjustment means that the sensor itself was moved (not that the map was wrong before)."""
        return any(a["id"] == adjustment_id and a.get("turned") for a in self.log)

    def undo(self, adjustment_id: str) -> bool:
        for a in self.log:
            if a["id"] == adjustment_id and not a["undone"]:
                e = self._of(a["source"])
                newer = [b for b in self.log if b["source"] == a["source"] and not b["undone"] and b is not a and b["ms"] >= a["ms"]
                         and self.log.index(b) > self.log.index(a)]
                a["undone"] = True
                e["undone"] = (e["undone"] + [a["after"]])[-10:]
                e["pending"] = None
                if newer:
                    newer[0]["before"] = a["before"]          # it was built on this one
                else:
                    e["applied"] = a["before"]
                return True
        return False
