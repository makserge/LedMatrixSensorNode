"""The add-on's real service, in this process, behind a fake broker: a ``Bus`` for --dry-run and for the unit tests.

It reuses the add-on's own test harness (``tests/p7s_harness.P7Harness``, read-only): the real ``Service``, ``MqttIO``,
``P7Layer`` and a real ``Learner`` (P7 enabled), with a fake paho client. Time is virtual: ``sleep`` moves the fake clock and lets
the service work, so a 10 minute scenario takes seconds. Messages published on the bus reach the app only when the app
subscribed to the topic (the broker's retained store is modelled too), and everything the app publishes is logged on the bus
(for the topics the caller subscribed to), exactly as with the real broker.
"""
from __future__ import annotations

import unittest
from dataclasses import replace
from typing import Optional

import common
from common import Bus, topic_matches

BASE_WALL_MS = 1_767_571_200_000 + 12 * 3600 * 1000      # 2026-01-05 12:00 UTC: daytime, so no night window is involved
_STEP_S = 1.0
_TICK_S = 0.25                 # the step while a ticker (a simulated node) must run during a sleep


class _Rig(unittest.TestCase):          # replaced below by a class that also has the P7Harness mixin
    def runTest(self):                  # pragma: no cover
        pass


def _make_rig_class():
    from radar_zone_learner.core import Learner
    from radar_zone_learner.core.params import DEFAULT_P7, DEFAULT_PARAMS
    from radar_zone_learner.core.types import FixedOffsetTime
    from radar_zone_learner.shell.editor_wiring import wire_editor
    from radar_zone_learner.shell.maplayer import MapLayer
    from tests.p7s_harness import P7Harness

    class Rig(P7Harness, unittest.TestCase):
        layer_class = MapLayer          # what the app runs
        editor = None

        def setUp(self):
            super().setUp()
            self.editor = wire_editor(self.layer, self.mqtt, self.events, self.settings, FixedOffsetTime(0),
                                      clock_ms=self.clock.clock_ms, monotonic=self.clock.monotonic)

        def runTest(self):              # pragma: no cover
            pass

        def make_learner(self):
            return Learner(DEFAULT_PARAMS, FixedOffsetTime(0), None, p7params=replace(DEFAULT_P7, enabled=True))

    return Rig


class InProcBus(Bus):
    def __init__(self, node_prefix: str = common.SIM_PREFIX, ready_review: bool = True) -> None:
        super().__init__()
        import tests.p6_harness as p6h
        import tests.p5_harness as p5h
        orig = p5h.make_settings
        prefix = node_prefix

        def settings(data_dir, **changes):
            changes.setdefault("node_prefix", prefix)
            return orig(data_dir, **changes)

        p6h.make_settings = settings
        try:
            self.rig = _make_rig_class()("runTest")
            self.rig.setUp()
        finally:
            p6h.make_settings = orig
        self.rig.clock.wall_ms = BASE_WALL_MS
        if ready_review:
            # the Advanced list (and with it 'remove zone') exists once the learner has had review_min_nights nights; a dry run
            # has had none, so it is told it has (the field app has had them: the test HA ran for weeks)
            from radar_zone_learner.core.params import DEFAULT_PARAMS
            self.rig.learner.night = DEFAULT_PARAMS.review_min_nights
        self.node_prefix = node_prefix
        self.topics = self.rig.topics
        self.retained: dict = {}                 # the broker's store: topic -> payload bytes
        self._cursor = 0
        self.tickers: list = []                  # called before every step of a sleep (e.g. a SimNode's step)
        self._known_subs: set = {t for t, _q in self.topics.subscriptions()}
        self.rig.svc.start()
        self.rig.client.fire_connect(0)
        self._flush()
        self.rig.pump()
        self._flush()

    @property
    def _app_subs(self) -> list:
        """What the app is subscribed to now: the map adds and removes the topics of further nodes while it runs."""
        return list(dict.fromkeys(t for t, _q in self.rig.client.subscriptions))

    def close(self) -> None:
        try:
            self.rig.doCleanups()
        except Exception:
            pass

    # ------------------------------------------------------------ transport
    def now(self) -> float:
        return self.rig.clock.mono

    def wall_ms(self) -> int:
        return self.rig.clock.wall_ms

    def set_wall_ms(self, ms: int) -> None:
        self.rig.clock.wall_ms = ms

    def _subscribe(self, pattern: str) -> None:
        for topic, payload in sorted(self.retained.items()):
            if topic_matches(pattern, topic):
                self._record(topic, payload, True)

    def publish(self, topic: str, payload, retain: bool = False, qos: int = 1) -> None:
        if isinstance(payload, str):
            payload = payload.encode("utf-8")
        payload = bytes(payload)
        if retain:
            if payload:
                self.retained[topic] = payload
            else:
                self.retained.pop(topic, None)
        self._deliver(topic, payload, False)           # a live message is delivered with retain 0 (even a retained publish)
        self._flush()
        self.rig.pump()
        self._flush()

    def _deliver(self, topic: str, payload: bytes, retain: bool) -> None:
        if any(topic_matches(p, topic) for p in self.patterns):
            self._record(topic, payload, retain)
        if any(topic_matches(p, topic) for p in self._app_subs):
            self.rig.client.fire_message(topic, payload, retain=retain)

    def _flush(self) -> None:
        """What the app published since the last call goes to the broker store and to the subscribers of this bus."""
        for pattern in set(self._app_subs) - self._known_subs:         # a new subscription gets the retained messages
            self._known_subs.add(pattern)
            for topic, payload in sorted(self.retained.items()):
                if topic_matches(pattern, topic):
                    self.rig.client.fire_message(topic, payload, retain=True)
        self._known_subs &= set(self._app_subs)
        pub = self.rig.client.published
        if len(pub) < self._cursor:
            self._cursor = 0
        new = pub[self._cursor:]
        self._cursor = len(pub)
        for topic, payload, _qos, retain in new:
            data = payload.encode("utf-8") if isinstance(payload, str) else bytes(payload)
            if retain:
                if data:
                    self.retained[topic] = data
                else:
                    self.retained.pop(topic, None)
            if any(topic_matches(p, topic) for p in self.patterns):
                self._record(topic, data, False)
            if any(topic_matches(p, topic) for p in self._app_subs):      # the app hears its own publishes too (echo)
                self.rig.client.fire_message(topic, data, retain=False)

    def sleep(self, seconds: float) -> None:
        left = seconds
        while left > 1e-9:
            d = min(_TICK_S if self.tickers else _STEP_S, left)
            for fn in self.tickers:
                fn()
            self.rig.clock.advance(d)
            left -= d
            self.rig.svc.step(0)
            self.rig.pump()
            self._flush()
            self.rig.pump()

    # ------------------------------------------------------------ helpers for the tests
    @property
    def svc(self):
        return self.rig.svc

    @property
    def learner(self):
        return self.rig.learner
