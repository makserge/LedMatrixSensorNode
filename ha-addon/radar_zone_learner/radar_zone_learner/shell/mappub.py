"""Publishes the state of the map zones (part A). Worker thread.

A message that could not be sent (no connection) is not taken for sent: the states go out again at the next call, removals wait in
``_gone``. A zone that is unavailable keeps its last ON or OFF on the broker; Home Assistant shows 'unavailable'."""
from __future__ import annotations

import json
from typing import Callable, Mapping, Optional

from . import topics_map as M
from .discovery_map import entity_ids, map_messages, removal_messages, switch_removal

REMOVED_AGAIN = 100                                  # so many of the last deleted zones are removed again at every announcement


class MapPublisher:
    def __init__(self, topics, publish: Callable[..., bool]) -> None:
        self.topics = topics
        self.publish = publish
        self.doc: Optional[dict] = None
        self.ids: dict = {}                          # zone id -> entity id, as first announced; kept in ``sources.json``
        self._sent: dict = {}                        # topic -> payload that is on the broker
        self._announced: dict = {}                   # config topic -> payload Home Assistant has
        self._gone: list = []                        # removals not sent yet

    # ------------------------------------------------------------ announcements
    def set_doc(self, doc: Optional[dict]) -> None:
        """Announces new and changed zones, removes the entities of deleted ones."""
        old, self.doc = self.doc, doc
        self.ids = entity_ids(doc, self.ids) if doc is not None else {}
        now = {z["id"] for z in doc["zones"]} if doc is not None else set()
        gone = sorted({z["id"] for z in old["zones"]} - now) if old is not None else []
        self._gone = [m for m in self._gone if not self._belongs(m[0], now, doc is not None)] + removal_messages(self.topics, gone)
        if old is not None and doc is None:
            self._gone += switch_removal(self.topics)
        for topic, _, _ in self._gone:
            self._sent.pop(topic, None)
            self._announced.pop(topic, None)
        self._flush_gone()
        self._announce()

    @staticmethod
    def _belongs(topic: str, zids: set, any_doc: bool) -> bool:
        """The topic is one of a zone (or the switch) that exists again."""
        return any(z in topic for z in zids) or (any_doc and (topic in (M.ACTIONS_STATE, M.LIVE_STATE, M.LIVE_DATA, M.CONTROL_STATE) or "_actions/" in topic or "_map_live" in topic
                                                             or "_map_control" in topic))

    def _flush_gone(self) -> None:
        self._gone = [m for m in self._gone if not self.publish(m[0], m[1], qos=1, retain=m[2])]

    def _announce(self) -> None:
        for topic, payload in (map_messages(self.topics, self.doc, self.ids) if self.doc is not None else ()):
            if self._announced.get(topic) != payload and self.publish(topic, payload, qos=1, retain=False):
                self._announced[topic] = payload

    def discovery(self) -> list:
        """Every config, for the announcement after a connect or a start of Home Assistant; first the removal of the zones deleted
        last: Home Assistant may have been away when they were."""
        if self.doc is None:
            return []
        there = {z["id"] for z in self.doc["zones"]}
        last = self.doc["next_zone"] - 1
        gone = ["m%04d" % n for n in range(max(1, last - REMOVED_AGAIN + 1), last + 1)]
        out = [(t, p) for t, p, retain in removal_messages(self.topics, [z for z in gone if z not in there]) if not retain]
        msgs = map_messages(self.topics, self.doc, self.ids)
        self._announced = dict(msgs)
        return out + msgs

    # ------------------------------------------------------------ states
    def _pub(self, topic: str, payload: str, force: bool) -> bool:
        if not force and self._sent.get(topic) == payload:
            return True
        if self.publish(topic, payload, qos=1, retain=True):
            self._sent[topic] = payload
            return True
        self._sent.pop(topic, None)
        return False

    def update(self, zones: Mapping[str, object], paused: bool, force: bool = False) -> None:
        """``zones``: zone id -> ``ZoneNow``. Only what changed, everything with ``force``. The state goes before 'online' and after
        'offline', so that Home Assistant never shows a state of before a silence as the present one."""
        if self._gone:
            self._flush_gone()
        if self.doc is None:
            return
        self._announce()
        for z in self.doc["zones"]:
            zid, n = z["id"], zones.get(z["id"])
            valid = n is not None and n.valid
            if not valid:
                self._pub(M.availability(zid), "offline", force)
            else:
                self._pub(M.occupancy(zid), "ON" if n.occupied else "OFF", force)
                self._pub(M.people(zid), str(n.people), force)
            attrs = {"zone_id": zid, "state_source": n.state if n is not None else "starting", "sources": list(n.sources) if n is not None else [],
                     "poly_cm": z["poly_cm"]}
            self._pub(M.attributes(zid), json.dumps(attrs, separators=(",", ":")), force)
            if valid:
                self._pub(M.availability(zid), "online", force)
        self._pub(M.ACTIONS_STATE, "OFF" if paused else "ON", force)

    def control(self, on: bool, force: bool = False) -> None:
        """The switch 'Map remote control'."""
        if self.doc is not None:
            self._pub(M.CONTROL_STATE, "ON" if on else "OFF", force)

    def live(self, data: Optional[dict], force: bool = False) -> None:
        """The switch 'Map live data' and, while it is on, what the map shows; None: it is off."""
        if self.doc is None:
            return
        self._pub(M.LIVE_STATE, "OFF" if data is None else "ON", force)
        self._pub(M.LIVE_DATA, json.dumps(data or {}, separators=(",", ":")), force)
