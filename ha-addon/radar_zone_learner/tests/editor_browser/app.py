"""The whole app on 127.0.0.1 for the end-to-end test of the editor: everything ``service.main`` wires, with a fake broker, a made-up Home
Assistant and boards that are simulated. Only the clock is faster than real (``SPEED``), so that leave delays do not take minutes.

``App.stop`` and a second ``App`` on the same folder are a restart."""
from __future__ import annotations

import queue
import threading
import time
from dataclasses import replace
from pathlib import Path

from radar_zone_learner.core.learner import Learner
from radar_zone_learner.core.params import DEFAULT_P7, DEFAULT_PARAMS
from radar_zone_learner.core.types import FixedOffsetTime
from radar_zone_learner.shell.editor_wiring import wire_editor
from radar_zone_learner.shell.haapi import HaApi
from radar_zone_learner.shell.maplayer import MapLayer
from radar_zone_learner.shell.mqtt_io import MqttIO
from radar_zone_learner.shell.persistence import StateStore
from radar_zone_learner.shell.service import Service
from radar_zone_learner.shell.topics_p7 import build_topics_p7
from radar_zone_learner.shell.webpage import PageServer
from tests.fake_supervisor import TOKEN
from tests.fakes import FakeClientFactory
from tests.p4_harness import FixedRandom, Stub
from tests.p5_harness import make_settings
from tests.test_edmap_flat import Node

SPEED = 5
STEP_S = 0.5                                  # of the app's time


class App:
    def __init__(self, folder: Path, share: Path, clock, sup, port: int = 0) -> None:
        self.settings, self.clock, self.sup = make_settings(folder), clock, sup
        self.zero = clock.mono
        time_model = FixedOffsetTime(0)
        self.events: queue.Queue = queue.Queue(maxsize=2000)
        factory = FakeClientFactory()
        topics = build_topics_p7(self.settings)
        p7 = replace(DEFAULT_P7, enabled=True)
        times = dict(clock_ms=clock.clock_ms, monotonic=clock.monotonic)

        def learner(state):
            return Learner(DEFAULT_PARAMS, time_model, state, p7params=p7)
        mqtt = MqttIO(self.settings, topics, self.events, client_factory=factory, **times)
        self.layer = MapLayer(topics, mqtt.publish, folder, debug_map=False, day_of=lambda ms: time_model.local(ms).date_ord, p7params=p7,
                              time_model=time_model, share_root=share, **times)
        self.layer.attach_mapper(mqtt.mapper)
        editor = wire_editor(self.layer, mqtt, self.events, self.settings, time_model, api=HaApi(TOKEN, sup.url), **times)
        self.svc = Service(self.settings, learner, mqtt, StateStore(folder, validate=learner), Stub(), Stub(), topics=topics, events=self.events,
                           time_model=time_model, rng=FixedRandom(), rss=lambda: 24.0, p4=self.layer, **times)
        self.nodes, self.people, self.error = [], [], None
        self.page = PageServer(self.layer, port, "127.0.0.1")
        self.page.editor = editor
        self.svc.start()
        self.client = factory.last
        self.client.fire_connect(0)
        if not self.page.start():
            raise RuntimeError("no port")
        self.url = "http://127.0.0.1:%d/" % self.page.port
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._work, name="worker", daemon=True)
        self._thread.start()

    @property
    def t(self) -> float:
        return self.clock.mono - self.zero

    def node(self, prefix: str, pose: dict) -> Node:
        n = Node(self, prefix, pose, "000000b%d" % len(self.nodes))
        self.client.fire_message(prefix + "/sensors/status", b"online", retain=True)
        self.nodes.append(n)
        return n

    def enter(self, *people) -> None:
        t0 = self.t
        self.people = [lambda t, p=p: p(t - t0) for p in people]

    def _work(self) -> None:
        due = time.monotonic()
        try:
            while not self._stop.is_set():
                due = max(due + STEP_S / SPEED, time.monotonic() - 0.2)
                self.clock.advance(STEP_S)
                for n in tuple(self.nodes):
                    n.step(self.people)
                while True:                                      # as the real loop: requests of the page wait for nothing
                    self.svc.step(0)
                    if self.events.empty():
                        left = due - time.monotonic()
                        if left <= 0:
                            break
                        time.sleep(min(left, 0.02))
        except Exception as exc:
            self.error = exc

    def said(self, topic: str) -> list:
        return [p[1].decode() for p in self.client.published_to(topic)]

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(10)
        self.svc.shutdown()
        self.page.stop()
