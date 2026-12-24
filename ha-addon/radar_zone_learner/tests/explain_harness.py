"""``ExplainRig``: the real ``ExplainLayer`` with the real ``Learner`` and frames of the test ``Feeder`` (no service, no MQTT)."""
from __future__ import annotations

import random
from dataclasses import replace
from pathlib import Path

from radar_zone_learner.core import Learner
from radar_zone_learner.core.params import DEFAULT_P7, DEFAULT_PARAMS
from radar_zone_learner.core.types import FixedOffsetTime, NodeStatus
from radar_zone_learner.shell.explain_layer import ExplainLayer
from radar_zone_learner.shell.p4_types import RadarObservingMsg, RadarStateMsg
from radar_zone_learner.shell.topics_p7 import build_topics_p7
from tests._tmp import tmpdir
from tests.p5_harness import make_settings
from tests.test_learner import BASE_MS, Feeder, sit_fn, start


class _Core:
    """Gives the learner's outputs to the layer, as the service does."""

    def __init__(self, rig) -> None:
        self.rig = rig

    def handle(self, ev) -> list:
        return self.rig.send(ev)


class ExplainRig:
    def __init__(self, test, language: str = "en", daily_export: bool = True) -> None:
        data, share = tmpdir(), tmpdir()
        test.addCleanup(data.cleanup)
        test.addCleanup(share.cleanup)
        self.sent: list = []                                   # (topic, payload text, retain)
        self.ms = BASE_MS
        tm = FixedOffsetTime(0)
        self.learner = Learner(DEFAULT_PARAMS, tm, None, p7params=replace(DEFAULT_P7, enabled=True))
        self.topics = build_topics_p7(make_settings(Path("."), debug_map=False))
        self.layer = ExplainLayer(self.topics, self.publish, Path(data.name), monotonic=lambda: self.ms / 1000.0,
                                  clock_ms=lambda: self.ms, debug_map=False, share_root=Path(share.name), time_model=tm,
                                  language=language)
        test.addCleanup(self.layer.capture.stop)
        start(self.learner)
        self.layer.bind(lambda fn, *a: fn(*a), self.learner)
        self.layer.start(self.ms)
        for ev in (NodeStatus(True, self.ms), RadarStateMsg("on", self.ms), RadarObservingMsg(True, self.ms)):
            self.layer.on_event(ev, self.ms)
        self.feeder = Feeder(_Core(self))
        self.feeder.present.append((0, 10 ** 10))

    def publish(self, topic, payload, qos=1, retain=False) -> bool:
        self.sent.append((topic, payload.decode("utf-8", "replace") if isinstance(payload, bytes) else payload, retain))
        return True

    def send(self, ev) -> list:
        recv = getattr(ev, "recv_ms", None)
        if recv is not None:
            self.ms = max(self.ms, recv)
        outs = []
        for e in self.layer.on_event(ev, self.ms):
            outs += self.learner.handle(e)
        for o in outs:
            self.layer.on_output(o, self.ms)
        return outs

    def tick(self, ahead_s: float = 0.0) -> None:
        self.ms += int(ahead_s * 1000)
        for o in self.learner.tick(self.ms):
            self.layer.on_output(o, self.ms)
        self.layer.tick(self.ms)

    def sit(self, until_ms: int, pos, seed: int = 1) -> None:
        self.feeder.targets_until(until_ms, sit_fn(random.Random(seed), pos))
        self.tick()

    def empty(self, until_ms: int) -> None:
        self.feeder.idle_until(until_ms)
        self.tick()

    def last(self, topic: str):
        got = [p for t, p, _ in self.sent if t == topic]
        return got[-1] if got else None
