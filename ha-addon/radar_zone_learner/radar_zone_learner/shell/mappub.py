"""Publishes the state of the map zones (part A). Worker thread."""
from __future__ import annotations

from typing import Callable, Mapping, Optional


class MapPublisher:
    def __init__(self, topics, publish: Callable[..., bool]) -> None:
        self.topics = topics
        self.publish = publish

    def set_doc(self, doc: Optional[dict]) -> None:
        """Announces new and changed zones, removes the entities of deleted ones."""
        raise NotImplementedError

    def discovery(self) -> list:
        raise NotImplementedError

    def update(self, zones: Mapping[str, object], paused: bool, force: bool = False) -> None:
        """Only what changed, everything with ``force``."""
        raise NotImplementedError
