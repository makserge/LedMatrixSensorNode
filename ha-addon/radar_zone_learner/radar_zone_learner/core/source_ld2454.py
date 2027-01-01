"""The LD2454 radar as a ``Source`` (part A).

Two modes. *attached*: the radar of the learner; the source is a **tap** of the learner (``Learner.taps``) and reads its tracker, so
nothing runs twice and nothing of the learner changes. *own*: any further node; a ``RadarUnit`` with its own ``Observation``,
``Tracker`` and grids, fed by that node's topics. Both feed one private ``ZoneEval`` (own ``Zone6``, map zone ``m0007`` = ``z0007``).

What the radar reports outside the floor of the map (more than ``OFF_FLOOR_CM``, and not in a zone the owner drew: under a sofa or a bed the
vacuum's map often has no floor) and inside an ignore area does not reach the zones, the
people on the map or the track summaries. The tracker and the learner see everything as before.
"""
from __future__ import annotations

import json
import math
from array import array
from collections import deque
from typing import Callable, Mapping, Optional, Sequence

from . import mapgeom
from .behaviours import Behaviours
from .frames import BOOT_ID_RE, MAX_AGE_MS, MAX_PAYLOAD_BYTES, MAX_T_MS, U32, XYV_MAX, parse_frames
from .grids import GridGeom, decode_array, encode_array
from .learner import Learner
from .maptypes import ExtraTopic, HiddenSpell, PersonNow, SourceNow, TrackSummary, ZoneVote
from .observation import OBSERVING_SM, Censor, Observation, TrackFrames
from .p6state import Zone6
from .roomtypes import FRESH_MS, SIGHT_HITS, SIGHT_WINDOW_MS, Sight
from .suggest import watched_days
from .tracker import Tracker
from .types import PayloadError
from .zoneeval import ZoneEval

FOV_DEG = 120                        # assumption, not in any document of the project: checked by the owner on the map
RANGE_CM = 600
OFF_FLOOR_CM = 40.0
SETTLE_MS = 3500                     # a new or changed zone says nothing for this long, then what it sees is taken without an event
PERSON_MS = 2000                     # a track not detected for this long has ended (the tracker's ttl)
TOGETHER_MS = 300                    # two tracks detected within this time are seen at the same time
SHOWN_MS = 3500                      # ... and by the clock of this computer, batches being up to a second late
PART_MS = 600_000                    # a track that goes on is summarised this often
EDGE_DEG, EDGE_M = 10.0, 0.5
WALK_MPS, WALK_M = 0.5, 1.0
STEP_MS = 250                        # positions of a track are kept this often
OUT_MS = 3000
MAX_QUICK_BYTES = 256
SECOND_MS = 3500                     # the second radar of a node reports once a second


class Tap:
    """What ``Learner`` calls on every object in ``Learner.taps``, right after its own ``ZoneEval``. An exception is counted by the
    learner (``tap_errors``) and does not reach it. ``live`` belongs to the tracker: read it, never keep or change it."""

    def begin_batch(self, start_dev: int, end_dev: int) -> None: ...
    def on_frame(self, dev_ms: int, live) -> None: ...
    def on_time(self, end_dev: int, now_ms: int) -> None: ...
    def on_censor(self, cls: str, at_dev: int) -> None: ...
    def on_tick(self, now_ms: int) -> None: ...


class _NoGrids:
    """The learner's grids and co-visibility, which a further node does not have."""

    def splat(self, *a) -> None: ...
    def add_walk(self, *a) -> None: ...
    def days_mark(self, *a) -> None: ...
    def add(self, *a) -> None: ...


STAY_KEYS, GHOST_KEYS = ("t0", "dur", "x", "y"), ("t", "dur", "x", "y", "why")
GHOST_WHY = ("ld_off", "identical", "home_empty")


def _records(rows, keys: tuple) -> list:
    """Stored stays or ghosts; ValueError when one is not what ``export`` made."""
    out = []
    for row in rows:
        if len(row) != len(keys) or not all(type(v) is int for v in row[:4]) or row[1] < 0 or any(v not in GHOST_WHY for v in row[4:]):
            raise ValueError("bad record")
        out.append(dict(zip(keys, row)))
    return out


class RadarUnit:
    """Observation, tracker, stays, walk and presence grids of a node that is not the learner's."""

    censor_class = Learner.censor_class                      # POWER or GAP: the same rule as the learner's
    _CENSOR_GAP = Learner._CENSOR_GAP

    def __init__(self, params, time_model, tap: Tap) -> None:
        self.p = params
        self.tap = tap
        self.obs = Observation(params, time_model)
        self.tracker = Tracker(params)
        self.geom = GridGeom(params)
        self.walk = array("f", bytes(4 * self.geom.nc))      # seconds
        self.presence = array("f", bytes(4 * self.geom.nc))
        self.now: Optional[int] = None
        self.radar_on: Optional[bool] = None                 # the last batch: is the radar powered
        self.radar_ready: Optional[bool] = None              # ... and past its warm-up
        self.last_ms: Optional[int] = None
        self._prev: dict = {}                                # track id -> its last 1 Hz sample
        self.tm = time_model
        self.paused = False
        self._no_stays()

    def _no_stays(self) -> None:
        self.bh = Behaviours(self.p, _NoGrids(), _NoGrids(), self.obs, lambda s: self.tm.local(int(s * 1000)).date_ord)

    def _advance(self, ms: int) -> int:
        self.now = ms if self.now is None else max(self.now, ms)
        return self.now

    def on_frames(self, payload: bytes, recv_ms: int) -> None:
        now = self._advance(recv_ms)
        try:
            b = parse_frames(payload)
        except PayloadError:
            self.obs.counters["parse_errors"] += 1
            return
        n = self.obs.counters["batches"]
        acts = self.obs.ingest(b, recv_ms, now)
        if self.obs.counters["batches"] != n:                # accepted
            self.last_ms = recv_ms
            self.radar_on = bool(b.pw & 1)
            self.radar_ready = b.sm in OBSERVING_SM and b.mt != 0
        self._run(acts)

    def on_status(self, online: bool, recv_ms: int) -> None:
        self._advance(recv_ms)
        self._run(self.obs.node_status(online))

    def tick(self, now_ms: int) -> None:
        now = self._advance(now_ms)
        self._run(self.obs.tick(now))
        self.tap.on_tick(now)

    def _run(self, acts: list) -> None:
        for k, a in enumerate(acts):
            if isinstance(a, Censor):
                for t in self.tracker.censor_all():
                    self.bh.finish(t, censored=True)
                self.bh.flush_censored()
                self.bh.hold_times = []
                self._prev.clear()
                self.tap.on_censor(self.censor_class(a, acts[k + 1] if k + 1 < len(acts) else None), a.at_dev)
            else:
                self._track(a)

    def _track(self, a: TrackFrames) -> None:
        tr = self.tracker
        samples: list = []
        self.tap.begin_batch(a.start_dev, a.end_dev)
        for dev, targets in a.frames:
            tr.step(dev, [(t.x_mm / 1000.0, t.y_mm / 1000.0) for t in targets], a.offset, a.start_dev, samples)
            self.tap.on_frame(dev, tr.live)
        tr.expire(a.end_dev)
        for t, at_s, x, y in samples:
            self._sample(t.id, at_s, x, y)
            self.bh.on_sample(t, at_s, x, y)
        for t in tr.ready(a.end_dev):                        # from here on as ``Learner._track``: the same rule for a stay
            self.bh.finish(t, censored=False)
        self.bh.hold_times = sorted(((t.born_dev + a.offset) / 1000.0, t.bx, t.by) for t in tr.live + tr.dying if self.bh.can_open(t))
        self.bh.flush((a.end_dev + a.offset) / 1000.0)
        live = {t.id for t in tr.live}
        for tid in [k for k in self._prev if k not in live]:
            del self._prev[tid]
        self.tap.on_time(a.end_dev, self.now)

    def _sample(self, tid: int, at_s: float, x: float, y: float) -> None:
        """One sample a second of a confirmed track; walking is what the learner takes for walking (``Behaviours._process``)."""
        c = self.geom.cell_of(x, y)
        prev, self._prev[tid] = self._prev.get(tid), (x, y)
        if c < 0:
            return
        self.presence[c] += 1.0
        if prev is not None and math.hypot(x - prev[0], y - prev[1]) > self.p.walk_step_m:
            self.walk[c] += 1.0

    def fade(self) -> None:
        """Once a night, by the hours seen since the last time, with the half-life of the learner's slow grids."""
        hours, self.obs.obs_s_since_extraction = self.obs.obs_s_since_extraction / 3600.0, 0.0
        f = 0.5 ** (hours / self.p.hl_slow_h)
        for name in ("walk", "presence"):
            setattr(self, name, array("f", [v * f for v in getattr(self, name)]))
        if self.now is not None:                             # the learner's retention
            today, p = self.tm.local(self.now).date_ord, self.p
            days = self.obs.covered_dates(today)[-p.retention_covered_days:]
            first = max(today - p.retention_max_days, days[0] if days else 0)
            keep = lambda t: self.tm.local(t * 1000).date_ord >= first
            self.bh.stays = [s for s in self.bh.stays if keep(s["t0"])]
            self.bh.ghost_events = [g for g in self.bh.ghost_events if keep(g["t"])]
        self.bh.door_events.clear()                          # nobody reads them here

    def set_paused(self, on: bool) -> None:
        """Guests: nothing is learned from them. The grids go on as before."""
        if on != self.paused and self.now is not None:
            self.paused = on
            self.obs.set_paused(on)
            self.bh.set_paused(on, self.now / 1000.0)

    def clear(self) -> None:
        paused = self.bh.paused_spans
        self._no_stays()
        self.bh.paused_spans = paused
        self.obs.coverage = {}
        self.walk = array("f", bytes(4 * self.geom.nc))
        self.presence = array("f", bytes(4 * self.geom.nc))

    def export(self) -> dict:
        return {"nc": self.geom.nc, "walk": encode_array(self.walk), "presence": encode_array(self.presence),
                "stays": [[s[k] for k in STAY_KEYS] for s in self.bh.stays], "ghosts": [[g[k] for k in GHOST_KEYS] for g in self.bh.ghost_events],
                "coverage": {str(d): [int(v) for v in row] for d, row in self.obs.coverage.items()}}

    def load(self, data: dict) -> None:
        """ValueError, TypeError or KeyError when it is not what ``export`` made."""
        if data["nc"] != self.geom.nc:
            raise ValueError("other grid")
        grids = [decode_array("f", data[k], self.geom.nc) for k in ("walk", "presence")]
        if any(not (math.isfinite(v) and v >= 0) for g in grids for v in g):
            raise ValueError("bad grid value")
        stays, ghosts = _records(data.get("stays", ()), STAY_KEYS), _records(data.get("ghosts", ()), GHOST_KEYS)      # none before 0.11.1
        cover = {int(d): [float(v) for v in row] for d, row in data.get("coverage", {}).items()}
        if any(len(row) != 24 or not all(0 <= v <= 7200 for v in row) for row in cover.values()):
            raise ValueError("bad coverage")
        self.bh.stays, self.bh.ghost_events, self.obs.coverage = stays, ghosts, cover
        self.walk, self.presence = grids


class _Path:
    """What is remembered of one confirmed track for its summary."""
    __slots__ = ("tid", "start", "last", "pts", "recent", "edge", "walked", "unseen", "walk", "born", "others")

    def __init__(self, tid: int, dev: int, edge: bool, born: tuple = (0.0, 0.0)) -> None:
        self.tid = tid
        self.born = born                     # (x, y) of its first detection
        self.others: tuple = ()              # (x, y) of the tracks that were seen at the same time when it became one
        self.start = dev                     # of the span not summarised yet
        self.last = dev
        self.pts: list = []                  # (x, y) of that span, one per second
        self.recent: deque = deque()         # (dev, x, y) of the last OUT_MS, every STEP_MS
        self.edge = edge
        self.walked = False
        self.unseen = 0
        self.walk = None                     # (x, y) where the present walk began, None: not walking


def stays_of(bh, obs) -> dict:
    """What ``suggest.Evidence`` is made from: a copy, so that a page thread can work on it while the worker goes on. Quick."""
    first = min((s["t0"] for s in bh.stays), default=None)
    first = obs.tm.local(first * 1000).date_ord if first is not None else None
    return {"stays": list(bh.stays), "ghosts": list(bh.ghost_events), "watched": watched_days(obs.coverage, first)}


def _heat(grid, geom: GridGeom) -> list:
    out = []
    for c, v in enumerate(grid):
        if v >= 0.05:
            x, y = geom.cell_xy(c)
            out.append([int(round(x * 100)), int(round(y * 100)), round(float(v), 1)])
    return out


def walk_heat(learner) -> list:
    """``heat("walk")`` of the learner's radar while it is on no map."""
    return _heat(learner.grids["walk"], learner.grids.geom)


def _zid(mid: str) -> str:
    return "z" + mid[1:]


def _whole(value: object, lo: int, hi: int) -> bool:
    return type(value) is int and lo <= value <= hi


def _second(payload: object, ms: int) -> Optional[tuple]:
    """(ms, state, moving cm, still cm) of a report of the LD2412, or None. ``state``: 1 moving, 2 still, 3 both, 0 nobody."""
    try:
        m = json.loads(bytes(payload).decode("utf-8"))
    except (ValueError, TypeError, RecursionError):
        return None
    if not isinstance(m, dict) or not _whole(m.get("state"), 0, 3) or not all(_whole(m.get(k), 0, 65535) for k in ("moving_cm", "still_cm")):
        return None
    return ms, m["state"], m["moving_cm"], m["still_cm"]


def _quick(payload: object) -> Optional[dict]:
    """The quick message of the node (contract of the room light, 6.1), or None. Unknown keys are allowed."""
    if not isinstance(payload, (bytes, bytearray)) or len(payload) > MAX_QUICK_BYTES:
        return None
    try:
        m = json.loads(bytes(payload).decode("utf-8"))
    except (ValueError, RecursionError):                     # UnicodeDecodeError is a ValueError
        return None
    if not isinstance(m, dict) or not _whole(m.get("v"), 1, 1) or not isinstance(m.get("b"), str) or not BOOT_ID_RE.match(m["b"]):
        return None
    if len(m["b"]) != 8 or not all(_whole(m.get(k), 0, hi) for k, hi in (("n", U32), ("t", MAX_T_MS), ("s", U32), ("q", U32), ("a0", MAX_AGE_MS))):
        return None
    p = m.get("p")
    if not _whole(m.get("a1"), 0, m["a0"]) or not isinstance(p, list) or len(p) != 4 or not _whole(p[0], 0, 2):
        return None
    return m if all(_whole(v, -XYV_MAX, XYV_MAX) for v in p[1:]) else None


class Ld2454Source(Tap):
    TYPE = "ld2454"
    HAS_POSITIONS = True
    HEAT_CELL_CM = 20

    def __init__(self, sid: str, attached: bool, params, p6params, time_model) -> None:
        self.id = sid
        self.attached = attached
        self.p = params
        self.geom = GridGeom(params)
        self.zone6 = Zone6.load(None)
        self.ev = ZoneEval(p6params, self.geom, time_model, self.zone6, params.silence_censor_ms, params.powerup_birth_ms)
        self.unit = None if attached else RadarUnit(params, time_model, self)
        self.learner = None                  # attached only
        self.hint: Callable[[], str] = lambda: ""        # attached only: what the shell knows of the radar's power ("radar_off", "warmup", ...)
        self.cfg: Optional[dict] = None
        self.pose: Optional[dict] = None
        self.floor = None
        self.ignore: tuple = ()
        self.zones: dict = {}                # map zone id -> (cells, margin, kind)
        self._polys: list = []               # their outlines on the map
        self._sector: list = []
        self._ready: dict = {}               # map zone id -> wall ms from which it may speak
        self._via: dict = {}
        self._votes: dict = {}
        self._now = 0
        self._seen_ms: Optional[int] = None  # ``last_frames_ms`` of the last batch of a radar that was on
        self._last_people: dict = {}         # track id -> (dev ms, x m, y m), after the filters
        self._paths: dict = {}
        self._spells: list = []
        self._tracks: list = []
        self.on_batch: Optional[Callable[[object], None]] = None         # room light: called at the very end of ``on_time``
        self._hits: dict = {}                # track id -> its kept detections (dev ms) of the last SIGHT_WINDOW_MS, confirmed or not
        self._batch: dict = {}               # track id -> (dev ms, x m, y m, hits) of the batch that is running or has just ended
        self._batch_end = 0
        self._second: Optional[tuple] = None             # (wall ms, state, moving cm, still cm) of the LD2412 on the same board
        self._quick_last: Optional[tuple] = None         # (boot id, n) of the last quick message

    # ------------------------------------------------------------ configuration
    def attach(self, learner, hint: Optional[Callable[[], str]] = None) -> None:
        """The learner whose radar this is (again after 'Forget all'). The caller puts the source into ``learner.taps``."""
        self.learner = learner
        if hint is not None:
            self.hint = hint
        self.ev.on_censor("POWER", 0)
        self._drop_tracks()

    @property
    def obs(self):
        if self.unit is not None:
            return self.unit.obs
        return self.learner.obs if self.learner is not None else None

    @staticmethod
    def coverage(cfg: dict) -> list:
        return mapgeom.sector_poly(cfg["pose"], cfg["range_cm"], cfg["fov_deg"])

    def configure(self, cfg: dict, zones: Sequence[dict], floor, delays: Mapping[str, int], ignore: tuple) -> None:
        self.cfg, self.pose, self.floor, self.ignore = cfg, cfg["pose"], floor, tuple(ignore)
        self._sector = self.coverage(cfg)
        new = {}
        for z in zones:
            cells = mapgeom.zone_cells(z["poly_cm"], self.pose, self.geom)
            if cells:
                new[z["id"]] = (cells, z["margin_cm"], "short_task" if z["count_passers"] else "manual")
        changed = {zid for zid in new if self.zones.get(zid) != new[zid]}
        self.zone6.tune = {_zid(zid): {"cd": int(delays[zid]), "mg": margin} for zid, (_, margin, _) in new.items()}
        rows = [(_zid(zid), kind, cells) for zid, (cells, _, kind) in sorted(new.items())]
        if changed or set(new) != set(self.zones):
            self.ev.sync([r for r in rows if "m" + r[0][1:] not in changed], [])       # a changed zone starts from nothing
            self.ev.sync(rows, [])
        else:
            self.ev.refresh()
        self.zones = new
        self._polys = [z["poly_cm"] for z in zones if z["id"] in new]
        self._ready = {zid: self._now + SETTLE_MS if zid in changed else self._ready.get(zid, 0) for zid in new}
        self._via = {zid: v for zid, v in self._via.items() if zid in new and zid not in changed}
        self._vote()

    def topics(self) -> tuple:
        if self.cfg is None or not self.cfg["enabled"]:
            return ()
        p = self.cfg["node_prefix"]
        second = (ExtraTopic(p + "/radar/ld2412/data", self.id, "second", 0, MAX_QUICK_BYTES),) if self.cfg.get("beam2") else ()
        if self.attached:
            return second
        return second + (ExtraTopic(p + "/radar/ld2454/frames", self.id, "frames", 0, MAX_PAYLOAD_BYTES),
                ExtraTopic(p + "/sensors/status", self.id, "status", 1, 64))

    # ------------------------------------------------------------ input
    def on_message(self, msg, now_ms: int) -> None:
        if self.cfg is None or not self.cfg["enabled"]:
            return
        if msg.channel == "second":
            if not msg.retain:
                self._second = _second(msg.payload, msg.recv_ms) or self._second
            return
        if self.unit is None:
            return
        self._now = max(self._now, now_ms)
        if msg.channel == "frames":
            if not msg.retain:                               # a node never retains its frames: an old one says nothing about now
                self.unit.on_frames(msg.payload, msg.recv_ms)
        elif msg.channel == "status":
            text = msg.payload.decode("utf-8", "replace").strip().casefold()
            if text in ("online", "offline"):
                self.unit.on_status(text == "online", msg.recv_ms)

    def tick(self, now_ms: int) -> None:
        self._now = max(self._now, now_ms)
        if self.unit is not None and self.cfg is not None and self.cfg["enabled"]:
            self.unit.tick(now_ms)
        self._vote()

    # ------------------------------------------------------------ the tap
    def begin_batch(self, start_dev: int, end_dev: int) -> None:
        self._seen_ms = self.obs.last_frames_ms if self.obs is not None else None
        self._batch = {}
        self.ev.begin_batch(start_dev, end_dev)

    def on_frame(self, dev_ms: int, live) -> None:
        kept = [t for t in live if t.last_dev == dev_ms and self._allowed(t.rx, t.ry)]
        for t in kept:
            self._sighted(t, dev_ms)
        kept = [t for t in kept if t.confirmed]
        for t in kept:
            self._note(t)
        self.ev.on_frame(dev_ms, kept)

    def on_time(self, end_dev: int, now_ms: int) -> None:
        self._now = max(self._now, now_ms)
        self.ev.on_time(end_dev, now_ms)
        for tid in [k for k, p in self._paths.items() if end_dev - p.last > PERSON_MS]:
            self._finish(self._paths.pop(tid), True)
            self._last_people.pop(tid, None)
        for tid in [k for k, q in self._hits.items() if end_dev - q[-1] > PERSON_MS]:
            del self._hits[tid]
        self._batch_end = end_dev
        if self.on_batch is not None:
            self.on_batch(self)

    def on_censor(self, cls: str, at_dev: int) -> None:
        self.ev.on_censor(cls, at_dev)
        self._drop_tracks()

    def on_tick(self, now_ms: int) -> None:
        self._now = max(self._now, now_ms)
        self.ev.on_tick(now_ms)

    # ------------------------------------------------------------ filters and tracks
    def _allowed(self, x_m: float, y_m: float) -> bool:
        """Is a detection at this point one for the zones?"""
        if self.pose is None:
            return False
        for a in self.ignore:
            if math.hypot(x_m - a.x_m, y_m - a.y_m) <= a.r_m:
                return False
        if self.floor is not None:
            at = mapgeom.to_map(self.pose, x_m, y_m)
            if self.floor.distance_cm(*at) > OFF_FLOOR_CM and not any(mapgeom.point_in_poly(*at, p) for p in self._polys):
                return False
        return True

    def _sighted(self, t, dev: int) -> None:
        """For ``sights``: every kept detection from the first one on."""
        q = self._hits.setdefault(t.id, deque())
        q.append(dev)
        while dev - q[0] >= SIGHT_WINDOW_MS:
            q.popleft()
        before = self._batch.get(t.id)
        self._batch[t.id] = (dev, t.x, t.y, max(len(q), before[3] if before else 0))

    def _note(self, t) -> None:
        """Notes the way of a confirmed track at a kept detection."""
        dev = t.last_dev
        self._last_people[t.id] = (dev, t.x, t.y)
        p = self._paths.get(t.id)
        if p is None:
            others = tuple(o.recent[-1][1:] for o in self._paths.values() if o.recent and dev - o.last <= TOGETHER_MS)
            p = self._paths[t.id] = _Path(t.id, dev, self._at_edge(t.bx, t.by), (t.bx, t.by))
            p.others = others
        q = p.recent
        if not q or dev - q[-1][0] >= STEP_MS:
            q.append((dev, t.x, t.y))
            while dev - q[0][0] > OUT_MS:
                q.popleft()
            for d0, x0, y0 in q:
                m = math.hypot(t.x - x0, t.y - y0)
                if m >= WALK_M and m >= WALK_MPS * (dev - d0) / 1000.0:
                    p.walked, p.walk = True, p.walk or (x0, y0)
                    break
            else:
                p.walk = None
        if not p.pts or dev - p.start >= 1000 * len(p.pts):
            p.pts.append((t.x, t.y))
        p.last = dev
        if dev - p.start >= PART_MS:
            self._finish(p, False)
            p.start, p.pts, p.unseen = dev, [], 0

    def _at_edge(self, x: float, y: float) -> bool:
        r = math.hypot(x, y)
        return r >= self.cfg["range_cm"] / 100.0 - EDGE_M or abs(math.degrees(math.atan2(x, y))) >= self.cfg["fov_deg"] / 2.0 - EDGE_DEG

    def _finish(self, p: _Path, final: bool) -> None:
        obs = self.obs
        if obs is None or not p.pts:
            return
        n = len(p.pts)
        cx, cy = sum(x for x, _ in p.pts) / n, sum(y for _, y in p.pts) / n
        out = False
        if final and p.recent:
            (d0, x0, y0), (d1, x1, y1) = p.recent[0], p.recent[-1]
            m = math.hypot(x1 - x0, y1 - y0)
            out = d1 - d0 >= 1000 and m >= WALK_M and m >= WALK_MPS * (d1 - d0) / 1000.0
        if len(self._tracks) < 500:
            self._tracks.append(TrackSummary(self.id, p.tid, obs.wall(p.start), obs.wall(p.last), round(cx, 3), round(cy, 3),
                                             round(max(math.hypot(x - cx, y - cy) for x, y in p.pts), 3), p.edge or p.walked, out,
                                             min(p.unseen, max(0, (p.last - p.start) // 1000)), final))

    def _drop_tracks(self) -> None:
        for p in self._paths.values():
            self._finish(p, True)
        self._paths = {}
        self._last_people = {}
        self._hits, self._batch = {}, {}

    def note_unseen(self, tracks: Sequence[int], secs: int) -> None:
        for tid in tracks:
            p = self._paths.get(tid)
            if p is not None:
                p.unseen += secs

    # ------------------------------------------------------------ what it says
    def now(self, now_ms: int) -> SourceNow:
        obs = self.obs
        if self.cfg is not None and not self.cfg["enabled"]:
            return SourceNow(self.id, "disabled", None, "It is switched off on the map.")
        if obs is None:
            return SourceNow(self.id, "waiting", None, "The app has just started.")
        last = self.unit.last_ms if self.unit is not None else obs.last_frames_ms
        node = self.cfg["node_prefix"] if self.cfg is not None else ""
        if obs.node_online is False:
            return SourceNow(self.id, "offline", last, "Its board is offline (%s)." % node)
        hint = self.hint() if self.unit is None else ""
        fresh = last is not None and now_ms - last < self.p.silence_censor_ms
        if self.unit is not None:
            if self.unit.radar_on is False and last is not None and now_ms - last < self.p.no_data_ms:      # a radar that is off reports
                hint = "warmup" if self.unit.radar_ready and fresh else "radar_off"                         # twice a minute only
            elif fresh and self.unit.radar_ready is False:
                hint = "warmup"
        if hint == "radar_off":
            return SourceNow(self.id, "off", last, "The radar is switched off (night schedule or by hand); it comes back by itself or with its "
                                                   "switch in Home Assistant.")
        if last is None:
            return SourceNow(self.id, "waiting", None, "Nothing has come from its board (%s) yet." % node)
        if not fresh:
            return SourceNow(self.id, "silent", last, "No data comes from its board (%s), although it is not reported offline." % node)
        if hint == "warmup" or not (self.ev.valid and not self.ev.suspended):
            return SourceNow(self.id, "warming_up", last, "The radar has just been switched on; it is ready in a few seconds.")
        return SourceNow(self.id, "live", last)

    def was_on(self) -> bool:
        """Did the last batch come from a radar that was on? A node that went silent then is not a radar that was switched off."""
        return self._seen_ms is not None and self.obs is not None and self._seen_ms == self.obs.last_frames_ms

    def second(self, now_ms: int) -> Optional[dict]:
        """What the LD2412 of the board says: is somebody there, and how far away (None: it does not say). For the map only."""
        if self.cfg is None or not self.cfg["enabled"] or not self.cfg.get("beam2"):
            return None
        if self._second is None or now_ms - self._second[0] > SECOND_MS:
            return {"state": None, "moving_cm": None, "still_cm": None}
        _, state, moving, still = self._second
        return {"state": state, "moving_cm": moving if state & 1 and moving else None, "still_cm": still if state & 2 and still else None}

    def sector(self) -> list:
        return self._sector

    def _wall(self, dev: Optional[int]) -> Optional[int]:
        obs = self.obs
        return obs.wall(dev) if dev and obs is not None and obs.epoch is not None else None

    def _person(self, tid: int) -> Optional[PersonNow]:
        at = self._last_people.get(tid)
        if at is None or self.pose is None:
            return None
        x, y = mapgeom.to_map(self.pose, at[1], at[2])
        return PersonNow(self.id, tid, round(x, 1), round(y, 1))

    def _vote(self) -> None:
        """The votes as of now, a new dict every time. The via of a leave is kept until the next enter."""
        for e in self.ev.drain():
            self._via["m" + e.id[1:]] = "" if e.kind == "enter" else {"edge": "edge", "hold_expired": "hold_expired",
                                                                       "door_death": "door"}.get(e.via, "other")
        on = self.cfg is not None and self.cfg["enabled"]
        for what, zid, secs in self.ev.drain_notes():
            if what == "gap_end" and on and len(self._spells) < 500:
                self._spells.append(HiddenSpell("m" + zid[1:], self.id, float(secs), self._now))
        out = {}
        for zid in self.zones:
            z = self.ev.zones.get(_zid(zid))
            x = self.ev.explain(_zid(zid))
            if z is None or x is None or not on or not x["valid"] or self._now < self._ready.get(zid, 0):
                out[zid] = ZoneVote(False)
                continue
            people = tuple(p for p in (self._person(tid) for tid in sorted(z.S)) if p is not None)
            out[zid] = ZoneVote(True, x["occ"], x["occ"] and x["people"] == 0, x["left_s"], self._wall(z.last_in) if x["occ"] else None, people,
                                self._via.get(zid, ""))
        self._votes = out

    def entered(self) -> tuple:
        """The map zones somebody is seen in after the batch that has just ended; ``votes`` says it from the next ``tick`` on."""
        if self.cfg is None or not self.cfg["enabled"] or not self.ev.valid or self.ev.suspended:
            return ()
        return tuple(zid for zid in self.zones for z in (self.ev.zones.get(_zid(zid)),)
                     if z is not None and z.occ and z.S and self._now >= self._ready.get(zid, 0))

    def votes(self) -> Mapping[str, ZoneVote]:
        return self._votes

    def people(self) -> tuple:
        if self.cfg is None or not self.cfg["enabled"]:
            return ()
        out = []
        for tid, at in sorted(self._last_people.items()):
            seen = self._wall(at[0])
            if seen is not None and self._now - seen <= SHOWN_MS:
                out.append(self._person(tid))
        return tuple(out)

    def movers(self) -> tuple:
        if self.cfg is None or self.pose is None or not self.cfg["enabled"]:
            return ()
        out = []
        for p in self._paths.values():
            seen = self._wall(p.last)
            if p.walk is not None and seen is not None and self._now - seen <= SHOWN_MS:
                out.append((*mapgeom.to_map(self.pose, *p.recent[-1][1:]), seen, *mapgeom.to_map(self.pose, *p.walk), (self.id, p.tid)))
        return tuple(out)

    def trails(self) -> tuple:
        if self.cfg is None or self.pose is None or not self.cfg["enabled"]:
            return ()
        return tuple(((self.id, p.tid), *mapgeom.to_map(self.pose, *p.recent[-1][1:]), *mapgeom.to_map(self.pose, *p.born), p.walked,
                      tuple(mapgeom.to_map(self.pose, *o) for o in p.others))
                     for p in self._paths.values() if p.recent)

    def sights(self, now_ms: int) -> tuple:
        """Room light: the tracks with a kept detection in the batch that has just ended, from their first detection on. ``hits`` is the
        largest number of detections within a second at any moment of the batch."""
        if self.cfg is None or self.pose is None or not self.cfg["enabled"]:
            return ()
        return tuple(Sight(self.id, tid, *mapgeom.to_map(self.pose, x, y), hits, max(0, self._batch_end - dev))
                     for tid, (dev, x, y, hits) in sorted(self._batch.items()))

    def quick(self, payload: bytes, recv_ms: int) -> Optional[Sight]:
        """Room light: the node's quick message of a first sighting (it is never retained: the caller drops a retained one)."""
        m = _quick(payload)
        if m is None or self.cfg is None or self.pose is None or not self.cfg["enabled"]:
            return None
        ep = self.obs.epoch if self.obs is not None else None
        age = m["a1"]
        if ep is not None:
            if ep.boot != m["b"]:
                return None
            if ep.offset is not None:                        # what the way took on top of the fastest message of the last time
                age += max(0, recv_ms - m["t"] - ep.offset)
        last = self._quick_last
        if last is not None and last[0] == m["b"] and m["n"] <= last[1]:
            return None
        self._quick_last = (m["b"], m["n"])
        x, y = m["p"][1] / 1000.0, m["p"][2] / 1000.0
        if age > FRESH_MS or not self._allowed(x, y):
            return None
        return Sight(self.id, -1, *mapgeom.to_map(self.pose, x, y), SIGHT_HITS, age)

    def explain(self, zid: str) -> dict:
        return self.ev.explain(_zid(zid)) or {}

    def drain(self) -> tuple:
        spells, self._spells = self._spells, []
        tracks, self._tracks = self._tracks, []
        return spells, tracks

    # ------------------------------------------------------------ heat maps and what survives a restart
    def heat(self, kind: str) -> list:
        if self.unit is not None:
            grid = self.unit.walk if kind == "walk" else self.unit.presence
        elif self.learner is not None:                       # walking: samples of one second; stays: minutes
            walk = self.learner.grids["walk"]
            grid = walk if kind == "walk" else [60.0 * d + w for d, w in zip(self.learner.grids["dwell_slow"], walk)]
        else:
            return []
        return _heat(grid, self.geom)

    def stays(self) -> Optional[dict]:
        if self.unit is not None:
            return stays_of(self.unit.bh, self.unit.obs)
        return stays_of(self.learner.bh, self.learner.obs) if self.learner is not None else None

    def set_paused(self, on: bool) -> None:
        if self.unit is not None:
            self.unit.set_paused(on)

    def nightly(self, now_ms: int) -> None:
        if self.unit is not None:
            self.unit.fade()

    def forget(self) -> None:
        if self.unit is not None:
            self.unit.clear()

    def export(self) -> Optional[dict]:
        return None if self.unit is None else {"node_prefix": self.cfg["node_prefix"] if self.cfg else "", **self.unit.export()}

    def load(self, data: Optional[dict]) -> None:
        """Grids of another node are not taken: the sensor was replaced."""
        if self.unit is None or not isinstance(data, dict) or self.cfg is None or data.get("node_prefix") != self.cfg["node_prefix"]:
            return
        try:
            self.unit.load(data)
        except (KeyError, TypeError, ValueError, AttributeError):
            self.unit.clear()
