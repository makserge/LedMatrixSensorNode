"""``MapLayer`` (part A): the production layer object, an ``ExplainLayer`` that also runs the map.

Without a saved map it does nothing: every topic, entity and file of 0.8.0 stays as it was. Everything here runs on the worker
thread; the page's threads read ``self.view`` (replaced as a whole) and change things only through ``workercall``.

The calls to part B (``self.actions``, ``self.learning``) and their order are part of the contract; what is between them is part A's.
"""
from __future__ import annotations

import logging

from ..core.mapports import NullActions, NullLearning
from ..core.maptypes import SourceMessage
from .explain_layer import ExplainLayer

log = logging.getLogger("radar_zone_learner.map")


class MapLayer(ExplainLayer):
    def __init__(self, *args, **kw) -> None:
        super().__init__(*args, **kw)
        self.actions = NullActions()
        self.learning = NullLearning()
        self.mqtt = None
        self.doc = None                       # the validated document in force, or None
        self.view = None                      # part A's immutable snapshot for ``api_map``

    def attach_map(self, actions, learning, mqtt) -> None:
        """Before ``start``: part B's objects and the ``MqttIO`` (for ``set_extra``)."""
        self.actions = actions
        self.learning = learning
        self.mqtt = mqtt

    # ------------------------------------------------------------ containment
    def _map_safe(self, fn, *args):
        try:
            return fn(*args)
        except Exception:
            log.exception("error in the map code (%s)", getattr(fn, "__name__", "call"))
            return None

    # ------------------------------------------------------------ lifecycle
    def start(self, now_ms: int) -> None:
        super().start(now_ms)
        self._map_safe(self._load_map, now_ms)
        self._map_safe(self.actions.start)

    def shutdown(self, now_ms: int) -> None:
        self._map_safe(self.actions.stop)
        super().shutdown(now_ms)

    def reset(self) -> None:
        """'Forget all learned data': the map stays, what was learned about it goes."""
        super().reset()
        self._map_safe(self.learning.reset)

    # ------------------------------------------------------------ time and messages
    def on_event(self, ev, now_ms: int) -> list:
        if isinstance(ev, SourceMessage):
            self._map_safe(self._source_message, ev, now_ms)
            return []                                       # never for the learner
        return super().on_event(ev, now_ms)

    def tick(self, now_ms: int) -> None:
        super().tick(now_ms)
        self._map_safe(self._map_tick, now_ms)

    def _map_tick(self, now_ms: int) -> None:
        events, zones, spells, tracks = self._map_step(now_ms)
        if spells:
            self._map_safe(self.learning.on_spells, spells)
        if tracks:
            self._map_safe(self.learning.on_tracks, tracks)
        if events:
            self._map_safe(self.actions.on_events, events, now_ms)
            self._map_safe(self.learning.on_events, events, now_ms)
        self._map_safe(self.actions.tick, now_ms, zones)
        self._map_safe(self.learning.tick, now_ms)

    def _set_doc(self, doc, now_ms: int) -> None:
        """A document comes into force (start, save, delete)."""
        self.doc = doc
        self._map_safe(self.learning.set_map, doc, now_ms)     # first: the sources are configured with its overrides
        self._map_safe(self.actions.set_map, doc, now_ms)

    # ------------------------------------------------------------ part A's own work: stubs
    def _load_map(self, now_ms: int) -> None:
        """``MapStore.load`` -> ``_set_doc``, sources, extra topics, entities."""

    def _source_message(self, msg: SourceMessage, now_ms: int) -> None:
        """To the source ``msg.key``; key "scan": a prefix was seen; key "map": the switch 'Zone actions'."""

    def _map_step(self, now_ms: int) -> tuple:
        """([MapZoneEvent], {zone id: ZoneNow}, [HiddenSpell], [TrackSummary]) of this second; publishes, makes ``self.view``."""
        return [], {}, [], []

    def apply_map(self, doc: dict, base_rev: int, force: bool, now_ms: int) -> tuple:
        """On the worker, called through ``workercall``: checks ``rev``, stores, brings into force. (True, stored document) or
        (False, the document in force) at a conflict."""
        raise NotImplementedError

    def delete_map(self, base_rev: int, now_ms: int) -> bool:
        raise NotImplementedError

    def undo_pose(self, adjustment_id: str, now_ms: int) -> bool:
        raise NotImplementedError

    def scan(self, now_ms: int) -> None:
        """Looks for other nodes for 10 s."""
        raise NotImplementedError
