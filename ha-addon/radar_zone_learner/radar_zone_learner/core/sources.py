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
    HEAT_CELL_CM: int                            # the cell size of ``heat``

    id: str

    @staticmethod
    def coverage(cfg: dict) -> list:
        """The covered area of an entry of the document (pose as in ``configure``) as a map polygon: decides which zones it is given."""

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
        """``coverage`` of the present configuration."""

    def votes(self) -> Mapping[str, object]:
        """zone id -> ``ZoneVote`` for the zones of ``configure``."""

    def people(self) -> tuple:
        """Every ``PersonNow`` it sees, in map coordinates, after its filters."""

    def movers(self) -> tuple:
        """(x_cm, y_cm, wall ms, x0_cm, y0_cm, track) of everybody who is walking now and where that walk began, for ``leave.stay_min``; somebody who only shifts on a chair or a dot
        that stands still is none."""

    def trails(self) -> tuple:
        """(track, x_cm, y_cm, born x_cm, born y_cm, has walked, [(x_cm, y_cm) of those seen at the same time at its start]) of every track that is not given up yet, for ``leave.stay_min``: who of them came from outside."""

    def note_unseen(self, tracks: Sequence[int], secs: int) -> None:
        """Other live sensors cover these tracks and see nobody there; it ends in ``TrackSummary.unseen_by_other_s``."""

    def explain(self, zid: str) -> dict:
        """Numbers for the sentence under a zone: ``people``, ``since_s``, ``lost_s``, ``left_s``, ``missed`` (wall ms, "fast" | "brief") or
        {} when there is nothing to say."""

    def nightly(self, now_ms: int) -> None:
        """Once a night: its own grids fade."""

    def forget(self) -> None:
        """'Forget all learned data': its own grids are emptied."""

    def drain(self) -> tuple:
        """([HiddenSpell], [TrackSummary]) since the last call."""

    def heat(self, kind: str) -> list:
        """[[x_cm, y_cm, seconds], ...] in **radar** centimetres; ``kind`` "walk" or "presence"."""

    def stays(self) -> Optional[dict]:
        """``source_ld2454.stays_of``: where people stayed, for the suggested zones; None for a sensor without positions."""

    def set_paused(self, on: bool) -> None:
        """'Guests present - pause learning' was switched; the attached radar has it from the learner."""

    def export(self) -> Optional[dict]:
        """What must survive a restart (its own grids), JSON; None for the attached radar."""

    def load(self, data: Optional[dict]) -> None: ...


def registry() -> dict:
    """type -> class. The document's ``type`` is checked against it."""
    from .source_ld2454 import Ld2454Source
    return {Ld2454Source.TYPE: Ld2454Source}
