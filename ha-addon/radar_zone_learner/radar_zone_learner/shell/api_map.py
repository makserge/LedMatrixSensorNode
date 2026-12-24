"""The map's side of the HTTP API (part A). Methods run on page threads: read ``layer.view``, write through ``call``.

Bodies are described in the contract, section 5. A method returns a ``Reply``; ``NotImplementedError`` becomes 501.
"""
from __future__ import annotations

from typing import Optional

from .editor_http import Reply


class MapApi:
    def __init__(self, layer, settings, actions_api, call) -> None:
        self.layer = layer
        self.settings = settings
        self.actions_api = actions_api          # part B: ``check_zones``
        self.call = call                        # ``WorkerCaller``: call(fn, *args) runs fn on the worker and returns its result

    def state(self) -> dict:
        """Part A's keys of ``GET api/state``."""
        return {"rev": 0, "map": None, "picture": None, "sources": [], "found": [], "scanning": False, "zones_info": {}, "learned_places": []}

    def live(self) -> dict:
        """Part A's keys of ``GET api/live``."""
        return {"rev": 0, "sources": [], "people": [], "zones": [], "activity": [], "adjusted": [], "problems": []}

    def heat(self, source: str, kind: str) -> Reply:
        raise NotImplementedError

    def picture(self, sha: Optional[str]) -> Reply:
        raise NotImplementedError

    def put_picture(self, data: bytes) -> Reply:
        raise NotImplementedError

    def save(self, body: dict) -> Reply:
        """``mapmodel.validate`` -> ``actions_api.check_zones`` -> ``layer.apply_map`` on the worker."""
        raise NotImplementedError

    def delete(self, body: dict) -> Reply:
        raise NotImplementedError

    def scan(self) -> Reply:
        raise NotImplementedError

    def undo_pose(self, adjustment_id: str) -> Reply:
        raise NotImplementedError
