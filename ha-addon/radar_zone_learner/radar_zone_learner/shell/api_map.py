"""The map's side of the HTTP API (part A). Methods run on page threads: read ``layer.view``, write through ``call``.

Bodies are described in the contract, section 5. A method returns a ``Reply``; ``NotImplementedError`` becomes 501.
"""
from __future__ import annotations

import logging
from typing import Optional

from ..core import mapmodel
from ..core.maptypes import Issue
from .editor_http import Reply, error
from .mapstore import PictureError

log = logging.getLogger("radar_zone_learner.map")

TRIES = 3                                        # a save forced over a change made at the same moment


def _rev(body: dict) -> Optional[int]:
    v = body.get("rev")
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else None


class MapApi:
    def __init__(self, layer, settings, actions_api, call) -> None:
        self.layer = layer
        self.settings = settings
        self.actions_api = actions_api          # part B: ``check_zones``
        self.call = call                        # ``WorkerCaller``: call(fn, *args) runs fn on the worker and returns its result

    def state(self) -> dict:
        """Part A's keys of ``GET api/state``."""
        v = self.layer.view
        if v is not None:
            return dict(v["state"])
        return {"rev": 0, "map": None, "picture": None, "sources": [], "found": [], "scanning": False, "zones_info": {}, "learned_places": []}

    def live(self) -> dict:
        """Part A's keys of ``GET api/live``."""
        v = self.layer.view
        if v is not None:
            return dict(v["live"])
        return {"rev": 0, "sources": [], "people": [], "zones": [], "activity": [], "adjusted": [], "problems": []}

    def heat(self, source: str, kind: str) -> Reply:
        heat = self.call(self.layer.heat, source, kind)
        if heat is None:
            return error(404, "unknown_sensor", "There is no such sensor on the map.")
        return Reply(200, {"source": source, "kind": kind, **heat})

    def picture(self, sha: Optional[str]) -> Reply:
        data = self.layer.store.picture(sha) if self.layer.store is not None else None
        if data is None:
            return error(404, "no_picture", "There is no picture yet.")
        return Reply(200, data, "image/png")

    def put_picture(self, data: bytes) -> Reply:
        try:
            return Reply(200, {"ok": True, **self.layer.store.stage_picture(data)})
        except PictureError as exc:
            return error(422, "bad_picture", str(exc))
        except OSError as exc:
            log.error("the picture could not be stored: %s", exc.__class__.__name__)
            return self._disk()

    @staticmethod
    def _disk() -> Reply:
        return error(500, "not_stored", "This could not be written to the disk; nothing was changed. Is the disk full?")

    @staticmethod
    def _invalid(issues: list) -> Reply:
        bad = [i for i in issues if i.level == "error"]
        text = bad[0].text if len(bad) == 1 else "%s (and %d more)" % (bad[0].text, len(bad) - 1)
        return Reply(422, {"ok": False, "error": "invalid", "text": text, "issues": [i.json() for i in issues]})

    @staticmethod
    def _conflict(doc: Optional[dict]) -> Reply:
        text = "The map was deleted meanwhile." if doc is None else "Somebody else changed the map meanwhile. Load theirs, or save yours over it."
        return Reply(409, {"ok": False, "error": "conflict", "text": text, "rev": doc["rev"] if doc is not None else 0, "map": doc})

    def _now_doc(self) -> Optional[dict]:
        return self.call(lambda: self.layer.doc)

    def save(self, body: dict) -> Reply:
        """``mapmodel.validate`` -> ``actions_api.check_zones`` -> ``layer.apply_map`` on the worker. The worker is asked to store the
        document over exactly the one it was validated against: its ids were given on that basis."""
        rev, force = _rev(body), body.get("force") is True
        if rev is None:
            return error(400, "bad_rev", "The request could not be read.")
        for _ in range(TRIES):
            old = self._now_doc()
            if not force and rev != (old["rev"] if old is not None else 0):
                return self._conflict(old)
            doc, issues = mapmodel.validate(body.get("map"), old, self.settings.node_prefix)
            if doc is not None:
                issues += self._check_picture(doc["picture"])
            if any(i.level == "error" for i in issues):
                return self._invalid(issues)
            doc, more = self.actions_api.check_zones(doc, old)
            issues = issues + list(more)
            if doc is None or any(i.level == "error" for i in issues):
                return self._invalid(issues or [Issue("", "invalid", "The actions could not be checked.")])
            try:
                ok, now = self.call(self.layer.apply_map, doc, old["rev"] if old is not None else 0, False, self.layer._clock_ms())
            except OSError as exc:
                log.error("the map could not be stored: %s", exc.__class__.__name__)
                return self._disk()
            if ok:
                return Reply(200, {"ok": True, "rev": now["rev"], "map": now, "issues": [i.json() for i in issues]})
            if not force:
                return self._conflict(now)
        return self._conflict(now)

    def _check_picture(self, pic: dict) -> list:
        size = self.layer.store.picture_size(pic["sha"])
        if size is None:
            return [Issue("picture/sha", "no_picture", "The picture is not stored any more. Choose it again.")]
        if size != (pic["w"], pic["h"]):
            return [Issue("picture/w", "bad_picture", "The size of the picture is not the one that was uploaded. Choose it again.")]
        return []

    def delete(self, body: dict) -> Reply:
        rev = _rev(body)
        if rev is None:
            return error(400, "bad_rev", "The request could not be read.")
        if self.call(self.layer.delete_map, rev, self.layer._clock_ms()):
            return Reply(200, {"ok": True})
        return self._conflict(self._now_doc())

    def scan(self) -> Reply:
        return Reply(202, {"ok": True, "until_ms": self.call(self.layer.scan, self.layer._clock_ms())})

    def undo_pose(self, adjustment_id: str) -> Reply:
        if self.call(self.layer.undo_pose, adjustment_id, self.layer._clock_ms()):
            return Reply(200, {"ok": True})
        return error(404, "not_found", "This adjustment does not exist any more.")
