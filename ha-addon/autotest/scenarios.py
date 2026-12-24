"""Scripted persons and the expected outcome, as data. Pure: no MQTT, no clock, no I/O.

A ``Scenario`` says who is where at which second (``people``: piecewise-linear paths with a detection model each, ``ghosts``:
fixed detections without a person), which presses of 'Mark spot here' and which node-level actions (reboot, offline) happen, and
what the zone entity is expected to do (``expect``: a list of dicts, kind and numbers). All times are seconds from the start of
the scenario. Positions are metres in the radar's frame (x to the side, y forward), as in the learner.

The detection models are the point of the field report (still person detected intermittently by the real radar):

* ``PERFECT``: a target every frame, 2 cm noise, no dropouts (also for a still person);
* ``intermittent(...)``: while the person is still, runs of detections alternate with runs of nothing (exponential run lengths,
  defaults 6 s on, 5 s off, at least 1.5 s off), 3 cm jitter and now and then an outlier 0.3 to 0.8 m away; a moving person is
  detected almost every frame.

Expectation kinds (evaluated by ``sim_test.evaluate``): ``zone_on`` (turns ON within ``max_s`` of ``t0``), ``zone_stays_on``
(no OFF between ``t_from`` and ``t_to``: ``max_flicker`` OFF edges allowed), ``zone_off`` (OFF within ``clear_delay`` +
``extra_s`` of ``t0``), ``zone_stays_off``, ``zone_unavailable_and_back`` and ``no_zone_event`` (reboot), ``mark`` (a press has
the result ``result``).
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import Callable, Optional

SPOT = (0.4, 2.6)               # where the simulated person sits (m)
ENTRY = (-1.6, 0.9)             # where the simulated person comes in and leaves (m)
WALK_MPS = 0.9
STILL_MPS = 0.12                # below this the person counts as still for the detection model


# ---------------------------------------------------------------- detection models
@dataclass(frozen=True)
class Model:
    name: str
    noise_m: float = 0.02               # Gaussian noise per axis of a detection of a still person
    moving_noise_m: float = 0.02
    p_miss_moving: float = 0.02         # frames without a target while the person moves
    intermittent: bool = False          # a still person is detected in runs
    on_mean_s: float = 6.0
    off_mean_s: float = 5.0
    off_min_s: float = 1.5
    outlier_p: float = 0.0              # share of the detected still frames that jump 0.3-0.8 m
    jitter_m: float = 0.0               # additional jitter of a still detection (intermittent model)


PERFECT = Model("perfect")
FIELD = Model("intermittent", noise_m=0.03, intermittent=True, outlier_p=0.04, jitter_m=0.03, p_miss_moving=0.03)


def intermittent(on_mean_s: float = 6.0, off_mean_s: float = 5.0, **kw) -> Model:
    base = dict(name="intermittent", noise_m=0.03, intermittent=True, outlier_p=0.04, jitter_m=0.03, p_miss_moving=0.03,
                on_mean_s=on_mean_s, off_mean_s=off_mean_s)
    base.update(kw)
    return Model(**base)


def model_named(name: str) -> Model:
    if name == "perfect":
        return PERFECT
    if name in ("intermittent", "field"):
        return FIELD
    raise ValueError("unknown detection model %r (perfect, intermittent)" % name)


class Detector:
    """The state of one model for one person: call ``sample`` once per frame, in time order."""

    def __init__(self, model: Model, rng: random.Random) -> None:
        self.m = model
        self.rng = rng
        self._on: Optional[bool] = None
        self._until = 0.0

    def _run(self, t: float) -> bool:
        m = self.m
        if self._on is None or t >= self._until:
            on = True if self._on is None else not self._on
            mean = m.on_mean_s if on else m.off_mean_s
            length = self.rng.expovariate(1.0 / mean)
            if not on:
                length = max(m.off_min_s, length)
            self._on, self._until = on, t + max(0.5, length)
        return self._on

    def sample(self, t: float, xy: tuple, speed: float) -> Optional[tuple]:
        m, r = self.m, self.rng
        if speed > STILL_MPS:
            if r.random() < m.p_miss_moving:
                return None
            return xy[0] + r.gauss(0, m.moving_noise_m), xy[1] + r.gauss(0, m.moving_noise_m)
        if m.intermittent:
            if not self._run(t):
                return None
            x = xy[0] + r.gauss(0, m.noise_m) + r.gauss(0, m.jitter_m)
            y = xy[1] + r.gauss(0, m.noise_m) + r.gauss(0, m.jitter_m)
            if r.random() < m.outlier_p:
                ang, d = r.uniform(0, 2 * math.pi), r.uniform(0.3, 0.8)
                x, y = x + d * math.cos(ang), y + d * math.sin(ang)
            return x, y
        return xy[0] + r.gauss(0, m.noise_m), xy[1] + r.gauss(0, m.noise_m)


# ---------------------------------------------------------------- people and the scenario
@dataclass
class Person:
    """``path``: (t, x, y) waypoints, linear between them; present from the first to the last (absent before and after)."""
    path: list
    model: Model = PERFECT
    present_p2: bool = True             # does the LD2412 (``p2``) see this person while present
    detect_until: Optional[float] = None    # the LD2454 stops detecting at this time although the person is still there

    def position(self, t: float) -> Optional[tuple]:
        p = self.path
        if not p or t < p[0][0] or t > p[-1][0]:
            return None
        for (t0, x0, y0), (t1, x1, y1) in zip(p, p[1:]):
            if t0 <= t <= t1:
                f = 0.0 if t1 == t0 else (t - t0) / (t1 - t0)
                return x0 + (x1 - x0) * f, y0 + (y1 - y0) * f
        return p[-1][1], p[-1][2]

    def detected_position(self, t: float) -> Optional[tuple]:
        if self.detect_until is not None and t > self.detect_until:
            return None
        return self.position(t)

    def speed(self, t: float) -> float:
        a, b = self.position(t), self.position(t + 0.5)
        if a is None:
            return 0.0
        if b is None:
            b = self.position(t - 0.5)
            if b is None:
                return 0.0
        return math.hypot(b[0] - a[0], b[1] - a[1]) / 0.5


@dataclass
class Scenario:
    name: str
    duration_s: float
    people: list = field(default_factory=list)
    ghosts: list = field(default_factory=list)          # [(x, y)] fixed detections with 1 cm jitter
    presses: list = field(default_factory=list)         # [(t, tag)] presses of 'Mark spot here'
    node_actions: list = field(default_factory=list)    # [(t, action, args)]: "offline", "online", "reboot"
    expect: list = field(default_factory=list)          # dicts, see the module docstring
    truth: dict = field(default_factory=dict)           # t_arrive, t_leave, ... for the report
    needs_zone: bool = True

    def present(self, t: float) -> bool:
        return any(p.position(t) is not None and p.present_p2 for p in self.people)   # true presence, not detection


def _walk(points_xy: list, t0: float, speed: float = WALK_MPS) -> list:
    """Waypoints (t, x, y) through ``points_xy`` from ``t0`` at ``speed``; returns the list."""
    out = [(t0, points_xy[0][0], points_xy[0][1])]
    t = t0
    for a, b in zip(points_xy, points_xy[1:]):
        t += math.hypot(b[0] - a[0], b[1] - a[1]) / speed
        out.append((t, b[0], b[1]))
    return out


# ---------------------------------------------------------------- the scenarios
def empty_room(seconds: float = 30.0) -> Scenario:
    return Scenario("empty_room", seconds, needs_zone=False,
                    expect=[{"id": "stays_off", "kind": "zone_stays_off", "t_from": 0.0, "t_to": seconds}])


def sit(spot=SPOT, seconds: float = 60.0, model: Model = PERFECT, start_s: float = 3.0, entry=ENTRY,
        walk_in: bool = True, max_flicker: int = 0, enter_max_s: float = 4.0) -> Scenario:
    """A person walks in (or is already there), sits at ``spot`` for ``seconds`` and stays. The zone must turn ON within
    ``enter_max_s`` of the arrival and stay ON (``max_flicker`` OFF edges allowed) until the end."""
    if walk_in:
        path = _walk([entry, spot], start_s)
        t_arrive = path[-1][0]
    else:
        path = [(start_s, spot[0], spot[1])]
        t_arrive = start_s
    t_end = t_arrive + seconds
    path.append((t_end, spot[0], spot[1]))
    return Scenario(
        "sit_" + model.name, t_end + 3.0, people=[Person(path, model)],
        truth={"t_arrive": t_arrive, "t_end": t_end, "spot": spot, "model": model.name},
        expect=[{"id": "enter_latency", "kind": "zone_on", "t0": t_arrive, "max_s": enter_max_s},
                {"id": "occupancy_while_seated", "kind": "zone_stays_on", "t_from": t_arrive + enter_max_s, "t_to": t_end,
                 "max_flicker": max_flicker, "warn_only": model is not PERFECT}])


def leave(spot=SPOT, seated_s: float = 25.0, model: Model = PERFECT, entry=ENTRY, extra_s: float = 8.0,
          start_s: float = 3.0) -> Scenario:
    """Sits ``seated_s`` and walks out to the entry point and away. The zone must be OFF within the clear delay plus
    ``extra_s`` of the moment the person started to walk (the delay is read from the zone's own topic at run time)."""
    walk_in = _walk([entry, spot], start_s)
    t_arrive = walk_in[-1][0]
    t_up = t_arrive + seated_s
    out = _walk([spot, entry], t_up)
    path = walk_in + [(t_up, spot[0], spot[1])] + out[1:]
    t_gone = out[-1][0]
    return Scenario(
        "leave_" + model.name, t_gone + 3.0, people=[Person(path, model)],
        truth={"t_arrive": t_arrive, "t_leave": t_up, "t_gone": t_gone, "spot": spot},
        expect=[{"id": "enter_latency", "kind": "zone_on", "t0": t_arrive, "max_s": 4.0},
                {"id": "leave_latency", "kind": "zone_off", "t0": t_up, "extra_s": extra_s + (t_gone - t_up)}])


def vanish(spot=SPOT, seated_s: float = 25.0, model: Model = PERFECT, entry=ENTRY, extra_s: float = 6.0,
           start_s: float = 3.0) -> Scenario:
    """Sits ``seated_s`` and is gone at once (the radar loses the target inside the zone; the LD2412 sees nobody either). The
    zone must clear after the clear delay: not earlier than 2 s before it, not later than ``extra_s`` after it."""
    walk_in = _walk([entry, spot], start_s)
    t_arrive = walk_in[-1][0]
    t_up = t_arrive + seated_s
    path = walk_in + [(t_up, spot[0], spot[1])]
    return Scenario(
        "vanish_" + model.name, t_up + 3.0, people=[Person(path, model)],
        truth={"t_arrive": t_arrive, "t_last_detection": t_up, "spot": spot},
        expect=[{"id": "enter_latency", "kind": "zone_on", "t0": t_arrive, "max_s": 4.0},
                {"id": "clear_after_vanish", "kind": "zone_off", "t0": t_up, "extra_s": extra_s, "min_before_cd_s": 2.0}])


def lost_still(spot=SPOT, seated_s: float = 25.0, lost_s: float = 40.0, entry=ENTRY, start_s: float = 3.0) -> Scenario:
    """Sits ``seated_s``, then the LD2454 stops detecting although the person stays (the LD2412 keeps showing presence). What
    the zone does is measured (time ON during the lost period); no pass or fail, it is a design choice."""
    walk_in = _walk([entry, spot], start_s)
    t_arrive = walk_in[-1][0]
    t_up = t_arrive + seated_s
    path = walk_in + [(t_up + lost_s, spot[0], spot[1])]
    return Scenario(
        "lost_still", t_up + lost_s + 3.0, people=[Person(path, PERFECT, detect_until=t_up)],
        truth={"t_arrive": t_arrive, "t_last_detection": t_up, "lost_s": lost_s},
        expect=[{"id": "enter_latency", "kind": "zone_on", "t0": t_arrive, "max_s": 4.0},
                {"id": "time_on_while_lost", "kind": "measure_on_time", "t_from": t_up, "t_to": t_up + lost_s}])


def walk_through(spot=SPOT, speed: float = WALK_MPS, entry=ENTRY, model: Model = PERFECT, start_s: float = 3.0) -> Scenario:
    """Walks through the spot along a line and out on the other side. What the zone does for a passer-by is a design choice,
    so only the clear is checked (OFF within clear delay + ``extra_s`` of the exit) and the time ON is measured."""
    ex = (2 * spot[0] - entry[0], 2 * spot[1] - entry[1])
    ex = (max(-2.4, min(2.4, ex[0])), max(0.4, min(5.0, ex[1])))
    path = _walk([entry, spot, ex], start_s, speed)
    t_at = path[1][0]
    t_out = path[-1][0]
    return Scenario(
        "walk_through", t_out + 3.0, people=[Person(path, model)],
        truth={"t_at_spot": t_at, "t_exit": t_out, "speed": speed},
        expect=[{"id": "clear_after_pass", "kind": "zone_off", "t0": t_out, "extra_s": 8.0},
                {"id": "time_on_while_passing", "kind": "measure_on_time", "t_from": 0.0, "t_to": t_out + 3.0}])


def walk_past(spot=SPOT, speed: float = WALK_MPS, lateral_m: float = 1.3, start_s: float = 3.0, length_m: float = 3.0,
              model: Model = PERFECT) -> Scenario:
    """Walks along a line parallel to the y axis at ``lateral_m`` beside the spot. At 1.0 m or more (the zone radius is
    0.4 m plus a margin of 0.25 m) the zone must stay OFF; closer is measured only."""
    x = spot[0] + lateral_m if spot[0] + lateral_m <= 2.3 else spot[0] - lateral_m
    y0 = max(0.5, spot[1] - length_m / 2)
    path = _walk([(x, y0), (x, y0 + length_m)], start_s, speed)
    t_out = path[-1][0]
    exp = ([{"id": "stays_off_beside", "kind": "zone_stays_off", "t_from": 0.0, "t_to": t_out + 3.0}]
           if lateral_m >= 1.0 else
           [{"id": "time_on_beside", "kind": "measure_on_time", "t_from": 0.0, "t_to": t_out + 3.0}])
    return Scenario("walk_past", t_out + 3.0, people=[Person(path, model)],
                    truth={"lateral_m": lateral_m, "speed": speed, "t_exit": t_out}, expect=exp)


def static_ghost(point=(-1.2, 3.5), seconds: float = 40.0) -> Scenario:
    """A fixed detection with 1 cm jitter and nobody there (a reflection). It is far from the spot, so the zone must stay OFF.
    A press while it is shown is recorded as INFO, not judged: the learner accepts it (a live static track is counted as a stay,
    a candidate cause of the V2 defect of the field report). The owner decided on 2026-11-30 to leave the Mark rule as it is,
    so this is a KNOWN LIMIT and not a failure; the test zone the press creates is removed again."""
    return Scenario("static_ghost", seconds, ghosts=[point],
                    presses=[(seconds - 8.0, "press_with_ghost")],
                    truth={"point": point},
                    expect=[{"id": "zone_stays_off", "kind": "zone_stays_off", "t_from": 0.0, "t_to": seconds},
                            {"id": "press_with_static_ghost", "kind": "mark_info", "tag": "press_with_ghost"}])


def node_reboot(down_s: float = 12.0, lead_s: float = 25.0, spot=SPOT, model: Model = PERFECT) -> Scenario:
    """The person sits; the node drops off (will 'offline'), comes back with a new boot id and its seq restarted. The zone
    entity goes unavailable and returns, and no enter/leave event is sent for it."""
    t_down = 3.0 + lead_s
    t_up = t_down + down_s
    walk_in = _walk([ENTRY, spot], 3.0)
    t_arrive = walk_in[-1][0]
    t_end = t_up + 45.0
    path = walk_in + [(t_end, spot[0], spot[1])]
    return Scenario(
        "node_reboot", t_end, people=[Person(path, model)],
        node_actions=[(t_down, "offline", {}), (t_up, "reboot", {})],
        truth={"t_arrive": t_arrive, "t_down": t_down, "t_up": t_up},
        expect=[{"id": "enter_latency", "kind": "zone_on", "t0": t_arrive, "max_s": 4.0},
                {"id": "unavailable_and_back", "kind": "zone_unavailable_and_back", "t_down": t_down, "t_up": t_up,
                 "back_max_s": 40.0},
                {"id": "no_event_on_reboot", "kind": "no_zone_event", "t_from": t_down - 1.0, "t_to": t_up + 40.0}])


def mark_series_idle(seconds: float = 15.0) -> Scenario:
    """Nobody for ``seconds``, then a press: V-series 'no_stay'."""
    return Scenario("mark_no_one", seconds + 2.0, needs_zone=False, presses=[(seconds, "nobody")],
                    expect=[{"id": "mark_no_stay", "kind": "mark", "tag": "nobody", "result": "failed", "reason": "no_stay"}])


def mark_after_sitting(spot=SPOT, seated_s: float = 30.0, model: Model = PERFECT, entry=ENTRY) -> Scenario:
    """A person walks in and sits ``seated_s`` (still there); the press at the end creates the zone."""
    path = _walk([entry, spot], 3.0)
    t_arrive = path[-1][0]
    t_end = t_arrive + seated_s
    path.append((t_end, spot[0], spot[1]))
    return Scenario("mark_sitting", t_end + 4.0, people=[Person(path, model)], needs_zone=False,
                    presses=[(t_end + 1.0, "sitting")], truth={"t_arrive": t_arrive, "t_end": t_end, "spot": spot},
                    expect=[{"id": "mark_ok_sitting", "kind": "mark", "tag": "sitting", "result": "ok", "reason": None}])


def mark_after_leaving(spot=SPOT, seated_s: float = 30.0, wait_s: float = 20.0, model: Model = PERFECT, entry=ENTRY,
                       expect_ok: bool = True, tag: str = "after_leaving", mode: str = "vanish") -> Scenario:
    """Sits ``seated_s``, then is gone, and the press comes ``wait_s`` later. ``mode``: ``vanish`` (the detections just stop:
    the radar lost the person, 0.7.1's case: a pending stay), ``walk`` (the person walks out of the room: the stay ends as
    'moving' and is committed; whether a press then counts is measured, not judged)."""
    path = _walk([entry, spot], 3.0)
    t_arrive = path[-1][0]
    t_up = t_arrive + seated_s
    path.append((t_up, spot[0], spot[1]))
    t_gone = t_up
    if mode == "walk":
        out = _walk([spot, entry], t_up)
        path += out[1:]
        t_gone = out[-1][0]
    t_press = t_gone + wait_s
    if mode == "walk":
        exp = {"id": "mark_" + tag, "kind": "mark_info", "tag": tag}
    elif expect_ok:
        exp = {"id": "mark_" + tag, "kind": "mark", "tag": tag, "result": "ok", "reason": None}
    else:
        exp = {"id": "mark_" + tag, "kind": "mark", "tag": tag, "result": "failed", "reason": "no_stay"}
    return Scenario("mark_" + tag, t_press + 4.0, people=[Person(path, model)], needs_zone=False,
                    presses=[(t_press, tag)], truth={"t_arrive": t_arrive, "t_gone": t_gone, "t_press": t_press, "spot": spot},
                    expect=[exp])


def mark_double(spot=SPOT, seated_s: float = 30.0, gap_s: float = 4.0, entry=ENTRY) -> Scenario:
    """Two presses ``gap_s`` apart while the person sits: the first is accepted, the second is 'too_soon'."""
    path = _walk([entry, spot], 3.0)
    t_arrive = path[-1][0]
    t_end = t_arrive + seated_s
    path.append((t_end + gap_s + 3.0, spot[0], spot[1]))
    t1 = t_end
    return Scenario("mark_double", t_end + gap_s + 6.0, people=[Person(path, PERFECT)], needs_zone=False,
                    presses=[(t1, "first"), (t1 + gap_s, "second")], truth={"t_arrive": t_arrive, "spot": spot},
                    expect=[{"id": "mark_first_ok", "kind": "mark", "tag": "first", "result": "ok", "reason": None},
                            {"id": "mark_second_too_soon", "kind": "mark", "tag": "second", "result": "failed",
                             "reason": "too_soon"}])


SCENARIOS: dict = {
    "empty_room": empty_room, "sit": sit, "leave": leave, "walk_through": walk_through, "walk_past": walk_past,
    "static_ghost": static_ghost, "vanish": vanish, "lost_still": lost_still, "node_reboot": node_reboot, "mark_no_one": mark_series_idle,
    "mark_sitting": mark_after_sitting, "mark_after_leaving": mark_after_leaving, "mark_double": mark_double,
}
