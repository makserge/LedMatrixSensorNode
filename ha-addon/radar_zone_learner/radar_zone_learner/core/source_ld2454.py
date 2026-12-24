"""The LD2454 radar as a ``Source`` (part A).

Two modes. *attached*: the radar of the learner; the source is a **tap** of the learner (``Learner.taps``) and reads its tracker, so
nothing runs twice and nothing of the learner changes. *own*: any further node; a ``RadarUnit`` with its own ``Observation``,
``Tracker`` and grids, fed by that node's topics. Both feed one private ``ZoneEval`` (own ``Zone6``, map zone ``m0007`` = ``z0007``).
"""
from __future__ import annotations

FOV_DEG = 120                        # assumption, not in any document of the project: checked by the owner on the map
RANGE_CM = 600


class Tap:
    """What ``Learner`` calls on every object in ``Learner.taps``, right after its own ``ZoneEval``. An exception is counted by the
    learner (``tap_errors``) and does not reach it. ``live`` belongs to the tracker: read it, never keep or change it."""

    def begin_batch(self, start_dev: int, end_dev: int) -> None: ...
    def on_frame(self, dev_ms: int, live) -> None: ...
    def on_time(self, end_dev: int, now_ms: int) -> None: ...
    def on_censor(self, cls: str, at_dev: int) -> None: ...
    def on_tick(self, now_ms: int) -> None: ...


class RadarUnit:
    """Observation, tracker, walk and presence grids of a node that is not the learner's."""

    def __init__(self, params, time_model, tap: Tap) -> None:
        raise NotImplementedError

    def on_frames(self, payload: bytes, recv_ms: int) -> None:
        raise NotImplementedError

    def on_status(self, online: bool, recv_ms: int) -> None:
        raise NotImplementedError

    def tick(self, now_ms: int) -> None:
        raise NotImplementedError


class Ld2454Source(Tap):
    TYPE = "ld2454"
    HAS_POSITIONS = True

    def __init__(self, sid: str, attached: bool, params, p6params, time_model) -> None:
        raise NotImplementedError
