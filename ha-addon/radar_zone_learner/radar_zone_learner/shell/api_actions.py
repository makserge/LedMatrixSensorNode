"""The actions' side of the HTTP API (part B). Methods run on page threads and may wait for Home Assistant (at most 10 s)."""
from __future__ import annotations

from typing import Callable, Optional

from ..core import actionmodel as M
from ..core import roomsettings
from ..core.maptypes import Issue
from .actions import CannotTest
from .editor_http import Reply, error
from .haapi import HaError


class ActionsApi:
    room_lamps: Callable[[], frozenset] = frozenset      # the lamps the room light controls: no list may switch them; set by the wiring

    def __init__(self, runner, learning, api, settings, call) -> None:
        self.runner = runner
        self.learning = learning
        self.api = api
        self.settings = settings
        self.call = call                         # ``WorkerCaller``, for ``learning.undo`` and ``runner.set_paused``
        runner.allow_system = settings.allow_system_actions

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

    # ------------------------------------------------------------ validation
    def _catalog(self, fresh: bool = False) -> tuple:
        """(catalogue or None, HaError or None)."""
        try:
            return self.api.catalog(fresh), None
        except HaError as exc:
            return None, exc

    def _checked(self, needed: bool, fn) -> tuple:
        """``fn(index)`` -> (result, issues). What the catalogue of the last minute does not know (a script made a moment ago) is looked up
        in a new one before it is called unknown."""
        cat, exc = self._catalog() if needed else (None, None)
        result, issues = fn(M.index(cat))
        if cat is not None and any(i.code.startswith("unknown_") and i.code not in ("unknown_field", "unknown_key") for i in issues):
            fresh, _ = self._catalog(True)
            if fresh is not None:
                result, issues = fn(M.index(fresh))
        return result, issues, exc

    def check_zones(self, doc: dict, old: Optional[dict]) -> tuple:
        """Called by ``MapApi.save`` with the document of ``mapmodel.validate``: (document with clean lists or None, [Issue])."""
        before = {z["id"]: z for z in (old or {}).get("zones", ())}
        allow = self.settings.allow_system_actions
        zones = doc.get("zones", [])

        def run(cat) -> tuple:
            out, issues = [], []
            for i, z in enumerate(zones):
                clean, found = M.validate_zone(z, before.get(z.get("id")), cat, allow, f"zones/{i}")
                out.append({**z, **clean})
                issues += found
            return out, issues
        needed = any(isinstance(z.get(e), dict) and (z[e].get("steps") or z[e].get("conditions")) for z in zones for e in ("enter", "leave")) or any(z.get("night") for z in zones)
        clean, issues, _ = self._checked(needed, run)
        issues = list(issues) + self._room_uses(doc)
        if any(i.level == "error" for i in issues):
            return None, issues
        return {**doc, "zones": clean}, issues

    def _room_uses(self, doc: dict) -> list:
        lamps = self.room_lamps()
        if not lamps:
            return []
        cat = self.api.known()
        names = {e["id"]: e["name"] for e in (cat or {}).get("entities", ())}
        return [Issue(u["path"], "room_lamp", "%s is controlled on the page Room. Remove it there first." % names.get(u["entity_id"], u["entity_id"]))
                for u in roomsettings.find_uses(doc, lamps, cat)]

    # ------------------------------------------------------------ routes
    def catalog(self, fresh: bool) -> Reply:
        cat, exc = self._catalog(fresh)
        if exc is not None:
            return error(200, "no_access" if exc.kind == "no_access" else "unreachable", exc.text)
        if not self.settings.allow_system_actions:              # what cannot be saved is not offered
            cat = {**cat, "services": [s for s in cat["services"] if not M.is_blocked(s["id"])],
                   "blocked": [s["id"] for s in cat["services"] if M.is_blocked(s["id"])]}
        return Reply(200, cat)

    def check(self, body: dict) -> Reply:
        raw, conds = body.get("steps"), body.get("conditions")

        def run(cat) -> tuple:
            steps, conditions, issues = M.validate_list(raw, conds, cat, self.settings.allow_system_actions, "")
            return (steps, conditions, [M.describe_step(s, cat) for s in steps]), issues
        (steps, conditions, texts), issues, _ = self._checked(bool(raw or conds), run)
        ok = not any(i.level == "error" for i in issues)
        if not ok:                                               # one clean form per step is not possible: back as it came
            steps, conditions = raw if isinstance(raw, list) else [], conds if isinstance(conds, list) else []
            texts = []
        return Reply(200, {"ok": ok, "steps": steps, "conditions": conditions, "issues": [i.json() for i in issues], "texts": texts})

    def test(self, body: dict) -> Reply:
        zone, event = body.get("zone"), body.get("event")
        if not isinstance(zone, str) or event not in ("enter", "leave"):
            return error(400, "bad_request", "Name a zone and one of its lists.")
        if not self.api.available:
            return error(409, "no_access", self.state()["reason"])
        try:
            return Reply(202, {"ok": True, "run": self.runner.test(zone, event)})
        except CannotTest as exc:
            return error(404 if exc.code == "unknown_zone" else 409, exc.code, exc.text)

    def pause(self, body: dict) -> Reply:
        on = body.get("on")
        if not isinstance(on, bool):
            return error(400, "bad_request", "Say on or off.")
        self.call(self.runner.set_paused, on)
        return Reply(200, {"ok": True, "paused": self.runner.paused})

    def undo(self, adjustment_id: str) -> Reply:
        if not self.call(self.learning.undo, adjustment_id, self.runner.clock_ms()):
            return error(404, "unknown_adjustment", "This change cannot be undone any more.")
        return Reply(200, {"ok": True})
