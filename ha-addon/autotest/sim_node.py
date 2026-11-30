"""A simulated LED matrix node: publishes the node's topics and radar frames in the real format, in real time.

    python sim_node.py --list
    python sim_node.py --dry-run --scenario sit --model perfect            # offline: parse_frames + the real add-on service
    python sim_node.py --scenario sit --model intermittent --seconds 60    # live: publishes under the SIM prefix only

Live use needs RZL_MQTT_HOST (and the other RZL_MQTT_* variables) in your shell and the add-on option ``node_prefix`` set to the
sim prefix (see README.md). The script never publishes under the real node's prefix ``led_matrix_node``.

What it publishes (read from firmware src/mqtt_manager.cpp, include/radar_constants.h and the add-on's topics.py):

* ``<p>/sensors/status``  ``online`` retained (the will is ``offline``); ``<p>/sensors/state`` JSON with ``lux`` every 10 s;
* retained radar states: ``schedule/state`` "0", ``night_start/state``, ``night_end/state``, ``power/state``, ``powered`` ON,
  ``observing`` ON, ``state`` "on", ``state/attr`` JSON, ``presence``; it echoes the node commands ``schedule``, ``night_start``,
  ``night_end`` on their ``/state`` topics like the firmware;
* ``<p>/radar/ld2454/frames`` (not retained): the P1 batch JSON, written by the add-on's own port of the firmware batcher
  (``replay.batcher.Batcher`` + ``format_frames``, so a batch closes exactly as on the node: at most 20 listed frames, one batch
  at the latest every 5 s when idle, about every 0.5 s while targets are listed). Frames come at 10 Hz; ``pw`` 3, ``sm`` "A",
  ``mt`` 1, ``p2`` = the LD2412 presence output (1 while a simulated person is in the room).
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path
from typing import Callable, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))      # python -I drops the script folder from sys.path
import common
from common import REAL_PREFIX, SIM_PREFIX, Bus
import scenarios as sc

FRAME_MS = 100
STEP_S = 0.05                       # the pacing of the driver loop (the node's MqttTask runs every 40 ms)
SENSORS_PERIOD_S = 10.0
WARMUP_FIRST_FRAME_MS = 3000        # after a reboot: frames start 3 s after the boot ...
WARMUP_OBSERVE_MS = 12000           # ... with pw 0 and observing (pw 3) from 12 s (LD2412_STATIC_WARMUP_MS)
BOOT_UPTIME_MS = 60_000             # the node's uptime when the simulation starts


class ScenarioSource:
    """Turns a ``Scenario`` into the targets of each frame (``frame(t_s)`` -> ((slot, x_mm, y_mm, v_cms), ...)).

    ``t_s`` is the scenario time of the frame. One detector (with its own seeded random stream) per person, so a run is
    reproducible; ``frame`` must be called with increasing times."""

    def __init__(self, scenario: Optional[sc.Scenario], seed: int = 1) -> None:
        self.sc = scenario
        self.dets = []
        self.rng = random.Random(seed * 7919 + 17)
        if scenario is not None:
            self.dets = [sc.Detector(p.model, random.Random(seed * 1009 + i)) for i, p in enumerate(scenario.people)]

    def present(self, t_s: float) -> bool:
        return self.sc is not None and self.sc.present(t_s)

    def frame(self, t_s: float) -> tuple:
        s = self.sc
        if s is None:
            return ()
        out = []
        for person, det in zip(s.people, self.dets):
            xy = person.detected_position(t_s)
            if xy is None:
                continue
            hit = det.sample(t_s, xy, person.speed(t_s))
            if hit is None:
                continue
            nxt = person.position(t_s + 0.1) or xy
            v = (_r(nxt) - _r(xy)) * 1000.0                          # radial cm/s, as the generator of the replay suite
            out.append((hit[0], hit[1], v))
        for gx, gy in s.ghosts:
            out.append((gx + self.rng.gauss(0, 0.01), gy + self.rng.gauss(0, 0.01), 0.0))
        res = []
        for slot, (x, y, v) in enumerate(out[:3]):
            xm, ym = int(round(x * 1000.0)), int(round(y * 1000.0))
            if xm == 0 and ym == 0:
                ym = 1
            res.append((slot, xm, ym, int(round(v))))
        return tuple(res)


def _r(xy) -> float:
    return (xy[0] ** 2 + xy[1] ** 2) ** 0.5


class SimNode:
    """The node: ``announce``, then call ``step`` often (every ~50 ms). ``set_scenario`` starts a scenario at the bus time now."""

    def __init__(self, bus: Bus, prefix: str = SIM_PREFIX, seed: int = 1, boot_id: Optional[str] = None,
                 on_payload: Optional[Callable] = None, allow_any_prefix: bool = False) -> None:
        if prefix == REAL_PREFIX or prefix.startswith(REAL_PREFIX + "/"):
            raise ValueError("refusing to publish under the real node's prefix %r" % REAL_PREFIX)
        if not allow_any_prefix and "sim" not in prefix:
            raise ValueError("the sim prefix must contain 'sim' (got %r); pass allow_any_prefix to override" % prefix)
        from replay.batcher import Batcher                           # the add-on's port of the firmware batcher
        self._Batcher = Batcher
        self.bus = bus
        self.prefix = prefix
        self.topics = common.build_topics(prefix)
        self.rng = random.Random(seed)
        self.seed = seed
        self.on_payload = on_payload
        self.published = 0
        self.boots = 0
        self.source = ScenarioSource(None)
        self.scenario_t0 = 0.0
        self.online = False
        self.sched = False
        self.night_start = "00:00:00"
        self.night_end = "06:00:00"
        self._next_sensors = 0.0
        self.boot(boot_id)

    # ------------------------------------------------------------ boot and shutdown
    def _new_boot_id(self) -> str:
        return "%08x" % self.rng.getrandbits(32)

    def boot(self, boot_id: Optional[str] = None, uptime_ms: int = BOOT_UPTIME_MS, warmup: bool = False) -> None:
        """A (re)boot: new boot id, device time restarted, seq restarted at 0. ``warmup``: the radar comes up the way it does
        after a power-up (frames from +3 s with pw 0, observing from +12 s)."""
        self.boots += 1
        old = getattr(self, "boot_id", None)
        self.boot_id = boot_id or self._new_boot_id()
        while self.boot_id == old:
            self.boot_id = self._new_boot_id()
        self.t0 = self.bus.now() - uptime_ms / 1000.0                # device ms = (bus time - t0) * 1000
        self.batcher = self._Batcher(start_ms=uptime_ms)
        self.seq = 0
        self.warmup = warmup
        self.boot_ms = uptime_ms
        self.next_frame_ms = uptime_ms + (WARMUP_FIRST_FRAME_MS if warmup else 0)
        self.next_frame_ms = ((self.next_frame_ms + FRAME_MS - 1) // FRAME_MS) * FRAME_MS

    def dev_ms(self) -> int:
        return int((self.bus.now() - self.t0) * 1000.0)

    def announce(self) -> None:
        """The retained states of a node that has just connected."""
        t = self.topics
        pub = self.bus.publish
        pub(t.node_status, "online", retain=True)
        self.online = True
        pub(t.schedule_state, "1" if self.sched else "0", retain=True)
        pub(t.night_start_state, self.night_start, retain=True)
        pub(t.night_end_state, self.night_end, retain=True)
        p = self.prefix
        pub(p + "/radar/power/state", "1", retain=True)
        pub(p + "/radar/powered", "ON", retain=True)
        pub(t.radar_state, "on", retain=True)
        pub(t.radar_state + "/attr", json.dumps({
            "sw": 1, "since": 60, "next": "", "reason": "schedule", "ha": "online", "ups24": 0, "on24": "24.0", "thr": 0,
            "fault": "", "b": self.boot_id, "seq": self.seq}, separators=(",", ":")), retain=True)
        pub(p + "/presence", "OFF", retain=True)
        pub(t.radar_observing, "ON", retain=True)
        self._sensors()
        self._next_sensors = self.bus.now() + SENSORS_PERIOD_S

    def offline(self) -> None:
        """What the broker does when the node's connection drops: the will."""
        self.bus.publish(self.topics.node_status, "offline", retain=True)
        self.online = False

    def reboot(self, warmup: bool = True) -> None:
        """The node comes back: a new boot id, seq 0, status online again."""
        self.boot(warmup=warmup)
        self.announce()

    def shutdown(self, clear: bool = True) -> list:
        """Publishes ``offline`` and, with ``clear``, empties every retained topic this node set. Returns those topics."""
        self.offline()
        self.bus.sleep(1.5)                                          # let the app see the will before the topics vanish
        t = self.topics
        p = self.prefix
        topics = [t.node_status, t.schedule_state, t.night_start_state, t.night_end_state, p + "/radar/power/state",
                  p + "/radar/powered", t.radar_state, t.radar_state + "/attr", p + "/presence", t.radar_observing]
        if clear:
            for topic in topics:
                self.bus.publish(topic, b"", retain=True)
        return topics

    # ------------------------------------------------------------ scenario
    def set_scenario(self, scenario: Optional[sc.Scenario], seed: Optional[int] = None) -> None:
        self.source = ScenarioSource(scenario, self.seed if seed is None else seed)
        self.scenario_t0 = self.bus.now()

    def scenario_time(self) -> float:
        return self.bus.now() - self.scenario_t0

    # ------------------------------------------------------------ the frames
    def _header(self, scen_t: float) -> tuple:
        """(mt, p2, pw, sm) of a payload built now."""
        dev = self.dev_ms()
        if self.warmup and dev - self.boot_ms < WARMUP_OBSERVE_MS:
            return None, None, 0, "A"
        p2 = 1 if self.source.present(scen_t) else 0
        return 1, p2, 3, "A"

    def _emit(self, batch, dev_now: int) -> None:
        from replay.batcher import format_frames
        mt, p2, pw, sm = self._header(self.scenario_time())
        payload = format_frames(batch, dev_now, self.boot_id, mt, p2, pw, sm)
        if payload is None:                                          # does not fit the node's 2 KiB buffer: not sent
            return
        self.bus.publish(self.topics.frames, payload, retain=False, qos=0)
        self.published += 1
        if self.on_payload is not None:
            self.on_payload(self.bus.now(), payload)

    def step(self) -> int:
        """Frames up to now, the batcher poll, the periodic sensors message. Returns the number of payloads published."""
        n0 = self.published
        if self.online:
            dev = self.dev_ms()
            while self.next_frame_ms <= dev:
                ms = self.next_frame_ms
                self.next_frame_ms += FRAME_MS
                scen_t = self.scenario_time() - (dev - ms) / 1000.0
                tg = self.source.frame(scen_t)
                seq = self.seq
                self.seq += 1
                closed = self.batcher.add(seq, ms, tg, dev)
                if closed is not None:
                    self._emit(closed, dev)
            closed = self.batcher.poll(dev)
            if closed is not None:
                self._emit(closed, dev)
            if self.bus.now() >= self._next_sensors:
                self._sensors()
                self._next_sensors = self.bus.now() + SENSORS_PERIOD_S
        return self.published - n0

    def _sensors(self) -> None:
        self.bus.publish(self.topics.sensors_state, json.dumps({"lux": 120.0}, separators=(",", ":")), retain=False)

    # ------------------------------------------------------------ the node's commands (echo like the firmware)
    def on_command(self, topic: str, payload: bytes) -> None:
        t = self.topics
        text = payload.decode("utf-8", "replace").strip()
        if topic == t.radar_schedule_cmd and text in ("0", "1", "ON", "OFF"):
            self.sched = text in ("1", "ON")
            self.bus.publish(t.schedule_state, "1" if self.sched else "0", retain=True)
        elif topic == t.radar_night_start_cmd:
            self.night_start = text
            self.bus.publish(t.night_start_state, text, retain=True)
        elif topic == t.radar_night_end_cmd:
            self.night_end = text
            self.bus.publish(t.night_end_state, text, retain=True)

    def command_topics(self) -> list:
        t = self.topics
        return [t.radar_schedule_cmd, t.radar_night_start_cmd, t.radar_night_end_cmd]

    def service_commands(self, since: float) -> float:
        """Reads the commands the app sent since ``since`` from the bus log and echoes them; returns the new ``since``."""
        now = self.bus.now()
        for topic in self.command_topics():
            for m in self.bus.messages(topic, since):
                if m.t < since or m.retain:
                    continue
                self.on_command(m.topic, m.payload)
        return now


# ---------------------------------------------------------------- playing a scenario
def play(bus: Bus, node: SimNode, scenario: sc.Scenario, on_tick: Optional[Callable] = None,
         on_press: Optional[Callable] = None, seed: Optional[int] = None) -> dict:
    """Runs ``scenario`` in bus time (real time on the real bus). Publishes the presses and does the node actions; returns
    ``{"t0": bus time of the start, "presses": {tag: bus time}, "actions": {...}}``. ``on_tick(t_s)`` is called every step."""
    topics = node.topics
    node.set_scenario(scenario, seed)
    t0 = node.scenario_t0
    presses = sorted(scenario.presses)
    actions = sorted(scenario.node_actions, key=lambda a: a[0])
    pressed: dict = {}
    done: dict = {}
    cmd_since = bus.now()
    next_tick = bus.now()
    while True:
        t = bus.now() - t0
        if t >= scenario.duration_s:
            break
        while actions and actions[0][0] <= t:
            _, act, args = actions.pop(0)
            done[act] = bus.now()
            if act == "offline":
                node.offline()
            elif act == "reboot":
                node.reboot(warmup=args.get("warmup", True))
            elif act == "online":
                node.announce()
        while presses and presses[0][0] <= t:
            _, tag = presses.pop(0)
            pressed[tag] = bus.now()
            bus.publish(topics.review_mark, "PRESS", retain=False, qos=1)
            if on_press is not None:
                on_press(tag, bus.now())
        node.step()
        cmd_since = node.service_commands(cmd_since)
        if on_tick is not None:
            on_tick(t)
        next_tick += STEP_S
        bus.sleep(max(0.0, next_tick - bus.now()) if next_tick > bus.now() else 0.0)
        if next_tick < bus.now() - 1.0:                              # far behind (a slow broker): do not burst to catch up
            next_tick = bus.now()
    return {"t0": t0, "presses": pressed, "actions": done}


def idle(bus: Bus, node: SimNode, seconds: float) -> None:
    play(bus, node, sc.empty_room(seconds))


# ---------------------------------------------------------------- command line
def _scenario_from_args(args) -> sc.Scenario:
    import inspect
    fn = sc.SCENARIOS[args.scenario]
    params = inspect.signature(fn).parameters
    kw = {}
    if "model" in params:
        kw["model"] = sc.model_named(args.model)
    if args.seconds is not None:
        for name in ("seconds", "seated_s"):
            if name in params:
                kw[name] = args.seconds
                break
    return fn(**kw)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="sim_node.py", allow_abbrev=False, description=__doc__.split("\n\n")[0])
    ap.add_argument("--list", action="store_true", help="list the scenarios")
    ap.add_argument("--scenario", default="sit", choices=sorted(sc.SCENARIOS))
    ap.add_argument("--model", default="perfect", choices=("perfect", "intermittent"))
    ap.add_argument("--seconds", type=float, default=None)
    ap.add_argument("--prefix", default=SIM_PREFIX)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--dry-run", action="store_true", help="offline: run against the add-on service in this process")
    ap.add_argument("--keep", action="store_true", help="live: leave the retained topics set when done")
    try:
        args = ap.parse_args(argv)
    except SystemExit as exc:
        return common.EXIT_USAGE if exc.code else 0
    if args.list:
        for name, fn in sorted(sc.SCENARIOS.items()):
            print("%-20s %s" % (name, (fn.__doc__ or "").strip().split("\n")[0]))
        return 0
    scenario = _scenario_from_args(args)
    if args.dry_run:
        return dry_run(scenario, args)
    try:
        bus = common.connect_bus_from_env(will=(common.build_topics(args.prefix).node_status, "offline", True))
    except SystemExit as exc:
        print(exc, file=sys.stderr)
        return common.EXIT_USAGE
    try:
        node = SimNode(bus, args.prefix, seed=args.seed)
    except ValueError as exc:
        print("usage error: %s" % exc, file=sys.stderr)
        bus.close()
        return common.EXIT_USAGE
    bus.subscribe(*node.command_topics())
    node.announce()
    print("sim node %s boot %s: %s for %.0f s (Ctrl-C stops and cleans up)" % (args.prefix, node.boot_id, scenario.name,
                                                                              scenario.duration_s))
    try:
        play(bus, node, scenario)
    except KeyboardInterrupt:
        print("stopped")
    finally:
        node.shutdown(clear=not args.keep)
        bus.close()
    print("published %d frames payloads" % node.published)
    return 0


def dry_run(scenario: sc.Scenario, args) -> int:
    from inproc import InProcBus
    from radar_zone_learner.core.frames import parse_frames
    bus = InProcBus(args.prefix)
    ok = bad = 0
    errors = set()

    def check(_t, payload):
        nonlocal ok, bad
        try:
            parse_frames(payload.encode("utf-8"))
            ok += 1
        except Exception as exc:                                     # PayloadError
            bad += 1
            errors.add(str(exc))

    try:
        node = SimNode(bus, args.prefix, seed=args.seed, on_payload=check)
        bus.subscribe(bus.topics.learner_attr, bus.topics.learner_state)
        node.announce()
        play(bus, node, sc.empty_room(20.0))
        play(bus, node, scenario)
        st = bus.latest(bus.topics.learner_state)
        print("payloads %d parsed, %d rejected %s" % (ok, bad, sorted(errors)))
        print("learner state %s, ingest %s" % (st.text if st else None, json.dumps(bus.learner.counters(), sort_keys=True)))
    finally:
        bus.close()
    return 0 if bad == 0 else common.EXIT_FAIL


if __name__ == "__main__":
    sys.exit(main())
