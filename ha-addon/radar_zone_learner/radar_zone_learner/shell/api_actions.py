"""The actions' side of the HTTP API (part B). Methods run on page threads and may wait for Home Assistant (at most 10 s)."""
from __future__ import annotations

from typing import Optional

from .editor_http import Reply


class ActionsApi:
    def __init__(self, runner, learning, api, settings, call) -> None:
        self.runner = runner
        self.learning = learning
        self.api = api
        self.settings = settings
        self.call = call                         # ``WorkerCaller``, for ``learning.undo`` and ``runner.set_paused``

    def state(self) -> dict:
        """The key ``actions`` of ``GET api/state``."""
        ok = self.api.available
        return {"available": ok, "reason": "" if ok else "This app has no access to Home Assistant actions yet (homeassistant_api). "
                                                         "Zones still work as sensors.",
                "paused": self.runner.paused, "allow_system": self.settings.allow_system_actions}

    def live(self) -> dict:
        """Part B's keys of ``GET api/live``: ``activity`` and ``adjusted`` are merged with part A's by the router."""
        out = dict(self.runner.view())
        out["activity"] = [e.json() for e in tuple(out["activity"]) + tuple(self.learning.activity())]
        out["adjusted"] = [a.json() for a in self.learning.adjustments()]
        out["paused"] = self.runner.paused
        return out

    def check_zones(self, doc: dict, old: Optional[dict]) -> tuple:
        """Called by ``MapApi.save`` with the document of ``mapmodel.validate``: (document with clean lists or None, [Issue])."""
        raise NotImplementedError

    def catalog(self, fresh: bool) -> Reply:
        raise NotImplementedError

    def check(self, body: dict) -> Reply:
        raise NotImplementedError

    def test(self, body: dict) -> Reply:
        raise NotImplementedError

    def pause(self, body: dict) -> Reply:
        raise NotImplementedError

    def undo(self, adjustment_id: str) -> Reply:
        raise NotImplementedError
