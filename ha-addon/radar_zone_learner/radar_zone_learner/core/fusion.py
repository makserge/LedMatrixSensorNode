"""Votes of the sources -> one state per map zone (part A). Pure; design section 4."""
from __future__ import annotations

from typing import Mapping, Sequence

COVER_MIN = 0.30                     # a source covers a zone when its sector holds at least this share of it
MERGE_M = 0.8                        # two radars see the same person within this distance; never two tracks of one radar


class Fusion:
    def __init__(self, time_model) -> None:
        raise NotImplementedError

    def configure(self, zones: Sequence[dict], covering: Mapping[str, tuple], delays: Mapping[str, int]) -> None:
        """``covering``: zone id -> source ids. A zone that did not change keeps its state."""
        raise NotImplementedError

    def step(self, now_ms: int, votes: Mapping[str, Mapping[str, object]]) -> tuple:
        """``votes``: source id -> zone id -> ZoneVote. Returns ([MapZoneEvent], {zone id: ZoneNow}). No event is ever made from
        time nobody observed: unavailable -> anything and anything -> unavailable are states without an event."""
        raise NotImplementedError


def count_people(people: Sequence) -> int:
    """PersonNow of several sources -> how many persons (clusters of ``MERGE_M``)."""
    raise NotImplementedError
