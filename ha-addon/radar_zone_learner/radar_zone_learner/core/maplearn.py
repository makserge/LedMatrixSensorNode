"""Automatic learning about map zones (part B): leave delays and ignore areas. ``mapports.LearningPort`` says how it is called.

It has no path to ``map.json``; its only file is ``<data>/map/learn.json``, written through the ``save`` callable it is given.
"""
from __future__ import annotations

from typing import Callable, Optional

from .mapports import NullLearning


class MapLearning(NullLearning):
    """Stub: learns nothing."""

    def __init__(self, time_model, load: Callable[[], Optional[dict]], save: Callable[[dict], None]) -> None:
        self.time_model = time_model
        self._load = load
        self._save = save
