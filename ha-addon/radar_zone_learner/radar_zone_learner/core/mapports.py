"""What part A calls on part B: two small interfaces and an implementation of each that does nothing. FROZEN.

Every method here is called on the **worker thread** and must return at once: no network, no wait, no exception. The real
implementations are ``shell.actions.ActionRunner`` and ``core.maplearn.MapLearning``.
"""
from __future__ import annotations

from typing import Mapping, Optional, Protocol, Sequence

from .maptypes import Adjustment, HiddenSpell, LogEntry, MapZoneEvent, Overrides, TrackSummary, ZoneNow


class ActionsPort(Protocol):
    def start(self) -> None: ...

    def stop(self) -> None:
        """At shutdown: the waits are written to ``runtime.json``, no new call is made."""

    def set_map(self, doc: Optional[dict], now_ms: int) -> None:
        """The validated document in force: at start, after every save, None after 'Delete map'. A running list of a zone whose
        lists changed or that is gone is cancelled; the others go on."""

    def on_events(self, events: Sequence[MapZoneEvent], now_ms: int) -> None: ...

    def tick(self, now_ms: int, zones: Mapping[str, ZoneNow]) -> None:
        """Once a second with the state of every map zone (all of them, also the unavailable ones). The first *valid* state of a
        zone after a start or after a silence is what the reconciliation is made from; there is no event for it."""

    @property
    def paused(self) -> bool: ...

    def set_paused(self, on: bool) -> None:
        """The 'Zone actions' switch (persistent). Paused: running lists are cancelled, events are only remembered."""

    def at_night(self, zone: str) -> bool:
        """Are these the hours of the night light of that zone?"""

    def last_run_text(self, zone: str) -> str:
        """'Ran at 19:42: Floor lamp on, scene Evening TV.' or ''."""


class LearningPort(Protocol):
    def set_map(self, doc: Optional[dict], now_ms: int) -> None: ...

    def on_events(self, events: Sequence[MapZoneEvent], now_ms: int) -> None: ...

    def on_spells(self, spells: Sequence[HiddenSpell]) -> None: ...

    def on_tracks(self, tracks: Sequence[TrackSummary]) -> None: ...

    def on_source_moved(self, source: str, now_ms: int) -> None:
        """The sensor itself was turned or its learned data was forgotten: its ignore areas and their evidence are void."""

    def tick(self, now_ms: int) -> None:
        """Once a second; decides by itself when its nightly run is due and when ``learn.json`` is written."""

    def overrides(self) -> Overrides: ...

    def adjustments(self) -> tuple: ...

    def activity(self) -> tuple: ...

    def undo(self, adjustment_id: str, now_ms: int) -> bool: ...

    def reset(self) -> None:
        """'Forget all learned data': everything learned and ``learn.json`` go; the map stays."""


class NullActions:
    paused = False

    def start(self) -> None: pass
    def stop(self) -> None: pass
    def set_map(self, doc, now_ms) -> None: pass
    def on_events(self, events, now_ms) -> None: pass
    def tick(self, now_ms, zones) -> None: pass
    def set_paused(self, on) -> None: pass
    def at_night(self, zone) -> bool: return False
    def last_run_text(self, zone) -> str: return ""


class NullLearning:
    def set_map(self, doc, now_ms) -> None: pass
    def on_events(self, events, now_ms) -> None: pass
    def on_spells(self, spells) -> None: pass
    def on_tracks(self, tracks) -> None: pass
    def on_source_moved(self, source, now_ms) -> None: pass
    def tick(self, now_ms) -> None: pass
    def overrides(self) -> Overrides: return Overrides()
    def adjustments(self) -> tuple: return ()
    def activity(self) -> tuple: return ()
    def undo(self, adjustment_id, now_ms) -> bool: return False
    def reset(self) -> None: pass


__all__ = ["ActionsPort", "LearningPort", "NullActions", "NullLearning", "Adjustment", "LogEntry"]
