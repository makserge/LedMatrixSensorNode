"""Rule scenarios of the confirmed-zone evaluator on the real learner (0.7.3): fast, no world, no nights.

The multi-day jobs of ``replay.jobs`` (``p6edge`` and the others) take minutes. The questions of the 0.7.1 field report are about
rules that need a zone, a person and a few minutes of simulated time, not weeks of learning. Each scenario here builds a real
``Learner``, makes the zone with a 'Mark spot here' press (a label zone of kind ``manual``: a dwell-type zone, passes at
>= 0.8 m/s are ignored), feeds frames of scripted people through the real batch parser, observation, tracker and evaluator, and measures
the outputs. One scenario run takes 0.1 to 1 s.

    python -I -B replay/p6_rules.py [--seeds 20] [--only still_jitter,walk_out,...] [--leave-k K --leave-n N] [--json FILE]

Scenarios (``SCENARIOS``):

* ``still_jitter``: a person walks in, sits 120 s with the detection model of a real still person (``replay.p6_people.StillProfile``:
  dropouts, jitter, outliers), then walks out. Checks: 1 enter, 0 leaves while seated, 1 leave (edge or hold) after the walk-out
  starts, the occupancy continuous while seated.
* ``walk_out``: the leave latency: from the first noise free sample of the true path outside the zone area to the leave event.
* ``walk_past``: passes at 0.8, 1.0 and 1.2 m/s straight through the zone and 0.3 and 0.6 m beside its area: does the zone turn on?
* ``mark_nobody``: 'Mark spot here' after a person left the radar's view (+30, +65, +90 s), and with a static ghost and nobody else.
* ``outage``: the ingest counters over a node reboot, over dropped batches and over an idle stream (a batch every 5 s).

The measured leave candidates (``experiment``) replay the recorded detections of a track through candidate leave rules, offline.
The detection model of the still person comes from ONE hand test and is to be recalibrated from a real capture export.
"""
import sys
from pathlib import Path

if __name__ == "__main__":                                        # run as a script: ADDON on the path, like replay/run_replay.py
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import argparse  # noqa: E402
import dataclasses  # noqa: E402
import json  # noqa: E402
import math  # noqa: E402
import random  # noqa: E402
from collections import deque  # noqa: E402

from radar_zone_learner.core import Learner  # noqa: E402
from radar_zone_learner.core.params import DEFAULT_P6, DEFAULT_PARAMS as P  # noqa: E402
from radar_zone_learner.core.types import (ContextState, FixedOffsetTime, FramesMessage, MarkPress, MarkResult,  # noqa: E402
                                           NodeStatus, ScheduleState, SpotName, ZoneEvent)

from replay.p6_people import REAL_STILL, StillPerson  # noqa: E402
from replay.truth import ZoneArea  # noqa: E402

BASE_MS = 1767571200000                    # Monday 2026-01-05 00:00 UTC (the epoch of the tests' feeders)
DEV_OFF = 120000                           # device time = simulated time + this
SPOT = (1.5, 2.0)                          # the zone is made here
AXIS = (0.0, 1.0)                          # the walks run along +y (in and out) or +x (passes)
WALK_IN_FROM = (1.5, 4.6)
FRAME_MS = 100
SEATED_S = 120
SPEEDS_OUT = (0.5, 0.7, 1.0)
PASS_SPEEDS = (0.8, 1.0, 1.2)
PASS_OFFSETS_M = (0.0, 0.3, 0.6)           # 0: straight through the spot; else this far beside the edge of the zone area
WALK_NOISE_M = 0.05                        # the detection noise of a walker (the P6 job's middle level)
SETUP_NOISE_M = 0.03


# ------------------------------------------------------------------ the feed (the tests' Feeder, with drops and reboots)
class Feed:
    """10 Hz frames on a 100 ms grid (simulated ms from ``BASE_MS``), batches of 5 frames while targets are listed, heartbeats of
    up to 60 s otherwise; the learner is ticked once per simulated second."""

    def __init__(self, learner, boot="0badc0de", lat_ms=20):
        self.L = learner
        self.boot = boot
        self.seq = 0
        self.lat = lat_ms
        self.dev_off = DEV_OFF
        self.next_ms = 0
        self.present = []
        self.outs = []
        self.drop = 0                       # the next batches are not delivered (their frames are lost)
        self.beat_ms = None                 # idle heartbeat of this many ms (None: up to 60 s)
        self._tick = 0

    def _p2(self, t):
        return 1 if any(a <= t < b for a, b in self.present) else 0

    def _send(self, n, first, last, listed):
        t_dev = last + self.dev_off + 40
        obj = {"v": 1, "b": self.boot, "t": t_dev, "s": self.seq, "n": n,
               "a0": t_dev - (first + self.dev_off), "a1": 40, "mt": 1, "p2": self._p2(last), "pw": 3, "sm": "A"}
        if listed:
            f = []
            for k, t, tg in listed:
                e = [k, t_dev - (t + self.dev_off)]
                for slot, (x, y) in enumerate(tg[:3]):
                    e += [slot, int(round(x * 1000)), int(round(y * 1000)), 0]
                f.append(e)
            obj["f"] = f
        self.seq += n
        if self.drop > 0:
            self.drop -= 1
            return
        payload = json.dumps(obj, separators=(",", ":")).encode()
        self.outs += self.L.handle(FramesMessage(payload, BASE_MS + last + 40 + self.lat))

    def _ticks(self, t_ms):
        while self._tick + 1000 <= t_ms:
            self._tick += 1000
            self.outs += self.L.tick(BASE_MS + self._tick)

    def idle_until(self, t_ms):
        cap = 600 if self.beat_ms is None else max(1, self.beat_ms // FRAME_MS)
        while self.next_ms < t_ms:
            n = min(cap, (t_ms - self.next_ms + 99) // 100)
            self._send(n, self.next_ms, self.next_ms + 100 * (n - 1), [])
            self.next_ms += 100 * n
            self._ticks(self.next_ms)

    def targets_until(self, t_ms, fn):
        while self.next_ms < t_ms:
            n = min(5, (t_ms - self.next_ms + 99) // 100)
            listed = []
            for k in range(n):
                t = self.next_ms + 100 * k
                tg = fn(t)
                if tg:
                    listed.append((k, t, tg))
            self._send(n, self.next_ms, self.next_ms + 100 * (n - 1), listed)
            self.next_ms += 100 * n
            self._ticks(self.next_ms)

    def reboot(self, boot, at_ms):
        """The node restarts at simulated ``at_ms``: a new boot id, the sequence from 0, the device clock from ~0."""
        self.boot = boot
        self.seq = 0
        self.dev_off = 2000 - at_ms


def start(L):
    L.handle(NodeStatus(True, BASE_MS))
    L.handle(ScheduleState(None, None, None, BASE_MS))
    L.handle(ContextState("home_empty", False, BASE_MS))


# ------------------------------------------------------------------ people
def walk_fn(rng, p0, p1, t0, speed, noise):
    """A walker from ``p0`` to ``p1`` at ``speed`` m/s from ``t0`` (ms), with ``noise`` m of detection noise; gone after its end.
    Returns ``(fn, t_end_ms)``; ``fn.truth(t)`` is the noise free position."""
    dist = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
    dur = int(round(dist / speed * 1000))

    def truth(t):
        f = min(1.0, max(0.0, (t - t0) / dur))
        return p0[0] + (p1[0] - p0[0]) * f, p0[1] + (p1[1] - p0[1]) * f

    def fn(t):
        if t < t0 or t > t0 + dur:
            return []
        x, y = truth(t)
        return [(x + rng.gauss(0, noise), y + rng.gauss(0, noise))]
    fn.truth = truth
    fn.t0, fn.t1 = t0, t0 + dur
    return fn, t0 + dur


def sit_fn(rng, pos, noise, t0=None, t1=None):
    def fn(t):
        if (t0 is not None and t < t0) or (t1 is not None and t >= t1):
            return []
        return [(pos[0] + rng.gauss(0, noise), pos[1] + rng.gauss(0, noise))]
    return fn


def either(*fns):
    def fn(t):
        out = []
        for f in fns:
            out += f(t)
        return out
    return fn


# ------------------------------------------------------------------ the rig
class Rig:
    """A real learner with a zone (``make_zone``) and the zone events it emitted, in simulated ms."""

    def __init__(self, seed, p6=DEFAULT_P6):
        self.seed = seed
        self.rng = random.Random(seed * 7919 + 1)
        self.L = Learner(P, FixedOffsetTime(0), p6params=p6)
        start(self.L)
        self.f = Feed(self.L)
        self.f.present.append((0, 10 ** 9))
        self.f.idle_until(10000)
        self.zone = None
        self.area = None
        self.seen = 0

    def events(self) -> list:
        """The new ``(t_sim_ms, kind, via, track, dwell_s)`` since the last call."""
        out = []
        for o in self.f.outs[self.seen:]:
            if isinstance(o, ZoneEvent):
                out.append((o.t_dev_ms - self.f.dev_off, o.kind, o.via, o.track, o.dwell_s))
        self.seen = len(self.f.outs)
        return out

    def press(self):
        outs = self.L.handle(MarkPress(BASE_MS + self.f.next_ms + 50))
        self.f.outs += outs
        self.seen = len(self.f.outs)
        return next(o for o in outs if isinstance(o, MarkResult))

    def make_zone(self, name="Desk"):
        """Walk in, sit 30 s, press (a label zone), walk out and wait until the zone is clear. Returns the end time."""
        f, rng = self.f, self.rng
        self.L.handle(SpotName(name, BASE_MS + f.next_ms))
        t0 = f.next_ms
        wi, t_in = walk_fn(rng, WALK_IN_FROM, SPOT, t0, 0.7, SETUP_NOISE_M)
        f.targets_until(t_in, wi)
        f.targets_until(t_in + 30000, sit_fn(rng, SPOT, SETUP_NOISE_M))
        res = self.press()
        assert res.ok, res
        wo, t_out = walk_fn(rng, SPOT, WALK_IN_FROM, f.next_ms, 0.8, SETUP_NOISE_M)
        f.targets_until(t_out + 100, wo)
        f.idle_until(f.next_ms + 20000)
        self.events()
        self.zone = self.L.zones()[0]
        self.area = ZoneArea(self.zone.cells, 25)
        return f.next_ms


def area_halfwidth(area, spot, ux, uy, step=0.01):
    """The distance from ``spot`` along the unit vector (ux, uy) at which the area ends."""
    d = 0.0
    while area.inside(spot[0] + ux * d, spot[1] + uy * d) and d < 3.0:
        d += step
    return d


# ------------------------------------------------------------------ scenario: the still person
def still_jitter(seed, p6=DEFAULT_P6, profile=REAL_STILL, seated_s=SEATED_S, trace=None):
    """Walk in, sit ``seated_s`` s (the real-still-person model), walk out. ``trace`` (a list) records every detection that the
    evaluator sees (see ``Tap``)."""
    rig = Rig(seed, p6)
    f, rng = rig.f, rig.rng
    t0 = rig.make_zone()
    tap = Tap(rig.L.zone_eval, trace) if trace is not None else None
    wi, t_in = walk_fn(rng, WALK_IN_FROM, SPOT, t0, 0.7, WALK_NOISE_M)
    f.targets_until(t_in, wi)
    t_sit0, t_sit1 = t_in, t_in + seated_s * 1000
    person = StillPerson(random.Random(seed * 104729 + 3), SPOT, t_sit0, t_sit1, profile)
    f.targets_until(t_sit1, person)
    wo, t_end = walk_fn(rng, SPOT, WALK_IN_FROM, t_sit1, 0.8, WALK_NOISE_M)
    f.targets_until(t_end + 100, wo)
    f.idle_until(f.next_ms + 320000)                     # (a person who was in a dropout when the walk-out began leaves by the hold: 300 s)
    ev = rig.events()
    if tap:
        tap.close()
    enters = [e for e in ev if e[1] == "enter"]
    leaves = [e for e in ev if e[1] == "leave"]
    seated_leaves = [e for e in leaves if e[0] < t_sit1]
    after = [e for e in leaves if e[0] >= t_sit1]
    # the occupancy while seated: the time without occupancy between the first enter and the end of the stay
    off_ms, on, last = 0, False, None
    for t, kind, *_ in ev:
        if kind == "enter":
            if last is not None and not on and t < t_sit1:
                off_ms += t - last
            on, last = True, t
        elif kind == "leave":
            if t < t_sit1:
                last = t
            on = False
    first_enter = enters[0][0] if enters else None
    trans = [t for t, *_ in ev if first_enter is not None and first_enter <= t < first_enter + 25000]
    return {"seed": seed, "t_sit1_ms": t_sit1, "enters": len(enters), "enters_seated": sum(1 for e in enters if e[0] < t_sit1),
            "leaves_seated": len(seated_leaves), "leaves_after": len(after),
            "leave_via": [e[2] for e in after], "off_s": round(off_ms / 1000.0, 1),
            "transitions_25s": len(trans), "dropouts": sum(1 for _, k in person.log if k == "dropout"),
            "events": [(round((t - t_sit0) / 1000.0, 1), k, v) for t, k, v, *_ in ev]}


# ------------------------------------------------------------------ scenario: the leave latency
def walk_out(seed, speed, noise=WALK_NOISE_M, p6=DEFAULT_P6, direction=(0.0, 1.0), trace=None):
    """Stand 20 s (the setup's noise), walk out along ``direction`` at ``speed``. Returns the latency in s from the first noise free
    10 Hz sample of the true path outside the zone area to the leave event (None: no leave), and via."""
    rig = Rig(seed, p6)
    f, rng = rig.f, rig.rng
    t0 = rig.make_zone()
    tap = Tap(rig.L.zone_eval, trace) if trace is not None else None
    wi, t_in = walk_fn(rng, WALK_IN_FROM, SPOT, t0, 0.7, WALK_NOISE_M)
    f.targets_until(t_in, wi)
    t_go = t_in + 20000
    f.targets_until(t_go, sit_fn(rng, SPOT, SETUP_NOISE_M, t_in))
    far = (SPOT[0] + direction[0] * 3.5, SPOT[1] + direction[1] * 3.5)
    wo, t_end = walk_fn(rng, SPOT, far, t_go, speed, noise)
    f.targets_until(t_end + 100, wo)
    f.idle_until(f.next_ms + 5000)
    ev = rig.events()
    if tap:
        tap.close()
    t_cross = None
    t = t_go
    while t <= t_end:
        x, y = wo.truth(t)
        if not rig.area.inside(x, y):
            t_cross = t
            break
        t += FRAME_MS
    leaves = [e for e in ev if e[1] == "leave" and e[0] >= t_go]
    base = {"seed": seed, "speed": speed, "t_go_ms": t_go, "t_cross_ms": t_cross}
    if not leaves or t_cross is None:
        return dict(base, latency_s=None, via=None)
    return dict(base, latency_s=round((leaves[0][0] - t_cross) / 1000.0, 2), via=leaves[0][2])


# ------------------------------------------------------------------ scenario: a pass
def walk_past(seed, speed, offset_m, noise=WALK_NOISE_M, p6=DEFAULT_P6):
    """A pass along +x at ``speed``: straight through the spot (offset 0) or with its path ``offset_m`` outside the area edge.
    Returns whether the zone turned on (an enter event) and the first enter's delay."""
    rig = Rig(seed, p6)
    f, rng = rig.f, rig.rng
    t0 = rig.make_zone()
    hw = area_halfwidth(rig.area, SPOT, 0.0, 1.0)
    lat = 0.0 if offset_m == 0.0 else hw + offset_m
    y = SPOT[1] + lat
    p0, p1 = (SPOT[0] - 2.6, y), (SPOT[0] + 2.6, y)
    # (the room is a 6 m wide field: the path must stay on the grid; it runs along x through x = 1.5 +- 2.6)
    w, t_end = walk_fn(rng, p0, p1, t0 + 2000, speed, noise)
    f.targets_until(t_end + 100, w)
    f.idle_until(f.next_ms + 5000)
    ev = rig.events()
    en = [e for e in ev if e[1] == "enter"]
    return {"seed": seed, "on": bool(en), "enters": len(en), "area_halfwidth_m": round(hw, 2)}


# ------------------------------------------------------------------ scenario: 'Mark spot here' with nobody there
def mark_person(seed, press_after_s, profile=None, sit_s=60, vanish=False, p6=DEFAULT_P6):
    """A person sits ``sit_s`` s at a spot (``profile``: None = the world's seated person, 3 cm noise; else a ``StillProfile``), walks
    out of the radar's view (or, with ``vanish``, just is not detected any more); the press comes ``press_after_s`` after the last
    detection of the person. Returns the press result."""
    rig = Rig(seed, p6)
    f, rng = rig.f, rig.rng
    t0 = f.next_ms
    wi, t_in = walk_fn(rng, WALK_IN_FROM, SPOT, t0, 0.7, SETUP_NOISE_M)
    f.targets_until(t_in, wi)
    t_sit1 = t_in + sit_s * 1000
    if profile is None:
        f.targets_until(t_sit1, sit_fn(rng, SPOT, SETUP_NOISE_M))
    else:
        f.targets_until(t_sit1, StillPerson(random.Random(seed * 104729 + 5), SPOT, t_in, t_sit1, profile))
    t_last = t_sit1
    if not vanish:
        wo, t_last = walk_fn(rng, SPOT, WALK_IN_FROM, t_sit1, 0.8, SETUP_NOISE_M)
        f.targets_until(t_last + 100, wo)
    f.idle_until(t_last + press_after_s * 1000)
    res = rig.press()
    return {"seed": seed, "press_after_s": press_after_s, "ok": res.ok, "reason": res.reason, "detail": res.detail}


def mark_ghost(seed, ghost_s, press_after_s=40, jitter_m=0.01, p6=DEFAULT_P6):
    """A static ghost (a fixed detection with ``jitter_m`` of noise, nobody else) for ``ghost_s`` s; the press is ``press_after_s``
    after its start. Returns the press result."""
    rig = Rig(seed, p6)
    f, rng = rig.f, rig.rng
    t0 = f.next_ms
    ghost = (-1.2, 3.4)
    f.targets_until(t0 + ghost_s * 1000, sit_fn(rng, ghost, jitter_m))
    f.idle_until(t0 + press_after_s * 1000)
    res = rig.press()
    return {"seed": seed, "ghost_s": ghost_s, "press_after_s": press_after_s, "ok": res.ok, "reason": res.reason,
            "detail": res.detail}


# ------------------------------------------------------------------ scenario: the node outage
def outage(seed=1):
    """The ingest counters over four cases: an idle stream (a batch every 5 s for 10 min), 3 dropped batches of 5 frames and two node
    reboots (a new boot id, the sequence from 0) after 6 s and after 20 s without batches. Returns the counters of each case (the
    rise over the case, except for the idle stream). A reboot that is back within 15 s has its first 2 batches counted as ``foreign_boot``
    (the epoch of the new boot opens at the 3rd batch, or at once after 15 s of silence): those frames are neither lost nor gaps."""
    def counters(L):
        c = L.obs.counters
        return {k: c[k] for k in ("batches", "frames", "frames_lost", "seq_gaps", "boots", "bad_seq", "duplicates", "foreign_boot",
                                  "stale_boot", "seq_resyncs")}
    out = {}
    L = Learner(P, FixedOffsetTime(0))
    start(L)
    f = Feed(L)
    f.beat_ms = 5000
    f.present.append((0, 10 ** 9))
    f.idle_until(600000)
    out["idle_10min"] = counters(L)
    rng = random.Random(seed)
    f.beat_ms = None
    f.targets_until(f.next_ms + 20000, sit_fn(rng, SPOT, 0.03))
    before = counters(L)
    f.drop = 3
    f.targets_until(f.next_ms + 5 * 5 * FRAME_MS, sit_fn(rng, SPOT, 0.03))           # 5 batches, the first 3 are lost
    out["dropped_3_batches"] = {k: v - before[k] for k, v in counters(L).items()}
    for name, quiet_s in (("reboot_after_6s", 6), ("reboot_after_20s", 20)):
        before = counters(L)
        f.next_ms += quiet_s * 1000                                                    # nothing for quiet_s ...
        f._ticks(f.next_ms)
        f.reboot("c0ffee%02d" % quiet_s, f.next_ms)                                     # ... then the node is back (a new boot)
        f.idle_until(f.next_ms + 6000)
        f.targets_until(f.next_ms + 10000, sit_fn(rng, SPOT, 0.03))
        out[name] = {k: v - before[k] for k, v in counters(L).items()}
    return out


# ------------------------------------------------------------------ the offline rule experiment
class Tap:
    """Records every detection of a confirmed track that the evaluator sees: ``(t_ms, tid, rx, ry, x, y, speed)`` (and what the
    evaluator's membership test says about the raw and the filtered position), without changing anything."""

    def __init__(self, ze, trace):
        self.ze = ze
        self.trace = trace
        self.orig = ze._detect
        ze._detect = self._detect

    def _detect(self, t, tr):
        ze = self.ze
        zid = next(iter(ze.zones), None)
        z = ze.zones.get(zid)
        raw_in = z is not None and z in ze._zones_at(tr.rx, tr.ry)
        flt_in = z is not None and z in ze._zones_at(tr.x, tr.y)
        self.trace.append((t - DEV_OFF, tr.id, tr.rx, tr.ry, tr.x, tr.y, math.hypot(tr.vx, tr.vy), raw_in, flt_in))
        self.orig(t, tr)

    def close(self):
        self.ze._detect = self.orig


class Rule:
    """A candidate leave rule. ``kind``: ``kn`` (``k`` of the last ``n`` detections outside, raw position), ``flt`` (the filtered
    position, ``k`` of ``n``), ``span`` (the outside detections of one unbroken run span at least ``span_ms``), ``gate`` (an outside
    detection that is more than ``gate_m`` from the previous inside position within one frame is ignored once; else the old rule)."""

    def __init__(self, name, kind="kn", k=1, n=1, span_ms=0, gate_m=0.0):
        self.name, self.kind, self.k, self.n, self.span_ms, self.gate_m = name, kind, k, n, span_ms, gate_m


RULES = (
    Rule("old 1/1"),
    Rule("2 of 3", k=2, n=3),
    Rule("2 of 2", k=2, n=2),
    Rule("3 of 5", k=3, n=5),
    Rule("3 of 3", k=3, n=3),
    Rule("4 of 5", k=4, n=5),
    Rule("4 of 4", k=4, n=4),
    Rule("5 of 5", k=5, n=5),
    Rule("8 of 8", k=8, n=8),
    Rule("10 of 10", k=10, n=10),
    Rule("12 of 12", k=12, n=12),
    Rule("filtered 1/1", "flt"),
    Rule("filtered 2 of 3", "flt", 2, 3),
    Rule("span >= 300 ms", "span", span_ms=300),
    Rule("span >= 500 ms", "span", span_ms=500),
    Rule("span >= 1000 ms", "span", span_ms=1000),
    Rule("gate 0.4 m", "gate", gate_m=0.4),
    Rule("gate 0.5 m", "gate", gate_m=0.5),
)


def replay_rule(trace, rule, pass_speed=DEFAULT_P6.pass_speed_ms, vanish_ms=DEFAULT_P6.vanish_ms):
    """The times (ms) at which the zone clears by the edge rule under ``rule``, for a recorded trace, with the evaluator's enter (3 of
    the last 10 detections of a track inside and counted), vanish (a member without an inside detection for ``vanish_ms`` becomes a hold
    that only a new member ends; the hold's own deadline, 300 s, is beyond every scenario) and clear (no member and no hold) as they are."""
    members = {}                 # tid -> {"out": deque, "ld": last inside detection ms, "prev": (x, y), "gated": bool, "run0": ms}
    rings = {}                   # tid -> deque of counted-inside flags (the last 10 detections)
    hold = False
    occ = False
    clears = []
    for t, tid, rx, ry, fx, fy, speed, raw_in, flt_in in trace:
        for m in [m for m, st in members.items() if t - st["ld"] > vanish_ms]:
            del members[m]
            hold = True
        inside = flt_in if rule.kind == "flt" else raw_in
        st = members.get(tid)
        if st is None:
            ring = rings.setdefault(tid, deque(maxlen=10))
            ring.append(1 if (raw_in and speed < pass_speed) else 0)
            if sum(ring) >= 3:
                members[tid] = {"out": deque(maxlen=max(rule.n, 1)), "ld": t, "prev": (rx, ry), "gated": False, "run0": None}
                del rings[tid]
                hold = False
                occ = True
            continue
        if inside:
            st["out"].append(0)
            st["ld"] = t
            st["prev"] = (rx, ry)
            st["gated"] = False
            st["run0"] = None
            continue
        fire = False
        if rule.kind in ("kn", "flt"):
            st["out"].append(1)
            fire = sum(st["out"]) >= rule.k
        elif rule.kind == "span":
            if st["run0"] is None:
                st["run0"] = t
            fire = t - st["run0"] >= rule.span_ms
        elif rule.kind == "gate":
            jump = math.hypot(rx - st["prev"][0], ry - st["prev"][1])
            if jump > rule.gate_m and not st["gated"]:
                st["gated"] = True                          # ignored once
            else:
                fire = True
        if fire:
            del members[tid]
            if not members and not hold and occ:
                occ = False
                clears.append(t)
    return clears


def experiment(seeds=20, rules=RULES):
    """Every candidate rule against the recorded still-person traces (flicker: clears while seated) and walk-out traces (latency:
    leave time minus the first noise free sample of the path outside the area, mean and maximum over the seeds and the speeds)."""
    still, outs = [], []
    for s in range(1, seeds + 1):
        tr = []
        r = still_jitter(s, trace=tr)
        still.append((tr, r))
        for v in SPEEDS_OUT:
            tr2 = []
            w = walk_out(s, v, trace=tr2)
            outs.append((tr2, w))
    rows = []
    for rule in rules:
        flick = hit = 0
        for tr, r in still:
            n = sum(1 for t in replay_rule(tr, rule) if t < r["t_sit1_ms"])
            flick += n
            hit += 1 if n else 0
        lat = {v: [] for v in SPEEDS_OUT}
        miss = 0
        for tr, w in outs:
            cl = [t for t in replay_rule(tr, rule) if t >= w["t_go_ms"]]
            if not cl or w["t_cross_ms"] is None:
                miss += 1
                continue
            lat[w["speed"]].append((cl[0] - w["t_cross_ms"]) / 1000.0)
        allv = [x for v in lat.values() for x in v]
        rows.append({"rule": rule.name, "flicker_leaves": flick, "seeds_with_flicker": hit, "seeds": seeds,
                     "latency_mean_s": round(sum(allv) / len(allv), 2) if allv else None,
                     "latency_max_s": round(max(allv), 2) if allv else None,
                     "latency_by_speed": {str(v): round(sum(x) / len(x), 2) for v, x in lat.items() if x}, "no_leave": miss})
    return rows


# ------------------------------------------------------------------ the scenarios as checks
PASS, FAIL, REPORTED = "PASS", "FAIL", "REPORTED"
LATENCY_INCREASE_MAX_S = 1.1     # 0.7.4: the added leave latency we accept (10 of 10: 0.9 to 1.0 s at 10 Hz, 12 of 12: 1.1 to 1.2 s); 0.7.3 gated 0.5 s for 3 of 3
OLD_LEAVE = dataclasses.replace(DEFAULT_P6, leave_k=1, leave_n=1)
MARK_PRESSES_S = (30, 65, 90)
GHOST_SECONDS = (30, 60, 120, 280)
PASS_NOISES = (0.05, 0.12)


def _pct(v, q):
    v = sorted(v)
    return v[min(len(v) - 1, int(math.ceil(q * len(v))) - 1)]


def check_still_jitter(seeds, p6=DEFAULT_P6) -> dict:
    runs = [still_jitter(s, p6) for s in range(1, seeds + 1)]
    ok = all(r["enters_seated"] == 1 and r["leaves_seated"] == 0 and r["leaves_after"] == 1 and r["off_s"] == 0.0
             and r["leave_via"][0] in ("edge", "hold_expired") for r in runs)
    return {"id": "P6-F1", "name": "still_jitter", "status": PASS if ok else FAIL, "seeds": seeds,
            "enters_while_seated_total": sum(r["enters_seated"] for r in runs),
            "leaves_while_seated_total": sum(r["leaves_seated"] for r in runs),
            "seeds_with_a_leave_while_seated": sum(1 for r in runs if r["leaves_seated"]),
            "leave_after_the_walk_out": sorted({v for r in runs for v in r["leave_via"]}),
            "mean_off_s": round(sum(r["off_s"] for r in runs) / seeds, 2),
            "mean_transitions_first_25s": round(sum(r["transitions_25s"] for r in runs) / seeds, 2),
            "mean_dropouts": round(sum(r["dropouts"] for r in runs) / seeds, 1),
            "gate": "per seed: 1 enter, 0 leaves while seated, 1 leave after the walk-out starts (edge or hold), no time unoccupied"}


def check_walk_out(seeds, p6=DEFAULT_P6) -> dict:
    rows, worst = {}, 0.0
    for v in SPEEDS_OUT:
        new = [walk_out(s, v, p6=p6) for s in range(1, seeds + 1)]
        old = [walk_out(s, v, p6=OLD_LEAVE) for s in range(1, seeds + 1)]
        lat = [r["latency_s"] for r in new if r["latency_s"] is not None]
        inc = [n["latency_s"] - o["latency_s"] for n, o in zip(new, old) if n["latency_s"] is not None and o["latency_s"] is not None]
        miss = sum(1 for r in new if r["latency_s"] is None)
        rows[str(v)] = {"latency_mean_s": round(sum(lat) / len(lat), 2) if lat else None,
                        "latency_p95_s": _pct(lat, 0.95) if lat else None, "latency_max_s": max(lat) if lat else None,
                        "increase_over_old_mean_s": round(sum(inc) / len(inc), 2) if inc else None,
                        "increase_max_s": round(max(inc), 2) if inc else None, "no_leave": miss,
                        "via": sorted({r["via"] for r in new if r["via"]})}
        worst = max(worst, (sum(inc) / len(inc)) if inc else 0.0, 99.0 if miss else 0.0)
    return {"id": "P6-F2", "name": "walk_out", "status": PASS if worst <= LATENCY_INCREASE_MAX_S else FAIL, "seeds": seeds,
            "by_speed_m_s": rows,
            "gate": "mean increase over the old rule <= %.1f s, a leave in every run (latency: from the first noise free sample of "
                    "the true path outside the area to the leave event; noise %.2f m)" % (LATENCY_INCREASE_MAX_S, WALK_NOISE_M)}


def check_walk_past(seeds, p6=DEFAULT_P6) -> dict:
    out = {}
    for noise in PASS_NOISES:
        for v in PASS_SPEEDS:
            for off in PASS_OFFSETS_M:
                on = sum(1 for s in range(1, seeds + 1) if walk_past(s, v, off, noise, p6)["on"])
                out["noise %.2f speed %.1f offset %.1f" % (noise, v, off)] = "%d/%d" % (on, seeds)
    return {"id": "P6-F3", "name": "walk_past", "status": REPORTED, "seeds": seeds, "zone_turned_on": out,
            "note": "offset 0: straight through the spot; 0.3, 0.6: that far outside the zone area edge; the evaluator ignores a track "
                    "whose filtered speed is >= 0.8 m/s in a dwell, bed or manual zone"}


def check_mark_nobody(seeds, p6=DEFAULT_P6) -> dict:
    """A person sits 60 s and leaves; the press comes ``after`` s after its last detection. 'walks out': it walks 3 m away and is gone (a
    stay that ends by a walk is no pending stay: the learner has committed it); 'lost': the radar just stops reporting it (a still person
    the radar lost: the pending stay of the 0.7.1 grace)."""
    rows = {}
    for label, prof, vanish in (("person 3 cm, walks out", None, False), ("person 3 cm, lost", None, True),
                                ("person real model, lost", REAL_STILL, True)):
        for after in MARK_PRESSES_S:
            res = [mark_person(s, after, prof, vanish=vanish, p6=p6) for s in range(1, seeds + 1)]
            reasons = {}
            for r in res:
                if not r["ok"]:
                    reasons[r["reason"]] = reasons.get(r["reason"], 0) + 1
            rows["%s, press +%d s" % (label, after)] = {"accepted": "%d/%d" % (sum(1 for r in res if r["ok"]), seeds), "refused": reasons}
    ghost = {}
    for g in GHOST_SECONDS:
        res = [mark_ghost(s, g, 40, p6=p6) for s in range(1, seeds + 1)]
        ghost["ghost 1 cm for %d s, press at +40 s" % g] = {
            "accepted": "%d/%d" % (sum(1 for r in res if r["ok"]), seeds), "refused": sorted({str(r["reason"]) for r in res if not r["ok"]})}
    for j in (0.03, 0.12):
        res = [mark_ghost(s, 120, 40, jitter_m=j, p6=p6) for s in range(1, seeds + 1)]
        ghost["ghost %d cm for 120 s, press at +40 s" % round(j * 100)] = {
            "accepted": "%d/%d" % (sum(1 for r in res if r["ok"]), seeds), "refused": sorted({str(r["reason"]) for r in res if not r["ok"]})}
    res = [mark_ghost(s, 280, 330, p6=p6) for s in range(1, seeds + 1)]
    ghost["ghost 1 cm for 280 s, press at +330 s (50 s after it ended)"] = {
        "accepted": "%d/%d" % (sum(1 for r in res if r["ok"]), seeds), "refused": sorted({str(r["reason"]) for r in res if not r["ok"]})}

    def n_ok(key):
        return int(rows[key]["accepted"].split("/")[0])
    ok = all(n_ok("person 3 cm, lost, press +%d s" % a) == (seeds if a == 30 else 0) for a in MARK_PRESSES_S)         and all(n_ok("person real model, lost, press +%d s" % a) == 0 for a in (65, 90))         and all(n_ok("person 3 cm, walks out, press +%d s" % a) == 0 for a in MARK_PRESSES_S)
    return {"id": "P6-F4", "name": "mark_nobody", "status": PASS if ok else FAIL, "seeds": seeds, "person": rows, "ghost": ghost,
            "gate": "nobody there: a press 65 s and 90 s after the last detection of a person is no_stay (at +30 s a lost still person is "
                    "accepted, mark_grace_s = 60; a person who walked out gives no_stay at once); the ghost rows are only reported"}


def check_outage(seeds=1, p6=DEFAULT_P6) -> dict:
    o = outage()
    idle, drop = o["idle_10min"], o["dropped_3_batches"]
    ok = (idle["frames_lost"] == 0 and idle["seq_gaps"] == 0 and idle["batches"] == 120
          and drop["seq_gaps"] == 1 and drop["frames_lost"] == 15
          and all(o[k]["boots"] == 1 and o[k]["seq_gaps"] == 0 and o[k]["frames_lost"] == 0 and o[k]["bad_seq"] == 0
                  for k in ("reboot_after_6s", "reboot_after_20s")))
    return {"id": "P6-F5", "name": "outage", "status": PASS if ok else FAIL, "counters": o,
            "gate": "idle stream (a batch every 5 s, 10 min): frames_lost 0, seq_gaps 0; 3 dropped batches of 5 frames: seq_gaps +1, "
                    "frames_lost +15; a reboot: boots +1, no gap, no bad_seq"}


SCENARIOS = {"still_jitter": check_still_jitter, "walk_out": check_walk_out, "walk_past": check_walk_past,
             "mark_nobody": check_mark_nobody, "outage": check_outage}


def render(rows) -> list:
    out = []
    for r in rows:
        out.append("%s %-12s %s" % (r["id"], r["name"], r["status"]))
        for k, v in r.items():
            if k in ("id", "name", "status"):
                continue
            if isinstance(v, dict):
                out.append("    %s:" % k)
                for k2, v2 in v.items():
                    out.append("        %s: %s" % (k2, v2))
            else:
                out.append("    %s: %s" % (k, v))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--seeds", type=int, default=20)
    ap.add_argument("--only", default=None, help="comma-separated scenario names: " + ", ".join(SCENARIOS))
    ap.add_argument("--json", default=None, help="write the rows to this file")
    ap.add_argument("--leave-k", type=int, default=None, help="P6Params.leave_k (default: the add-on's)")
    ap.add_argument("--leave-n", type=int, default=None, help="P6Params.leave_n (1 and 1 = the 0.7.2 rule)")
    ap.add_argument("--experiment", action="store_true", help="the offline table of the candidate leave rules")
    a = ap.parse_args(argv)
    p6 = DEFAULT_P6
    if a.leave_k is not None or a.leave_n is not None:
        p6 = dataclasses.replace(DEFAULT_P6, leave_k=a.leave_k or DEFAULT_P6.leave_k, leave_n=a.leave_n or DEFAULT_P6.leave_n)
    if a.experiment:
        for r in experiment(a.seeds):
            print(r)
        return 0
    names = a.only.split(",") if a.only else list(SCENARIOS)
    rows = [SCENARIOS[n](a.seeds, p6) for n in names]
    print("leave rule: %d of the last %d" % (p6.leave_k, p6.leave_n))
    print("\n".join(render(rows)))
    if a.json:
        Path(a.json).write_text(json.dumps(rows, indent=1) + "\n", newline="\n")
    return 1 if any(r["status"] == FAIL for r in rows) else 0


if __name__ == "__main__":
    sys.exit(main())
