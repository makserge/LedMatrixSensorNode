"""Runs the saved lists of actions (part B). ``mapports.ActionsPort`` says how part A calls it (worker thread, returns at once); the
work is done on the thread ``rzl-actions``. Its only file is ``<data>/map/runtime.json``.

Only lists out of the document given to ``set_map`` are ever run."""
from __future__ import annotations

from pathlib import Path

from ..core.mapports import NullActions


class ActionRunner(NullActions):
    """Stub: runs nothing."""

    def __init__(self, api, time_model, data_dir: Path, *, clock_ms, monotonic) -> None:
        self.api = api
        self.time_model = time_model
        self.data_dir = Path(data_dir)
        self.clock_ms = clock_ms
        self.monotonic = monotonic

    def test(self, zone: str, event: str) -> str:
        """Any thread. Starts the saved list now (waits skipped, conditions ignored); the id of the run."""
        raise NotImplementedError

    def view(self) -> dict:
        """Any thread. {"runs": [...], "activity": [LogEntry], "problems": [...]}, part B's keys of ``GET api/live``."""
        return {"runs": [], "activity": [], "problems": []}
