"""Made-up answers of the room light's API (docs/ROOM_LIGHT_CONTRACT.md, 5) for the tests of the page. No real home is in here.

``FakeRoomApi`` keeps settings and refuses what the contract refuses, but decides nothing: what happens in the room is ``live_patch``."""
from __future__ import annotations

import copy

from radar_zone_learner.core import roomtypes as R
from radar_zone_learner.shell.editor_http import Reply
from tests import editor_fixtures as F

NOW = F.T0 + 71_640_000

_DEFAULTS = {
    "schema": 1, "rev": 0, "mode": "off", "lamps": {r: {"entity_id": None, "labels": []} for r in R.ROLES}, "desk_zones": [], "bed_zones": [],
    "sources": "auto", "light_entity": None, "dark_below_lx": 20, "levels": {"desk": 100, "bed": 30, "path": 3, "standby": 2},
    "night_from": "23:00", "night_to": "07:00", "standby": True, "standby_until": "23:00", "empty_min": 15}

_SETTINGS = {
    **_DEFAULTS, "rev": 4, "mode": "show",
    "lamps": {"ceiling": {"entity_id": "switch.ceiling", "labels": []},
              "sconce": {"entity_id": "switch.sconce", "labels": [{"topic": "stat/sconce/RZL", "kind": "wall", "text": ""}]},
              "cornice": {"entity_id": "light.cornice", "labels": []}},
    "desk_zones": ["m0001"], "bed_zones": ["m0002"], "light_entity": "sensor.panel_illuminance"}


def _line(ago_s, kind, text, why="", **more) -> dict:
    return R.LogLine(ms=NOW - ago_s * 1000, kind=kind, text=text, why=why, **more).json()


def _lamp(role, text, **more) -> dict:
    return R.LampView(role=role, text=text, available=True, **more).json()


_LIVE = {
    "ok": True, "now_ms": NOW, "rev": 4, "mode": "show", "active": "show", "now": "The cornice would be at 100 %.",
    "because": "Somebody has been at the desk for 24 s and it is dark (6 lx).", "place": "desk", "sleeper": False, "quiet": False, "empty": False,
    "dark": True, "light_from": "sensor", "light_why": "", "lux": 6,
    "lamps": [_lamp("ceiling", "Off."), _lamp("sconce", "On, switched by hand.", on=True, held=True, held_why="Changed at the wall switch at 19:40."),
              _lamp("cornice", "Would be at 100 % for the desk.", on=True, level=100, kind="work", would=True)],
    "problems": [],
    "log": [_line(20, "switch", "The cornice would go to 100 %.", "Somebody settled at the desk and it is dark.", role="cornice", rule="C6", on=True, level=100, lux=6.0),
            _line(240, "change", "Sconce on.", role="sconce", origin="wall", on=True),
            _line(250, "decision", "Somebody came in; the sconce stayed as it was.", "It was not dark (48 lx).", role="sconce", rule="S4", lux=48.0),
            _line(900, "conflict", "Sconce off.", "Remove the sconce from that automation, or from this page.", role="sconce", origin="automation", name="Evening <b>light</b>", on=False),
            _line(3600, "change", "Cornice on.", role="cornice", origin="unknown", on=True)],
}

# id, name, area, state, colour modes; for ``Actions.cat`` of the made-up server
ENTITIES = (("light.cornice", "Cornice strip lamp", "living_room", "off", ["brightness"]), ("light.hall", "Hall light", None, "on", ["onoff"]),
            ("switch.ceiling", "Ceiling relay", "living_room", "off", None), ("switch.sconce", "Sconce <i>relay</i>", "living_room", "off", None),
            ("switch.radar_zones_map_actions", "Zone actions", None, "on", None), ("sensor.panel_illuminance", "Panel illuminance", "living_room", "6", None),
            ("sensor.power", "Power", None, "12", None), ("sensor.weather", "Weather", None, "rainy", None))


def example_defaults() -> dict:
    return copy.deepcopy(_DEFAULTS)


def example_settings() -> dict:
    return copy.deepcopy(_SETTINGS)


def example_live() -> dict:
    return copy.deepcopy(_LIVE)


def example_room() -> dict:
    return {"ok": True, "settings": example_settings(), "defaults": example_defaults(), "uses": [], "live": example_live()}


def catalog() -> dict:
    out = F.example_catalog()
    out["entities"] += [{"id": i, "name": n, "area_id": a, "device_id": None, "state": s, **({"color_modes": m} if m else {})} for i, n, a, s, m in ENTITIES]
    return out


class FakeRoomApi:
    def __init__(self) -> None:
        self.settings, self.live_patch, self.uses, self.warnings = example_settings(), {}, [], []
        self.answer = None                           # a Reply that every request gets instead
        self.refuse = None                           # ... that the next save gets instead
        self.saved, self.modes, self.released, self.asked, self.older = [], [], [], [], []

    def _live(self) -> dict:
        s = self.settings
        return {**example_live(), "rev": s["rev"], "mode": s["mode"], "active": s["mode"], **copy.deepcopy(self.live_patch)}

    def get(self) -> Reply:
        self.asked.append("room")
        return self.answer or Reply(200, {"ok": True, "settings": copy.deepcopy(self.settings), "defaults": example_defaults(), "uses": copy.deepcopy(self.uses),
                                          "live": self._live()})

    def live(self) -> Reply:
        self.asked.append("live")
        return self.answer or Reply(200, self._live())

    def log(self, n) -> Reply:
        self.asked.append("log")
        return self.answer or Reply(200, {"ok": True, "log": (self._live()["log"] + copy.deepcopy(self.older))[:int(n or 200)]})

    def save(self, body: dict) -> Reply:
        self.saved.append(copy.deepcopy(body))
        if self.refuse:
            r, self.refuse = self.refuse, None
            return r
        if body["rev"] != self.settings["rev"]:
            return Reply(409, {"ok": False, "error": "conflict", "text": "The settings were changed a moment ago.", "settings": copy.deepcopy(self.settings)})
        return self._put(body["settings"])

    def mode(self, body: dict) -> Reply:
        self.modes.append(body["mode"])
        return self._put({**self.settings, "mode": body["mode"]})

    def _put(self, new: dict) -> Reply:
        ids = {x["entity_id"] for x in new["lamps"].values()}
        uses = [u for u in self.uses if u["entity_id"] in ids]
        if new["mode"] == "control" and uses:
            return Reply(409, {"ok": False, "error": "lamp_in_lists", "text": "A lamp is also in a list of a zone.", "uses": uses})
        self.settings = {**copy.deepcopy(new), "rev": self.settings["rev"] + 1}
        return Reply(200, {"ok": True, "settings": copy.deepcopy(self.settings), "issues": self.warnings})

    def auto(self, body: dict) -> Reply:
        self.released.append(body["role"])
        return Reply(200, {"ok": True})
