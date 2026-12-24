"""The boundary to the sensors (part A): fusion, the page and the MQTT layer know only ``Source``.

A new sensor type (another radar, a PIR, a door contact) is **one new module** with a class like this and one line in ``registry()``.
Fusion takes a source as 'says occupied / says empty / says nothing' per zone; a sensor without positions returns votes with no
``people`` and is not asked for a heading.
"""
from __future__ import annotations

from typing import Mapping, Optional, Protocol, Sequence

from .maptypes import SourceNow


class Source(Protocol):
    TYPE: str                                    # "ld2454": the ``type`` in the document
    HAS_POSITIONS: bool                          # heading, mirroring, heat map and people on the map make sense

    id: str

    def configure(self, cfg: dict, zones: Sequence[dict], floor, delays: Mapping[str, int], ignore: tuple) -> None:
        """The source's entry of the document (pose resolved: what is in force, not what was drawn), the map zones it should judge
        (id, polygon, margin, ``count_passers``), the ``Floor`` or None, zone id -> leave delay in force, its ``IgnoreArea``s.
        Called again at every change; a zone whose cells, margin and kind did not change keeps its state."""

    def topics(self) -> tuple:
        """The ``ExtraTopic``s it needs; none for the attached radar."""

    def on_message(self, msg, now_ms: int) -> None: ...

    def tick(self, now_ms: int) -> None: ...

    def now(self, now_ms: int) -> SourceNow: ...

    def sector(self) -> list:
        """The covered area as a map polygon."""

    def votes(self) -> Mapping[str, object]:
        """zone id -> ``ZoneVote`` for the zones of ``configure``."""

    def people(self) -> tuple:
        """Every ``PersonNow`` it sees, in map coordinates, after its filters."""

    def drain(self) -> tuple:
        """([HiddenSpell], [TrackSummary]) since the last call."""

    def heat(self, kind: str) -> list:
        """[[x_cm, y_cm, seconds], ...] in **radar** centimetres; ``kind`` "walk" or "presence"."""

    def export(self) -> Optional[dict]:
        """What must survive a restart (its own grids), JSON; None for the attached radar."""

    def load(self, data: Optional[dict]) -> None: ...


def registry() -> dict:
    """type -> class. The document's ``type`` is checked against it."""
    from .source_ld2454 import Ld2454Source
    return {Ld2454Source.TYPE: Ld2454Source}
