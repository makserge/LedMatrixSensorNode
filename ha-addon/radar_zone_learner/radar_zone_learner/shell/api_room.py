"""The room light's side of the HTTP API (contract, section 5). Methods run on page threads; only a save may wait for Home Assistant (for the
catalogue, at most 10 s)."""
from __future__ import annotations

import logging
import time
from typing import Callable, Collection, Optional

from ..core import roomsettings
from ..core.maptypes import Issue
from ..core.roomtypes import LOG_ROUTE_MAX, MODES, ROLES
from .editor_http import Reply, error
from .haapi import HaError
from .roomlayer import NOT_KEPT

log = logging.getLogger("radar_zone_learner.room")

LOG_DEFAULT = 200


class RoomApi:
    def __init__(self, room, api, call, *, taken: Collection[str] = (), clock_ms: Callable[[], int] = lambda: time.time_ns() // 1_000_000) -> None:
        self.room = room
        self.api = api
        self.call = call                             # ``WorkerCaller``
        self.taken = frozenset(taken)                # topics of the learner: they cannot be labels
        self.clock_ms = clock_ms

    # ------------------------------------------------------------ reading
    def get(self) -> Reply:
        settings, uses, _ = self.call(self.room.now_in_force)
        return Reply(200, {"ok": True, "settings": settings, "defaults": roomsettings.defaults(), "uses": uses, "live": self._live()})

    def _live(self) -> dict:
        return {**self.room.view, "now_ms": self.clock_ms()}

    def live(self) -> Reply:
        return Reply(200, self._live())

    def log(self, n: Optional[str]) -> Reply:
        if n is not None and not (n.isascii() and n.isdigit() and len(n) <= 4 and 1 <= int(n) <= LOG_ROUTE_MAX):
            return error(400, "bad_query", "Ask for 1 to %d lines." % LOG_ROUTE_MAX)
        return Reply(200, {"ok": True, "log": self.room.store.tail(int(n) if n is not None else LOG_DEFAULT)})

    # ------------------------------------------------------------ changing
    def save(self, body: dict) -> Reply:
        rev = body.get("rev")
        if not isinstance(rev, int) or isinstance(rev, bool) or rev < 0:
            return error(400, "bad_rev", "The request could not be read.")
        settings, _, doc = self.call(self.room.now_in_force)
        if rev != settings["rev"]:
            return self._conflict(settings)
        raw = body.get("settings")
        return self._store(raw, doc, lambda uses: self.call(self.room.apply, raw, rev, uses))

    def mode(self, body: dict) -> Reply:
        """Only the mode, whatever the revision is."""
        if body.get("mode") not in MODES:
            return error(400, "bad_request", "Unknown mode.")
        settings, _, doc = self.call(self.room.now_in_force)

        def do(uses: list) -> tuple:
            return self.call(self.room.apply_mode, body["mode"], settings["rev"], uses)
        if body["mode"] == "off":                    # must work whatever else is wrong
            return self._done(do, [], [])
        zones, sources = ({x["id"] for x in (doc or {}).get(k, ())} for k in ("zones", "sources"))
        raw = {**settings, "mode": body["mode"], **{k: [i for i in settings[k] if i in zones] for k in ("desk_zones", "bed_zones")}}
        if raw["sources"] != "auto":                 # what is gone from the map is a problem of its own, not a reason to refuse the mode
            raw["sources"] = [i for i in raw["sources"] if i in sources] or "auto"
        return self._store(raw, doc, do)

    def _store(self, raw: object, doc: Optional[dict], do: Callable[[list], tuple]) -> Reply:
        new, issues = roomsettings.validate(raw, doc)
        issues = list(issues)
        if new is not None:
            issues += [Issue("lamps/%s/labels/%d/topic" % (role, i), "topic_taken", "This topic belongs to the app itself.")
                       for role in ROLES for i, label in enumerate(new.lamp(role).labels) if label.topic in self.taken]
        bad = [i for i in issues if i.level == "error"]
        if new is None or bad:
            text = bad[0].text if bad else "The settings could not be read."
            return Reply(422, {"ok": False, "error": "invalid", "text": text if len(bad) < 2 else "%s (and %d more)" % (text, len(bad) - 1),
                               "issues": [i.json() for i in issues]})
        uses = []
        if new.mode == "control":
            cat = None
            try:
                cat = self.api.catalog()
            except HaError:
                issues.append(Issue("", "no_catalog", "Home Assistant did not say what its devices and areas contain: a list of a zone that switches "
                                    "one of these lamps through a device or an area was not looked for.", "warning"))
            uses = roomsettings.find_uses(doc, tuple(eid for role in ROLES for eid in (new.lamp(role).entity_id,) if eid is not None), cat)
            if uses:
                zones = sorted({u["zone_name"] for u in uses})
                return Reply(409, {"ok": False, "error": "lamp_in_lists", "uses": uses,
                                   "text": "A lamp is still switched by the actions of %s. Remove it there first." % ", ".join(zones)})
        return self._done(do, uses, issues)

    def _done(self, do: Callable[[list], tuple], uses: list, issues: list) -> Reply:
        try:
            ok, now = do(uses)
        except OSError as exc:
            log.error("room.json cannot be written: %s", exc.__class__.__name__)
            return error(500, "not_stored", "This could not be written to the disk; nothing was changed. Is the disk full?")
        if ok and self.room.unsaved:
            issues = [*issues, Issue("", "not_stored", NOT_KEPT, "warning")]
        return Reply(200, {"ok": True, "settings": now, "issues": [i.json() for i in issues]}) if ok else self._conflict(now)

    @staticmethod
    def _conflict(settings: dict) -> Reply:
        return Reply(409, {"ok": False, "error": "conflict", "text": "Somebody else changed these settings, or the map, meanwhile.", "settings": settings})

    def auto(self, body: dict) -> Reply:
        role = body.get("role", "")
        if role is not None and role not in ROLES:
            return error(400, "bad_request", "Unknown lamp.")
        self.call(self.room.release, role)
        return Reply(200, {"ok": True})


__all__ = ["RoomApi"]
